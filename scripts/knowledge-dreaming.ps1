$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$runner = Join-Path $root 'knowledge\09_Dreaming试点\dreaming-local.ps1'
if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) {
    throw 'Dreaming local implementation is unavailable.'
}
& $runner @args
exit $LASTEXITCODE