# 在隔离的临时数据目录中验证核心业务与检索算法，并完成前端生产构建。
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
. "$PSScriptRoot\Activate.ps1"
python -m pytest -q
if ($LASTEXITCODE -ne 0) { throw '后端模块测试失败' }
Push-Location frontend
try {
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw '前端构建失败' }
} finally { Pop-Location }
