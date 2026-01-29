from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

try:
    from pypdf import PdfReader, PdfWriter
except Exception:  # noqa: BLE001
    from PyPDF2 import PdfReader, PdfWriter


@dataclass(slots=True)
class ManualMergeItem:
    path: Path
    kind: str  # 'pdf' | 'excel' | 'word'
    sheet_names: list[str]


_EXCEL_EXTS = {'.xlsx', '.xlsm', '.xls'}
_WORD_EXTS = {'.docx', '.doc'}


def detect_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == '.pdf':
        return 'pdf'
    if ext in _EXCEL_EXTS:
        return 'excel'
    if ext in _WORD_EXTS:
        return 'word'
    return 'unknown'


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


def run_manual_merge(
    items_in_order: list[ManualMergeItem],
    sheet_fallback: str,
    output_pdf: Path,
    temp_dir: Path,
    log,
) -> tuple[Path | None, int]:
    """Returns (output_path, error_count)."""
    temp_dir.mkdir(parents=True, exist_ok=True)

    pdfs_to_merge: list[Path] = []
    errors = 0

    for item in items_in_order:
        kind = item.kind
        p = item.path
        if not p.exists():
            log(f"❌ No existe: {p}")
            errors += 1
            continue

        try:
            if kind == 'pdf':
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
            elif kind == 'word':
                out_pdf = temp_dir / f"{p.stem}.pdf"
                export_word_to_pdf(p, out_pdf)
                pdfs_to_merge.append(out_pdf)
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
