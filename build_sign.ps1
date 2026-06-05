# Firma opcional del EXE y del instalador con certificado Authenticode (.pfx).
# Uso:
#   powershell -ExecutionPolicy Bypass -File .\build_sign.ps1 -PfxPath "C:\certs\mi_cert.pfx" -PfxPassword "secret"
param(
  [Parameter(Mandatory = $true)]
  [string]$PfxPath,
  [string]$PfxPassword = "",
  [string]$TimestampUrl = "http://timestamp.digicert.com"
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

function Find-SignTool {
  $sdk = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending |
    Select-Object -First 1
  if ($sdk) { return $sdk.FullName }
  $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  throw "No se encontro signtool.exe. Instala Windows SDK o Visual Studio Build Tools."
}

function Sign-File([string]$SignTool, [string]$FilePath, [string]$Pfx, [string]$Pass, [string]$Ts) {
  if (-not (Test-Path $FilePath)) {
    throw "No existe: $FilePath"
  }
  $args = @(
    'sign', '/fd', 'SHA256',
    '/f', $Pfx,
    '/tr', $Ts,
    '/td', 'SHA256',
    $FilePath
  )
  if ($Pass) {
    $args = @('sign', '/fd', 'SHA256', '/f', $Pfx, '/p', $Pass, '/tr', $Ts, '/td', 'SHA256', $FilePath)
  }
  & $SignTool @args
  if ($LASTEXITCODE -ne 0) {
    throw "signtool fallo para $FilePath (exit $LASTEXITCODE)"
  }
  Write-Host "Firmado: $FilePath" -ForegroundColor Green
}

$signtool = Find-SignTool
$exe = Join-Path $root 'dist\UnificadorPDF.exe'
$setup = Join-Path $root 'release\UnificadorPDF-Setup.exe'

Sign-File $signtool $exe $PfxPath $PfxPassword $TimestampUrl
if (Test-Path $setup) {
  Sign-File $signtool $setup $PfxPath $PfxPassword $TimestampUrl
} else {
  Write-Warning "No hay instalador en release\. Ejecuta build_release.ps1 antes o firma el setup despues."
}
