from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import shutil
import subprocess
import sys
from typing import Iterable

try:
    import win32api  # type: ignore
    import win32print  # type: ignore
except Exception as e:  # noqa: BLE001
    raise RuntimeError(
        "Falta pywin32 para administrar impresoras en Windows. Instala: pip install pywin32"
    ) from e

try:
    from pypdf import PdfReader
except Exception:  # noqa: BLE001
    from PyPDF2 import PdfReader


@dataclass(frozen=True, slots=True)
class PrinterInfo:
    name: str
    is_default: bool
    is_available: bool
    jobs: int
    status_code: int
    status_text: str


@dataclass(frozen=True, slots=True)
class PrintResult:
    printer_name: str
    method: str
    pages: int
    message: str


class PdfPrintError(RuntimeError):
    def __init__(self, code: str, message: str, detail: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or message


def _printer_status_names(status: int) -> list[str]:
    if status == 0:
        return []

    mapping = {
        getattr(win32print, "PRINTER_STATUS_PAUSED", 0): "pausada",
        getattr(win32print, "PRINTER_STATUS_ERROR", 0): "error",
        getattr(win32print, "PRINTER_STATUS_PENDING_DELETION", 0): "pendiente de eliminacion",
        getattr(win32print, "PRINTER_STATUS_PAPER_JAM", 0): "atasco de papel",
        getattr(win32print, "PRINTER_STATUS_PAPER_OUT", 0): "sin papel",
        getattr(win32print, "PRINTER_STATUS_MANUAL_FEED", 0): "alimentacion manual",
        getattr(win32print, "PRINTER_STATUS_PAPER_PROBLEM", 0): "problema de papel",
        getattr(win32print, "PRINTER_STATUS_OFFLINE", 0): "fuera de linea",
        getattr(win32print, "PRINTER_STATUS_IO_ACTIVE", 0): "actividad de E/S",
        getattr(win32print, "PRINTER_STATUS_BUSY", 0): "ocupada",
        getattr(win32print, "PRINTER_STATUS_PRINTING", 0): "imprimiendo",
        getattr(win32print, "PRINTER_STATUS_OUTPUT_BIN_FULL", 0): "bandeja llena",
        getattr(win32print, "PRINTER_STATUS_NOT_AVAILABLE", 0): "no disponible",
        getattr(win32print, "PRINTER_STATUS_WAITING", 0): "esperando",
        getattr(win32print, "PRINTER_STATUS_PROCESSING", 0): "procesando",
        getattr(win32print, "PRINTER_STATUS_INITIALIZING", 0): "inicializando",
        getattr(win32print, "PRINTER_STATUS_WARMING_UP", 0): "calentando",
        getattr(win32print, "PRINTER_STATUS_TONER_LOW", 0): "toner bajo",
        getattr(win32print, "PRINTER_STATUS_NO_TONER", 0): "sin toner",
        getattr(win32print, "PRINTER_STATUS_PAGE_PUNT", 0): "error de pagina",
        getattr(win32print, "PRINTER_STATUS_USER_INTERVENTION", 0): "requiere intervencion",
        getattr(win32print, "PRINTER_STATUS_OUT_OF_MEMORY", 0): "sin memoria",
        getattr(win32print, "PRINTER_STATUS_DOOR_OPEN", 0): "puerta abierta",
        getattr(win32print, "PRINTER_STATUS_SERVER_UNKNOWN", 0): "servidor desconocido",
        getattr(win32print, "PRINTER_STATUS_POWER_SAVE", 0): "ahorro de energia",
    }
    return [label for bit, label in mapping.items() if bit and (status & bit)]


def _severe_printer_status(status: int, attributes: int) -> bool:
    severe_bits = (
        getattr(win32print, "PRINTER_STATUS_PAUSED", 0)
        | getattr(win32print, "PRINTER_STATUS_ERROR", 0)
        | getattr(win32print, "PRINTER_STATUS_PAPER_JAM", 0)
        | getattr(win32print, "PRINTER_STATUS_PAPER_OUT", 0)
        | getattr(win32print, "PRINTER_STATUS_PAPER_PROBLEM", 0)
        | getattr(win32print, "PRINTER_STATUS_OUTPUT_BIN_FULL", 0)
        | getattr(win32print, "PRINTER_STATUS_NOT_AVAILABLE", 0)
        | getattr(win32print, "PRINTER_STATUS_NO_TONER", 0)
        | getattr(win32print, "PRINTER_STATUS_USER_INTERVENTION", 0)
        | getattr(win32print, "PRINTER_STATUS_OUT_OF_MEMORY", 0)
        | getattr(win32print, "PRINTER_STATUS_DOOR_OPEN", 0)
        | getattr(win32print, "PRINTER_STATUS_SERVER_UNKNOWN", 0)
        | getattr(win32print, "PRINTER_STATUS_OFFLINE", 0)
    )
    offline_attr = getattr(win32print, "PRINTER_ATTRIBUTE_WORK_OFFLINE", 0)
    return bool(status & severe_bits) or bool(offline_attr and (attributes & offline_attr))


def _printer_info_from_name(name: str, default_name: str | None) -> PrinterInfo:
    handle = None
    try:
        handle = win32print.OpenPrinter(name)
        info = win32print.GetPrinter(handle, 2)
        status_code = int(info.get("Status") or 0)
        attributes = int(info.get("Attributes") or 0)
        status_names = _printer_status_names(status_code)
        is_available = not _severe_printer_status(status_code, attributes)
        status_text = ", ".join(status_names) if status_names else "lista"
        jobs = int(info.get("cJobs") or 0)
        return PrinterInfo(
            name=name,
            is_default=name == default_name,
            is_available=is_available,
            jobs=jobs,
            status_code=status_code,
            status_text=status_text,
        )
    finally:
        if handle is not None:
            win32print.ClosePrinter(handle)


def list_printers() -> list[PrinterInfo]:
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    default_name = get_default_printer_name(raise_if_missing=False)
    seen: set[str] = set()
    printers: list[PrinterInfo] = []
    for entry in win32print.EnumPrinters(flags, None, 1):
        name = str(entry[2]).strip()
        if not name or name in seen:
            continue
        seen.add(name)
        try:
            printers.append(_printer_info_from_name(name, default_name))
        except Exception:
            printers.append(
                PrinterInfo(
                    name=name,
                    is_default=name == default_name,
                    is_available=True,
                    jobs=0,
                    status_code=0,
                    status_text="estado desconocido",
                )
            )
    printers.sort(key=lambda item: (not item.is_default, item.name.casefold()))
    return printers


def get_default_printer_name(*, raise_if_missing: bool = True) -> str | None:
    try:
        return str(win32print.GetDefaultPrinter()).strip()
    except Exception:
        if raise_if_missing:
            raise PdfPrintError("no_default_printer", "No se encontro una impresora predeterminada.")
        return None


def get_printer_info(printer_name: str) -> PrinterInfo:
    printers = {printer.name: printer for printer in list_printers()}
    printer = printers.get(printer_name)
    if printer is None:
        raise PdfPrintError("printer_missing", f"No se encontro la impresora seleccionada: {printer_name}")
    return printer


def validate_pdf_for_print(pdf_path: Path) -> int:
    if not pdf_path.exists() or not pdf_path.is_file():
        raise PdfPrintError("pdf_missing", "El PDF final no existe o ya no esta disponible.")
    if pdf_path.stat().st_size <= 0:
        raise PdfPrintError("pdf_empty", "El PDF final esta vacio.")

    try:
        reader = PdfReader(str(pdf_path))
    except Exception as exc:  # noqa: BLE001
        raise PdfPrintError("pdf_invalid", "El PDF final parece estar dañado o no se puede leer.", str(exc)) from exc

    if getattr(reader, "is_encrypted", False):
        raise PdfPrintError("pdf_encrypted", "El PDF final esta encriptado y no se puede imprimir.")

    try:
        pages = len(reader.pages)
    except Exception as exc:  # noqa: BLE001
        raise PdfPrintError("pdf_invalid", "El PDF final parece estar dañado o no se puede leer.", str(exc)) from exc

    if pages <= 0:
        raise PdfPrintError("pdf_empty", "El PDF final no contiene paginas para imprimir.")
    return pages


def _find_sumatra() -> str | None:
    bundled_paths = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled_paths.append(Path(meipass) / "vendor" / "SumatraPDF" / "SumatraPDF.exe")

    bundled_paths.append(Path(__file__).resolve().parents[2] / "vendor" / "SumatraPDF" / "SumatraPDF.exe")

    for path in bundled_paths:
        if path.exists():
            return str(path)

    candidates = [
        "SumatraPDF.exe",
        "SumatraPDF",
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
        ("SumatraPDF", "SumatraPDF.exe"),
        ("Programs", "SumatraPDF", "SumatraPDF.exe"),
        ("Programs", "SumatraPDF Portable", "SumatraPDF.exe"),
        ("Programs", "SumatraPDF", "SumatraPDF-64.exe"),
    ]
    for root in roots:
        if not root:
            continue
        for parts in known_paths:
            path = Path(root).joinpath(*parts)
            if path.exists():
                return str(path)
    return None


def _print_with_sumatra(pdf_path: Path, printer_name: str | None) -> str | None:
    sumatra = _find_sumatra()
    if not sumatra:
        return None

    cmd = [sumatra, "-silent"]
    if printer_name:
        cmd += ["-print-to", printer_name]
    else:
        cmd += ["-print-to-default"]
    cmd.append(str(pdf_path))

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise PdfPrintError(
            "print_engine_error",
            "El motor de impresion no pudo procesar el PDF.",
            detail or "SumatraPDF devolvio un codigo de error.",
        )
    return "sumatra"


def _print_with_windows_handler(pdf_path: Path, printer_name: str | None, default_name: str | None) -> str:
    try:
        if printer_name and default_name and printer_name != default_name:
            code = win32api.ShellExecute(0, "printto", str(pdf_path), f'"{printer_name}"', ".", 0)
        elif printer_name:
            code = win32api.ShellExecute(0, "printto", str(pdf_path), f'"{printer_name}"', ".", 0)
        else:
            code = win32api.ShellExecute(0, "print", str(pdf_path), None, ".", 0)
    except Exception as exc:  # noqa: BLE001
        raise PdfPrintError(
            "print_engine_error",
            "Windows no pudo iniciar la impresion del PDF.",
            str(exc),
        ) from exc

    if int(code) <= 32:
        raise PdfPrintError(
            "print_engine_error",
            "Windows no pudo iniciar la impresion del PDF.",
            f"ShellExecute devolvio codigo {code}. Verifica el visor PDF asociado y la impresora.",
        )
    return "windows"


def print_pdf(pdf_path: Path, printer_name: str | None = None) -> PrintResult:
    printers = list_printers()
    if not printers:
        raise PdfPrintError("no_printers", "No hay impresoras instaladas en Windows.")

    default_name = next((printer.name for printer in printers if printer.is_default), None)
    target_name = (printer_name or default_name or "").strip()
    if not target_name:
        raise PdfPrintError("no_default_printer", "No se encontro una impresora predeterminada.")

    printer = next((item for item in printers if item.name == target_name), None)
    if printer is None:
        raise PdfPrintError("printer_missing", f"No se encontro la impresora seleccionada: {target_name}")
    if not printer.is_available:
        raise PdfPrintError(
            "printer_unavailable",
            f"La impresora '{printer.name}' no esta lista para imprimir.",
            printer.status_text,
        )

    pages = validate_pdf_for_print(pdf_path)
    method = _print_with_sumatra(pdf_path, printer.name)
    if method is None:
        method = _print_with_windows_handler(pdf_path, printer.name, default_name)

    return PrintResult(
        printer_name=printer.name,
        method=method,
        pages=pages,
        message=f"PDF enviado a la impresora '{printer.name}'.",
    )


def summarize_printers(printers: Iterable[PrinterInfo]) -> list[str]:
    out: list[str] = []
    for printer in printers:
        parts = [printer.name]
        if printer.is_default:
            parts.append("predeterminada")
        parts.append(printer.status_text)
        if printer.jobs:
            parts.append(f"{printer.jobs} trabajo(s)")
        out.append(" · ".join(parts))
    return out
