@echo off
setlocal DisableDelayedExpansion
set "UV_NO_MODIFY_PATH=1"
set "UV_PYTHON_NO_REGISTRY=1"
chcp 65001 >nul
cd /d "%~dp0.." || goto failed
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
where uv.exe >nul 2>&1
if errorlevel 1 (
    echo 正在从 astral.sh 安装 uv，请保持联网...
    powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; Invoke-Expression (Invoke-RestMethod 'https://astral.sh/uv/install.ps1')"
    if errorlevel 1 goto failed
)
uv.exe run --frozen canvas-kb
if errorlevel 1 goto failed
exit /b 0

:failed
echo 启动失败。请检查网络、uv 安装和文件夹权限，再重新运行。
pause
exit /b 1
