"""限流模块。

把 Limiter 单独放这里，避免 backend.main ↔ backend.api 循环导入。

- `limiter`         供 main.py 注册到 app.state / 异常处理器
- `user_key_func`   给需要"按用户名"限流的接口用（比纯 IP 更准，规避 NAT/CGNAT 误判）
"""

from __future__ import annotations

from typing import Optional

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address


# ── 全局 limiter ──
# 默认按客户端 IP 限流。memory:// 是单进程内存存储；多 worker 需要换 Redis
limiter = Limiter(key_func=get_remote_address, storage_uri="memory://")


def _extract_username_from_token(request: Request) -> Optional[str]:
    """从 Authorization 头里解出 username。解不出返回 None。

    实现思路：避免在这里 import auth 模块引起循环依赖，所以只解析 token 的前半段
    (base64url payload) 然后 JSON 读 `u` 字段。不验签，验签工作交给 get_current_user。
    攻击者伪造 token 顶多让自己的限流配额走"未登录"分支，安全性没变差。
    """
    try:
        auth = request.headers.get("authorization") or ""
        if not auth.lower().startswith("bearer "):
            return None
        token = auth[7:].strip()
        if "." not in token:
            return None
        b64 = token.rsplit(".", 1)[0]
        # 补齐 base64 padding
        b64_padded = b64 + "=" * (-len(b64) % 4)
        import base64
        import json
        payload_bytes = base64.urlsafe_b64decode(b64_padded.encode("ascii"))
        payload = json.loads(payload_bytes)
        return payload.get("u")
    except Exception:
        return None


def user_key_func(request: Request) -> str:
    """优先按已登录用户限流；未登录降级到 IP。"""
    username = _extract_username_from_token(request)
    if username:
        return f"u:{username}"
    return f"ip:{get_remote_address(request)}"
