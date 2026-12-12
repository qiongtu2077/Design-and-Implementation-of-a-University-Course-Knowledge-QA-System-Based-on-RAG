# 在当前 PowerShell 会话中激活项目内由 uv 管理的 .venv 环境（Python 3.11）。
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$ProjectRoot = Split-Path $PSScriptRoot -Parent
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw '未找到 uv，请先安装：https://docs.astral.sh/uv/getting-started/installation/'
}
if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot '.venv\Scripts\python.exe'))) {
    Push-Location $ProjectRoot
    try {
        uv sync --frozen
        if ($LASTEXITCODE -ne 0) { throw 'uv 依赖同步失败' }
    } finally { Pop-Location }
}
. (Join-Path $ProjectRoot '.venv\Scripts\Activate.ps1')
if (-not $env:VIRTUAL_ENV -or (Split-Path $env:VIRTUAL_ENV -Leaf) -ne '.venv') { throw '未能激活项目 .venv 环境' }
