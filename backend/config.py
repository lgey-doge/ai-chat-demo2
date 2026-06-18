"""配置管理：从 .env 读取所有可调参数。"""

from pydantic_settings import BaseSettings
from pydantic import Field, ConfigDict


class Settings(BaseSettings):
    model_config = ConfigDict(
        protected_namespaces=(),
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── LLM ──
    openai_api_key: str = Field(..., alias="OPENAI_API_KEY")
    openai_api_base: str = Field(
        default="https://api.deepseek.com/v1", alias="OPENAI_API_BASE"
    )
    model_name: str = Field(default="gpt-3.5-turbo", alias="MODEL_NAME")
    temperature: float = Field(default=0.7, alias="TEMPERATURE")
    max_tokens: int = Field(default=800, alias="MAX_TOKENS")

    # ── Embedding / HuggingFace ──
    embedding_model: str = Field(
        default="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        alias="EMBEDDING_MODEL",
    )
    hf_endpoint: str = Field(default="https://hf-mirror.com", alias="HF_ENDPOINT")

    # ── 角色 ──
    character_name: str = Field(default="喵酱", alias="CHARACTER_NAME")
    character_file: str = Field(
        default="data/character.txt", alias="CHARACTER_FILE"
    )
    character_settings_file: str = Field(
        default="data/character_settings.json", alias="CHARACTER_SETTINGS_FILE"
    )

    # ── 鉴权（v2.0+） ──
    # 用于签名 session token。留空则首次启动时自动生成并写入 memory_db/.auth_secret
    auth_secret: str = Field(default="", alias="AUTH_SECRET")

    # ── 公网部署（v2.1+） ──
    public_mode: bool = Field(default=False, alias="PUBLIC_MODE")
    # 超级管理员初始密码（公网模式）。留空则随机生成并打印到终端
    super_admin_password: str = Field(default="", alias="SUPER_ADMIN_PASSWORD")
    # CORS 白名单（逗号分隔）。* 表示全部
    allowed_origins: str = Field(default="*", alias="ALLOWED_ORIGINS")
    # 单条聊天消息最大字符数（Pydantic 自动 422）
    max_message_length: int = Field(default=2000, alias="MAX_MESSAGE_LENGTH")

    # ── 限流（v2.1+） ──
    register_rate_limit: str = Field(default="5/hour", alias="REGISTER_RATE_LIMIT")
    login_rate_limit: str = Field(default="10/minute", alias="LOGIN_RATE_LIMIT")
    chat_rate_limit: str = Field(default="30/minute", alias="CHAT_RATE_LIMIT")
    memory_rate_limit: str = Field(default="60/minute", alias="MEMORY_RATE_LIMIT")

    # ── 网络绑定（v2.1+，从硬编码改为可配置） ──
    host: str = Field(default="127.0.0.1", alias="HOST")
    port: int = Field(default=8000, alias="PORT")

    # ── 存储路径 ──
    vector_db_path: str = Field(default="vector_db", alias="VECTOR_DB_PATH")
    memory_db_path: str = Field(default="memory_db", alias="MEMORY_DB_PATH")

    # ── RAG 切分 / 检索参数 ──
    chunk_size: int = Field(default=500, alias="CHUNK_SIZE")
    chunk_overlap: int = Field(default=100, alias="CHUNK_OVERLAP")
    retrieve_k: int = Field(default=3, alias="RETRIEVE_K")
    rag_max_chars: int = Field(default=1500, alias="RAG_MAX_CHARS")

    # ── 记忆 / Prompt 参数（新增） ──
    role_memory_top_k: int = Field(default=3, alias="ROLE_MEMORY_TOP_K")
    user_memory_top_k: int = Field(default=2, alias="USER_MEMORY_TOP_K")
    user_memory_max_chars: int = Field(
        default=800, alias="USER_MEMORY_MAX_CHARS"
    )
    history_turns: int = Field(default=6, alias="HISTORY_TURNS")
    max_history_chars: int = Field(
        default=400, alias="MAX_HISTORY_CHARS"
    )
    max_user_memories: int = Field(default=200, alias="MAX_USER_MEMORIES")


settings = Settings()
