$ErrorActionPreference = 'Stop'

# PowerShell 7+ can treat native stderr as terminating errors when this is enabled.
# PyInstaller sometimes writes INFO lines to stderr, so disable this behavior.
if (Get-Variable -Name PSNativeCommandUseErrorActionPreference -Scope Global -ErrorAction SilentlyContinue) {
  $global:PSNativeCommandUseErrorActionPreference = $false
}

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root '.venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
  throw "No se encontró el Python de la venv en: $python. Activa/crea la venv primero."
}

Push-Location $root
try {
  & $python -m pip install -r (Join-Path $root 'requirements.txt')

  # Flet 0.85+ needs flet-desktop; bundle the Windows client zip for offline EXE use.
  $fletVer = & $python -c "import flet; print(flet.__version__)"
  $appDir = Join-Path $root ".venv\Lib\site-packages\flet_desktop\app"
  $zipPath = Join-Path $appDir "flet-windows.zip"
  if (-not (Test-Path $zipPath)) {
    New-Item -ItemType Directory -Force -Path $appDir | Out-Null
    $url = "https://github.com/flet-dev/flet/releases/download/v$fletVer/flet-windows.zip"
    Write-Host "Descargando runtime Flet ($fletVer)..."
    Invoke-WebRequest -Uri $url -OutFile $zipPath
  }

  & powershell -ExecutionPolicy Bypass -File (Join-Path $root 'scripts\fetch_ghostscript.ps1')

  Remove-Item -LiteralPath (Join-Path $root 'build') -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath (Join-Path $root 'dist') -Recurse -Force -ErrorAction SilentlyContinue

  # Use a unique workpath to avoid PermissionError when previous build artifacts are locked.
  $work = Join-Path $root ("_pyi_work_" + (Get-Date -Format "yyyyMMdd_HHmmss"))

  # Windows PowerShell 5.1: native stderr can be surfaced as a PowerShell error record.
  # PyInstaller commonly logs INFO to stderr, which would abort the script when
  # $ErrorActionPreference = 'Stop'. We temporarily relax it and rely on $LASTEXITCODE.
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $pyiOut = & $python -m PyInstaller --noconfirm --clean --workpath $work --distpath .\dist .\unificador_pdf.spec 2>&1
    $exitCode = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $prevEap
  }

  $pyiOut | ForEach-Object { "$_" }

  if ($exitCode -ne 0) {
    throw "PyInstaller falló (exit code=$exitCode). Revisa la salida arriba."
  }
  Write-Host "\nOK -> EXE en: $root\dist\UnificadorPDF.exe" -ForegroundColor Green
} finally {
  Pop-Location
}
