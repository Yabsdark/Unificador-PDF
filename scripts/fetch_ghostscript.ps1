$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$destRoot = Join-Path $root 'vendor\Ghostscript'
$gsExe = Join-Path $destRoot 'bin\gswin64c.exe'

if (Test-Path $gsExe) {
  Write-Host "Ghostscript ya presente: $gsExe"
  exit 0
}

function Resolve-SevenZip {
  $cmd = Get-Command 7z -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }

  foreach ($path in @(
      "$env:ProgramFiles\7-Zip\7z.exe",
      "${env:ProgramFiles(x86)}\7-Zip\7z.exe"
    )) {
    if ($path -and (Test-Path $path)) { return $path }
  }
  return $null
}

function Get-BootstrapSevenZip {
  $existing = Resolve-SevenZip
  if ($existing) { return $existing }

  $tmpDir = Join-Path $root ("_7z_bootstrap_" + (Get-Date -Format "yyyyMMdd_HHmmss"))
  $sevenDir = Join-Path $tmpDir '7zip'
  New-Item -ItemType Directory -Force -Path $sevenDir | Out-Null

  $sevenZaZip = Join-Path $tmpDir '7za920.zip'
  $sevenInstaller = Join-Path $tmpDir '7z2601-x64.exe'
  Write-Host "Descargando 7-Zip portable para extraer Ghostscript..."
  Invoke-WebRequest -Uri 'https://www.7-zip.org/a/7za920.zip' -OutFile $sevenZaZip
  Invoke-WebRequest -Uri 'https://www.7-zip.org/a/7z2601-x64.exe' -OutFile $sevenInstaller
  Expand-Archive -LiteralPath $sevenZaZip -DestinationPath (Join-Path $tmpDir '7za') -Force
  $sevenZa = Join-Path $tmpDir '7za\7za.exe'
  & $sevenZa x -y "-o$sevenDir" $sevenInstaller | Out-Null
  if ($LASTEXITCODE -ne 0) {
    throw "No se pudo extraer el instalador de 7-Zip."
  }

  $sevenExe = Join-Path $sevenDir '7z.exe'
  if (-not (Test-Path $sevenExe)) {
    throw "No se encontro 7z.exe tras el bootstrap."
  }
  return $sevenExe
}

$gsVersion = 'gs10071'
$installerName = 'gs10071w64.exe'
$downloadUrl = "https://github.com/ArtifexSoftware/ghostpdl-downloads/releases/download/$gsVersion/$installerName"

$tmpDir = Join-Path $root ("_gs_fetch_" + (Get-Date -Format "yyyyMMdd_HHmmss"))
$installerPath = Join-Path $tmpDir $installerName
$extractDir = Join-Path $tmpDir 'extracted'

New-Item -ItemType Directory -Force -Path $tmpDir, $extractDir | Out-Null

try {
  $sevenZip = Get-BootstrapSevenZip

  Write-Host "Descargando Ghostscript ($gsVersion)..."
  Invoke-WebRequest -Uri $downloadUrl -OutFile $installerPath

  Write-Host "Extrayendo bin, lib y Resource de Ghostscript..."
  & $sevenZip x -y "-o$extractDir" $installerPath 'bin\*' 'lib\*' 'Resource\*' | Out-Null
  if ($LASTEXITCODE -ne 0) {
    throw "7-Zip fallo al extraer el instalador de Ghostscript."
  }

  $sourceRoot = $extractDir
  if (-not (Test-Path (Join-Path $sourceRoot 'bin\gswin64c.exe'))) {
    $nested = Get-ChildItem -Path $extractDir -Directory -Recurse |
      Where-Object { Test-Path (Join-Path $_.FullName 'bin\gswin64c.exe') } |
      Sort-Object { $_.FullName.Length } |
      Select-Object -First 1
    if ($nested) {
      $sourceRoot = $nested.FullName
    }
  }

  if (-not (Test-Path (Join-Path $sourceRoot 'bin\gswin64c.exe'))) {
    throw "No se encontro bin\gswin64c.exe dentro del instalador extraido."
  }

  foreach ($folder in @('bin', 'lib', 'Resource')) {
    $src = Join-Path $sourceRoot $folder
    if (-not (Test-Path $src)) {
      throw "Falta la carpeta requerida '$folder' en $sourceRoot"
    }
    $dst = Join-Path $destRoot $folder
    if (Test-Path $dst) {
      Remove-Item -LiteralPath $dst -Recurse -Force
    }
    Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
  }

  if (-not (Test-Path $gsExe)) {
    throw "La copia de Ghostscript no genero $gsExe"
  }

  Write-Host "OK -> Ghostscript listo en: $destRoot" -ForegroundColor Green
} finally {
  Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
  Get-ChildItem -LiteralPath $root -Directory -Filter '_7z_bootstrap_*' -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}
