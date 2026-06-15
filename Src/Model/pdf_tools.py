"""Herramientas PDF: comprimir, proteger, rotar, marcas de agua, extraccion, etc."""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Literal

from Src.Model.pdf_split import PageRange, get_pdf_page_count, validate_ranges

CompressLevel = Literal["light", "medium", "strong", "super_strong"]
WatermarkPosition = Literal["center", "diagonal", "bottom_right"]


class PdfToolsError(ValueError):
    """Raised when PDF tool parameters or execution fail."""


def _pdf_reader_writer():
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        from PyPDF2 import PdfReader, PdfWriter
    return PdfReader, PdfWriter


def open_reader(path: Path):
    path = path.resolve()
    if not path.is_file():
        raise PdfToolsError(f"No se encontró el PDF: {path}")
    PdfReader, _ = _pdf_reader_writer()
    reader = PdfReader(str(path))
    if getattr(reader, "is_encrypted", False):
        raise PdfToolsError("El PDF está protegido con contraseña.")
    return reader


def get_page_count(path: Path) -> int:
    return get_pdf_page_count(path)


def save_writer(writer, out_path: Path) -> Path:
    out_path = out_path.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as f:
        writer.write(f)
    return out_path


def format_file_size(path: Path | int) -> str:
    if isinstance(path, int):
        size = max(path, 0)
    else:
        size = path.stat().st_size if path.is_file() else 0
    units = ["B", "KB", "MB", "GB"]
    n = float(max(size, 0))
    for u in units:
        if n < 1024.0 or u == units[-1]:
            if u == "B":
                return f"{int(n)} {u}"
            return f"{n:.1f} {u}"
        n /= 1024.0
    return f"{size} B"


def ensure_output_path(input_path: Path, suffix: str, ext: str = ".pdf") -> Path:
    stem = input_path.stem
    candidate = input_path.parent / f"{stem}{suffix}{ext}"
    if not candidate.exists():
        return candidate
    i = 1
    while True:
        candidate = input_path.parent / f"{stem}{suffix} ({i}){ext}"
        if not candidate.exists():
            return candidate
        i += 1


def parse_page_ranges(text: str, total_pages: int, *, allow_overlap: bool = True) -> list[PageRange]:
    raw = (text or "").strip()
    if not raw:
        return [PageRange(1, total_pages)]
    ranges: list[PageRange] = []
    for part in re.split(r"[,;]+", raw):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            start, end = int(a.strip()), int(b.strip())
        else:
            start = end = int(part)
        ranges.append(PageRange(start, end))
    return validate_ranges(ranges, total_pages, allow_overlap=allow_overlap)


def _page_numbers_from_ranges(ranges: list[PageRange] | None, total: int) -> list[int]:
    if not ranges:
        return list(range(1, total + 1))
    pages: list[int] = []
    for r in ranges:
        pages.extend(r.pages())
    return sorted(set(pages))


def extract_page_subset(input_path: Path, output_path: Path, ranges: list[PageRange] | None) -> Path:
    PdfReader, PdfWriter = _pdf_reader_writer()
    reader = open_reader(input_path)
    total = len(reader.pages)
    page_nums = _page_numbers_from_ranges(ranges, total)
    writer = PdfWriter()
    for num in page_nums:
        writer.add_page(reader.pages[num - 1])
    return save_writer(writer, output_path)


def protect_pdf(
    input_path: Path,
    output_path: Path,
    user_password: str,
    *,
    owner_password: str | None = None,
    allow_print: bool = True,
    allow_copy: bool = False,
) -> Path:
    if not (user_password or "").strip():
        raise PdfToolsError("La contraseña no puede estar vacía.")
    PdfReader, PdfWriter = _pdf_reader_writer()
    reader = open_reader(input_path)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    owner = owner_password or user_password
    try:
        writer.encrypt(
            user_password,
            owner,
            use_128bit=True,
            permissions_flag=0b100 if allow_print else 0,
        )
    except TypeError:
        writer.encrypt(user_password, owner)
    return save_writer(writer, output_path)


def rotate_pages(
    input_path: Path,
    output_path: Path,
    ranges: list[PageRange],
    degrees: int,
) -> Path:
    if degrees not in (90, 180, 270):
        raise PdfToolsError("El ángulo debe ser 90, 180 o 270 grados.")
    PdfReader, PdfWriter = _pdf_reader_writer()
    reader = open_reader(input_path)
    total = len(reader.pages)
    validated = validate_ranges(ranges, total, allow_overlap=True)
    target = set()
    for r in validated:
        target.update(r.pages())
    writer = PdfWriter()
    for i, page in enumerate(reader.pages, start=1):
        if i in target:
            page.rotate(degrees)
        writer.add_page(page)
    return save_writer(writer, output_path)


def delete_pages(
    input_path: Path,
    output_path: Path,
    ranges: list[PageRange],
) -> Path:
    PdfReader, PdfWriter = _pdf_reader_writer()
    reader = open_reader(input_path)
    total = len(reader.pages)
    validated = validate_ranges(ranges, total, allow_overlap=True)
    remove = set()
    for r in validated:
        remove.update(r.pages())
    if len(remove) >= total:
        raise PdfToolsError("No puedes eliminar todas las páginas.")
    writer = PdfWriter()
    for i, page in enumerate(reader.pages, start=1):
        if i not in remove:
            writer.add_page(page)
    return save_writer(writer, output_path)


def extract_text_from_pdf(
    input_path: Path,
    *,
    page_numbers: list[int] | None = None,
) -> str:
    try:
        import pdfplumber
    except ImportError as exc:
        raise PdfToolsError("Falta pdfplumber.") from exc

    chunks: list[str] = []
    with pdfplumber.open(str(input_path)) as pdf:
        pages = page_numbers or list(range(1, len(pdf.pages) + 1))
        for num in pages:
            if num < 1 or num > len(pdf.pages):
                continue
            text = pdf.pages[num - 1].extract_text() or ""
            if text.strip():
                chunks.append(f"--- Página {num} ---\n{text}")
    return "\n\n".join(chunks)


def extract_images_from_pdf(
    input_path: Path,
    out_dir: Path,
    *,
    prefix: str = "img",
) -> list[Path]:
    PdfReader, _ = _pdf_reader_writer()
    reader = open_reader(input_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    counter = 0
    for page_i, page in enumerate(reader.pages, start=1):
        images = getattr(page, "images", None)
        if not images:
            continue
        for img in images:
            counter += 1
            name = f"{prefix}_p{page_i:03d}_{counter:03d}.png"
            out_path = out_dir / name
            try:
                data = img.data if hasattr(img, "data") else img
                out_path.write_bytes(data)
                saved.append(out_path)
            except Exception:
                continue
    return saved


def _ghostscript_roots() -> list[Path]:
    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass) / "vendor" / "Ghostscript")
    roots.append(Path(__file__).resolve().parents[2] / "vendor" / "Ghostscript")
    return roots


def _ghostscript_env(gs_exe: Path) -> dict[str, str]:
    env = os.environ.copy()
    gs_root = gs_exe.parent.parent if gs_exe.parent.name.casefold() == "bin" else gs_exe.parent
    dll = gs_root / "bin" / "gsdll64.dll"
    if not dll.is_file():
        dll = gs_root / "bin" / "gsdll32.dll"
    if dll.is_file():
        env["GS_DLL"] = str(dll)
    lib_paths = [
        gs_root / "bin",
        gs_root / "lib",
        gs_root / "Resource",
    ]
    env["GS_LIB"] = ";".join(str(p) for p in lib_paths if p.is_dir())
    return env


def _find_ghostscript() -> str | None:
    for root in _ghostscript_roots():
        for name in ("gswin64c.exe", "gswin32c.exe"):
            candidate = root / "bin" / name
            if candidate.is_file():
                return str(candidate)

    for name in ("gswin64c", "gswin32c", "gs"):
        found = shutil.which(name)
        if found:
            return found

    for root in (
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
    ):
        if not root:
            continue
        gs_base = Path(root) / "gs"
        if not gs_base.is_dir():
            continue
        for version_dir in sorted(gs_base.iterdir(), reverse=True):
            for name in ("gswin64c.exe", "gswin32c.exe"):
                candidate = version_dir / "bin" / name
                if candidate.is_file():
                    return str(candidate)
    return None


def reveal_output_in_explorer(path: Path) -> None:
    """Abre el Explorador de Windows y selecciona el archivo generado."""
    try:
        p = os.path.abspath(str(path))
        if os.path.isfile(p):
            subprocess.Popen(["explorer", "/select,", p])
        elif os.path.isdir(p):
            subprocess.Popen(["explorer", p])
    except Exception:
        pass


def ghostscript_available() -> bool:
    return _find_ghostscript() is not None


_GS_PDFSETTINGS: dict[str, str] = {
    "light": "/printer",
    "medium": "/ebook",
    "strong": "/screen",
}

_GS_LEVELS_NEEDING_GS = frozenset({"medium", "strong", "super_strong"})


def _compress_timeout_seconds(input_path: Path, level: CompressLevel) -> int:
    mb = max(1, input_path.stat().st_size // (1024 * 1024))
    base = 300 if level in ("light", "medium") else 600
    if level == "super_strong":
        base = 900
    return min(7200, max(base, mb * 3))


def _ghostscript_compress_args(level: CompressLevel) -> list[str]:
    if level == "super_strong":
        return [
            "-dPDFSETTINGS=/screen",
            "-dDownsampleColorImages=true",
            "-dDownsampleGrayImages=true",
            "-dDownsampleMonoImages=true",
            "-dColorImageDownsampleType=/Bicubic",
            "-dGrayImageDownsampleType=/Bicubic",
            "-dMonoImageDownsampleType=/Subsample",
            "-dColorImageResolution=50",
            "-dGrayImageResolution=50",
            "-dMonoImageResolution=120",
            "-dEncodeColorImages=true",
            "-dEncodeGrayImages=true",
            "-dAutoFilterColorImages=false",
            "-dAutoFilterGrayImages=false",
            "-dColorImageFilter=/DCTEncode",
            "-dGrayImageFilter=/DCTEncode",
            "-dCompressFonts=true",
            "-dSubsetFonts=true",
        ]
    return [f"-dPDFSETTINGS={_GS_PDFSETTINGS[level]}"]


def _compress_with_ghostscript(
    gs: str,
    input_path: Path,
    output_path: Path,
    level: CompressLevel,
) -> int | None:
    """Comprime con Ghostscript. Devuelve tamaño en bytes o None si falla."""
    cmd = [
        gs,
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.4",
        *_ghostscript_compress_args(level),
        "-dNOPAUSE",
        "-dQUIET",
        "-dBATCH",
        f"-sOutputFile={output_path}",
        str(input_path),
    ]
    gs_path = Path(gs)
    env = _ghostscript_env(gs_path) if gs_path.is_file() else None
    timeout = _compress_timeout_seconds(input_path, level)
    try:
        subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            timeout=timeout,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return None
    if not output_path.is_file():
        return None
    return output_path.stat().st_size


def _compress_with_pypdf(input_path: Path, output_path: Path) -> int | None:
    """Optimiza streams con pypdf. No reduce imágenes de escaneos."""
    PdfReader, PdfWriter = _pdf_reader_writer()
    reader = open_reader(input_path)
    writer = PdfWriter()
    for page in reader.pages:
        if hasattr(page, "compress_content_streams"):
            try:
                page.compress_content_streams()
            except Exception:
                pass
        writer.add_page(page)
    if hasattr(writer, "compress_identical_objects"):
        try:
            writer.compress_identical_objects()
        except Exception:
            pass
    save_writer(writer, output_path)
    if not output_path.is_file():
        return None
    return output_path.stat().st_size


def compress_pdf(
    input_path: Path,
    output_path: Path,
    level: CompressLevel = "light",
) -> tuple[Path, int, int]:
    input_path = input_path.resolve()
    output_path = output_path.resolve()
    before = input_path.stat().st_size
    output_path.parent.mkdir(parents=True, exist_ok=True)

    gs = _find_ghostscript()
    if level in _GS_LEVELS_NEEDING_GS and not gs:
        raise PdfToolsError(
            "Ghostscript no está instalado. Descárgalo de https://ghostscript.com "
            "y reinicia la app para comprimir PDFs escaneados (nivel Medio o superior)."
        )

    best_after = before
    best_tmp: Path | None = None

    def _try(method: str, tmp: Path) -> None:
        nonlocal best_after, best_tmp
        if tmp.exists():
            tmp.unlink()
        size: int | None = None
        if method == "gs" and gs:
            size = _compress_with_ghostscript(gs, input_path, tmp, level)
        elif method == "pypdf":
            size = _compress_with_pypdf(input_path, tmp)
        if size is None:
            if tmp.exists():
                tmp.unlink()
            return
        if size < best_after:
            if best_tmp and best_tmp.exists():
                best_tmp.unlink()
            best_after = size
            best_tmp = tmp
        elif tmp.exists():
            tmp.unlink()

    if gs:
        _try("gs", output_path.with_suffix(".gs.tmp.pdf"))
    if level == "light":
        _try("pypdf", output_path.with_suffix(".pypdf.tmp.pdf"))

    if best_tmp and best_after < before:
        if output_path.exists():
            output_path.unlink()
        best_tmp.replace(output_path)
        return output_path, before, best_after

    if best_tmp and best_tmp.exists():
        best_tmp.unlink()

    if gs:
        hint = (
            "El PDF ya está optimizado o usa imágenes que no se pueden reducir más "
            f"con el nivel «{level}». Prueba un nivel más fuerte."
        )
    elif level == "light":
        hint = (
            "No se pudo reducir el tamaño. Los PDFs escaneados requieren Ghostscript "
            "(https://ghostscript.com); usa nivel Medio o Fuerte tras instalarlo."
        )
    else:
        hint = "No se pudo reducir el tamaño del PDF."
    raise PdfToolsError(hint)


def _make_watermark_pdf_bytes(
    width: float,
    height: float,
    *,
    text: str | None = None,
    image_path: Path | None = None,
    opacity: float = 0.3,
    position: WatermarkPosition = "diagonal",
) -> bytes:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise PdfToolsError("Falta Pillow para marcas de agua.") from exc

    PdfReader, PdfWriter = _pdf_reader_writer()
    try:
        from pypdf import PageObject, Transformation
    except ImportError:
        from PyPDF2 import PageObject, Transformation  # type: ignore

    scale = max(width, height) / 500.0
    img_w = int(width)
    img_h = int(height)
    overlay = Image.new("RGBA", (img_w, img_h), (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)
    alpha = int(max(10, min(255, opacity * 255)))

    if image_path and image_path.is_file():
        wm = Image.open(image_path).convert("RGBA")
        wm.thumbnail((int(img_w * 0.4), int(img_h * 0.4)))
        if wm.mode == "RGBA":
            r, g, b, a = wm.split()
            a = a.point(lambda x: int(x * opacity))
            wm = Image.merge("RGBA", (r, g, b, a))
        x = (img_w - wm.width) // 2
        y = (img_h - wm.height) // 2
        if position == "bottom_right":
            x = img_w - wm.width - 40
            y = img_h - wm.height - 40
        overlay.paste(wm, (x, y), wm)
    elif text:
        font_size = int(48 * scale)
        try:
            font = ImageFont.truetype("arial.ttf", font_size)
        except Exception:
            font = ImageFont.load_default()
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        x = (img_w - tw) // 2
        y = (img_h - th) // 2
        if position == "bottom_right":
            x = img_w - tw - 40
            y = img_h - th - 40
        draw.text((x, y), text, fill=(120, 120, 120, alpha), font=font)
    else:
        raise PdfToolsError("Indica texto o imagen para la marca de agua.")

    if position == "diagonal" and text and not image_path:
        overlay = overlay.rotate(45, expand=False, center=(img_w // 2, img_h // 2))

    buf = io.BytesIO()
    overlay.convert("RGB").save(buf, format="PDF", resolution=72.0)
    return buf.getvalue()


def apply_text_watermark(
    input_path: Path,
    output_path: Path,
    text: str,
    *,
    opacity: float = 0.3,
    position: WatermarkPosition = "diagonal",
    page_numbers: list[int] | None = None,
) -> Path:
    return _apply_watermark(
        input_path, output_path, text=text, opacity=opacity,
        position=position, page_numbers=page_numbers,
    )


def apply_image_watermark(
    input_path: Path,
    output_path: Path,
    image_path: Path,
    *,
    opacity: float = 0.3,
    position: WatermarkPosition = "center",
    page_numbers: list[int] | None = None,
) -> Path:
    return _apply_watermark(
        input_path, output_path, image_path=image_path, opacity=opacity,
        position=position, page_numbers=page_numbers,
    )


def _apply_watermark(
    input_path: Path,
    output_path: Path,
    *,
    text: str | None = None,
    image_path: Path | None = None,
    opacity: float = 0.3,
    position: WatermarkPosition = "diagonal",
    page_numbers: list[int] | None = None,
) -> Path:
    PdfReader, PdfWriter = _pdf_reader_writer()
    reader = open_reader(input_path)
    writer = PdfWriter()
    targets = set(page_numbers) if page_numbers else None

    for i, page in enumerate(reader.pages, start=1):
        if targets is not None and i not in targets:
            writer.add_page(page)
            continue
        box = page.mediabox
        w = float(box.width)
        h = float(box.height)
        wm_bytes = _make_watermark_pdf_bytes(
            w, h, text=text, image_path=image_path,
            opacity=opacity, position=position,
        )
        wm_reader = PdfReader(io.BytesIO(wm_bytes))
        wm_page = wm_reader.pages[0]
        try:
            page.merge_page(wm_page)
        except Exception as exc:
            raise PdfToolsError(f"No se pudo aplicar marca de agua en página {i}: {exc}") from exc
        writer.add_page(page)
    return save_writer(writer, output_path)


def merge_page_subsets(
    items: list[tuple[Path, list[PageRange] | None]],
    output_path: Path,
) -> Path:
    PdfReader, PdfWriter = _pdf_reader_writer()
    writer = PdfWriter()
    for path, ranges in items:
        reader = open_reader(path)
        total = len(reader.pages)
        for num in _page_numbers_from_ranges(ranges, total):
            writer.add_page(reader.pages[num - 1])
    if len(writer.pages) == 0:
        raise PdfToolsError("No hay páginas para unir.")
    return save_writer(writer, output_path)


def is_tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def ocr_pdf(
    input_path: Path,
    output_path: Path,
    *,
    language: str = "spa",
    fast: bool = False,
) -> Path:
    """Run OCR on a scanned PDF (requires Tesseract on PATH)."""
    if not is_tesseract_available():
        raise PdfToolsError(
            "Tesseract OCR no está instalado. Instálalo con: "
            "winget install UB-Mannheim.TesseractOCR "
            "y reinicia la aplicación."
        )
    try:
        import ocrmypdf
    except ImportError as exc:
        raise PdfToolsError(
            "Falta ocrmypdf. Instala dependencias: pip install ocrmypdf"
        ) from exc

    input_path = input_path.resolve()
    output_path = output_path.resolve()
    if not input_path.is_file():
        raise PdfToolsError(f"No se encontró el PDF: {input_path}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict = {
        "language": language or "spa",
        "use_threads": True,
        "progress_bar": False,
    }
    if fast:
        kwargs["optimize"] = 0

    try:
        ocrmypdf.ocr(str(input_path), str(output_path), **kwargs)
    except Exception as exc:
        raise PdfToolsError(f"Error en OCR: {exc}") from exc

    if not output_path.is_file():
        raise PdfToolsError("OCR terminó pero no se generó el archivo de salida.")
    return output_path
