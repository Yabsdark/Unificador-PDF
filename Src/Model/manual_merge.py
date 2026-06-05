from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import shutil
import subprocess
from typing import Callable, Iterable

from Src.Model.pdf_split import PageRange

try:
    from pypdf import PdfReader, PdfWriter
except Exception:  # noqa: BLE001
    from PyPDF2 import PdfReader, PdfWriter


@dataclass(slots=True)
class ManualMergeItem:
    path: Path
    kind: str  # 'pdf' | 'excel' | 'word' | 'xml'
    sheet_names: list[str]
    page_ranges: list[PageRange] | None = None


_EXCEL_EXTS = {'.xlsx', '.xlsm', '.xls'}
_WORD_EXTS = {'.docx', '.doc'}
_XML_EXTS = {'.xml'}


def detect_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == '.pdf':
        return 'pdf'
    if ext in _EXCEL_EXTS:
        return 'excel'
    if ext in _WORD_EXTS:
        return 'word'
    if ext in _XML_EXTS:
        return 'xml'
    return 'unknown'


def _find_headless_browser() -> str | None:
    candidates = [
        "msedge",
        "msedge.exe",
        "chrome",
        "chrome.exe",
        "google-chrome",
        "chromium",
        "chromium-browser",
    ]
    for name in candidates:
        found = shutil.which(name)
        if found:
            return found

    roots = [
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("LocalAppData"),
    ]
    known_paths = [
        ("Microsoft", "Edge", "Application", "msedge.exe"),
        ("Google", "Chrome", "Application", "chrome.exe"),
        ("Chromium", "Application", "chrome.exe"),
    ]
    for root in roots:
        if not root:
            continue
        for parts in known_paths:
            browser_path = Path(root).joinpath(*parts)
            if browser_path.exists():
                return str(browser_path)
    return None


def export_xml_to_pdf(xml_path: Path, out_pdf: Path) -> None:
    """Export XML to PDF using the browser's native print engine."""
    browser = _find_headless_browser()
    if not browser:
        raise RuntimeError(
            "No se encontro Microsoft Edge o Google Chrome para exportar XML a PDF."
        )

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    url = xml_path.resolve().as_uri()
    cmd = [
        browser,
        "--headless",
        "--disable-gpu",
        "--allow-file-access-from-files",
        "--no-pdf-header-footer",
        "--virtual-time-budget=5000",
        f"--print-to-pdf={out_pdf}",
        url,
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(
            f"El navegador no pudo imprimir el XML a PDF. {detail or 'Sin detalle adicional.'}"
        )
    if not out_pdf.exists() or out_pdf.stat().st_size == 0:
        raise RuntimeError("El navegador no genero el PDF del XML.")


def export_excel_sheet_to_pdf(excel_path: Path, sheet_name: str, out_pdf: Path) -> None:
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except Exception as e:  # noqa: BLE001
        raise RuntimeError('Falta pywin32 para exportar Excel a PDF. Instala: pip install pywin32') from e

    sheet_name = sheet_name.strip()
    if not sheet_name:
        raise RuntimeError('Nombre de hoja vacío')

    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    pythoncom.CoInitialize()
    excel = None
    wb = None
    try:
        excel = win32com.client.DispatchEx('Excel.Application')
        excel.Visible = False
        excel.DisplayAlerts = False

        wb = excel.Workbooks.Open(str(excel_path), ReadOnly=True)
        try:
            ws = wb.Worksheets(sheet_name)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"No existe la hoja '{sheet_name}' en {excel_path.name}") from e

        ws.Select()
        ws.ExportAsFixedFormat(0, str(out_pdf))
    finally:
        try:
            if wb is not None:
                wb.Close(SaveChanges=False)
        except Exception:
            pass
        try:
            if excel is not None:
                excel.Quit()
        except Exception:
            pass
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def export_word_to_pdf(word_path: Path, out_pdf: Path) -> None:
    """Export DOC/DOCX to PDF using Word COM automation (requires MS Word)."""
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except Exception as e:  # noqa: BLE001
        raise RuntimeError('Falta pywin32 para exportar Word a PDF. Instala: pip install pywin32') from e

    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    pythoncom.CoInitialize()
    word = None
    doc = None
    try:
        word = win32com.client.DispatchEx('Word.Application')
        word.Visible = False
        # Open ReadOnly
        doc = word.Documents.Open(str(word_path), ReadOnly=True)
        # 17 = wdFormatPDF
        doc.SaveAs(str(out_pdf), FileFormat=17)
    finally:
        try:
            if doc is not None:
                doc.Close(SaveChanges=False)
        except Exception:
            pass
        try:
            if word is not None:
                word.Quit()
        except Exception:
            pass
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def merge_pdfs_in_order(input_pdfs: Iterable[Path], output_pdf: Path) -> None:
    writer = PdfWriter()

    added_any = False
    for p in input_pdfs:
        reader = PdfReader(str(p))
        if getattr(reader, 'is_encrypted', False):
            raise RuntimeError(f'PDF encriptado/no legible: {p.name}')
        for page in reader.pages:
            writer.add_page(page)
        added_any = True

    if not added_any:
        raise RuntimeError('No se encontraron PDFs para unir')

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    with output_pdf.open('wb') as f:
        writer.write(f)


def _cleanup_temp_outputs(temp_dir: Path, temp_paths: Iterable[Path], log) -> None:
    for p in temp_paths:
        try:
            if p.exists():
                p.unlink()
        except Exception as e:  # noqa: BLE001
            log(f"⚠️ No se pudo borrar temporal {p.name}: {e}")

    if not temp_dir.exists():
        return

    try:
        shutil.rmtree(temp_dir, ignore_errors=False)
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ No se pudo borrar carpeta temporal {temp_dir.name} (primer intento): {e}")
        try:
            shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception as e2:  # noqa: BLE001
            log(f"⚠️ No se pudo borrar carpeta temporal {temp_dir.name} (segundo intento): {e2}")


def run_manual_merge(
    items_in_order: list[ManualMergeItem],
    sheet_fallback: str,
    output_pdf: Path,
    temp_dir: Path,
    log,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> tuple[Path | None, int]:
    """Returns (output_path, error_count)."""
    temp_dir.mkdir(parents=True, exist_ok=True)

    pdfs_to_merge: list[Path] = []
    created_temp_paths: list[Path] = []
    errors = 0
    total_steps = max(len(items_in_order), 1)
    step = 0

    try:
        for item in items_in_order:
            step += 1
            if on_progress:
                on_progress(step, total_steps, item.path.name)
            kind = item.kind
            p = item.path
            if not p.exists():
                log(f"❌ No existe: {p}")
                errors += 1
                continue

            try:
                if kind == 'pdf':
                    if item.page_ranges:
                        from Src.Model.pdf_tools import extract_page_subset
                        subset = temp_dir / f"{p.stem}__pages.pdf"
                        extract_page_subset(p, subset, item.page_ranges)
                        pdfs_to_merge.append(subset)
                        created_temp_paths.append(subset)
                    else:
                        pdfs_to_merge.append(p)
                elif kind == 'excel':
                    sheets = [s.strip() for s in (item.sheet_names or []) if s.strip()]
                    if not sheets:
                        sheets = [sheet_fallback.strip()] if sheet_fallback.strip() else []
                    if not sheets:
                        raise RuntimeError('Excel sin hojas configuradas')

                    for sheet in sheets:
                        out_pdf = temp_dir / f"{p.stem}__{sheet}.pdf"
                        export_excel_sheet_to_pdf(p, sheet, out_pdf)
                        pdfs_to_merge.append(out_pdf)
                        created_temp_paths.append(out_pdf)
                elif kind == 'word':
                    out_pdf = temp_dir / f"{p.stem}.pdf"
                    export_word_to_pdf(p, out_pdf)
                    pdfs_to_merge.append(out_pdf)
                    created_temp_paths.append(out_pdf)
                elif kind == 'xml':
                    out_pdf = temp_dir / f"{p.stem}__xml.pdf"
                    export_xml_to_pdf(p, out_pdf)
                    pdfs_to_merge.append(out_pdf)
                    created_temp_paths.append(out_pdf)
                else:
                    raise RuntimeError(f"Tipo no soportado: {p.suffix}")
            except Exception as e:  # noqa: BLE001
                log(f"❌ Error procesando {p.name}: {e}")
                errors += 1

        if not pdfs_to_merge:
            return None, errors

        try:
            merge_pdfs_in_order(pdfs_to_merge, output_pdf)
            return output_pdf, errors
        except Exception as e:  # noqa: BLE001
            log(f"❌ Error uniendo PDF final: {e}")
            return None, errors + 1
    finally:
        _cleanup_temp_outputs(temp_dir, created_temp_paths, log)
