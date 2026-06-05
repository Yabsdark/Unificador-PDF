"""Diálogos Flet para herramientas PDF."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

import flet as ft

from Src.Model.pdf_tools import (
    CompressLevel,
    PdfToolsError,
    WatermarkPosition,
    apply_image_watermark,
    apply_text_watermark,
    compress_pdf,
    delete_pages,
    ensure_output_path,
    extract_images_from_pdf,
    extract_text_from_pdf,
    format_file_size,
    get_page_count,
    parse_page_ranges,
    protect_pdf,
    rotate_pages,
)
from Src.view.ui_theme import (
    DANGER,
    FS_SMALL,
    PRIMARY,
    SUCCESS,
    WARNING,
    get_palette,
    scaled,
)

def _snack(page: ft.Page, msg: str, color: str = SUCCESS, duration: int = 3500) -> None:
    page.show_dialog(ft.SnackBar(ft.Text(msg), bgcolor=color, duration=duration))


def _task_done(page: ft.Page, title: str, detail: str = "") -> None:
    from Src.view.app_flet import _notify_task_done

    _notify_task_done(page, title, detail, success=True)


class PdfToolsDialogs:
    def __init__(
        self,
        page: ft.Page,
        picker,
        log: Callable[[str], None],
        run_thread: Callable[[Callable[[], None], str], None],
        find_item: Callable[[str], dict | None],
        copy_clipboard: Callable[[str], None],
    ):
        self.page = page
        self.picker = picker
        self.log = log
        self.run_thread = run_thread
        self.find_item = find_item
        self.copy_clipboard = copy_clipboard

    def _resolve_pdf(self, item_key: str) -> Path | None:
        it = self.find_item(item_key)
        if it is None or it.get("kind") != "pdf":
            _snack(self.page, "Solo aplica a archivos PDF.", WARNING)
            return None
        path = Path(it["path"]).resolve()
        if not path.is_file():
            _snack(self.page, "No se encontró el PDF en disco.", DANGER)
            return None
        return path

    def show_ocr_stub(self, _item_key: str) -> None:
        _snack(
            self.page,
            "OCR disponible en versión futura (requiere Tesseract + ocrmypdf).",
            WARNING,
        )

    def show_protect_dialog(self, item_key: str) -> None:
        path = self._resolve_pdf(item_key)
        if path is None:
            return
        pwd = ft.TextField(label="Contraseña", password=True, can_reveal_password=True, border_color=get_palette().card_border)
        pwd2 = ft.TextField(label="Confirmar contraseña", password=True, can_reveal_password=True, border_color=get_palette().card_border)
        allow_print = ft.Checkbox(label="Permitir impresión", value=True)
        allow_copy = ft.Checkbox(label="Permitir copiar texto", value=False)

        def _apply(_):
            if (pwd.value or "") != (pwd2.value or ""):
                _snack(self.page, "Las contraseñas no coinciden.", DANGER)
                return
            out_default = ensure_output_path(path, "_protegido")

            def _work():
                try:
                    out = protect_pdf(
                        path, out_default, pwd.value or "",
                        allow_print=bool(allow_print.value),
                        allow_copy=bool(allow_copy.value),
                    )
                    self.log(f"PDF protegido: {out}")
                    _task_done(self.page, "PDF protegido correctamente", out.name)
                except PdfToolsError as exc:
                    self.log(f"Error proteger PDF: {exc}")
                    _snack(self.page, str(exc), DANGER)

            self.page.pop_dialog()
            self.run_thread(_work, "Proteger PDF")

        self._open_dialog(
            f"Proteger con contraseña — {path.name}",
            [pwd, pwd2, allow_print, allow_copy],
            _apply,
        )

    def show_rotate_delete_dialog(self, item_key: str) -> None:
        path = self._resolve_pdf(item_key)
        if path is None:
            return
        try:
            total = get_page_count(path)
        except PdfToolsError as exc:
            _snack(self.page, str(exc), DANGER)
            return

        mode = ["rotate"]
        ranges_field = ft.TextField(
            label="Páginas (ej. 1-3, 5)",
            value="1",
            border_color=get_palette().card_border,
        )
        angle_dd = ft.Dropdown(
            label="Ángulo",
            value="90",
            options=[
                ft.DropdownOption(key="90", text="90°"),
                ft.DropdownOption(key="180", text="180°"),
                ft.DropdownOption(key="270", text="270°"),
            ],
            border_color=get_palette().card_border,
        )
        angle_row = ft.Container(content=angle_dd, visible=True)

        def _on_mode(e):
            mode[0] = e.control.value or "rotate"
            angle_row.visible = mode[0] == "rotate"
            self.page.update()

        def _apply(_):
            try:
                ranges = parse_page_ranges(ranges_field.value or "", total)
            except Exception as exc:
                _snack(self.page, str(exc), DANGER)
                return
            out = ensure_output_path(path, "_editado")

            def _work():
                try:
                    if mode[0] == "delete":
                        result = delete_pages(path, out, ranges)
                    else:
                        result = rotate_pages(path, out, ranges, int(angle_dd.value or 90))
                    self.log(f"PDF editado: {result}")
                    _task_done(self.page, "PDF editado correctamente", result.name)
                except PdfToolsError as exc:
                    self.log(f"Error editar PDF: {exc}")
                    _snack(self.page, str(exc), DANGER)

            self.page.pop_dialog()
            self.run_thread(_work, "Editar PDF")

        self._open_dialog(
            f"Rotar / eliminar páginas — {path.name} ({total} pág.)",
            [
                ft.Text(f"Total de páginas: {total}", size=scaled(FS_SMALL), color=get_palette().text_sub),
                ft.RadioGroup(
                    value="rotate",
                    on_change=_on_mode,
                    content=ft.Column([
                        ft.Radio(value="rotate", label="Rotar páginas"),
                        ft.Radio(value="delete", label="Eliminar páginas"),
                    ]),
                ),
                ranges_field,
                angle_row,
            ],
            _apply,
        )

    def show_compress_dialog(self, item_key: str) -> None:
        path = self._resolve_pdf(item_key)
        if path is None:
            return
        level_holder = ["medium"]
        size_label = ft.Text(f"Tamaño actual: {format_file_size(path)}", size=scaled(FS_SMALL), color=get_palette().text_sub)

        def _apply(_):
            out = ensure_output_path(path, "_comprimido")
            level = level_holder[0]

            def _work():
                try:
                    result, before, after = compress_pdf(path, out, level)  # type: ignore[arg-type]
                    pct = int((1 - after / before) * 100) if before else 0
                    self.log(
                        f"Comprimido: {result.name} — "
                        f"{format_file_size(path)} → {format_file_size(result)} ({pct}% menos)"
                    )
                    _task_done(
                        self.page,
                        "PDF comprimido correctamente",
                        f"{pct}% menos peso — {result.name}",
                    )
                except PdfToolsError as exc:
                    self.log(f"Error comprimir: {exc}")
                    _snack(self.page, str(exc), DANGER)

            self.page.pop_dialog()
            self.run_thread(_work, "Comprimir PDF")

        self._open_dialog(
            f"Comprimir PDF — {path.name}",
            [
                size_label,
                ft.Text(
                    "Los escaneos solo se reducen con Ghostscript (nivel Medio/Fuerte). "
                    "Si el resultado no baja de tamaño, no se guarda un archivo más grande.",
                    size=scaled(FS_SMALL),
                    color=get_palette().text_sub,
                ),
                ft.RadioGroup(
                    value="medium",
                    on_change=lambda e: level_holder.__setitem__(0, e.control.value or "medium"),
                    content=ft.Column([
                        ft.Radio(
                            value="light",
                            label="Ligera — optimiza texto (no reduce fotos/escaneos)",
                        ),
                        ft.Radio(
                            value="medium",
                            label="Media — Ghostscript /ebook (recomendado para escaneos)",
                        ),
                        ft.Radio(
                            value="strong",
                            label="Fuerte — Ghostscript /screen (máxima compresión)",
                        ),
                    ]),
                ),
            ],
            _apply,
        )

    def show_watermark_dialog(self, item_key: str) -> None:
        path = self._resolve_pdf(item_key)
        if path is None:
            return
        wm_type = ["text"]
        text_field = ft.TextField(label="Texto", value="CONFIDENCIAL", border_color=get_palette().card_border)
        image_path_holder: list[str | None] = [None]
        image_lbl = ft.Text("Sin imagen seleccionada", size=scaled(FS_SMALL), color=get_palette().text_sub)
        opacity_slider = ft.Slider(min=10, max=100, value=30, divisions=9, label="{value}%")
        position_dd = ft.Dropdown(
            label="Posición",
            value="diagonal",
            options=[
                ft.DropdownOption(key="center", text="Centro"),
                ft.DropdownOption(key="diagonal", text="Diagonal"),
                ft.DropdownOption(key="bottom_right", text="Esquina inferior derecha"),
            ],
            border_color=get_palette().card_border,
        )
        pages_field = ft.TextField(
            label="Páginas (vacío = todas)",
            border_color=get_palette().card_border,
        )
        text_block = ft.Container(content=text_field, visible=True)
        image_block = ft.Container(
            content=ft.Row([
                ft.Button(
                    content="Elegir imagen",
                    on_click=lambda _: self.picker.pick_files(
                        lambda e: _on_image(e),
                        allowed_extensions=["png", "jpg", "jpeg", "webp"],
                        allow_multiple=False,
                    ),
                ),
                image_lbl,
            ]),
            visible=False,
        )

        def _on_image(e):
            files = getattr(e, "files", None) or []
            if files:
                image_path_holder[0] = files[0].path
                image_lbl.value = os.path.basename(files[0].path)
                self.page.update()

        def _on_type(e):
            wm_type[0] = e.control.value or "text"
            text_block.visible = wm_type[0] == "text"
            image_block.visible = wm_type[0] == "image"
            self.page.update()

        def _apply(_):
            try:
                total = get_page_count(path)
                ranges = parse_page_ranges(pages_field.value or "", total) if (pages_field.value or "").strip() else None
                page_nums = None
                if ranges:
                    page_nums = sorted({p for r in ranges for p in r.pages()})
            except Exception as exc:
                _snack(self.page, str(exc), DANGER)
                return
            out = ensure_output_path(path, "_marca")
            opacity = (opacity_slider.value or 30) / 100.0
            pos = (position_dd.value or "diagonal")  # type: ignore[assignment]

            def _work():
                try:
                    if wm_type[0] == "image":
                        if not image_path_holder[0]:
                            raise PdfToolsError("Selecciona una imagen.")
                        result = apply_image_watermark(
                            path, out, Path(image_path_holder[0]),
                            opacity=opacity, position=pos, page_numbers=page_nums,
                        )
                    else:
                        result = apply_text_watermark(
                            path, out, text_field.value or "CONFIDENCIAL",
                            opacity=opacity, position=pos, page_numbers=page_nums,
                        )
                    self.log(f"Marca de agua aplicada: {result}")
                    _task_done(self.page, "Marca de agua aplicada", result.name)
                except PdfToolsError as exc:
                    self.log(f"Error marca de agua: {exc}")
                    _snack(self.page, str(exc), DANGER)

            self.page.pop_dialog()
            self.run_thread(_work, "Marca de agua")

        self._open_dialog(
            f"Marca de agua — {path.name}",
            [
                ft.RadioGroup(
                    value="text",
                    on_change=_on_type,
                    content=ft.Column([
                        ft.Radio(value="text", label="Texto"),
                        ft.Radio(value="image", label="Imagen"),
                    ]),
                ),
                text_block,
                image_block,
                opacity_slider,
                position_dd,
                pages_field,
            ],
            _apply,
        )

    def show_extract_text_dialog(self, item_key: str) -> None:
        path = self._resolve_pdf(item_key)
        if path is None:
            return
        pages_field = ft.TextField(label="Páginas (vacío = todas)", border_color=get_palette().card_border)
        result_preview = ft.TextField(
            label="Vista previa",
            multiline=True,
            min_lines=4,
            max_lines=8,
            read_only=True,
            border_color=get_palette().card_border,
        )
        extracted_holder: list[str] = [""]

        def _preview(_):
            try:
                total = get_page_count(path)
                nums = None
                if (pages_field.value or "").strip():
                    ranges = parse_page_ranges(pages_field.value or "", total)
                    nums = sorted({p for r in ranges for p in r.pages()})
                text = extract_text_from_pdf(path, page_numbers=nums)
                extracted_holder[0] = text
                result_preview.value = text[:2000] + ("..." if len(text) > 2000 else "")
                self.page.update()
            except Exception as exc:
                _snack(self.page, str(exc), DANGER)

        def _copy(_):
            if extracted_holder[0]:
                try:
                    self.copy_clipboard(extracted_holder[0])
                    _snack(self.page, "Texto copiado.")
                except Exception as exc:
                    _snack(self.page, str(exc), DANGER)
            else:
                _preview(None)
                if extracted_holder[0]:
                    try:
                        self.copy_clipboard(extracted_holder[0])
                        _snack(self.page, "Texto copiado.")
                    except Exception as exc:
                        _snack(self.page, str(exc), DANGER)

        def _save(_):
            self.page.pop_dialog()
            self.picker.save_file(
                lambda e: _do_save(e.path),
                file_name=f"{path.stem}_texto.txt",
                allowed_extensions=["txt"],
            )

        def _do_save(out_path: str | None):
            if not out_path:
                return
            try:
                total = get_page_count(path)
                ranges = parse_page_ranges(pages_field.value or "", total) if (pages_field.value or "").strip() else None
                nums = sorted({p for r in (ranges or []) for p in r.pages()}) if ranges else None
                text = extracted_holder[0] or extract_text_from_pdf(path, page_numbers=nums)
                Path(out_path).write_text(text, encoding="utf-8")
                self.log(f"Texto extraído guardado: {out_path}")
                _task_done(self.page, "Texto extraído guardado", os.path.basename(out_path))
            except Exception as exc:
                _snack(self.page, str(exc), DANGER)

        self._open_dialog(
            f"Extraer texto — {path.name}",
            [pages_field, ft.Button(content="Vista previa", on_click=_preview), result_preview],
            _save,
            extra_actions=[
                ft.TextButton(content="Copiar", on_click=_copy),
            ],
        )

    def show_extract_images_dialog(self, item_key: str) -> None:
        path = self._resolve_pdf(item_key)
        if path is None:
            return
        prefix_field = ft.TextField(label="Prefijo de archivo", value="img", border_color=get_palette().card_border)

        def _apply(_):
            self.page.pop_dialog()
            self.picker.pick_dir(lambda e: _do_extract(e.path))

        def _do_extract(out_dir: str | None):
            if not out_dir:
                return

            def _work():
                try:
                    saved = extract_images_from_pdf(
                        path, Path(out_dir), prefix=prefix_field.value or "img",
                    )
                    if not saved:
                        self.log("No se encontraron imágenes embebidas en el PDF.")
                        _snack(self.page, "Sin imágenes embebidas.", WARNING)
                    else:
                        self.log(f"Extraídas {len(saved)} imagen(es) en {out_dir}")
                        _task_done(
                            self.page,
                            "Imágenes extraídas",
                            f"{len(saved)} imagen(es) en {os.path.basename(out_dir)}",
                        )
                except PdfToolsError as exc:
                    self.log(f"Error extraer imágenes: {exc}")
                    _snack(self.page, str(exc), DANGER)

            self.run_thread(_work, "Extraer imágenes")

        self._open_dialog(
            f"Extraer imágenes — {path.name}",
            [prefix_field, ft.Text("Se guardarán como PNG en la carpeta elegida.", size=scaled(FS_SMALL), color=get_palette().text_sub)],
            _apply,
        )

    def show_page_ranges_dialog(self, item_key: str, on_saved: Callable[[str], None]) -> None:
        """B.3: definir rangos de páginas para unir en merge manual."""
        path = self._resolve_pdf(item_key)
        if path is None:
            return
        it = self.find_item(item_key)
        current = (it or {}).get("page_ranges") or ""
        try:
            total = get_page_count(path)
        except PdfToolsError as exc:
            _snack(self.page, str(exc), DANGER)
            return
        field = ft.TextField(
            label=f"Páginas a incluir al unir (1-{total}, vacío = todas)",
            value=current,
            border_color=get_palette().card_border,
        )

        def _apply(_):
            raw = (field.value or "").strip()
            if raw:
                try:
                    parse_page_ranges(raw, total)
                except Exception as exc:
                    _snack(self.page, str(exc), DANGER)
                    return
            on_saved(raw)
            self.page.pop_dialog()
            _task_done(self.page, "Rangos de páginas guardados", path.name)

        self._open_dialog(
            f"Páginas al unir — {path.name}",
            [field],
            _apply,
        )

    def _open_dialog(
        self,
        title: str,
        body: list[ft.Control],
        on_confirm,
        *,
        extra_actions: list[ft.Control] | None = None,
    ) -> None:
        p = get_palette()
        actions = list(extra_actions or [])
        actions.append(
            ft.Button(
                content="Aplicar",
                bgcolor=PRIMARY,
                color="#FFFFFF",
                on_click=on_confirm,
            )
        )
        dlg = ft.AlertDialog(
            title=ft.Text(title, size=14, weight=ft.FontWeight.BOLD, color=get_palette().text_main),
            content=ft.Container(
                content=ft.Column(body, spacing=10, tight=True, scroll=ft.ScrollMode.AUTO),
                width=420,
            ),
            bgcolor=p.card_bg,
            actions=actions,
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self.page.show_dialog(dlg)
