"""
数据模型定义 —— 所有模块共用的 Pydantic 结构体。
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field


# ============================================================
# 视频信息
# ============================================================

class VideoInfo(BaseModel):
    """yt-dlp 提取的视频元数据"""
    video_id: str = ""
    title: str = ""
    description: str = ""
    author: str = ""
    duration: int = 0          # 秒
    source_url: str = ""
    download_path: str = ""    # 下载后的本地路径
    thumbnail: str = ""
    view_count: int = 0
    like_count: int = 0


# ============================================================
# 转录结果
# ============================================================

class TranscriptionSegment(BaseModel):
    start: float  # 秒
    end: float    # 秒
    text: str


class TranscriptionResult(BaseModel):
    full_text: str
    segments: list[TranscriptionSegment] = Field(default_factory=list)
    language: str = "zh"
    model_used: str = ""
    audio_duration: float = 0.0


# ============================================================
# AI 总结结果
# ============================================================

class Section(BaseModel):
    heading: str
    content: str


class KeyPoint(BaseModel):
    point: str
    detail: str = ""


class SummaryResult(BaseModel):
    title: str
    category: str = "technology"
    tags: list[str] = Field(default_factory=list)
    sections: list[Section] = Field(default_factory=list)
    key_points: list[KeyPoint] = Field(default_factory=list)
    interview_answer: str = ""
    related_concepts: list[str] = Field(default_factory=list)
    raw_response: str = ""

    @property
    def summary(self) -> str:
        """向后兼容：从 sections 拼接出摘要文本。"""
        if not self.sections:
            return ""
        return "\n\n".join(
            f"## {s.heading}\n\n{s.content}" for s in self.sections
        )


# ============================================================
# 流水线状态 (断点续跑)
# ============================================================

class PipelineState(BaseModel):
    step: str = "init"  # init | downloaded | transcribed | summarized | exported | failed
    video_info: Optional[VideoInfo] = None
    transcript: Optional[TranscriptionResult] = None
    summary: Optional[SummaryResult] = None
    errors: list[dict] = Field(default_factory=list)
    started_at: str = ""
    updated_at: str = ""


# ============================================================
# 配置模型
# ============================================================

class WhisperConfig(BaseModel):
    model_size: str = "medium"
    device: str = "cpu"
    compute_type: str = "int8"
    language: Optional[str] = None
    beam_size: int = 5
    vad_filter: bool = True
    cache_dir: str = "D:/agent_tools/tiktok_tools/cache/whisper"  # 模型下载目录
    hf_endpoint: str = ""  # HuggingFace 镜像，留空=直连；国内可填 https://hf-mirror.com


class DeepSeekConfig(BaseModel):
    api_key: str = ""
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-chat"
    max_tokens: int = 4096
    temperature: float = 0.3
    request_timeout: int = 120


class KnowledgeBaseConfig(BaseModel):
    path: str = "D:/knowledge_base"
    subdir_format: str = "{category}/{date:%Y-%m-%d}"
    filename_format: str = "{title}.md"


class PipelineConfig(BaseModel):
    work_dir: str = "D:/agent_tools/tiktok_tools/work"
    keep_video: bool = False
    keep_audio: bool = False
    max_retries: int = 3
    transcript_max_chars: int = 12000


class LoggingConfig(BaseModel):
    level: str = "INFO"
    file: Optional[str] = None


class Config(BaseModel):
    whisper: WhisperConfig = Field(default_factory=WhisperConfig)
    deepseek: DeepSeekConfig = Field(default_factory=DeepSeekConfig)
    knowledge_base: KnowledgeBaseConfig = Field(default_factory=KnowledgeBaseConfig)
    pipeline: PipelineConfig = Field(default_factory=PipelineConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


# ============================================================
# 工具函数
# ============================================================

def extract_douyin_url(text: str) -> str:
    """从抖音分享文案中提取视频链接。

    >>> extract_douyin_url('复制打开抖音，看看【作者】xxx https://v.douyin.com/abc123/ :9pm')
    'https://v.douyin.com/abc123/'
    >>> extract_douyin_url('https://www.douyin.com/video/7123456789')
    'https://www.douyin.com/video/7123456789'
    """
    # 匹配抖音短链接和完整链接
    patterns = [
        r'(https?://v\.douyin\.com/\S+?)(?:\s|$|:)',   # 短链接，遇到空格/结尾/冒号结束
        r'(https?://www\.douyin\.com/video/\d+\S*?)(?:\s|$)',  # 完整链接
        r'(https?://www\.douyin\.com/note/\d+\S*?)(?:\s|$)',   # 图文
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            # 清理末尾可能带上的标点
            url = m.group(1).rstrip('.,，。！!？?;；：:')
            return url
    # 如果本身就是干净 URL
    if text.startswith("http") and "douyin.com" in text:
        return text.strip().split()[0].rstrip('.,，。')
    return text


def video_id_from_url(url: str) -> str:
    """从抖音 URL 提取视频 ID，用于工作目录命名。"""
    # 先尝试提取纯净 URL
    url = extract_douyin_url(url)
    # 匹配常见抖音 URL 模式
    patterns = [
        r"/video/(\d+)",           # www.douyin.com/video/7123456789
        r"/note/(\d+)",            # 图文
        r"video/(\d+)",
        r"modal_id=(\d+)",
    ]
    for pat in patterns:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    # 兜底：用 URL 的 hash
    import hashlib
    return hashlib.md5(url.encode()).hexdigest()[:12]


def sanitize_filename(name: str, max_len: int = 80) -> str:
    """清理文件名，移除非法字符。"""
    # 移除或替换 Windows/Linux 文件系统非法字符
    name = re.sub(r'[<>:"/\\|?*]', '-', name)
    # 合并多个空格/连字符
    name = re.sub(r'\s+', ' ', name)
    name = re.sub(r'-{2,}', '-', name)
    name = name.strip(' .-')
    if len(name) > max_len:
        name = name[:max_len].rsplit(' ', 1)[0]
    return name or "untitled"
