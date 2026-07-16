# tiktok_tools - 抖音视频 → 知识文档 个人 Agent 工具

自动下载抖音视频、Whisper 语音转文字、DeepSeek AI 总结、生成结构化 Markdown 知识文档。

## ✨ 功能

- 🔗 **一键处理**：丢入抖音链接，自动完成全流程
- 🎙️ **语音转文字**：基于 faster-whisper，支持中英文，自动语言检测
- 🤖 **AI 智能总结**：DeepSeek API 生成结构化知识总结（要点 + 可执行洞察）
- 📝 **Markdown 知识文档**：带 YAML frontmatter，可直接导入 Obsidian/Notion
- ⏸️ **断点续跑**：中断后自动从断点继续，不浪费已完成步骤
- 🏷️ **智能分类**：AI 自动推断分类和标签

## 📋 前置要求

| 依赖 | 说明 | 安装方式 |
|------|------|----------|
| Python 3.10+ | 运行环境 | `winget install python` |
| ffmpeg | 音频提取 | `winget install ffmpeg` 或 [ffmpeg.org](https://ffmpeg.org/download.html) |
| DeepSeek API Key | AI 总结 | [platform.deepseek.com](https://platform.deepseek.com/) |

## 🚀 快速开始

### 1. 安装

```bash
cd tiktok_tools
py -3 -m pip install -e .
```

### 2. 配置

```bash
# 交互式创建配置
douyin config init

# 或手动复制
cp config.example.yaml config.yaml
# 编辑 config.yaml，填入你的 DeepSeek API Key 和知识库路径
```

配置中 `deepseek.api_key` 支持环境变量 `${DEEPSEEK_API_KEY}`，也可直接填写 `"sk-xxxx"`。

### 3. 使用

```bash
# 完整流程：下载 → 转录 → 总结 → 导出
douyin process https://v.douyin.com/xxxxx/

# 带标签
douyin process https://v.douyin.com/xxxxx/ -t "python,ai,后端"

# 指定分类
douyin process https://v.douyin.com/xxxxx/ --category "编程开发"

# 使用更大的 Whisper 模型（更准确，但更慢）
douyin process https://v.douyin.com/xxxxx/ --model-size large-v3

# 保留下载的视频和音频
douyin process https://v.douyin.com/xxxxx/ --keep-video --keep-audio

# 从头开始（忽略已保存进度）
douyin process https://v.douyin.com/xxxxx/ --no-resume
```

## 📖 命令参考

### `douyin process` —— 完整流程（主命令）

```
Usage: douyin process [OPTIONS] URL

  完整流程：下载 → 转录 → AI总结 → 导出知识文档

Options:
  -t, --tags TEXT          逗号分隔的标签
  --category TEXT          覆盖 AI 推断的分类
  --model-size TEXT        Whisper 模型大小 (tiny/base/small/medium/large-v3)
  --no-resume              忽略已保存的进度
  --keep-video / --keep-audio  保留临时文件
  --output-dir PATH        覆盖知识库输出目录
```

### `douyin download` —— 单独下载

```bash
douyin download https://v.douyin.com/xxxxx/ -o ./my_videos
douyin download https://v.douyin.com/xxxxx/ --cookies ./cookies.txt  # 需要登录的视频
```

### `douyin transcribe` —— 单独转录

```bash
douyin transcribe video.mp4
douyin transcribe audio.wav --model-size large-v3 --device cuda --language zh
```

### `douyin summarize` —— 单独总结

```bash
douyin summarize transcript.txt --title "某个视频" --author "@作者" -t "ai,python"
```

### `douyin config` —— 配置管理

```bash
douyin config show              # 查看当前配置（API Key 隐藏）
douyin config show --reveal     # 显示完整配置
douyin config init              # 交互式创建配置文件
douyin config path              # 显示配置文件路径
```

## 📂 知识文档格式

生成的 Markdown 文件包含：

```markdown
---
title: "视频标题"
source: "https://v.douyin.com/xxxxx/"
author: "作者名"
date_processed: "2026-07-16 22:00:00"
category: "编程开发"
tags: ["python", "ai", "后端"]
---

# 视频标题

> 来源链接、作者、时长等元信息

## 📝 内容总结
AI 生成的 2-3 段内容总结

## 🔑 关键要点
- 5-10 条关键要点

## 💡 可执行洞察
- 2-5 条可执行的建议

## 📜 完整转录
<details> 可折叠的完整转录文本 </details>
```

文件按 `{知识库路径}/{分类}/{日期}/{标题}.md` 组织，可直接导入 Obsidian、Notion 等笔记工具。

## 🔧 断点续跑

流程中断（网络问题、手动 Ctrl+C 等）后，重新运行相同命令会自动从断点继续：

```
$ douyin process https://v.douyin.com/xxxxx/
📌 发现已保存的进度 (步骤: transcribed)，将从断点继续...
✓ 跳过下载 (已完成): 某个视频标题
✓ 跳过转录 (已完成): 1234 字符
  ... 继续 AI 总结 ...
```

工作目录下的 `work/{video_id}/state.json` 保存了流水线状态。

## 🍪 Cookie 配置（需要登录的视频）

部分抖音视频需要登录才能访问。解决方法：

1. 安装浏览器扩展 "Get cookies.txt LOCALLY"（Chrome/Firefox）
2. 登录 [douyin.com](https://www.douyin.com/)
3. 点击扩展图标 → Export → 保存为 `cookies.txt`
4. 放到 `~/.config/tiktok_tools/cookies.txt` 或项目目录

## 🎛️ Whisper 模型选择

| 模型 | 大小 | 内存需求 | 中文效果 | 速度 |
|------|------|----------|----------|------|
| tiny | ~75MB | ~1GB | 一般 | 极快 |
| base | ~145MB | ~1GB | 尚可 | 快 |
| small | ~488MB | ~2GB | 较好 | 中等 |
| **medium** ⭐ | ~1.5GB | ~5GB | 好 | 中等 |
| large-v3 | ~3GB | ~10GB | 最好 | 慢 |

首次使用会自动下载模型到 `~/.cache/huggingface/hub/`。

## ⚙️ 配置参考

完整配置项见 [config.example.yaml](config.example.yaml)。

关键配置说明：

- `whisper.model_size`: 推荐 `medium`（平衡速度与准确度）
- `deepseek.model`: `deepseek-chat`（性价比高）或 `deepseek-reasoner`（深度推理）
- `knowledge_base.path`: 设置为你常用的笔记目录（Obsidian vault 路径等）
- `pipeline.transcript_max_chars`: 发送给 LLM 的最大字符数，超长文本会自动智能截断

## 🐛 常见问题

**Q: 提示 "Unsupported URL"？**
A: 确认链接格式正确。支持 `v.douyin.com/xxxxx/` 和 `www.douyin.com/video/xxxxx` 格式。

**Q: 下载很慢/失败？**
A: 抖音可能限速或需要登录。尝试配置 Cookie（见上文），或使用代理。

**Q: 转录文本不准确？**
A: 尝试更大的模型（`--model-size large-v3`），或确认视频音频清晰。

**Q: DeepSeek API 调用失败？**
A: 检查 API Key 是否正确，账户是否有余额，网络是否能访问 `api.deepseek.com`。

## 📄 许可

MIT License
