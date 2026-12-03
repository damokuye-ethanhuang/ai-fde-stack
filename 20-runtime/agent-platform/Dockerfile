FROM python:3.12-slim

LABEL org.opencontainers.image.title="AI FDE Stack · Agent Runtime"
LABEL org.opencontainers.image.description="OpenAI-compatible agent runtime for enterprise delivery (stateless, Postgres-backed)"
LABEL org.opencontainers.image.licenses="Apache-2.0"

WORKDIR /app

# 安全配置: 非 root 运行
RUN groupadd -r agent && useradd -r -g agent -m -u 1000 agent

# 安装依赖
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    rm -rf /root/.cache/pip

# 复制代码
COPY . .

# 创建配置目录
RUN mkdir -p /app/config && chown -R agent:agent /app

# 安全: 只读根文件系统兼容
RUN chmod 755 /app && chmod 644 /app/requirements.txt

# 复制默认配置
COPY templates/agents.yaml /app/config/agents.yaml
RUN chown agent:agent /app/config/agents.yaml

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/', timeout=3)"

USER agent

# 安全: 禁止容器内提权
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
