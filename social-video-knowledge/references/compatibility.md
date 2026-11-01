# 宿主调用与 Windows 环境

## DeepSeek Harness

这里指 deepseek-ai/deepseek-harness 智能体运行框架，不是通过脚本另接 DeepSeek 模型服务。

将 ZIP 解压，把完整 `social-video-knowledge` 文件夹放到当前项目下：

```text
<项目>/.dsh/skills/social-video-knowledge/SKILL.md
```

也可使用该项目的 `.agents/skills/social-video-knowledge/`。不要重复放在两处；框架只扫描技能目录下一层，不能在 `social-video-knowledge` 外再多套一个包装目录。

启用该 Harness 的技能注册、文件发现和技能工具组件后，在对话输入：

```text
/social-video-knowledge 请读取这个视频，并整理到我指定的知识库。
```

其内部技能工具调用为 `{"name":"social-video-knowledge"}`。若当前部署没有启用技能组件或未发现技能，不宣称已安装；可明确要求智能体读取解压后 `SKILL.md` 的绝对路径，再按其中命令执行。不要把 ZIP 上传当成已自动注册技能。

官方依据：[文件系统发现规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/skill/skill-filesystem/README.md)、[技能工具与斜杠调用](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/skill/tool-skill/README.md)。

## WorkBuddy

在“专家·技能·连接器 → 技能 → 添加技能 → 上传技能”选择此 ZIP，启用后在对话点名“使用 social-video-knowledge（社交视频知识库）”。界面有变时按客户端实际技能导入入口操作，不猜测其本机安装目录。

官方依据：[WorkBuddy 上传技能](https://www.codebuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market)。

## 其他智能体

支持技能发现的宿主：将完整文件夹放入其实际支持的技能目录。不支持发现机制但能读文件和执行命令的宿主，可这样明确调用：

> 请读取“解压后的绝对路径/social-video-knowledge/SKILL.md”，以其所在目录为技能根目录执行本次视频整理。用你当前的模型分析，调用包内脚本保存结果；知识库位置由我指定。

宿主必须能访问同一个持久化文件系统并执行 Python。登录需要可交互的本机浏览器；云沙箱无法弹出本机扫码窗口时，说明执行位置限制，不能向聊天索要 Cookie。导入技能不等于依赖安装、登录或定时已完成。

## Windows 依赖

Python 3.10+，媒体依赖推荐 Python 3.11/3.12。解压后双击 `一键安装(Windows).bat`，或在技能目录执行：

```powershell
py -3 -B scripts/setup_env.py --media --douyin
& ".\.venv\Scripts\python.exe" -B ".\scripts\runner.py" doctor
```

没有 `py` 时使用实际 Python 路径。安装器在技能目录建独立 `.venv`，不改全局 Python。只整理文字/字幕可直接运行源码；需要独立核心环境时用 `py -3 -B scripts/setup_env.py --core-only`。

优先使用已有 Edge/Chrome；没有时才运行 `py -3 -B scripts/setup_env.py --douyin --browser` 下载专用浏览器。首次音视频转写会下载本地模型到知识库 `private/models`，不能当成已包含在 ZIP 中；离线或不便下载时先用已有字幕。安装失败须报告实际错误。

本包不自动注册到各宿主，不修改宿主模型配置。全部脚本应从实际技能目录解析，以绝对路径运行。第三方媒体依赖详见 [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 和 [yt-dlp](https://github.com/yt-dlp/yt-dlp)。
