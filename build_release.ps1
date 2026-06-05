$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$releaseDir = Join-Path $root 'release'

function Resolve-IsccPath {
  $command = Get-Command ISCC.exe -ErrorAction SilentlyContinue
  if ($command) { return $command.Source }

  $candidates = @(
    "$env:LocalAppData\Programs\InnoSetupPortable\ISCC.exe",
    "$env:LocalAppData\Programs\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles(x86)\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
  )

  foreach ($candidate in $candidates) {
    if ($candidate -and (Test-Path $candidate)) {
      return $candidate
    }
  }

  return $null
}

if (-not (Test-Path $python)) {
  throw "No se encontro el Python de la venv en: $python"
}

Push-Location $root
try {
  if (-not (Test-Path '.\Src\config\license_public.py')) {
    throw "Falta Src\config\license_public.py. Ejecuta init_license_keys.py primero."
  }

  & $python -m pip install -r .\requirements.txt
  & powershell -ExecutionPolicy Bypass -File .\build_exe.ps1

  if (-not (Test-Path '.\dist\UnificadorPDF.exe')) {
    throw "No se genero dist\UnificadorPDF.exe"
  }

  New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null

  $iscc = Resolve-IsccPath
  if (-not $iscc) {
    Write-Warning "No se encontro Inno Setup (ISCC.exe). El EXE portable ya esta listo en dist\UnificadorPDF.exe."
    exit 0
  }

  & $iscc '.\installer_windows.iss'

  $setup = Join-Path $releaseDir 'UnificadorPDF-Setup.exe'
  if (-not (Test-Path $setup)) {
    throw "No se genero el instalador esperado: $setup"
  }

  foreach ($path in @(
      (Join-Path $root 'dist\UnificadorPDF.exe'),
      $setup
    )) {
    if (Test-Path $path) {
      Unblock-File -LiteralPath $path -ErrorAction SilentlyContinue
    }
  }

  $hash = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash

  Write-Host "`nOK -> EXE portable: $root\dist\UnificadorPDF.exe" -ForegroundColor Green
  Write-Host "OK -> Instalador: $setup" -ForegroundColor Green
  Write-Host "SHA256 instalador: $hash" -ForegroundColor Cyan
  Write-Host ""
  Write-Host "Si Windows bloquea al instalar: INSTALAR_SI_WINDOWS_BLOQUEA.md" -ForegroundColor Yellow
  Write-Host "  SmartScreen: Mas informacion -> Ejecutar de todas formas" -ForegroundColor Yellow
  Write-Host "  O ejecuta: .\scripts\unblock_setup.ps1" -ForegroundColor Yellow
} finally {
  Pop-Location
}
