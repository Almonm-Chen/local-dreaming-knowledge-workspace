$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()
$env:PYTHONIOENCODING = 'utf-8'
$native = Join-Path $env:LOCALAPPDATA 'Python\pythoncore-3.14-64\python.exe'
if (-not (Test-Path -LiteralPath $native)) {
    $native = (Get-Command python -CommandType Application -ErrorAction Stop).Source
}
Push-Location -LiteralPath $PSScriptRoot
try {
    & $native (Join-Path $PSScriptRoot 'dreaming_incremental.py') @args
    $result = $LASTEXITCODE
} finally { Pop-Location }
exit $result