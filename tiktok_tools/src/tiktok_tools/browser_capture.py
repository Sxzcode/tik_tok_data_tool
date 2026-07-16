"""
浏览器捕获模块 —— 用 Playwright 模拟浏览器访问抖音页面，捕获视频。
适用于发布者关闭了下载权限、yt-dlp 无法下载的场景。

策略（按优先级降级）：
  1. 拦截网络请求，直接获取视频流 URL，下载原始视频
  2. 浏览器内置录屏（录制视口，含音频）
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

# 强制 Playwright 浏览器安装到 D 盘（避免 C 盘占用）
_BROWSERS_PATH = "D:/agent_tools/tiktok_tools/browsers"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", _BROWSERS_PATH)

import requests
from rich.console import Console

from .models import VideoInfo, video_id_from_url
from .utils import log_step, log_success, log_warning, log_error, create_progress


class BrowserCaptureError(Exception):
    """浏览器捕获失败。"""
    pass


# ============================================================
# 方案一：拦截网络请求，获取直接视频 URL
# ============================================================

def _find_video_url_from_network(page, timeout: float = 15.0):
    """拦截页面网络请求，找到实际的视频文件 URL。"""
    captured_urls: list[str] = []

    def on_request(request):
        url = request.url
        # 匹配视频文件、m3u8 流、ts 分片
        if any(ext in url.lower() for ext in [
            ".mp4", ".m4v", ".mov",
            "m3u8", ".ts",
            "video", "v1", "v2", "v3",
            "aweme", "play",
        ]):
            captured_urls.append(url)

    def on_response(response):
        url = response.url
        content_type = response.headers.get("content-type", "").lower()
        if any(ct in content_type for ct in ["video/", "application/x-mpegurl", "application/vnd.apple.mpegurl"]):
            if url not in captured_urls:
                captured_urls.append(url)

    page.on("request", on_request)
    page.on("response", on_response)

    # 等待一段时间让视频请求发出
    page.wait_for_timeout(timeout * 1000)

    # 筛选最可能是视频文件的 URL（优先 mp4，其次 m3u8）
    mp4_urls = [u for u in captured_urls if ".mp4" in u.lower() or "video/mp4" in u.lower()]
    m3u8_urls = [u for u in captured_urls if "m3u8" in u.lower()]

    # 过滤掉太短的 URL 和明显的缩略图
    video_urls = [u for u in (mp4_urls + m3u8_urls) if len(u) > 60]

    return video_urls


def _download_direct_video(url: str, output_path: Path, console: Console) -> Path | None:
    """直接下载视频文件（从拦截到的 URL）。"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.douyin.com/",
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Range": "bytes=0-",  # 支持断点续传
    }

    try:
        console.print(f"  [dim]正在下载视频流...[/dim]")
        resp = requests.get(url, headers=headers, stream=True, timeout=60)
        resp.raise_for_status()

        total = int(resp.headers.get("content-length", 0))

        with create_progress("下载视频流...") as progress:
            task_id = progress.add_task("下载视频流...", total=total if total else None)
            with open(output_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    f.write(chunk)
                    progress.update(task_id, advance=len(chunk))

        if output_path.stat().st_size > 100_000:  # 至少 100KB
            return output_path
        else:
            output_path.unlink(missing_ok=True)
            return None

    except Exception as e:
        log_warning(f"直接下载视频流失败: {e}")
        if output_path.exists():
            output_path.unlink(missing_ok=True)
        return None


# ============================================================
# 方案二：Playwright 浏览器录屏
# ============================================================

def _record_browser_video(
    page,
    output_dir: Path,
    video_duration: float,
    console: Console,
) -> Path | None:
    """使用 Playwright 录屏功能录制浏览器视口。

    Playwright 的录屏需要提前在 context 上设置 record_video_dir。
    由于 context 已创建，这里使用 page.screenshot() 逐帧方案太慢。

    改为：启动时就在 context 上开启录屏，直接录制整个会话。
    """
    # 这个函数实际上不会被单独调用，录屏在 context 层面就开始了
    # 保留作为占位，实际逻辑在 capture_video() 里统一处理
    return None


# ============================================================
# 主入口
# ============================================================

def capture_video(
    url: str,
    output_path: Path,
    console: Console | None = None,
    *,
    headless: bool = True,
    timeout: float = 120.0,
    browser_data_dir: Path | None = None,
) -> VideoInfo:
    """用 Playwright 模拟浏览器访问抖音，捕获视频。

    策略：
      1. 启动浏览器 → 访问页面 → 拦截视频请求 → 直接下载原始视频
      2. 若方案1失败 → 使用浏览器内置录屏录制整个页面

    Args:
        url: 抖音视频链接
        output_path: 输出视频路径（不含扩展名）
        console: Rich Console
        headless: 是否无头模式（默认 True，某些情况下需要 False）
        timeout: 页面加载超时（秒）
        browser_data_dir: 浏览器用户数据目录（持久化登录态），
                          默认 D:/agent_tools/tiktok_tools/browser_data

    Returns:
        VideoInfo: 视频元数据

    Raises:
        BrowserCaptureError: 所有方案都失败
    """
    if console is None:
        from .utils import console as default_console
        console = default_console

    log_step("Step 1/4: 浏览器捕获", f"正在用浏览器访问: {url}", style="cyan")

    # 浏览器数据目录（持久化登录态到 D 盘）
    if browser_data_dir is None:
        browser_data_dir = Path("D:/agent_tools/tiktok_tools/browser_data")
    browser_data_dir.mkdir(parents=True, exist_ok=True)

    # 工作目录
    work_dir = output_path.parent
    work_dir.mkdir(parents=True, exist_ok=True)

    # 录屏输出目录
    record_dir = work_dir / "browser_recording"
    record_dir.mkdir(exist_ok=True)

    try:
        return asyncio.run(
            _capture_async(
                url, output_path, work_dir, record_dir, browser_data_dir,
                console, headless, timeout,
            )
        )
    except Exception as e:
        raise BrowserCaptureError(f"浏览器捕获失败: {e}") from e


async def _capture_async(
    url: str,
    output_path: Path,
    work_dir: Path,
    record_dir: Path,
    browser_data_dir: Path,
    console: Console,
    headless: bool,
    timeout: float,
) -> VideoInfo:
    """异步执行 Playwright 捕获。"""
    from playwright.async_api import async_playwright

    # 规范化输出路径：去掉调用方可能传入的扩展名，统一在内部加 .mp4
    output_base = str(output_path)
    if output_base.endswith('.mp4'):
        output_base = output_base[:-4]
    output_path = Path(output_base)

    console.print(f"  [dim]正在启动浏览器...[/dim]")

    async with async_playwright() as p:
        # 启动持久化浏览器上下文（保存登录态、Cookie 等）
        # 这样第一次登录后，后续访问都会保持登录状态
        browser = await p.chromium.launch_persistent_context(
            user_data_dir=str(browser_data_dir),
            headless=headless,
            viewport={"width": 1280, "height": 720},
            record_video_dir=str(record_dir),
            record_video_size={"width": 1280, "height": 720},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            # 模拟真实浏览器特征
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-features=IsolateOrigins,site-per-process",
            ],
        )

        page = browser.pages[0] if browser.pages else await browser.new_page()

        # 注入脚本隐藏自动化特征
        await page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
            Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh']});
            window.chrome = {runtime: {}};
        """)

        console.print(f"  [dim]正在加载页面...[/dim]")

        try:
            # 访问视频页面
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
        except Exception:
            # 即使超时也继续（页面可能已部分加载）
            console.print("  [dim]页面加载超时，尝试继续...[/dim]")

        # 额外等待让 JS 执行完毕
        await page.wait_for_timeout(5000)

        # ---- 方案一：拦截网络请求获取直接视频 URL ----
        video_title = ""
        video_author = ""
        direct_video_url = None

        # 尝试获取视频标题和作者
        try:
            video_title = await page.title() or ""
            # 清理标题
            video_title = video_title.replace(" - 抖音", "").strip()
        except Exception:
            pass

        # 从页面提取作者信息
        try:
            author_elem = await page.query_selector('[data-e2e="user-info"] span, .author-name, .account-name')
            if author_elem:
                video_author = (await author_elem.text_content()) or ""
                video_author = video_author.strip()
        except Exception:
            pass

        console.print(f"  [dim]正在查找视频流...[/dim]")

        # 等待视频元素出现并开始播放
        try:
            # 尝试点击播放按钮（如果有的话）
            play_btn = await page.query_selector("video, .play-btn, .xgplayer-start")
            if play_btn:
                try:
                    await play_btn.click(timeout=3000)
                    await page.wait_for_timeout(2000)
                except Exception:
                    pass
        except Exception:
            pass

        # 拦截网络请求找视频 URL
        captured_urls: list[str] = []

        def on_request(request):
            req_url = request.url
            if any(pat in req_url.lower() for pat in [
                ".mp4", "m3u8", "video", "aweme", "playwm", "playobj",
                "douyinvod", "douyin.com/aweme", "ixigua",
            ]):
                if len(req_url) > 80:  # 过滤短 URL
                    captured_urls.append(req_url)

        def on_response(response):
            resp_url = response.url
            content_type = response.headers.get("content-type", "").lower()
            if "video/" in content_type or "mpegurl" in content_type:
                if resp_url not in captured_urls and len(resp_url) > 80:
                    captured_urls.append(resp_url)

        page.on("request", on_request)
        page.on("response", on_response)

        # 等待视频请求发生（播放视频会触发请求）
        await page.wait_for_timeout(10000)

        # 优先 mp4，其次 m3u8
        mp4_urls = [u for u in captured_urls if ".mp4" in u.lower()]
        m3u8_urls = [u for u in captured_urls if "m3u8" in u.lower()]
        best_urls = mp4_urls + m3u8_urls

        if best_urls:
            console.print(f"  [dim]拦截到 {len(best_urls)} 个视频流地址[/dim]")
            # 尝试下载第一个
            for i, vu in enumerate(best_urls[:3]):
                console.print(f"  [dim]尝试下载视频流 #{i + 1}...[/dim]")
                tmp_path = work_dir / f"captured_video_{i}.mp4"
                result = _download_direct_video_sync(vu, tmp_path, console)
                if result and result.stat().st_size > 500_000:  # >500KB
                    direct_video_url = vu
                    # 复制到目标路径
                    final_path = Path(str(output_path) + ".mp4")
                    shutil.copy2(result, final_path)
                    console.print(f"  [dim]直接下载成功 ({final_path.stat().st_size / 1024 / 1024:.1f} MB)[/dim]")
                    break
                elif result:
                    result.unlink(missing_ok=True)

        # ---- 回退：使用浏览器录屏 ----
        if direct_video_url is None or not Path(str(output_path) + ".mp4").exists():
            console.print("  [dim]未拦截到可用视频流，使用浏览器录屏方案...[/dim]")

            # 获取视频时长（从页面元素）
            duration = await _get_video_duration_from_page(page)

            if duration <= 0:
                duration = 60  # 默认录制 60 秒
                console.print(f"  [dim]无法获取视频时长，默认录制 {duration:.0f} 秒[/dim]")
            else:
                console.print(f"  [dim]视频时长: {duration:.0f} 秒[/dim]")

            # 尝试点击播放
            try:
                video_elem = await page.query_selector("video")
                if video_elem:
                    await video_elem.click(timeout=2000)
                    await page.wait_for_timeout(1000)
            except Exception:
                pass

            # 等待录制完成（视频播放）
            console.print(f"  [dim]正在录制浏览器画面 ({duration:.0f}s)...[/dim]")
            with create_progress("录制中...") as progress:
                task_id = progress.add_task("录制中...", total=int(duration))
                step = 1
                for _ in range(int(duration)):
                    await page.wait_for_timeout(1000)
                    progress.update(task_id, advance=1)

        # 关闭浏览器（这会完成录屏文件的写入）
        await browser.close()

        # 检查录屏文件
        recorded_files = sorted(record_dir.glob("*.webm"), key=lambda f: f.stat().st_mtime, reverse=True)
        if recorded_files:
            recorded = recorded_files[0]
            # 如果直接下载没有拿到视频，用录屏文件代替
            target = Path(str(output_path) + ".mp4")
            if not target.exists() or target.stat().st_size < 100_000:
                # 将 webm 转换为 mp4
                console.print(f"  [dim]正在转换录屏格式 (webm → mp4)...[/dim]")
                _convert_webm_to_mp4(recorded, target, console)
                console.print(f"  [dim]录屏文件: {target.stat().st_size / 1024 / 1024:.1f} MB[/dim]")

        # 查找最终视频文件
        final_video = None
        for ext in [".mp4", ".webm"]:
            candidate = Path(str(output_path) + ext)
            if candidate.exists() and candidate.stat().st_size > 100_000:
                final_video = candidate
                break

        if final_video is None:
            # 检查录屏目录
            if recorded_files:
                final_video = recorded_files[0]

        if final_video is None:
            raise BrowserCaptureError("无法获取视频，所有方案均失败")

        log_success(f"浏览器捕获完成: {final_video.stat().st_size / 1024 / 1024:.1f} MB")

        return VideoInfo(
            video_id=video_id_from_url(url),
            title=video_title or "抖音视频",
            description="",
            author=video_author or "未知作者",
            duration=0,
            source_url=url,
            download_path=str(final_video.resolve()),
            thumbnail="",
        )


def _download_direct_video_sync(url: str, output_path: Path, console: Console) -> Path | None:
    """同步版直接下载视频（供 async 内部调用）。"""
    return _download_direct_video(url, output_path, console)


async def _get_video_duration_from_page(page) -> float:
    """从页面提取视频时长。"""
    try:
        # 方法1：从 video 元素获取
        duration = await page.evaluate("""
            () => {
                const video = document.querySelector('video');
                if (video && video.duration && isFinite(video.duration)) {
                    return video.duration;
                }
                return 0;
            }
        """)
        if duration > 0:
            return duration

        # 方法2：从时间显示文本解析 (如 "05:32" → 332)
        time_texts = await page.evaluate("""
            () => {
                const elements = document.querySelectorAll('[class*="time"], [class*="duration"], [class*="Duration"]');
                return Array.from(elements).map(e => e.textContent).filter(t => /\\d+:\\d+/.test(t));
            }
        """)
        for t in time_texts:
            m = re.match(r"(\d+):(\d+)", t)
            if m:
                return int(m.group(1)) * 60 + int(m.group(2))
    except Exception:
        pass

    return 0


def _convert_webm_to_mp4(webm_path: Path, mp4_path: Path, console: Console) -> bool:
    """用 ffmpeg 将 webm 转为 mp4。"""
    from .utils import find_ffmpeg
    ffmpeg_cmd = find_ffmpeg() or "ffmpeg"
    cmd = [
        ffmpeg_cmd,
        "-i", str(webm_path),
        "-c:v", "libx264",    # H.264 编码（兼容性好）
        "-preset", "fast",
        "-crf", "23",
        "-c:a", "aac",        # AAC 音频
        "-y",
        str(mp4_path),
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        if result.returncode == 0 and mp4_path.exists():
            return True
        # 失败时尝试 copy 模式
        cmd2 = [
            ffmpeg_cmd,
            "-i", str(webm_path),
            "-c:v", "copy",
            "-c:a", "aac",
            "-y",
            str(mp4_path),
        ]
        subprocess.run(
            cmd2,
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        return mp4_path.exists()
    except Exception:
        return False
