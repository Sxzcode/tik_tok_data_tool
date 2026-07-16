"""
配置加载与验证 —— 读取 config.yaml，解析 ${ENV_VAR} 占位符，返回 Config 对象。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

from .models import (
    Config,
    WhisperConfig,
    DeepSeekConfig,
    KnowledgeBaseConfig,
    PipelineConfig,
    LoggingConfig,
)


def _resolve_env_vars(value: str) -> str:
    """递归解析字符串中的 ${ENV_VAR} 占位符。"""

    def _replace(m: re.Match) -> str:
        var_name = m.group(1)
        default = m.group(2)
        if default is not None:
            # ${VAR:-default}
            return os.environ.get(var_name, default[2:])  # strip ':-'
        return os.environ.get(var_name, "")

    return re.sub(r'\$\{(\w+)(:-[^}]+)?\}', _replace, value)


def _walk_and_resolve(obj):
    """递归遍历配置字典，解析所有字符串值中的环境变量。"""
    if isinstance(obj, dict):
        return {k: _walk_and_resolve(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_walk_and_resolve(item) for item in obj]
    elif isinstance(obj, str):
        return _resolve_env_vars(obj)
    return obj


def get_default_config_path() -> Path:
    """配置文件的查找顺序：
    1. ./config.yaml (当前目录)
    2. D:/agent_tools/tiktok_tools/config.yaml
    3. ~/.config/tiktok_tools/config.yaml
    """
    cwd_config = Path.cwd() / "config.yaml"
    if cwd_config.exists():
        return cwd_config

    d_drive_config = Path("D:/agent_tools/tiktok_tools/config.yaml")
    if d_drive_config.exists():
        return d_drive_config

    home_config = Path.home() / ".config" / "tiktok_tools" / "config.yaml"
    if home_config.exists():
        return home_config

    # 优先返回 D 盘路径（作为默认创建位置）
    if d_drive_config.parent.exists():
        return d_drive_config

    return cwd_config  # 回退到当前目录


def load_config(config_path: Path | None = None) -> Config:
    """加载并验证配置文件。"""
    if config_path is None:
        config_path = get_default_config_path()

    if not config_path.exists():
        raise FileNotFoundError(
            f"配置文件不存在: {config_path}\n"
            f"请运行 'douyin config init' 创建初始配置，"
            f"或复制 config.example.yaml 为 config.yaml 并填入你的配置。"
        )

    with open(config_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    # 解析环境变量占位符
    raw = _walk_and_resolve(raw)

    # 分块构建配置对象
    whisper_raw = raw.get("whisper", {})
    deepseek_raw = raw.get("deepseek", {})
    kb_raw = raw.get("knowledge_base", {})
    pipeline_raw = raw.get("pipeline", {})
    logging_raw = raw.get("logging", {})

    return Config(
        whisper=WhisperConfig(**whisper_raw),
        deepseek=DeepSeekConfig(**deepseek_raw),
        knowledge_base=KnowledgeBaseConfig(**kb_raw),
        pipeline=PipelineConfig(**pipeline_raw),
        logging=LoggingConfig(**logging_raw),
    )
