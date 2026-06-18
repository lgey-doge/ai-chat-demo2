"""AI 角色扮演聊天 - 公网启动器（tkinter GUI）。

双击 "启动公网服务.bat" 调用本脚本。无需打开终端。

功能：
- 一键启动 / 停止 uvicorn + Cloudflare 隧道
- 实时显示 trycloudflare.com 公网 URL
- 启动/停止日志内嵌在本窗口中实时滚动（无需打开终端或记事本）
- 复制 URL / 在浏览器打开 / 创建桌面快捷方式
- 若 cloudflared.exe 损坏（WinError 193），自动从镜像重新下载
"""

from __future__ import annotations

import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

# 强制 stdout/stderr 为 UTF-8（避免 Windows 默认 GBK 撞到非 GBK 字符炸 print）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

ROOT = Path(__file__).resolve().parent
TOOLS_DIR = ROOT / "tools"
CLOUDFLARED = TOOLS_DIR / "cloudflared.exe"
PYTHON_EXE = ROOT / ".venv" / "Scripts" / "python.exe"
UVICORN_LOG = ROOT / "uvicorn.log"
CLOUDFLARED_LOG = ROOT / "cloudflared.log"
TUNNEL_CONFIG = TOOLS_DIR / "tunnel-config.json"  # 命名隧道配置

# cloudflared 把 cert / credentials 存在 ~/.cloudflared/（Windows = %USERPROFILE%\.cloudflared\）
CF_HOME = Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".cloudflared"
CF_CERT = CF_HOME / "cert.pem"  # cloudflared tunnel login 生成
START_SCRIPT = ROOT / "启动公网服务.bat"  # 仅做存在性检查

PORT = 8000
URL_RE = re.compile(r"https?://[a-z0-9\-]+\.trycloudflare\.com", re.IGNORECASE)
LOG_QUEUE: "queue.Queue[tuple[str, str]]" = queue.Queue(maxsize=5000)

# ── 镜像（与 启动公网服务.bat 保持一致） ──
CLOUDFLARED_MIRRORS = [
    ("GitHub 官方",      "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"),
    ("gh-proxy.com",     "https://gh-proxy.com/https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"),
    ("ghfast.top",       "https://ghfast.top/https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"),
    ("mirror.ghproxy.com", "https://mirror.ghproxy.com/https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"),
]


# ── 工具 ──
def is_port_open(host: str = "127.0.0.1", port: int = PORT, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def download_cloudflared(after_line, on_done) -> None:
    """后台线程：从镜像逐个尝试，下载完成后回调 on_done(success: bool)。"""
    tmp = CLOUDFLARED.with_suffix(".exe.tmp")
    if tmp.exists():
        try: tmp.unlink()
        except Exception: pass

    TOOLS_DIR.mkdir(parents=True, exist_ok=True)

    for i, (label, url) in enumerate(CLOUDFLARED_MIRRORS, 1):
        after_line(f"[cloudflared] 正在下载 {i}/{len(CLOUDFLARED_MIRRORS)}  {label} ...")
        try:
            ps = (
                "$ProgressPreference='SilentlyContinue';"
                f"try {{ Invoke-WebRequest -Uri '{url}' -OutFile '{tmp}' "
                "-UseBasicParsing -TimeoutSec 180; exit 0 } "
                "catch { exit 1 }"
            )
            r = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                capture_output=True, timeout=200,
            )
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 10_000_000:
                try: CLOUDFLARED.unlink()
                except Exception: pass
                tmp.replace(CLOUDFLARED)
                after_line(f"[cloudflared] ✓ 下载完成：{CLOUDFLARED.name} ({CLOUDFLARED.stat().st_size/1024/1024:.1f} MB)")
                on_done(True)
                return
        except Exception as e:
            after_line(f"[cloudflared] {label} 失败：{e}")
        finally:
            if tmp.exists():
                try: tmp.unlink()
                except Exception: pass
    after_line("[cloudflared] ✗ 所有镜像均失败，请检查网络后重试")
    on_done(False)


# ── 隧道模式配置 ──

def load_tunnel_config() -> dict:
    """读取隧道模式配置。文件不存在返回 quick 模式默认值。"""
    if not TUNNEL_CONFIG.exists():
        return {"mode": "quick", "tunnel_name": "", "hostname": ""}
    try:
        data = json.loads(TUNNEL_CONFIG.read_text(encoding="utf-8"))
        if data.get("mode") not in ("quick", "named"):
            data["mode"] = "quick"
        return data
    except Exception:
        return {"mode": "quick", "tunnel_name": "", "hostname": ""}


def save_tunnel_config(cfg: dict) -> None:
    TUNNEL_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    TUNNEL_CONFIG.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def get_tunnel_url(cfg: dict) -> str:
    """根据配置返回应该展示的 URL（named 模式直接用 hostname，quick 模式等提取）。"""
    if cfg.get("mode") == "named":
        host = (cfg.get("hostname") or "").strip()
        if host:
            return f"https://{host}"
    return ""


def is_cloudflared_logged_in() -> bool:
    """cert.pem 存在说明已经 `cloudflared tunnel login` 过了。"""
    return CF_CERT.exists()


# ── 主窗口 ──
class Launcher(tk.Tk):
    # 配色
    BG          = "#F7F1E3"   # 主背景：暖米色
    CARD        = "#FFFFFF"   # 卡片背景
    BORDER      = "#E6D9BC"   # 边框
    TEXT_DARK   = "#3D2C1A"   # 主文字
    TEXT_MUTED  = "#8B7355"   # 次要文字
    PRIMARY     = "#D9822B"   # 主橙色
    PRIMARY_DK  = "#B6691F"
    ACCENT      = "#5C8A5C"   # 运行中：柔和绿
    ERROR       = "#C25450"   # 错误：暗红
    NEUTRAL     = "#A89776"   # 停止/未启动：暖灰
    LOG_BG      = "#2A2419"   # 日志背景：深棕
    LOG_FG      = "#E8DCC4"
    LOG_UVICORN = "#FFD79A"
    LOG_CF      = "#9CCFE6"
    LOG_ERR     = "#FF8C7A"

    def __init__(self) -> None:
        super().__init__()
        self.title("AI 角色扮演聊天 · 公网启动器")
        self.geometry("640x720")
        self.minsize(620, 660)
        self.configure(bg=self.BG)
        self._clamp_window_to_screen()

        # 状态
        self.uvicorn_proc: subprocess.Popen | None = None
        self.cloudflared_proc: subprocess.Popen | None = None
        self.url: str = ""
        self.running = False
        self._super_pw = self._read_env("SUPER_ADMIN_PASSWORD")
        self._tunnel_cfg = load_tunnel_config()

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        # 用户拖动窗口后，自动把可见部分拉回主屏，防止又被挪到幽灵坐标
        self.bind("<Configure>", self._on_configure)
        self._start_seq_thread: threading.Thread | None = None
        self._log_drain_after_id: str | None = None
        self._drain_log_queue()
        self._periodic_check()
        self._refresh_tunnel_mode_label()

    def _on_configure(self, event) -> None:
        """拖动/缩放窗口时检查位置，离开主屏可见区就拉回来。"""
        # 只有顶层窗口的 Configure 事件（不带 widget）才处理，避免子控件抖动
        if event.widget is not self:
            return
        try:
            x = self.winfo_x()
            y = self.winfo_y()
            w = self.winfo_width()
            h = self.winfo_height()
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
            # 标题栏只要有几个像素露出屏幕就算"可见"
            visible = (x + 20 < sw and y + 10 < sh and x + w - 20 > 0 and y + h - 10 > 0)
            if not visible:
                nx = max(0, (sw - w) // 2)
                ny = max(0, (sh - h) // 4)
                self.geometry(f"+{nx}+{ny}")
        except Exception:
            pass

    # ── UI ──
    def _clamp_window_to_screen(self) -> None:
        """把窗口钉回主屏可见区域。

        Windows 多显示器场景下，上一次窗口在副屏，现在副屏断开了，
        窗口坐标会停留在 (-32000, -32000) 这种幽灵位置 —— 用户根本看不见。
        这里强制把窗口移到主屏中央偏左上，肉眼可见。
        """
        try:
            self.update_idletasks()
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
            # 主屏可用区（不算任务栏的话高度小一些，先简化用整屏）
            x = max(0, (sw - 640) // 2)
            y = max(0, (sh - 720) // 4)  # 偏上一点，别完全顶天
            self.geometry(f"640x720+{x}+{y}")
        except Exception:
            # 退化方案：放到 (0, 0)
            self.geometry("640x720+0+0")

    def _build_ui(self) -> None:
        try:
            ttk.Style().theme_use("clam")
        except tk.TclError:
            pass

        # 顶部标题条
        header = tk.Frame(self, bg=self.PRIMARY, height=52)
        header.pack(fill=tk.X)
        header.pack_propagate(False)
        tk.Label(
            header, text="  🎭  AI 角色扮演聊天 · 公网启动器",
            font=("Microsoft YaHei", 13, "bold"),
            bg=self.PRIMARY, fg="#FFFFFF",
        ).pack(side=tk.LEFT, padx=12, pady=14)
        tk.Label(
            header, text="v2.0",
            font=("Consolas", 9),
            bg=self.PRIMARY, fg="#FFE7B8",
        ).pack(side=tk.RIGHT, padx=14)

        # 状态条
        status = tk.Frame(self, bg=self.BG)
        status.pack(fill=tk.X, padx=20, pady=(16, 4))
        self.status_pill = tk.Label(
            status, text="  未启动  ",
            font=("Microsoft YaHei", 10, "bold"),
            bg=self.NEUTRAL, fg="#FFFFFF",
            padx=10, pady=4,
        )
        self.status_pill.pack(side=tk.LEFT)
        self.detail_lbl = tk.Label(
            status, text="准备就绪",
            font=("Microsoft YaHei", 10),
            bg=self.BG, fg=self.TEXT_MUTED,
        )
        self.detail_lbl.pack(side=tk.LEFT, padx=12)

        # URL 卡片
        url_card = tk.Frame(self, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1)
        url_card.pack(padx=20, pady=12, fill=tk.X)

        url_head = tk.Frame(url_card, bg=self.CARD)
        url_head.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(
            url_head, text="  公网 URL",
            font=("Microsoft YaHei", 10, "bold"),
            bg=self.CARD, fg=self.PRIMARY,
        ).pack(side=tk.LEFT)
        self.tunnel_mode_lbl = tk.Label(
            url_head, text="快速隧道（每次启动 URL 会变）",
            font=("Microsoft YaHei", 8), bg=self.CARD, fg=self.TEXT_MUTED,
        )
        self.tunnel_mode_lbl.pack(side=tk.LEFT, padx=12)

        self.url_var = tk.StringVar(value="（启动后自动显示）")
        url_row = tk.Frame(url_card, bg=self.CARD)
        url_row.pack(fill=tk.X, padx=12, pady=(0, 6))
        self.url_entry = tk.Entry(
            url_row, textvariable=self.url_var,
            font=("Consolas", 10), state="readonly",
            readonlybackground="#FBF6E9", fg=self.TEXT_DARK,
            relief=tk.FLAT, bd=0, highlightthickness=1,
            highlightbackground=self.BORDER, highlightcolor=self.PRIMARY,
        )
        self.url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6, padx=(0, 8))

        self.copy_btn = tk.Button(
            url_row, text="📋 复制", command=self.copy_url,
            font=("Microsoft YaHei", 9),
            bg="#F4E9CB", fg=self.TEXT_DARK, activebackground="#EBDDB8",
            relief=tk.FLAT, padx=10, pady=4, cursor="hand2", bd=0,
        )
        self.copy_btn.pack(side=tk.LEFT, padx=2)
        self.open_btn = tk.Button(
            url_row, text="🌐 打开", command=self.open_url,
            font=("Microsoft YaHei", 9),
            bg="#F4E9CB", fg=self.TEXT_DARK, activebackground="#EBDDB8",
            relief=tk.FLAT, padx=10, pady=4, cursor="hand2", bd=0,
        )
        self.open_btn.pack(side=tk.LEFT, padx=2)

        # 主按钮
        btn_row = tk.Frame(self, bg=self.BG)
        btn_row.pack(padx=20, pady=8, fill=tk.X)
        self.start_btn = tk.Button(
            btn_row, text="▶  启动服务", command=self.start_service,
            font=("Microsoft YaHei", 12, "bold"),
            bg=self.PRIMARY, fg="#FFFFFF", activebackground=self.PRIMARY_DK,
            relief=tk.FLAT, padx=24, pady=10, cursor="hand2", bd=0,
        )
        self.start_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.stop_btn = tk.Button(
            btn_row, text="■  停止服务", command=self.stop_service,
            font=("Microsoft YaHei", 12, "bold"),
            bg="#E5DBC8", fg=self.TEXT_DARK, activebackground="#D8C9A8",
            relief=tk.FLAT, padx=24, pady=10, cursor="hand2", bd=0,
            state=tk.DISABLED,
        )
        self.stop_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))

        # 日志区
        log_card = tk.Frame(self, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1)
        log_card.pack(padx=20, pady=10, fill=tk.BOTH, expand=True)

        log_head = tk.Frame(log_card, bg=self.CARD)
        log_head.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(
            log_head, text="  实时日志",
            font=("Microsoft YaHei", 10, "bold"),
            bg=self.CARD, fg=self.PRIMARY,
        ).pack(side=tk.LEFT)
        self.log_clear_btn = tk.Button(
            log_head, text="清空", command=self.clear_log,
            font=("Microsoft YaHei", 8),
            bg="#F0E8D5", fg=self.TEXT_MUTED, activebackground="#E8DEC3",
            relief=tk.FLAT, padx=8, pady=1, cursor="hand2", bd=0,
        )
        self.log_clear_btn.pack(side=tk.RIGHT)
        self.autoscroll_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            log_head, text="自动滚动", variable=self.autoscroll_var,
            font=("Microsoft YaHei", 8), bg=self.CARD, fg=self.TEXT_MUTED,
            activebackground=self.CARD, selectcolor=self.CARD,
            relief=tk.FLAT, bd=0,
        ).pack(side=tk.RIGHT, padx=8)

        text_frame = tk.Frame(log_card, bg=self.LOG_BG)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 12))

        self.log_text = tk.Text(
            text_frame,
            font=("Consolas", 9),
            bg=self.LOG_BG, fg=self.LOG_FG,
            relief=tk.FLAT, bd=0, wrap=tk.NONE,
            insertbackground=self.LOG_FG,
            state=tk.DISABLED, highlightthickness=0,
        )
        scroll_y = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        scroll_x = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=self.log_text.xview)
        self.log_text.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scroll_y.grid(row=0, column=1, sticky="ns")
        scroll_x.grid(row=1, column=0, sticky="ew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)

        # 日志标签颜色
        self.log_text.tag_configure("uvicorn", foreground=self.LOG_UVICORN)
        self.log_text.tag_configure("cloudflared", foreground=self.LOG_CF)
        self.log_text.tag_configure("error", foreground=self.LOG_ERR)
        self.log_text.tag_configure("meta", foreground="#A89878", font=("Consolas", 9, "italic"))
        self.log_text.tag_configure("url", foreground="#9CCFE6", font=("Consolas", 9, "bold"))

        # 底部：管理员 / 工具
        foot = tk.Frame(self, bg=self.BG)
        foot.pack(fill=tk.X, padx=20, pady=(2, 8))
        info_frame = tk.Frame(foot, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1)
        info_frame.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            info_frame, text="  超级管理员",
            font=("Microsoft YaHei", 9, "bold"),
            bg=self.CARD, fg=self.PRIMARY,
        ).pack(anchor=tk.W, padx=10, pady=(8, 0))
        tk.Label(
            info_frame, text="账号：路过而已doge",
            font=("Microsoft YaHei", 9), bg=self.CARD, fg=self.TEXT_DARK,
        ).pack(anchor=tk.W, padx=10)
        if self._super_pw:
            tk.Label(
                info_frame, text=f"密码：{self._super_pw}  (从 .env 读取)",
                font=("Consolas", 9), bg=self.CARD, fg=self.TEXT_DARK,
            ).pack(anchor=tk.W, padx=10, pady=(0, 8))
        else:
            tk.Label(
                info_frame, text="密码：⚠ 未在 .env 设置（启动时会自动生成并写入 uvicorn.log）",
                font=("Microsoft YaHei", 8), bg=self.CARD, fg=self.ERROR,
            ).pack(anchor=tk.W, padx=10, pady=(0, 8))

        tools = tk.Frame(foot, bg=self.BG)
        tools.pack(side=tk.LEFT, fill=tk.Y, padx=(10, 0))
        for label, cmd, color in [
            ("👥 账号管理", self.open_account_manager, "#F4E9CB"),
            ("🔧 隧道配置", self.open_tunnel_config,   "#F4E9CB"),
            ("🌐 本地管理", self.open_admin_console,   "#F0E8D5"),
            ("📂 日志文件", self.open_log,            "#F0E8D5"),
            ("🔗 桌面快捷方式", self.create_desktop_shortcut, "#F0E8D5"),
        ]:
            tk.Button(
                tools, text=label, command=cmd,
                font=("Microsoft YaHei", 8), bg=color, fg=self.TEXT_DARK,
                activebackground="#E8DEC3", relief=tk.FLAT, padx=8, pady=4,
                cursor="hand2", bd=0,
            ).pack(fill=tk.X, pady=2)

        tk.Label(
            self, text="⚠ 公网模式会清空本地账号和对话记忆（首次启动时）",
            font=("Microsoft YaHei", 8), bg=self.BG, fg=self.TEXT_MUTED,
        ).pack(pady=(0, 8))

    # ── 日志系统 ──
    def _log(self, source: str, text: str) -> None:
        """线程安全：把日志塞进队列，由 UI 线程消费。"""
        try:
            LOG_QUEUE.put_nowait((source, text))
        except queue.Full:
            pass

    def _drain_log_queue(self) -> None:
        try:
            self.log_text.configure(state=tk.NORMAL)
            while True:
                try:
                    source, text = LOG_QUEUE.get_nowait()
                except queue.Empty:
                    break
                tag = source if source in ("uvicorn", "cloudflared", "error", "meta", "url") else "meta"
                if "https://" in text and "trycloudflare.com" in text:
                    tag = "url"
                self.log_text.insert(tk.END, text, tag)
            # 限制行数：保留最后 1500 行
            line_count = int(self.log_text.index("end-1c").split(".")[0])
            if line_count > 1500:
                self.log_text.delete("1.0", f"{line_count - 1500}.0")
            if self.autoscroll_var.get():
                self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)
        except Exception:
            pass
        self._log_drain_after_id = self.after(80, self._drain_log_queue)

    def clear_log(self) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _refresh_tunnel_mode_label(self) -> None:
        """根据当前配置刷新 URL 卡片顶部的模式标签。"""
        if not hasattr(self, "tunnel_mode_lbl"):
            return
        cfg = self._tunnel_cfg
        if cfg.get("mode") == "named" and cfg.get("hostname"):
            self.tunnel_mode_lbl.config(
                text=f"命名隧道 · https://{cfg['hostname']}",
                fg=self.ACCENT,
            )
        else:
            self.tunnel_mode_lbl.config(
                text="快速隧道（每次启动 URL 会变）",
                fg=self.TEXT_MUTED,
            )

    # ── .env 读取 ──
    def _read_env(self, key: str) -> str:
        env_file = ROOT / ".env"
        if not env_file.exists():
            return ""
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith(f"{key}="):
                    return line.split("=", 1)[1].strip()
        except Exception:
            pass
        return ""

    # ── 状态指示 ──
    def _set_status(self, label: str, detail: str = "", color: str = NEUTRAL) -> None:
        def _u():
            self.status_pill.config(text=f"  {label}  ", bg=color)
            if detail:
                self.detail_lbl.config(text=detail)
        self.after(0, _u)

    # ── 启动 ──
    def start_service(self) -> None:
        if self.running:
            return
        if not PYTHON_EXE.exists():
            messagebox.showerror("错误", f"找不到 {PYTHON_EXE}\n请确认 venv 已创建。")
            return

        if not self._super_pw:
            if not messagebox.askyesno(
                "提示",
                "未在 .env 配置 SUPER_ADMIN_PASSWORD。\n\n"
                "启动时会自动生成 16 位随机密码，并写入 uvicorn.log。\n"
                "你要现在继续吗？",
            ):
                return

        self.running = True
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.url_var.set("（准备中…）")
        self._set_status("启动中", "正在准备…", self.PRIMARY)

        self._log("meta", "\n─────────  开始启动  ─────────\n")
        self._start_seq_thread = threading.Thread(target=self._start_sequence, daemon=True)
        self._start_seq_thread.start()

    def _start_sequence(self) -> None:
        try:
            # 1) cloudflared
            if not CLOUDFLARED.exists() or self._cloudflared_is_broken():
                self._log("meta", "[cloudflared] 未找到或文件异常，开始下载…\n")
                self._download_then_retry()
                return

            # 2) 清理旧 log
            for log in (UVICORN_LOG, CLOUDFLARED_LOG):
                if log.exists():
                    try: log.unlink()
                    except Exception: pass

            # 3) 启动 uvicorn
            self._set_status("启动中", "正在启动 FastAPI…", self.PRIMARY)
            self._log("meta", "[uvicorn] 启动 backend.main:app ...\n")
            try:
                self.uvicorn_proc = subprocess.Popen(
                    [str(PYTHON_EXE), "-m", "uvicorn", "backend.main:app",
                     "--host", "0.0.0.0", "--port", str(PORT)],
                    cwd=str(ROOT),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
            except OSError as e:
                self._fail_start(f"uvicorn 启动失败：{e}")
                return
            threading.Thread(
                target=self._pipe_reader,
                args=(self.uvicorn_proc, UVICORN_LOG, "uvicorn"),
                daemon=True,
            ).start()

            # 4) 等端口
            self._set_status("启动中", "等待 FastAPI 就绪…", self.PRIMARY)
            deadline = time.time() + 60
            while time.time() < deadline:
                if self.uvicorn_proc.poll() is not None:
                    self._fail_start("uvicorn 进程意外退出，请看上方日志")
                    return
                if is_port_open(port=PORT):
                    break
                time.sleep(0.5)
            else:
                self._fail_start("FastAPI 60 秒内未启动")
                self._kill_proc(self.uvicorn_proc)
                return

            # 5) 启动 cloudflared —— 按配置走 quick 或 named 模式
            self._set_status("启动中", "正在建立 Cloudflare 隧道…", self.PRIMARY)
            cfg = self._tunnel_cfg
            if cfg.get("mode") == "named" and cfg.get("tunnel_name"):
                # 命名隧道：固定 URL，命令是 `cloudflared tunnel run <name>`
                tunnel_name = cfg["tunnel_name"].strip()
                if not is_cloudflared_logged_in():
                    self._fail_start(
                        "命名隧道模式需要先 `cloudflared tunnel login`\n"
                        f"（看 ~/.cloudflared/cert.pem 是否存在）\n"
                        f"当前路径：{CF_HOME}"
                    )
                    self._kill_proc(self.uvicorn_proc)
                    return
                expected_url = get_tunnel_url(cfg)
                self._log("meta",
                    f"[cloudflared] 命名隧道: tunnel run {tunnel_name}\n"
                    f"[cloudflared] 目标 URL: {expected_url}\n")
                cf_cmd = [str(CLOUDFLARED), "tunnel", "run", tunnel_name]
            else:
                # 快速隧道：随机 URL，命令是 `cloudflared tunnel --url ...`
                self._log("meta", "[cloudflared] 快速隧道: tunnel --url ...\n")
                cf_cmd = [str(CLOUDFLARED), "tunnel", "--url", f"http://localhost:{PORT}"]
                expected_url = ""

            try:
                self.cloudflared_proc = subprocess.Popen(
                    cf_cmd,
                    cwd=str(ROOT),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
            except OSError as e:
                if getattr(e, "winerror", None) == 193 or e.errno == 22 or "193" in str(e):
                    self._log("error", f"[cloudflared] 启动失败（{e}），准备重新下载…\n")
                    self._kill_proc(self.uvicorn_proc)
                    self._download_then_retry()
                    return
                self._fail_start(f"cloudflared 启动失败：{e}")
                self._kill_proc(self.uvicorn_proc)
                return
            threading.Thread(
                target=self._pipe_reader,
                args=(self.cloudflared_proc, CLOUDFLARED_LOG, "cloudflared"),
                daemon=True,
            ).start()

            # 6) 等待 URL
            if expected_url:
                # 命名隧道：URL 是固定的，等 cloudflared 注册成功即可（log 里会出现 Connection established）
                self._set_status("启动中", f"等待 {expected_url} 注册…", self.PRIMARY)
                deadline2 = time.time() + 60
                ready = False
                while time.time() < deadline2:
                    if self.cloudflared_proc.poll() is not None:
                        self._fail_start("cloudflared 进程已退出，请看上方日志")
                        return
                    try:
                        content = CLOUDFLARED_LOG.read_text(encoding="utf-8", errors="ignore")
                        # 命名隧道 log 里会出现 "Registered tunnel connection" 或 "Connection established"
                        if "Registered tunnel connection" in content or "Connection established" in content:
                            ready = True
                            break
                    except Exception:
                        pass
                    time.sleep(0.5)
                if ready:
                    self.url = expected_url
                    self._log("url", f"\n✓ 命名隧道已就绪：{self.url}\n\n")
                    self.after(0, self._on_url_ready)
                    return
                self._fail_start(f"60 秒内 {expected_url} 未注册成功，请看 cloudflared.log")
            else:
                # 快速隧道：从 log 提取 trycloudflare URL
                self._set_status("启动中", "等待公网 URL…", self.PRIMARY)
                deadline2 = time.time() + 60
                while time.time() < deadline2:
                    if self.cloudflared_proc.poll() is not None:
                        self._fail_start("cloudflared 进程已退出，请看上方日志")
                        return
                    try:
                        content = CLOUDFLARED_LOG.read_text(encoding="utf-8", errors="ignore")
                        m = URL_RE.search(content)
                        if m:
                            self.url = m.group(0)
                            self._log("url", f"\n✓ 公网 URL 已就绪：{self.url}\n\n")
                            self.after(0, self._on_url_ready)
                            return
                    except Exception:
                        pass
                    time.sleep(0.5)
                self._fail_start("60 秒内未提取到 URL，请看上方日志")
        except Exception as e:
            self._fail_start(f"启动过程异常：{e}")

    def _cloudflared_is_broken(self) -> bool:
        """简单探活：版本探测失败即认为损坏。"""
        try:
            r = subprocess.run(
                [str(CLOUDFLARED), "--version"],
                capture_output=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return r.returncode != 0
        except Exception:
            return True

    def _download_then_retry(self) -> None:
        """下载完成后重置 running 标志并重新发起 start_service。"""
        def on_done(success: bool):
            if success:
                self._log("meta", "[cloudflared] 下载完成，重试启动…\n")
                # 重新走 start_service 路径
                self.after(0, self._reset_and_restart)
            else:
                self._fail_start("cloudflared 下载失败，请检查网络后重试")
        threading.Thread(
            target=download_cloudflared,
            args=(self._log, on_done),
            daemon=True,
        ).start()

    def _reset_and_restart(self) -> None:
        self.running = False
        self.start_service()

    # ── 子进程 stdout 流转发 ──
    def _pipe_reader(self, proc: subprocess.Popen, log_path: Path, source: str) -> None:
        """在独立线程里读 Popen 的 stdout，写到 log 文件 + 推到 GUI 队列。"""
        try:
            with open(log_path, "ab", buffering=0) as f:
                stream = proc.stdout
                if stream is None:
                    return
                for line in iter(stream.readline, b""):
                    if not line:
                        break
                    f.write(line)
                    try:
                        text = line.decode("utf-8", errors="replace")
                    except Exception:
                        text = str(line)
                    self._log(source, text)
                try: stream.close()
                except Exception: pass
        except Exception as e:
            self._log("error", f"[{source}] 日志读取异常：{e}\n")

    # ── 失败 / 成功 ──
    def _fail_start(self, msg: str) -> None:
        def _u():
            self.running = False
            self.url = ""
            self.url_var.set(f"（{msg}）")
            self._set_status("启动失败", msg, self.ERROR)
            self.start_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            self._log("error", f"\n✗ 启动失败：{msg}\n")
        self.after(0, _u)

    def _kill_proc(self, proc) -> None:
        try:
            if proc and proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=3)
                except Exception: proc.kill()
        except Exception:
            pass

    def _on_url_ready(self) -> None:
        self.url_var.set(self.url)
        self._set_status("运行中", self.url, self.ACCENT)

    # ── 停止 ──
    def stop_service(self) -> None:
        if not self.running:
            return
        self._log("meta", "\n─────────  正在停止  ─────────\n")
        self._kill_proc(getattr(self, "cloudflared_proc", None))
        self._kill_proc(getattr(self, "uvicorn_proc", None))
        subprocess.run(["taskkill", "/F", "/IM", "cloudflared.exe"],
                       capture_output=True, check=False)
        self.uvicorn_proc = None
        self.cloudflared_proc = None
        self.running = False
        self.url = ""
        self.url_var.set("（已停止）")
        self._set_status("已停止", "", self.NEUTRAL)
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        self._log("meta", "✓ 已停止所有子进程\n")

    # ── UI 行为 ──
    def copy_url(self) -> None:
        if not self.url:
            messagebox.showinfo("提示", "URL 还没出来，请稍等")
            return
        self.clipboard_clear()
        self.clipboard_append(self.url)
        self.update()
        messagebox.showinfo("已复制", f"公网 URL 已复制到剪贴板：\n\n{self.url}")

    def open_url(self) -> None:
        if not self.url:
            messagebox.showinfo("提示", "URL 还没出来，请稍等")
            return
        webbrowser.open(self.url)

    def open_admin_console(self) -> None:
        webbrowser.open(f"http://localhost:{PORT}")

    def open_tunnel_config(self) -> None:
        """打开隧道配置对话框：选 quick / named + 填 named 隧道参数。"""
        TunnelConfigDialog(self)

    def open_account_manager(self) -> None:
        """打开账号管理面板：列出所有账号 + 明文密码 + 角色 + 记忆数。
        数据来自后端 GET /api/admin/users（需要 admin token）。
        """
        if not is_port_open(port=PORT):
            messagebox.showwarning("提示", f"服务还没起来（{PORT} 端口未开）。\n请先点「启动服务」。")
            return
        # 1) 拿到本地 admin token
        token = self._get_admin_token()
        if not token:
            return
        # 2) 拉账号列表
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{PORT}/api/admin/users",
                headers={"Authorization": f"Bearer {token}"},
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                payload = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            messagebox.showerror("错误", f"拉账号列表失败：{e}")
            return
        # 3) 弹窗
        AccountManagerDialog(self, payload, token)

    def open_log(self) -> None:
        try:
            opened = False
            for log in (UVICORN_LOG, CLOUDFLARED_LOG):
                if log.exists():
                    os.startfile(str(log))  # type: ignore[attr-defined]
                    opened = True
            if not opened:
                messagebox.showinfo("提示", "日志文件还没生成，先启动一次服务")
        except Exception as e:
            messagebox.showerror("错误", str(e))

    def _get_admin_token(self) -> str | None:
        """登录超管拿到 Bearer token，供 /api/admin/* 用。

        优先用 .env 里的 SUPER_ADMIN_PASSWORD；没有就弹窗让用户输入。
        """
        pw = self._super_pw
        if not pw:
            pw = self._prompt_admin_password()
            if pw is None:
                return None
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{PORT}/api/auth/login",
                data=json.dumps({"username": "路过而已doge", "password": pw}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
            return data.get("token", "")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            messagebox.showerror(
                "登录失败",
                f"超管登录失败 ({e.code})\n{body}\n\n请检查 .env 里的 SUPER_ADMIN_PASSWORD。",
            )
            return None
        except Exception as e:
            messagebox.showerror("登录失败", str(e))
            return None

    def _prompt_admin_password(self) -> str | None:
        """让用户手动输入超管密码（.env 没配时用）。"""
        dialog = tk.Toplevel(self)
        dialog.title("输入超管密码")
        dialog.geometry("360x140")
        dialog.configure(bg=self.BG)
        dialog.transient(self)
        dialog.grab_set()
        tk.Label(
            dialog, text=".env 里没配 SUPER_ADMIN_PASSWORD。\n请输入当前超管密码：",
            font=("Microsoft YaHei", 10), bg=self.BG, fg=self.TEXT_DARK,
        ).pack(padx=16, pady=(16, 8), anchor=tk.W)
        pw_var = tk.StringVar()
        entry = tk.Entry(dialog, textvariable=pw_var, show="*",
                         font=("Consolas", 11), relief=tk.FLAT,
                         highlightthickness=1, highlightbackground=self.BORDER)
        entry.pack(padx=16, fill=tk.X, ipady=6)
        entry.focus_set()

        result: list[str] = []

        def ok():
            result.append(pw_var.get())
            dialog.destroy()

        def cancel():
            dialog.destroy()

        btn_row = tk.Frame(dialog, bg=self.BG)
        btn_row.pack(pady=12)
        tk.Button(btn_row, text="确定", command=ok, font=("Microsoft YaHei", 10),
                  bg=self.PRIMARY, fg="#FFFFFF", relief=tk.FLAT, padx=16, pady=4,
                  activebackground=self.PRIMARY_DK, bd=0, cursor="hand2").pack(side=tk.LEFT, padx=6)
        tk.Button(btn_row, text="取消", command=cancel, font=("Microsoft YaHei", 10),
                  bg="#E5DBC8", fg=self.TEXT_DARK, relief=tk.FLAT, padx=16, pady=4,
                  activebackground="#D8C9A8", bd=0, cursor="hand2").pack(side=tk.LEFT, padx=6)
        dialog.bind("<Return>", lambda e: ok())
        dialog.bind("<Escape>", lambda e: cancel())
        self.wait_window(dialog)
        return result[0] if result else None

    def create_desktop_shortcut(self) -> None:
        target = ROOT / "启动公网服务.bat"
        if not target.exists():
            messagebox.showwarning("提示", f"找不到 {target.name}")
            return

        desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
        desktop.mkdir(parents=True, exist_ok=True)
        shortcut_path = desktop / "AIChat-Launcher.lnk"

        ps_cmd = (
            f"$ws = New-Object -ComObject WScript.Shell;"
            f"$s = $ws.CreateShortcut('{shortcut_path}');"
            f"$s.TargetPath = '{target}';"
            f"$s.WorkingDirectory = '{ROOT}';"
            f"$s.WindowStyle = 7;"
            f"$s.IconLocation = 'shell32.dll,13';"
            f"$s.Description = 'AI Chat Public Launcher';"
            f"$s.Save()"
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
                check=True, capture_output=True, timeout=15,
            )
            if shortcut_path.exists():
                messagebox.showinfo("成功", f"桌面快捷方式已创建：\n{shortcut_path}")
            else:
                messagebox.showerror("失败", "PowerShell 未报错但 .lnk 不存在")
        except subprocess.CalledProcessError as e:
            messagebox.showerror("失败", f"PowerShell 错误：\n{e.stderr.decode('utf-8', errors='ignore')[:300]}")
        except Exception as e:
            messagebox.showerror("失败", str(e))

    def _periodic_check(self) -> None:
        if self.running:
            dead = []
            if self.uvicorn_proc is not None and self.uvicorn_proc.poll() is not None:
                dead.append("uvicorn")
            if self.cloudflared_proc is not None and self.cloudflared_proc.poll() is not None:
                dead.append("cloudflared")
            if dead:
                self.running = False
                self.url = ""
                self.url_var.set(f"（{' / '.join(dead)} 进程已退出）")
                self._set_status("已停止", "进程意外退出", self.NEUTRAL)
                self.start_btn.config(state=tk.NORMAL)
                self.stop_btn.config(state=tk.DISABLED)
        self.after(2000, self._periodic_check)

    def on_close(self) -> None:
        if self.running:
            if not messagebox.askyesno("确认", "服务还在运行。\n关闭窗口将停止服务，确定吗？"):
                return
            self.stop_service()
        self.destroy()


# ── 账号管理对话框 ──
class AccountManagerDialog:
    """列出所有账号 + 明文密码 + 角色 + 记忆数。
    支持：刷新、复制密码、重置某用户密码。
    """

    def __init__(self, parent: tk.Tk, payload: dict, token: str) -> None:
        self.parent = parent
        self.token = token
        self.payload = payload
        self.users: list[dict] = payload.get("users", [])

        self.win = tk.Toplevel(parent)
        self.win.title("账号管理 · AI 角色扮演聊天")
        self.win.geometry("780x520")
        self.win.minsize(720, 460)
        self.win.configure(bg=parent.BG)
        self.win.transient(parent)

        self._build()
        self._populate()

    def _build(self) -> None:
        L = self.parent
        # 顶部说明条
        tk.Label(
            self.win,
            text="  账号管理（仅超管可见）— 数据来自后端 /api/admin/users",
            font=("Microsoft YaHei", 10, "bold"), bg=L.BG, fg=L.PRIMARY,
        ).pack(fill=tk.X, padx=12, pady=(12, 4))

        # 提示
        tk.Label(
            self.win,
            text="密码列：admin 接口解密的明文（用于查看/管理）；新注册/改密码后会自动同步。",
            font=("Microsoft YaHei", 8), bg=L.BG, fg=L.TEXT_MUTED,
        ).pack(fill=tk.X, padx=14, anchor=tk.W)

        # Treeview
        tree_frame = tk.Frame(self.win, bg=L.CARD, highlightbackground=L.BORDER, highlightthickness=1)
        tree_frame.pack(padx=12, pady=8, fill=tk.BOTH, expand=True)

        cols = ("username", "role", "password", "memory_count", "last_login", "is_super")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="browse", height=12)
        self.tree.heading("username", text="账号")
        self.tree.heading("role", text="角色")
        self.tree.heading("password", text="密码")
        self.tree.heading("memory_count", text="记忆数")
        self.tree.heading("last_login", text="最后登录")
        self.tree.heading("is_super", text="类型")
        self.tree.column("username", width=120, anchor=tk.W)
        self.tree.column("role", width=80, anchor=tk.CENTER)
        self.tree.column("password", width=180, anchor=tk.W)
        self.tree.column("memory_count", width=70, anchor=tk.CENTER)
        self.tree.column("last_login", width=170, anchor=tk.W)
        self.tree.column("is_super", width=80, anchor=tk.CENTER)

        # 行配色
        self.tree.tag_configure("super", background="#FFE7B8")
        self.tree.tag_configure("admin", background="#FBF6E9")
        self.tree.tag_configure("user",  background="#FFFFFF")
        self.tree.tag_configure("no_view", foreground="#A89776")

        vsb = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        # 操作按钮
        btn_row = tk.Frame(self.win, bg=L.BG)
        btn_row.pack(fill=tk.X, padx=12, pady=(4, 12))
        tk.Button(
            btn_row, text="🔄 刷新", command=self._refresh,
            font=("Microsoft YaHei", 9), bg=L.CARD, fg=L.TEXT_DARK,
            activebackground="#F0E8D5", relief=tk.FLAT, padx=12, pady=6,
            cursor="hand2", bd=0, highlightbackground=L.BORDER, highlightthickness=1,
        ).pack(side=tk.LEFT, padx=2)
        tk.Button(
            btn_row, text="📋 复制密码", command=self._copy_selected_password,
            font=("Microsoft YaHei", 9), bg="#F4E9CB", fg=L.TEXT_DARK,
            activebackground="#EBDDB8", relief=tk.FLAT, padx=12, pady=6,
            cursor="hand2", bd=0,
        ).pack(side=tk.LEFT, padx=2)
        tk.Button(
            btn_row, text="🔑 重置选中密码", command=self._reset_selected_password,
            font=("Microsoft YaHei", 9), bg="#F4D7C9", fg=L.TEXT_DARK,
            activebackground="#EBC7B5", relief=tk.FLAT, padx=12, pady=6,
            cursor="hand2", bd=0,
        ).pack(side=tk.LEFT, padx=2)
        tk.Button(
            btn_row, text="关闭", command=self.win.destroy,
            font=("Microsoft YaHei", 9), bg="#E5DBC8", fg=L.TEXT_DARK,
            activebackground="#D8C9A8", relief=tk.FLAT, padx=16, pady=6,
            cursor="hand2", bd=0,
        ).pack(side=tk.RIGHT, padx=2)

        # 帮助文本
        tk.Label(
            self.win,
            text="提示：超管的密码 = .env 里 SUPER_ADMIN_PASSWORD（重启后自动同步）。其他用户的密码 = 注册时输入或被重置时随机生成。",
            font=("Microsoft YaHei", 8), bg=L.BG, fg=L.TEXT_MUTED,
            wraplength=750, justify=tk.LEFT,
        ).pack(fill=tk.X, padx=14, pady=(0, 10))

    def _populate(self) -> None:
        # 清空
        for item in self.tree.get_children():
            self.tree.delete(item)
        for u in self.users:
            tag = "super" if u.get("is_super_admin") else ("admin" if u.get("role") == "admin" else "user")
            pw_display = u.get("password") or "— (无 view 字段，需重置) —"
            extra_tags = ("no_view",) if not u.get("has_password_view") else ()
            last_login = u.get("last_login")
            last_login_str = (
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last_login))
                if last_login else "—"
            )
            self.tree.insert(
                "", tk.END,
                values=(
                    u.get("username", ""),
                    u.get("role", "user"),
                    pw_display,
                    u.get("memory_count", 0),
                    last_login_str,
                    "👑 超管" if u.get("is_super_admin") else ("管理员" if u.get("role") == "admin" else "用户"),
                ),
                tags=(tag,) + extra_tags,
            )

    def _selected_username(self) -> str | None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先在表格里选一个账号。", parent=self.win)
            return None
        return self.tree.item(sel[0])["values"][0]

    def _copy_selected_password(self) -> None:
        username = self._selected_username()
        if not username:
            return
        user = next((u for u in self.users if u["username"] == username), None)
        if not user or not user.get("password"):
            messagebox.showwarning("提示", f"账号 {username!r} 没有可读的 view 密码。\n请用「重置密码」生成新密码。", parent=self.win)
            return
        self.parent.clipboard_clear()
        self.parent.clipboard_append(user["password"])
        self.parent.update()
        messagebox.showinfo("已复制", f"{username} 的密码已复制到剪贴板。", parent=self.win)

    def _reset_selected_password(self) -> None:
        username = self._selected_username()
        if not username:
            return
        user = next((u for u in self.users if u["username"] == username), None)
        if user and user.get("is_super_admin"):
            messagebox.showwarning(
                "不能重置",
                "超级管理员的密码不能在启动器里重置（会被自己锁出去）。\n"
                "改 .env 的 SUPER_ADMIN_PASSWORD，重启服务即可自动同步。",
                parent=self.win,
            )
            return
        if not messagebox.askyesno(
            "确认",
            f"将 {username!r} 的密码重置为随机值？\n旧密码立即失效，对方需要用新密码重新登录。",
            parent=self.win,
        ):
            return
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{PORT}/api/admin/reset-password",
                data=json.dumps({"username": username}).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {self.token}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            messagebox.showerror("重置失败", f"{e.code}\n{body}", parent=self.win)
            return
        except Exception as e:
            messagebox.showerror("重置失败", str(e), parent=self.win)
            return
        new_pw = data.get("new_password", "")
        # 刷新列表
        self._refresh()
        messagebox.showinfo(
            "重置成功",
            f"{username} 的新密码：\n\n{new_pw}\n\n（已自动复制到剪贴板）",
            parent=self.win,
        )
        self.parent.clipboard_clear()
        self.parent.clipboard_append(new_pw)
        self.parent.update()

    def _refresh(self) -> None:
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{PORT}/api/admin/users",
                headers={"Authorization": f"Bearer {self.token}"},
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                self.payload = json.loads(r.read().decode("utf-8"))
            self.users = self.payload.get("users", [])
            self._populate()
        except Exception as e:
            messagebox.showerror("刷新失败", str(e), parent=self.win)


# ── 隧道配置对话框 ──
class TunnelConfigDialog:
    """让用户在「快速隧道（随机 URL）」和「命名隧道（固定 URL）」之间切换。

    命名隧道模式需要：
    1. 拥有 Cloudflare 账号 + 自己的域名（已经加到 Cloudflare）
    2. 跑过一次 `cloudflared tunnel login`（会在 %USERPROFILE%\\.cloudflared\\cert.pem 写入证书）
    3. 跑过一次 `cloudflared tunnel create <name>`（创建 tunnel 并写 credentials json）
    4. 跑过一次 `cloudflared tunnel route dns <name> <hostname>`（把 hostname 绑到 tunnel）

    这里只让用户填 tunnel_name 和 hostname，命令本身需要在 cmd 里手动跑。
    """

    def __init__(self, parent: tk.Tk) -> None:
        self.parent = parent
        self.cfg = load_tunnel_config()
        self.result_saved = False

        self.win = tk.Toplevel(parent)
        self.win.title("隧道配置 · AI 角色扮演聊天")
        self.win.geometry("640x540")
        self.win.minsize(600, 500)
        self.win.configure(bg=parent.BG)
        self.win.transient(parent)

        self._build()
        self._refresh_login_status()

    def _build(self) -> None:
        L = self.parent
        # 顶部说明
        tk.Label(
            self.win,
            text="  隧道模式：控制公网 URL 是否固定",
            font=("Microsoft YaHei", 12, "bold"),
            bg=L.BG, fg=L.PRIMARY,
        ).pack(fill=tk.X, padx=12, pady=(12, 4))
        tk.Label(
            self.win,
            text="快速隧道免配置但每次重启 URL 都换；命名隧道配置一次永久固定。",
            font=("Microsoft YaHei", 9), bg=L.BG, fg=L.TEXT_MUTED,
        ).pack(fill=tk.X, padx=14, anchor=tk.W)

        # 模式选择
        mode_frame = tk.LabelFrame(
            self.win, text="  模式  ",
            font=("Microsoft YaHei", 10, "bold"),
            bg=L.CARD, fg=L.PRIMARY, bd=1, relief=tk.SOLID,
        )
        mode_frame.pack(padx=14, pady=10, fill=tk.X)

        self.mode_var = tk.StringVar(value=self.cfg.get("mode", "quick"))
        tk.Radiobutton(
            mode_frame, text="快速隧道（每次启动随机 URL，无需配置）",
            variable=self.mode_var, value="quick",
            font=("Microsoft YaHei", 9), bg=L.CARD, fg=L.TEXT_DARK,
            activebackground=L.CARD, selectcolor=L.CARD,
            command=self._on_mode_change,
        ).pack(anchor=tk.W, padx=14, pady=(8, 2))
        tk.Radiobutton(
            mode_frame, text="命名隧道（固定 URL，需 Cloudflare 账号 + 自有域名）",
            variable=self.mode_var, value="named",
            font=("Microsoft YaHei", 9), bg=L.CARD, fg=L.TEXT_DARK,
            activebackground=L.CARD, selectcolor=L.CARD,
            command=self._on_mode_change,
        ).pack(anchor=tk.W, padx=14, pady=(2, 8))

        # 登录状态指示
        self.login_status_lbl = tk.Label(
            mode_frame, text="", font=("Microsoft YaHei", 9),
            bg=L.CARD, fg=L.TEXT_MUTED, justify=tk.LEFT,
        )
        self.login_status_lbl.pack(anchor=tk.W, padx=14, pady=(0, 8), fill=tk.X)

        # named 隧道参数
        param_frame = tk.LabelFrame(
            self.win, text="  命名隧道参数  ",
            font=("Microsoft YaHei", 10, "bold"),
            bg=L.CARD, fg=L.PRIMARY, bd=1, relief=tk.SOLID,
        )
        param_frame.pack(padx=14, pady=6, fill=tk.X)

        # tunnel_name
        tk.Label(param_frame, text="Tunnel 名称（`cloudflared tunnel create <这里>` 时取的）",
                 font=("Microsoft YaHei", 9), bg=L.CARD, fg=L.TEXT_DARK
                 ).grid(row=0, column=0, sticky=tk.W, padx=12, pady=(10, 2))
        self.tunnel_name_var = tk.StringVar(value=self.cfg.get("tunnel_name", ""))
        tn_entry = tk.Entry(param_frame, textvariable=self.tunnel_name_var,
                            font=("Consolas", 10), relief=tk.FLAT, bd=0,
                            highlightthickness=1, highlightbackground=L.BORDER)
        tn_entry.grid(row=1, column=0, sticky=tk.EW, padx=12, pady=(0, 8), ipady=4)

        # hostname
        tk.Label(param_frame, text="公网域名（如 chat.example.com，已经 `route dns` 绑到 tunnel 上）",
                 font=("Microsoft YaHei", 9), bg=L.CARD, fg=L.TEXT_DARK
                 ).grid(row=2, column=0, sticky=tk.W, padx=12, pady=(4, 2))
        self.hostname_var = tk.StringVar(value=self.cfg.get("hostname", ""))
        h_entry = tk.Entry(param_frame, textvariable=self.hostname_var,
                           font=("Consolas", 10), relief=tk.FLAT, bd=0,
                           highlightthickness=1, highlightbackground=L.BORDER)
        h_entry.grid(row=3, column=0, sticky=tk.EW, padx=12, pady=(0, 10), ipady=4)
        param_frame.columnconfigure(0, weight=1)

        # 操作按钮
        btn_row = tk.Frame(self.win, bg=L.BG)
        btn_row.pack(fill=tk.X, padx=14, pady=8)
        tk.Button(
            btn_row, text="保存", command=self._save,
            font=("Microsoft YaHei", 10, "bold"),
            bg=L.PRIMARY, fg="#FFFFFF", activebackground=L.PRIMARY_DK,
            relief=tk.FLAT, padx=18, pady=6, cursor="hand2", bd=0,
        ).pack(side=tk.LEFT, padx=2)
        tk.Button(
            btn_row, text="取消", command=self.win.destroy,
            font=("Microsoft YaHei", 10),
            bg="#E5DBC8", fg=L.TEXT_DARK, activebackground="#D8C9A8",
            relief=tk.FLAT, padx=18, pady=6, cursor="hand2", bd=0,
        ).pack(side=tk.RIGHT, padx=2)

        # 帮助文本
        help_text = (
            "命名隧道一次性配置步骤（在 cmd 里跑）：\n"
            "  1. 先把域名加到 Cloudflare（任何注册商都行，Cloudflare 控制台引导改 NS）\n"
            "  2. cloudflared tunnel login            # 浏览器授权，生成 cert.pem\n"
            "  3. cloudflared tunnel create mychat    # 创建 tunnel\n"
            "  4. cloudflared tunnel route dns mychat chat.example.com   # DNS 绑定\n"
            "  5. 把上面两个字段填好，保存\n\n"
            "之后每次启动服务都用这个固定 URL。\n"
            "要回退到随机 URL：选「快速隧道」→ 保存。"
        )
        tk.Label(
            self.win, text=help_text, font=("Consolas", 9),
            bg=L.BG, fg=L.TEXT_MUTED, justify=tk.LEFT, anchor=tk.NW,
        ).pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 12))

        self._on_mode_change()

    def _on_mode_change(self) -> None:
        # named 模式下背景给个提示色
        L = self.parent
        if self.mode_var.get() == "named":
            self.win.configure(bg=L.BG)
        self._refresh_login_status()

    def _refresh_login_status(self) -> None:
        if is_cloudflared_logged_in():
            self.login_status_lbl.config(
                text=f"✓ 已登录：{CF_CERT} 存在",
                fg=self.parent.ACCENT,
            )
        else:
            self.login_status_lbl.config(
                text=f"✗ 未登录：找不到 {CF_CERT}\n  → 在 cmd 里跑 `cloudflared tunnel login` 完成授权",
                fg=self.parent.ERROR,
            )

    def _save(self) -> None:
        new_cfg = {
            "mode": self.mode_var.get(),
            "tunnel_name": self.tunnel_name_var.get().strip(),
            "hostname": self.hostname_var.get().strip(),
        }
        if new_cfg["mode"] == "named":
            if not new_cfg["tunnel_name"]:
                messagebox.showerror("错误", "命名隧道模式下必须填 Tunnel 名称。", parent=self.win)
                return
            if not new_cfg["hostname"]:
                messagebox.showerror("错误", "命名隧道模式下必须填公网域名。", parent=self.win)
                return
            if not is_cloudflared_logged_in():
                if not messagebox.askyesno(
                    "未登录",
                    f"找不到 {CF_CERT}，cloudflared tunnel 还没 login。\n"
                    "仍然保存配置吗？（要先在 cmd 里跑 `cloudflared tunnel login`）",
                    parent=self.win,
                ):
                    return
        save_tunnel_config(new_cfg)
        self.parent._tunnel_cfg = new_cfg
        self.parent._refresh_tunnel_mode_label()
        self.result_saved = True
        messagebox.showinfo(
            "已保存",
            "隧道配置已保存。\n"
            "下次「启动服务」时按新模式走。\n"
            f"当前模式：{'命名隧道 ' + new_cfg['hostname'] if new_cfg['mode'] == 'named' else '快速隧道'}",
            parent=self.win,
        )
        self.win.destroy()


def main() -> None:
    try:
        if not START_SCRIPT.exists():
            root = tk.Tk(); root.withdraw()
            messagebox.showerror("错误", f"找不到 {START_SCRIPT.name}\n请在项目根目录运行本程序。")
            return
        Launcher().mainloop()
    except Exception as e:
        import traceback
        err = traceback.format_exc()
        log_path = ROOT / "launcher-error.log"
        try:
            log_path.write_text(err, encoding="utf-8")
        except Exception:
            pass
        try:
            root = tk.Tk(); root.withdraw()
            messagebox.showerror("启动器错误", f"GUI 启动失败：\n\n{e}\n\n详细日志：{log_path}")
        except Exception:
            print(err, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
