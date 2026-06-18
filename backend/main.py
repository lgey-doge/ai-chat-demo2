"""FastAPI 主入口。

关键改动（v2.1+）：
- 监听 host/port 从 .env 读（默认 127.0.0.1:8000）
- 服务器绑定端口后立即返回 `init_engines_async()`，让前端可以马上访问
- 注册 SecurityHeadersMiddleware：HSTS / X-Frame-Options / CSP / 等
- CORS 收紧：解析 .env 的 ALLOWED_ORIGINS，含 * 时不允许 credentials
- 注册 slowapi 限流
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from backend.api import init_engines_async, router
from backend.config import settings
from backend.ratelimit import limiter


# ────────────────────────────────────────────────────────────
# 智能访问日志：过滤掉 /api/status 和 /healthz 的轮询噪音
# ────────────────────────────────────────────────────────────
class _AccessLogFilter(logging.Filter):
    """对前端高频轮询的端点降噪。"""

    _QUIET_PATHS = ("/api/status", "/healthz")

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: D401
        try:
            msg = record.getMessage()
        except Exception:
            return True
        return not any(p in msg for p in self._QUIET_PATHS)


logging.getLogger("uvicorn.access").addFilter(_AccessLogFilter())


# ────────────────────────────────────────────────────────────
# 安全响应头中间件
# ────────────────────────────────────────────────────────────
class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """给所有响应加一组安全头。

    注意：HSTS 仅在 HTTPS 下生效——本地 HTTP 时浏览器会忽略但不报错。
    Cloudflare 隧道终止 TLS 后这些头全部生效。
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)
        self.headers = {
            "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "strict-origin-when-cross-origin",
            # CSP: 允许当前 HTML 的 inline style/script（v1 不拆 JS/CSS）
            "Content-Security-Policy": (
                "default-src 'self'; "
                "script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; "
                "connect-src 'self'; "
                "font-src 'self' data:; "
                "object-src 'none'; "
                "base-uri 'self'; "
                "frame-ancestors 'none'"
            ),
            "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
        }

    async def dispatch(self, request, call_next):
        response: Response = await call_next(request)
        for k, v in self.headers.items():
            # 不要覆盖已存在的（让 endpoint 自己控制）
            response.headers.setdefault(k, v)
        return response


# ────────────────────────────────────────────────────────────
# CORS 解析
# ────────────────────────────────────────────────────────────
def _parse_allowed_origins() -> list[str]:
    raw = (settings.allowed_origins or "*").strip()
    if raw == "*":
        return ["*"]
    return [o.strip() for o in raw.split(",") if o.strip()]


def _cors_credentials(origins: list[str]) -> bool:
    """CORS 规范禁止 * + credentials=True 组合。

    我们用 Authorization 头（不是 cookie），所以关掉 credentials 实际无影响；
    这里只是修掉规范违反，避免奇怪调试体验。
    """
    return "*" not in origins


# ────────────────────────────────────────────────────────────
# App
# ────────────────────────────────────────────────────────────
app = FastAPI(
    title="AI 角色扮演聊天系统",
    description="基于 RAG + 直连 Qdrant 记忆 + LLM 的角色扮演 Demo",
    version="2.1.0",
)

# 限流必须最先挂（在最外层，先看限流再走 CORS/业务）
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

# 安全头
app.add_middleware(SecurityHeadersMiddleware)

# CORS
_origins = _parse_allowed_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=_cors_credentials(_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")

frontend_path = Path(__file__).parent.parent / "frontend"
if frontend_path.exists():
    app.mount("/", StaticFiles(directory=str(frontend_path), html=True), name="frontend")


@app.on_event("startup")
async def on_startup() -> None:
    # 立即启动后台初始化，不阻塞事件循环
    init_engines_async()


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    # 默认只监听 127.0.0.1（仅本机可访问）。
    # 公网部署：把 .env 改成 HOST=0.0.0.0，或启动时传 --host 0.0.0.0
    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
    )
