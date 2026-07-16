"""
CLI 入口 —— click 命令组，提供 douyin 命令行工具。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Windows 下强制 UTF-8 编码，避免 emoji 输出乱码
if sys.platform == "win32":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import click
import yaml

from . import __version__


@click.group()
@click.version_option(__version__, prog_name="douyin")
@click.option(
    "--config", "-c",
    "config_path",
    type=click.Path(exists=False, dir_okay=False, path_type=Path),
    help="配置文件路径 (默认: 自动查找)",
)
@click.pass_context
def cli(ctx: click.Context, config_path: Path | None):
    """抖音视频 → 知识文档 个人Agent工具

    自动下载抖音视频、语音转文字、AI总结、生成Markdown知识文档。
    """
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config_path


# ============================================================
# process —— 主命令：完整流程
# ============================================================

@cli.command()
@click.argument("url", required=False)
@click.option(
    "--tags", "-t",
    default="",
    help="逗号分隔的标签 (如 'ai,python,编程')",
)
@click.option(
    "--category",
    default=None,
    help="覆盖 AI 推断的分类",
)
@click.option(
    "--cookies",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Netscape 格式 Cookie 文件（解决需要登录才能下载的视频）",
)
@click.option(
    "--local-video",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="本地视频文件路径（跳过下载，直接转写本地文件）",
)
@click.option(
    "--title",
    default=None,
    help="自定义视频标题（配合 --local-video 使用）",
)
@click.option(
    "--model-size",
    default=None,
    help="覆盖 Whisper 模型大小 (tiny/base/small/medium/large-v3)",
)
@click.option(
    "--no-resume",
    is_flag=True,
    default=False,
    help="忽略已保存的进度，从头开始",
)
@click.option(
    "--keep-video",
    is_flag=True,
    default=False,
    help="保留下载的视频文件",
)
@click.option(
    "--keep-audio",
    is_flag=True,
    default=False,
    help="保留提取的音频文件",
)
@click.option(
    "--output-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="覆盖知识库输出目录",
)
@click.pass_context
def process(
    ctx: click.Context,
    url: str | None,
    tags: str,
    category: str | None,
    model_size: str | None,
    no_resume: bool,
    keep_video: bool,
    keep_audio: bool,
    output_dir: Path | None,
    cookies: Path | None,
    local_video: Path | None,
    title: str | None,
):
    """完整流程：下载 → 转录 → AI总结 → 导出知识文档

    \b
    URL: 抖音视频链接（支持 v.douyin.com 短链接和 www.douyin.com 完整链接）
         使用 --local-video 时可不提供 URL

    \b
    示例:
      douyin process https://v.douyin.com/xxxxx/
      douyin process https://v.douyin.com/xxxxx/ -t "python,ai" --model-size small
      douyin process https://v.douyin.com/xxxxx/ --cookies ./cookies.txt
      douyin process --local-video ./my_video.mp4 -t "ai,编程" --title "某个视频"
    """
    from .config import load_config
    from .pipeline import run_pipeline, PipelineError

    console = _get_console()

    # 参数校验
    if not url and not local_video:
        console.print("[red]❌ 请提供抖音视频 URL 或使用 --local-video 指定本地视频文件[/red]")
        sys.exit(1)

    # 自动从分享文案中提取 URL
    if url:
        from .models import extract_douyin_url
        extracted = extract_douyin_url(url)
        if extracted != url:
            console.print(f"  [dim]从分享文案中提取链接: {extracted}[/dim]")
        url = extracted

    # 加载配置
    config_path = ctx.obj.get("config_path")
    try:
        config = load_config(config_path)
    except FileNotFoundError as e:
        console.print(f"[red]❌ {e}[/red]")
        sys.exit(1)
    except Exception as e:
        console.print(f"[red]❌ 配置加载失败: {e}[/red]")
        sys.exit(1)

    # 应用命令行覆盖
    if model_size:
        config.whisper.model_size = model_size
    if output_dir:
        config.knowledge_base.path = str(output_dir)
    if keep_video:
        config.pipeline.keep_video = True
    if keep_audio:
        config.pipeline.keep_audio = True

    # 解析标签
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]

    # 运行流水线
    try:
        output_path = run_pipeline(
            url=url or "",
            tags=tag_list,
            config=config,
            resume=not no_resume,
            cookies=cookies,
            local_video=local_video,
            title=title,
        )

        # 如果用户指定了 category，在导出的文件中覆盖
        if category:
            _apply_category_override(output_path, category)

        console.print(f"\n[bold green]✅ 完成！知识文档: {output_path}[/bold green]")

    except PipelineError as e:
        console.print(f"\n[red]❌ 处理失败: {e}[/red]")
        console.print("[dim]提示: 重新运行相同命令可以从断点继续处理[/dim]")
        sys.exit(1)
    except KeyboardInterrupt:
        console.print("\n[yellow]⚠ 用户中断，进度已保存。下次运行将从断点继续。[/yellow]")
        sys.exit(130)


def _apply_category_override(filepath: Path, category: str):
    """在已导出的 md 文件中覆盖分类。"""
    if not filepath.exists():
        return
    content = filepath.read_text(encoding="utf-8")
    import re
    content = re.sub(r'category: ".*?"', f'category: "{category}"', content)
    content = re.sub(r'\*\*分类\*\*: .*', f'**分类**: {category}', content)
    filepath.write_text(content, encoding="utf-8")


# ============================================================
# download —— 单独下载
# ============================================================

@cli.command()
@click.argument("url")
@click.option(
    "--output", "-o",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("./downloads"),
    help="下载目录 (默认: ./downloads)",
)
@click.option(
    "--cookies",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Netscape 格式 Cookie 文件",
)
def download(url: str, output: Path, cookies: Path | None):
    """单独下载抖音视频（不进行后续处理）。

    \b
    示例:
      douyin download https://v.douyin.com/xxxxx/
      douyin download https://v.douyin.com/xxxxx/ -o ./my_videos
      douyin download https://v.douyin.com/xxxxx/ --cookies ./cookies.txt
    """
    from .downloader import download_video, DownloadError

    console = _get_console()
    output.mkdir(parents=True, exist_ok=True)
    out_file = output / "video"

    try:
        video_info = download_video(url, out_file, console, cookies=cookies)
        console.print(f"\n[bold green]✅ 下载完成！[/bold green]")
        console.print(f"  文件: {video_info.download_path}")
        console.print(f"  标题: {video_info.title}")
        console.print(f"  作者: {video_info.author}")
    except DownloadError as e:
        console.print(f"[red]❌ {e}[/red]")
        sys.exit(1)


# ============================================================
# transcribe —— 单独转录
# ============================================================

@cli.command()
@click.argument("file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--model-size", default="medium", help="Whisper 模型大小")
@click.option("--device", default="cpu", help="运行设备 (cpu/cuda)")
@click.option("--language", default=None, help="语言代码 (zh/en/...)")
@click.option("--output", "-o", type=click.Path(file_okay=False, path_type=Path), default=None, help="输出目录")
def transcribe_cmd(file: Path, model_size: str, device: str, language: str | None, output: Path | None):
    """单独对视频/音频文件进行语音转文字。

    \b
    FILE: 视频或音频文件路径

    \b
    示例:
      douyin transcribe video.mp4
      douyin transcribe audio.wav --model-size large-v3 --device cuda
      douyin transcribe video.mp4 --language zh -o ./transcripts
    """
    from .transcriber import extract_audio, transcribe_audio, TranscriptionError
    from .models import WhisperConfig

    console = _get_console()
    output_dir = output or Path("./transcripts")
    output_dir.mkdir(parents=True, exist_ok=True)

    config = WhisperConfig(
        model_size=model_size,
        device=device,
        language=language,
    )

    try:
        # 判断是视频还是音频
        audio_exts = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac"}
        if file.suffix.lower() in audio_exts:
            audio_path = file
        else:
            audio_path = output_dir / "audio.wav"
            extract_audio(file, audio_path, console)

        result = transcribe_audio(audio_path, config, output_dir, console)

        # 保存转录结果
        txt_path = output_dir / f"{file.stem}_transcript.txt"
        json_path = output_dir / f"{file.stem}_transcript.json"

        txt_path.write_text(result.full_text, encoding="utf-8")
        json_path.write_text(result.model_dump_json(indent=2, ensure_ascii=False), encoding="utf-8")

        console.print(f"\n[bold green]✅ 转录完成！[/bold green]")
        console.print(f"  文本: {txt_path}")
        console.print(f"  JSON: {json_path}")
        console.print(f"  字符数: {len(result.full_text)}")
        console.print(f"  语言: {result.language}")

    except TranscriptionError as e:
        console.print(f"[red]❌ {e}[/red]")
        sys.exit(1)


# ============================================================
# summarize —— 单独总结
# ============================================================

@cli.command()
@click.argument("transcript_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--title", default="未知视频", help="视频标题")
@click.option("--author", default="未知作者", help="视频作者")
@click.option("--tags", "-t", default="", help="逗号分隔的标签")
@click.option("--output", "-o", type=click.Path(file_okay=False, path_type=Path), default=None, help="输出目录")
def summarize_cmd(
    transcript_file: Path,
    title: str,
    author: str,
    tags: str,
    output: Path | None,
):
    """单独对转录文本进行 AI 总结。

    \b
    TRANSCRIPT_FILE: 转录文本文件 (.txt)

    \b
    示例:
      douyin summarize transcript.txt --title "Python技巧" --author "@tech_author"
      douyin summarize transcript.txt -t "ai,编程" -o ./summaries
    """
    from .summarizer import summarize, SummarizationError
    from .transcriber import TranscriptionError
    from .models import VideoInfo, TranscriptionResult, DeepSeekConfig
    from .config import load_config

    console = _get_console()

    # 加载配置获取 API key
    try:
        config = load_config()
    except Exception as e:
        console.print(f"[red]❌ 配置加载失败: {e}[/red]")
        sys.exit(1)

    # 读取转录文本
    transcript_text = transcript_file.read_text(encoding="utf-8")

    video_info = VideoInfo(
        title=title,
        author=author,
        source_url="",
    )
    transcript = TranscriptionResult(
        full_text=transcript_text,
        language="zh",
    )
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]

    try:
        result = summarize(
            transcript=transcript,
            video_info=video_info,
            user_tags=tag_list,
            config=config.deepseek,
            transcript_max_chars=config.pipeline.transcript_max_chars,
            console=console,
        )

        console.print(f"\n[bold green]✅ 总结完成！[/bold green]")
        console.print(f"  标题: {result.title}")
        console.print(f"  分类: {result.category}")
        console.print(f"  要点数: {len(result.key_points)}")
        console.print(f"  标签: {', '.join(result.tags)}")

        # 保存结果
        if output:
            output.mkdir(parents=True, exist_ok=True)
            out_path = output / "summary.json"
            out_path.write_text(result.model_dump_json(indent=2, ensure_ascii=False), encoding="utf-8")
            console.print(f"  已保存: {out_path}")

    except SummarizationError as e:
        console.print(f"[red]❌ {e}[/red]")
        sys.exit(1)


# ============================================================
# config 管理
# ============================================================

@cli.group()
def config_group():
    """管理配置文件。"""
    pass


@config_group.command("show")
@click.option("--reveal", is_flag=True, default=False, help="显示完整 API Key（默认隐藏）")
def config_show(reveal: bool):
    """显示当前生效的配置。"""
    from .config import load_config, get_default_config_path
    import json as _json

    console = _get_console()

    try:
        conf_path = get_default_config_path()
        config = load_config(conf_path)

        # 构建显示用的字典
        data = config.model_dump()

        # 隐藏敏感信息
        if not reveal and data.get("deepseek", {}).get("api_key"):
            key = data["deepseek"]["api_key"]
            if len(key) > 8:
                data["deepseek"]["api_key"] = key[:4] + "****" + key[-4:]

        console.print(f"[bold]配置文件:[/bold] {conf_path}")
        console.print(f"[bold]是否生效:[/bold] {'是' if conf_path.exists() else '否 — 文件不存在'}")
        console.print()
        console.print(_json.dumps(data, indent=2, ensure_ascii=False))

    except Exception as e:
        console.print(f"[red]❌ {e}[/red]")
        sys.exit(1)


@config_group.command("init")
@click.option("--path", "-p", type=click.Path(dir_okay=False, path_type=Path), help="配置文件输出路径")
def config_init(path: Path | None):
    """交互式创建 config.yaml。"""
    console = _get_console()

    output = path or Path.cwd() / "config.yaml"

    if output.exists():
        console.print(f"[yellow]配置文件已存在: {output}[/yellow]")
        if not click.confirm("是否覆盖？"):
            return

    console.print("[bold]创建配置文件[/bold]")
    console.print("按 Enter 使用默认值\n")

    # Whisper 配置
    console.print("[cyan]--- Whisper 语音转文字 ---[/cyan]")
    model_size = click.prompt("模型大小", default="medium").strip()
    device = click.prompt("设备 (cpu/cuda)", default="cpu").strip()
    language = click.prompt("语言 (留空=自动检测)", default="").strip() or None

    # DeepSeek 配置
    console.print("\n[cyan]--- DeepSeek API ---[/cyan]")
    api_key = click.prompt("API Key", default=os.environ.get("DEEPSEEK_API_KEY", "")).strip()
    base_url = click.prompt("API 地址", default="https://api.deepseek.com/v1").strip()
    model = click.prompt("模型", default="deepseek-chat").strip()

    # 知识库配置
    console.print("\n[cyan]--- 知识库 ---[/cyan]")
    kb_path = click.prompt("知识库根目录", default="D:/knowledge_base").strip()

    # 生成配置
    config_dict = {
        "whisper": {
            "model_size": model_size,
            "device": device,
            "compute_type": "int8",
            "language": language,
            "beam_size": 5,
            "vad_filter": True,
            "cache_dir": "D:/agent_tools/tiktok_tools/cache/whisper",
        },
        "deepseek": {
            "api_key": api_key if not api_key.startswith("$") else f"${{{api_key}}}",
            "base_url": base_url,
            "model": model,
            "max_tokens": 4096,
            "temperature": 0.3,
            "request_timeout": 120,
        },
        "knowledge_base": {
            "path": kb_path,
            "subdir_format": "{category}/{date:%Y-%m-%d}",
            "filename_format": "{title}.md",
        },
        "pipeline": {
            "work_dir": "D:/agent_tools/tiktok_tools/work",
            "keep_video": False,
            "keep_audio": False,
            "max_retries": 3,
            "transcript_max_chars": 12000,
        },
        "logging": {
            "level": "INFO",
            "file": None,
        },
    }

    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as f:
        yaml.dump(config_dict, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

    # 写入注释和更友好的格式
    _write_config_with_comments(output, api_key)

    console.print(f"\n[bold green]✅ 配置文件已创建: {output}[/bold green]")
    console.print(f"[dim]请确保已设置 DEEPSEEK_API_KEY 环境变量，或直接在配置文件中填入 API Key[/dim]")


def _write_config_with_comments(filepath: Path, api_key: str):
    """重写配置文件，添加注释。"""
    # 直接写入带注释的模版（比 YAML dump 更可读）
    content = f"""# ============================================================
# 抖音视频 → 知识文档 个人Agent工具 - 配置文件
# ============================================================

# --- Whisper 语音转文字 ---
whisper:
  model_size: "medium"          # tiny | base | small | medium | large-v3
  device: "cpu"                 # "cpu" | "cuda"
  compute_type: "int8"          # "int8" | "int8_float16" | "float16" | "auto"
  language: null                # null = 自动检测 | "zh" | "en"
  beam_size: 5
  vad_filter: true              # 语音活动检测，跳过静音
  cache_dir: "D:/agent_tools/tiktok_tools/cache/whisper"  # 模型下载缓存目录

# --- DeepSeek API (OpenAI 兼容) ---
deepseek:
  api_key: "${{DEEPSEEK_API_KEY}}"   # 或直接填写: "sk-xxxx"
  base_url: "https://api.deepseek.com/v1"
  model: "deepseek-chat"
  max_tokens: 4096
  temperature: 0.3
  request_timeout: 120          # 请求超时（秒）

# --- 知识库输出 ---
knowledge_base:
  path: "D:/knowledge_base"     # 知识库根目录（可改为你的 Obsidian/Notion 目录）
  subdir_format: "{{category}}/{{date:%Y-%m-%d}}"
  filename_format: "{{title}}.md"

# --- 流水线行为 ---
pipeline:
  work_dir: "D:/agent_tools/tiktok_tools/work"  # 临时工作目录
  keep_video: false             # 保留下载的视频
  keep_audio: false             # 保留提取的音频
  max_retries: 3                # 网络重试次数
  transcript_max_chars: 12000   # 发送给 LLM 的最大字符数

# --- 日志 ---
logging:
  level: "INFO"                 # DEBUG | INFO | WARNING | ERROR
  file: null                    # null = 控制台输出, 或指定文件路径
"""
    filepath.write_text(content, encoding="utf-8")


@config_group.command("path")
def config_path_cmd():
    """显示当前使用的配置文件路径。"""
    from .config import get_default_config_path

    console = _get_console()
    conf_path = get_default_config_path()
    console.print(f"[bold]配置文件路径:[/bold] {conf_path}")
    console.print(f"[bold]文件存在:[/bold] {'是' if conf_path.exists() else '否'}")


# ============================================================
# 辅助函数
# ============================================================

def _get_console():
    """获取全局 Console 实例。"""
    from .utils import console as utils_console
    return utils_console


def main():
    """程序入口点（用于 setup.py console_scripts）。"""
    cli()


if __name__ == "__main__":
    main()
