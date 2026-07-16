"""
视频下载模块 —— 使用 yt-dlp Python API 下载抖音视频。
"""

from __future__ import annotations

from pathlib import Path

from rich.console import Console

from .models import VideoInfo, video_id_from_url
from .utils import log_step, log_success, log_warning, log_error, create_progress


class DownloadError(Exception):
    """下载失败异常。"""
    pass


def _find_cookie_file() -> Path | None:
    """查找 cookie 文件，自动将非 Netscape 格式转换为标准格式。"""
    candidates = [
        Path("./cookies.txt"),
        Path("D:/agent_tools/tiktok_tools/cookies.txt"),
        Path.home() / ".config" / "tiktok_tools" / "cookies.txt",
    ]
    for p in candidates:
        if p.exists():
            raw = p.read_text(encoding="utf-8").strip()
            # 检测是否为标准 Netscape 格式
            is_netscape = raw.startswith("# Netscape") or "\t" in raw[:500]
            if is_netscape:
                return p
            # 非标准格式，尝试自动转换
            if "=" in raw and ("douyin" in raw.lower() or "passport" in raw.lower() or "sessionid" in raw.lower()):
                from .utils import convert_cookies_to_netscape
                netscape_path = p.parent / "cookies_netscape.txt"
                from .utils import console as _c
                _c.print(f"  [dim]检测到非标准 Cookie 格式，自动转换为 Netscape 格式...[/dim]")
                return convert_cookies_to_netscape(raw, netscape_path)
    return None


def _progress_hook(progress, task_id):
    """yt-dlp 进度回调，更新 rich 进度条。"""

    def hook(status: dict):
        if status["status"] == "downloading":
            downloaded = status.get("downloaded_bytes", 0)
            total = status.get("total_bytes") or status.get("total_bytes_estimate", 0)
            if total:
                progress.update(task_id, completed=downloaded, total=total)
            else:
                progress.update(task_id, advance=0)  # 至少保持更新

        elif status["status"] == "finished":
            progress.update(task_id, completed=progress.tasks[task_id].total, visible=False)

    return hook


def download_video(
    url: str,
    output_path: Path,
    console: Console | None = None,
    cookies: Path | None = None,
) -> VideoInfo:
    """下载抖音视频，返回 VideoInfo。

    Args:
        url: 抖音视频链接
        output_path: 输出文件路径（不含扩展名）
        console: Rich Console 实例
        cookies: 可选的 Netscape 格式 cookie 文件路径

    Returns:
        VideoInfo: 视频元数据

    Raises:
        DownloadError: 下载失败
    """
    if console is None:
        from .utils import console as default_console
        console = default_console

    log_step("Step 1/4: 下载视频", f"正在解析: {url}", style="cyan")

    import yt_dlp

    # 先尝试解析信息（不下载），获取视频元数据
    info_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": False,
    }

    cookie_file = cookies or _find_cookie_file()
    if cookie_file:
        info_opts["cookiefile"] = str(cookie_file)
        log_success(f"使用 cookie 文件: {cookie_file}")

    try:
        with yt_dlp.YoutubeDL(info_opts) as ydl:
            console.print("  [dim]正在获取视频信息...[/dim]")
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        error_msg = str(e)
        if "login" in error_msg.lower() or "cookie" in error_msg.lower():
            raise DownloadError(
                "该视频需要登录才能访问。\n"
                "请按以下步骤操作:\n"
                "  1. 在浏览器安装 'Get cookies.txt LOCALLY' 扩展\n"
                "  2. 登录抖音网页版 (douyin.com)\n"
                "  3. 点击扩展图标导出 cookies.txt\n"
                "  4. 将 cookies.txt 放到 D:/agent_tools/tiktok_tools/cookies.txt\n"
            ) from e
        raise DownloadError(f"无法获取视频信息: {error_msg}") from e

    # 提取元数据
    video_id = info.get("id", video_id_from_url(url))
    title = info.get("title", "未知标题")
    description = info.get("description", "") or ""
    author = info.get("uploader") or info.get("channel") or "未知作者"
    duration = int(info.get("duration", 0))
    thumbnail = info.get("thumbnail", "") or ""
    view_count = info.get("view_count", 0) or 0
    like_count = info.get("like_count", 0) or 0

    console.print(f"  [bold]标题:[/bold] {title}")
    console.print(f"  [bold]作者:[/bold] {author}")
    console.print(f"  [bold]时长:[/bold] {duration // 60}m {duration % 60}s")

    # 下载视频
    download_opts = {
        "outtmpl": str(output_path),
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [],
        "format": "best[ext=mp4]/best",  # 优先 mp4
    }

    if cookie_file:
        download_opts["cookiefile"] = str(cookie_file)

    with create_progress("下载中...") as progress:
        task_id = progress.add_task("下载中...", total=None)
        download_opts["progress_hooks"].append(_progress_hook(progress, task_id))

        try:
            with yt_dlp.YoutubeDL(download_opts) as ydl:
                ydl.download([url])
        except Exception as e:
            raise DownloadError(f"视频下载失败: {e}") from e

    # 查找下载的文件
    actual_file = output_path  # yt-dlp 会自动加扩展名
    downloaded = None
    for ext in [".mp4", ".mkv", ".webm", ".flv"]:
        candidate = Path(str(output_path) + ext)
        if candidate.exists():
            downloaded = candidate
            break
    # yt-dlp 有时不按 outtmpl 加扩展名，搜索目录
    if downloaded is None:
        parent = output_path.parent
        stem = output_path.stem
        for f in parent.glob(f"{stem}.*"):
            downloaded = f
            break

    if downloaded is None:
        raise DownloadError("下载完成但找不到视频文件")

    log_success(f"下载完成: {downloaded.stat().st_size / 1024 / 1024:.1f} MB")

    return VideoInfo(
        video_id=video_id,
        title=title,
        description=description[:500],  # 截断长描述
        author=author,
        duration=duration,
        source_url=url,
        download_path=str(downloaded.resolve()),
        thumbnail=thumbnail,
        view_count=view_count,
        like_count=like_count,
    )
