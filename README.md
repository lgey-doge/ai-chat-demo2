# AI 角色扮演聊天系统 v2.3

> 基于 **RAG + 直连 Qdrant 记忆 + 大模型** 的轻量级角色扮演 Demo。  
> v2.0 是一次"以启动速度和 token 消耗为目标的全面重构"：启动从 1-3 分钟降到 5-10 秒，聊天过程**不再产生任何额外的 LLM 抽取调用**。  
> v2.1 是一次"公网部署 + 安全加固"：加密码、限流、Cloudflare 隧道，一键启动桌面 GUI。  
> v2.2 是一次"启动器 + 账号可恢复性"打磨：日志内嵌到 GUI、cloudflared 损坏自愈、`password_hash` 缺失账号自动补齐。  
> v2.3 是一次"前端登录交互 bug 修复"：首次登录后发送按钮立刻可用、登出后不再残留上次密码。

![arch](https://img.shields.io/badge/python-3.12-blue) ![fastapi](https://img.shields.io/badge/FastAPI-0.115-009688) ![langchain](https://img.shields.io/badge/LangChain-0.3.7-yellow) ![qdrant](https://img.shields.io/badge/Qdrant-local--on--disk-DC244C)

---

## ✨ v2.2 更新内容

| 改动 | 详情 |
|------|------|
| **启动器日志内嵌** | uvicorn / cloudflared 实时输出直接流到 GUI 内的「实时日志」面板（深棕底色 + 颜色标签：uvicorn 暖黄 / cloudflared 浅蓝 / 错误暗红 / URL 加粗）。不再需要点"查看运行日志"用记事本翻文件。带「自动滚动」「清空」按钮，1500 行滚动上限 |
| **cloudflared 损坏自愈** | GUI 启动前会先 `cloudflared --version` 探活；启动时若报 `WinError 193`（ERROR_BAD_EXE_FORMAT），自动走 4 镜像（GitHub → gh-proxy.com → ghfast.top → mirror.ghproxy.com）重新下载 54 MB 真版本，下载完透明重试。日志面板会显示进度 |
| **账号密码 hash 自动回填** | 从 v1.x 升上来的 `users.json` 记录可能缺失 `password_hash`（v1 没 bcrypt）。新版本启动时会自动：超管账号用 `.env` 里的 `SUPER_ADMIN_PASSWORD` 补 bcrypt hash；其他遗留账号生成 12 位随机密码并打到 `uvicorn.log`。`password_version` 自动 +1，旧 token 立即作废 |
| **stdout 强制 UTF-8** | `backend/api.py` 和 `launcher.py` 启动时 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`，避免 Windows GBK 撞到 `✓ ⚠` 等非 GBK 字符导致 `_do_init` 整个挂掉 |
| **GUI 视觉重做** | 暖米 + 橙色配色，顶部横幅 + 状态胶囊 + 卡片化布局 + 等宽日志字体。`640×720` 默认窗口，最小尺寸 `620×660` |
| **账号管理面板** | 启动器左下新增「👥 账号管理」按钮，弹窗列出所有账号 + 明文密码 + 角色 + 记忆数 + 最后登录。支持「刷新 / 复制密码 / 重置密码」。登录用 `.env` 的 `SUPER_ADMIN_PASSWORD` 自动拿 admin token，免去打开浏览器 |
| **命名隧道（固定 URL）** | 启动器左下新增「🔧 隧道配置」按钮，可从「快速隧道（随机 URL）」切换到「命名隧道（固定 URL）」模式。命名隧道模式下 URL 是你自己定的（`chat.yourdomain.com`），跨重启不变。需要 Cloudflare 账号 + 自有域名 + `cloudflared tunnel login/create/route dns` 三步一次性配置 |
| **可逆密码存储** | `users.json` 新增 `password_view` 字段，用 auth secret + HMAC 派生 key 做对称加密存储明文密码（admin 接口可解密看，登录仍走 bcrypt）。bcrypt 不可逆，没法直接还原明文；这个 view 字段是 admin 唯一能看密码的地方 |
| **admin 重置密码接口** | `POST /api/admin/reset-password` 把某个用户的密码重置为随机值，返回明文（只这一次）。不允许重置超管（避免把自己锁出去） |

---

## 🐛 v2.3 更新内容

v2.2 发布后用户反馈两个登录流程的 bug，v2.3 集中修复：

| 修复 | 详情 |
|------|------|
| **首次登录发送按钮立刻可用** | 旧版本在 `pollStatus()` 阶段会把 `snd-btn` 置为 `disabled=true`（防止用户在引擎未就绪时点击）；服务端就绪后 `btn.disabled = !currentUser` 也会在没有用户时保持 disabled。**但 `onLoginSuccess()` 登录成功时从未重新评估按钮状态**，导致首次登录后按钮卡在 disabled，要按一次 Enter 触发 `sendMsg()` 里的 `setLoad(true)/(false)` 才被打开。v2.3 在 `onLoginSuccess` 末尾显式 `btn.disabled = !serverReady`，登录成功后按钮立即可用 |
| **登出后清空密码框** | `doLogout(false)` 分支之前只清了 `authUsername.value`，没动 `authPassword`——登录遮罩只是被 `.hidden` 盖住，DOM 里的密码输入值原样保留。点"登出"回到登录界面时，密码框还显示着上次的密码（账号倒是被清掉了）。v2.3 在 `doLogout` 里补上 `pwField.value = ''` 并调用 `updatePwCounter()` 复位计数器颜色 |

> 改动仅限 `frontend/index.html`，后端无变化，数据库无迁移。

---

## ✨ v2.0 相比 v1.0 的优化

| 维度 | v1.0 | v2.0 |
|------|------|------|
| 启动加载 embedding 模型次数 | **2 次**（RAG + mem0） | **1 次**（全局单例） |
| 启动时调用 LLM 次数 | 15 次（每条角色设定都要抽取 facts） | **0 次**（直接写入向量库） |
| 每次聊天调用 LLM 次数 | 2 次（生成 + mem0 抽取） | 1 次（仅生成） |
| 记忆写入是否阻塞响应 | 同步阻塞 | **后台异步** |
| HTTP 端口打开时机 | 全部引擎就绪后 | **< 2 秒**即可访问 |
| Prompt Token 量 | 较大（RAG + 10 条历史） | 减少约 40% |
| 记忆检索 | LLM 抽取的"事实" | 真实对话片段（更可靠） |
| HuggingFace 模型缓存 | 散落在系统目录 | 集中到 `.hf_cache/` |
| 角色设定 / 用户对话集合 | 共用 `mem0` 集合 | **拆分为 `role_memory` 和 `user_dialog`** |

> 核心改动：把 mem0 这一层中间件**整体替换为直连 Qdrant**。mem0 在小项目里的"智能抽取"恰恰是 LLM 不稳定、token 燃烧、效果不达预期的根源。

---

## 🧠 架构

```
┌──────────────────────────────────────────────────────────────┐
│                       浏览器 (frontend/)                      │
└─────────────────────────┬────────────────────────────────────┘
                          │ HTTP / SSE
                          ↓
┌──────────────────────────────────────────────────────────────┐
│                  FastAPI (backend/main.py)                   │
│         bind 端口 → 立即返回 → 后台线程初始化引擎             │
│                                                              │
│  ┌────────────────────────────────────────────────────────┐  │
│  │ /api/chat       同步聊天                               │  │
│  │ /api/chat/stream  流式聊天                             │  │
│  │ /api/status     状态轮询接口（前端感知加载进度）         │  │
│  │ /api/reset      重置记忆                               │  │
│  │ /api/health     健康检查                               │  │
│  └────────────────────────────────────────────────────────┘  │
└──┬──────────────────┬──────────────────┬────────────────────┘
   ↓                  ↓                  ↓
┌─────────┐      ┌──────────┐      ┌──────────────┐
│RAG 引擎 │      │ 记忆模块  │      │   LLM 链    │
│Chroma   │      │ Qdrant   │      │ ChatOpenAI  │
│+ HF 嵌入│      │ 直连     │      │ (DeepSeek)  │
└─────────┘      └──────────┘      └──────────────┘
   ↑                  ↑                  ↑
   └────── 共享 backend.embedding (单例 HF 模型) ──┘
```

### 启动时间线

```
0s     │  uvicorn 绑定 :8000 端口
       │  ↓ 前端可访问 / /api/status
2s     │  后台线程：HF 模型首次加载（首次启动需下载约 470MB；之后走 .hf_cache）
5-10s  │  RAG 引擎就绪（直接复用 vector_db/）
       │  记忆管理器：批量直存 character_settings.json → 0 LLM 调用
10s    │  LLM 链就绪
       │  /api/status → { ready: true, elapsed_seconds: 8.3 }
```

---

## 📁 项目结构

```
ai-chat-demo2/
├── backend/
│   ├── __init__.py
│   ├── embedding.py        # ★ 全局单例 Embedding（启动时间从 30s → 5s）
│   ├── config.py           # 配置中心（pydantic-settings）
│   ├── rag_engine.py       # RAG 引擎：Chroma + HF 嵌入
│   ├── memory_manager.py   # ★ 直连 Qdrant 记忆模块（替代 mem0）
│   ├── llm_chain.py        # LLM 调用链（精简 Prompt）
│   ├── api.py              # API 路由 + 后台任务 + 状态机
│   └── main.py             # FastAPI 入口
│
├── frontend/
│   └── index.html          # 单文件聊天前端（顶栏花枝 SVG、记忆抽屉、管理员控制台）
│
├── data/
│   ├── character.txt                  # 角色详细背景故事（RAG 数据源）
│   └── character_settings.json        # 角色核心设定（直存为永久记忆）
│
├── vector_db/              # Chroma 向量库（自动生成）
├── memory_db/              # Qdrant 数据（自动生成）
│   └── qdrant/             # on-disk 持久化目录
├── .hf_cache/              # ★ HuggingFace 模型本地缓存
├── tools/                  # 工具二进制（cloudflared 启动时下载）
│
├── .env                    # 你的本地环境变量
├── .env.example
├── requirements.txt
├── check_db.py             # 一次性数据库检查脚本
│
├── launcher.py             # ★ 公网启动 GUI（tkinter，直接管子进程）
├── 启动公网服务.bat         # ★ 双击启动 GUI（用 pythonw.exe，无终端窗口）
├── start_public.bat        #   终端版启动（高级用户，后备）
├── stop_public.bat         #   终端版停止（后备）
├── 检查环境.bat             #   诊断脚本
└── README.md
```

---

## 🚀 快速开始

### 1. 环境准备

- **Python 3.12**（推荐；3.9+ 应该也行，3.14 已知不兼容部分依赖）
- 已安装 `git`（可选）

### 2. 创建虚拟环境并安装依赖

```powershell
cd D:\ai-chat-demo2

# 创建并激活 venv
py -3.12 -m venv .venv
.\.venv\Scripts\activate

# 安装依赖
pip install -r requirements.txt
```

> 首次安装会下载 sentence-transformers、chromadb、qdrant-client 等约 200MB 依赖。  
> 如下载慢：
> ```powershell
> pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple
> ```

### 3. 配置 API Key

把项目根目录的 `.env` 改成你自己的：

```env
OPENAI_API_KEY=sk-your-deepseek-api-key
OPENAI_API_BASE=https://api.deepseek.com/v1
MODEL_NAME=deepseek-v4-flash
```

其余配置项使用 `.env.example` 的默认值即可。

### 4. 启动服务

**默认只监听 127.0.0.1（仅本机可访问，最安全）**：

```powershell
python -m uvicorn backend.main:app --port 8000
```

或者：

```powershell
python backend\main.py
```

两种方式都默认绑定 `127.0.0.1`，外网/局域网都访问不到。

**注意：v2.0 启动后会立刻返回 "Uvicorn running on …"，但引擎还在后台初始化。**
打开浏览器后，左下角状态条会显示"加载中…正在加载 RAG 引擎…"等进度，5-10 秒后变成"已连接"。这时才能正常对话。

访问：[http://localhost:8000](http://localhost:8000)

#### ⚠️ 想让手机/局域网其他设备访问？

本项目**没有身份认证**，把端口开放到局域网意味着：
- 任何人都能读你的聊天记忆
- 任何人都能用你的 DeepSeek Key 发请求（烧你的 token）
- 任何人都能调 `/api/reset` 清空记忆

**仅在可信网络（如自家 WiFi）下，并配合系统防火墙**才考虑打开：

```powershell
# 监听所有网卡接口（仅限可信网络）
python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

或者修改 `backend/main.py` 的 `host` 字段为 `0.0.0.0`。

打开后，手机/其他电脑用 `http://你电脑的IP:8000` 访问。
Windows 上查看本机 IP：
```powershell
ipconfig     # 找 "IPv4 Address"
```

**生产环境建议**加一层反向代理（Nginx/Caddy）+ 鉴权（Basic Auth、Cloudflare Tunnel 等），不要直接把 FastAPI 暴露到公网。

---

## 🧩 模块详解

### 1. `backend/embedding.py` —— Embedding 单例

```python
from backend.embedding import get_embeddings
emb = get_embeddings()  # 全进程唯一实例
vec = emb.embed_query("你好")
```

- 第一次调用时同步加载 HF 模型（首次约 5-10 秒；之后走磁盘缓存几乎瞬时）
- 之后所有调用都拿到同一个对象
- 缓存目录：`./.hf_cache/`（可以通过设置环境变量 `HF_HOME` 改）
- 默认走 `https://hf-mirror.com` 国内镜像；如果你的网络可直连，把 `HF_ENDPOINT` 设为空字符串即可

### 2. `backend/rag_engine.py` —— RAG 引擎

工作流程：

```
character.txt
   ↓ RecursiveCharacterTextSplitter
   ↓ 切分 (默认 chunk_size=500, overlap=100)
   ↓ HuggingFaceEmbeddings (复用单例)
   ↓ 持久化到 vector_db/chroma.sqlite3
   ↓
用户问题 → 相似度检索 → Top-K 片段 → 截断到 RAG_MAX_CHARS 字符
```

**v2.0 改进**：
- 启动时如果 `vector_db/chroma.sqlite3` 已存在，**直接复用**，不再重新切分/嵌入
- 检索结果按 `RAG_MAX_CHARS`（默认 1500）字符硬截断，避免 prompt 过大
- `vector_count` 属性可读，方便健康检查

### 3. `backend/memory_manager.py` —— 直连 Qdrant 记忆

**为什么不用 mem0？**  
mem0 在小项目里有两个致命问题：
1. **token 黑洞**：`m.add()` 默认会调 LLM 抽取 facts。每条对话多 1 次 API 调用。
2. **抽取不稳定**：LLM 抽取的"事实"经常丢失原意（DeepSeek JSON mode 偶尔返空），所以"记忆效果不好"。

v2.0 的做法是**直连 Qdrant**，自行控制写入和检索：

```python
# 写入：直接向量化整段对话，写入 user_dialog 集合
m.add_dialog_turn(user_id, user_msg, assistant_msg)

# 检索：向量相似度，返回 top-k
hits = m.search_user_memory(query, user_id, limit=2)
```

**两个集合**：

| 集合 | 内容 | 写入时机 |
|------|------|----------|
| `role_memory` | `character_settings.json` 里的所有设定 | 启动时一次性直存（按文本去重） |
| `user_dialog` | 用户 ↔ 助手的完整对话回合 | 每次对话后（后台任务） |

**重要度评分**：在 `add_user_memory` 里，扫描用户消息中的"重要信号词"（永远/喜欢/讨厌/生日/记住/我是…等），给重要对话打 0.9 分，闲聊打 0.3 分。

**自动剪枝**：每个用户最多保留 `MAX_USER_MEMORIES`（默认 200）条；超出时按"重要度 + 时间"双排序删除旧记忆。

**检索时返回的是"真实对话片段"**，AI 看到的上下文是"上次我们聊到…"而不是 LLM 抽取的一句话。**记忆效果更好**。

### 📓 记忆库抽屉（v2.0 新增）

聊天界面右下角有一个 📒 浮动按钮，**任何时候都能点开**查看当前用户的全部对话记忆 + 角色的全部核心记忆：

![drawer](https://img.shields.io/badge/UI-Drawer-FFD27A)

| 区域 | 说明 |
|------|------|
| 🟡 **头部** | 标题 + 刷新按钮 + 关闭按钮 |
| 🔘 **Tab** | "用户记忆"（数量徽章）/ "角色记忆" |
| 🔍 **工具栏** | 关键词搜索（高亮匹配）+ 排序（最新优先 / 重要度优先） |
| 📜 **卡片** | 记忆原文 + 重要度标签 + 相对时间 + 删除按钮 |

**实时联动**：
- 每次成功对话后 600ms 自动刷新右上角红色徽章
- 抽屉打开时点 ↻ 立即拉取最新数据
- 删除单条记忆后**乐观更新**（卡片立刻消失，无需重新加载）
- `Esc` 键可关闭抽屉
- 点击遮罩也可关闭

**重要度可视化**：
- 🟡 高（≥0.8，金色标签）
- 🌸 中（0.4~0.8，粉色标签）
- ⬜ 低（<0.4，灰色标签）

### 4. `backend/llm_chain.py` —— LLM 链

Prompt 模板（精简版）：

```
你是{role_name}，必须严格按照以下设定扮演角色。

【规则】...
【角色背景知识（RAG 检索结果）】{rag_context}     ← 最多 RAG_MAX_CHARS=1500 字符
【角色核心设定（永久记忆）】{role_memory}          ← 最多 ROLE_MEMORY_TOP_K=3 条
【与用户的历史对话（按相关度检索）】{user_memory}  ← 最多 USER_MEMORY_TOP_K=2 条

[历史对话]   ← 最多 HISTORY_TURNS=6 条，单条 MAX_HISTORY_CHARS=400
```

**v2.0 token 优化**：
- 历史条数：10 → 6
- RAG 字符硬截断
- 记忆条目格式化时按 `USER_MEMORY_MAX_CHARS=800` 截断
- 默认 `MAX_TOKENS=800`（v1.0 默认 2000，太多）

### 5. `backend/api.py` —— API + 状态机

#### `/api/status` 状态机

```json
{
  "phase": "loading",          // idle | loading | ready | failed
  "progress": "正在加载记忆管理器…",
  "ready": false,
  "error": "",
  "elapsed_seconds": 4.2
}
```

前端每 800ms 轮询一次，直到 `ready=true`。

#### `/api/chat` 同步接口

```json
POST /api/chat
{
  "user_id": "default_user",
  "message": "你好喵酱",
  "role_name": null,           // 可选，留空用默认角色
  "history": [...],            // 可选，前端传来的最近对话
  "stream": false
}
```

记忆写入是 `BackgroundTasks` 异步执行的，**用户拿到响应时记忆还没写完**。

#### `/api/chat/stream` 流式接口

SSE 协议：

```
data: {"content": "你"}
data: {"content": "好"}
data: {"content": "喵~"}
data: {"done": true}
```

流结束后同步写入记忆（流已经结束，不算阻塞响应）。

#### `/api/reset`

```json
POST /api/reset   { "user_id": "default_user" }  // 只重置该用户
POST /api/reset   { }                            // 重置角色记忆（会触发重新加载 character_settings.json）
```

#### 记忆库 API（前端抽屉使用）

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/memory/role?order=newest\|importance` | 列出全部角色核心记忆 |
| `GET` | `/api/memory/user?user_id=...&order=...` | 列出某用户的对话记忆 |
| `GET` | `/api/memory/stats?user_id=...` | 返回 `{role: N, user: M}` |
| `DELETE` | `/api/memory/{role\|user}/{memory_id}` | 精确删除单条记忆 |

返回示例：
```json
{
  "items": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "text": "我喜欢红豆大福喵~",
      "importance": 0.9,
      "ts": 1739123456
    }
  ],
  "total": 1
}
```

---

### 6. `frontend/index.html` —— 单文件聊天前端

单文件实现（约 2000 行），包含完整的视觉系统、状态管理、API 客户端和交互逻辑。

**视觉设计**：

- **主题色**：暖色系（金 `#C99846` / 玫红 `#C97F82` / 紫罗兰 `#9F7FB8` / 薄荷 `#8AB898`），通过 CSS 变量统一管理
- **顶栏**：明亮亮黄渐变（`#FFEEA8 → #F2C850`）+ 居中太阳图标 + 标题；**左右各一束 SVG 花枝装饰**（与背景同款风格：金/粉/紫色花瓣 + 棕色枝条），透明度 0.7-0.8 保证清晰可见
- **背景**：`body::before` 全屏 SVG 装饰层（多个花枝群 + 散落花瓣），低透明度不干扰内容
- **波浪过渡**：顶栏底部 `::after` 伪元素用 SVG path 实现自然过渡到内容区
- **响应式**：媒体查询调整移动端 padding

**前端模块**：

| 模块 | 说明 |
|------|------|
| 鉴权遮罩 | 实时字符计数（汉字/字母/数字各算 1）、登录/注册 tab 切换 |
| 状态条 | 左下角轮询 `/api/status` 感知引擎加载进度（800ms 间隔） |
| 聊天面板 | 消息气泡 + 打字动画 + 流式渲染（`EventSource` 风格 SSE） |
| 设置面板 | 模型参数展示 + 重置记忆按钮 |
| 记忆抽屉（admin 可见） | 关键词高亮 + 排序（最新/重要度）+ 单条删除 + 跨用户查看 |
| 管理员控制台（admin 可见） | 账号列表 + 记忆数 + 权限提升/撤销（仅 super-admin 可见按钮） |

**与后端 API 对接**：

- 所有需要登录的接口自动加 `Authorization: Bearer <token>`
- Token 存 `localStorage(ai_chat_token_v1)`，7 天有效期内自动登录
- 401 自动登出并显示登录遮罩
- 记忆抽屉 600ms 防抖刷新（每次成功对话后）

**顶栏配色演进**：

| 版本 | 背景 | 装饰 |
|------|------|------|
| 最初 | 暗金渐变 `#C99846 → #9F7630` | 无 |
| v1 | 亮黄 `#FFE15D → #FFB627` | 太阳图标 |
| v2 | 奶油黄 `#FFF6C0 → #FFE48A` | 太阳图标 + 浮动光晕 + 分隔线 |
| **当前** | **明亮亮黄 `#FFEEA8 → #F2C850`** | **太阳图标 + 左右花枝 SVG + 散落花瓣** |

---

## 🌐 公网部署（v2.1+）

通过 **Cloudflare 快速隧道** 把本地服务暴露到公网，免账号、免域名、自动 HTTPS。**任何人在浏览器输入 URL 即可访问。**

### 快速上手

**步骤 1：填超管密码**（可选，但推荐）

在 `.env` 加：
```env
PUBLIC_MODE=true
SUPER_ADMIN_PASSWORD=你的密码（≥6 字符）
```

> 不填也能用，启动时会自动生成 16 位随机密码并写入 `uvicorn.log`。

**步骤 2：双击 `启动公网服务.bat`（首次）**

第一次会：
1. 检查 venv
2. **下载 cloudflared（~30MB，一次性）**——终端里看得到进度条
3. 拉起 GUI

> 之后每次再双击：跳过下载，**秒开 GUI**。

**步骤 3：建桌面快捷方式（一次性）**

GUI 里有「🔗 创建桌面快捷方式」按钮，一键生成桌面 `.lnk`，以后双击它即可。

**步骤 4：点「▶ 启动服务」**

GUI 状态条依次显示：
```
启动 FastAPI → 等待 FastAPI 就绪 → 启动 Cloudflare 隧道 → 等待公网 URL… → ● 运行中
```
URL 出现后，点「🌐 在浏览器打开」即可访问。

### 关键设计：cloudflared 是预装的

> **cloudflared 不应该在每次点"启动服务"时才下载**——它是个 ~30MB 的二进制，理应一次安装永久使用。

- **预装时机**：`启动公网服务.bat` 检查 `tools/cloudflared.exe`，不在就用 `curl` 下载（带进度条）并保存。
- **GUI 启动时**：直接用已存在的 `cloudflared.exe`，不再下载。
- **如果 GUI 提示 `cloudflared 未找到`**：说明 bat 没正常预装。手动从 https://github.com/cloudflare/cloudflared/releases 下载 `cloudflared-windows-amd64.exe` 重命名为 `cloudflared.exe` 放到 `tools/` 目录。

### GUI 架构

GUI **直接管理 uvicorn 和 cloudflared 两个子进程**（`subprocess.Popen`），不通过 `.bat` 中转。理由：
- `.bat` 文件在 Windows cmd 下的中文编码容易出问题
- pythonw.exe（无控制台）启动的子进程也没控制台，URL 容易丢
- 直接管子进程可以精细控制日志重定向、URL 提取、优雅停止

**日志位置**：
- `uvicorn.log` — FastAPI 服务输出（**也会实时显示在 GUI 日志面板里**）
- `cloudflared.log` — 隧道输出（URL 提取来源，**也会实时显示在 GUI 日志面板里**）
- `launcher-error.log` — GUI 自身的错误

GUI 内嵌的「📺 实时日志」面板：
- uvicorn 行用暖黄色，cloudflared 行用浅蓝色，错误用暗红色，URL 用加粗浅蓝
- 顶部「自动滚动」开关：开启时新行自动滚到底部；关闭后可手动上滑查看历史
- 顶部「清空」按钮：清空当前面板（不影响磁盘上的 log 文件）
- 1500 行滚动上限：超出后从顶部自动截断，防内存涨爆

点 GUI「📂 日志文件」仍会用记事本打开磁盘上的 log 文件。

### 终端方式（高级用户）

不用 GUI，直接用 `.bat` 启动（保留作为后备）：
```powershell
.\start_public.bat
```
终端会打印 URL。`Ctrl+C` 退出。**注意**：`start_public.bat` 也已修复，会把 cloudflared 输出重定向到 `cloudflared.log`。

### 重要行为说明

| 行为 | 说明 |
|------|------|
| **首次启动清空数据** | `PUBLIC_MODE=true` 第一次启动会**真清空** `users.json` + 全部对话记忆，备份到 `users.json.bak-<时间戳>`。防重标记：`memory_db/.public_mode_wipe` |
| **每次重启 URL 变** | Cloudflare 快速隧道的 URL 是随机分配的。每次重启会得到新 URL（如 `https://abc-def-xyz.trycloudflare.com`） |
| **想要固定 URL** | v2.2 启动器左下「🔧 隧道配置」可切换到命名隧道模式 → 见下方「🔗 命名隧道（固定 URL）」一节 |
| **关闭服务** | 点 GUI「■ 停止服务」按钮，GUI 会同时 kill uvicorn 和 cloudflared 进程 |

### 🔗 命名隧道（固定 URL）

默认的 Cloudflare 快速隧道每次启动 `https://xxx-yyy.trycloudflare.com` 都变。v2.2 启动器支持切到**命名隧道**模式 —— URL 是你自己选定的，跨重启永久不变（比如 `https://chat.yourdomain.com`）。

#### 前置条件

| 需求 | 说明 | 花费 |
|------|------|------|
| Cloudflare 账号 | [注册](https://dash.cloudflare.com/sign-up) | 免费 |
| 一个域名 | 任何注册商都行（万网 / Namecheap / Porkbun / Cloudflare Registrar 等），但要能改 NS 到 Cloudflare | ¥30~80/年（`.xyz` / `.top` 之类） |
| 域名 NS 已切到 Cloudflare | 在 Cloudflare 控制台添加站点，按提示改 NS 记录 | 10-30 分钟生效 |

> **不想花钱买域名？** 也可以，但没法用命名隧道 —— Cloudflare 命名隧道必须用你自己的域名（不能挂 `*.trycloudflare.com`）。

#### 一次性配置（约 10 分钟）

**全部命令在项目根目录的 cmd 窗口里跑**（或者 PowerShell 也行，命令一样）：

```cmd
REM 1) 登录 cloudflared —— 会弹浏览器让你授权
.\tools\cloudflared.exe tunnel login

REM 2) 创建一个 tunnel（名字自己起，比如 mychat）
.\tools\cloudflared.exe tunnel create mychat
REM    → 输出里会有一行：Created tunnel mychat with id a1b2c3d4-...
REM      credentials 写到 C:\Users\<你>\.cloudflared\a1b2c3d4-....json

REM 3) 把 DNS 绑到你的域名
.\tools\cloudflared.exe tunnel route dns mychat chat.yourdomain.com
REM    → Cloudflare 控制台会看到一条 CNAME chat → a1b2c3d4-....cfargotunnel.com
```

**证书路径**：`%USERPROFILE%\.cloudflared\cert.pem`（步骤 1 生成，GUI 会自动探测）

#### 在启动器里开启命名隧道

1. 双击 `启动公网服务.bat` 打开 GUI
2. 点左下「**🔧 隧道配置**」
3. 选「**命名隧道（固定 URL…）**」
4. 填：
   - **Tunnel 名称** = 你 create 时取的名字（比如 `mychat`）
   - **公网域名** = 你 route dns 时用的 hostname（比如 `chat.yourdomain.com`）
5. 看到「✓ 已登录：...cert.pem 存在」绿色提示就可以保存
6. 点「保存」

启动器 URL 卡片顶部会显示绿色「**命名隧道 · https://chat.yourdomain.com**」，下次「启动服务」直接用这个固定 URL，不会变。

#### 回退到快速隧道

任何时候再点「🔧 隧道配置」→ 选「快速隧道」→ 保存即可。原来的 cert.pem 和 credentials 文件不动，下次想用回命名隧道直接重选就行。

#### 配置文件位置

`tools/tunnel-config.json`：
```json
{
  "mode": "named",
  "tunnel_name": "mychat",
  "hostname": "chat.yourdomain.com"
}
```
手编也行，但要保证 `mode` 是 `"quick"` 或 `"named"`，且 named 模式下两个字段都非空。

#### 故障排查

| 现象 | 原因 | 解决 |
|------|------|------|
| 配置对话框显示「✗ 未登录：找不到 cert.pem」 | 没跑 `cloudflared tunnel login` 或者浏览器没授权 | 重新跑步骤 1 |
| 启动报「cloudflared tunnel login 还没跑」 | 同上 | 同上 |
| 启动后 60s 超时，日志里 `Connection refused` | DNS 没绑对 / 域名 NS 还没切到 Cloudflare | 跑 `cloudflared tunnel info mychat` 看状态；`nslookup chat.yourdomain.com` 看 NS |
| 想换台电脑用同一个 URL | credentials 文件 (`%USERPROFILE%\.cloudflared\<UUID>.json`) 需要拷过去 | 把整个 `%USERPROFILE%\.cloudflared\` 目录备份 |

#### 安全 caveat

- 命名隧道是**双向持续连接**：cloudflared 启动后主动连到 Cloudflare 边缘，公网用户访问你的域名时 Cloudflare 反向连回 cloudflared。
- 一旦 `.cloudflared/cert.pem` + `tunnel-config.json` + 你的域名同时泄露，攻击者可以**用他的 cloudflared 假装是你**接走你的域名流量。所以 `cert.pem` 不要提交到 git、不要共享。
- 想撤销某个 tunnel：`cloudflared tunnel delete mychat` + 在 Cloudflare 控制台删 DNS 记录。

### 故障排查

| 现象 | 原因 | 解决 |
|------|------|------|
| 双击 `启动公网服务.bat` 没反应 | 罕见：pythonw.exe 报错被吞 | 看 `launcher-error.log` |
| bat 卡在 "downloading cloudflared" 很久 | GitHub 下载慢（国内网络常见） | bat 会**自动尝试 4 个镜像**（GitHub 官方 → gh-proxy.com → ghfast.top → mirror.ghproxy.com），逐个 3 分钟超时。如果都失败，bat 会暂停让你手动下载 |
| bat 显示 "All 4 mirrors failed" | 4 个镜像全挂 | 手动从 https://github.com/cloudflare/cloudflared/releases 下载 `cloudflared-windows-amd64.exe` 重命名为 `cloudflared.exe` 放到 `tools/` 目录 |
| GUI 提示 "cloudflared 未找到" | bat 没正常预装 | 手动放 `cloudflared.exe` 到 `tools/` 目录 |
| GUI 报 `(cloudflared 启动失败：[WinError 193] %1 不是有效的 Win32 应用程序。)` | 现有的 `tools/cloudflared.exe` 是损坏的（通常 11 MB，正常应 54 MB）。可能是上次下载被截断 | **v2.2 已自动处理**：GUI 会自动从 4 镜像重下并重试，不需要你手动操作 |
| 显示 "FastAPI 60 秒内未启动" | embedding 模型首次下载慢 | 第二次启动会快很多（缓存到 `.hf_cache/`） |
| 显示 "60 秒内未提取到 URL" | cloudflared 启动慢 | 看「实时日志」面板里的 cloudflared 行找原因 |
| 桌面双击快捷方式没反应 | 路径错了 | 重新点 GUI「🔗 创建桌面快捷方式」按钮 |
| 启动后日志面板有 `[API] 初始化失败: 'gbk' codec can't encode character '✓'` | Windows console 默认 GBK 编码撞到非 GBK 字符（v2.2 之前的老代码） | 拉新代码即可，v2.2 启动时会强制 `sys.stdout.reconfigure(encoding="utf-8")` |

### 👥 账号管理面板（v2.2+）

启动器左下角新增「**👥 账号管理**」按钮（暖黄色，在「本地管理」上面）。点开是这样一个 Toplevel 弹窗：

```
┌───────────────────── 账号管理 ─────────────────────┐
│ 账号            角色    密码           记忆数  最后登录   类型 │
│ 路过而已doge    admin  123456789       16    2026-06-16  👑 超管 │
│ user_1         user   qumWwR797Zcy    3     2026-06-16  用户   │
│ 刘总           user   DNg2Ub8FigT5    0     —           用户   │
│                                                     │
│ [🔄 刷新]  [📋 复制密码]  [🔑 重置选中密码]   [关闭] │
└─────────────────────────────────────────────────────┘
```

- **超管**行用暖黄色背景，**管理员**用浅米色，普通用户白底，一眼能区分
- 「密码」列直接显示**明文**，方便你查看 / 抄给用户 / 排查登录问题
- 表格里点选一行 + 点「复制密码」→ 进剪贴板
- 「重置选中密码」→ 后端随机生成 12 位新密码，弹窗显示并自动复制到剪贴板
- **超管的密码不能在面板里重置**（会把自己锁出去）。改 `.env` 的 `SUPER_ADMIN_PASSWORD` 然后重启服务，密码会自动同步

#### 拿 admin token

打开面板时，launcher 会用 `.env` 里的 `SUPER_ADMIN_PASSWORD` 自动登录超管拿 Bearer token，调 `/api/admin/users`。`.env` 没配的话会弹窗让你输当前密码（一次性）。

#### 安全 caveat

明文密码存在 `users.json` 的 `password_view` 字段，加密方式是：

```
view_token = base64( nonce(16) || ciphertext || hmac_tag(16) )
key = HMAC-SHA256(secret, "ai-chat-demo2:password-view:v1")
```

- 用 `memory_db/.auth_secret`（32 字节随机）派生 key；这跟 token 签名用的 key 域分开
- 篡改检测：HMAC tag 校验失败返回 None
- 登录仍然走 bcrypt（hash 是单向的，看不到明文）
- 风险：`users.json` + `.auth_secret` 同时泄露 → 攻击者可还原所有明文
- **生产环境请把这个面板关掉**（或者只在内网跑）。当前实现是 demo 取舍

#### 升级到 v2.2 的兼容性

老的 `users.json` 记录可能没有 `password_view` 字段。启动时会自动：

| 账号 | 修复方式 |
|------|---------|
| 超管（`路过而已doge`） | 用 `.env` 里的 `SUPER_ADMIN_PASSWORD` 加密存到 view 字段（不改变 hash） |
| 其他用户（之前升 v2 时被随机生成过密码） | 重新随机一个新密码，**hash 和 view 字段一起更新**，原密码作废 |

如果某些账号 view 显示 `— (无 view 字段，需重置) —`，说明它是 v2.2 之前升上来的、当时 hash 已经有了但 view 没生成。在面板里点「重置密码」即可拿到新密码。

#### API

- `GET /api/admin/users` — 列出所有账号，**包含明文密码**（仅 admin 角色可访问）
- `POST /api/admin/reset-password` body=`{"username":"xxx"}` — 重置某用户密码为随机值，返回新明文（**不允许重置超管**）

---

| 攻击 | 防护 | 默认配置 |
|------|------|----------|
| 暴力登录 | slowapi 限流 + bcrypt 验证 + 401 不区分"账号不存在"/"密码错" | `LOGIN_RATE_LIMIT=10/minute` |
| Bot 批量注册 | slowapi 限流 + ≥6 位密码 | `REGISTER_RATE_LIMIT=5/hour` |
| Token 烧钱 | 每用户限流 | `CHAT_RATE_LIMIT=30/minute` |
| 改密码后旧 token 滥用 | token 载荷带 `password_version`，不等即 401 | 改密码自动生效 |
| XSS 偷 token | CSP（弱，含 `unsafe-inline`）+ token 不放 cookie | 默认 |
| 跨用户删记忆 | `DELETE /memory/{id}` 加 ownership 校验 | 默认 |
| 巨长消息 | Pydantic `max_length` 自动 422 | `MAX_MESSAGE_LENGTH=2000` |
| 中间人偷 token | HTTPS（Cloudflare 隧道终止 TLS）+ HSTS | 自动 |
| 暴露真实 IP | Cloudflare 隧道 + 不暴露 8000 端口 | 自动 |
| DDoS | Cloudflare 免费层 + 限流 | 自动 |
| CORS 规范违反 | `*` 时 `allow_credentials=False` | 默认 |

### 明确不做的事

为保持 demo 性质，以下**未实现**（生产环境需要）：

- ❌ 注册/登录图形验证码
- ❌ 失败次数锁定 / 二次验证
- ❌ 邮件/短信找回密码
- ❌ 多 worker 限流（需 Redis 替换 `storage_uri`）
- ❌ 审计日志 / 异常行为检测
- ❌ 把 session token 放 HttpOnly cookie（当前放 localStorage，对 XSS 仍有风险）
- ❌ 完整 CSP 收紧（当前 HTML 有 inline style/script，v1 暂留 `unsafe-inline`）

如果要做真正的生产部署，建议加反向代理（Nginx / Caddy）+ 上面这些。

---

## ⚙️ 配置参考

`backend/config.py` 集中读取 `.env`：

### LLM
| 变量 | 默认 | 说明 |
|------|------|------|
| `OPENAI_API_KEY` | 必填 | 大模型 API Key |
| `OPENAI_API_BASE` | `https://api.deepseek.com/v1` | API 基础地址 |
| `MODEL_NAME` | `gpt-3.5-turbo` | 使用的模型 |
| `TEMPERATURE` | `0.7` | 生成温度（0-1） |
| `MAX_TOKENS` | `800` | 单次回复最大 Token |

### Embedding
| 变量 | 默认 | 说明 |
|------|------|------|
| `EMBEDDING_MODEL` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | HuggingFace 模型名 |
| `HF_ENDPOINT` | `https://hf-mirror.com` | HuggingFace 镜像 |

### 角色与数据
| 变量 | 默认 | 说明 |
|------|------|------|
| `CHARACTER_NAME` | `喵酱` | 角色名 |
| `CHARACTER_FILE` | `data/character.txt` | 详细背景文档（RAG 数据源） |
| `CHARACTER_SETTINGS_FILE` | `data/character_settings.json` | 核心设定（永久记忆源） |
| `VECTOR_DB_PATH` | `vector_db` | Chroma 存储目录 |
| `MEMORY_DB_PATH` | `memory_db` | Qdrant 存储目录 |

### RAG 切分 / 检索
| 变量 | 默认 | 说明 |
|------|------|------|
| `CHUNK_SIZE` | `500` | 文本切分块大小 |
| `CHUNK_OVERLAP` | `100` | 切分块重叠 |
| `RETRIEVE_K` | `3` | RAG 检索返回片段数 |
| `RAG_MAX_CHARS` | `1500` | RAG 上下文总字符上限 |

### 记忆 / Prompt（v2.0 新增）
| 变量 | 默认 | 说明 |
|------|------|------|
| `ROLE_MEMORY_TOP_K` | `3` | 检索角色核心记忆条数 |
| `USER_MEMORY_TOP_K` | `2` | 检索用户对话记忆条数 |
| `USER_MEMORY_MAX_CHARS` | `800` | 用户记忆在 prompt 里的字符上限 |
| `HISTORY_TURNS` | `6` | 携带进 prompt 的历史回合数 |
| `MAX_HISTORY_CHARS` | `400` | 单条历史消息字符上限 |
| `MAX_USER_MEMORIES` | `200` | 单个用户最多保留的记忆条数 |

---

## 📝 自定义角色

1. 替换 `data/character.txt`（详细背景故事）
2. 替换 `data/character_settings.json`（核心记忆条目数组）
3. 删除 `vector_db/` 和 `memory_db/qdrant/`（旧向量库会和新 embedding 不兼容）
4. 修改 `.env` 中的 `CHARACTER_NAME`
5. 重启服务

`character_settings.json` 示例：

```json
{
  "memories": [
    {
      "memory": "我是夏目贵志，一个看得见妖怪的高中生",
      "metadata": {"category": "identity", "importance": "high"}
    },
    {
      "memory": "我的口头禅是'是的，玲子'",
      "metadata": {"category": "speech", "importance": "high"}
    }
  ]
}
```

启动后这些条目会自动批量写入 `role_memory` 集合。

---

## ❓ FAQ

## 👤 账号系统（v2.0+ 重大升级，v2.1+ 加密码）

这是一个**多账号 + 角色权限 + bcrypt 密码**系统。

### 账号规则

| 项 | 规则 |
|----|------|
| 账号长度 | **≤ 10 个字符**（v2.2+ 由 8 放宽到 10） |
| 账号字符 | 汉字、字母、数字 **各算 1**（"路过而已doge" 8 字符，仍在范围内） |
| 账号禁止 | **任何空白字符**（空格、tab、换行） |
| 账号唯一 | 账号名全局唯一 |
| **密码长度** | **6 ~ 64 个字符**（v2.1+） |
| **密码字符** | 禁止任何空白（空格、tab、换行） |
| **密码存储** | **bcrypt 哈希**（rounds=12，60 字符 `$2b$12$...`） |
| **Token 吊销** | 改密码后旧 token 立即失效（payload 带 `password_version`） |

### 角色

| 角色 | 权限 |
|------|------|
| **user（普通用户）** | 只能登录、聊天、查看自己的记忆统计；**不能看任何记忆** |
| **admin（管理员）** | 全部 user 权限 + 查看所有用户记忆 + 跨用户查看 |
| **超级管理员（唯一）** | 全部 admin 权限 + **唯一可授予/撤销管理员**的账号 |

### 超级管理员（super-admin）

为了防止"管理员失控"——被提权的普通用户反过来撤销创建者的权限——系统**强制只有 `路过而已doge` 能授予/撤销管理员**：

- ✅ 任何 admin 都能看所有用户的记忆
- ✅ 任何 admin 都能进管理员控制台
- ❌ **只有 `路过而已doge` 看到 "授予管理员" / "撤销管理员" 按钮**
- ❌ 即使你把权限写到代码里试图绕过，后端 API `require_super_admin` 依赖也会返回 403

常量定义在 `backend/auth.py`：
```python
SUPER_ADMIN_USERNAME = "路过而已doge"
```

如果想换一个 super-admin 账号，**改这个常量 + 删除 `memory_db/users.json` 重新启动**（或者手动编辑 users.json 把新名字标为 admin，删掉旧的 admin 角色）。

### 初始管理员

服务器**首次启动会自动创建超级管理员账号**：

```
账号名：路过而已doge
角色：超级管理员
密码：来自 .env 的 SUPER_ADMIN_PASSWORD（≥6 字符）
```

如果 `.env` 里没设 `SUPER_ADMIN_PASSWORD`，启动时会**自动生成 16 位随机密码**并写到 `uvicorn.log`：

```
[API] ⚠️ 公网模式：超管随机密码已生成 → kT9mP2vQ8nR5xL3j（请立即登录后通过「修改密码」改成你自己的）
```

**首次登录后请立即通过设置页改密码**，否则下次看 `uvicorn.log` 又得翻日志。

现有 v1.x 的所有对话记忆会被**自动迁移**到这个账号名下（一次性的，看启动日志 `[API] 已将 N 条历史记忆迁给管理员 '路过而已doge'`）。

### 从老版本升上来：缺 `password_hash` 的自动回填（v2.2+）

v1.x 的 `users.json` 记录**没有 `password_hash` 字段**（v1 没 bcrypt）。v2.1 把这字段变成必填，没补上的账号 `authenticate()` 一律返回 401。

v2.2 启动时会在 `_do_init` 末尾自动补齐（**幂等，已有 hash 的账号跳过**）：

| 账号类型 | 修复方式 |
|---------|---------|
| 超管（`路过而已doge`） | 用 `.env` 里的 `SUPER_ADMIN_PASSWORD` 重新 bcrypt 写回 |
| 其他遗留账号 | 生成 12 位随机密码，bcrypt 写回，并把明文打到 `uvicorn.log` |

修复后 `password_version` 自动 +1，**所有该用户的旧 token 立即作废**，需要重新登录。

看启动日志能确认是否补成功：
```
[API] [OK] 已用 .env 里的 SUPER_ADMIN_PASSWORD 帮超管 '路过而已doge' 补回密码 hash
[API] ⚠️ 账号 'user_1' 原记录缺密码 hash，已生成新密码 → FyQZ9ePSpWvQ（登录后请尽快改密码）
```

如果想彻底重置（不想要遗留账号），删 `memory_db/users.json` 重启即可——会按"首次启动"逻辑重新建超管。

### API 速查

公开（无需登录）：
- `POST /api/auth/login` — 登录（username + password）
- `POST /api/auth/register` — 注册（username + password）

需要登录（任何角色）：
- `GET /api/auth/me` — 当前用户信息
- `POST /api/auth/logout` — 登出
- `POST /api/auth/change-password` — 改密码（old_password + new_password）
- `POST /api/chat` / `/api/chat/stream` — 聊天（user_id 强制等于登录账号）

需要 admin 角色：
- `GET /api/admin/users` — 列出所有账号（**含明文密码 `password` 字段 + `has_password_view` 标志**）
- `POST /api/admin/promote` — 提升为管理员
- `POST /api/admin/demote` — 撤销管理员
- `POST /api/admin/reset-password` body=`{"username":"xxx"}` — 重置某用户密码为随机值，返回明文（**不允许重置超管**）
- `GET /api/memory/users` — 列出所有出现过的 user_id
- `GET /api/memory/user?user_id=xxx` — 查看指定用户记忆（`__ALL__` 看全部）
- `DELETE /api/memory/role/{id}` — 删除角色记忆
- `POST /api/reset`（无 user_id）— 重置角色记忆

### 前端体验

- 首次访问显示**登录/注册全屏遮罩**
- 输入账号名 → 实时显示字符计数（红字超 8 提示）
- 登录后左下角出现 **👤 用户名 [管理员/用户] [⚙ 设置] [登出]**
- **普通用户**只看到 📒 浮动按钮里的对话数字（不能点开看内容）
- **管理员**才能：
  - 点开 📒 看到所有用户的记忆（带 `👤 xxx` 标签）
  - 点开 👑 浮动按钮 → 管理员控制台：列出所有账号、提升/撤销权限
- **设置页**可改自己密码：输旧密码 + 新密码（≥6 位），保存后该用户所有旧 token 立即作废

### 安全模型（v2.1+）

- 账号数据：`memory_db/users.json`
- 密码哈希：bcrypt `$2b$12$...`（rounds=12，存储在 `password_hash` 字段）
- Token 签名密钥：`memory_db/.auth_secret`（首次启动自动生成 32 字节随机数，权限 0600）
- Token 有效期：7 天
- Token 载荷：`{u, r, pv, exp}` — 账号名、角色、密码版本号、过期时间
- Token 格式：`base64url(payload).hex(hmac_sha256)`
- 所有鉴权接口需要 `Authorization: Bearer <token>` 头
- 浏览器侧 token 存 `localStorage`，**7 天有效期内刷新页面自动登录**
- 改密码 / 角色变更都会让旧 token 立即失效（`pv` / `r` 校验失败 → 401）
- 登录/注册失败统一返回 `401 账号或密码错误`，**不区分"账号不存在"和"密码错"，防枚举**
- 限流：登录 10/min、注册 5/hour、聊天 30/min（`.env` 可调）

---

## ❓ FAQ

### Q1：升级到 v2.0 后，原来的记忆还在吗？
**角色记忆**：会重新从 `character_settings.json` 加载，内容等价。  
**用户对话记忆**：**不会自动迁移**。mem0 用的是 `mem0` 集合，v2.0 用 `role_memory` / `user_dialog`。如果想保留旧对话，可以：
- 启动 v1.0 时调用 `GET /api/...` 导出（v1.0 没有现成接口，建议接受丢失）
- 或者干脆清掉 `memory_db/`，让新系统从零开始

### Q2：怎么把启动做得更快？
- **第二次启动**：HF 模型在 `.hf_cache/` 里，加载只需 1-2 秒
- **修改模型**：如想换成更小的 `BAAI/bge-small-zh-v1.5`（约 90MB），修改 `EMBEDDING_MODEL` 即可，但**必须删除 `vector_db/` 和 `memory_db/`** 后重启

### Q3：怎么查看当前记忆和向量库内容？
```powershell
# 停掉服务
python check_db.py
```
脚本会打印角色记忆、用户对话记忆、Chroma 片段数。

### Q4：第一次启动很慢怎么办？
首次启动需要下载 HF 模型（`.hf_cache/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/` 约 470MB）。代码默认走 `hf-mirror.com` 镜像，如果仍然超时：
```powershell
$env:HF_ENDPOINT = 'https://hf-mirror.com'
python -m uvicorn backend.main:app --port 8000
```

### Q5：AI 还是会忘记之前说过的话？
- 确认前端在传 `history` 字段（`index.html` 已自动传）
- 调大 `USER_MEMORY_TOP_K`（默认 2）
- 调大 `MAX_USER_MEMORIES`（默认 200）
- 用户的"重要"信息（"我生日是 5 月 20 日"）会自动打 0.9 分保留更久

### Q6：能换别的 LLM 吗？
可以。`llm_chain.py` 用的是 `langchain_openai.ChatOpenAI`，所以**任何兼容 OpenAI API 的服务**都能用：
- DeepSeek：`OPENAI_API_BASE=https://api.deepseek.com/v1`
- Moonshot：`OPENAI_API_BASE=https://api.moonshot.cn/v1`
- 阿里通义：`OPENAI_API_BASE=https://dashscope.aliyuncs.com/compatible-mode/v1`
- 本地 Ollama：`OPENAI_API_BASE=http://localhost:11434/v1`，`OPENAI_API_KEY=ollama`

### Q7：能换别的 embedding 模型吗？
可以。改 `EMBEDDING_MODEL`（HF Hub 上任意句向量模型），但要确保 `VECTOR_DIM=384` 在 `memory_manager.py` 中匹配新模型的输出维度。**不匹配会导致 Qdrant 写入失败**。

### Q8：报 "引擎尚未就绪" 怎么办？
`/api/chat` 在 `STATE["ready"]=False` 时返回 503。检查：
- 浏览器控制台 / 终端日志
- `GET /api/status` 查看 `progress` 字段
- `GET /api/health` 看是否 `status: ready`

### Q9：怎么彻底重置？
```powershell
# 停掉服务
Remove-Item -Recurse -Force vector_db, memory_db
python -m uvicorn backend.main:app --port 8000
```
下次启动会重新构建向量库和记忆库。

### Q10：可以加更多角色 / 多用户吗？
当前架构已经支持多用户（`user_id`），每个用户的记忆互相隔离。  
多角色：调用 `/api/chat` 时传 `role_name` 即可；不同角色的记忆用不同 `agent_id` 区分。但**当前实现里所有角色共用一个 `role_memory` 集合**——更严格的多角色需要进一步拆分 collection。

### Q11：如何确保账号之间的记忆不会混到一起？

`backend/memory_manager.py` 的 `migrate_dialogs_to_admin` 函数**只在首次启动时执行一次**。后续启动会：

1. **读取标记**：检查 `memory_db/.migration_flags.json` 是否存在
2. **如果存在**：直接跳过整个迁移流程，打印 `[Memory] 迁移已完成（...），跳过`
3. **如果不存在**：执行迁移并写入标记

这意味着：
- 你新建的 `alice` 账号、`bob` 账号发的对话，**永远不会**被合并到 admin 账号
- 每次启动对迁移都是 **no-op**
- 即便你把 `users.json` 删了、Qdrant 数据保留，标记文件还在 → 不会重复迁移

**怎么验证**：

```powershell
# 停掉服务
python check_db.py
```

输出里会看到：
```
【迁移状态】 memory_db\.migration_flags.json
  ✅ 已完成（不会再执行）
     admin: 路过而已doge
     迁移条数: 14
     迁移时间: 2026-06-15 14:23:11
```

或在 admin 控制台调 `/api/admin/migration-status` 也能查。

**如果真的需要"重新跑一次迁移"**（不建议，仅限测试场景）：

```powershell
# 删除标记文件
del memory_db\.migration_flags.json
# 重启服务，迁移会重新跑
```

### Q12：万一以后想撤销迁移怎么办？

迁移时**保留了原 user_id** 字段 `metadata.original_user_id`。虽然目前没有 UI 直接还原，但数据本身没丢。需要时可以写脚本读这个字段反向更新 `metadata.user_id`。

### Q13：升级到 v2.2 后，v1.x 时期注册的账号登不上了（401）？

v1.x 的 `users.json` 记录**没有 `password_hash` 字段**（v1 没 bcrypt）。v2.1+ 的 `authenticate()` 走 bcrypt，hash 是空串 → 永远 False → 401。

**v2.2 已自动修**：重启时 `_do_init` 末尾会扫一遍账号：
- 超管（`路过而已doge`）：用 `.env` 里的 `SUPER_ADMIN_PASSWORD` 补回
- 其他账号：随机 12 位密码并打到 `uvicorn.log`

启动后看 `uvicorn.log` 的 `[API]` 行就知道补了哪些账号、新密码是什么。**补完后 `password_version` 自动 +1，旧 token 全部作废，需要重新登录**。

如果 `.env` 没设 `SUPER_ADMIN_PASSWORD` 又想恢复老账号，删 `memory_db/users.json` 重启即可——会按"首次启动"重建超管（密码随机生成，打到 `uvicorn.log`）。

### Q14：v2.2 启动器报 `cloudflared 启动失败 [WinError 193]` 怎么办？

仓库里残留的 `tools/cloudflared.exe` 可能是**截断/损坏**的 11 MB 老版本（正常应 54 MB）。`file` 命令看 PE 头是合法的，但 `CreateProcessW` 直接返回 `ERROR_BAD_EXE_FORMAT`（Windows 内部校验不通过）。

**v2.2 已自动修**：GUI 启动前会 `cloudflared --version` 探活，启动时若报 193，会**自动从 4 个镜像**（GitHub 官方 → gh-proxy.com → ghfast.top → mirror.ghproxy.com）重下 54 MB 真版本，下载完透明重试。日志面板会显示进度。

如果自动重下也失败（网络问题），手动从 https://github.com/cloudflare/cloudflared/releases/latest 下载 `cloudflared-windows-amd64.exe` 重命名为 `cloudflared.exe` 覆盖 `tools/` 目录即可。

### Q15：为什么 `[API]` 启动日志里有乱码（`ģ�������ϣ�16.8s��`）？

Windows console 默认 GBK 编码，碰到 `ģ 型 加 载 完 成` 之外的非 GBK 字符（U+200 之后的 Unicode）会输出成 `?` 或乱码。**这是显示问题，不是数据问题**——磁盘上的 `uvicorn.log` 也是同样的乱码（除非用 UTF-8 阅读器看）。

v2.2 在 `backend/api.py` 启动时 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` 强制 UTF-8，**新启动的 uvicorn 日志会是干净的 UTF-8 中文**。老 log 文件还是历史乱码，无所谓。

### Q16：怎么在启动器里查看所有账号的密码？

v2.2 启动器左下「**👥 账号管理**」按钮，弹窗里直接列出**明文密码**：

- 表格列：账号、角色、密码、记忆数、最后登录、类型（超管 / 管理员 / 用户）
- 操作：刷新 / 复制密码 / 重置选中密码 / 关闭
- 后端走 `GET /api/admin/users`（需 admin token），密码字段由 `password_view` 加密字段解密
- **超管的密码只能在 `.env` 改**（`SUPER_ADMIN_PASSWORD`），重启后自动同步；面板里不让你重置自己避免锁出去

密码怎么存的：`password_view` 字段是 `HMAC-SHA256(.auth_secret, domain)` 派生的 key 做的对称加密 + HMAC tag 校验，登录仍走 bcrypt。详细见 `### 👥 账号管理面板` 章节。

### Q17：怎么让公网 URL 固定下来（不每次重启都换）？

v2.2 启动器左下「**🔧 隧道配置**」可切换到**命名隧道**模式，URL 跨重启永久不变（如 `chat.yourdomain.com`）。

前置：
1. Cloudflare 账号（免费）+ 一个自己的域名（任何注册商都行，NS 切到 Cloudflare）
2. 在 cmd 里跑一次：
   ```
   .\tools\cloudflared.exe tunnel login
   .\tools\cloudflared.exe tunnel create mychat
   .\tools\cloudflared.exe tunnel route dns mychat chat.yourdomain.com
   ```
3. 在启动器里填上 tunnel 名称 + hostname，保存

详见 `### 🔗 命名隧道（固定 URL）` 章节。命名隧道需要 Cloudflare 账号 + 域名（约 ¥30/年起的 `.xyz` 之类），如果不想花钱可以继续用快速隧道 —— 只是 URL 每次重启换。

---

## 🛠 故障排查

| 现象 | 原因 | 解决 |
|------|------|------|
| 启动报 `HF_ENDPOINT` 错误 | 镜像被设置成空字符串且网络不通 | `.env` 恢复 `HF_ENDPOINT=https://hf-mirror.com` |
| 启动卡在"正在加载 RAG 引擎…" | 模型下载中 | 看终端是否在打印 retry；设镜像 |
| `/api/chat` 返回 500 + "list index out of range" | Qdrant 旧数据格式不兼容 | 删 `memory_db/` 重启 |
| 端口被占用 | 8000 端口已用 | `uvicorn ... --port 8001` |
| DeepSeek 偶发空响应 | DeepSeek JSON mode 已知问题 | 降低 `TEMPERATURE` 到 0.3，或换 LLM |
| `No module named 'pydantic_settings'` | 没用 venv | `.\.venv\Scripts\activate` 后再 `pip install` |

---

## 📦 依赖一览

| 包 | 版本 | 用途 |
|----|------|------|
| `fastapi` / `uvicorn` | 0.115 / 0.32 | Web 框架 |
| `pydantic` / `pydantic-settings` | 2.9 / 2.6 | 配置 & 数据校验 |
| `langchain` / `langchain-openai` | 0.3.7 / 0.2.6 | LLM 编排 |
| `langchain-chroma` / `langchain-huggingface` | 0.2.2 / 0.1.2 | RAG |
| `chromadb` | 0.6.3 | Chroma 向量库 |
| `qdrant-client` | 1.12 | Qdrant 客户端（直连模式） |
| `sentence-transformers` | 3.2.1 | HF 嵌入模型后端 |
| `openai` / `tiktoken` | 1.54 / 0.8 | OpenAI 兼容客户端 / Token 计数 |
| `bcrypt` / `slowapi` | 4.2 / 0.1.9 | v2.1+ 密码哈希 / 限流 |

> 已移除：`mem0ai`（v2.0 不再依赖）

---

## 📊 性能对比（理论估算）

| 场景 | v1.0 | v2.0 |
|------|------|------|
| 冷启动时间 | 60-180s | 5-10s |
| 二次启动时间 | 30-60s | 2-3s |
| 单次聊天 LLM 调用 | 2 次 | 1 次 |
| 单次聊天 prompt token | ~2500 | ~1200 |
| 单次聊天总 token（含输出） | ~4000 | ~2200 |
| 每条角色设定启动成本 | 1 次 LLM 调用 | 0 次 |

---

## 📄 许可证

仅供学习与研究使用。
