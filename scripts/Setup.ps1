# 用 uv 创建项目 .venv、安装依赖、构建界面、拉取模型并初始化演示课程。
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw '未找到 uv，请先安装：https://docs.astral.sh/uv/getting-started/installation/'
}
if (-not (Test-Path -LiteralPath '.env')) { Copy-Item -LiteralPath '.env.example' -Destination '.env' }
# uv 按 .python-version 自动获取 Python 3.11，并严格按 uv.lock 安装依赖。
uv sync --frozen
if ($LASTEXITCODE -ne 0) { throw 'Python 依赖安装失败' }
. "$PSScriptRoot\Activate.ps1"
Push-Location frontend
try {
    npm.cmd ci --no-fund --no-audit
    if ($LASTEXITCODE -ne 0) { throw '前端依赖安装失败' }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw '前端构建失败' }
} finally { Pop-Location }
ollama pull bge-m3
if ($LASTEXITCODE -ne 0) { throw 'BGE-M3 模型下载失败，请检查 Ollama 的网络代理配置' }
ollama pull qwen2.5:3b
if ($LASTEXITCODE -ne 0) { throw 'Qwen 模型下载失败，请检查 Ollama 的网络代理配置' }
python -u -m scripts.seed
if ($LASTEXITCODE -ne 0) { throw '演示课程初始化失败，见上方具体错误' }
Write-Host '初始化完成。运行 .\scripts\Start.ps1 打开系统。'
