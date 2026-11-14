# 在当前 PowerShell 会话中激活项目内的 RAGQA 环境。
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$ProjectRoot = Split-Path $PSScriptRoot -Parent
$CondaExecutable = (Get-Command conda.exe -ErrorAction SilentlyContinue).Source
if (-not $CondaExecutable) {
    $CondaExecutable = Join-Path (Split-Path (Split-Path (Get-Command conda).Source -Parent) -Parent) 'Scripts\conda.exe'
}
(& $CondaExecutable 'shell.powershell' 'hook') | Out-String | Invoke-Expression
$env:CONDA_ENVS_PATH = Join-Path $ProjectRoot '.conda\envs'
conda activate RAGQA
if ((Split-Path $env:CONDA_PREFIX -Leaf) -ne 'RAGQA') { throw '未能激活项目 RAGQA 环境' }
