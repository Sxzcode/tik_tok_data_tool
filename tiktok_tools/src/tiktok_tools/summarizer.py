"""
AI 总结模块 —— 使用 DeepSeek API 对视频转录文本进行结构化总结。
"""

from __future__ import annotations

import json
import re
import time

from openai import OpenAI
from rich.console import Console

from .models import SummaryResult, VideoInfo, TranscriptionResult, DeepSeekConfig
from .utils import log_step, log_success, log_error, log_warning, retry


# DeepSeek 结构化总结系统提示词
SYSTEM_PROMPT = """你是一个技术知识管理专家。把视频转录转化为一份**结构化、可直接用于复习备考**的知识文档。

输出 JSON，字段如下：

1. title: 知识标题（10-30字）
2. category: 分类（编程开发/AI机器学习/系统设计/前端/后端/DevOps/数据库/职业成长/面试题/工具推荐）
3. tags: 3-6个话题标签
4. sections: 按逻辑组织的章节数组（非时间线），每章 heading + content。例如：
   [{"heading":"问题背景","content":"..."}, {"heading":"核心原因","content":"列出具体原因，每条单独成段"}, {"heading":"解决方案","content":"每个方案含具体例子、步骤、术语"}]
5. key_points: 知识点数组，每项 point（标题）+ detail（2-4句详解，含视频中具体例子/术语/数据）
6. interview_answer: 若为面试题则生成200-400字可直接用的回答模板，否则空字符串
7. related_concepts: 2-5个延伸学习方向

原则：具体>笼络、结构化>叙述、可直接粘贴到笔记使用。
输出【仅限 JSON】，不要代码块。"""


class SummarizationError(Exception):
    """总结失败异常。"""
    pass


def _truncate_transcript(text: str, max_chars: int) -> str:
    """智能截断转录文本，保留开头和结尾。"""
    if len(text) <= max_chars:
        return text

    # 保留前 2/3 和后 1/3
    head_size = int(max_chars * 0.65)
    tail_size = max_chars - head_size - 50

    head = text[:head_size]
    tail = text[-tail_size:]

    return (
        f"{head}\n\n"
        f"[注意: 原文共 {len(text)} 字符，中间部分已省略，请基于已有信息总结]\n\n"
        f"{tail}"
    )


def _parse_json_response(text: str) -> dict:
    """从 LLM 回复中提取 JSON 对象。"""
    # 尝试直接解析
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 尝试提取 JSON 代码块
    json_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', text)
    if json_match:
        try:
            return json.loads(json_match.group(1))
        except json.JSONDecodeError:
            pass

    # 尝试找到最外层 {}
    brace_start = text.find('{')
    brace_end = text.rfind('}')
    if brace_start != -1 and brace_end > brace_start:
        try:
            return json.loads(text[brace_start:brace_end + 1])
        except json.JSONDecodeError:
            pass

    raise SummarizationError(f"无法解析 AI 回复为 JSON。原始回复:\n{text[:500]}...")


@retry(max_attempts=2, backoff=2.0)
def _call_deepseek(
    client: OpenAI,
    model: str,
    system_prompt: str,
    user_message: str,
    max_tokens: int,
    temperature: float,
    timeout: int,
) -> str:
    """调用 DeepSeek API（带重试）。"""
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=timeout,
    )
    content = response.choices[0].message.content
    if content is None:
        raise SummarizationError("DeepSeek 返回空回复")
    return content


def summarize(
    transcript: TranscriptionResult,
    video_info: VideoInfo,
    user_tags: list[str],
    config: DeepSeekConfig,
    transcript_max_chars: int = 12000,
    console: Console | None = None,
) -> SummaryResult:
    """将转录文本发送给 DeepSeek 进行总结。

    Args:
        transcript: 转录结果
        video_info: 视频元数据
        user_tags: 用户指定的标签
        config: DeepSeek 配置
        transcript_max_chars: 发送给 LLM 的最大字符数
        console: Rich Console

    Returns:
        SummaryResult: 结构化总结
    """
    if console is None:
        from .utils import console as default_console
        console = default_console

    log_step("Step 3/4: AI 总结", f"DeepSeek 模型: {config.model}", style="cyan")

    # 检查 API key
    if not config.api_key:
        raise SummarizationError(
            "DeepSeek API Key 未设置。\n"
            "请在 config.yaml 中设置 deepseek.api_key，"
            "或设置环境变量 DEEPSEEK_API_KEY。"
        )

    # 准备转录文本
    full_text = transcript.full_text
    original_len = len(full_text)
    truncated_text = _truncate_transcript(full_text, transcript_max_chars)

    if len(truncated_text) < original_len:
        console.print(f"  [dim]转录文本过长 ({original_len} 字符)，已智能截断到 {len(truncated_text)} 字符[/dim]")

    # 构建用户消息
    user_message = f"""视频信息：
- 标题: {video_info.title}
- 作者: {video_info.author}
- 时长: {video_info.duration // 60}分{video_info.duration % 60}秒

用户标签: {', '.join(user_tags) if user_tags else '无'}

转录文本：
{truncated_text}"""

    # 创建 OpenAI 兼容客户端（指向 DeepSeek）
    client = OpenAI(
        api_key=config.api_key,
        base_url=config.base_url,
    )

    console.print("  [dim]正在调用 DeepSeek API...[/dim]")
    start_time = time.time()

    try:
        raw_response = _call_deepseek(
            client=client,
            model=config.model,
            system_prompt=SYSTEM_PROMPT,
            user_message=user_message,
            max_tokens=config.max_tokens,
            temperature=config.temperature,
            timeout=config.request_timeout,
        )
    except Exception as e:
        raise SummarizationError(f"DeepSeek API 调用失败: {e}") from e

    elapsed = time.time() - start_time
    console.print(f"  [dim]API 响应耗时: {elapsed:.1f}s[/dim]")

    # 解析 JSON 响应
    data = _parse_json_response(raw_response)

    # 解析 sections
    sections = []
    for s in data.get("sections", []):
        if isinstance(s, dict):
            sections.append({"heading": s.get("heading", ""), "content": s.get("content", "")})

    # 解析 key_points（兼容新旧格式）
    key_points = []
    for kp in data.get("key_points", []):
        if isinstance(kp, dict):
            key_points.append({"point": kp.get("point", ""), "detail": kp.get("detail", "")})
        elif isinstance(kp, str):
            key_points.append({"point": kp, "detail": ""})

    all_tags = list(user_tags) + [t for t in data.get("tags", []) if t not in user_tags]

    result = SummaryResult(
        title=data.get("title", video_info.title or "未命名"),
        category=data.get("category", "technology"),
        tags=all_tags,
        sections=sections,
        key_points=key_points,
        interview_answer=data.get("interview_answer", ""),
        related_concepts=data.get("related_concepts", []),
        raw_response=raw_response,
    )

    log_success(f"AI 总结完成: {len(sections)} 个章节, {len(key_points)} 个要点, 分类: {result.category}")

    return result
