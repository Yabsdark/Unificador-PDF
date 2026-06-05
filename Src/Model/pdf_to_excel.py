"""Convert PDF files to Excel (.xlsx) using table and text extraction."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

LogFn = Callable[[str], None]


class PdfToExcelError(RuntimeError):
    """Raised when PDF to Excel conversion fails."""


def _safe_sheet_name(page_num: int, used: set[str]) -> str:
    base = f"Pag {page_num}"
    name = base[:31]
    if name not in used:
        used.add(name)
        return name
    i = 2
    while True:
        candidate = f"{base[:28]}_{i}"[:31]
        if candidate not in used:
            used.add(candidate)
            return candidate
        i += 1


def _clean_cell(value) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return text.strip()


def _write_table_rows(ws, start_row: int, table: list[list]) -> int:
    row_idx = start_row
    for row in table:
        cleaned = [_clean_cell(cell) for cell in row]
        if not any(cleaned):
            continue
        for col_idx, cell in enumerate(cleaned, start=1):
            ws.cell(row=row_idx, column=col_idx, value=cell)
        row_idx += 1
    return row_idx


def convert_pdf_to_excel(
    pdf_path: Path,
    out_path: Path,
    log: LogFn | None = None,
) -> Path:
    """Extract tables and text from *pdf_path* and write *out_path* (.xlsx)."""
    pdf_path = pdf_path.resolve()
    out_path = out_path.resolve()

    if not pdf_path.is_file():
        raise PdfToExcelError(f"No se encontró el PDF: {pdf_path}")
    if pdf_path.suffix.lower() != ".pdf":
        raise PdfToExcelError("El archivo de entrada debe ser un PDF.")

    try:
        import pdfplumber
    except ImportError as exc:
        raise PdfToExcelError(
            "Falta pdfplumber. Instala dependencias: pip install pdfplumber openpyxl"
        ) from exc

    try:
        from openpyxl import Workbook
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise PdfToExcelError(
            "Falta openpyxl. Instala dependencias: pip install openpyxl"
        ) from exc

    def _log(msg: str) -> None:
        if log:
            log(msg)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.remove(wb.active)

    used_names: set[str] = set()
    pages_with_data = 0

    _log(f"📄 Leyendo PDF: {pdf_path.name}")

    with pdfplumber.open(str(pdf_path)) as pdf:
        total_pages = len(pdf.pages)
        if total_pages == 0:
            raise PdfToExcelError("El PDF no contiene páginas.")

        for page_num, page in enumerate(pdf.pages, start=1):
            _log(f"  · Página {page_num}/{total_pages}…")
            ws = wb.create_sheet(title=_safe_sheet_name(page_num, used_names))
            row_idx = 1
            wrote_anything = False

            tables = page.extract_tables() or []
            for table in tables:
                if not table:
                    continue
                next_row = _write_table_rows(ws, row_idx, table)
                if next_row > row_idx:
                    wrote_anything = True
                    row_idx = next_row + 1

            if not wrote_anything:
                text = (page.extract_text() or "").strip()
                if text:
                    for line in text.splitlines():
                        cleaned = _clean_cell(line)
                        if cleaned:
                            ws.cell(row=row_idx, column=1, value=cleaned)
                            row_idx += 1
                    wrote_anything = row_idx > 1

            if wrote_anything:
                pages_with_data += 1
                for col in range(1, min(ws.max_column, 30) + 1):
                    letter = get_column_letter(col)
                    max_len = 12
                    for cell in ws[letter]:
                        if cell.value is not None:
                            max_len = max(max_len, min(len(str(cell.value)), 60))
                    ws.column_dimensions[letter].width = max_len + 2
            else:
                sheet_title = ws.title
                wb.remove(ws)
                used_names.discard(sheet_title)

    if pages_with_data == 0:
        raise PdfToExcelError(
            "No se pudo extraer tablas ni texto del PDF. "
            "Prueba con un PDF que tenga texto seleccionable o tablas."
        )

    wb.save(out_path)
    _log(f"  ✅ Excel generado: {out_path.name} ({pages_with_data} hoja(s))")
    return out_path
