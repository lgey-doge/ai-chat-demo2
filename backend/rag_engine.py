"""RAG 引擎：负责把 character.txt 切成片段、嵌入到 Chroma，并提供向量检索。

优化点（相对原版）：
1. 复用 backend.embedding 中的单例模型，不再重复加载。
2. 启动时如果检测到已存在向量库，直接复用；不存在再重建（不重新分块嵌入）。
3. retrieve() 增加 max_chars 截断，避免 RAG 上下文把 prompt 撑爆。
4. 暴露 vector_count 属性，方便健康检查。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

from langchain_core.documents import Document
from langchain_chroma import Chroma
from langchain_text_splitters import RecursiveCharacterTextSplitter

from backend.config import settings
from backend.embedding import get_embeddings


class RAGEngine:
    def __init__(self) -> None:
        self.embeddings = get_embeddings()
        self.vectorstore: Optional[Chroma] = None
        self._initialize_vectorstore()

    def _initialize_vectorstore(self) -> None:
        vector_db_path = Path(settings.vector_db_path)
        vector_db_path.mkdir(parents=True, exist_ok=True)

        has_sqlite = (vector_db_path / "chroma.sqlite3").exists()
        if has_sqlite:
            print(f"[RAG] 复用已有向量数据库: {vector_db_path}")
            self.vectorstore = Chroma(
                persist_directory=str(vector_db_path),
                embedding_function=self.embeddings,
            )
            print(
                f"[RAG] 加载完成，共 {self.vectorstore._collection.count()} 个片段"
            )
            return

        print(f"[RAG] 未发现已有向量库，开始构建: {vector_db_path}")
        self._create_vectorstore()

    def _create_vectorstore(self) -> None:
        character_file = Path(settings.character_file)
        if not character_file.exists():
            print(f"[RAG] 角色设定文件不存在: {character_file}")
            return

        print(f"[RAG] 读取角色设定: {character_file}")
        content = character_file.read_text(encoding="utf-8")

        splitter = RecursiveCharacterTextSplitter(
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
            separators=["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""],
            length_function=len,
        )
        chunks = splitter.split_text(content)
        documents = [Document(page_content=c) for c in chunks]
        print(f"[RAG] 切分为 {len(documents)} 个片段")

        vector_db_path = Path(settings.vector_db_path)
        self.vectorstore = Chroma.from_documents(
            documents=documents,
            embedding=self.embeddings,
            persist_directory=str(vector_db_path),
        )
        # chroma 0.5+ 会自动 persist，无需显式调用
        print(
            f"[RAG] 构建完成，共 {self.vectorstore._collection.count()} 个片段"
        )

    def retrieve(
        self, query: str, k: Optional[int] = None, max_chars: int = 1500
    ) -> List[Document]:
        if not self.vectorstore:
            return []

        k = k or settings.retrieve_k
        results = self.vectorstore.similarity_search(query, k=k)
        # 按字符截断，避免单次请求 RAG 上下文过大
        truncated: List[Document] = []
        total = 0
        for doc in results:
            content = doc.page_content.strip()
            remaining = max_chars - total
            if remaining <= 0:
                break
            if len(content) > remaining:
                content = content[:remaining] + "…"
            truncated.append(Document(page_content=content, metadata=doc.metadata))
            total += len(content)
        print(
            f"[RAG] 检索 {len(results)} → 截断保留 {len(truncated)} 个片段，"
            f"共 {total} 字符"
        )
        return truncated

    def add_documents(self, documents: List[Document]) -> None:
        if not self.vectorstore or not documents:
            return
        self.vectorstore.add_documents(documents)

    def get_retriever(self):
        if self.vectorstore:
            return self.vectorstore.as_retriever(
                search_kwargs={"k": settings.retrieve_k}
            )
        return None

    @property
    def vector_count(self) -> int:
        return self.vectorstore._collection.count() if self.vectorstore else 0
