"""账号系统：账号管理 + 会话 token + FastAPI 权限依赖。

设计原则：
- 持久化：账号存 memory_db/users.json，secret 存 memory_db/.auth_secret
- 签名 token：HMAC-SHA256，前端存 localStorage，每次请求带 Authorization: Bearer
- 角色：user / admin。admin 拥有查看所有用户记忆 + 提升他人权限
- 账号名校验：≤10 字符（v2.2+，汉字/字母/数字各算 1）、不允许任何空白
- 密码（v2.1+）：bcrypt 哈希，最少 6 位；token 载荷里带 password_version，改密码后旧 token 立即失效
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import bcrypt
from fastapi import Depends, Header, HTTPException


# ── 规则常量 ──
MAX_USERNAME_LENGTH = 10
MIN_PASSWORD_LENGTH = 6
MAX_PASSWORD_LENGTH = 64
TOKEN_TTL_SECONDS = 7 * 24 * 3600
BCRYPT_ROUNDS = 12
ROLE_USER = "user"
ROLE_ADMIN = "admin"
# 用于密码可读存储的 HMAC key 派生（与 token 签名 key 域分离）
_VIEW_KEY_DOMAIN = b"ai-chat-demo2:password-view:v1"

# 唯一拥有"授予/撤销管理员"权限的账号。改名请同步修改本常量。
SUPER_ADMIN_USERNAME = "路过而已doge"

# 匹配"一个合法字符"——汉字、字母、数字
USERNAME_CHAR_RX = re.compile(r"[一-鿿A-Za-z0-9]")
# 禁止任何空白（空格、tab、换行等）
WHITESPACE_RX = re.compile(r"\s")


# ── 全局单例 ──
_user_store: Optional["UserStore"] = None


# ── 账号名校验 ──

def validate_username(name: str) -> Tuple[bool, str]:
    """校验账号名。返回 (ok, error_message)。"""
    if name is None:
        return False, "账号不能为空"
    if not isinstance(name, str):
        return False, "账号格式错误"
    if not name:
        return False, "账号不能为空"
    if name != name.strip():
        return False, "账号首尾不能有空白"
    if WHITESPACE_RX.search(name):
        return False, "账号不能包含空格或其他空白字符"
    length = len(USERNAME_CHAR_RX.findall(name))
    if length == 0:
        return False, "账号必须包含至少一个汉字、字母或数字"
    if length > MAX_USERNAME_LENGTH:
        return (
            False,
            f"账号长度不能超过 {MAX_USERNAME_LENGTH} 个字符"
            "（汉字、字母、数字各算 1）",
        )
    return True, ""


def username_char_count(name: str) -> int:
    """统计账号的'字符数'（汉字/字母/数字各算 1），用于前端实时显示。"""
    return len(USERNAME_CHAR_RX.findall(name or ""))


# ── 密码工具（v2.1+） ──

def validate_password(pw: str) -> Tuple[bool, str]:
    """校验密码。返回 (ok, error_message)。"""
    if not pw or not isinstance(pw, str):
        return False, "密码不能为空"
    if WHITESPACE_RX.search(pw):
        return False, "密码不能包含空格或其他空白字符"
    if len(pw) < MIN_PASSWORD_LENGTH:
        return False, f"密码至少需要 {MIN_PASSWORD_LENGTH} 个字符"
    if len(pw) > MAX_PASSWORD_LENGTH:
        return False, f"密码不能超过 {MAX_PASSWORD_LENGTH} 个字符"
    return True, ""


def hash_password(pw: str) -> str:
    """bcrypt 哈希密码。结果是 ASCII-safe 的字符串。"""
    return bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode("ascii")


def verify_password(pw: str, password_hash: str) -> bool:
    """bcrypt 验签。"""
    try:
        return bcrypt.checkpw(pw.encode("utf-8"), password_hash.encode("ascii"))
    except Exception:
        return False


def generate_random_password(length: int = 16) -> str:
    """生成随机密码（用于公网模式超管初始密码）。"""
    alphabet = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


# ── 可读密码加密（用 auth secret 派生 key，纯 stdlib） ──

def _derive_view_key(secret: bytes) -> bytes:
    """把 token 签名用的 32 字节 secret 派生成 view 加密用的 key。

    用 HMAC-SHA256 当 KDF，固定 domain string，避免和 token 签名共用一个 key。
    """
    return hmac.new(secret, _VIEW_KEY_DOMAIN, hashlib.sha256).digest()


def encrypt_viewable_password(plain: str, secret: bytes) -> str:
    """把明文密码用 secret 加密成 base64 token（admin 可逆读）。

    scheme: base64( nonce(16) || ciphertext || tag(16) )
    - keystream = SHA256(nonce || counter(4) || key)，每个字节取 [0]
    - tag = HMAC-SHA256(key, nonce || ciphertext)[:16]
    - 不用 AES，纯 stdlib 足够；缺点是慢 + keystream 是确定性的，但 admin-only
      view 场景下足够。
    """
    if not isinstance(plain, str):
        plain = str(plain)
    key = _derive_view_key(secret)
    nonce = os.urandom(16)
    plain_bytes = plain.encode("utf-8")
    ct = bytearray(len(plain_bytes))
    for i, b in enumerate(plain_bytes):
        ks = hashlib.sha256(nonce + i.to_bytes(4, "big") + key).digest()[0]
        ct[i] = b ^ ks
    tag = hmac.new(key, nonce + bytes(ct), hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(nonce + bytes(ct) + tag).decode("ascii")


def decrypt_viewable_password(token: str, secret: bytes) -> Optional[str]:
    """解密 token。失败或被篡改返回 None。"""
    try:
        data = base64.urlsafe_b64decode(token.encode("ascii"))
        if len(data) < 16 + 16:
            return None
        nonce, ct, tag = data[:16], data[16:-16], data[-16:]
        key = _derive_view_key(secret)
        expected = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(tag, expected):
            return None
        plain = bytearray(len(ct))
        for i, b in enumerate(ct):
            ks = hashlib.sha256(nonce + i.to_bytes(4, "big") + key).digest()[0]
            plain[i] = b ^ ks
        return bytes(plain).decode("utf-8")
    except Exception:
        return None


# ── UserStore ──

class UserStore:
    """基于 JSON 文件的账号存储。线程安全。"""

    def __init__(self, path: Path, secret: bytes) -> None:
        self.path = path
        self.secret = secret
        self._lock = threading.Lock()
        self.data: Dict[str, Any] = self._load()
        self._migrate()

    def _load(self) -> Dict[str, Any]:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"users": [], "version": 1}

    def _migrate(self) -> None:
        """旧 v1 数据补 password_version 字段（v2.1+）+ v3 加 password_view 字段。"""
        for u in self.data.get("users", []):
            u.setdefault("password_version", 0)
            u.setdefault("password_view", None)  # v3+ 可读密码存储位
        if self.data.get("version", 1) < 3:
            self.data["version"] = 3
            self._save()

    def _save(self) -> None:
        with self._lock:
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    # ── 查询 ──

    def has_user(self, username: str) -> bool:
        return any(u["username"] == username for u in self.data["users"])

    def get_user(self, username: str) -> Optional[Dict[str, Any]]:
        for u in self.data["users"]:
            if u["username"] == username:
                return u
        return None

    def list_users(self) -> List[Dict[str, Any]]:
        return list(self.data["users"])

    # ── 写入 ──

    def create_user(
        self,
        username: str,
        password_hash: str,
        role: str = ROLE_USER,
        password_plain: Optional[str] = None,
    ) -> Dict[str, Any]:
        user: Dict[str, Any] = {
            "username": username,
            "password_hash": password_hash,
            "password_version": 1,
            "role": role,
            "created_at": int(time.time()),
            "last_login": None,
        }
        if password_plain is not None:
            user["password_view"] = encrypt_viewable_password(password_plain, self.secret)
        else:
            user["password_view"] = None
        self.data["users"].append(user)
        self._save()
        return user

    def update_user(self, username: str, **kwargs: Any) -> Optional[Dict[str, Any]]:
        for u in self.data["users"]:
            if u["username"] == username:
                u.update(kwargs)
                self._save()
                return u
        return None

    def delete_user(self, username: str) -> bool:
        before = len(self.data["users"])
        self.data["users"] = [
            u for u in self.data["users"] if u["username"] != username
        ]
        if len(self.data["users"]) < before:
            self._save()
            return True
        return False

    # ── 密码（v2.1+） ──

    def update_password(
        self,
        username: str,
        new_password_hash: str,
        new_password_plain: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """改密码：更新 hash + 递增 password_version → 旧 token 立即失效。

        同时把明文密码用 secret 加密存到 password_view 字段，方便 admin 查看。
        不传 new_password_plain 时只动 hash（兼容老路径）。
        """
        for u in self.data["users"]:
            if u["username"] == username:
                u["password_hash"] = new_password_hash
                u["password_version"] = int(u.get("password_version", 0)) + 1
                if new_password_plain is not None:
                    u["password_view"] = encrypt_viewable_password(new_password_plain, self.secret)
                self._save()
                return u
        return None

    def reset_password_to_random(
        self, username: str, length: int = 12,
    ) -> Optional[Tuple[str, Dict[str, Any]]]:
        """管理员重置某个用户的密码为随机值，返回 (明文新密码, 用户记录)。"""
        user = self.get_user(username)
        if not user:
            return None
        new_pw = generate_random_password(length)
        new_hash = hash_password(new_pw)
        updated = self.update_password(username, new_hash, new_password_plain=new_pw)
        if not updated:
            return None
        return new_pw, updated

    def get_viewable_password(self, username: str) -> Optional[str]:
        """解密返回用户的明文密码。没有存 view 字段就返回 None。"""
        user = self.get_user(username)
        if not user:
            return None
        token = user.get("password_view")
        if not token:
            return None
        return decrypt_viewable_password(token, self.secret)

    def authenticate(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        """校验用户名 + 密码。返回用户字典或 None（不区分"账号不存在"和"密码错"，防枚举）。"""
        user = self.get_user(username)
        if not user:
            return None
        if not verify_password(password, user.get("password_hash", "")):
            return None
        return user

    def wipe_all_users(self) -> int:
        """清空所有账号（公网模式首次启动用）。返回原账号数。"""
        before = len(self.data.get("users", []))
        self.data["users"] = []
        self._save()
        return before


# ── Token 签发 / 验签 ──

def make_token(username: str, role: str, secret: bytes, password_version: int = 0) -> str:
    """生成 HMAC 签名的 token。

    格式: <base64url(payload)>.<hex(hmac_sha256)>

    payload 含 `pv` 字段（password_version），用于改密码后立即吊销旧 token。
    """
    payload = {
        "u": username,
        "r": role,
        "pv": password_version,
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    payload_bytes = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    sig = hmac.new(secret, payload_bytes, hashlib.sha256).hexdigest()
    b64 = base64.urlsafe_b64encode(payload_bytes).decode("ascii").rstrip("=")
    return f"{b64}.{sig}"


def verify_token(token: str, secret: bytes) -> Optional[Dict[str, Any]]:
    """验签并解码 token。失败/过期返回 None。"""
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.rsplit(".", 1)
        # 补齐 base64 padding
        b64_padded = b64 + "=" * (-len(b64) % 4)
        payload_bytes = base64.urlsafe_b64decode(b64_padded.encode("ascii"))
        expected = hmac.new(secret, payload_bytes, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(payload_bytes)
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


# ── 初始化 / FastAPI 集成 ──

def init_user_store(
    memory_db_path: Path, env_secret: Optional[str] = None
) -> UserStore:
    """初始化全局 user store。第一次启动会生成 secret 并写盘。"""
    global _user_store
    secret_file = memory_db_path / ".auth_secret"
    if env_secret:
        secret = env_secret.encode("utf-8")
    elif secret_file.exists():
        secret = secret_file.read_bytes()
    else:
        secret = secrets.token_bytes(32)
        secret_file.write_bytes(secret)
        try:
            secret_file.chmod(0o600)
        except Exception:
            pass

    users_file = memory_db_path / "users.json"
    _user_store = UserStore(users_file, secret)
    return _user_store


def get_user_store() -> UserStore:
    if _user_store is None:
        raise RuntimeError("UserStore 尚未初始化")
    return _user_store


def is_user_store_ready() -> bool:
    return _user_store is not None


async def get_current_user(
    authorization: Optional[str] = Header(None),
) -> Dict[str, str]:
    """FastAPI 依赖：从 Authorization 头提取当前用户。

    返回 {"username": str, "role": str}。

    校验内容：
    1. Bearer token 存在
    2. HMAC 签名合法
    3. 未过期
    4. token 里的 role == 当前账号 role（防提权后旧 token 还能用）
    5. token 里的 password_version == 当前账号 password_version（防改密码后旧 token 还能用）
    """
    if not is_user_store_ready():
        raise HTTPException(503, "服务尚未就绪")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "未登录或登录已过期")
    token = authorization[7:]
    store = get_user_store()
    payload = verify_token(token, store.secret)
    if not payload:
        raise HTTPException(401, "登录已过期，请重新登录")
    user = store.get_user(payload["u"])
    if not user:
        raise HTTPException(401, "账号不存在或已被删除")
    if user["role"] != payload["r"]:
        # 权限在 token 有效期内被修改
        raise HTTPException(401, "权限已变更，请重新登录")
    if int(user.get("password_version", 0)) != int(payload.get("pv", 0)):
        # 密码在 token 有效期内被修改
        raise HTTPException(401, "密码已修改，请重新登录")
    return {"username": user["username"], "role": user["role"]}


async def require_admin(
    user: Dict[str, str] = Depends(get_current_user),
) -> Dict[str, str]:
    """FastAPI 依赖：要求 admin 角色。"""
    if user.get("role") != ROLE_ADMIN:
        raise HTTPException(403, "需要管理员权限")
    return user


async def require_super_admin(
    user: Dict[str, str] = Depends(get_current_user),
) -> Dict[str, str]:
    """FastAPI 依赖：要求是唯一超级管理员（默认「路过而已doge」）。"""
    if user.get("username") != SUPER_ADMIN_USERNAME:
        raise HTTPException(
            403,
            f"仅「{SUPER_ADMIN_USERNAME}」拥有此权限",
        )
    return user


def is_super_admin(user: Dict[str, str]) -> bool:
    """便捷判断：当前用户是否是超级管理员。"""
    return user.get("username") == SUPER_ADMIN_USERNAME
