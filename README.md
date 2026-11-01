# 社交视频知识库 Skill

面向 **DeepSeek Harness、WorkBuddy 及其他具备文件和命令工具的智能体**，把用户授权的社交视频链接、本地音视频或字幕整理成中文知识笔记、可重建索引和日报。

当前版本：**1.1.0**。这是 Windows 技能包，不是独立聊天程序。分析由宿主智能体当前使用的模型完成，不需要额外配置 DeepSeek 模型 API。

## 下载与目录

- [下载 Windows Skill ZIP](dist/social-video-knowledge-v1.1.0-windows.zip)
- [技能入口](social-video-knowledge/SKILL.md)
- [开始使用](social-video-knowledge/开始使用.md)
- [MVP 索引方案](social-video-knowledge/references/mvp-indexing.md)
- [验证范围](social-video-knowledge/验证说明.md)
- [隐私与安全说明](SECURITY.md)

仓库保留完整的 `social-video-knowledge/` 技能文件夹，其中 `scripts/` 为执行脚本，`templates/` 为实际生成模板，`references/` 为按需阅读的规则，`wheels/` 为核心离线安装包。`dist/` 的 ZIP 是可直接转交的干净包，不含使用后的运行环境或私人知识库。

## 怎样调用

### DeepSeek Harness

把完整技能文件夹放到项目 `.dsh/skills/social-video-knowledge/`（或该部署实际支持的技能目录），确保技能注册、文件发现和技能工具组件已启用，然后输入：

```text
/social-video-knowledge 使用你当前的模型，把我提供的字幕整理成知识笔记和日报。知识库位置由我指定，不另接模型服务，不自动开启定时任务。
```

不要只复制 `SKILL.md`；它还需要同目录下的脚本、模板和参考说明。具体目录及部署要求见[宿主兼容说明](social-video-knowledge/references/compatibility.md)。

### WorkBuddy

在“专家·技能·连接器 → 技能 → 添加技能 → 上传技能”导入上方 ZIP，启用后对智能体说“使用 social-video-knowledge 技能”。导入技能并不等于依赖安装、登录或定时任务已完成。

### 其他智能体

让智能体读取解压后 `social-video-knowledge/SKILL.md` 的绝对路径，再按入口执行。宿主需要能访问同一持久化文件系统并执行 Python；仅聊天、无法操作文件的界面不能直接运行此包。

## 运行条件与最小验收

文本/字幕流程需要 Python 3.10+，核心只用标准库。媒体功能还需要按需安装 yt-dlp、faster-whisper、Playwright；推荐媒体环境使用 Python 3.11/3.12。浏览器和语音模型不包含在 ZIP 内，首次使用可能需要网络下载。

先给智能体一条字幕，跑通 `init → ingest → pending/show → 生成卡片 JSON → commit → report`。再使用 `search` 检索；接管已有知识库先运行只读 `reindex`，核对变更与冲突，经确认后才 `reindex --apply`。不覆盖个人笔记或反馈。

需要独立环境时，可以在解压后的技能目录运行：

```powershell
# 只安装包内核心，不下载媒体依赖
py -3 -B scripts/setup_env.py --core-only
# 确实需要视频与抖音功能时再运行
py -3 -B scripts/setup_env.py --media --douyin
```

## 已实现的 MVP

| 功能 | 范围 |
| --- | --- |
| 笔记模板 | 收藏完整版、喜欢轻量版、日报；作者描述与转写分开，个人反馈留白 |
| 稳定身份去重 | 抖音视频 ID、规范化链接或本地内容摘要对应笔记路径 |
| 组合检索 | 关键词、标签、来源、整理状态、核验状态 |
| 可重建索引 | 变更预览、冲突检查、备份，保留旧笔记正文 |
| 导航与日报 | 知识索引、历史日报索引、按实际完成日期及来源生成日报 |

从 1.0.0 升级时，已保存的 Markdown 保持原位；尚未提交的旧卡片 JSON 需按新版字段重新生成。新版删除可选模型 API 分支，补齐 Harness 调用说明、独立 Markdown 模板和索引模块；并未宣称提升了抖音接口的稳定性。

## 能力边界

- 本人抖音收藏采集为实验性功能，未做真实账号验收；其他平台下载取决于 yt-dlp 的支持与访问权限。
- 喜欢来源的材料可以生成轻量笔记，但没有自动抓取抖音喜欢列表；不支持其他平台私人收藏的统一全量同步。
- 没有 OCR、视频画面理解、向量语义检索、自动关联图谱或 Web UI。
- 不自动创建定时任务；没有 Mac 安装入口。
- 28 项离线回归、独立正向复测、Windows 换目录核心安装与文本闭环已通过。尚未在真实 DeepSeek Harness、WorkBuddy 客户端完成导入验证；不能保证任意部署自动兼容。

## 安全与分享

本仓库用于保存技能源码、正式模板和干净分发 ZIP，不用于同步实际收藏、字幕、浏览器登录状态或模型缓存。不要将使用后的技能目录或知识库直接重新打包上传。

不另接模型 API 不等于宿主完全离线：智能体读取材料时，可能将其发送到宿主自身模型服务。敏感内容须先确认宿主的数据处理方式。详细排除项和发布检查见 [SECURITY.md](SECURITY.md)。
