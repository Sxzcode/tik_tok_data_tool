"""
工具函数 —— WorkDir 管理、日志、重试、ffmpeg 检查。
"""

from __future__ import annotations

import functools
import json
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, TypeVar

from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    Progress,
    SpinnerColumn,
    TextColumn,
    BarColumn,
    TaskProgressColumn,
    TimeElapsedColumn,
)

from .models import PipelineState

# 全局 rich console 实例 —— Windows 下强制 UTF-8 并处理编码回退
console = Console(force_terminal=True, legacy_windows=False)


def _safe(text: str) -> str:
    """确保文本在 Windows 控制台可安全输出，替换无法编码的 Unicode 字符。"""
    try:
        text.encode("gbk")
        return text
    except UnicodeEncodeError:
        # 替换常见符号为 ASCII 等效
        replacements = {
            "✓": "[OK]",      # ✓
            "✗": "[ERR]",     # ✗
            "⚠": "[WARN]",    # ⚠
            "❌": "[ERR]",     # ❌
            "✅": "[OK]",     # ✅
            "\U0001f4c4": "[DOC]",  # 📄
            "\U0001f680": ">>",    # 🚀
            "\U0001f4cc": "[!]",   # 📌
            "\U0001f4dd": "[...]", # 📝
            "\U0001f4a1": "[i]",   # 💡
            "\U0001f511": "[KEY]", # 🔑
            "\U0001f4dc": "[TXT]", # 📜
        }
        for uni, ascii_val in replacements.items():
            text = text.replace(uni, ascii_val)
        return text

F = TypeVar("F", bound=Callable)


# ============================================================
# 日志
# ============================================================

def log_step(title: str, message: str, style: str = "cyan") -> None:
    """打印步骤面板。"""
    console.print(Panel(f"[bold]{message}[/bold]", title=title, border_style=style))


def log_success(message: str) -> None:
    """打印成功消息。"""
    console.print(f"  [green][OK][/green] {_safe(message)}")


def log_error(message: str) -> None:
    """打印错误消息。"""
    console.print(f"  [red][ERR][/red] {_safe(message)}")


def log_warning(message: str) -> None:
    """打印警告消息。"""
    console.print(f"  [yellow][WARN][/yellow] {_safe(message)}")


# ============================================================
# 重试装饰器
# ============================================================

def retry(max_attempts: int = 3, backoff: float = 2.0, exceptions: tuple = (Exception,)):
    """网络操作重试装饰器，指数退避。"""

    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_error = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_error = e
                    if attempt < max_attempts:
                        wait = backoff ** attempt
                        log_warning(f"{e} — {wait:.0f}s 后重试 ({attempt}/{max_attempts})")
                        time.sleep(wait)
                    else:
                        log_error(f"重试 {max_attempts} 次后仍失败: {e}")
            raise last_error  # type: ignore

        return wrapper  # type: ignore

    return decorator


# ============================================================
# ffmpeg 检查
# ============================================================

def find_ffmpeg() -> str | None:
    """查找 ffmpeg 可执行文件，返回路径或 None。"""
    # 1. 系统 PATH 中的 ffmpeg
    for name in ["ffmpeg", "ffmpeg.exe"]:
        if shutil.which(name):
            return name

    # 2. 工具自带便携版
    for p in [
        Path("D:/agent_tools/tiktok_tools/bin/ffmpeg.exe"),
        Path("./bin/ffmpeg.exe"),
    ]:
        if p.exists():
            return str(p)

    # 3. winget Gyan.FFmpeg 包（版本号/路径可变，用 glob）
    winget_base = Path.home() / "AppData/Local/Microsoft/WinGet/Packages"
    if winget_base.exists():
        for pkg in winget_base.glob("Gyan.FFmpeg*"):
            for exe in pkg.glob("*/bin/ffmpeg.exe"):
                if exe.exists():
                    return str(exe)

    # 4. 常见手动安装位置
    for p in [
        Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
    ]:
        if p.exists():
            return str(p)

    return None


def get_ffmpeg_path() -> str:
    """获取 ffmpeg 路径，找不到则报错。"""
    path = find_ffmpeg()
    if path is None:
        raise FileNotFoundError(
            "未找到 ffmpeg。请:\n"
            "  1. 运行 winget install Gyan.FFmpeg.Essentials 安装\n"
            "  2. 或从 https://ffmpeg.org/download.html 下载放到 D:/agent_tools/tiktok_tools/bin/"
        )
    return path


def check_ffmpeg() -> bool:
    """检查 ffmpeg 是否可用。"""
    return find_ffmpeg() is not None


# ============================================================
# WorkDir —— 断点续跑核心
# ============================================================

class WorkDir:
    """管理单个视频的工作目录和状态持久化。

    工作目录结构:
        work_dir/{video_id}/
        ├── state.json       # PipelineState 序列化
        ├── video.mp4        # 下载的视频
        ├── audio.wav        # 提取的音频
        ├── transcript.json  # TranscriptionResult 序列化
        ├── transcript.txt   # 纯文本转录
        └── summary.json     # SummaryResult 序列化
    """

    def __init__(self, video_id: str, base_dir: Path):
        self.video_id = video_id
        self.dir = base_dir / video_id
        self.dir.mkdir(parents=True, exist_ok=True)

        # 标准文件路径
        self.state_file = self.dir / "state.json"
        self.video_path = self.dir / "video.mp4"
        self.audio_path = self.dir / "audio.wav"
        self.transcript_json = self.dir / "transcript.json"
        self.transcript_txt = self.dir / "transcript.txt"
        self.summary_json = self.dir / "summary.json"

    # ---- 状态持久化 ----

    def save_state(self, state: PipelineState) -> None:
        """序列化并保存流水线状态。"""
        state.updated_at = datetime.now().isoformat()
        payload = state.model_dump()
        self.state_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str),
                                   encoding="utf-8")

    def load_state(self) -> PipelineState | None:
        """加载已保存的流水线状态。"""
        if not self.state_file.exists():
            return None
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return PipelineState(**data)
        except Exception:
            return None

    # ---- 转写结果持久化 ----

    def save_transcript(self, transcript) -> None:
        """保存转录结果。"""
        from .models import TranscriptionResult
        if isinstance(transcript, TranscriptionResult):
            self.transcript_json.write_text(
                transcript.model_dump_json(indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            self.transcript_txt.write_text(transcript.full_text, encoding="utf-8")

    def load_transcript(self):
        """加载已保存的转录结果。"""
        from .models import TranscriptionResult
        if self.transcript_json.exists():
            try:
                return TranscriptionResult.model_validate_json(
                    self.transcript_json.read_text(encoding="utf-8")
                )
            except Exception:
                pass
        return None

    # ---- 总结结果持久化 ----

    def save_summary(self, summary) -> None:
        """保存总结结果。"""
        from .models import SummaryResult
        if isinstance(summary, SummaryResult):
            self.summary_json.write_text(
                summary.model_dump_json(indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

    def load_summary(self):
        """加载已保存的总结结果。"""
        from .models import SummaryResult
        if self.summary_json.exists():
            try:
                return SummaryResult.model_validate_json(
                    self.summary_json.read_text(encoding="utf-8")
                )
            except Exception:
                pass
        return None

    # ---- 清洁 ----

    def cleanup(self, keep_video: bool = False, keep_audio: bool = False) -> None:
        """清理工作目录。"""
        if not keep_video and self.video_path.exists():
            self.video_path.unlink()
        if not keep_audio and self.audio_path.exists():
            self.audio_path.unlink()
        # 如果目录为空（只剩 state.json），也清理掉
        remaining = list(self.dir.iterdir())
        if not remaining or (len(remaining) == 1 and remaining[0].name == "state.json"):
            shutil.rmtree(self.dir, ignore_errors=True)


# ============================================================
# 进度条工厂
# ============================================================

def convert_cookies_to_netscape(cookie_str: str, output_path: Path) -> Path:
    """将原始 cookie 字符串或 JSON cookie 列表转换为 Netscape 格式（yt-dlp 可读）。

    支持两种输入:
      - 原始 cookie 字符串: "key1=val1; key2=val2; ..."
      - JSON 数组: [{"name":"...", "value":"...", "domain":"...", ...}]
    """
    cookies = []

    # 尝试解析为 JSON 数组
    cookie_str_stripped = cookie_str.strip()
    if cookie_str_stripped.startswith("["):
        try:
            data = json.loads(cookie_str_stripped)
            for c in data:
                cookies.append({
                    "domain": c.get("domain", ".douyin.com"),
                    "name": c.get("name", ""),
                    "value": c.get("value", ""),
                    "path": c.get("path", "/"),
                    "expires": str(c.get("expirationDate", c.get("expires", ""))).split(".")[0] if c.get("expirationDate") or c.get("expires") else "",
                })
            if cookies:
                return _write_netscape_cookies(cookies, output_path)
        except json.JSONDecodeError:
            pass

    # 解析为原始 cookie 字符串
    for item in cookie_str_stripped.split(";"):
        item = item.strip()
        if "=" in item:
            key, val = item.split("=", 1)
            key = key.strip()
            if key:
                cookies.append({
                    "domain": ".douyin.com",
                    "name": key,
                    "value": val,
                    "path": "/",
                    "expires": "",
                })

    if not cookies:
        return output_path  # 无有效 cookie，返回原路径

    return _write_netscape_cookies(cookies, output_path)


def _write_netscape_cookies(cookies: list[dict], output_path: Path) -> Path:
    """写入 Netscape 格式的 cookie 文件。"""
    lines = [
        "# Netscape HTTP Cookie File",
        "# Auto-generated by tiktok_tools",
        "",
    ]
    for c in cookies:
        domain = c.get("domain", ".douyin.com")
        flag = "TRUE" if domain.startswith(".") else "FALSE"
        path = c.get("path", "/")
        secure = "FALSE"
        expires = c.get("expires", "") or ""
        if not expires:
            # 默认一年后过期
            import time
            expires = str(int(time.time()) + 365 * 24 * 3600)
        name = c.get("name", "")
        value = c.get("value", "")
        if name:
            lines.append(f"{domain}\t{flag}\t{path}\t{secure}\t{expires}\t{name}\t{value}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    console.print(f"  [dim]已转换 {len(cookies)} 个 Cookie → Netscape 格式: {output_path}[/dim]")
    return output_path


def create_progress(description: str) -> Progress:
    """创建一个统一的 rich Progress 实例。"""
    return Progress(
        SpinnerColumn(),
        TextColumn(f"[cyan]{{task.description}}[/cyan]"),
        BarColumn(),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        console=console,
    )
