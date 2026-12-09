"""
AI FDE Stack · Agent Runtime - main
OpenAI 兼容 API + SSE 流式 + 管理后台
"""

import os
import json
import logging
import uuid
from typing import Optional, AsyncGenerator
from datetime import datetime

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from core import __version__
from core.config import load_config
from core.agent import AgentRuntime
from admin.api import router as admin_router

# === 配置 ===
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("agent-platform")

# === FastAPI ===
app = FastAPI(title="AI FDE Stack · Agent Runtime", version=__version__)

# CORS: comma-separated allowlist in CORS_ORIGINS (default "*").
# Credentials are only enabled when the allowlist is explicit — browsers reject
# "Access-Control-Allow-Origin: *" together with credentials anyway.
_CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials="*" not in _CORS_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# 挂载 Admin API
app.include_router(admin_router)


# ============================================================
# OpenAI 兼容 API
# ============================================================

class ChatRequest(BaseModel):
    model: str = "web-search"
    messages: list[dict] = []
    stream: bool = False
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None


def _text(content) -> str:
    """OpenAI 的 content 可以是字符串，也可以是 [{type:text,text:...}] 数组"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            p.get("text", "") for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    return ""


@app.post("/v1/chat/completions")
async def chat_completions(
    req: ChatRequest,
    x_session_id: Optional[str] = Header(default=None),
):
    """
    OpenAI 兼容接口。
    核心入口：客户 Chatbox 直接调这里。

    多轮会话（ADR-001）：带上 X-Session-Id 头，历史由服务端按它从 Postgres 读写；
    不带时，用客户端随请求发来的 messages 作为历史。两种情况下响应都会回传
    X-Session-Id，客户端下一轮带上它即可只发最新一条消息。
    """
    agents = load_config()
    
    # 按 model 名匹配 Agent
    agent_config = agents.get(req.model)
    
    # 如果没有精确匹配，用第一个启用的
    if not agent_config and agents:
        agent_config = list(agents.values())[0]
        logger.info(f"model='{req.model}' 未精确匹配, 使用默认 Agent: {agent_config.name}")
    
    if not agent_config:
        raise HTTPException(
            status_code=404,
            detail=f"Agent '{req.model}' 不存在，且无可用 Agent"
        )
    
    # 提取用户消息：最后一条必须是 user
    if not req.messages or req.messages[-1].get("role") != "user":
        raise HTTPException(status_code=400, detail="最后一条消息必须是 user 消息")
    user_msg = _text(req.messages[-1].get("content"))
    if not user_msg.strip():
        raise HTTPException(status_code=400, detail="消息不能为空")
    client_history = [
        {"role": m.get("role"), "content": _text(m.get("content"))}
        for m in req.messages[:-1]
    ]

    session_id = (x_session_id or "").strip()[:128] or str(uuid.uuid4())
    
    # 创建运行时
    runtime = AgentRuntime(agent_config)
    
    # === 流式模式 ===
    if req.stream:
        return StreamingResponse(
            _stream_response(runtime, user_msg, session_id, client_history),
            media_type="text/event-stream",
            headers={
                "X-Session-Id": session_id,
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            }
        )
    
    # === 非流式模式 ===
    full_reply = ""
    reasoning_parts = []
    async for chunk in runtime.chat_stream(user_msg, session_id, client_history):
        if chunk == "[DONE]":
            break
        if chunk.startswith("data: "):
            data = json.loads(chunk[6:])
            delta = data.get("choices", [{}])[0].get("delta", {})
            if "reasoning_content" in delta:
                reasoning_parts.append(delta["reasoning_content"])
            if "content" in delta:
                full_reply += delta["content"]
    
    # 构建 OpenAI 格式响应
    response_data = {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(datetime.now().timestamp()),
        "model": agent_config.name,
        "choices": [{
            "index": 0,
            "message": {
                "role": "assistant",
                "content": full_reply,
            },
            "finish_reason": "stop",
        }],
        "usage": {
            "prompt_tokens": runtime.prompt_tokens,
            "completion_tokens": runtime.completion_tokens,
            "total_tokens": runtime.prompt_tokens + runtime.completion_tokens,
        },
    }
    
    # 如果有 reasoning，放在 message 里
    if reasoning_parts:
        response_data["choices"][0]["message"]["reasoning_content"] = "\n".join(reasoning_parts)

    return JSONResponse(response_data, headers={"X-Session-Id": session_id})


async def _stream_response(
    runtime: AgentRuntime, user_msg: str, session_id: str, client_history: list[dict]
) -> AsyncGenerator[str, None]:
    """流式 SSE 响应生成器"""
    try:
        yield 'data: {"choices":[{"delta":{"role":"assistant"},"index":0}]}\n\n'

        async for chunk in runtime.chat_stream(user_msg, session_id, client_history):
            if chunk == "[DONE]":
                yield 'data: [DONE]\n\n'
                return
            yield f"{chunk}\n\n"
            
    except Exception as e:
        logger.error(f"流式响应异常: {e}")
        err_data = {
            "choices": [{
                "delta": {"content": f"⚠️ 服务异常: {str(e)}"},
                "index": 0,
            }]
        }
        yield f"data: {json.dumps(err_data, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"


# ============================================================
# Model List API (Chatbox 发现 Agent)
# ============================================================

@app.get("/v1/models")
async def list_models():
    """返回所有可用 Agent 作为 model 列表"""
    agents = load_config()
    models = []
    for name, config in agents.items():
        models.append({
            "id": name,
            "object": "model",
            "created": int(datetime.now().timestamp()),
            "owned_by": "ai-fde-stack",
            "permission": [],
            "root": name,
            "parent": None,
        })
    return {"object": "list", "data": models}


# ============================================================
# 管理后台 HTML (内嵌)
# ============================================================

@app.get("/admin", response_class=HTMLResponse)
async def admin_ui():
    """管理后台页面"""
    with open(os.path.join(os.path.dirname(__file__), "admin", "webui", "index.html"), encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/")
async def root():
    return {
        "service": "AI FDE Stack · Agent Runtime",
        "version": __version__,
        "docs": "/docs",
        "admin": "/admin",
        "models": "/v1/models",
        "chat": "/v1/chat/completions",
    }


# === 启动 ===
if __name__ == "__main__":
    import uvicorn
    
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    
    # 启动时加载配置
    agents = load_config()
    
    logger.info(f"AI FDE Stack · Agent Runtime v{__version__}")
    logger.info(f"🌐 http://{host}:{port}")
    logger.info(f"📋 {len(agents)} Agent(s) loaded: {list(agents.keys())}")
    logger.info(f"🔌 OpenAI API: POST /v1/chat/completions")
    logger.info(f"🖥️  Admin UI:  /admin")
    
    uvicorn.run(app, host=host, port=port)
