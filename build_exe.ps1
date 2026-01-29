$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root '.venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
  throw "No se encontró el Python de la venv en: $python. Activa/crea la venv primero."
}

Push-Location $root
try {
  Remove-Item -LiteralPath (Join-Path $root 'build') -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath (Join-Path $root '_pyi_work') -Recurse -Force -ErrorAction SilentlyContinue
  & $python -m PyInstaller --noconfirm --clean --workpath .\_pyi_work --distpath .\dist .\unificador_pdf.spec
  Write-Host "\nOK -> EXE en: $root\dist\UnificadorPDF.exe"
} finally {
  Pop-Location
}
