"""检查脚本：查看 Qdrant 记忆、Chroma 向量库、迁移状态。

使用方式（先停掉服务）：
    .\\.venv\\Scripts\\activate
    python check_db.py
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

# 直接连 Qdrant / Chroma，不走 MemoryManager（避免加载 embedding 模型）
from qdrant_client import QdrantClient

from backend.config import settings
from backend.rag_engine import RAGEngine


def main() -> None:
    print("=" * 64)
    print(" AI 角色扮演聊天系统 · 数据库检查")
    print("=" * 64)

    # ── 1. 迁移状态（最重要） ──
    flag_path = Path(settings.memory_db_path) / ".migration_flags.json"
    print(f"\n【迁移状态】 {flag_path}")
    if flag_path.exists():
        import json
        flag = json.loads(flag_path.read_text(encoding="utf-8"))
        m = flag.get("admin_migration", {})
        if m.get("done"):
            print(f"  ✅ 已完成（不会再执行）")
            print(f"     admin: {m.get('admin_username', '?')}")
            print(f"     迁移条数: {m.get('migrated_count', '?')}")
            ts = m.get("migrated_at", 0)
            if ts:
                from datetime import datetime
                print(f"     迁移时间: {datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')}")
        else:
            print(f"  ⚠️  标记存在但未完成: {m}")
    else:
        print("  ⚠️  尚未生成迁移标记（首次启动会执行）")

    # ── 2. Qdrant ──
    qdrant = QdrantClient(path=str(Path(settings.memory_db_path) / "qdrant"))
    collections = {c.name for c in qdrant.get_collections().collections}
    print(f"\nQdrant 集合: {collections or '(空)'}")

    # 角色记忆
    if "role_memory" in collections:
        items, _ = qdrant.scroll(
            collection_name="role_memory", limit=10_000, with_payload=True
        )
        print(f"\n=== 角色记忆 ({len(items)} 条) ===")
        for i, p in enumerate(items[:5], 1):
            text = p.payload.get("text", "")
            print(f"  {i}. {text[:80]}{'...' if len(text) > 80 else ''}")
        if len(items) > 5:
            print(f"  ... 还有 {len(items) - 5} 条")

    # 用户记忆
    if "user_dialog" in collections:
        items, _ = qdrant.scroll(
            collection_name="user_dialog", limit=10_000, with_payload=True
        )
        print(f"\n=== 用户对话记忆 ({len(items)} 条) ===")

        # 按 user_id 聚合
        dist: dict = {}
        for p in items:
            meta = p.payload.get("metadata") or {}
            uid = meta.get("user_id", "(空)")
            dist.setdefault(uid, []).append(p)

        for uid, ps in sorted(dist.items(), key=lambda x: -len(x[1])):
            print(f"  👤 {uid}: {len(ps)} 条")
            for p in ps[:3]:
                text = p.payload.get("text", "")
                ts = meta.get("ts", 0) if (meta := p.payload.get("metadata") or {}) else 0
                from datetime import datetime
                tstr = (
                    datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")
                    if ts else "?"
                )
                print(f"      [{tstr}] {text[:60].replace(chr(10), ' / ')}...")
            if len(ps) > 3:
                print(f"      ... 还有 {len(ps) - 3} 条")
            print()

    # ── 3. Chroma ──
    print("=== Chroma 角色设定向量库 ===")
    try:
        rag = RAGEngine()
        print(f"  共 {rag.vector_count} 个片段")
        if rag.vector_count:
            sample = rag.vectorstore.similarity_search("你是谁", k=1)
            if sample:
                print(f"  示例片段: {sample[0].page_content[:120]}...")
    except Exception as e:
        print(f"  加载失败: {e}")

    # ── 4. 账号 ──
    users_file = Path(settings.memory_db_path) / "users.json"
    if users_file.exists():
        import json
        users = json.loads(users_file.read_text(encoding="utf-8")).get("users", [])
        print(f"\n=== 账号 ({len(users)} 个) ===")
        for u in users:
            role = "👑 超级管理员" if u["username"] == "路过而已doge" else \
                   "⭐ 管理员" if u["role"] == "admin" else "👤 用户"
            print(f"  {role}  {u['username']}")


if __name__ == "__main__":
    main()
