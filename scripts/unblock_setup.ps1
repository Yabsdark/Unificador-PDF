# Quita el bloqueo "de Internet" (Mark of the Web) del instalador y del portable.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)

$targets = @(
  (Join-Path $root 'release\UnificadorPDF-Setup.exe'),
  (Join-Path $root 'dist\UnificadorPDF.exe')
)

foreach ($path in $targets) {
  if (-not (Test-Path $path)) {
    Write-Warning "No existe (omitido): $path"
    continue
  }
  Unblock-File -LiteralPath $path
  Write-Host "Desbloqueado: $path" -ForegroundColor Green
}

Write-Host ""
Write-Host "Ahora ejecuta el instalador. Si SmartScreen sigue, usa Mas informacion -> Ejecutar de todas formas."
Write-Host "Guia completa: INSTALAR_SI_WINDOWS_BLOQUEA.md"
