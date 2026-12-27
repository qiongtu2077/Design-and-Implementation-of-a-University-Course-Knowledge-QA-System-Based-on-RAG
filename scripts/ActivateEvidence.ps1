# 在当前 PowerShell 会话激活仓库内的 RAGQA，禁止切换到其他解释器。
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$OutputEncoding = [Console]::OutputEncoding
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ProjectPrefix = Join-Path $ProjectRoot '.conda/envs/RAGQA'
if (!(Test-Path -LiteralPath (Join-Path $ProjectPrefix 'conda-meta/history'))) {
    throw "未找到项目 RAGQA 环境，请核对本项目环境路径。"
}
$ProjectPrefix = (Resolve-Path -LiteralPath $ProjectPrefix).Path
if ((Get-Command conda).CommandType -eq 'Application') {
    $CondaRoot = Split-Path -Parent (Split-Path -Parent (Get-Command conda.exe).Source)
    . (Join-Path $CondaRoot 'shell/condabin/conda-hook.ps1')
}
conda activate $ProjectPrefix
if ($env:CONDA_PREFIX -ne $ProjectPrefix -or (Get-Command python).Source -ne (Join-Path $ProjectPrefix 'python.exe')) {
    throw '当前解释器与 RAGQA 环境不一致，停止执行。'
}
