"""
流程编排模块 —— 串联下载→转写→总结→导出全流程，支持断点续跑。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from rich.console import Console

from .config import Config
from .downloader import download_video, DownloadError
from .transcriber import transcribe, TranscriptionError
from .summarizer import summarize, SummarizationError
from .exporter import export_document, ExportError
from .models import PipelineState, video_id_from_url
from .utils import WorkDir, console, log_step, log_success, log_error, log_warning


class PipelineError(Exception):
    """流程运行异常。"""
    pass


def run_pipeline(
    url: str,
    tags: list[str],
    config: Config,
    *,
    resume: bool = True,
    template_path: Path | None = None,
    console_inst: Console | None = None,
    cookies: Path | None = None,
    local_video: Path | None = None,
    title: str | None = None,
) -> Path:
    """运行完整流水线：下载 → 转录 → 总结 → 导出。

    Args:
        url: 抖音视频链接（local_video 模式时可为空）
        tags: 用户指定标签
        config: 完整配置
        resume: 是否启用断点续跑（默认 True）
        template_path: 自定义 Markdown 模板路径
        console_inst: Rich Console 实例
        cookies: Netscape 格式 Cookie 文件（用于需要登录的视频）
        local_video: 本地视频文件路径（跳过下载步骤）

    Returns:
        生成的 Markdown 文件路径

    Raises:
        PipelineError: 流程失败
    """
    if console_inst is not None:
        global console
        import_console = console_inst

    # 确定视频来源标识
    if local_video:
        vid = f"local_{local_video.stem}"
    elif url:
        vid = video_id_from_url(url)
    else:
        raise PipelineError("必须提供 URL 或本地视频文件")

    work_dir = WorkDir(vid, Path(config.pipeline.work_dir))

    state = PipelineState(started_at=datetime.now().isoformat())

    # ---- 加载已有状态（断点续跑） ----
    if resume:
        saved_state = work_dir.load_state()
        if saved_state:
            state = saved_state
            console.print(f"\n[bold yellow]* 发现已保存的进度 (步骤: {state.step})，将从断点继续...[/bold yellow]\n")
        else:
            source_desc = f"本地视频: {local_video}" if local_video else f"视频: {url}"
            console.print(f"\n[bold cyan]> 开始处理 {source_desc}[/bold cyan]\n")
    else:
        source_desc = f"本地视频: {local_video}" if local_video else f"视频: {url}"
        console.print(f"\n[bold cyan]> 开始处理 {source_desc}[/bold cyan]\n")

    # ---- Step 1: 下载（或使用本地视频） ----
    if local_video:
        # 本地视频模式：跳过下载，直接使用本地文件
        if state.step in ("init", "failed", "downloaded"):
            from .models import VideoInfo
            video_title = title or local_video.stem
            state.video_info = VideoInfo(
                video_id=vid,
                title=video_title,
                description="",
                author="本地视频",
                duration=0,
                source_url=url or f"file://{local_video.absolute()}",
                download_path=str(local_video.absolute()),
            )
            state.step = "downloaded"
            state.errors = []
            work_dir.save_state(state)
            log_success(f"使用本地视频: {local_video}")
            if title:
                console.print(f"  [dim]自定义标题: {title}[/dim]")
        elif state.step in ("transcribed", "summarized", "exported"):
            log_success(f"跳过下载，使用已缓存的本地视频")
    elif state.step in ("init", "failed") or (state.step == "downloaded" and not work_dir.video_path.exists()):
        video_info = None
        last_error = None

        # ---- 预处理 cookies：自动检测格式并转换为 Netscape ----
        resolved_cookies = cookies
        if cookies and cookies.exists():
            raw = cookies.read_text(encoding="utf-8").strip()
            # 检测是否为标准 Netscape 格式（以 "# Netscape" 开头或有 tab 分隔的行）
            is_netscape = raw.startswith("# Netscape") or "\t" in raw[:500]
            if not is_netscape and ("=" in raw):
                console.print(f"  [dim]检测到非标准 Cookie 格式，自动转换...[/dim]")
                from .utils import convert_cookies_to_netscape
                netscape_path = cookies.parent / "cookies_netscape.txt"
                resolved_cookies = convert_cookies_to_netscape(raw, netscape_path)

        # ---- 策略一：yt-dlp 下载 ----
        try:
            state.video_info = download_video(
                url,
                Path(str(work_dir.video_path)),
                console,
                cookies=resolved_cookies,
            )
            state.step = "downloaded"
            state.errors = []
            work_dir.save_state(state)
        except DownloadError as e:
            last_error = e
            log_warning(f"yt-dlp 下载失败: {e}")
            console.print(f"  [dim]自动降级到浏览器捕获方案...[/dim]")

            # ---- 策略二：Playwright 浏览器捕获 ----
            try:
                from .browser_capture import capture_video as browser_capture, BrowserCaptureError

                state.video_info = browser_capture(
                    url=url,
                    output_path=Path(str(work_dir.video_path)),
                    console=console,
                    headless=True,
                )
                state.step = "downloaded"
                state.errors = []
                work_dir.save_state(state)
                log_success("浏览器捕获成功！")
            except (BrowserCaptureError, ImportError) as e2:
                last_error = e2
                log_warning(f"浏览器捕获也失败: {e2}")

                # ---- 策略三：给出完整指引 ----
                state.errors.append({
                    "step": "download",
                    "error": f"yt-dlp: {e}; browser_capture: {e2}",
                    "time": datetime.now().isoformat(),
                })
                state.step = "failed"
                work_dir.save_state(state)
                raise PipelineError(
                    f"所有下载方案均失败。\n\n"
                    f"[dim]yt-dlp 错误: {e}[/dim]\n"
                    f"[dim]浏览器捕获错误: {e2}[/dim]\n\n"
                    f"[bold]-> 可选方案：[/bold]\n"
                    f"[dim]  1. 使用 --cookies 参数提供登录后的 Cookie 文件[/dim]\n"
                    f"[dim]  2. 手机端下载视频后，用 --local-video 传入本地文件[/dim]\n"
                    f"[dim]  3. 安装 Playwright 浏览器: playwright install chromium[/dim]"
                ) from last_error
    elif state.step in ("downloaded", "transcribed", "summarized", "exported"):
        log_success(f"跳过下载 (已完成): {state.video_info.title if state.video_info else '未知'}")
    else:
        raise PipelineError(f"未知的流水线状态: {state.step}")

    video_info = state.video_info
    if video_info is None:
        raise PipelineError("视频信息缺失，无法继续")

    # ---- Step 2: 转录 ----
    if state.step in ("downloaded", "failed"):
        try:
            # 如果已有缓存的转录，直接加载
            cached_transcript = work_dir.load_transcript()
            if cached_transcript and resume:
                state.transcript = cached_transcript
                log_success("使用已缓存的转录结果")
            else:
                state.transcript = transcribe(
                    Path(video_info.download_path),
                    work_dir.dir,
                    config.whisper,
                    console,
                )
                work_dir.save_transcript(state.transcript)
            state.step = "transcribed"
            state.errors = []
            work_dir.save_state(state)
        except TranscriptionError as e:
            state.errors.append({"step": "transcribe", "error": str(e), "time": datetime.now().isoformat()})
            state.step = "failed"
            work_dir.save_state(state)
            raise PipelineError(f"转录失败: {e}") from e
    elif state.step in ("transcribed", "summarized", "exported"):
        # 确保内存中有转录数据
        if state.transcript is None:
            cached = work_dir.load_transcript()
            if cached is None:
                raise PipelineError("转录结果丢失，请使用 --no-resume 重新运行")
            state.transcript = cached
        log_success(f"跳过转录 (已完成): {len(state.transcript.full_text)} 字符")
    else:
        raise PipelineError(f"未知的流水线状态: {state.step}")

    transcript = state.transcript
    if transcript is None:
        raise PipelineError("转录结果缺失，无法继续")

    # ---- Step 3: AI 总结 ----
    if state.step in ("transcribed", "failed"):
        try:
            # 检查缓存
            cached_summary = work_dir.load_summary()
            if cached_summary and resume:
                state.summary = cached_summary
                log_success("使用已缓存的总结结果")
            else:
                state.summary = summarize(
                    transcript,
                    video_info,
                    tags,
                    config.deepseek,
                    config.pipeline.transcript_max_chars,
                    console,
                )
                work_dir.save_summary(state.summary)
            state.step = "summarized"
            state.errors = []
            work_dir.save_state(state)
        except SummarizationError as e:
            state.errors.append({"step": "summarize", "error": str(e), "time": datetime.now().isoformat()})
            state.step = "failed"
            work_dir.save_state(state)
            raise PipelineError(f"AI 总结失败: {e}") from e
    elif state.step in ("summarized", "exported"):
        if state.summary is None:
            cached = work_dir.load_summary()
            if cached is None:
                raise PipelineError("总结结果丢失，请使用 --no-resume 重新运行")
            state.summary = cached
        log_success(f"跳过总结 (已完成): {state.summary.title}")
    else:
        raise PipelineError(f"未知的流水线状态: {state.step}")

    summary = state.summary
    if summary is None:
        raise PipelineError("AI 总结结果缺失，无法继续")

    # ---- Step 3.5: 搜索补全（当视频未提及项目名时自动查找） ----
    if state.step in ("summarized", "failed"):
        try:
            summary = _enrich_summary(summary, transcript, config, console)
            state.summary = summary
            work_dir.save_state(state)
        except Exception as e:
            log_warning(f"搜索补全失败（非致命）: {e}")

    # ---- Step 4: 导出文档 ----
    try:
        output_path = export_document(
            summary,
            video_info,
            transcript,
            config.knowledge_base,
            template_path,
            console,
        )
        state.step = "exported"
        state.errors = []
        work_dir.save_state(state)
    except ExportError as e:
        state.errors.append({"step": "export", "error": str(e), "time": datetime.now().isoformat()})
        state.step = "failed"
        work_dir.save_state(state)
        raise PipelineError(f"文档导出失败: {e}") from e

    # ---- 清理 ----
    work_dir.cleanup(
        keep_video=config.pipeline.keep_video,
        keep_audio=config.pipeline.keep_audio,
    )

    if not config.pipeline.keep_video and not config.pipeline.keep_audio:
        console.print("  [dim]工作目录已清理[/dim]")

    return output_path


def _enrich_summary(summary, transcript, config, console):
    """当视频未提及项目名称/URL 时，通过搜索自动补全关键信息。"""
    from .models import SummaryResult, Section

    # 判断是否需要补全
    full_text = summary.summary.lower()
    transcript_text = transcript.full_text.lower()
    has_project_name = any(kw in full_text for kw in [
        "github", "http", "项目名", "仓库", "repo", "huggingface", "gitlab",
    ])
    if has_project_name:
        return summary

    # 提取搜索关键词
    search_clues = " ".join(kp.point for kp in summary.key_points[:5])
    if not search_clues.strip():
        return summary

    console.print(f"  [dim]视频未提及具体项目名，正在搜索补全...[/dim]")

    try:
        from .summarizer import _call_deepseek
        from openai import OpenAI

        search_prompt = f"""根据以下视频内容线索，推断出具体是什么开源项目/工具/技术。

视频标题: {summary.title}
关键要点: {'; '.join(kp.point for kp in summary.key_points)}
转录片段: {transcript_text[:500]}

请以 JSON 格式输出你推断的结果：
{{"project_name": "项目/工具名称", "repo_url": "GitHub 等仓库地址（如有）", "description": "一句话描述", "confidence": "高/中/低"}}

如果无法确定，project_name 和 repo_url 设为空字符串。只输出 JSON。"""

        client = OpenAI(api_key=config.deepseek.api_key, base_url=config.deepseek.base_url)
        response = _call_deepseek(
            client, config.deepseek.model,
            "你是一个技术侦探，能根据线索推断出具体的开源项目和技术工具。",
            search_prompt,
            config.deepseek.max_tokens, config.deepseek.temperature,
            config.deepseek.request_timeout,
        )

        import json, re
        m = re.search(r'\{[\s\S]*\}', response)
        if m:
            data = json.loads(m.group())
            project = data.get("project_name", "").strip()
            repo = data.get("repo_url", "").strip()
            desc = data.get("description", "").strip()
            confidence = data.get("confidence", "中")

            if project and repo:
                console.print(f"  [dim]推断项目: {project} ({repo}) [置信度: {confidence}][/dim]")
                # 在 sections 末尾追加项目信息
                new_sections = list(summary.sections)
                new_sections.append(Section(
                    heading="项目识别",
                    content=f"**{project}**（{desc}）\n\n仓库地址: {repo}" if desc else f"**{project}**\n\n仓库地址: {repo}",
                ))
                summary.sections = new_sections
            elif project:
                console.print(f"  [dim]推断项目: {project} [置信度: {confidence}]，但未找到仓库[/dim]")
    except Exception as e:
        log_warning(f"搜索补全失败: {e}")

    return summary
