"""记忆管理模块（直连 Qdrant 版本）。

相对原 mem0 实现的优化：
1. 不再依赖 mem0ai 库，直接用 qdrant-client 操作向量库。
2. 启动时角色设定"批量直存"，**不调用 LLM 抽取 facts**。
3. 用户对话"原样存储"，按时间衰减 + 向量相似度检索最近最相关的 N 条。
4. 增加"重要度评分"，根据用户消息中出现的关键词（永远/讨厌/喜欢/记住 等）动态打分。
5. 检索时返回的是"真实对话片段"而不是 LLM 总结的 facts，AI 看到的上下文更准确。
6. 增加过期清理机制，限制单用户最多保留 N 条记忆，防止无限膨胀。
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from backend.config import settings
from backend.embedding import get_embeddings


# 角色集合名
ROLE_COLLECTION = "role_memory"
# 用户对话集合名
DIALOG_COLLECTION = "user_dialog"
# 向量维度（paraphrase-multilingual-MiniLM-L12-v2 = 384）
VECTOR_DIM = 384


# 中文里"重要"信号词，出现则上调记忆权重
_IMPORTANCE_HINTS = [
    r"永远", r"一定", r"记住", r"重要",
    r"喜欢", r"讨厌", r"不喜欢", r"爱",
    r"不喜欢吃", r"过敏", r"我的名字",
    r"我是", r"我住在", r"我在学", r"我在做",
    r"生日", r"纪念日",
]
_IMPORTANCE_RX = re.compile("|".join(_IMPORTANCE_HINTS))


@dataclass
class MemoryHit:
    """单条记忆检索结果。"""
    text: str
    score: float
    metadata: Dict[str, Any] = field(default_factory=dict)


class MemoryManager:
    """薄薄一层 Qdrant 封装。"""

    def __init__(self) -> None:
        memory_db_path = Path(settings.memory_db_path)
        memory_db_path.mkdir(parents=True, exist_ok=True)
        (memory_db_path / "qdrant").mkdir(parents=True, exist_ok=True)

        self.agent_id = f"{settings.character_name}_agent"
        self.embeddings = get_embeddings()

        # 启动 Qdrant 本地持久化模式
        self.client = QdrantClient(path=str(memory_db_path / "qdrant"))
        self._ensure_collections()

        # 角色核心设定只在"首次启动或配置变更"时写入
        self._initialize_character_memory()
        print("[Memory] 初始化完成（直连 Qdrant，0 LLM 调用）")

    # ----------------- 集合管理 -----------------

    def _ensure_collections(self) -> None:
        existing = {c.name for c in self.client.get_collections().collections}
        for name in [ROLE_COLLECTION, DIALOG_COLLECTION]:
            if name not in existing:
                self.client.create_collection(
                    collection_name=name,
                    vectors_config=qmodels.VectorParams(
                        size=VECTOR_DIM, distance=qmodels.Distance.COSINE
                    ),
                    optimizers_config=qmodels.OptimizersConfigDiff(
                        default_segment_number=2,
                    ),
                )
                print(f"[Memory] 创建集合 {name}")

    # ----------------- 角色设定 -----------------

    def _initialize_character_memory(self) -> None:
        """启动时把 character_settings.json 一次性直存为角色记忆。

        关键改动：不再调 LLM 抽取，而是用规则的 metadata 标记后整段存储。
        已经存过的设定通过内容比对去重，避免重启时无限追加。
        """
        settings_file = Path(settings.character_settings_file)
        if not settings_file.exists():
            print(f"[Memory] 角色核心设定文件不存在: {settings_file}")
            return

        data = json.loads(settings_file.read_text(encoding="utf-8"))
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict) and "memories" in data:
            items = data["memories"]
        else:
            items = []

        existing_texts = self._existing_role_texts()
        to_add: List[Dict[str, Any]] = []
        for item in items:
            if isinstance(item, dict) and "memory" in item:
                text = item["memory"].strip()
                meta = item.get("metadata", {})
            elif isinstance(item, str):
                text = item.strip()
                meta = {}
            else:
                continue
            if not text or text in existing_texts:
                continue
            to_add.append({"text": text, "metadata": meta})

        if not to_add:
            print(
                f"[Memory] 角色核心设定已存在 {len(existing_texts)} 条，无需重新写入"
            )
            return

        self._bulk_insert_role(to_add)
        print(
            f"[Memory] 新增 {len(to_add)} 条角色核心设定"
            f"（已有 {len(existing_texts)} 条）"
        )

    def _existing_role_texts(self) -> set:
        result = self.client.scroll(
            collection_name=ROLE_COLLECTION,
            limit=10_000,
            with_payload=True,
            with_vectors=False,
        )[0]
        return {
            p.payload.get("text", "")
            for p in result
            if p.payload.get("text")
        }

    def _bulk_insert_role(self, items: List[Dict[str, Any]]) -> None:
        texts = [it["text"] for it in items]
        vectors = self.embeddings.embed_documents(texts)
        points = [
            qmodels.PointStruct(
                id=str(uuid.uuid4()),
                vector=v,
                payload={
                    "text": t,
                    "metadata": m,
                    "agent_id": self.agent_id,
                    "ts": int(time.time()),
                },
            )
            for t, v, m in zip(texts, vectors, [it["metadata"] for it in items])
        ]
        self.client.upsert(collection_name=ROLE_COLLECTION, points=points, wait=True)

    # ----------------- 用户对话 -----------------

    def add_user_memory(
        self,
        user_id: str,
        text: str,
        metadata: Optional[Dict[str, Any]] = None,
        importance: Optional[float] = None,
    ) -> None:
        """写入一条用户对话记忆。完全本地操作，0 LLM 调用。

        importance 默认根据关键词自动打分（0~1）。
        """
        if not text.strip():
            return
        meta = dict(metadata or {})
        meta.setdefault("user_id", user_id)
        meta.setdefault("ts", int(time.time()))

        if importance is None:
            importance = self._estimate_importance(text)

        vector = self.embeddings.embed_query(text)
        point = qmodels.PointStruct(
            id=str(uuid.uuid4()),
            vector=vector,
            payload={
                "text": text,
                "importance": importance,
                "metadata": meta,
                "ts": meta["ts"],
            },
        )
        self.client.upsert(
            collection_name=DIALOG_COLLECTION, points=[point], wait=False
        )

    def add_dialog_turn(
        self,
        user_id: str,
        user_msg: str,
        assistant_msg: str,
    ) -> None:
        """把"用户→助手"一个完整回合压成一条记忆。

        实际检索时，更长的上下文能帮助 LLM 还原当时的对话。
        """
        dialog_text = f"用户：{user_msg}\n{settings.character_name}：{assistant_msg}"
        importance = self._estimate_importance(user_msg)
        self.add_user_memory(
            user_id=user_id,
            text=dialog_text,
            metadata={"type": "dialog"},
            importance=importance,
        )
        self._maybe_prune(user_id)

    def _estimate_importance(self, text: str) -> float:
        if _IMPORTANCE_RX.search(text):
            return 0.9
        if len(text) > 80:
            return 0.5
        return 0.3

    def _maybe_prune(self, user_id: str) -> None:
        """每个用户最多保留 MAX_USER_MEMORIES 条，超出按重要性 + 时间裁剪。"""
        max_keep = settings.max_user_memories
        result = self.client.scroll(
            collection_name=DIALOG_COLLECTION,
            scroll_filter=qmodels.Filter(
                must=[
                    qmodels.FieldCondition(
                        key="metadata.user_id",
                        match=qmodels.MatchValue(value=user_id),
                    )
                ]
            ),
            limit=10_000,
            with_payload=True,
            with_vectors=False,
        )[0]
        if len(result) <= max_keep:
            return
        scored = sorted(
            result,
            key=lambda p: (
                float(p.payload.get("importance", 0.3)),
                int(p.payload.get("ts", 0)),
            ),
        )
        to_delete = scored[: len(result) - max_keep]
        if to_delete:
            self.client.delete(
                collection_name=DIALOG_COLLECTION,
                points_selector=qmodels.PointIdsList(
                    points=[p.id for p in to_delete]
                ),
            )

    # ----------------- 检索 -----------------

    def search_role_memory(self, query: str, limit: int = 3) -> List[MemoryHit]:
        return self._search(
            collection=ROLE_COLLECTION,
            query=query,
            limit=limit,
            extra_filter=None,
        )

    def search_user_memory(
        self, query: str, user_id: str, limit: int = 2
    ) -> List[MemoryHit]:
        flt = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="metadata.user_id",
                    match=qmodels.MatchValue(value=user_id),
                )
            ]
        )
        return self._search(
            collection=DIALOG_COLLECTION,
            query=query,
            limit=limit,
            extra_filter=flt,
        )

    def _search(
        self,
        collection: str,
        query: str,
        limit: int,
        extra_filter: Optional[qmodels.Filter],
    ) -> List[MemoryHit]:
        if not query.strip():
            return []
        try:
            vector = self.embeddings.embed_query(query)
            hits = self.client.search(
                collection_name=collection,
                query_vector=vector,
                limit=limit,
                query_filter=extra_filter,
                with_payload=True,
            )
            return [
                MemoryHit(
                    text=h.payload.get("text", ""),
                    score=float(h.score),
                    metadata=h.payload.get("metadata", {}),
                )
                for h in hits
            ]
        except Exception as e:
            print(f"[Memory] 检索失败 ({collection}): {str(e)[:80]}")
            return []

    # ----------------- 维护接口 -----------------

    def get_all_role_memories(self) -> List[Dict[str, Any]]:
        result = self.client.scroll(
            collection_name=ROLE_COLLECTION,
            limit=10_000,
            with_payload=True,
            with_vectors=False,
        )[0]
        return [
            {
                "id": p.id,
                "memory": p.payload.get("text", ""),
                "metadata": p.payload.get("metadata", {}),
            }
            for p in result
        ]

    def get_all_user_memories(self, user_id: str) -> List[Dict[str, Any]]:
        result = self.client.scroll(
            collection_name=DIALOG_COLLECTION,
            scroll_filter=qmodels.Filter(
                must=[
                    qmodels.FieldCondition(
                        key="metadata.user_id",
                        match=qmodels.MatchValue(value=user_id),
                    )
                ]
            ),
            limit=10_000,
            with_payload=True,
            with_vectors=False,
        )[0]
        return [
            {
                "id": p.id,
                "memory": p.payload.get("text", ""),
                "importance": p.payload.get("importance", 0.0),
                "metadata": p.payload.get("metadata", {}),
            }
            for p in result
        ]

    def reset_role_memories(self) -> int:
        count = self.client.count(collection_name=ROLE_COLLECTION).count
        self.client.delete_collection(collection_name=ROLE_COLLECTION)
        self._ensure_collections()
        self._initialize_character_memory()
        return count

    def reset_user_memories(self, user_id: str) -> int:
        result = self.client.scroll(
            collection_name=DIALOG_COLLECTION,
            scroll_filter=qmodels.Filter(
                must=[
                    qmodels.FieldCondition(
                        key="metadata.user_id",
                        match=qmodels.MatchValue(value=user_id),
                    )
                ]
            ),
            limit=10_000,
            with_payload=True,
            with_vectors=False,
        )[0]
        if not result:
            return 0
        self.client.delete(
            collection_name=DIALOG_COLLECTION,
            points_selector=qmodels.PointIdsList(points=[p.id for p in result]),
        )
        return len(result)

    # ----------------- 单条删除 / 维护 -----------------

    def delete_role_memory(self, memory_id: str) -> bool:
        """按 ID 精确删除一条角色记忆。"""
        try:
            self.client.delete(
                collection_name=ROLE_COLLECTION,
                points_selector=qmodels.PointIdsList(points=[memory_id]),
            )
            print(f"[Memory] 删除角色记忆: {memory_id}")
            return True
        except Exception as e:
            print(f"[Memory] 删除角色记忆失败: {e}")
            return False

    def delete_user_memory(self, memory_id: str) -> bool:
        """按 ID 精确删除一条用户对话记忆。"""
        try:
            self.client.delete(
                collection_name=DIALOG_COLLECTION,
                points_selector=qmodels.PointIdsList(points=[memory_id]),
            )
            print(f"[Memory] 删除用户记忆: {memory_id}")
            return True
        except Exception as e:
            print(f"[Memory] 删除用户记忆失败: {e}")
            return False

    # ----------------- 前端面板用：带排序的获取 -----------------

    def list_role_memories(self, order: str = "newest") -> List[Dict[str, Any]]:
        """返回所有角色记忆，按 ts / importance 排序。"""
        result = self.client.scroll(
            collection_name=ROLE_COLLECTION,
            limit=10_000,
            with_payload=True,
            with_vectors=False,
        )[0]
        items = [
            {
                "id": p.id,
                "text": p.payload.get("text", ""),
                "category": (p.payload.get("metadata") or {}).get("category", ""),
                "importance": (p.payload.get("metadata") or {}).get(
                    "importance", ""
                ),
                "ts": int(p.payload.get("ts", 0)),
            }
            for p in result
        ]
        return self._sort_memories(items, order)

    def list_user_memories(
        self, user_id: str, order: str = "newest"
    ) -> List[Dict[str, Any]]:
        """返回某用户的所有对话记忆，按 ts / importance 排序。

        user_id == "__ALL__" 时返回所有用户的记忆（用于前端跨用户查看）。
        """
        scroll_kwargs = dict(
            collection_name=DIALOG_COLLECTION,
            limit=10_000,
            with_payload=True,
            with_vectors=False,
        )
        if user_id and user_id != "__ALL__":
            scroll_kwargs["scroll_filter"] = qmodels.Filter(
                must=[
                    qmodels.FieldCondition(
                        key="metadata.user_id",
                        match=qmodels.MatchValue(value=user_id),
                    )
                ]
            )
        result = self.client.scroll(**scroll_kwargs)[0]
        items = [
            {
                "id": p.id,
                "user_id": p.payload.get("metadata", {}).get("user_id", ""),
                "text": p.payload.get("text", ""),
                "importance": float(p.payload.get("importance", 0.0)),
                "ts": int(p.payload.get("ts", 0)),
            }
            for p in result
        ]
        return self._sort_memories(items, order)

    @staticmethod
    def _sort_memories(items: List[Dict[str, Any]], order: str) -> List[Dict[str, Any]]:
        if order == "importance":
            return sorted(
                items,
                key=lambda x: (
                    -(_importance_to_num(x.get("importance", 0))),
                    -x.get("ts", 0),
                ),
            )
        # 默认按时间倒序
        return sorted(items, key=lambda x: -x.get("ts", 0))

    def stats(self, user_id: Optional[str] = None) -> Dict[str, int]:
        """返回总数统计。"""
        role = self.client.count(collection_name=ROLE_COLLECTION).count
        user = 0
        if user_id:
            user = self.client.count(
                collection_name=DIALOG_COLLECTION,
                count_filter=qmodels.Filter(
                    must=[
                        qmodels.FieldCondition(
                            key="metadata.user_id",
                            match=qmodels.MatchValue(value=user_id),
                        )
                    ]
                ),
            ).count
        return {"role": role, "user": user}

    # ----------------- 数据迁移 -----------------

    def migrate_dialogs_to_admin(self, admin_username: str) -> int:
        """把所有 user_dialog 记录都改名为指定 admin 用户。

        关键约束（防"再次启动把用户记忆全合并给 admin"事故）：
        1. **幂等**：写 `memory_db/.migration_flags.json` 标记，完成后只读一次就跳过
        2. **保留原 user_id**：迁移时同时把原始 user_id 写到 `metadata.original_user_id` 字段
        3. **不影响现有用户**：标记一旦写入，永远跳过 — 即使后续新建了其他用户账号
        """
        # 1) 标记检查：已完成则直接返回
        if self.is_admin_migration_done():
            flag = self._load_migration_flags().get("admin_migration", {})
            print(
                f"[Memory] 迁移已完成（{flag.get('migrated_at', '?')}"
                f" → {flag.get('admin_username', '?')!r}, "
                f"共 {flag.get('migrated_count', 0)} 条），跳过"
            )
            return 0

        points, _ = self.client.scroll(
            collection_name=DIALOG_COLLECTION,
            limit=10_000,
            with_payload=True,
            with_vectors=True,
        )

        # 2) 没有任何记录也要写标记，免得每次启动都扫
        if not points:
            print("[Memory] 没有对话记忆需要迁移")
            self._save_migration_flags(
                {
                    "admin_migration": {
                        "done": True,
                        "admin_username": admin_username,
                        "migrated_count": 0,
                        "migrated_at": int(time.time()),
                    }
                }
            )
            return 0

        new_points = []
        changed = 0
        for p in points:
            old_meta = p.payload.get("metadata", {}) or {}
            old_uid = old_meta.get("user_id", "")
            if old_uid == admin_username:
                continue
            # 3) 保留原始 user_id 字段（防御性，便于将来追溯/还原）
            new_meta = {**old_meta, "user_id": admin_username, "migrated": True}
            if old_uid:
                new_meta["original_user_id"] = old_uid
            new_payload = {**p.payload, "metadata": new_meta}
            new_points.append(
                qmodels.PointStruct(
                    id=p.id,
                    vector=p.vector,
                    payload=new_payload,
                )
            )
            changed += 1

        if new_points:
            self.client.upsert(
                collection_name=DIALOG_COLLECTION,
                points=new_points,
                wait=True,
            )

        # 4) 写标记 — 这是防合并的关键。下次启动看到这个标记就跳过整个流程
        self._save_migration_flags(
            {
                "admin_migration": {
                    "done": True,
                    "admin_username": admin_username,
                    "migrated_count": changed,
                    "migrated_at": int(time.time()),
                }
            }
        )
        print(
            f"[Memory] 迁移 {changed} 条对话记忆到 {admin_username!r}"
            f"（共扫描 {len(points)} 条）"
        )
        return changed

    # ── 迁移标记 ──

    MIGRATION_FLAG_FILE = ".migration_flags.json"

    def _load_migration_flags(self) -> dict:
        flag_path = Path(settings.memory_db_path) / self.MIGRATION_FLAG_FILE
        if flag_path.exists():
            try:
                return json.loads(flag_path.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save_migration_flags(self, flags: dict) -> None:
        flag_path = Path(settings.memory_db_path) / self.MIGRATION_FLAG_FILE
        flag_path.write_text(
            json.dumps(flags, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def is_admin_migration_done(self) -> bool:
        return bool(
            self._load_migration_flags()
            .get("admin_migration", {})
            .get("done", False)
        )

    def get_migration_status(self) -> dict:
        """返回迁移状态 + 当前用户分布，供管理员控制台展示。"""
        return {
            "admin_migration": self._load_migration_flags().get("admin_migration"),
            "user_distribution": self.get_user_distribution(),
        }

    def get_user_distribution(self) -> Dict[str, int]:
        """返回每个 user_id 的对话记忆数。"""
        result = self.client.scroll(
            collection_name=DIALOG_COLLECTION,
            limit=10_000,
            with_payload=True,
            with_vectors=False,
        )[0]
        counter: Dict[str, int] = {}
        for p in result:
            uid = (p.payload.get("metadata") or {}).get("user_id", "(未设置)")
            counter[uid] = counter.get(uid, 0) + 1
        return counter

    def list_user_ids(self) -> List[Dict[str, Any]]:
        """返回所有出现过的 user_id 及其记忆数。"""
        result = self.client.scroll(
            collection_name=DIALOG_COLLECTION,
            limit=10_000,
            with_payload=True,
            with_vectors=False,
        )[0]
        counter: Dict[str, int] = {}
        latest: Dict[str, int] = {}
        for p in result:
            uid = p.payload.get("metadata", {}).get("user_id", "unknown")
            counter[uid] = counter.get(uid, 0) + 1
            ts = int(p.payload.get("ts", 0))
            if ts > latest.get(uid, 0):
                latest[uid] = ts
        return [
            {"user_id": uid, "count": c, "last_ts": latest.get(uid, 0)}
            for uid, c in sorted(counter.items(), key=lambda x: -x[1])
        ]

    # ── 公网模式 wipe（v2.1+） ──
    PUBLIC_WIPE_FLAG = ".public_mode_wipe"

    def is_public_mode_wipe_done(self) -> bool:
        return (Path(settings.memory_db_path) / self.PUBLIC_WIPE_FLAG).exists()

    def mark_public_mode_wipe_done(self) -> None:
        flag_path = Path(settings.memory_db_path) / self.PUBLIC_WIPE_FLAG
        flag_path.write_text(
            json.dumps(
                {"done": True, "at": int(time.time())},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def reset_public_mode_wipe_flag(self) -> None:
        """删除 wipe flag。下次 PUBLIC_MODE=true 启动会再 wipe 一次。"""
        flag_path = Path(settings.memory_db_path) / self.PUBLIC_WIPE_FLAG
        if flag_path.exists():
            flag_path.unlink()

    def wipe_user_dialogs(self) -> int:
        """删除整个 user_dialog 集合（公开模式首次启动用）。返回被删条数。"""
        existing = {c.name for c in self.client.get_collections().collections}
        count = 0
        if DIALOG_COLLECTION in existing:
            count = self.client.count(collection_name=DIALOG_COLLECTION).count
            self.client.delete_collection(collection_name=DIALOG_COLLECTION)
        # 重建空集合
        self._ensure_collections()
        return count

    # ── 单点 ownership 校验（v2.1+ 防越权删记忆） ──
    def get_user_memory_owner(self, memory_id: str) -> Optional[str]:
        """返回某条用户对话记忆的 user_id；不存在或不是 user_dialog 集合内的点则返回 None。"""
        try:
            points = self.client.retrieve(
                collection_name=DIALOG_COLLECTION,
                ids=[memory_id],
                with_payload=True,
                with_vectors=False,
            )
        except Exception:
            return None
        if not points:
            return None
        meta = points[0].payload.get("metadata") or {}
        return meta.get("user_id")


def _importance_to_num(value: Any) -> float:
    """统一把"高/中/低"或 0~1 数字转成可比较的 float。"""
    if isinstance(value, (int, float)):
        return float(value)
    mapping = {"high": 0.9, "medium": 0.5, "low": 0.3, "": 0.0}
    return mapping.get(str(value).lower(), 0.0)
