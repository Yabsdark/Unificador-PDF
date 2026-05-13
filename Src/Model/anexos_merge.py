from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import shutil
from typing import Iterable, Literal

try:
    from pypdf import PdfReader, PdfWriter
except ImportError:  # pragma: no cover
    # Fallback (por si alguien tiene PyPDF2 en lugar de pypdf)
    from PyPDF2 import PdfReader, PdfWriter


@dataclass(frozen=True, slots=True)
class AnexoOutput:
    base_pdf: Path
    excel_files: list[Path]
    label: str  # label for output name (e.g. "CONC", "CONC_DOL", "" for same-name)
    output_pdf: Path


def _is_candidate_base_pdf(pdf_path: Path) -> bool:
    if pdf_path.suffix.lower() != ".pdf":
        return False
    stem = pdf_path.stem.upper()
    # Evitar re-procesar salidas generadas
    return not (
        stem.endswith("_UNIDO")
        or stem.endswith("_CONC_UNIDO")
        or stem.endswith("_CONC_DOL_UNIDO")
    )


def _normalize_suffix(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    return raw if raw.startswith("_") else f"_{raw}"


def _suffix_label(suffix: str) -> str:
    # "_CONC" -> "CONC"; "" -> ""
    return suffix.lstrip("_")


_EXCEL_EXTS: tuple[str, ...] = (".xlsx", ".xlsm", ".xls")


def _is_excel_temp_lock_file(path: Path) -> bool:
    # Excel crea archivos de bloqueo como "~$archivo.xlsx" que no son válidos.
    return path.name.startswith("~$")


def _excel_candidates(folder: Path, pdf_stem: str, suffixes: Iterable[str]) -> list[tuple[str, Path]]:
    """Return list of (label, excel_path) for existing excel files.

    suffixes examples:
      - "" (same-name: BM... .xlsx)
      - "_CONC" or "CONC" (BM..._CONC.xlsx)
      - "_CONC_DOL" or "CONC_DOL"
    """
    out: list[tuple[str, Path]] = []
    seen: set[Path] = set()

    for raw in suffixes:
        suffix = _normalize_suffix(raw)
        label = _suffix_label(suffix)

        for ext in _EXCEL_EXTS:
            if suffix:
                p = folder / f"{pdf_stem}{suffix}{ext}"
            else:
                p = folder / f"{pdf_stem}{ext}"

            if p.exists() and p.is_file() and (p not in seen) and (not _is_excel_temp_lock_file(p)):
                out.append((label, p))
                seen.add(p)
                break

    return out


def _excel_contains_candidates(folder: Path, pdf_stem: str) -> list[Path]:
    """Return all Excel files that "match" a PDF by name similarity.

    Example:
      PDF: BMX_0016_1025_36.pdf
      Matches:
        BMX_0016_1025_36_CONC.xlsx
        BMX_0016_1025_36_CONC_DOL.xlsx

    Ordering rule (after the PDF): longest name first, then shorter.
    """
    pdf_stem_cf = pdf_stem.casefold()
    candidates: list[Path] = []

    for p in folder.iterdir():
        if not p.is_file():
            continue
        if p.suffix.lower() not in _EXCEL_EXTS:
            continue
        if _is_excel_temp_lock_file(p):
            continue
        stem_cf = p.stem.casefold()

        # "contenga" el nombre del PDF -> typically startswith
        if pdf_stem_cf in stem_cf:
            candidates.append(p)

    # longest stem first; stable tie-breaker by name
    candidates.sort(key=lambda x: (-len(x.stem), x.name.casefold()))
    return candidates


def plan_outputs(
    folder: Path,
    output_dir: Path | None = None,
    match_mode: Literal["suffix", "same", "contains"] = "suffix",
    suffixes: Iterable[str] = ("_CONC", "_CONC_DOL"),
) -> list[AnexoOutput]:
    folder = folder.resolve()
    out_dir = (output_dir or folder).resolve()

    planned: list[AnexoOutput] = []
    for pdf in sorted(folder.iterdir()):
        if not pdf.is_file() or not _is_candidate_base_pdf(pdf):
            continue

        if match_mode == "contains":
            excels = _excel_contains_candidates(folder, pdf.stem)
            if not excels:
                continue

            out_name = f"{pdf.stem}_UNIDO.pdf"
            planned.append(
                AnexoOutput(
                    base_pdf=pdf,
                    excel_files=excels,
                    label="",
                    output_pdf=out_dir / out_name,
                )
            )
            continue

        if match_mode == "same":
            candidates = _excel_candidates(folder, pdf.stem, suffixes=("",))
        else:
            candidates = _excel_candidates(folder, pdf.stem, suffixes)

        for label, excel in candidates:
            out_name = f"{pdf.stem}_UNIDO.pdf" if not label else f"{pdf.stem}_{label}_UNIDO.pdf"
            planned.append(
                AnexoOutput(
                    base_pdf=pdf,
                    excel_files=[excel],
                    label=label,
                    output_pdf=out_dir / out_name,
                )
            )

    return planned


def export_excel_sheet_to_pdf(excel_path: Path, sheet_name: str, out_pdf: Path) -> None:
    """Export a specific Excel sheet to PDF using Windows COM automation.

    Requirements:
    - Windows
    - Microsoft Excel installed
    - pywin32 installed
    """
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(
            "Falta pywin32 para exportar Excel a PDF. Instala: pip install pywin32"
        ) from e

    sheet_name = sheet_name.strip()
    if not sheet_name:
        raise RuntimeError("Nombre de hoja vacío")

    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    pythoncom.CoInitialize()
    excel = None
    wb = None
    try:
        excel = win32com.client.DispatchEx("Excel.Application")
        excel.Visible = False
        excel.DisplayAlerts = False

        wb = excel.Workbooks.Open(str(excel_path), ReadOnly=True)
        try:
            ws = wb.Worksheets(sheet_name)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"No existe la hoja '{sheet_name}' en {excel_path.name}") from e

        ws.Select()
        # 0 = xlTypePDF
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


def merge_pdf_with_excel_sheet(
    base_pdf: Path,
    excel_pdfs: Iterable[Path],
    output_pdf: Path,
    excel_first: bool = False,
) -> None:
    writer = PdfWriter()

    def add_all_pages(pdf_path: Path) -> None:
        reader = PdfReader(str(pdf_path))
        if getattr(reader, "is_encrypted", False):
            raise RuntimeError(f"PDF encriptado/no legible: {pdf_path.name}")
        for page in reader.pages:
            writer.add_page(page)

    if excel_first:
        for excel_pdf in excel_pdfs:
            add_all_pages(excel_pdf)
        add_all_pages(base_pdf)
    else:
        add_all_pages(base_pdf)
        for excel_pdf in excel_pdfs:
            add_all_pages(excel_pdf)

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    with output_pdf.open("wb") as f:
        writer.write(f)


def run_anexos_merge(
    folder: Path,
    sheet_name: str,
    output_dir: Path | None,
    match_mode: Literal["suffix", "same", "contains"],
    suffixes: Iterable[str],
    excel_first: bool,
    log,
) -> tuple[list[Path], int]:
    folder = folder.resolve()
    if not folder.exists() or not folder.is_dir():
        raise RuntimeError(f"Carpeta inválida: {folder}")

    planned = plan_outputs(folder, output_dir=output_dir, match_mode=match_mode, suffixes=suffixes)
    if not planned:
        log("ℹ️ No se encontraron PDFs base con Excels compatibles.")
        return [], 0

    # temp PDFs in output dir to keep everything nearby
    temp_dir = (output_dir or folder).resolve() / "_tmp_excel_pdf"
    temp_dir.mkdir(parents=True, exist_ok=True)

    outputs: list[Path] = []
    error_jobs = 0
    for job in planned:
        log(f"\n📄 Base: {job.base_pdf.name}")

        exported_pdfs: list[Path] = []
        job_had_error = False
        for excel_path in job.excel_files:
            log(f"  📊 Excel: {excel_path.name}")
            temp_pdf = temp_dir / f"{excel_path.stem}__{sheet_name}.pdf"
            try:
                export_excel_sheet_to_pdf(excel_path, sheet_name, temp_pdf)
                exported_pdfs.append(temp_pdf)
            except Exception as e:  # noqa: BLE001
                job_had_error = True
                log(f"  ❌ Error exportando hoja '{sheet_name}' de {excel_path.name}: {e}")

        if not exported_pdfs:
            # Si no se pudo exportar ningún Excel para este PDF, cuenta como error.
            error_jobs += 1
            continue

        try:
            merge_pdf_with_excel_sheet(job.base_pdf, exported_pdfs, job.output_pdf, excel_first=excel_first)
            log(f"  🎉 Generado: {job.output_pdf}")
            outputs.append(job.output_pdf)
        except Exception as e:  # noqa: BLE001
            job_had_error = True
            log(f"  ❌ Error uniendo PDFs: {e}")
        finally:
            for temp_pdf in exported_pdfs:
                try:
                    if temp_pdf.exists():
                        temp_pdf.unlink()
                except Exception as e:  # noqa: BLE001
                    log(f"  ⚠️ No se pudo borrar temporal {temp_pdf.name}: {e}")

        if job_had_error:
            error_jobs += 1

    try:
        if temp_dir.exists():
            shutil.rmtree(temp_dir)
    except Exception:
        pass

    return outputs, error_jobs
