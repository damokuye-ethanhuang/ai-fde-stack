"""
Agent 核心执行引擎
- SSE 流式输出: reasoning_content 放思考过程, content 放最终回答
- 搜索判断: 规划调用把工具交给模型，由模型决定是否搜索
- 单轮搜索: 一回合最多一次 (ADR-002)
- 无状态: 会话存数据库 (ADR-001)
"""

import os
import json
import logging
from typing import AsyncGenerator, Optional

from core.config import AgentConfig
from core.tools import get_tools_schemas, execute_tool
from core.db import session_store, usage_logger

logger = logging.getLogger("agent-platform.agent")

LITELLM_API_BASE = os.getenv("LITELLM_API_BASE", "http://ai-gateway:4000")
LITELLM_API_KEY = os.getenv("LITELLM_API_KEY", "")
USE_REASONING = os.getenv("USE_REASONING", "true").lower() == "true"


class AgentRuntime:
    """
    Agent 运行时。
    每次对话启动一个新实例，处理单个请求。
    """

    def __init__(self, config: AgentConfig):
        self.config = config
        self.tool_schemas = get_tools_schemas(config.tools)
        self.messages: list[dict] = []
        self.search_performed = False  # ADR-002: 一回合最多搜一次
        self.tool_call_count = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.failed = False

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        # 空 key 时不能发 "Bearer "：httpx 会直接拒绝这个非法头，请求根本发不出去
        if LITELLM_API_KEY:
            headers["Authorization"] = f"Bearer {LITELLM_API_KEY}"
        return headers

    def _add_usage(self, usage: Optional[dict]) -> None:
        if usage:
            self.prompt_tokens += usage.get("prompt_tokens") or 0
            self.completion_tokens += usage.get("completion_tokens") or 0

    # --- 流式 LLM 调用 (回答阶段) ---

    async def _call_llm_stream(self, messages: list[dict]) -> AsyncGenerator[dict, None]:
        """
        流式调用 LLM，逐个产出事件 dict：
        {"content": str} / {"error": str}。用量直接累加到实例上。
        """
        import httpx

        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "stream": True,
            # 没有这一项，大多数 OpenAI 兼容网关在流式模式下不返回 usage
            "stream_options": {"include_usage": True},
        }

        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                async with client.stream(
                    "POST",
                    f"{LITELLM_API_BASE}/v1/chat/completions",
                    json=payload,
                    headers=self._headers(),
                ) as resp:
                    if resp.status_code != 200:
                        error_text = (await resp.aread()).decode("utf-8", "replace")
                        yield {"error": f"LLM API 错误 ({resp.status_code}): {error_text[:200]}"}
                        return

                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        chunk = line[5:].strip()
                        if chunk == "[DONE]":
                            return
                        try:
                            data = json.loads(chunk)
                        except json.JSONDecodeError:
                            continue

                        # usage 出现在最后一个 chunk，且那个 chunk 的 choices 为空，
                        # 所以必须在检查 choices 之前读取
                        self._add_usage(data.get("usage"))

                        choices = data.get("choices") or []
                        if not choices:
                            continue
                        content = (choices[0].get("delta") or {}).get("content")
                        if content:
                            yield {"content": content}

            except Exception as e:
                logger.error(f"LLM 流式调用失败: {e}")
                yield {"error": str(e)}

    # --- 非流式 LLM 调用 (规划阶段：要不要搜) ---

    async def _call_llm_plan(self, messages: list[dict]) -> dict:
        """非流式调用，把工具列表交给模型，由模型决定是否调用搜索"""
        import httpx

        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": 0.1,  # 低温度提高判断稳定性
            "max_tokens": 512,
            "tools": self.tool_schemas,
            "tool_choice": "auto",
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{LITELLM_API_BASE}/v1/chat/completions",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                data = resp.json()

            self._add_usage(data.get("usage"))
            msg = data["choices"][0]["message"]
            return {"tool_calls": msg.get("tool_calls") or []}

        except Exception as e:
            # 规划失败不致命：跳过搜索，直接进入回答阶段
            logger.error(f"规划调用失败，跳过搜索: {e}")
            return {"tool_calls": [], "error": str(e)}

    # ============================================================
    # 主入口
    # ============================================================

    async def chat_stream(
        self,
        user_message: str,
        session_id: str,
        client_history: Optional[list[dict]] = None,
    ) -> AsyncGenerator[str, None]:
        """
        流式 Agent 对话，产出 SSE data 行。

        历史来源（ADR-001）：
        1. 服务端已存的会话（按 session_id）优先；
        2. 否则用客户端随请求带来的历史（Chatbox 等客户端每次都会带全量）；
        3. 都没有就是新会话。

        SSE 格式 (兼容 Chatbox 的 reasoning_content):
        ```
        data: {"choices":[{"delta":{"role":"assistant","reasoning_content":"思考过程"},"index":0}]}
        data: {"choices":[{"delta":{"content":"最终回答"},"index":0}]}
        data: [DONE]
        ```
        """

        # 1. 组装历史：系统提示词永远以 Agent 配置为准
        system = {"role": "system", "content": self.config.system_prompt}
        stored = await session_store.get_messages(session_id)
        if stored:
            history = [system] + [m for m in stored if m.get("role") != "system"]
        else:
            history = [system] + [
                m for m in (client_history or [])
                if m.get("role") in ("user", "assistant") and m.get("content")
            ]
        history.append({"role": "user", "content": user_message})
        self.messages = history

        # 回答阶段用的消息；搜索结果只进这一份，不写回会话，
        # 否则之后每一轮都要为旧的搜索结果重复付 prompt 费用
        answer_messages = list(history)

        # --- 阶段 A: 规划 —— 模型决定是否搜索 ---

        if self.tool_schemas and not self.search_performed:
            if line := _sse_reasoning("🤔 分析是否需要搜索..."):
                yield line

            judge_msgs = (
                [system]
                + history[1:-1][-6:]  # 最近三轮，让"那它呢？"这类追问也能判断
                + [{
                    "role": "user",
                    "content": (
                        f"用户提问: {user_message}\n\n"
                        "请判断：是否需要联网搜索来获取最新信息才能回答这个问题？"
                        "如果是常识性问题、已有知识能回答的，不需要搜索。"
                        "需要搜索就调用工具，不需要就直接回答。"
                    ),
                }]
            )

            plan = await self._call_llm_plan(judge_msgs)
            tool_calls = plan["tool_calls"]

            if tool_calls:
                # ADR-002: 一回合最多一次搜索 —— 模型一次给出多个调用，也只执行第一个
                tc = tool_calls[0]
                self.search_performed = True
                self.tool_call_count += 1

                name = tc.get("function", {}).get("name", "")
                try:
                    args = json.loads(tc.get("function", {}).get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                query = args.get("query") or user_message
                args["query"] = query

                if line := _sse_reasoning(f"🔍 搜索: {query}"):
                    yield line
                result = await execute_tool(name, args, tavily_key=self.config.tavily_key)
                if line := _sse_reasoning("📥 获取到搜索结果"):
                    yield line

                answer_messages.append({"role": "assistant", "content": "我已搜索了相关信息"})
                answer_messages.append({
                    "role": "user",
                    "content": f"基于以下搜索结果回答用户问题:\n\n{result}\n\n用户原问题: {user_message}",
                })
            elif line := _sse_reasoning("✅ 无需搜索，直接回答"):
                yield line

        # --- 阶段 B: 流式生成最终回答 ---

        if line := _sse_reasoning("✍️ 正在生成回答..."):
            yield line

        full_content = ""
        async for event in self._call_llm_stream(answer_messages):
            if "error" in event:
                self.failed = True
                logger.error(f"回答阶段失败: {event['error']}")
                yield _sse_content(f"⚠️ 服务异常: {event['error']}")
                break
            full_content += event["content"]
            yield _sse_content(event["content"])

        # 2. 保存会话 —— 失败或空回答不写，避免把一轮坏数据带进下一轮
        if not self.failed and full_content:
            self.messages.append({"role": "assistant", "content": full_content})

            # 压缩: 保留 system + 最近 10 轮
            if len(self.messages) > 21:
                self.messages = [self.messages[0]] + self.messages[-20:]

            await session_store.save_messages(session_id, self.messages)

        # 3. 记录用量（失败的回合也要记，钱已经花了）
        await usage_logger.log(
            agent_name=self.config.name,
            session_id=session_id,
            model=self.config.model,
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            tool_calls=self.tool_call_count,
            searched=self.search_performed,
        )

        yield "[DONE]"


# ============================================================
# SSE 格式化辅助函数
# ============================================================

def _sse_reasoning(text: str) -> str:
    """输出 reasoning_content 的 SSE 行；USE_REASONING=false 时返回空串，调用方跳过"""
    if not USE_REASONING:
        return ""
    payload = {
        "choices": [{
            "delta": {
                "role": "assistant",
                "reasoning_content": text,
            },
            "index": 0,
        }]
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}"


def _sse_content(text: str) -> str:
    """输出 content 的 SSE 行"""
    payload = {
        "choices": [{
            "delta": {
                "content": text,
            },
            "index": 0,
        }]
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}"
