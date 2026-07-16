# tiktok_tools - 抖音视频 → 结构化知识文档

把抖音技术类视频自动转成可直接复习备考的结构化 Markdown 笔记。

```
抖音链接 → yt-dlp下载/浏览器捕获 → 音频提取 → Whisper转文字 → DeepSeek总结 → 知识文档
```

## ✨ 功能

- **一键处理**：粘贴抖音分享文案或链接，全流程自动完成
- **智能下载**：yt-dlp 下载 + Cookie 自动转换；下载受限时自动降级为 Playwright 浏览器捕获
- **语音转文字**：faster-whisper medium 模型，中英自动检测，模型缓存到 D 盘
- **结构化总结**：DeepSeek API 生成章节化笔记——问题背景、核心原因、解决方案、面试模板
- **面试备考模式**：面试类视频自动生成可直接使用的回答模板
- **断点续跑**：中断后自动从断点继续
- **Cookie 自动转换**：浏览器导出的 cookie 字符串自动转为 yt-dlp 可读的 Netscape 格式

## 前置要求

| 依赖 | 说明 |
|------|------|
| Python 3.10+ | `py -3` |
| ffmpeg | `winget install ffmpeg` |
| DeepSeek API Key | [platform.deepseek.com](https://platform.deepseek.com/) |

## 快速开始

```powershell
# 1. 安装
cd D:\agent_tools\tiktok_tools
py -3 -m pip install -e .

# 2. 配置（初次使用）
py -3 -m tiktok_tools.main config init
# 填入 DeepSeek API Key，其他回车用默认值

# 3. 使用
py -3 -m tiktok_tools.main process "1.76 复制打开抖音，看看【作者】xxx https://v.douyin.com/xxxxx/"
```

## 使用方式

### 主命令：process

```powershell
# 直接粘贴抖音分享文案（工具自动提取链接）
py -3 -m tiktok_tools.main process "粘贴整段分享文案" -t "python,ai"

# 只用链接
py -3 -m tiktok_tools.main process https://v.douyin.com/xxxxx/ -t "go,并发"

# 需要登录的视频（先导出 cookies.txt 放到项目目录）
py -3 -m tiktok_tools.main process https://v.douyin.com/xxxxx/ \
  --cookies D:/agent_tools/tiktok_tools/cookies.txt

# 下载受限的视频（自动降级为 Playwright 浏览器捕获）
py -3 -m tiktok_tools.main process https://v.douyin.com/xxxxx/ -t "ai"

# 本地视频（手动下载/录屏的）
py -3 -m tiktok_tools.main process --local-video ./my_video.mp4 -t "面试" --title "某面试题"
```

### 完整参数

```
Usage: py -3 -m tiktok_tools.main process [OPTIONS] [URL]

Options:
  -t, --tags TEXT          逗号分隔的标签
  --category TEXT          覆盖 AI 推断的分类
  --cookies FILE           Cookie 文件（浏览器导出的即可，自动转换格式）
  --local-video FILE       本地视频文件（跳过下载）
  --title TEXT             自定义标题（配合 --local-video）
  --model-size TEXT        Whisper 模型 (tiny/base/small/medium/large-v3)
  --no-resume              忽略断点，从头开始
  --keep-video / --keep-audio  保留临时文件
  --output-dir DIRECTORY   覆盖知识库输出目录
```

### 子命令

```powershell
# 只下载视频
py -3 -m tiktok_tools.main download https://v.douyin.com/xxxxx/ -o ./downloads

# 只转文字
py -3 -m tiktok_tools.main transcribe video.mp4 --language zh

# 只总结
py -3 -m tiktok_tools.main summarize transcript.txt --title "某视频" -t "ai"

# 配置管理
py -3 -m tiktok_tools.main config show    # 查看配置
py -3 -m tiktok_tools.main config init    # 创建配置
```

## 知识文档格式

生成的 Markdown 文件按章节结构化组织：

```markdown
---
title: "Agent Skill 过多导致命中率下降的优化策略"
category: "AI机器学习"
tags: ["Agent", "Skill路由", "大模型面试"]
---

## 内容总结
### 问题背景
### 命中率下降的四个原因
### 优化方案一：优化 Skill 描述
### 优化方案二：建立 Skill Tree
### 优化方案三：补充副样本
### 优化方案四：先召回再重排
### 关键概念：渐进披露

## 核心知识点
- **路由复杂度是根本原因**
  Skill 增多后模型变成从几十个候选里选，搜索空间指数级扩大...

## 面试回答模板
当 Agent 的 Skill 过多导致命中率下降时，核心问题是路由复杂度上升...

## 延伸学习
## 原始转录（可折叠）
```

文件保存到 `D:/knowledge_base/{分类}/{日期}/{标题}.md`。

## Cookie 配置

把浏览器导出的 cookie 字符串保存到 `D:/agent_tools/tiktok_tools/cookies.txt` 即可，工具会自动检测并转为 Netscape 格式。

导出方法：浏览器装 "Get cookies.txt LOCALLY" 扩展 → 登录 douyin.com → 点击扩展 → Export → 保存。

## 下载策略

工具内置三级下载策略，自动降级：

1. **yt-dlp 直下**（优先）— Cookie 自动检测和转换
2. **网络拦截**（降级）— Playwright 拦截页面视频流直接下载
3. **浏览器录屏**（兜底）— 模拟浏览器播放，录制视口画面

## 目录结构

```
tiktok_tools/
├── src/tiktok_tools/
│   ├── main.py          # CLI 入口
│   ├── pipeline.py      # 流程编排 + 断点续跑
│   ├── downloader.py    # yt-dlp 下载 + Cookie 转换
│   ├── browser_capture.py # Playwright 浏览器捕获
│   ├── transcriber.py   # ffmpeg + faster-whisper
│   ├── summarizer.py    # DeepSeek 结构化总结
│   ├── exporter.py      # Markdown 文档生成
│   ├── models.py        # 数据模型
│   ├── config.py        # 配置管理
│   └── utils.py         # 工具函数
├── templates/knowledge_doc.j2  # 文档模板
├── config.example.yaml  # 配置示例
└── pyproject.toml       # 项目配置
```

## 常见问题

**Q: 提示 "Fresh cookies are needed"？**
A: 工具已自动检测并转换 cookie 格式。确保 cookies.txt 放在项目目录，且是从已登录 douyin.com 的浏览器导出的。

**Q: 下载失败？**
A: 工具会自动降级到 Playwright 浏览器捕获。确保 `playwright install chromium` 已执行。

**Q: Whisper 模型下载慢/失败？**
A: 已配置 HuggingFace 镜像 `hf-mirror.com`。模型缓存到 `D:/agent_tools/tiktok_tools/cache/whisper`。

**Q: 生成的文档内容不够详细？**
A: 如果视频本身信息量少（如 30 秒的营销视频），总结自然会偏短。技术类长视频（3 分钟以上）效果好很多。

## 许可

MIT
