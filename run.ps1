$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "Creando entorno virtual..." -ForegroundColor Yellow
    python -m venv (Join-Path $Root ".venv")
    if ($LASTEXITCODE -ne 0) {
        throw "No se pudo crear .venv. Instala Python 3.10+ y vuelve a intentar."
    }
}

$Req = Join-Path $Root "requirements.txt"
$Marker = Join-Path $Root ".venv\.deps_installed"
if (-not (Test-Path $Marker)) {
    Write-Host "Instalando dependencias..." -ForegroundColor Yellow
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -r $Req
    if ($LASTEXITCODE -ne 0) {
        throw "Fallo la instalacion de dependencias."
    }
    New-Item -ItemType File -Path $Marker -Force | Out-Null
}

Set-Location $Root
& $VenvPython (Join-Path $Root "main.py")
