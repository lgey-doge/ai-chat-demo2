"""Embedding 模型单例模块。

设计目标：
1. 全进程只加载一次 HuggingFace 模型（RAG 和记忆模块共用）。
2. 使用本地缓存目录（HF_HOME），二次启动不重复下载。
3. 国内网络环境默认走 hf-mirror.com 镜像。
4. 抑制 huggingface_hub / tqdm / transformers 的进度条噪音，改用单行中文提示。
5. 提供"是否已就绪"标志，让上层可以判断启动进度。
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Optional

# ────────────────────────────────────────────────────────────
# 注意：以下环境变量必须在 import huggingface_hub / transformers 之前设置
# ────────────────────────────────────────────────────────────
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", str(_PROJECT_ROOT / ".hf_cache"))
os.environ.setdefault("TRANSFORMERS_CACHE", str(_PROJECT_ROOT / ".hf_cache"))
os.environ.setdefault("HF_HUB_CACHE", str(_PROJECT_ROOT / ".hf_cache"))
os.environ.setdefault("SENTENCE_TRANSFORMERS_HOME", str(_PROJECT_ROOT / ".hf_cache"))

# 关闭进度条噪音（关键！huggingface_hub / tqdm / transformers 三处）
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TQDM_DISABLE", "1")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


_embeddings = None
_lock = threading.Lock()
_ready = False


def _suppress_library_logging() -> None:
    """加载完成后再次调低 transformers 的日志级别（双保险）。"""
    try:
        from transformers import logging as hf_logging

        hf_logging.set_verbosity_error()
        hf_logging.disable_progress_bar()
    except Exception:
        pass

    try:
        from huggingface_hub import utils as hf_utils

        hf_utils.disable_progress_bars()
    except Exception:
        pass


def get_embeddings(model_name: Optional[str] = None):
    """获取全局唯一的 Embedding 实例。

    第一次调用时同步加载模型；之后所有调用都返回同一个对象。
    加载过程会在终端输出一行中文状态，替代默认的 tqdm 进度条。
    """
    global _embeddings, _ready
    if _embeddings is not None:
        return _embeddings

    from langchain_huggingface import HuggingFaceEmbeddings

    target_model = model_name or os.environ.get(
        "EMBEDDING_MODEL_NAME",
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    )

    # 判断是首次加载（需要下载）还是命中缓存
    cache_dir = Path(os.environ["HF_HOME"])
    snapshot_hint = (
        cache_dir
        / f"models--{target_model.replace('/', '--')}"
        / "snapshots"
    )
    is_cached = snapshot_hint.exists() and any(snapshot_hint.iterdir())

    if is_cached:
        print(f"[Embedding] 加载本地缓存模型: {target_model}")
    else:
        print(
            f"[Embedding] 首次启动，正在下载嵌入模型（~470MB，"
            f"走 {os.environ['HF_ENDPOINT']} 镜像）…"
        )

    t0 = time.time()
    with _lock:
        if _embeddings is None:
            _embeddings = HuggingFaceEmbeddings(
                model_name=target_model,
                model_kwargs={"device": "cpu"},
                encode_kwargs={"normalize_embeddings": True},
                cache_folder=os.environ["HF_HOME"],
            )
            _ready = True
    elapsed = time.time() - t0
    action = "命中缓存" if is_cached else "下载并加载"
    print(f"[Embedding] 模型{action}完毕（{elapsed:.1f}s）")

    _suppress_library_logging()
    return _embeddings


def is_ready() -> bool:
    """返回 embedding 模型是否已经加载完毕。"""
    return _ready
