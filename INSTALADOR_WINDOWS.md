# Instalador Windows y avisos de seguridad

> **¿Windows no deja instalar el Setup?** Guía paso a paso: [INSTALAR_SI_WINDOWS_BLOQUEA.md](INSTALAR_SI_WINDOWS_BLOQUEA.md)

## Generar el instalador

Requisitos:

- Python con `.venv` creada e instalada (`pip install -r requirements.txt`)
- [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`ISCC.exe` en el PATH o rutas habituales)

Desde la raíz del proyecto:

```powershell
powershell -ExecutionPolicy Bypass -File .\build_release.ps1
```

Salida:

- `dist\UnificadorPDF.exe` — portable (no requiere instalación)
- `release\UnificadorPDF-Setup.exe` — **instalador** (este es el que repartes a clientes)

La carpeta `release\` no se sube a Git (está en `.gitignore`); se genera al compilar.

## Instalar el programa

1. Ejecuta `release\UnificadorPDF-Setup.exe`.
2. Sigue el asistente (español), incluyendo la pantalla de **aceptación de licencia (EULA)**.
3. Por defecto se instala en:
   - `C:\Users\TU_USUARIO\AppData\Local\Programs\UnificadorPDF\`
   - o la ruta que elijas en el asistente.

Tras instalar tendrás:

- `UnificadorPDF.exe` — programa principal
- `unins000.exe` — **desinstalador** (creado automáticamente por Inno Setup)

## Desinstalar el programa

Cualquiera de estas opciones:

| Método | Cómo |
|--------|------|
| Windows | **Configuración** → **Aplicaciones** → **Aplicaciones instaladas** → busca **Unificador de PDFs** → **Desinstalar** |
| Menú Inicio | Carpeta **UnificadorPDF** → **Desinstalar Unificador de PDFs** |
| Manual | Ejecuta `unins000.exe` dentro de la carpeta de instalación |

Al desinstalar, el asistente puede preguntar si también quieres borrar la licencia local en:

`%APPDATA%\UnificadorPDF\` (incluye `activation.dat`).

Eso no borra tus PDFs de trabajo; solo datos de activación de la app.

## Por que Windows puede marcarlo como "sospechoso"

Es normal en apps nuevas sin reputacion:

1. **SmartScreen** — "Windows protegio tu PC" aparece si el `.exe` o el instalador **no estan firmados** con un certificado de editor reconocido.
2. **Antivirus** — PyInstaller empaqueta Python en un solo `.exe`; algunos motores lo marcan por heuristica (falso positivo), sobre todo si se usa compresion agresiva (UPX). Este proyecto usa **UPX desactivado** para reducir eso.
3. **Poca reputacion** — Pocos descargas = mas avisos hasta que Microsoft acumule confianza (solo ayuda de forma limitada sin firma).

## Que SI reduce los avisos (recomendado para distribuir)

### 1. Firma de codigo (Authenticode) — lo mas efectivo

Compra un certificado **Code Signing** (OV o EV) de un proveedor confiable (DigiCert, Sectigo, SSL.com, etc.).

- **EV**: suele dar menos friccion en SmartScreen desde antes.
- **OV**: mas economico; la reputacion en SmartScreen se construye con el tiempo y descargas.

Pasos generales:

1. Exportar o usar el `.pfx` del certificado.
2. Firmar el ejecutable:

```powershell
signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /f "C:\ruta\tu_certificado.pfx" /p "TU_PASSWORD" "dist\UnificadorPDF.exe"
```

3. Firmar el instalador (o descomentar `SignTool` en `installer_windows.iss` y compilar de nuevo).

Tambien puedes usar:

```powershell
powershell -ExecutionPolicy Bypass -File .\build_sign.ps1 -PfxPath "C:\ruta\certificado.pfx" -PfxPassword "TU_PASSWORD"
```

(solo si existe el script y tienes el certificado).

### 2. Metadatos de version en el EXE

El proyecto incluye `version_info.txt` para que el `.exe` muestre nombre, version y empresa en Propiedades del archivo (ayuda a parecer software legitimo, no evita SmartScreen solo).

### 3. Distribucion clara

- Publica desde un sitio o repositorio fijo.
- No cambies el `AppId` de Inno Setup entre versiones (mantiene actualizaciones/desinstalacion coherentes).
- Entrega el mismo instalador `UnificadorPDF-Setup.exe`, no solo un `.exe` renombrado de carpetas temporales.

### 4. Reportar falso positivo al antivirus

Si un motor concreto bloquea el archivo:

- Subelo a [VirusTotal](https://www.virustotal.com) para ver cuales alertan.
- En cada fabricante (Defender, Avast, etc.) usa su formulario "false positive" / "software developer" con el hash del instalador.

### 5. Instalacion sin firma (mientras tanto)

Guía detallada con capturas mentales y alternativas: **[INSTALAR_SI_WINDOWS_BLOQUEA.md](INSTALAR_SI_WINDOWS_BLOQUEA.md)**.

Resumen:

- Clic en **Mas informacion** → **Ejecutar de todas formas** (SmartScreen).
- Propiedades del `.exe` → marcar **Desbloquear** si vino de internet.
- Script: `powershell -ExecutionPolicy Bypass -File .\scripts\unblock_setup.ps1`
- En Defender: **Historial de proteccion** → permitir/restaurar si hubo cuarentena.

## Cambios aplicados en el build

| Ajuste | Motivo |
|--------|--------|
| `upx=False` en PyInstaller | UPX suele disparar heuristicas de antivirus |
| `version_info.txt` | Metadatos Windows en el EXE |
| `PrivilegesRequired=lowest` en Inno | Instalacion por usuario, menos permisos elevados |
| Metadatos en `.iss` | Version, empresa, descripcion del instalador |

## Instalacion de Inno Setup (si falta)

```powershell
winget install JRSoftware.InnoSetup
```

Luego vuelve a ejecutar `build_release.ps1`.
