"""API 路由 + 引擎生命周期管理 + 鉴权。

v2.0+ 新增：
- 账号系统：登录 / 注册 / 当前用户信息
- 角色：user / admin。admin 拥有查看所有用户记忆 + 提升/撤销他人权限
- 鉴权：除 /api/auth/* 公开接口外，所有路由都需 Authorization: Bearer <token>

v2.1+ 新增：
- 密码（bcrypt 哈希 + token 内的 password_version 校验）
- 限流（slowapi：登录/注册/聊天/记忆接口分别限流）
- 改密码接口
- 公网模式 wipe 流程
- /memory/users 改 require_admin，/memory/{scope}/{id} 加 ownership 校验
"""

from __future__ import annotations

import json
import secrets
import string
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional

# 强制把 stdout/stderr 设成 UTF-8（Windows 上默认 GBK，碰到 ✓ ⚠ 之类非 GBK 字符会
# UnicodeEncodeError 直接挂掉 print，进而拖垮 _do_init）。reconfigure 是 Py3.7+ 接口。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from backend.auth import (
    ROLE_ADMIN,
    SUPER_ADMIN_USERNAME,
    generate_random_password,
    get_current_user,
    get_user_store,
    hash_password,
    init_user_store,
    is_super_admin,
    is_user_store_ready,
    make_token,
    require_admin,
    require_super_admin,
    validate_password,
    validate_username,
)
from backend.config import settings
from backend.llm_chain import ChatTurn, LLMChain
from backend.memory_manager import MemoryManager
from backend.rag_engine import RAGEngine
from backend.ratelimit import limiter, user_key_func


router = APIRouter()

# 全局引擎引用（懒加载）
rag_engine: Optional[RAGEngine] = None
memory_manager: Optional[MemoryManager] = None
llm_chain: Optional[LLMChain] = None

# 启动状态机
STATE = {
    "phase": "idle",
    "progress": "",
    "error": "",
    "ready": False,
    "started_at": 0.0,
    "ready_at": 0.0,
}
_state_lock = threading.Lock()

# 启动时创建的 admin 账号名（迁移所有旧记忆到这里）
ADMIN_USERNAME = "路过而已doge"


# ----------------- 启动 / 状态 -----------------

def _do_init() -> None:
    global rag_engine, memory_manager, llm_chain
    t0 = time.time()
    try:
        with _state_lock:
            STATE["phase"] = "loading"
            STATE["progress"] = "正在初始化账号系统…"
            STATE["started_at"] = t0

        # 1) 先初始化 user store（不依赖 embedding）
        memory_db_path = Path(settings.memory_db_path)
        memory_db_path.mkdir(parents=True, exist_ok=True)
        store = init_user_store(memory_db_path, env_secret=settings.auth_secret)

        # 2) 加载 RAG（必须在 wipe 前完成，因为 wipe 需要 memory_manager）
        with _state_lock:
            STATE["progress"] = "正在加载 RAG 引擎…"
        rag_engine = RAGEngine()

        # 3) 加载记忆管理器
        with _state_lock:
            STATE["progress"] = "正在加载记忆管理器…"
        memory_manager = MemoryManager()

        # 3.5) 公网模式首次启动：清空旧数据（一次性，由 .public_mode_wipe 标记防重）
        if settings.public_mode and not memory_manager.is_public_mode_wipe_done():
            with _state_lock:
                STATE["progress"] = "公网模式：清空旧账号和记忆…"
            users_before = store.wipe_all_users()
            # 备份 users.json
            users_path = memory_db_path / "users.json"
            if users_path.exists():
                backup = users_path.with_name(
                    f"users.json.bak-{int(time.time())}"
                )
                try:
                    users_path.rename(backup)
                    print(f"[API] 旧 users.json 已备份到 {backup.name}")
                except Exception:
                    pass
            dialog_count = memory_manager.wipe_user_dialogs()
            memory_manager.mark_public_mode_wipe_done()
            print(
                f"[API] ⚠️ 公网模式首次启动：已清空 {users_before} 个账号 "
                f"+ {dialog_count} 条对话记忆"
            )

        # 4) 首次启动时创建/找回 admin 账号
        if not store.has_user(ADMIN_USERNAME):
            pw = settings.super_admin_password
            if not pw:
                pw = generate_random_password(16)
                print(
                    f"[API] ⚠️ 公网模式：超管随机密码已生成 → {pw}"
                    f"（请立即登录后通过「修改密码」改成你自己的）"
                )
            store.create_user(
                ADMIN_USERNAME,
                password_hash=hash_password(pw),
                role=ROLE_ADMIN,
            )
            print(f"[API] 已自动创建管理员账号: {ADMIN_USERNAME!r}")
        else:
            # 已有账号：只修角色，不动密码
            u = store.get_user(ADMIN_USERNAME)
            if u and u["role"] != ROLE_ADMIN:
                store.update_user(ADMIN_USERNAME, role=ROLE_ADMIN)
                print(f"[API] 已将 {ADMIN_USERNAME!r} 提升为管理员")

        # 4.5) 修复 v1 升 v2 时漏掉 password_hash 的遗留账号 / v2 升 v3 时漏掉 password_view 的账号
        #      - 超管：用 .env 里的 SUPER_ADMIN_PASSWORD 补回（用户在 .env 配的）
        #      - 其他用户：随机一个新密码并打到日志（账号依然能登入，但原密码已不可恢复）
        #      - 同时把明文密码存到 password_view 字段，方便 admin 在启动器里查看
        for u in store.list_users():
            needs_hash = not u.get("password_hash")
            needs_view = not u.get("password_view")
            if not needs_hash and not needs_view:
                continue
            if u["username"] == ADMIN_USERNAME:
                pw = settings.super_admin_password
                if not pw:
                    pw = generate_random_password(16)
                    print(
                        f"[API] ⚠️ 超管账号无 hash，已生成随机密码 → {pw}"
                        f"（请立即登录并改密码）"
                    )
                else:
                    print(
                        f"[API] [OK] 已用 .env 里的 SUPER_ADMIN_PASSWORD 帮超管 "
                        f"{ADMIN_USERNAME!r} 补回密码 hash"
                    )
                # update_password 同时写 hash + view
                store.update_password(
                    u["username"], hash_password(pw), new_password_plain=pw
                )
            else:
                # 非超管：bcrypt 不可逆 → 没办法恢复原密码，只能重置成新的
                # 已经在 step 4.5 跑过的用户（has_hash=False）会到这里；
                # 之前升 v2 时已经被打过 hash 但忘了写 view 的（has_view=False）也到这里
                new_pw = generate_random_password(12)
                store.update_password(
                    u["username"], hash_password(new_pw), new_password_plain=new_pw
                )
                if needs_hash:
                    print(
                        f"[API] ⚠️ 账号 {u['username']!r} 原记录缺密码 hash，"
                        f"已生成新密码 → {new_pw}（登录后请尽快改密码）"
                    )
                else:
                    print(
                        f"[API] ⚠️ 账号 {u['username']!r} 缺 view 字段（v2 → v3 升级），"
                        f"无法恢复原密码，已重置为 → {new_pw}（登录后请尽快改密码）"
                    )

        # 5) 把所有 user_dialog 记忆迁移到 admin 账号（仅在非公网 wipe 之后）
        with _state_lock:
            STATE["progress"] = "正在迁移历史记忆到管理员账号…"
        migrated = memory_manager.migrate_dialogs_to_admin(ADMIN_USERNAME)
        if migrated:
            print(f"[API] 已将 {migrated} 条历史记忆迁给管理员 {ADMIN_USERNAME!r}")

        # 6) 初始化 LLM
        with _state_lock:
            STATE["progress"] = "正在初始化 LLM 链…"
        llm_chain = LLMChain()

        with _state_lock:
            STATE["phase"] = "ready"
            STATE["progress"] = "ready"
            STATE["ready"] = True
            STATE["ready_at"] = time.time()
        print(f"[API] 所有引擎就绪，耗时 {time.time() - t0:.1f}s")
    except Exception as e:  # pragma: no cover
        with _state_lock:
            STATE["phase"] = "failed"
            STATE["error"] = str(e)
        print(f"[API] 初始化失败: {e}")


def init_engines_async() -> None:
    """异步初始化：调用方立即返回，重型工作在后台线程。"""
    if STATE["phase"] in ("loading", "ready"):
        return
    t = threading.Thread(target=_do_init, name="engine-init", daemon=True)
    t.start()


def init_engines() -> None:
    _do_init()


def get_state() -> dict:
    with _state_lock:
        return dict(STATE)


# ----------------- 数据模型 -----------------

class Message(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str = Field(..., max_length=settings.max_message_length)
    role_name: Optional[str] = None
    history: Optional[List[Message]] = None
    stream: bool = False


class ChatResponse(BaseModel):
    reply: str
    role_name: str


class ResetRequest(BaseModel):
    user_id: Optional[str] = None


# ── v2.1+：拆 register / login，加 change-password ──
class RegisterRequest(BaseModel):
    username: str
    password: str


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class AuthResponse(BaseModel):
    token: str
    username: str
    role: str


class PromoteRequest(BaseModel):
    username: str


# ----------------- 内部助手 -----------------

def _ensure_ready() -> None:
    if not STATE["ready"]:
        raise HTTPException(
            status_code=503,
            detail=f"引擎尚未就绪：{STATE['progress'] or '排队中'}",
        )


def _gather_context(user_id: str, role_name: str, message: str, history):
    rag_docs = rag_engine.retrieve(message, max_chars=settings.rag_max_chars)
    rag_context = llm_chain.format_rag(rag_docs)

    role_hits = memory_manager.search_role_memory(
        message, limit=settings.role_memory_top_k
    )
    role_memory = llm_chain.format_memory(role_hits)

    user_hits = memory_manager.search_user_memory(
        message, user_id, limit=settings.user_memory_top_k
    )
    user_memory = llm_chain.format_memory(
        user_hits, max_chars=settings.user_memory_max_chars
    )

    chat_history = None
    if history:
        chat_history = [
            ChatTurn(role=m.role, content=m.content) for m in history
        ]
    return rag_context, role_memory, user_memory, chat_history


# ════════════════════════════════════════════════
#   鉴权（公开接口）
# ════════════════════════════════════════════════

@router.get("/status")
async def status():
    s = get_state()
    elapsed = 0.0
    if s["started_at"]:
        end = s["ready_at"] or time.time()
        elapsed = round(end - s["started_at"], 2)
    return {
        "phase": s["phase"],
        "progress": s["progress"],
        "ready": s["ready"],
        "error": s["error"],
        "elapsed_seconds": elapsed,
        "user_store_ready": is_user_store_ready(),
    }


@router.post("/auth/register", response_model=AuthResponse)
@limiter.limit(settings.register_rate_limit)
async def register(request: Request, req: RegisterRequest):
    """注册新账号。规则：账号名 ≤10 字符（v2.2+）、密码 ≥6 字符。"""
    if not is_user_store_ready():
        raise HTTPException(503, "服务尚未就绪")
    ok, err = validate_username(req.username)
    if not ok:
        raise HTTPException(400, err)
    ok, err = validate_password(req.password)
    if not ok:
        raise HTTPException(400, err)
    store = get_user_store()
    if store.has_user(req.username):
        raise HTTPException(409, "账号已存在")
    user = store.create_user(
        req.username,
        password_hash=hash_password(req.password),
        role="user",
        password_plain=req.password,  # 同步存 view 字段供 admin 查看
    )
    token = make_token(user["username"], user["role"], store.secret, user.get("password_version", 1))
    return AuthResponse(token=token, username=user["username"], role=user["role"])


@router.post("/auth/login", response_model=AuthResponse)
@limiter.limit(settings.login_rate_limit)
async def login(request: Request, req: LoginRequest):
    """登录已有账号。"""
    if not is_user_store_ready():
        raise HTTPException(503, "服务尚未就绪")
    ok, err = validate_username(req.username)
    if not ok:
        raise HTTPException(400, err)
    store = get_user_store()
    user = store.authenticate(req.username, req.password)
    if not user:
        # 不区分"账号不存在"和"密码错"，防枚举
        raise HTTPException(401, "账号或密码错误")
    store.update_user(req.username, last_login=int(time.time()))
    token = make_token(
        user["username"],
        user["role"],
        store.secret,
        user.get("password_version", 1),
    )
    return AuthResponse(token=token, username=user["username"], role=user["role"])


@router.get("/auth/me")
async def me(user: dict = Depends(get_current_user)):
    return user


@router.post("/auth/logout")
async def logout(user: dict = Depends(get_current_user)):
    """登出。前端只需要清除 localStorage 里的 token。"""
    return {"ok": True, "username": user["username"]}


@router.post("/auth/change-password")
async def change_password(
    req: ChangePasswordRequest,
    user: dict = Depends(get_current_user),
):
    """修改自己的密码。需要先验证旧密码。
    成功后所有该用户的旧 token 立即失效（password_version 校验）。
    """
    ok, err = validate_password(req.new_password)
    if not ok:
        raise HTTPException(400, err)
    store = get_user_store()
    authed = store.authenticate(user["username"], req.old_password)
    if not authed:
        raise HTTPException(401, "当前密码错误")
    updated = store.update_password(
        user["username"],
        hash_password(req.new_password),
        new_password_plain=req.new_password,  # 同步更新 view 字段
    )
    if not updated:
        raise HTTPException(500, "修改失败")
    return {
        "ok": True,
        "message": "密码已修改，请重新登录",
        "password_version": updated.get("password_version"),
    }


# ════════════════════════════════════════════════
#   聊天（需要登录）
# ════════════════════════════════════════════════

@router.post("/chat", response_model=ChatResponse)
@limiter.limit(settings.chat_rate_limit, key_func=user_key_func)
async def chat(
    request: Request,
    body: ChatRequest,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
):
    _ensure_ready()
    role_name = body.role_name or settings.character_name
    # 强制用登录账号作为 user_id，杜绝前端伪造
    user_id = user["username"]

    rag_context, role_memory, user_memory, history = _gather_context(
        user_id, role_name, body.message, body.history
    )

    reply = llm_chain.generate(
        role_name=role_name,
        rag_context=rag_context,
        role_memory=role_memory,
        user_memory=user_memory,
        user_input=body.message,
        history=history,
    )

    background.add_task(
        memory_manager.add_dialog_turn,
        user_id=user_id,
        user_msg=body.message,
        assistant_msg=reply,
    )

    return ChatResponse(reply=reply, role_name=role_name)


@router.post("/chat/stream")
@limiter.limit(settings.chat_rate_limit, key_func=user_key_func)
async def chat_stream(
    request: Request,
    body: ChatRequest,
    user: dict = Depends(get_current_user),
):
    _ensure_ready()
    role_name = body.role_name or settings.character_name
    user_id = user["username"]

    rag_context, role_memory, user_memory, history = _gather_context(
        user_id, role_name, body.message, body.history
    )

    def event_gen():
        collected: List[str] = []
        for chunk in llm_chain.generate_stream(
            role_name=role_name,
            rag_context=rag_context,
            role_memory=role_memory,
            user_memory=user_memory,
            user_input=body.message,
            history=history,
        ):
            collected.append(chunk)
            yield f"data: {json.dumps({'content': chunk}, ensure_ascii=False)}\n\n"

        full_reply = "".join(collected)
        try:
            memory_manager.add_dialog_turn(
                user_id=user_id,
                user_msg=body.message,
                assistant_msg=full_reply,
            )
        except Exception as e:
            print(f"[API] 记忆写入失败: {e}")
        yield f"data: {json.dumps({'done': True}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream")


# ════════════════════════════════════════════════
#   记忆（普通用户只能看自己，admin 可看全部）
# ════════════════════════════════════════════════

@router.get("/memory/role")
@limiter.limit(settings.memory_rate_limit, key_func=user_key_func)
async def list_role_memory(
    request: Request,
    order: str = "newest",
    user: dict = Depends(get_current_user),
):
    """角色核心记忆（全局共享）。"""
    _ensure_ready()
    items = memory_manager.list_role_memories(order=order)
    return {"items": items, "total": len(items)}


@router.get("/memory/user")
@limiter.limit(settings.memory_rate_limit, key_func=user_key_func)
async def list_user_memory(
    request: Request,
    user_id: Optional[str] = None,
    order: str = "newest",
    user: dict = Depends(get_current_user),
):
    """用户对话记忆。

    - 普通用户：忽略 user_id 参数，只能看自己的
    - admin：可以指定 user_id，user_id="__ALL__" 看所有人
    """
    _ensure_ready()
    if user["role"] == "admin":
        target = user_id or "__ALL__"
    else:
        target = user["username"]
    items = memory_manager.list_user_memories(target, order=order)
    return {"items": items, "total": len(items)}


@router.get("/memory/users")
@limiter.limit(settings.memory_rate_limit, key_func=user_key_func)
async def list_user_ids(request: Request, user: dict = Depends(require_admin)):
    """返回所有出现过的 user_id。仅 admin 可用。"""
    _ensure_ready()
    return {"users": memory_manager.list_user_ids()}


@router.get("/memory/stats")
@limiter.limit(settings.memory_rate_limit, key_func=user_key_func)
async def memory_stats(
    request: Request,
    user_id: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    _ensure_ready()
    if user["role"] == "admin":
        target = user_id or user["username"]
    else:
        target = user["username"]
    return memory_manager.stats(user_id=target)


@router.delete("/memory/{scope}/{memory_id}")
@limiter.limit(settings.memory_rate_limit, key_func=user_key_func)
async def delete_memory(
    request: Request,
    scope: str,
    memory_id: str,
    user: dict = Depends(get_current_user),
):
    """删除单条记忆。

    - 普通用户只能删自己的 user 记忆（v2.1+ 加了 ownership 校验）
    - admin 可以删 role 记忆 + 任何人的 user 记忆
    """
    _ensure_ready()
    if scope == "role":
        if user["role"] != "admin":
            raise HTTPException(403, "只有管理员能删除角色记忆")
        ok = memory_manager.delete_role_memory(memory_id)
    elif scope == "user":
        # v2.1+: 不再信任前端，校验 owner
        if user["role"] != "admin":
            owner = memory_manager.get_user_memory_owner(memory_id)
            if owner != user["username"]:
                raise HTTPException(403, "只能删除自己的记忆")
        ok = memory_manager.delete_user_memory(memory_id)
    else:
        raise HTTPException(400, "scope 必须是 role 或 user")
    if not ok:
        raise HTTPException(500, "删除失败")
    return {"ok": True, "id": memory_id}


# ════════════════════════════════════════════════
#   重置（普通用户只能重置自己，admin 可以重置任何人或角色）
# ════════════════════════════════════════════════

@router.post("/reset")
async def reset_memory(
    request: ResetRequest,
    user: dict = Depends(get_current_user),
):
    _ensure_ready()
    if request.user_id:
        if user["role"] != "admin" and request.user_id != user["username"]:
            raise HTTPException(403, "只能重置自己的记忆")
        count = memory_manager.reset_user_memories(request.user_id)
        return {"message": f"已重置用户 {request.user_id} 的 {count} 条记忆"}
    if user["role"] != "admin":
        raise HTTPException(403, "只有管理员能重置角色记忆")
    count = memory_manager.reset_role_memories()
    return {"message": f"已重置角色记忆（共清理 {count} 条）"}


# ════════════════════════════════════════════════
#   管理员控制台
# ════════════════════════════════════════════════

@router.get("/admin/migration-status")
async def admin_migration_status(user: dict = Depends(require_admin)):
    """返回迁移状态 + 当前用户记忆分布。admin 用作"自检"。"""
    _ensure_ready()
    return memory_manager.get_migration_status()


@router.get("/admin/users")
async def admin_list_users(user: dict = Depends(require_admin)):
    """列出所有账号 + 记忆数。仅 admin。

    返回的每个用户带：
    - `is_super_admin`：是否是唯一超级管理员
    - `memory_count`：该用户的对话记忆条数
    - `password`：明文密码（如果有 password_view 字段，否则为 None）
    - `has_password_view`：是否存了 view 字段

    ⚠️ 密码字段是 admin 面板用的，仅 admin 接口可读；前端不能给普通用户看到。
    """
    _ensure_ready()
    store = get_user_store()
    users = store.list_users()
    # 附加记忆数 + 是否 super admin + 解密 view 字段
    enriched = []
    for u in users:
        try:
            stats = memory_manager.stats(user_id=u["username"])
            mem_count = stats.get("user", 0)
        except Exception:
            mem_count = 0
        view_pw = store.get_viewable_password(u["username"])
        enriched.append({
            "username": u["username"],
            "role": u.get("role", "user"),
            "created_at": u.get("created_at", 0),
            "last_login": u.get("last_login"),
            "password_version": u.get("password_version", 0),
            "memory_count": mem_count,
            "is_super_admin": u["username"] == SUPER_ADMIN_USERNAME,
            "password": view_pw,                # 明文（admin 可看）
            "has_password_view": view_pw is not None,
        })
    # 排序：自己 → 超级管理员 → 普通管理员 → 普通用户 → 创建时间
    enriched.sort(key=lambda x: (
        0 if x["username"] == user["username"] else 1,
        0 if x["is_super_admin"] else (1 if x["role"] == "admin" else 2),
        x.get("created_at", 0),
    ))
    return {
        "users": enriched,
        "current_is_super": is_super_admin(user),
    }


class ResetPasswordRequest(BaseModel):
    username: str


@router.post("/admin/reset-password")
async def admin_reset_password(
    req: ResetPasswordRequest,
    user: dict = Depends(require_admin),
):
    """admin 重置某用户的密码为随机值。

    返回新的明文密码（只这一次返回，下次再查需要重新触发重置）。
    不允许重置超级管理员的密码——避免管理员误操作把自己锁出去。
    """
    _ensure_ready()
    ok, err = validate_username(req.username)
    if not ok:
        raise HTTPException(400, err)
    store = get_user_store()
    target = store.get_user(req.username)
    if not target:
        raise HTTPException(404, "账号不存在")
    if target["username"] == SUPER_ADMIN_USERNAME:
        raise HTTPException(400, "不能重置超级管理员的密码（请直接在 .env 改 SUPER_ADMIN_PASSWORD 然后下次启动会自动回填）")
    result = store.reset_password_to_random(req.username)
    if not result:
        raise HTTPException(500, "重置失败")
    new_pw, _updated = result
    return {
        "ok": True,
        "username": req.username,
        "new_password": new_pw,
        "message": f"已重置 {req.username} 的密码，新密码只返回一次",
    }


@router.post("/admin/promote")
async def admin_promote(
    req: PromoteRequest,
    user: dict = Depends(require_super_admin),
):
    """把普通用户提升为管理员。

    **仅「路过而已doge」可调用**。其他管理员无权提升/撤销他人权限。
    """
    if req.username == user["username"]:
        raise HTTPException(400, "不能修改自己的权限")
    ok, err = validate_username(req.username)
    if not ok:
        raise HTTPException(400, err)
    store = get_user_store()
    target = store.get_user(req.username)
    if not target:
        raise HTTPException(404, "账号不存在")
    if target["role"] == "admin":
        raise HTTPException(400, "该账号已是管理员")
    store.update_user(req.username, role="admin")
    return {"ok": True, "username": req.username, "role": "admin"}


@router.post("/admin/demote")
async def admin_demote(
    req: PromoteRequest,
    user: dict = Depends(require_super_admin),
):
    """把管理员降级为普通用户。**仅「路过而已doge」可调用**。"""
    if req.username == user["username"]:
        raise HTTPException(400, "不能修改自己的权限")
    store = get_user_store()
    target = store.get_user(req.username)
    if not target:
        raise HTTPException(404, "账号不存在")
    if target["role"] != "admin":
        raise HTTPException(400, "该账号不是管理员")
    if target["username"] == SUPER_ADMIN_USERNAME:
        raise HTTPException(400, "不能撤销超级管理员的权限")
    store.update_user(req.username, role="user")
    return {"ok": True, "username": req.username, "role": "user"}


# ════════════════════════════════════════════════
#   其他
# ════════════════════════════════════════════════

@router.get("/health")
async def health_check():
    s = get_state()
    return {
        "status": "healthy" if s["ready"] else s["phase"],
        "rag_initialized": rag_engine is not None,
        "memory_initialized": memory_manager is not None,
        "llm_initialized": llm_chain is not None,
        "ready": s["ready"],
        "progress": s["progress"],
    }


@router.get("/config")
async def get_config(user: dict = Depends(get_current_user)):
    return {
        "character_name": settings.character_name,
        "model_name": settings.model_name,
        "temperature": settings.temperature,
        "max_tokens": settings.max_tokens,
        "retrieve_k": settings.retrieve_k,
        "role_memory_top_k": settings.role_memory_top_k,
        "user_memory_top_k": settings.user_memory_top_k,
    }
