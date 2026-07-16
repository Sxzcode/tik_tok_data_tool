"""
文档导出模块 —— 使用 Jinja2 模板渲染 Markdown 知识文档并保存到知识库。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from jinja2 import Environment, BaseLoader, TemplateNotFound
from rich.console import Console

from .models import SummaryResult, VideoInfo, TranscriptionResult, KnowledgeBaseConfig, sanitize_filename
from .utils import log_step, log_success, log_error


# 内置模板（作为回退，当外部模板文件不可用时使用）
BUILTIN_TEMPLATE = """---
title: "{{ summary.title }}"
source: "{{ video_info.source_url }}"
author: "{{ video_info.author }}"
date_processed: "{{ now.strftime('%Y-%m-%d %H:%M:%S') }}"
category: "{{ summary.category }}"
tags: [{% for tag in summary.tags %}"{{ tag }}"{% if not loop.last %}, {% endif %}{% endfor %}]
original_duration: {{ video_info.duration }}
language: "{{ transcript.language }}"
---

# {{ summary.title }}

> **来源**: [{{ video_info.title or '抖音视频' }}]({{ video_info.source_url }})
> **作者**: {{ video_info.author }}
> **时长**: {{ video_info.duration // 60 }}m {{ video_info.duration % 60 }}s
> **处理时间**: {{ now.strftime('%Y-%m-%d %H:%M') }}
> **分类**: {{ summary.category }}

---

## 内容总结

{% for section in summary.sections %}
### {{ section.heading }}

{{ section.content }}

{% endfor %}

---

## 核心知识点

{% for kp in summary.key_points %}
- **{{ kp.point }}**
  {{ kp.detail }}
{% endfor %}

---

{% if summary.interview_answer %}
## 面试回答模板

{{ summary.interview_answer }}

---

{% endif %}
{% if summary.related_concepts %}
## 延伸学习

{% for concept in summary.related_concepts %}
- {{ concept }}
{% endfor %}

---

{% endif %}
## 原始转录

<details>
<summary>点击展开（{{ transcript.segments|length }} 个片段，约 {{ transcript.full_text|length }} 字符）</summary>

{% for segment in transcript.segments %}
**[{{ '%02d:%02d' | format(segment.start // 60 | int, segment.start % 60 | int) }}]** {{ segment.text }}
{% endfor %}

</details>

---

*由 tiktok_tools 于 {{ now.strftime('%Y-%m-%d %H:%M:%S') }} 自动生成*
"""


class ExportError(Exception):
    """导出失败异常。"""
    pass


def _get_template(template_path: Path | None = None) -> str:
    """获取模板内容：优先外部文件，否则使用内置模板。"""
    if template_path and template_path.exists():
        return template_path.read_text(encoding="utf-8")
    return BUILTIN_TEMPLATE


def _format_time(seconds: float) -> str:
    """格式化秒数为 mm:ss。"""
    m = int(seconds // 60)
    s = int(seconds % 60)
    return f"{m:02d}:{s:02d}"


def export_document(
    summary: SummaryResult,
    video_info: VideoInfo,
    transcript: TranscriptionResult,
    kb_config: KnowledgeBaseConfig,
    template_path: Path | None = None,
    console: Console | None = None,
) -> Path:
    """生成并保存 Markdown 知识文档。

    Args:
        summary: AI 总结结果
        video_info: 视频信息
        transcript: 转录结果
        kb_config: 知识库配置
        template_path: 自定义模板路径（可选）
        console: Rich Console

    Returns:
        保存的文件路径

    Raises:
        ExportError: 导出失败
    """
    if console is None:
        from .utils import console as default_console
        console = default_console

    log_step("Step 4/4: 生成文档", f"知识库路径: {kb_config.path}", style="cyan")

    now = datetime.now()
    safe_title = sanitize_filename(summary.title)

    # 构建子目录路径
    subdir = kb_config.subdir_format.format(
        category=sanitize_filename(summary.category),
        date=now,
        title=safe_title,
    )

    # 构建文件名
    filename = kb_config.filename_format.format(
        title=safe_title,
        category=sanitize_filename(summary.category),
        date=now,
    )

    # 完整输出路径
    output_dir = Path(kb_config.path) / subdir
    output_dir.mkdir(parents=True, exist_ok=True)

    output_path = output_dir / filename

    # 处理同名文件冲突
    if output_path.exists():
        counter = 2
        stem = output_path.stem
        while output_path.exists():
            output_path = output_dir / f"{stem} ({counter}).md"
            counter += 1
        console.print(f"  [dim]文件名已存在，使用: {output_path.name}[/dim]")

    # 渲染模板
    template_str = _get_template(template_path)

    # 使用 Jinja2 渲染（注册自定义过滤器）
    env = Environment(loader=BaseLoader())
    env.filters["format_time"] = _format_time

    template = env.from_string(template_str)

    rendered = template.render(
        summary=summary,
        video_info=video_info,
        transcript=transcript,
        now=now,
    )

    # 写入文件
    output_path.write_text(rendered, encoding="utf-8")

    file_size_kb = output_path.stat().st_size / 1024
    log_success(f"文档已保存: {output_path} ({file_size_kb:.1f} KB)")

    console.print()
    console.print(f"  [bold green]📄 知识文档已生成！[/bold green]")
    console.print(f"  [bold]  路径:[/bold] {output_path}")
    console.print(f"  [bold]  标题:[/bold] {summary.title}")
    console.print(f"  [bold]  分类:[/bold] {summary.category}")
    console.print(f"  [bold]  标签:[/bold] {', '.join(summary.tags)}")

    return output_path
