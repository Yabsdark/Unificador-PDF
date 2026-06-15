"""Convert PDF files to Word (.docx) via pdf2docx or Word COM fallback."""
from __future__ import annotations

import concurrent.futures
from pathlib import Path
from typing import Callable

LogFn = Callable[[str], None]

# wdFormatXMLDocument
_WD_FORMAT_DOCX = 12
# wdAlertsNone — evita cuadros de diálogo que bloquean COM en segundo plano
_WD_ALERTS_NONE = 0
_WORD_COM_TIMEOUT_SEC = 90


class PdfToWordError(RuntimeError):
    """Raised when PDF to Word conversion fails."""


def is_word_available() -> bool:
    """Return True if Microsoft Word COM automation is usable."""
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except Exception:
        return False

    pythoncom.CoInitialize()
    word = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        return word is not None
    except Exception:
        return False
    finally:
        try:
            if word is not None:
                word.DisplayAlerts = _WD_ALERTS_NONE
                word.Quit(SaveChanges=False)
        except Exception:
            pass
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def _word_com_convert(pdf_path: Path, out_path: Path) -> None:
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except Exception as exc:
        raise PdfToWordError(
            "Falta pywin32 para usar Word. Instala: pip install pywin32"
        ) from exc

    out_path.parent.mkdir(parents=True, exist_ok=True)
    pythoncom.CoInitialize()
    word = None
    doc = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = _WD_ALERTS_NONE
        word.ScreenUpdating = False
        doc = word.Documents.Open(
            str(pdf_path.resolve()),
            ConfirmConversions=False,
            ReadOnly=True,
            AddToRecentFiles=False,
            Visible=False,
            NoEncodingDialog=True,
        )
        doc.SaveAs2(str(out_path.resolve()), FileFormat=_WD_FORMAT_DOCX)
    finally:
        try:
            if doc is not None:
                doc.Close(SaveChanges=False)
        except Exception:
            pass
        try:
            if word is not None:
                word.DisplayAlerts = _WD_ALERTS_NONE
                word.Quit(SaveChanges=False)
        except Exception:
            pass
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def _convert_via_word_com(pdf_path: Path, out_path: Path) -> None:
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_word_com_convert, pdf_path, out_path)
        try:
            future.result(timeout=_WORD_COM_TIMEOUT_SEC)
        except concurrent.futures.TimeoutError as exc:
            raise PdfToWordError(
                "Microsoft Word no respondió a tiempo. Suele pasar si Word muestra un "
                "diálogo oculto o la impresora predeterminada tiene error en la cola. "
                "Cierra Word, vacía la cola de impresión e inténtalo de nuevo."
            ) from exc


def _convert_via_pdf2docx(pdf_path: Path, out_path: Path) -> None:
    try:
        from pdf2docx import Converter
    except ImportError as exc:
        raise PdfToWordError(
            "Falta pdf2docx. Instala dependencias: pip install pdf2docx"
        ) from exc

    out_path.parent.mkdir(parents=True, exist_ok=True)
    converter = Converter(str(pdf_path.resolve()))
    try:
        converter.convert(str(out_path.resolve()))
    finally:
        converter.close()


def convert_pdf_to_word(
    pdf_path: Path,
    out_path: Path,
    log: LogFn | None = None,
) -> Path:
    """Convert *pdf_path* to *out_path* (.docx). pdf2docx first, then Word COM."""
    pdf_path = pdf_path.resolve()
    out_path = out_path.resolve()

    if not pdf_path.is_file():
        raise PdfToWordError(f"No se encontró el PDF: {pdf_path}")
    if pdf_path.suffix.lower() != ".pdf":
        raise PdfToWordError("El archivo de entrada debe ser un PDF.")
    if out_path.suffix.lower() != ".docx":
        raise PdfToWordError("La salida debe ser un archivo .docx.")

    def _log(msg: str) -> None:
        if log:
            log(msg)

    errors: list[str] = []

    _log("Convirtiendo con pdf2docx…")
    try:
        _convert_via_pdf2docx(pdf_path, out_path)
        if out_path.is_file() and out_path.stat().st_size > 0:
            _log(f"pdf2docx: guardado {out_path.name}")
            return out_path
        errors.append("pdf2docx no generó un archivo válido.")
    except Exception as exc:
        errors.append(f"pdf2docx: {exc}")

    if is_word_available():
        _log("Intentando con Microsoft Word (puede tardar; no uses Word en paralelo)…")
        try:
            _convert_via_word_com(pdf_path, out_path)
            if out_path.is_file() and out_path.stat().st_size > 0:
                _log(f"Word: guardado {out_path.name}")
                return out_path
            errors.append("Word no generó un archivo válido.")
        except PdfToWordError as exc:
            errors.append(str(exc))
        except Exception as exc:
            errors.append(f"Word: {exc}")
    else:
        errors.append("Microsoft Word no está disponible.")

    detail = "; ".join(errors) if errors else "motivo desconocido"
    raise PdfToWordError(
        f"No se pudo convertir a Word ({detail}). "
        "Prueba con un PDF con texto seleccionable; los escaneados pueden necesitar OCR antes."
    )
