# 激活 uv 管理的 .venv 并在前台运行完整系统，Ctrl+C 停止。
param([int]$Port = 8010)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
. "$PSScriptRoot\Activate.ps1"
python -m uvicorn backend.main:app --host 127.0.0.1 --port $Port
