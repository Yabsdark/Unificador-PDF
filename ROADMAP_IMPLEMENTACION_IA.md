# Roadmap de implementación — instrucciones para IA

Guía paso a paso para que una IA (o desarrollador) implemente las funciones pendientes del **Unificador de PDFs**. Cada sección está escrita en modo imperativo: **qué hacer, en qué archivo y en qué orden**.

**No implementar todo de golpe.** Seguir las fases **A → B → C → D → E** en orden.

---

## 0. Cómo usar esta guía

### 0.1 Convenciones del proyecto

| Área | Ubicación |
|------|-----------|
| UI principal (Flet) | `Src/view/app_flet.py` |
| Lógica de negocio | `Src/Model/` |
| Config pública embebida | `Src/config/` |
| Build EXE | `build_exe.ps1`, `unificador_pdf.spec` |
| Instalador Windows | `installer_windows.iss`, `build_release.ps1` |
| Entry point | `main.py` |

### 0.2 Reglas obligatorias

1. **Modelo primero, UI después, spec al final.**
2. No poner lógica de PDF en `app_flet.py`; solo diálogos, eventos y threads.
3. Copiar el patrón existente: `Src/Model/pdf_split.py` (modelo) + `_show_split_pdf_dialog` en `ManualTab` (UI).
4. Trabajos largos: `threading.Thread` + `_qlog()` + deshabilitar botones mientras corre.
5. Mensajes de error y log **en español**.
6. No romper: unir manual, dividir PDF, PDF→Excel, licencias, impresión.
7. Tras cada feature: probar con `main.py` y, si hay deps nuevas, con `build_release.ps1`.

### 0.3 Arquitectura objetivo

```mermaid
flowchart TB
    subgraph ui [UI Flet]
        ManualTab
        LogPanel
        LicenseGate
        AppSettings
        PdfToolsMenu
    end
    subgraph model [Src/Model]
        pdf_tools["pdf_tools.py (nuevo)"]
        pdf_split
        manual_merge
        app_config["app_config.py (nuevo)"]
        update_checker["update_checker.py (nuevo)"]
    end
    subgraph packaging [Empaquetado]
        spec[unificador_pdf.spec]
        iss[installer_windows.iss]
        eula[installer/EULA.rtf]
    end
    PdfToolsMenu --> pdf_tools
    ManualTab --> pdf_tools
    UnificadorApp --> app_config
    UnificadorApp --> update_checker
    spec --> pdf_tools
    iss --> eula
```

---

## 1. Inventario actual

### 1.1 Ya implementado

| Función | Archivo principal |
|---------|-------------------|
| Unir PDF, Word, Excel, XML (modo manual) | `Src/Model/manual_merge.py`, `ManualTab` |
| Dividir PDF (4 modos + rangos) | `Src/Model/pdf_split.py` |
| PDF → Excel | `Src/Model/pdf_to_excel.py` |
| PDF → Word | `Src/Model/pdf_to_word.py` (Word COM + fallback pdf2docx) |
| OCR (PDF escaneado) | `Src/Model/pdf_tools.py` (`ocrmypdf` + Tesseract externo) |
| Previsualización hover (PDF) | `ManualTab._on_preview_hover` |
| Impresión tras unir | `Src/Model/pdf_print.py` |
| Licencias offline firmadas | `Src/Model/license_guard.py` |
| Instalador + desinstalador Inno | `installer_windows.iss` |
| Modos Ingresos / Anexos | `IngresosTab`, `AnexosTab`, pestañas en `UnificadorApp` |
| Pantalla de bienvenida + reabrir desde Ayuda | `welcome_screen.py`, menú appbar |
| Manifiesto de actualizaciones (plantilla) | `version.json.example`, `UPDATE_MANIFEST_URL` en `app_version.py` |

### 1.2 Pendiente (este roadmap)

**Herramientas PDF (7):**

- Comprimir PDF
- Rotar / eliminar páginas
- Unir solo páginas seleccionadas
- Marcas de agua (texto o imagen)
- Extraer imágenes
- Extraer texto
- Proteger PDF con contraseña

**Experiencia y confianza (6):**

- Tema oscuro y tamaño de fuente
- Barra de progreso por archivo en merges largos
- Pantalla de bienvenida + guía de licencia *(reabrir: Ayuda → Ver bienvenida)*
- EULA en instalador
- Aviso de actualización *(configurar URL en `UPDATE_MANIFEST_URL`; ver `version.json.example`)*
- Logs exportables para soporte

### 1.3 Dependencias actuales (`requirements.txt`)

- `pypdf` — lectura/escritura PDF, cifrado, rotación
- `pypdfium2` — preview de páginas
- `pdfplumber` — extracción de texto/tablas
- `cryptography` — firma de licencias y cifrado PDF
- `openpyxl`, `flet`, `pywin32`, `pdf2docx`, `ocrmypdf`, etc.

### B.7 — PDF → Word *(implementado)*

| Paso | Detalle |
|------|---------|
| Modelo | `Src/Model/pdf_to_word.py`: Word COM (`SaveAs2`, formato 12) → fallback `pdf2docx` |
| UI | Botón **PDF → Word** en `ManualTab`, batch como PDF→Excel |
| Deps | `pdf2docx>=0.5.6` en `requirements.txt`; `collect_submodules('pdf2docx')` en spec |

---

## 2. Orden de fases

| Fase | Contenido | Motivo |
|------|-----------|--------|
| **A** | Infraestructura compartida | Base para todo lo demás |
| **B** | Herramientas PDF con pypdf/pdfplumber | Bajo riesgo, pocas deps nuevas |
| **C** | Comprimir + OCR | Deps pesadas o externas |
| **D** | UX y confianza | Mejora percepción sin bloquear PDF tools |
| **E** | Instalador y legal | EULA, versión sincronizada |

---

## FASE A — Infraestructura (hacer primero)

### A.1 — Crear `Src/Model/pdf_tools.py`

**Objetivo:** módulo central para todas las herramientas PDF nuevas.

**Pasos para la IA:**

1. Crear `Src/Model/pdf_tools.py`.
2. Definir excepción `PdfToolsError(ValueError)`.
3. Copiar helper `_pdf_reader_writer()` desde `Src/Model/pdf_split.py` (importar `pypdf`, fallback `PyPDF2`).
4. Implementar utilidades:
   - `open_reader(path: Path) -> PdfReader`
   - `get_page_count(path: Path) -> int`
   - `save_writer(writer: PdfWriter, out_path: Path) -> Path`
   - `format_file_size(path: Path) -> str`
   - `ensure_output_path(input_path: Path, suffix: str) -> Path` (no sobrescribir sin sufijo)
5. No importar Flet ni tkinter en este archivo.

**Criterio de aceptación:** se puede importar y llamar `get_page_count` desde un script sin UI.

---

### A.2 — Menú "Herramientas PDF" en UI

**Objetivo:** punto de entrada único para las acciones PDF por archivo.

**Archivos:** `Src/view/app_flet.py` (`ManualTab`).

**Pasos para la IA:**

1. En la columna **Acciones** de cada fila PDF (junto a preview y dividir), agregar `ft.PopupMenuButton` o `ft.IconButton` con menú:
   - Comprimir
   - Rotar / eliminar páginas
   - Marca de agua
   - Extraer texto
   - Extraer imágenes
   - OCR
   - Proteger con contraseña
2. Deshabilitar ítems del menú si el archivo de la fila no es `kind == "pdf"`.
3. Cada ítem llama a `_show_<tool>_dialog(item_key)` siguiendo el patrón de `_show_split_pdf_dialog`.
4. Crear método base `_run_pdf_tool_in_thread(fn, item_key, label)` que:
   - pone `_running` o flag local
   - ejecuta `fn()` en thread
   - loguea éxito/error
   - llama `page.update()` al terminar

**Criterio de aceptación:** al hacer clic en un PDF de la lista, aparece el menú de herramientas (aunque las funciones aún estén vacías con "Próximamente" hasta implementar Fase B/C).

---

### A.3 — Constante de versión única

**Objetivo:** una sola fuente de verdad para versión de app, updates e instalador.

**Pasos para la IA:**

1. Crear `Src/config/app_version.py`:

```python
APP_VERSION = "2026.2.0.0"
APP_VERSION_SHORT = "2026.2"
PRODUCT_NAME = "Unificador de PDFs"
UPDATE_MANIFEST_URL = ""  # URL raw del version.json en GitHub
```

2. Importar `APP_VERSION` donde haga falta (bienvenida, export log, update checker).
3. Documentar en comentario que al release hay que sincronizar también:
   - `installer_windows.iss` → `#define MyAppVersion`
   - `version_info.txt`

**Criterio de aceptación:** `from Src.config.app_version import APP_VERSION` funciona en toda la app.

---

### A.4 — Configuración persistente

**Objetivo:** guardar preferencias de usuario entre sesiones.

**Pasos para la IA:**

1. Crear `Src/Model/app_config.py`.
2. Ruta del archivo: `%APPDATA%\UnificadorPDF\settings.json` (misma carpeta que `activation.dat`).
3. Dataclass o dict tipado con defaults:

```python
{
  "theme_mode": "light",       # "light" | "dark"
  "font_scale": 1.0,           # 0.9 | 1.0 | 1.1
  "skip_welcome": false,
  "last_update_check": null    # ISO datetime o null
}
```

4. Funciones: `load_settings() -> Settings`, `save_settings(settings) -> None`.
5. Crear el directorio si no existe (mismo patrón que `license_guard.py`).

**Criterio de aceptación:** leer/escribir settings sin crashear si el archivo no existe.

---

## FASE B — Herramientas PDF (pypdf / pdfplumber / pypdfium2)

> Cada feature usa el esqueleto: **modelo en `pdf_tools.py` → diálogo en `ManualTab` → log → probar**.

---

### B.1 — Proteger PDF con contraseña

**Prioridad:** alta | **Dificultad:** media-baja

**Objetivo:** cifrar PDF con contraseña de apertura y opcionalmente de permisos.

**Archivos:** `Src/Model/pdf_tools.py`, `Src/view/app_flet.py`

**Pasos para la IA:**

1. En `pdf_tools.py`, implementar:

```python
def protect_pdf(
    input_path: Path,
    output_path: Path,
    user_password: str,
    owner_password: str | None = None,
    *,
    allow_print: bool = True,
    allow_copy: bool = False,
) -> Path:
```

2. Usar `PdfWriter.append(reader)` + `writer.encrypt(user_password, owner_password or user_password, ...)`.
3. Verificar que `cryptography` sigue en `unificador_pdf.spec` hiddenimports (ya está).
4. En UI, diálogo `ft.AlertDialog`:
   - Campo contraseña + confirmar (validar que coincidan)
   - Checkbox "Permitir impresión"
   - Checkbox "Permitir copiar texto"
   - `FilePicker.save_file` para elegir salida (default: `{stem}_protegido.pdf`)
5. Ejecutar en thread; log: `PDF protegido: ruta (antes X MB → después Y MB)`.

**Criterio de aceptación:** PDF generado pide contraseña al abrir en Edge/Adobe.

---

### B.2 — Rotar / eliminar páginas

**Prioridad:** media | **Dificultad:** media-baja

**Objetivo:** rotar páginas 90°/180°/270° o eliminar rangos.

**Archivos:** `Src/Model/pdf_tools.py`, reutilizar `PageRange` / `validate_ranges` de `pdf_split.py`

**Pasos para la IA:**

1. Importar `PageRange`, `validate_ranges`, `get_pdf_page_count` desde `pdf_split.py` (o mover tipos compartidos a `pdf_tools.py` si evita imports circulares).
2. Implementar:

```python
def rotate_pages(input_path, output_path, ranges: list[PageRange], degrees: int) -> Path
def delete_pages(input_path, output_path, ranges: list[PageRange]) -> Path
```

3. En rotación: `page.rotate(degrees)` de pypdf (solo ángulos múltiplos de 90).
4. En eliminación: reconstruir `PdfWriter` solo con páginas que **no** están en los rangos a borrar.
5. Diálogo UI:
   - Mostrar "Total: N páginas"
   - Campo rangos: `1-3, 5` (reutilizar parser de split si existe)
   - Radio: Rotar / Eliminar
   - Dropdown ángulo: 90, 180, 270
   - Validar antes de aplicar con `validate_ranges`
6. No sobrescribir el original; salida con sufijo `_editado.pdf`.

**Criterio de aceptación:** rotar pág. 1 a 90° se ve correctamente; eliminar 2-3 reduce el conteo.

---

### B.3 — Unir solo páginas seleccionadas

**Prioridad:** media | **Dificultad:** media

**Objetivo:** al unir, incluir solo ciertas páginas de cada PDF del grupo.

**Archivos:** `Src/Model/pdf_tools.py`, `Src/Model/manual_merge.py`, `ManualTab`, `UnificadorApp._run_merge`

**Pasos para la IA:**

1. En `pdf_tools.py`:

```python
def extract_page_subset(input_path: Path, ranges: list[PageRange], temp_dir: Path) -> Path
def merge_page_subsets(items: list[tuple[Path, list[PageRange]]], output_path: Path) -> Path
```

2. Opción A (recomendada): extender cada ítem manual con campo opcional `page_ranges: str | None` en el dict de `ManualTab.items`.
3. En la fila PDF, botón o ícono "Páginas" que abre mini-diálogo para definir rangos (vacío = todas las páginas).
4. En `_run_merge`, antes de `run_manual_merge`, si un ítem PDF tiene rangos:
   - generar PDF temporal con solo esas páginas en `_tmp_manual_{g}/`
   - pasar el temporal a `ManualMergeItem`
5. Opción B (más simple): herramienta aparte "Unir selección" que toma los PDFs marcados en la lista y pide rangos por archivo en un solo diálogo.

**Criterio de aceptación:** unir PDF A págs 1-2 + PDF B pág 5 produce un solo PDF con 3 páginas en orden.

---

### B.4 — Marcas de agua (texto o imagen)

**Prioridad:** media | **Dificultad:** media

**Objetivo:** superponer texto o imagen semitransparente en páginas elegidas.

**Archivos:** `Src/Model/pdf_tools.py`, `requirements.txt`, `unificador_pdf.spec`

**Pasos para la IA:**

1. Agregar `Pillow>=10.0.0` a `requirements.txt` si no está.
2. Agregar `collect_submodules('PIL')` o módulos PIL necesarios al `.spec`.
3. Implementar:

```python
def apply_text_watermark(input_path, output_path, text, *, opacity, angle, pages: list[int] | None)
def apply_image_watermark(input_path, output_path, image_path, *, opacity, position, pages: list[int] | None)
```

4. Texto: generar PDF overlay pequeño con `reportlab` (opcional, agregar dep) **o** dibujar con PIL → PNG → insertar como imagen en página overlay → `page.merge_page(overlay_page)`.
5. Imagen: PIL abre PNG/JPG, ajusta alpha según `opacity`, convierte a PDF página del tamaño de la hoja.
6. Diálogo UI:
   - Tabs o Radio: Texto / Imagen
   - Texto: campo, opacidad slider 10-100%
   - Imagen: file picker
   - Posición: centro, diagonal, esquina inferior derecha
   - Páginas: todas / rango
7. Aplicar en thread; puede ser lento en PDFs grandes.

**Criterio de aceptación:** marca de agua "CONFIDENCIAL" visible en todas las páginas sin destruir el contenido.

---

### B.5 — Extraer texto

**Prioridad:** media | **Dificultad:** media-baja

**Objetivo:** exportar texto del PDF a `.txt` o portapapeles.

**Archivos:** `Src/Model/pdf_tools.py` (usa `pdfplumber` como en `pdf_to_excel.py`)

**Pasos para la IA:**

1. Implementar:

```python
def extract_text_from_pdf(input_path: Path, *, page_numbers: list[int] | None = None) -> str
```

2. Con `pdfplumber.open()`, iterar páginas y concatenar `page.extract_text() or ""`.
3. Diálogo UI:
   - Campo rangos de páginas (vacío = todas)
   - Botón "Guardar como .txt" → `picker.save_file`
   - Botón "Copiar" → `_copy_text_to_clipboard` (ya existe en app_flet)
4. Log: `Texto extraído: N caracteres, M páginas`.

**Criterio de aceptación:** PDF con texto seleccionable genera `.txt` legible.

---

### B.6 — Extraer imágenes

**Prioridad:** media | **Dificultad:** media

**Objetivo:** guardar imágenes embebidas del PDF como archivos PNG.

**Archivos:** `Src/Model/pdf_tools.py`

**Pasos para la IA:**

1. Implementar:

```python
def extract_images_from_pdf(input_path: Path, out_dir: Path, *, prefix: str = "img") -> list[Path]
```

2. Primero intentar con pypdf: iterar `page.images` si la versión lo soporta.
3. Si falla o calidad pobre, documentar fallback con `pymupdf` (fitz) como mejora futura — no obligatorio en v1.
4. Diálogo UI:
   - `picker.get_directory` para carpeta destino
   - Campo prefijo de nombre
5. Log: `Extraídas X imágenes en {carpeta}`.

**Criterio de aceptación:** PDF con fotos embebidas genera archivos PNG en la carpeta elegida.

---

## FASE C — Herramientas PDF avanzadas

### C.1 — Comprimir PDF (reducir peso)

**Prioridad:** media | **Dificultad:** media

**Objetivo:** reducir tamaño del archivo PDF.

**Archivos:** `Src/Model/pdf_tools.py`, opcional `requirements.txt`

**Pasos para la IA:**

1. Implementar dos niveles en `compress_pdf(input_path, output_path, level: Literal["light","medium","strong"]) -> tuple[Path, int, int]` devolviendo (ruta, bytes_antes, bytes_después):

**Nivel light (sin deps nuevas):**

- Releer con `PdfReader`, escribir con `PdfWriter`
- `writer.add_metadata({})` o limpiar metadatos redundantes
- `page.compress_content_streams()` en cada página si pypdf lo soporta

**Nivel medium/strong:**

- Opción 1: `pymupdf` (fitz) — recompress images con `doc.save(garbage=4, deflate=True)`
- Opción 2: subprocess a Ghostscript:

```text
gswin64c -sDEVICE=pdfwrite -dCompatibilityLevel=1.4 -dPDFSETTINGS=/ebook -o out.pdf in.pdf
```

2. Diálogo UI:
   - Radio: Compresión ligera / media / fuerte
   - Texto de ayuda: "Fuerte requiere Ghostscript instalado" si se usa GS
   - Mostrar en log: `12.4 MB → 8.1 MB (-35%)`
3. Si Ghostscript no está en PATH, capturar error y sugerir instalación o usar solo nivel light.
4. Agregar deps al `.spec` si se usa pymupdf.

**Criterio de aceptación:** PDF de prueba baja de tamaño sin corrupción visible; si no hay GS, nivel light sigue funcionando.

---

### C.2 — OCR (PDF escaneado → texto buscable)

**Prioridad:** baja-media | **Dificultad:** alta

**Enfoque elegido:** `ocrmypdf` + **Tesseract OCR** externo en Windows.

**Archivos:** `Src/Model/pdf_tools.py`, `requirements.txt`, `unificador_pdf.spec`

**Pasos para la IA:**

1. Agregar a `requirements.txt`: `ocrmypdf>=16.0.0`
2. Implementar:

```python
def ocr_pdf(input_path: Path, output_path: Path, *, language: str = "spa", fast: bool = False) -> Path
```

3. Dentro, llamar `ocrmypdf.ocr(input_path, output_path, language=language, ...)` con `use_threads=True`.
4. Antes de ejecutar, verificar Tesseract:

```python
def is_tesseract_available() -> bool:
    return shutil.which("tesseract") is not None
```

5. Si no está: `PdfToolsError` con mensaje: instalar con `winget install UB-Mannheim.TesseractOCR` y reiniciar.
6. Diálogo UI:
   - Dropdown idioma: spa, eng, spa+eng
   - Checkbox "Modo rápido (menor calidad)"
   - Advertencia visible: "Puede tardar varios minutos"
   - Barra de progreso indeterminada
7. En `unificador_pdf.spec`: `collect_submodules('ocrmypdf')` — **probar build completo**; el EXE crecerá.
8. Documentar en README que Tesseract es prerequisito del sistema para OCR (no empaquetar Tesseract dentro del EXE salvo que el dueño lo decida).

**Criterio de aceptación:** PDF escaneado (solo imagen) permite seleccionar/buscar texto tras OCR.

---

## FASE D — Experiencia y confianza

### D.1 — Tema oscuro y tamaño de fuente

**Archivos:** `Src/Model/app_config.py`, `Src/view/app_flet.py`

**Pasos para la IA:**

1. Al iniciar `UnificadorApp._setup_page` y `LicenseGate._setup_page`, llamar `load_settings()`.
2. Aplicar `page.theme_mode = ft.ThemeMode.DARK` si `theme_mode == "dark"`.
3. En appbar de `UnificadorApp`, agregar:
   - `IconButton` sol/luna → alterna tema, guarda en settings
   - Menú o 3 botones S / M / L para `font_scale` (0.9, 1.0, 1.1)
4. Crear helper `_scaled_size(base: int) -> int` que multiplique por `font_scale` para textos principales (no hace falta escalar todo, solo labels y lista).
5. Persistir con `save_settings()` al cambiar.

**Criterio de aceptación:** al reiniciar la app, tema y tamaño se mantienen.

---

### D.2 — Barra de progreso por archivo ("3 de 12…")

**Archivos:** `Src/view/app_flet.py` (`_run_merge`, `_on_pdf_to_excel`, herramientas PDF)

**Pasos para la IA:**

1. Crear callback en `UnificadorApp`:

```python
def _report_progress(self, current: int, total: int, label: str):
    self._status_text.value = f"{current} de {total} — {label}"
    self._progress.value = current / total if total > 0 else None
    # page.update() con throttle si hace falta
```

2. En `_run_merge` (modo Manual):
   - Calcular `total_steps` = suma de ítems a convertir/unir por grupo
   - Pasar callback a `run_manual_merge` (agregar parámetro opcional `on_progress` al modelo)
3. En PDF→Excel y cada herramienta PDF, llamar `_report_progress` por archivo/página.
4. Al terminar: restaurar `_progress.value = 0`, `_progress.visible = False`, status "Listo."

**Criterio de aceptación:** al unir 10 archivos, la barra y el texto avanzan de 1/10 a 10/10.

---

### D.3 — Pantalla de bienvenida

**Archivos:** `Src/view/app_flet.py` (`WelcomeScreen` o similar), `AppBootstrap`

**Pasos para la IA:**

1. Crear clase `WelcomeScreen` con:
   - Título y breve descripción (unir, dividir, Excel, herramientas PDF)
   - Enlace o texto: "¿Cómo activar licencia?" → abrir `ACTIVAR_LICENCIA.md` con `os.startfile` o mostrar resumen inline
   - Botón "Comenzar"
   - Checkbox "No volver a mostrar" → `skip_welcome = true` en settings
2. En `AppBootstrap._launch_main`, después de licencia válida:
   - si `not load_settings().skip_welcome`: mostrar `WelcomeScreen` primero
   - al "Comenzar", montar `UnificadorApp`
3. Agregar en menú appbar "Ayuda" → "Ver bienvenida" para reabrir manualmente.

**Criterio de aceptación:** primer arranque muestra bienvenida; segundo arranque no (si marcó checkbox).

---

### D.4 — Logs exportables para soporte

**Archivos:** `LogPanel` en `app_flet.py`

**Pasos para la IA:**

1. Agregar botón "Exportar" (ícono save) en la fila del `LogPanel`, junto a limpiar.
2. Al clic, `picker.save_file` con nombre sugerido `unificador_log_YYYYMMDD_HHMMSS.txt`.
3. Contenido del archivo:

```text
Unificador de PDFs v{APP_VERSION}
Fecha: ...
OS: {platform.system()} {platform.release()}
ID equipo: {get_machine_request_code()}
Licencia: {resumen sin token — válida/vencida, cliente, vence}
---
{lineas del log}
```

4. Snackbar: "Log exportado" o error.

**Criterio de aceptación:** archivo .txt generado con cabecera útil para soporte.

---

### D.5 — Aviso de actualización (JSON en GitHub)

**Archivos:** `Src/Model/update_checker.py`, `Src/config/app_version.py`, `UnificadorApp`

**Pasos para la IA:**

1. Crear `Src/Model/update_checker.py`:

```python
@dataclass
class UpdateInfo:
    version: str
    download_url: str
    notes: str

def fetch_update_info(url: str, timeout: float = 5.0) -> UpdateInfo | None
def is_newer(remote: str, current: str) -> bool  # comparar semver simple
```

2. Formato esperado de `version.json` en GitHub (raw):

```json
{
  "version": "2026.3.0.0",
  "download_url": "https://github.com/.../UnificadorPDF-Setup.exe",
  "notes": "Correcciones y nuevas herramientas PDF."
}
```

3. En `UnificadorApp.__init__`, lanzar thread background:
   - si `UPDATE_MANIFEST_URL` no está vacío
   - no comprobar más de 1 vez al día (`last_update_check` en settings)
   - si hay versión nueva → `_snack` o `AlertDialog` con enlace (abrir URL con `webbrowser.open`)
4. **No** auto-descargar ni auto-instalar.
5. Documentar en README cómo publicar `version.json` en cada release.

**Criterio de aceptación:** con URL de prueba y versión mayor en JSON, aparece aviso al abrir la app.

---

## FASE E — Instalador y legal

### E.1 — EULA en instalador Inno Setup

**Archivos:** `installer/EULA.rtf`, `installer_windows.iss`, `INSTALADOR_WINDOWS.md`

**Pasos para la IA:**

1. Crear carpeta `installer/` si no existe.
2. Crear `installer/EULA.rtf` en español con secciones mínimas:
   - Aceptación de términos
   - Licencia de uso (no redistribuir, no descompilar)
   - Limitación de responsabilidad
   - Contacto / editor (Yabsdark)
3. En `installer_windows.iss`, sección `[Setup]`, agregar:

```iss
LicenseFile=installer\EULA.rtf
```

4. Recompilar con `build_release.ps1`.
5. Actualizar `INSTALADOR_WINDOWS.md`: "El instalador muestra pantalla de aceptación de licencia."

**Criterio de aceptación:** al ejecutar Setup, aparece paso "Acepto / No acepto" antes de instalar.

---

### E.2 — Sincronizar versión en release

**Checklist obligatorio antes de cada release (documentar para IA):**

- [ ] `Src/config/app_version.py` → `APP_VERSION`
- [ ] `installer_windows.iss` → `#define MyAppVersion` y `#define MyAppVersionShort`
- [ ] `version_info.txt` → campos FileVersion / ProductVersion
- [ ] Publicar `version.json` en GitHub con misma versión
- [ ] Ejecutar `build_release.ps1`
- [ ] Probar instalador, desinstalador y activación de licencia

---

## 3. Checklists para la IA

### 3.1 Por cada feature completada

- [ ] Lógica en `Src/Model/` (no en la vista)
- [ ] Diálogo Flet + ejecución en thread
- [ ] Mensajes de error en español
- [ ] Entrada en log de actividad
- [ ] `hiddenimports` en `unificador_pdf.spec` si hay dependencia nueva
- [ ] Entrada en `requirements.txt` si hay pip package nuevo
- [ ] Probar con `.\.venv\Scripts\python.exe main.py`
- [ ] Probar con `dist\UnificadorPDF.exe` tras rebuild
- [ ] No romper unir / dividir / licencia / impresión

### 3.2 Checklist de release

- [ ] Versión sincronizada (app + instalador + version_info)
- [ ] `build_release.ps1` sin errores
- [ ] Instalador probado (incl. EULA si Fase E hecha)
- [ ] Desinstalador probado
- [ ] `version.json` actualizado en GitHub
- [ ] Huella SHA256 del Setup documentada si se distribuye manualmente

---

## 4. Resumen de archivos

| Acción | Archivo |
|--------|---------|
| **Este roadmap** | `ROADMAP_IMPLEMENTACION_IA.md` |
| Crear | `Src/Model/pdf_tools.py` |
| Crear | `Src/Model/app_config.py` |
| Crear | `Src/Model/update_checker.py` |
| Crear | `Src/config/app_version.py` |
| Crear | `installer/EULA.rtf` |
| Editar | `Src/view/app_flet.py` |
| Editar | `Src/Model/manual_merge.py` (solo B.3) |
| Editar | `requirements.txt` |
| Editar | `unificador_pdf.spec` |
| Editar | `installer_windows.iss` |
| Editar | `INSTALADOR_WINDOWS.md`, `README.md` |

---

## 5. Ejemplo de `version.json` para GitHub

Publicar en la raíz del repo o en Releases (URL raw para `UPDATE_MANIFEST_URL`):

```json
{
  "version": "2026.3.0.0",
  "download_url": "https://github.com/TU_USUARIO/Unificador-PDF/releases/download/v2026.3/UnificadorPDF-Setup.exe",
  "notes": "- Comprimir PDF\n- OCR\n- Tema oscuro\n- EULA en instalador"
}
```

---

## 6. Orden sugerido de prompts para la IA

Copiar y pegar uno por sesión:

1. *"Implementa FASE A completa según ROADMAP_IMPLEMENTACION_IA.md"*
2. *"Implementa B.1 y B.2 (proteger PDF + rotar/eliminar) según roadmap"*
3. *"Implementa B.3, B.5, B.6 según roadmap"*
4. *"Implementa B.4 marcas de agua según roadmap"*
5. *"Implementa C.1 comprimir PDF según roadmap"*
6. *"Implementa C.2 OCR con ocrmypdf según roadmap"*
7. *"Implementa FASE D completa (UX) según roadmap"*
8. *"Implementa FASE E (EULA + versión) según roadmap"*

---

*Última actualización del roadmap: 2026-06-03*
