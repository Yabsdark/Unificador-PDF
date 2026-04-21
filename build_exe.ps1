param(
  [switch]$Obfuscate,
  [ValidateSet('pyarmor', 'manglify')]
  [string]$Obfuscator = 'pyarmor'
)

$ErrorActionPreference = 'Stop'

# PowerShell 7+ can treat native stderr as terminating errors when this is enabled.
# PyInstaller sometimes writes INFO lines to stderr, so disable this behavior.
if (Get-Variable -Name PSNativeCommandUseErrorActionPreference -Scope Global -ErrorAction SilentlyContinue) {
  $global:PSNativeCommandUseErrorActionPreference = $false
}

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$pyarmor = Join-Path $root '.venv\Scripts\pyarmor.exe'
$obfDir = Join-Path $root '.obf'

if (-not (Test-Path $python)) {
  throw "No se encontró el Python de la venv en: $python. Activa/crea la venv primero."
}

Push-Location $root
try {
  & $python -m pip install -r (Join-Path $root 'requirements.txt')
  Remove-Item -LiteralPath (Join-Path $root 'build') -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath (Join-Path $root 'dist') -Recurse -Force -ErrorAction SilentlyContinue

  Remove-Item -LiteralPath $obfDir -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item Env:UPDF_OBF_DIR -ErrorAction SilentlyContinue

  if ($Obfuscate) {
    switch ($Obfuscator) {
      'pyarmor' {
        & $python -m pip install pyarmor
        if (-not (Test-Path $pyarmor)) {
          throw "No se encontro pyarmor.exe en: $pyarmor"
        }
        $obfTargets = @(
          (Join-Path $root 'main.py')
        )
        $pyarmorArgs = @(
          'gen',
          '--recursive',
          '-O', $obfDir
        )
        $pyarmorArgs += $obfTargets
        & $pyarmor @pyarmorArgs
        if ($LASTEXITCODE -ne 0) {
          throw "PyArmor fallo (exit code=$LASTEXITCODE). La licencia trial suele limitar la cantidad de scripts ofuscables; para ofuscar todo Src usa licencia completa."
        }
        $env:UPDF_OBF_DIR = $obfDir
        Write-Host "Código ofuscado generado en: $obfDir" -ForegroundColor Yellow
      }
      'manglify' {
        throw "Obfuscador 'manglify' no está integrado todavía. Usa -Obfuscator pyarmor."
      }
    }
  }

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
  if ($Obfuscate) {
    Write-Host "\nOK -> EXE OFUSCADO en: $root\dist\UnificadorPDF.exe" -ForegroundColor Green
  } else {
    Write-Host "\nOK -> EXE en: $root\dist\UnificadorPDF.exe" -ForegroundColor Green
  }
} finally {
  Remove-Item Env:UPDF_OBF_DIR -ErrorAction SilentlyContinue
  Pop-Location
}
