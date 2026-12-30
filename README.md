# Canvas-KB

Canvas-KB 是在自己电脑上运行的 Apple 风格学习工作台，自动同步 Canvas 课件、读取本地 EchoVideo 字幕，在后台生成 3 分钟课前预习、双语课后复习、「老师讲了啥」、全课录播增量汇总和作业 / 测验解析 Word。数据库、原件和文档保存在本机，不上传到开发者服务器。

**选云端 AI 时，整理所需的课件、字幕或作业文字会发给你选择的服务商，可能收费。** 只使用学校允许处理的资料。想把 AI 处理也留在电脑里，可以用本机 Ollama。没有账号也能跳过配置，先手动放入资料。

## 最省事装法 · 把下面这段话直接丢给 Windows 上的 Codex / AI 助手

请用能在你电脑上执行命令的助手。先把示例网址换成你正在看的仓库首页地址，**以实际仓库地址为准**。已有本地源码时，直接告诉助手文件夹位置。

```text
请在我的 Windows 电脑上安装 Canvas-KB。示例来源 https://github.com/Abeldsddj/canvas-kb-app，以我提供的实际仓库地址或本地源码为准。先只读查看该版本的 docs/for-ai-codex.md，再按手册用普通用户权限执行。检查 uv 和 Python，项目要求 Python 3.12+，只有 3.11 也请让 uv 自行管理 3.12。把可信源码下载解压或克隆到 %USERPROFILE%\CanvasKB-App，已有内容先核对，不覆盖。运行 uv sync --frozen，前端已在 src/canvas_kb/static/，不要安装 Node.js 或编译前端。创建桌面 Canvas-KB.lnk，运行 uv run --frozen canvas-kb --port 8765，核验 http://127.0.0.1:8765/api/health 并告诉我实际打开的本机地址。再一步一步用文字引导我自己在网页里连接学校 Canvas、选择 AI 和课程、按需设置桌面 EchoTranscripts 并生成第一份 Word。不要看我的屏幕或剪贴板，不得索取、读取、记录或转发密码、Token、Key、字幕或个人文件。不要修改全局 Python、注册表或系统设置，不要替我发起付费生成。最后说明如何再次启动、退出和找到文档。
```

[给 AI 的执行手册](docs/for-ai-codex.md) · [给学生的 Windows 逐屏指南](docs/windows-guide.md) · [接口说明](docs/openapi.json)

## Windows 手动安装

只需一个 **uv**。它会准备项目所需的 Python 和依赖，不用自己装 Python、改环境变量或安装 Node.js。网页已打包在 `src/canvas_kb/static/`。看网页无需 Office，双击 Word 文件时需要能打开 `.docx` 的软件，如 Word 或 WPS。

### 1. 装 uv

按一下 Windows 徽标键，输入 **PowerShell**，普通方式打开「Windows PowerShell」。复制下面这行，粘贴后按回车。它会下载并运行 [Astral 官方安装脚本](https://docs.astral.sh/uv/getting-started/installation/)，只在确认网址可信时执行。已有 uv 可跳过安装。

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

关掉这个窗口，重新打开 PowerShell，输入 `uv --version`。看到版本号就好了。学校电脑限制运行脚本时，请联系管理员。

### 2. 下载程序，选一种方式

- **没装 Git**。在仓库首页点绿色 **Code → Download ZIP**。下载后右键压缩包 → **全部解压**。打开解压出的文件夹，找到直接装着 `pyproject.toml`、`uv.lock`、`scripts` 的那一层，把这一层文件夹改名为 `CanvasKB-App`。按 `Win + R`，输入 `%USERPROFILE%`，回车，把文件夹移到这里。目标已存在时不要覆盖。
- **有 Git**。把下方示例替换为实际仓库地址，复制到 PowerShell 执行。

```powershell
git clone https://github.com/Abeldsddj/canvas-kb-app.git "$env:USERPROFILE\CanvasKB-App"
```

### 3. 启动

打开 `%USERPROFILE%\CanvasKB-App\scripts`，双击 **启动.bat**。它会回到项目根目录运行 uv，找不到 uv 时会尝试从 Astral 安装。以后也双击它，或右键 →「显示更多选项」→「发送到」→「桌面快捷方式」。不要把脚本本身移到桌面。

喜欢命令行也可以逐行执行下面的命令。两种启动方式任选一种。

```powershell
Set-Location -LiteralPath "$env:USERPROFILE\CanvasKB-App"
uv sync --frozen
uv run --frozen canvas-kb
```

第一次联网下载需要一些时间。等浏览器自动打开 [本机工作台](http://127.0.0.1:8765/)，保留启动窗口。没有自动打开就复制窗口里打印的实际地址。用完点「设置 → 退出应用 → 退出」，或在启动窗口按 `Ctrl + C`。只关标签页会继续运行。

## 首次配置和日常使用

### 第 1 步 · 连接 Canvas

1. 自己登录学校 Canvas。复制浏览器地址开头的 `https://` 和学校域名，例如 [ANU Canvas](https://canvas.anu.edu.au)，去掉后面的课程路径、问号和参数。
2. 在 Canvas 左侧点 **Account → Settings → Approved Integrations → + New Access Token**（账户 → 设置 → 批准的集成 → 新建访问令牌）。用途填 `Canvas-KB`，记下到期日，点 **Generate Token**，当场复制。没有这个按钮就先跳过，不要用学校密码代替。
3. 回到本机「连接 Canvas」，自己填学校网址、访问令牌和到期日，点「保存并测试」。以后在「设置 → Canvas 连接」修改。
4. **ANU 令牌更新**。如果签发页显示 90 天，就按那个到期日提前重新生成，粘贴新令牌、更新日期、测试成功后撤销旧令牌。已过期也走同样流程。不要固定按 90 天推算，[Canvas 官方说明](https://community.instructure.com/en/en/kb/articles/662901-unknown)列出的学生期限为 30 天、教师为 90 天，以自己账户显示为准。

### 第 2 步 · 选 AI 和本学期课程

在「选一家 AI」或「设置 → AI 服务」选服务商。**想先控制费用**，在引导页点「先跳过」，进设置关闭「同步后自动生成学习文档」，再填 Key，先试一门课的一周。

| 选择 | 怎么填 |
| --- | --- |
| DeepSeek，推荐先试低成本的 Flash | 登录 [DeepSeek 平台](https://platform.deepseek.com/api_keys) 创建 API Key，自己粘贴。展开「高级参数 → 模型」，若看到旧预设 `deepseek-chat`，改为 [官方当前模型](https://api-docs.deepseek.com/)（例如 `deepseek-flash`）。 |
| Google Gemini | 在 [Google AI Studio](https://aistudio.google.com/apikey) 创建 Key，选择「Google Gemini」并粘贴。在高级参数里按[模型列表](https://ai.google.dev/gemini-api/docs/models)选自己有权限的文本模型，填模型 ID。 |
| 本机 Ollama | 先启动 [Ollama](https://ollama.com/download/windows)，下载本地模型，例如运行 `ollama pull qwen2.5:7b`。选「本机 Ollama」，地址 `http://127.0.0.1:11434/v1`，模型名与 `ollama list` 一致，无需 Key。 |

点「保存并测试」。连接成功只说明能取到模型列表。实际生成还取决于模型名、账户额度和材料长度。费用以服务商为准。

首页若出现「这学期上哪几门课？」，勾选需要的课，点「同步这 N 门」。以后在「设置 → 这学期的课」调整。配置好 Canvas 后，启动时会同步，平时也可点右上角「同步」。

「同步后自动生成学习文档」默认开启。全新课程首次批量导入多周材料时，周文档只自动整理**每门课最新的 1 个可用周**，有足够材料的大作业和考试另行处理，小测按需点开。后续按新增或变化的材料更新。这个保护不限制总费用，作业数量、手动「补齐」、首次全课汇总都可能带来多次调用。

### 第 3 步 · 接入 EchoVideo 字幕（可选）

[EchoVideo 字幕扩展](https://github.com/Abeldsddj/echo-transcript-ext) 独立安装。按扩展说明下载字幕，桌面 `EchoTranscripts` 目录联接和浏览器下载目录里的同名文件夹指向同一批文件。

在资源管理器打开这个文件夹，按 `Alt + D`、`Ctrl + C` 复制完整路径。到「设置 → 本地文件位置 → 录音字幕从这里读」，粘贴 →「保存」→「立即扫描」。默认读取系统下载目录下的 `EchoTranscripts`。选含有各课程子文件夹的根目录。没匹配上的字幕可在这里选择课程。

进入课程 →「全课录播汇总」→ 首次点「生成汇总」。之后在自动生成开启时，新字幕或变动会触发增量更新，也可以点「更新汇总」。不用 Echo360 的同学直接在对应周点「⋯ → 添加课件或字幕」，选择获准使用的 `.vtt` 即可。

### 第 4 步 · 平时怎么看

- **首页**看彩色课程卡和「快截止了」。点课程进入「本周学习」，依次看「课件与预习」「课后复习」「老师讲了啥」。左上角点「第 N 周」切旧周，点「回到本周」返回。
- **课前**看原始课件和 3 分钟预习。**课后**看双语复习。有字幕后再看老师强调了什么。「全课录播汇总」从第 1 周读到期末复习主线。
- **作业与测验**里点卡片，已有解析就直接打开本地 Word。没有时按提示生成或添加说明文件。小测可看备考范围，不会替你进入测验或提交答案。日期和要求请以学校原文为准。
- **直接翻文件夹**。按 `Win + R` 输入 `%USERPROFILE%\Canvas-KB`，或在课程里点「⋯ → 打开课程文件夹」。默认结构如下，文件夹随内容产生。

```text
Canvas-KB/
└─ <课程号>/
   ├─ 01_原始课件/       W01、W02、未归类…
   ├─ 02_课前预习/       按周保存的 Word
   ├─ 03_课后复习/       双语复习 Word
   ├─ 04_老师上课讲什么/  每周课堂内容和 00_ 开头的全课汇总
   └─ 05_作业解析/       解析 Word 和「附件」文件夹
```

## 常见问题

**打不开 8765？** 查看启动窗口。若已有实例，程序会复用。端口被其他程序占用时通常会顺延，也可在退出后运行 `uv run --frozen canvas-kb --port 8877`。访问窗口显示的地址加 `/api/health`，应返回 `status` 为 `ok`。不要结束陌生进程。

**令牌过期或课程为空？** 按第 1 步重新发令牌，确认学校根域名、到期日和课程开关，再点「同步」。学校不允许生成令牌时，可在首页「手动新建一门课」，拖入 PDF、PPTX 和字幕。

**如何更新？** 等任务结束、退出应用、先备份。Git 安装的用户在程序目录依次执行下列命令。Windows PowerShell 5.1 不支持 `&&`，上一条成功再执行下一条。ZIP 用户请在新目录完整解压新版，重新创建快捷方式，不要复制旧 `.venv`。需要有新版下载权限。

```powershell
Set-Location -LiteralPath "$env:USERPROFILE\CanvasKB-App"
git pull --ff-only
uv sync --frozen
```

**如何备份和保护隐私？** 退出应用后备份输出文件夹、原始字幕和 `%LOCALAPPDATA%\canvas-kb\canvas-kb` 下的 `canvas-kb.sqlite3`、同名附属文件、`uploads` 和 `cache`。数据库和缓存也含课程内容。**同目录的 `secrets.json` 明文保存令牌和 Key**，备份时排除它，在新电脑重新填写。使用私有、加密的存储，别把程序数据放进公开仓库或共享云盘，不要把本机端口转发到公网。详见[备份与排错](docs/windows-guide.md#backup)。

## 其他平台与开发

macOS 可在项目根目录执行 `bash scripts/install.sh`，之后双击生成的 `Canvas-KB.command`。也可直接用 `uv run --frozen canvas-kb`。项目要求 Python ≥ 3.12，当前锁定使用 3.12 系列。应用数据、配置和输出默认目录分别可用 `CANVAS_KB_DATA_DIR`、`CANVAS_KB_CONFIG_DIR`、`CANVAS_KB_OUTPUT_DIR` 覆盖。

开发者可运行 `uv run --frozen pytest -q`、`uv run --frozen ruff check`，用 `uv run --frozen python scripts/export_openapi.py` 更新[接口快照](docs/openapi.json)。仅修改前端源码的维护者需要执行 `scripts/build_web.sh`、在 `web/` 运行 `npm test` 并提交新的静态包。

[MIT License](LICENSE) · Copyright (c) 2026 Abeldsddj
