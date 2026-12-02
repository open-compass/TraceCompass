$ErrorActionPreference = 'Stop'
$repoPath = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
$indexPath = Join-Path $PSScriptRoot 'frontend/dist/index.html'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'Python environment is missing. Follow webapp/README.md to install dependencies.'
}
if (-not (Test-Path -LiteralPath $indexPath)) {
    throw 'Frontend build is missing. Run npm ci and npm run build in webapp/frontend.'
}
Push-Location -LiteralPath $repoPath
try {
    Write-Host 'TrajectoryAnalyzer: http://127.0.0.1:8765'
    & $pythonPath -m webapp
} finally {
    Pop-Location
}
