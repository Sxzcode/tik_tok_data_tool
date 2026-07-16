"""
语音转文字模块 —— ffmpeg 提取音频 + faster-whisper 转录。
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from rich.console import Console

from .models import TranscriptionResult, TranscriptionSegment, WhisperConfig
from .utils import (
    log_step,
    log_success,
    log_warning,
    log_error,
    create_progress,
    check_ffmpeg,
    find_ffmpeg,
)


class TranscriptionError(Exception):
    """转录失败异常。"""
    pass


def extract_audio(
    video_path: Path,
    audio_path: Path,
    console: Console | None = None,
) -> Path:
    """用 ffmpeg 从视频中提取 16kHz 单声道 WAV 音频。

    Args:
        video_path: 视频文件路径
        audio_path: 输出音频路径 (.wav)
        console: Rich Console

    Returns:
        音频文件路径

    Raises:
        TranscriptionError: ffmpeg 不可用或提取失败
    """
    if console is None:
        from .utils import console as default_console
        console = default_console

    if not check_ffmpeg():
        raise TranscriptionError(
            "未找到 ffmpeg，无法提取音频。\n"
            "请安装 ffmpeg:\n"
            "  Windows: winget install ffmpeg  或从 https://ffmpeg.org/download.html 下载\n"
            "  macOS:   brew install ffmpeg\n"
            "  Linux:   sudo apt install ffmpeg"
        )

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise TranscriptionError(
            "未找到 ffmpeg，无法提取音频。\n"
            "请安装 ffmpeg:\n"
            "  Windows: winget install ffmpeg  或从 https://ffmpeg.org/download.html 下载\n"
            "  macOS:   brew install ffmpeg\n"
            "  Linux:   sudo apt install ffmpeg"
        )

    log_step("Step 2/4: 提取音频", f"正在从视频提取音频...", style="cyan")

    # 获取视频时长（用于进度估算）
    duration = _get_video_duration(video_path, ffmpeg)

    cmd = [
        ffmpeg,
        "-i", str(video_path),
        "-vn",                    # 不要视频
        "-acodec", "pcm_s16le",   # 16-bit PCM
        "-ar", "16000",           # 16kHz 采样率
        "-ac", "1",               # 单声道
        "-y",                     # 覆盖已存在文件
        str(audio_path),
    ]

    try:
        process = subprocess.Popen(
            cmd,
            stderr=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
    except FileNotFoundError:
        raise TranscriptionError(f"ffmpeg 命令未找到: {ffmpeg}，请确认已安装 ffmpeg。")

    with create_progress("提取音频中...") as progress:
        task_id = progress.add_task("提取音频中...", total=duration if duration else None)

        # 解析 ffmpeg stderr 中的 time= 来更新进度
        for line in process.stderr:
            if "time=" in line:
                t = _parse_ffmpeg_time(line)
                if t is not None and duration:
                    progress.update(task_id, completed=int(t), total=int(duration))

        process.wait()

        if process.returncode != 0:
            raise TranscriptionError("ffmpeg 音频提取失败，请检查视频文件是否完整。")

    if not audio_path.exists():
        raise TranscriptionError("音频提取完成但未找到输出文件。")

    file_size_mb = audio_path.stat().st_size / 1024 / 1024
    log_success(f"音频提取完成: {file_size_mb:.1f} MB")

    return audio_path


def _get_video_duration(video_path: Path, ffmpeg_path: str = "ffmpeg") -> float:
    """用 ffprobe 获取视频时长（秒）。"""
    ffprobe = str(Path(ffmpeg_path).parent / "ffprobe.exe")
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        return float(result.stdout.strip())
    except Exception:
        return 0.0


def _parse_ffmpeg_time(line: str) -> float | None:
    """解析 ffmpeg stderr 中的时间戳（秒）。"""
    import re
    m = re.search(r"time=(\d+):(\d+):(\d+)\.(\d+)", line)
    if m:
        h, mi, s, cs = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        return h * 3600 + mi * 60 + s + cs / 100.0
    return None


def transcribe_audio(
    audio_path: Path,
    config: WhisperConfig,
    work_dir: Path,
    console: Console | None = None,
) -> TranscriptionResult:
    """使用 faster-whisper 转录音频。

    Args:
        audio_path: WAV 音频文件路径
        config: Whisper 配置
        work_dir: 工作目录（用于模型缓存日志）
        console: Rich Console

    Returns:
        TranscriptionResult: 转录结果
    """
    if console is None:
        from .utils import console as default_console
        console = default_console

    model_size = config.model_size
    device = config.device
    compute_type = config.compute_type

    log_step("Step 2/4: 语音转文字", f"Whisper 模型: {model_size} | 设备: {device}", style="cyan")

    # 检查 CUDA 可用性
    if device == "cuda":
        try:
            import torch
            if not torch.cuda.is_available():
                log_warning("CUDA 不可用，回退到 CPU")
                device = "cpu"
                compute_type = "int8"
        except ImportError:
            log_warning("PyTorch 未安装，回退到 CPU")
            device = "cpu"
            compute_type = "int8"

    # 加载模型
    console.print(f"  [dim]正在加载 Whisper 模型 '{model_size}'...[/dim]")

    # 设置 HuggingFace 缓存目录到 D 盘（必须在 import faster_whisper 之前设置）
    whisper_cache = Path(config.cache_dir)
    whisper_cache.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HUB_CACHE"] = str(whisper_cache)
    # 禁用 XetHub CAS 传输（国内镜像不支持，会导致 401）
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    # 可选：使用 HuggingFace 镜像加速
    hf_ep = getattr(config, "hf_endpoint", None)
    if hf_ep:
        os.environ["HF_ENDPOINT"] = hf_ep

    start_time = time.time()

    try:
        from faster_whisper import WhisperModel

        model = WhisperModel(
            model_size,
            device=device,
            compute_type=compute_type,
            download_root=str(whisper_cache),
        )
    except Exception as e:
        raise TranscriptionError(f"无法加载 Whisper 模型 '{model_size}': {e}") from e

    load_time = time.time() - start_time
    console.print(f"  [dim]模型加载完成 ({load_time:.1f}s)[/dim]")
    console.print(f"  [dim]模型缓存目录: {whisper_cache}[/dim]")

    # 获取音频时长
    ffmpeg = find_ffmpeg() or "ffmpeg"
    audio_duration = _get_audio_duration(audio_path, ffmpeg)
    if audio_duration == 0:
        audio_duration = 60.0  # 默认假设 60 秒

    # 执行转录
    language = config.language
    console.print(f"  [dim]正在转录 (语言: {language or '自动检测'})...[/dim]")

    with create_progress("转录中...") as progress:
        task_id = progress.add_task("转录中...", total=int(audio_duration))

        segments_list = []
        full_text_parts = []

        try:
            segments_iter, info = model.transcribe(
                str(audio_path),
                language=language,
                beam_size=config.beam_size,
                vad_filter=config.vad_filter,
            )

            detected_language = info.language
            console.print(f"  [dim]检测到语言: {detected_language} (概率: {info.language_probability:.2%})[/dim]")

            for segment in segments_iter:
                segments_list.append(TranscriptionSegment(
                    start=round(segment.start, 2),
                    end=round(segment.end, 2),
                    text=segment.text.strip(),
                ))
                full_text_parts.append(segment.text.strip())
                progress.update(task_id, completed=int(segment.end))

        except Exception as e:
            raise TranscriptionError(f"转录过程出错: {e}") from e

    full_text = "\n".join(full_text_parts)
    duration_min = audio_duration / 60

    log_success(f"转录完成: {len(segments_list)} 个片段, {len(full_text)} 字符, 约 {duration_min:.1f} 分钟音频")

    return TranscriptionResult(
        full_text=full_text,
        segments=segments_list,
        language=detected_language,
        model_used=f"faster-whisper-{model_size}",
        audio_duration=audio_duration,
    )


def _get_audio_duration(audio_path: Path, ffmpeg_path: str = "ffmpeg") -> float:
    """获取音频时长（秒）。"""
    ffprobe = str(Path(ffmpeg_path).parent / "ffprobe.exe")
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        return float(result.stdout.strip())
    except Exception:
        return 0.0


def transcribe(
    video_path: Path,
    work_dir: Path,
    config: WhisperConfig,
    console: Console | None = None,
) -> TranscriptionResult:
    """完整转录流程：提取音频 → 转文字。

    Args:
        video_path: 视频文件路径
        work_dir: 工作目录（存放 audio.wav）
        config: Whisper 配置
        console: Rich Console

    Returns:
        TranscriptionResult: 转录结果
    """
    audio_path = work_dir / "audio.wav"

    # 提取音频
    if not audio_path.exists():
        extract_audio(video_path, audio_path, console)
    else:
        log_success("使用已缓存的音频文件")

    # 转文字
    return transcribe_audio(audio_path, config, work_dir, console)
