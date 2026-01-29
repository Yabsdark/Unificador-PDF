from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Iterable, Literal

from pypdf import PdfReader, PdfWriter


SUBFOLDERS_ORDER: tuple[str, ...] = ("complemento", "evidencia", "cfdi")


@dataclass(slots=True)
class MergeResult:
    parent_folder: Path
    output_file: Path | None
    merged_inputs: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


_number_re = re.compile(r"(\d+)")


def _natural_key(text: str) -> list[object]:
    return [int(part) if part.isdigit() else part.casefold() for part in _number_re.split(text)]


def list_pdfs(folder: Path) -> list[Path]:
    if not folder.exists() or not folder.is_dir():
        return []
    pdfs = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"]
    pdfs.sort(key=lambda p: _natural_key(p.name))
    return pdfs


def collect_pdfs_in_order(parent_folder: Path) -> tuple[list[Path], list[str]]:
    warnings: list[str] = []
    all_pdfs: list[Path] = []

    for sub in SUBFOLDERS_ORDER:
        sub_dir = parent_folder / sub
        pdfs = list_pdfs(sub_dir)
        if not sub_dir.exists():
            warnings.append(f"No existe la carpeta: {sub_dir}")
        elif not pdfs:
            warnings.append(f"Sin PDFs en: {sub_dir}")
        all_pdfs.extend(pdfs)

    return all_pdfs, warnings


def merge_pdfs(input_pdfs: Iterable[Path], output_file: Path) -> None:
    writer = PdfWriter()

    added_any = False
    for pdf_path in input_pdfs:
        reader = PdfReader(str(pdf_path))
        if reader.is_encrypted:
            raise RuntimeError(f"PDF encriptado/no legible: {pdf_path}")
        for page in reader.pages:
            writer.add_page(page)
        added_any = True

    if not added_any:
        raise RuntimeError("No se encontraron PDFs para unir")

    output_file.parent.mkdir(parents=True, exist_ok=True)
    with output_file.open("wb") as f:
        writer.write(f)


def merge_parent_folder(
    parent_folder: Path,
    output_dir: Path | None = None,
    overwrite: bool = True,
    output_name_mode: Literal["parent"] = "parent",
) -> MergeResult:
    parent_folder = parent_folder.resolve()

    result = MergeResult(parent_folder=parent_folder, output_file=None)

    if not parent_folder.exists() or not parent_folder.is_dir():
        result.error = f"Carpeta inválida: {parent_folder}"
        return result

    input_pdfs, warnings = collect_pdfs_in_order(parent_folder)
    result.warnings.extend(warnings)
    result.merged_inputs = list(input_pdfs)

    if output_name_mode != "parent":
        result.error = "Modo de nombre no soportado"
        return result

    out_dir = (output_dir or parent_folder).resolve()
    output_file = out_dir / f"{parent_folder.name}.pdf"

    if output_file.exists() and not overwrite:
        result.error = f"Ya existe y overwrite=False: {output_file}"
        result.output_file = output_file
        return result

    try:
        merge_pdfs(input_pdfs, output_file)
        result.output_file = output_file
        return result
    except Exception as e:  # noqa: BLE001
        result.error = str(e)
        result.output_file = output_file
        return result
