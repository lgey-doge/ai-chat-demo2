"""LLM 调用模块。

优化点（相对原版）：
1. 角色系统提示词压缩，去掉冗余字段。
2. RAG 上下文在 rag_engine 内部已经截断，这里再次按字符硬截断做保险。
3. 历史条数从 10 降到 6，长度也按字符截断。
4. MemoryHit 直接渲染，不需要 list-of-dict 解析。
5. 同时保留同步 / 流式两个入口。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, List, Optional

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_openai import ChatOpenAI

from backend.config import settings
from backend.memory_manager import MemoryHit


SYSTEM_PROMPT = """你是{role_name}，必须严格按照以下设定扮演角色。

【规则】
1. 始终保持角色身份，不要跳出角色。
2. 使用角色的口癖与说话方式。
3. 优先依据【角色背景知识】回答背景相关问题。
4. 记住【与用户的历史对话】，不要重复询问已经聊过的内容。
5. 回复简洁自然，1~3 段，避免大段说教。

【角色背景知识（RAG 检索结果）】
{rag_context}

【角色核心设定（永久记忆）】
{role_memory}

【与用户的历史对话（按相关度检索）】
{user_memory}
"""


@dataclass
class ChatTurn:
    role: str
    content: str


class LLMChain:
    def __init__(self) -> None:
        self.llm = ChatOpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_api_base,
            model=settings.model_name,
            temperature=settings.temperature,
            max_tokens=settings.max_tokens,
        )
        self.prompt = ChatPromptTemplate.from_messages(
            [
                ("system", SYSTEM_PROMPT),
                MessagesPlaceholder(variable_name="history", optional=True),
                ("human", "{input}"),
            ]
        )

    # ---------- 工具方法 ----------

    def format_rag(self, docs) -> str:
        if not docs:
            return "（无相关背景）"
        out: List[str] = []
        for i, d in enumerate(docs, 1):
            out.append(f"{i}. {d.page_content.strip()[:400]}")
        return "\n".join(out)

    def format_memory(self, hits: List[MemoryHit], max_chars: int = 800) -> str:
        if not hits:
            return "（暂无相关记忆）"
        out: List[str] = []
        total = 0
        for h in hits:
            text = h.text.strip()
            if not text:
                continue
            remaining = max_chars - total
            if remaining <= 0:
                break
            if len(text) > remaining:
                text = text[:remaining] + "…"
            out.append(f"- {text}")
            total += len(text)
        return "\n".join(out) or "（暂无相关记忆）"

    def _build_history(self, history: Optional[List[ChatTurn]]):
        if not history:
            return []
        # 只取最近 N 条
        history = history[-settings.history_turns :]
        out = []
        for turn in history:
            if turn.role == "user":
                content = turn.content[: settings.max_history_chars]
                out.append(HumanMessage(content=content))
            elif turn.role == "assistant":
                content = turn.content[: settings.max_history_chars]
                out.append(AIMessage(content=content))
        return out

    def _build_messages(
        self,
        role_name: str,
        rag_context: str,
        role_memory: str,
        user_memory: str,
        user_input: str,
        history: Optional[List[ChatTurn]],
    ):
        return self.prompt.format_messages(
            role_name=role_name,
            rag_context=rag_context,
            role_memory=role_memory,
            user_memory=user_memory,
            input=user_input,
            history=self._build_history(history),
        )

    # ---------- 入口 ----------

    def generate(
        self,
        role_name: str,
        rag_context: str,
        role_memory: str,
        user_memory: str,
        user_input: str,
        history: Optional[List[ChatTurn]] = None,
    ) -> str:
        messages = self._build_messages(
            role_name, rag_context, role_memory, user_memory,
            user_input, history,
        )
        print(
            f"[LLM] 同步调用: {settings.model_name}, "
            f"输入 {sum(len(m.content) for m in messages)} 字符"
        )
        resp = self.llm.invoke(messages)
        return resp.content

    def generate_stream(
        self,
        role_name: str,
        rag_context: str,
        role_memory: str,
        user_memory: str,
        user_input: str,
        history: Optional[List[ChatTurn]] = None,
    ) -> Iterator[str]:
        messages = self._build_messages(
            role_name, rag_context, role_memory, user_memory,
            user_input, history,
        )
        print(
            f"[LLM] 流式调用: {settings.model_name}, "
            f"输入 {sum(len(m.content) for m in messages)} 字符"
        )
        for chunk in self.llm.stream(messages):
            if chunk.content:
                yield chunk.content
