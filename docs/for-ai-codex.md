# 给 Windows 上的 Codex / AI 助手

目标是让用户用普通账户双击桌面图标，打开本机 Canvas-KB。按顺序在**同一个 Windows PowerShell 5.1 或 PowerShell 7 窗口**执行。先只读查看用户指定版本的本文件、[README](../README.md)、`pyproject.toml`、`.python-version` 和启动入口，确认来源和版本。远程仓库先在网页上读文件，本地 ZIP 可先用压缩包查看器只读打开。

## 不可越过的边界

- 前端已在 `src/canvas_kb/static/`。**严禁要求用户安装 Node.js、npm 或重新编译前端**。缺文件就重新取得完整发布包。
- **绝不索要、读取、打印、保存、转发**学校密码、Canvas API Token、AI API Key、Cookie、课程内容、字幕或个人文件。不得查看剪贴板、录屏、截取配置页、展开日志、导出环境变量或访问 `secrets.json`、数据库和课程 API。只核验程序文件、启动端口和健康状态。用户在本机网页自己输入，输入前停止任何屏幕观察。
- 不使用管理员权限，不编辑注册表、系统 PATH、全局 Python、浏览器配置、防火墙或永久执行策略。不把应用装到 `%TEMP%`、下载缓存或共享目录。不运行未知镜像中的脚本，不将本机服务公开到网络。
- 不覆盖已有项目、快捷方式或用户数据。不自动更新旧安装。若用户已经配置了服务，告知启动会自动同步并可能发生 AI 费用，确认本次启动符合其意愿。不要代点同步、补齐、生成或付费按钮。
- 下面的安装代码只用于可信的新安装。每段检查通过再执行下一段。命令报错时停下该步骤，按文末排查。不得转发带有用户名、路径、凭据或课程信息的原始输出。

## 1. 检查环境与 uv

先检查系统，再按需安装。项目最低 Python **3.12**，`.python-version` 指向 3.12。即使已经有 3.11，也交给 uv 选择和下载项目解释器。不要运行会弹出 Microsoft Store 的系统 `python` 别名。

```powershell
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw '请切换到 Windows PowerShell' }
$App = Join-Path $env:USERPROFILE 'CanvasKB-App'
$Desktop = [Environment]::GetFolderPath('DesktopDirectory')
if (-not $Desktop) { throw '找不到桌面，不要猜测位置' }
$env:UV_PYTHON_NO_REGISTRY = '1'
$env:UV_NO_MODIFY_PATH = '1'
$Bin = Join-Path $env:USERPROFILE '.local\bin'
$Uv = (Get-Command uv.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $Uv) {
    $Uv = Join-Path $Bin 'uv.exe'
    if (-not (Test-Path -LiteralPath $Uv -PathType Leaf)) {
        $env:UV_UNMANAGED_INSTALL = $Bin
        try {
            powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
            if ($LASTEXITCODE -ne 0) { throw 'uv 安装失败' }
        } finally {
            Remove-Item Env:UV_UNMANAGED_INSTALL -ErrorAction SilentlyContinue
        }
    }
}
if (-not (Test-Path -LiteralPath $Uv -PathType Leaf)) { throw '找不到 uv.exe' }
& $Uv --version
if ($LASTEXITCODE -ne 0) { throw 'uv 不可用' }
$Python312 = & $Uv python list 3.12 --only-installed --no-python-downloads
if ($LASTEXITCODE -ne 0) { throw 'uv 无法检查 Python' }
if (-not $Python312) { Write-Host 'uv 将在同步时准备 Python 3.12' }
```

只有缺 uv 时才通过 [Astral 官方脚本](https://docs.astral.sh/uv/getting-started/installation/)安装。[独立安装选项](https://docs.astral.sh/uv/reference/installer/)避免写入用户配置和 PATH，此方式下请保留 `uv.exe` 原位置。[UV_PYTHON_NO_REGISTRY](https://docs.astral.sh/uv/reference/environment/#uv_python_no_registry) 只在当前进程和子进程中生效。若受学校策略限制，请停止并告诉用户限制所在。

## 2. 获取程序

`https://github.com/Abeldsddj/canvas-kb-app` 是示例，**以实际仓库地址为准**。核对所有者及默认分支与刚才只读检查的版本一致。已有 `%USERPROFILE%\CanvasKB-App` 时，跳过下载，只有确认它就是用户指定的可信安装且无人正在使用时，才继续第 3 步。遇到其他同名项或未完成的下载，保留原状。

### 有 Git 或可从公开仓库下载 ZIP

确认第一行后执行。未安装 Git 时，使用 GitHub 默认分支的源码包，先解压到用户目录下新建的独立目录，再把单一源码根目录移到目标位置。下载失败、仓库转私有时，请改用用户指定的本地发布包，不要索要 GitHub 凭据。

```powershell
$Repo = 'https://github.com/Abeldsddj/canvas-kb-app'
if ($Repo -notmatch '^https://github\.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+$') { throw '请使用仓库首页地址' }
if (Test-Path -LiteralPath $App) { throw '目标已存在，跳过下载并核实' }
if (Get-Command git.exe -CommandType Application -ErrorAction SilentlyContinue) {
    git.exe clone --depth 1 --single-branch "$Repo.git" "$App"
    if ($LASTEXITCODE -ne 0) { throw '克隆失败，保留已有文件' }
} else {
    $Stage = Join-Path $env:USERPROFILE ('CanvasKB-Download-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $Stage | Out-Null
    $Zip = Join-Path $Stage 'source.zip'
    $Extract = Join-Path $Stage 'source'
    Invoke-WebRequest -UseBasicParsing -Uri "$Repo/archive/HEAD.zip" -OutFile $Zip
    Expand-Archive -LiteralPath $Zip -DestinationPath $Extract
    $Roots = @(Get-ChildItem -LiteralPath $Extract -Directory)
    if ($Roots.Count -ne 1 -or (Test-Path -LiteralPath $App)) { throw '请检查包结构和目标位置' }
    [IO.Directory]::Move($Roots[0].FullName, $App)
}
```

### 已有本地源码或 ZIP

只在用户明确指定的源码包内操作。完整解压后，将直接包含 `pyproject.toml` 的干净发布目录放到 `%USERPROFILE%\CanvasKB-App`。不要递归复制开发工作区、旧虚拟环境、私人配置或上层下载目录。用户只提供了已安装项目时，保留其位置和已有数据，先核对路径再调整 `$App`。不要重复执行上面的下载段。

## 3. 核对并同步

```powershell
Set-Location -LiteralPath $App
foreach ($File in @('pyproject.toml', '.python-version', 'uv.lock', 'src\canvas_kb\static\index.html', 'src\canvas_kb\study\base.docx')) {
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { throw "缺少 $File，请检查是否多套了一层目录" }
}
$Html = Get-Content -LiteralPath 'src\canvas_kb\static\index.html' -Raw -Encoding UTF8
$Assets = [regex]::Matches($Html, '/assets/[\w.-]+\.(js|css)')
if ($Assets.Count -lt 2) { throw '没有完整的前端入口' }
foreach ($Asset in $Assets) {
    if (-not (Test-Path -LiteralPath ('src\canvas_kb\static' + $Asset.Value) -PathType Leaf)) { throw '前端文件缺失' }
}
& $Uv sync --frozen
if ($LASTEXITCODE -ne 0) { throw '依赖安装失败，不要跳过锁文件' }
& $Uv run --frozen python -c "import sys, zoneinfo; assert sys.version_info >= (3,12); zoneinfo.ZoneInfo('UTC'); print(sys.version.split()[0])"
if ($LASTEXITCODE -ne 0) { throw '解释器检查失败' }
& $Uv run --frozen canvas-kb --help
if ($LASTEXITCODE -ne 0) { throw '找不到启动入口' }
```

`& $Uv` 使用可执行文件的完整路径，等价于运行 `uv sync --frozen` 和 `uv run --frozen …`。不要把凭据写到命令行、环境、脚本或快捷方式中。

## 4. 创建并回读桌面快捷方式

目标是 uv 可执行文件，参数为 `run --frozen canvas-kb`，起始位置必须是程序根目录。桌面可能由 OneDrive 重定向。已有同名项时不改动，向用户说明已跳过。

```powershell
$Link = Join-Path $Desktop 'Canvas-KB.lnk'
if (Test-Path -LiteralPath $Link) {
    Write-Host '已有同名快捷方式，未覆盖，尚未验证其目标'
} else {
    $Shell = New-Object -ComObject WScript.Shell
    $Shortcut = $Shell.CreateShortcut($Link)
    $Shortcut.TargetPath = $Uv
    $Shortcut.Arguments = 'run --frozen canvas-kb'
    $Shortcut.WorkingDirectory = $App
    $Shortcut.Description = 'Canvas-KB'
    $Shortcut.Save()
    if (-not (Test-Path -LiteralPath $Link -PathType Leaf)) { throw '快捷方式未写入' }
    $Check = $Shell.CreateShortcut($Link)
    if ($Check.TargetPath -ne $Uv -or $Check.WorkingDirectory -ne $App -or $Check.Arguments -ne 'run --frozen canvas-kb') {
        throw '快捷方式核对失败'
    }
    Write-Host '桌面快捷方式已核对'
}
```

## 5. 启动并核验本机服务

用单独的启动窗口执行 `uv run --frozen canvas-kb --port 8765`。默认检查 `http://127.0.0.1:8765/api/health`。程序会复用已运行的实例，也可能换到其他端口。只读应用自己的 `instance.json` 中的端口及进程号，禁止对其他端口批量探测。不要查看打开的浏览器页面。

```powershell
$Data = $env:CANVAS_KB_DATA_DIR
if (-not $Data) { $Data = Join-Path $env:LOCALAPPDATA 'canvas-kb\canvas-kb' }
$Hint = Join-Path $Data 'instance.json'
Start-Process -FilePath $Uv -WorkingDirectory $App -ArgumentList 'run --frozen canvas-kb --port 8765'
$Ready = $false
for ($Try = 0; $Try -lt 45; $Try++) {
    Start-Sleep -Seconds 1
    if (-not (Test-Path -LiteralPath $Hint -PathType Leaf)) { continue }
    try {
        $Instance = Get-Content -LiteralPath $Hint -Raw -Encoding UTF8 | ConvertFrom-Json
        $Port = [int]$Instance.port
        if ($Port -lt 1 -or $Port -gt 65535 -or [int]$Instance.pid -le 0) { continue }
        $Base = "http://127.0.0.1:$Port"
        $Health = Invoke-RestMethod -Uri "$Base/api/health" -TimeoutSec 2 -MaximumRedirection 0
        if ($Health.status -eq 'ok' -and $Health.version -and $Health.pid -eq $Instance.pid) {
            $Ready = $true
            break
        }
    } catch { continue }
}
if (-not $Ready) { throw '未验证本机服务，请核对启动窗口和端口，不要输入密钥' }
Write-Host "Canvas-KB 已就绪 $Base/"
```

请用户确认是否自动打开工作台。若没有，可用 `Start-Process "$Base/"` 打开已核验的地址。不要把 uv 启动器的进程号当成服务进程号，也不要因启动器退出便重复启动。

## 6. 把输入权交给用户

逐步用文字说明，每步只需要用户回答「通过」或脱敏的错误类别。详细按钮见[学生指南](windows-guide.md)。

1. 请用户自行登录学校 Canvas，依次进入 Account → Settings → Approved Integrations → + New Access Token。把令牌、学校 HTTPS 根地址及到期日自行填入本机「连接 Canvas」，点「保存并测试」。不能生成令牌时可跳过并手动建课。
2. 说明远程 AI 会收到整理所需文字并可能收费。自动生成默认开着。若用户想先关闭，提醒先跳过 AI，进「设置 → AI 服务」关闭开关再填。用户自己选择 DeepSeek、Gemini 或本机 Ollama，核对「高级参数 → 模型」，自己粘贴 Key 并测试。旧预设可能停用，按服务商当前模型 ID 填写。Ollama 本机模型不需要 Key。
3. 请用户勾选本学期课程并同步，首次可只选一门。首次批量导入只自动整理最新可用周，作业与考试另算。手动补齐和全课汇总都可能增加费用。让用户自己决定是否生成和打开 Word。
4. 已装 [Echo 扩展](https://github.com/Abeldsddj/echo-transcript-ext) 时，请用户打开 `Desktop\EchoTranscripts` 目录联接，复制地址栏完整路径，粘贴到「设置 → 本地文件位置 → 录音字幕从这里读」，保存后立即扫描。也可直接选实际下载目录下的 `EchoTranscripts`。不要让用户把路径发到聊天。首次「全课录播汇总」由用户点「生成汇总」。
5. 交付时只汇报 uv 与 Python 版本、依赖和静态包是否通过、实际本机地址、健康检查结果、快捷方式状态及未完成的步骤。说明双击桌面图标重开，点「设置 → 退出应用」结束，默认输出为 `%USERPROFILE%\Canvas-KB`。健康检查成功不能证明 Canvas 登录、AI 额度、字幕归属或 Word 打开成功。

## 出错如何处理

- **锁文件或静态包缺失**。核对目录层级和来源。不要生成新锁文件或现场构建网页。
- **网络或证书失败**。检查用户是否允许访问 Astral、Python 包源和仓库。不要关闭 TLS 校验、借用用户凭据或绕过学校管控。
- **桌面受管控**。保留已装程序，告诉用户从 `scripts\启动.bat` 启动。若未成功创建快捷方式，明确说明。
- **端口冲突**。以已核验的实际端口为准。不要停止无关程序。应用完全退出后可把第 5 步的启动端口改为 `8877` 重试。
- **只看到空白或生成失败**。先区分本机服务、静态包、服务商模型与用户材料。只请用户描述脱敏现象，不要索取截图、课程文件或日志。
