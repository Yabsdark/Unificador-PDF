"""Split PDF files by page ranges with multiple output strategies."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

SplitMode = Literal["all_pages", "per_range", "per_page_in_ranges", "merge_ranges"]


class PdfSplitError(ValueError):
    """Raised when PDF split parameters or execution fail."""


@dataclass(frozen=True, slots=True)
class PageRange:
    start: int
    end: int

    def pages(self) -> list[int]:
        return list(range(self.start, self.end + 1))

    def overlaps(self, other: PageRange) -> bool:
        return not (self.end < other.start or other.end < self.start)


def _pdf_reader_writer():
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        from PyPDF2 import PdfReader, PdfWriter
    return PdfReader, PdfWriter


def get_pdf_page_count(pdf_path: Path) -> int:
    pdf_path = pdf_path.resolve()
    if not pdf_path.is_file():
        raise PdfSplitError(f"No se encontró el PDF: {pdf_path}")
    PdfReader, _ = _pdf_reader_writer()
    reader = PdfReader(str(pdf_path))
    return len(reader.pages)


def validate_ranges(
    ranges: list[PageRange],
    total_pages: int,
    *,
    allow_overlap: bool,
) -> list[PageRange]:
    if total_pages <= 0:
        raise PdfSplitError("El PDF no contiene páginas.")
    if not ranges:
        raise PdfSplitError("Agrega al menos un rango de páginas.")

    normalized: list[PageRange] = []
    for r in ranges:
        if r.start < 1 or r.end < 1:
            raise PdfSplitError("Las páginas deben ser mayores o iguales a 1.")
        if r.start > r.end:
            raise PdfSplitError(f"Rango inválido: {r.start} es mayor que {r.end}.")
        if r.end > total_pages:
            raise PdfSplitError(
                f"El rango {r.start}-{r.end} excede el total de páginas ({total_pages})."
            )
        normalized.append(PageRange(r.start, r.end))

    if not allow_overlap:
        for i, left in enumerate(normalized):
            for right in normalized[i + 1 :]:
                if left.overlaps(right):
                    raise PdfSplitError(
                        f"Los rangos {left.start}-{left.end} y "
                        f"{right.start}-{right.end} se solapan."
                    )
    return normalized


def unused_page_numbers(ranges: list[PageRange], total_pages: int) -> list[int]:
    used: set[int] = set()
    for r in ranges:
        used.update(r.pages())
    return [p for p in range(1, total_pages + 1) if p not in used]


def format_unused_pages(unused: list[int]) -> str:
    if not unused:
        return ""
    parts: list[str] = []
    start = prev = unused[0]
    for page in unused[1:]:
        if page == prev + 1:
            prev = page
            continue
        parts.append(f"{start}" if start == prev else f"{start}-{prev}")
        start = prev = page
    parts.append(f"{start}" if start == prev else f"{start}-{prev}")
    return ", ".join(parts)


def compute_output_plan(
    mode: SplitMode,
    ranges: list[PageRange],
    total_pages: int,
) -> list[tuple[str, list[int]]]:
    """Return (filename_suffix, page_numbers) for each output file."""
    if mode == "all_pages":
        return [(f"hoja_{i:03d}", [i]) for i in range(1, total_pages + 1)]

    validated = validate_ranges(ranges, total_pages, allow_overlap=False)

    if mode == "per_range":
        plan: list[tuple[str, list[int]]] = []
        for r in validated:
            suffix = f"p{r.start:03d}-{r.end:03d}"
            plan.append((suffix, r.pages()))
        return plan

    if mode == "per_page_in_ranges":
        plan = []
        for r in validated:
            for page in r.pages():
                plan.append((f"p{page:03d}", [page]))
        return plan

    if mode == "merge_ranges":
        pages: list[int] = []
        for r in validated:
            pages.extend(r.pages())
        return [("unido", pages)]

    raise PdfSplitError(f"Modo de separación no reconocido: {mode}")


def build_summary_text(
    mode: SplitMode,
    ranges: list[PageRange],
    total_pages: int,
) -> tuple[str, str | None]:
    """Return (summary_line, error_message). error_message is set when invalid."""
    try:
        if mode == "all_pages":
            if total_pages <= 0:
                return "", "El PDF no contiene páginas."
            return f"Se crearán {total_pages} archivo(s), uno por cada hoja.", None

        validated = validate_ranges(ranges, total_pages, allow_overlap=False)
        unused = unused_page_numbers(validated, total_pages)
        unused_txt = format_unused_pages(unused)
        extra = f" Sin incluir: {unused_txt}." if unused_txt else ""

        if mode == "per_range":
            labels = ", ".join(f"{r.start}-{r.end}" for r in validated)
            n = len(validated)
            return (
                f"Se crearán {n} archivo(s): páginas {labels}.{extra}",
                None,
            )

        if mode == "per_page_in_ranges":
            total_out = sum(r.end - r.start + 1 for r in validated)
            detail = " + ".join(str(r.end - r.start + 1) for r in validated)
            return (
                f"Se crearán {total_out} archivo(s) ({detail} páginas).{extra}",
                None,
            )

        if mode == "merge_ranges":
            pages = sum(r.end - r.start + 1 for r in validated)
            labels = ", ".join(f"{r.start}-{r.end}" for r in validated)
            return (
                f"Se creará 1 archivo con {pages} página(s) ({labels}).{extra}",
                None,
            )

        return "", f"Modo no reconocido: {mode}"
    except PdfSplitError as exc:
        return "", str(exc)


def split_pdf(
    source_path: Path,
    mode: SplitMode,
    ranges: list[PageRange],
    out_dir: Path,
    base_name: str,
) -> list[Path]:
    source_path = source_path.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    PdfReader, PdfWriter = _pdf_reader_writer()
    reader = PdfReader(str(source_path))
    total = len(reader.pages)
    if total == 0:
        raise PdfSplitError("El PDF no contiene páginas.")

    if mode == "all_pages":
        plan = compute_output_plan(mode, [], total)
    else:
        plan = compute_output_plan(mode, ranges, total)

    outputs: list[Path] = []
    for suffix, page_numbers in plan:
        writer = PdfWriter()
        for page_num in page_numbers:
            writer.add_page(reader.pages[page_num - 1])
        out_path = out_dir / f"{base_name}_{suffix}.pdf"
        with out_path.open("wb") as fh:
            writer.write(fh)
        outputs.append(out_path)
    return outputs
