"""
Unificador de PDFs — interfaz Flet (Material Design 3, animaciones fluidas).
"""
from __future__ import annotations

import os
import platform
import queue
import re
import hashlib
import subprocess
import sys
import tempfile
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Callable

import flet as ft

# ---------------------------------------------------------------------------
# Path bootstrap
# ---------------------------------------------------------------------------

def _ensure_src_importable() -> None:
    here = Path(__file__).resolve()
    src_dir = here.parents[1]
    root_dir = src_dir.parent
    for p in (str(root_dir), str(src_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)

_ensure_src_importable()

from Src.Model.license_guard import (
    clear_installed_license,
    describe_installed_license,
    get_machine_request_code,
    get_product_name,
    install_license_token,
    load_installed_license,
)
from Src.Model.pdf_print import PdfPrintError, list_printers, print_pdf, validate_pdf_for_print
from Src.Model.app_config import AppSettings, load_settings, save_settings
from Src.Model.update_checker import fetch_update_info, is_newer
from Src.config.app_version import APP_VERSION, APP_VERSION_SHORT, PRODUCT_NAME, UPDATE_MANIFEST_URL
from Src.view.pdf_tools_ui import PdfToolsDialogs
from Src.view.welcome_screen import WelcomeScreen
from Src.view.ui_theme import (
    ACCENT,
    DANGER,
    FS_BODY,
    FS_MICRO,
    FS_SMALL,
    FS_TITLE,
    GROUP_COLORS,
    ICON_COLOR,
    PRIMARY,
    SECONDARY,
    SUCCESS,
    WARNING,
    get_palette,
    init_from_settings,
    scaled,
    set_font_scale,
    set_theme_mode,
)

# Alias mutables sincronizados con get_palette() — ver _sync_palette_aliases()
SURFACE = "#FAFAFA"
CARD_BG = "#FFFFFF"
CARD_BORDER = "#E0E0E0"
LOG_BG = "#F5F5F5"
TEXT_MAIN = "#212121"
TEXT_SUB = "#616161"


def _group_color(g: int) -> str:
    return GROUP_COLORS[(g - 1) % len(GROUP_COLORS)]


def _sync_palette_aliases() -> None:
    global SURFACE, CARD_BG, CARD_BORDER, LOG_BG, TEXT_MAIN, TEXT_SUB
    p = get_palette()
    SURFACE = p.surface
    CARD_BG = p.card_bg
    CARD_BORDER = p.card_border
    LOG_BG = p.log_bg
    TEXT_MAIN = p.text_main
    TEXT_SUB = p.text_sub


def _apply_theme_from_settings(page: ft.Page, settings: AppSettings) -> None:
    init_from_settings(settings.theme_mode or "light", float(settings.font_scale or 1.0))
    _sync_palette_aliases()
    page.theme_mode = (
        ft.ThemeMode.DARK if (settings.theme_mode or "light") == "dark" else ft.ThemeMode.LIGHT
    )
    page.bgcolor = get_palette().surface


def _notify_task_done(
    page: ft.Page,
    title: str,
    detail: str = "",
    *,
    success: bool = True,
) -> None:
    color = SUCCESS if success else (WARNING if "error" not in title.lower() else DANGER)
    body = title if not detail else f"{title}\n{detail}"
    _snack(page, body, color=color, duration=5000)

# ---------------------------------------------------------------------------
# Utility — natural sort
# ---------------------------------------------------------------------------

def _natural_key(s: str):
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", s)]

def _list_pdfs(folder: str) -> list[str]:
    if not os.path.isdir(folder):
        return []
    files = [f for f in os.listdir(folder) if f.lower().endswith(".pdf")]
    files.sort(key=_natural_key)
    return [os.path.join(folder, f) for f in files]

def _find_subfolder(parent: str, name: str) -> str | None:
    if not os.path.isdir(parent):
        return None
    for n in os.listdir(parent):
        p = os.path.join(parent, n)
        if os.path.isdir(p) and n.casefold() == name.casefold():
            return p
    return None

def _unique_output_path(out_dir: str, base: str) -> str:
    c = os.path.join(out_dir, f"{base}.pdf")
    if not os.path.exists(c):
        return c
    i = 1
    while True:
        c = os.path.join(out_dir, f"{base} ({i}).pdf")
        if not os.path.exists(c):
            return c
        i += 1

def _unique_xlsx_path(out_dir: str, base: str) -> str:
    c = os.path.join(out_dir, f"{base}.xlsx")
    if not os.path.exists(c):
        return c
    i = 1
    while True:
        c = os.path.join(out_dir, f"{base} ({i}).xlsx")
        if not os.path.exists(c):
            return c
        i += 1

def _unique_docx_path(out_dir: str, base: str) -> str:
    c = os.path.join(out_dir, f"{base}.docx")
    if not os.path.exists(c):
        return c
    i = 1
    while True:
        c = os.path.join(out_dir, f"{base} ({i}).docx")
        if not os.path.exists(c):
            return c
        i += 1

def _safe_filename(s: str) -> str:
    bad = '<>:"/\\|?*'
    out = "".join("_" if (ord(c) < 32 or c in bad) else c for c in (s or "").strip())
    return out.strip(".")[:80]

# ---------------------------------------------------------------------------
# Ingresos merge (inline, no external deps beyond pypdf)
# ---------------------------------------------------------------------------

ORDER_SUBFOLDERS = ["complemento", "evidencia", "cfdi"]

def merge_for_main_folder(main_folder: str, output_dir: str,
                          log: Callable, overwrite: bool = False) -> str | None:
    try:
        from pypdf import PdfMerger
    except ImportError:
        from PyPDF2 import PdfMerger

    main_folder = os.path.abspath(main_folder)
    base = os.path.basename(main_folder.rstrip("\\/"))
    log(f"\n📁 Procesando: {base}")
    merger = PdfMerger()
    total = 0
    for sub in ORDER_SUBFOLDERS:
        subpath = _find_subfolder(main_folder, sub)
        if not subpath:
            log(f"  ⚠️  Sin carpeta '{sub}'"); continue
        pdfs = _list_pdfs(subpath)
        if not pdfs:
            log(f"  ℹ️  '{sub}' sin PDFs"); continue
        log(f"  ✅ '{sub}': {len(pdfs)} PDF(s)")
        for pdf in pdfs:
            try:
                merger.append(pdf)
                total += 1
                log(f"     + {os.path.basename(pdf)}")
            except Exception as e:
                log(f"     ❌ {os.path.basename(pdf)}: {e}")
    if total == 0:
        try: merger.close()
        except Exception: pass
        log(f"  ❌ Sin PDFs para unir en {base}"); return None
    os.makedirs(output_dir, exist_ok=True)
    out = os.path.join(output_dir, f"{base}.pdf") if overwrite else _unique_output_path(output_dir, base)
    try:
        merger.write(out); merger.close()
        log(f"  🎉 Generado: {out}"); return out
    except Exception as e:
        try: merger.close()
        except Exception: pass
        log(f"  ❌ Error generando PDF: {e}"); return None

# ---------------------------------------------------------------------------
# Shared UI helpers
# ---------------------------------------------------------------------------

def _divider() -> ft.Divider:
    return ft.Divider(height=1, color="#E0E0E0")

def _section_title(text: str) -> ft.Text:
    return ft.Text(text, size=scaled(FS_BODY), weight=ft.FontWeight.BOLD, color=TEXT_MAIN)

def _section_hint(text: str) -> ft.Text:
    return ft.Text(text, size=scaled(FS_SMALL), color=TEXT_SUB)

def _micro_hint(text: str) -> ft.Text:
    return ft.Text(text, size=scaled(FS_MICRO), color=get_palette().text_muted)

def _split_mode_option(value: str, label: str, hint: str) -> ft.Column:
    return ft.Column([
        ft.Radio(value=value, label=label),
        ft.Container(
            content=_micro_hint(hint),
            padding=ft.Padding.only(left=36, bottom=4),
        ),
    ], spacing=0, tight=True)

def _card(*controls, padding: int = 16) -> ft.Container:
    return ft.Container(
        content=ft.Column(list(controls), spacing=8, tight=True),
        bgcolor=CARD_BG,
        border=ft.Border.all(1, CARD_BORDER),
        border_radius=12,
        padding=padding,
        animate=ft.Animation(200, ft.AnimationCurve.EASE_IN_OUT),
    )

def _metric_card(label_ctl: ft.Text, value_ctl: ft.Text) -> ft.Container:
    return ft.Container(
        content=ft.Column([label_ctl, value_ctl], spacing=3, tight=True),
        bgcolor=get_palette().metric_bg,
        border=ft.Border.all(1, get_palette().metric_border),
        border_radius=14,
        padding=ft.Padding.symmetric(horizontal=14, vertical=12),
        width=180,
    )

def _step_card(step: int, title: str, description: str,
               *controls: ft.Control, accent: str = PRIMARY) -> ft.Container:
    return ft.Container(
        content=ft.Column([
            ft.Container(height=4, bgcolor=accent, border_radius=99),
            ft.Row([
                ft.Container(
                    content=ft.Text(f"{step:02d}", size=13,
                                    weight=ft.FontWeight.BOLD, color=accent),
                    width=38,
                    height=38,
                    border_radius=19,
                    bgcolor="#EFF6FF",
                    alignment=ft.Alignment(0, 0),
                ),
                ft.Column([
                    ft.Text(title, size=15, weight=ft.FontWeight.BOLD, color=TEXT_MAIN),
                    ft.Text(description, size=12, color=TEXT_SUB),
                ], spacing=3, expand=True),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.START),
            *controls,
        ], spacing=12),
        bgcolor=CARD_BG,
        border=ft.Border.all(1, CARD_BORDER),
        border_radius=16,
        padding=18,
        animate=ft.Animation(200, ft.AnimationCurve.EASE_IN_OUT),
    )

def _chip_badge(text: str, color: str, bg: str) -> ft.Container:
    return ft.Container(
        content=ft.Text(text, size=11, weight=ft.FontWeight.BOLD, color=color),
        bgcolor=bg, border_radius=6,
        padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        border=ft.Border.all(1, color),
    )

def _icon_btn(icon: str, tooltip: str, on_click, color: str = PRIMARY) -> ft.IconButton:
    return ft.IconButton(
        icon=icon, tooltip=tooltip, icon_color=color,
        icon_size=20, on_click=on_click,
        style=ft.ButtonStyle(animation_duration=150),
    )


def _copy_text_to_clipboard(text: str) -> None:
    if sys.platform.startswith("win"):
        result = subprocess.run(
            ["cmd", "/c", "clip"],
            input=text or "",
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            return
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(detail or "No se pudo copiar al portapapeles.")

    raise RuntimeError("No hay soporte de portapapeles configurado para esta plataforma.")

def _primary_btn(text: str, on_click, icon: str | None = None,
                 bgcolor: str = PRIMARY) -> ft.Button:
    return ft.Button(
        content=text, icon=icon, on_click=on_click,
        bgcolor=bgcolor, color="#FFFFFF",
        style=ft.ButtonStyle(
            animation_duration=200,
            shape=ft.RoundedRectangleBorder(radius=8),
        ),
    )

def _outline_btn(text: str, on_click, icon: str | None = None,
                 color: str = PRIMARY) -> ft.Button:
    return ft.Button(
        content=text, icon=icon, on_click=on_click,
        bgcolor="transparent",
        style=ft.ButtonStyle(
            color=color,
            animation_duration=200,
            shape=ft.RoundedRectangleBorder(radius=8),
            side=ft.BorderSide(width=1, color=color),
        ),
    )

# ---------------------------------------------------------------------------
# File-picker wrapper (Flet FilePicker)
# ---------------------------------------------------------------------------

class Picker:
    """Thin wrapper around ft.FilePicker (Flet 0.82 synchronous API).

    In Flet 0.82 FilePicker methods are coroutines — they must be awaited on
    the Flet event loop.  We use page.run_task() to schedule them so the UI
    stays responsive, then call the (synchronous) callback with a small result
    shim that exposes the same .path / .files interface callers already expect.
    """

    def __init__(self, page: ft.Page):
        self.page = page
        # FilePicker is a Service in Flet 0.82 — it auto-registers via Service.init()
        # (which calls context.page._services.register_service(self) via __post_init__)
        # No manual registration needed; doing so would double-register and break rendering.
        self._file_picker = ft.FilePicker()
        self._dir_picker  = ft.FilePicker()
        self._save_picker = ft.FilePicker()

    # --- internal shim objects so callers keep using e.path / e.files --------

    class _DirResult:
        def __init__(self, path: str | None): self.path = path

    class _FilesResult:
        def __init__(self, files): self.files = files

    # --- public API ----------------------------------------------------------

    def pick_files(self, callback: Callable, allowed_extensions: list[str] | None = None,
                   allow_multiple: bool = True) -> None:
        async def _task():
            result = await self._file_picker.pick_files(
                allow_multiple=allow_multiple,
                allowed_extensions=allowed_extensions,
            )
            callback(Picker._FilesResult(result or []))
        self.page.run_task(_task)

    def pick_dir(self, callback: Callable) -> None:
        async def _task():
            path = await self._dir_picker.get_directory_path()
            callback(Picker._DirResult(path))
        self.page.run_task(_task)

    def save_file(self, callback: Callable, file_name: str = "output.pdf",
                  allowed_extensions: list[str] | None = None) -> None:
        exts = allowed_extensions or ["pdf"]
        async def _task():
            path = await self._save_picker.save_file(
                file_name=file_name, allowed_extensions=exts,
            )
            callback(Picker._DirResult(path))
        self.page.run_task(_task)

# ---------------------------------------------------------------------------
# SnackBar helper
# ---------------------------------------------------------------------------

def _snack(page: ft.Page, msg: str, color: str = SUCCESS, duration: int = 3500) -> None:
    page.show_dialog(ft.SnackBar(
        content=ft.Text(msg, color="#FFFFFF", size=scaled(FS_SMALL)),
        bgcolor=color,
        duration=duration,
        show_close_icon=True,
        open=True,
    ))

# ---------------------------------------------------------------------------
# ConfirmDialog
# ---------------------------------------------------------------------------

def _confirm(page: ft.Page, title: str, message: str,
             on_yes: Callable, on_no: Callable | None = None) -> None:
    def _close(cb):
        page.pop_dialog()
        if cb:
            cb()
    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text(title, weight=ft.FontWeight.BOLD),
        content=ft.Text(message),
        actions=[
            ft.TextButton("Sí", on_click=lambda _: _close(on_yes)),
            ft.TextButton("No", on_click=lambda _: _close(on_no)),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )
    page.show_dialog(dlg)

# ===========================================================================
#  TAB: INGRESOS
# ===========================================================================

class IngresosTab:
    def __init__(self, page: ft.Page, picker: Picker, log_fn: Callable,
                 on_change: Callable[[], None] | None = None):
        self.page = page
        self.picker = picker
        self.log = log_fn
        self.on_change = on_change
        self.folder_list: list[str] = []
        self._use_same_dir = True
        self._output_dir = ""
        self._build()

    def _notify_changed(self):
        if self.on_change:
            self.on_change()

    # --- build ---------------------------------------------------------------

    def _build(self):
        # Folder list
        self._list_view = ft.ListView(spacing=4, height=200, auto_scroll=False)
        self._list_empty = ft.Container(
            content=ft.Column([
                ft.Icon(ft.Icons.FOLDER_OPEN_OUTLINED, size=40, color="#BDBDBD"),
                ft.Text("Sin carpetas agregadas", color="#9E9E9E"),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8),
            alignment=ft.Alignment(0, 0), height=160,
            animate_opacity=ft.Animation(300),
        )

        folder_area = ft.Container(
            content=ft.Stack([self._list_empty, self._list_view]),
            bgcolor=LOG_BG, border_radius=8,
            border=ft.Border.all(1, CARD_BORDER),
            padding=8, height=200,
        )

        folder_btns = ft.Row([
            _primary_btn("Agregar carpeta", self._on_add_folder,
                         icon=ft.Icons.ADD_CIRCLE_OUTLINE),
            _outline_btn("Cargar desde raíz", self._on_load_root,
                         icon=ft.Icons.FOLDER_SPECIAL),
            _outline_btn("Quitar selec.", self._on_remove_sel,
                         icon=ft.Icons.REMOVE_CIRCLE_OUTLINE, color=DANGER),
            _outline_btn("Limpiar", self._on_clear,
                         icon=ft.Icons.DELETE_SWEEP, color=WARNING),
        ], wrap=True, spacing=8)

        # Output
        self._out_dir_field = ft.TextField(
            hint_text="Carpeta de salida…", expand=True, read_only=True,
            border_color=CARD_BORDER,
        )
        self._out_dir_field.disabled = True

        self._radio_same = ft.Radio(value="same", label="Guardar en la misma carpeta principal")
        self._radio_other = ft.Radio(value="other", label="Otra carpeta:")
        self._radio_grp = ft.RadioGroup(
            content=ft.Column([
                self._radio_same,
                ft.Row([
                    self._radio_other,
                    self._out_dir_field,
                    ft.IconButton(ft.Icons.FOLDER_OPEN, on_click=self._on_pick_out,
                                  icon_color=PRIMARY, disabled=True, ref=ft.Ref()),
                ]),
            ]),
            value="same",
            on_change=self._on_radio_change,
        )
        self._pick_out_btn_ref: ft.Ref[ft.IconButton] = ft.Ref()
        self._pick_out_btn = ft.IconButton(
            ft.Icons.FOLDER_OPEN, on_click=self._on_pick_out,
            icon_color=PRIMARY, disabled=True,
            ref=self._pick_out_btn_ref,
        )

        output_row = ft.Row([
            self._radio_other,
            self._out_dir_field,
            self._pick_out_btn,
        ])
        radio_col = ft.Column([self._radio_same, output_row], spacing=4)
        radio_grp = ft.RadioGroup(content=radio_col, value="same", on_change=self._on_radio_change)
        self._radio_grp = radio_grp

        self.view = ft.Column([
            _step_card(
                1,
                "Selecciona las carpetas principales",
                "Cada carpeta se procesa como un PDF independiente siguiendo el orden complemento, evidencia y cfdi.",
                folder_btns,
                folder_area,
                accent=PRIMARY,
            ),
            _step_card(
                2,
                "Define la carpeta de salida",
                "Usa la misma carpeta principal o centraliza todos los resultados en otra ubicación.",
                radio_grp,
                accent=ACCENT,
            ),
        ], spacing=16, scroll=ft.ScrollMode.AUTO, expand=True)

        self._selected_indices: set[int] = set()

    # --- folder list helpers -------------------------------------------------

    def _refresh_list(self):
        self._list_view.controls.clear()
        for i, p in enumerate(self.folder_list):
            idx = i
            row = ft.Container(
                content=ft.Row([
                    ft.Icon(ft.Icons.FOLDER, color=ACCENT, size=18),
                    ft.Text(p, expand=True, size=13, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.IconButton(ft.Icons.CLOSE, icon_size=16, icon_color=DANGER,
                                  tooltip="Quitar",
                                  on_click=lambda _, ii=idx: self._on_remove_one(ii)),
                ]),
                bgcolor=CARD_BG,
                border=ft.Border.all(1, CARD_BORDER),
                border_radius=8, padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                animate=ft.Animation(200, ft.AnimationCurve.EASE_OUT),
            )
            self._list_view.controls.append(row)
        empty = len(self.folder_list) == 0
        self._list_empty.visible = empty
        self._list_view.visible = not empty
        self._notify_changed()
        self.page.update()

    # --- events --------------------------------------------------------------

    def _on_add_folder(self, _):
        self.picker.pick_dir(self._after_add_folder)

    def _after_add_folder(self, e: ft.FilePickerResultEvent):
        if not e.path:
            return
        p = os.path.abspath(e.path)
        if p not in self.folder_list:
            self.folder_list.append(p)
            self._refresh_list()
            _snack(self.page, f"Carpeta agregada: {os.path.basename(p)}")

    def _on_load_root(self, _):
        self.picker.pick_dir(self._after_load_root)

    def _after_load_root(self, e: ft.FilePickerResultEvent):
        if not e.path:
            return
        root = os.path.abspath(e.path)
        subfolders = sorted(
            [os.path.join(root, n) for n in os.listdir(root)
             if os.path.isdir(os.path.join(root, n))],
            key=lambda p: _natural_key(os.path.basename(p)),
        )
        if not subfolders:
            _snack(self.page, "Sin subcarpetas en la raíz.", color=WARNING); return
        added = 0
        for p in subfolders:
            if p not in self.folder_list:
                self.folder_list.append(p); added += 1
        self._refresh_list()
        _snack(self.page, f"{added} carpeta(s) agregadas desde raíz.")

    def _on_remove_one(self, idx: int):
        if 0 <= idx < len(self.folder_list):
            removed = self.folder_list.pop(idx)
            self._refresh_list()
            _snack(self.page, f"Quitada: {os.path.basename(removed)}", color=WARNING)

    def _on_remove_sel(self, _):
        _snack(self.page, "Usa el botón ✕ en cada carpeta para quitarla.", color=WARNING)

    def _on_clear(self, _):
        self.folder_list.clear()
        self._refresh_list()

    def _on_radio_change(self, e: ft.ControlEvent):
        use_same = e.control.value == "same"
        self._use_same_dir = use_same
        self._out_dir_field.disabled = use_same
        self._pick_out_btn.disabled = use_same
        self._notify_changed()
        self.page.update()

    def _on_pick_out(self, _):
        self.picker.pick_dir(self._after_pick_out)

    def _after_pick_out(self, e: ft.FilePickerResultEvent):
        if not e.path:
            return
        self._output_dir = os.path.abspath(e.path)
        self._out_dir_field.value = self._output_dir
        self._notify_changed()
        self.page.update()

    # --- getters used by main app --------------------------------------------

    @property
    def use_same_dir(self) -> bool:
        return self._use_same_dir

    @property
    def output_dir(self) -> str:
        return self._output_dir


# ===========================================================================
#  TAB: ANEXOS
# ===========================================================================

class AnexosTab:
    def __init__(self, page: ft.Page, picker: Picker, log_fn: Callable,
                 on_change: Callable[[], None] | None = None):
        self.page = page
        self.picker = picker
        self.log = log_fn
        self.on_change = on_change
        self._folder = ""
        self._sheet = "portada"
        self._match_mode = "suffix"
        self._suffixes: list[str] = ["_CONC", "_CONC_DOL"]
        self._excel_first = False
        self._use_same_dir = True
        self._output_dir = ""
        self._build()

    def _notify_changed(self):
        if self.on_change:
            self.on_change()

    def _build(self):
        self._folder_field = ft.TextField(
            hint_text="Carpeta con PDFs + Excel…",
            expand=True, read_only=True, border_color=CARD_BORDER,
        )
        self._sheet_field = ft.TextField(
            label="Hoja Excel a exportar", value="portada",
            width=220, border_color=CARD_BORDER,
        )
        self._excel_first_switch = ft.Switch(
            label="Excel primero (orden inverso)", value=False,
            active_color=PRIMARY,
            on_change=lambda e: setattr(self, "_excel_first", e.control.value),
        )

        # Match mode
        self._match_dd = ft.Dropdown(
            label="Buscar Excel por",
            value="suffix",
            options=[
                ft.DropdownOption(key="same", text="Mismo nombre"),
                ft.DropdownOption(key="contains", text="Parecido (contiene nombre)"),
                ft.DropdownOption(key="suffix", text="Sufijo(s)"),
            ],
            width=260, border_color=CARD_BORDER,
            on_select=self._on_match_changed,
        )

        # Suffix list
        self._suffix_col = ft.Column(spacing=4)
        self._suffix_container = ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Text("Sufijos (ej. _CONC):", size=13, color=TEXT_MAIN),
                    ft.IconButton(ft.Icons.ADD, icon_color=SUCCESS, tooltip="Agregar sufijo",
                                  on_click=self._add_suffix_row),
                ]),
                self._suffix_col,
            ]),
            visible=True,
        )
        for s in self._suffixes:
            self._add_suffix_row(initial=s, notify=False)

        # Output
        self._out_dir_field = ft.TextField(
            hint_text="Carpeta de salida…", expand=True, read_only=True,
            border_color=CARD_BORDER, disabled=True,
        )
        self._pick_out_btn = ft.IconButton(
            ft.Icons.FOLDER_OPEN, on_click=self._on_pick_out,
            icon_color=PRIMARY, disabled=True,
        )
        self._radio_same = ft.Radio(value="same", label="Misma carpeta que los PDFs")
        self._radio_other = ft.Radio(value="other", label="Otra carpeta:")
        out_row = ft.Row([self._radio_other, self._out_dir_field, self._pick_out_btn])
        radio_grp = ft.RadioGroup(
            content=ft.Column([self._radio_same, out_row], spacing=4),
            value="same", on_change=self._on_radio_change,
        )
        self._radio_grp = radio_grp

        self.view = ft.Column([
            _step_card(
                1,
                "Selecciona la carpeta de trabajo",
                "Elige una carpeta que contenga PDFs y sus archivos de Excel relacionados.",
                ft.Row([
                    self._folder_field,
                    _primary_btn("Elegir carpeta", self._on_pick_folder, icon=ft.Icons.FOLDER_OPEN),
                ], spacing=10),
                accent=PRIMARY,
            ),
            _step_card(
                2,
                "Configura la hoja y la forma de emparejar",
                "Indica la hoja Excel que se exportará y cómo se localizará el archivo correcto para cada PDF.",
                ft.Row([self._sheet_field, self._excel_first_switch], spacing=24, wrap=True),
                self._match_dd,
                self._suffix_container,
                accent=SUCCESS,
            ),
            _step_card(
                3,
                "Define la salida",
                "Guarda el resultado junto a los PDFs o en una carpeta distinta.",
                radio_grp,
                accent=ACCENT,
            ),
        ], spacing=16, scroll=ft.ScrollMode.AUTO, expand=True)

    def _on_pick_folder(self, _):
        self.picker.pick_dir(self._after_pick_folder)

    def _after_pick_folder(self, e: ft.FilePickerResultEvent):
        if not e.path:
            return
        self._folder = os.path.abspath(e.path)
        self._folder_field.value = self._folder
        self._notify_changed()
        self.page.update()

    def _on_match_changed(self, e: ft.ControlEvent):
        self._match_mode = e.control.value
        self._suffix_container.visible = self._match_mode == "suffix"
        self._notify_changed()
        self.page.update()

    def _add_suffix_row(self, _=None, initial: str = "", *, notify: bool = True):
        tf = ft.TextField(value=initial, width=140, hint_text="ej. _CONC",
                          border_color=CARD_BORDER)
        row_ref: list[ft.Control] = []

        def _remove(_):
            if len(self._suffix_col.controls) > 1:
                self._suffix_col.controls.remove(row_ref[0])
                self.page.update()

        row = ft.Row([
            tf,
            ft.IconButton(ft.Icons.REMOVE_CIRCLE_OUTLINE, icon_color=DANGER,
                          tooltip="Quitar sufijo", icon_size=18, on_click=_remove),
        ], spacing=4)
        row_ref.append(row)
        self._suffix_col.controls.append(row)
        if notify:
            self._notify_changed()
            self.page.update()

    def _on_radio_change(self, e: ft.ControlEvent):
        same = e.control.value == "same"
        self._use_same_dir = same
        self._out_dir_field.disabled = same
        self._pick_out_btn.disabled = same
        self._notify_changed()
        self.page.update()

    def _on_pick_out(self, _):
        self.picker.pick_dir(self._after_pick_out)

    def _after_pick_out(self, e: ft.FilePickerResultEvent):
        if not e.path:
            return
        self._output_dir = os.path.abspath(e.path)
        self._out_dir_field.value = self._output_dir
        self._notify_changed()
        self.page.update()

    def get_suffixes(self) -> list[str]:
        out = []
        for row in self._suffix_col.controls:
            tf = row.controls[0]
            s = (tf.value or "").strip()
            if s and s not in out:
                out.append(s if s.startswith("_") else f"_{s}")
        return out

    @property
    def folder(self) -> str:
        return self._folder

    @property
    def sheet(self) -> str:
        return self._sheet_field.value or "portada"

    @property
    def match_mode(self) -> str:
        return self._match_mode

    @property
    def excel_first(self) -> bool:
        return self._excel_first

    @property
    def use_same_dir(self) -> bool:
        return self._use_same_dir

    @property
    def output_dir(self) -> str:
        return self._output_dir


# ===========================================================================
#  TAB: MANUAL
# ===========================================================================

KIND_COLORS = {
    "pdf":     ("#C62828", "#FFEBEE"),
    "excel":   ("#2E7D32", "#E8F5E9"),
    "word":    ("#1565C0", "#E3F2FD"),
    "xml":     ("#EF6C00", "#FFF3E0"),
    "unknown": ("#616161", "#F5F5F5"),
}

DEFAULT_SLOT_KIND = "pdf"
SLOT_KIND_ORDER = {"pdf": 0, "word": 1, "excel": 2}
SLOT_KIND_TOOLTIPS = {
    "pdf": "Unir este grupo como PDF",
    "word": "Unir este grupo como Word",
    "excel": "Unir este grupo como Excel",
}
SLOT_COL_WIDTH = 210
ROW_COL_SPACING = 14
SLOT_BTN_SIZE = 42
SLOT_BTN_GAP = 12
ACTION_COL_WIDTH = 248
ACTION_BTN_SIZE = 40
ACTION_BTN_GAP = 6
SLOT_ACTION_GAP = 36


def _manual_merge_sort_key(it: dict) -> tuple[int, int, int]:
    return (
        int(it.get("group") or 1),
        SLOT_KIND_ORDER.get(str(it.get("slot_kind") or DEFAULT_SLOT_KIND), 99),
        int(it.get("order") or 0),
    )

class ManualTab:
    def __init__(self, page: ft.Page, picker: Picker, log_fn: Callable,
                 on_change: Callable[[], None] | None = None,
                 on_pdf_to_excel: Callable[[], None] | None = None,
                 on_pdf_to_word: Callable[[], None] | None = None):
        self.page = page
        self.picker = picker
        self.log = log_fn
        self.on_change = on_change
        self.on_pdf_to_excel = on_pdf_to_excel
        self.on_pdf_to_word = on_pdf_to_word
        self.items: list[dict] = []   # {path, kind, slot_kind, group, order, sheets, ...}
        self._group_slot_kind: dict[int, str] = {1: DEFAULT_SLOT_KIND}
        self._group_counter = 1
        self._next_item_id = 1
        self._excel_sheet_cache: dict[str, list[str]] = {}
        self._preview_image_cache: dict[str, str] = {}
        self._hover_hide_seq = 0
        self._pdf_tool_running = False
        self._pdf_tools = PdfToolsDialogs(
            page=page,
            picker=picker,
            log=log_fn,
            run_thread=self._run_pdf_tool_thread,
            find_item=self._find_item_by_key,
            copy_clipboard=_copy_text_to_clipboard,
        )
        self._build()

    def _format_bytes(self, size: int) -> str:
        units = ["B", "KB", "MB", "GB", "TB"]
        n = float(max(size, 0))
        for u in units:
            if n < 1024.0 or u == units[-1]:
                if u == "B":
                    return f"{int(n)} {u}"
                return f"{n:.1f} {u}"
            n /= 1024.0

    def _notify_changed(self):
        if self.on_change:
            self.on_change()

    def _run_pdf_tool_thread(self, fn: Callable[[], None], label: str) -> None:
        if self._pdf_tool_running:
            _snack(self.page, "Ya hay una herramienta PDF en ejecución.", color=WARNING)
            return
        self._pdf_tool_running = True
        self.log(f"⏳ {label}…")

        def _worker():
            try:
                fn()
            except Exception as exc:
                self.log(f"❌ {label}: {exc}")
                try:
                    self.page.run_thread(lambda: _snack(self.page, str(exc), color=DANGER))
                except Exception:
                    pass
            finally:
                self._pdf_tool_running = False
                try:
                    self.page.update()
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def _new_item_id(self) -> str:
        v = self._next_item_id
        self._next_item_id += 1
        return f"item-{v}"

    def _item_key(self, it: dict) -> str:
        return str(it.get("id") or it.get("path") or "")

    def _find_item_by_key(self, item_key: str) -> dict | None:
        return next((x for x in self.items if self._item_key(x) == item_key), None)

    def _ensure_item_ids(self) -> None:
        for it in self.items:
            if not it.get("id"):
                it["id"] = self._new_item_id()
        self._sync_group_slot_kinds()

    def _get_group_slot_kind(self, group: int) -> str:
        return self._group_slot_kind.get(
            group,
            DEFAULT_SLOT_KIND,
        )

    def _sync_group_slot_kinds(self) -> None:
        """Un formato por grupo: sincroniza dict ↔ items."""
        groups = sorted({int(it.get("group") or 1) for it in self.items})
        for g in groups:
            if g not in self._group_slot_kind:
                leader = next(
                    (x for x in self.items if x["group"] == g),
                    None,
                )
                self._group_slot_kind[g] = str(
                    (leader or {}).get("slot_kind") or DEFAULT_SLOT_KIND
                )
        stale = [g for g in self._group_slot_kind if g not in groups]
        for g in stale:
            del self._group_slot_kind[g]
        for it in self.items:
            g = int(it.get("group") or 1)
            it["slot_kind"] = self._get_group_slot_kind(g)

    def _set_group_slot_kind(self, group: int, slot_kind: str, *, refresh: bool = True) -> None:
        if slot_kind not in SLOT_KIND_ORDER:
            return
        if self._get_group_slot_kind(group) == slot_kind:
            return
        self._group_slot_kind[group] = slot_kind
        for it in self.items:
            if int(it.get("group") or 1) == group:
                it["slot_kind"] = slot_kind
        if refresh:
            self._refresh_display()

    def _build(self):
        p = get_palette()
        self._hover_preview_title = ft.Text(
            "Previsualizacion",
            size=scaled(FS_SMALL),
            weight=ft.FontWeight.W_600,
            color=TEXT_MAIN,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._hover_preview_image = ft.Image(src="", fit="contain")
        self._hover_preview_panel = ft.Container(
            content=ft.Column([
                self._hover_preview_title,
                ft.Container(
                    content=self._hover_preview_image,
                    width=260,
                    height=320,
                    bgcolor=p.hover_preview_bg,
                    border=ft.Border.all(1, p.card_border),
                    border_radius=8,
                    padding=6,
                    alignment=ft.Alignment(0, 0),
                ),
            ], spacing=8, tight=True),
            width=290,
            bgcolor=p.card_bg,
            border=ft.Border.all(1, p.card_border),
            border_radius=12,
            shadow=ft.BoxShadow(blur_radius=14, color="#22000000", offset=ft.Offset(0, 4)),
            padding=12,
            right=24,
            top=92,
            visible=False,
            opacity=0,
            offset=ft.Offset(0.06, 0.0),
            scale=0.98,
            animate_opacity=ft.Animation(170, ft.AnimationCurve.EASE_OUT),
            animate_offset=ft.Animation(170, ft.AnimationCurve.EASE_OUT),
            animate_scale=ft.Animation(170, ft.AnimationCurve.EASE_OUT),
            ignore_interactions=True,
        )
        self._hover_preview_overlay = ft.Stack([self._hover_preview_panel], expand=True)
        self.page.overlay.append(self._hover_preview_overlay)

        self._toolbar_label = ft.Text("Orden rápido:", size=scaled(FS_SMALL), color=TEXT_SUB)

        # ── Toolbar ──────────────────────────────────────────────────────
        self._toolbar = ft.Container(
            content=ft.Row([
                _primary_btn("Agregar archivos", self._on_add_files,
                             icon=ft.Icons.ADD_CIRCLE),
                _outline_btn("Agregar carpeta", self._on_add_folder,
                             icon=ft.Icons.FOLDER_OPEN),
                ft.Container(width=1, height=28,
                             bgcolor=CARD_BORDER, margin=ft.Margin(0, 0, 0, 0)),
                self._toolbar_label,
                ft.IconButton(ft.Icons.PICTURE_AS_PDF, icon_color=DANGER,
                              tooltip="Grupos: unir como PDF", icon_size=20,
                              on_click=lambda _: self._sort_kind_first("pdf")),
                ft.IconButton(ft.Icons.TABLE_CHART, icon_color=SUCCESS,
                              tooltip="Grupos: unir como Excel", icon_size=20,
                              on_click=lambda _: self._sort_kind_first("excel")),
                ft.IconButton(ft.Icons.ARTICLE, icon_color=PRIMARY,
                              tooltip="Grupos: unir como Word", icon_size=20,
                              on_click=lambda _: self._sort_kind_first("word")),
                ft.Container(width=1, height=28,
                             bgcolor=CARD_BORDER, margin=ft.Margin(0, 0, 0, 0)),
                _outline_btn(
                    "PDF → Excel",
                    self._on_pdf_to_excel_click,
                    icon=ft.Icons.TABLE_VIEW,
                    color=SUCCESS,
                ),
                _outline_btn(
                    "PDF → Word",
                    self._on_pdf_to_word_click,
                    icon=ft.Icons.ARTICLE_OUTLINED,
                    color=PRIMARY,
                ),
                ft.Container(expand=True),
                _outline_btn("Limpiar", self._on_clear,
                             icon=ft.Icons.DELETE_SWEEP, color=DANGER),
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor=p.toolbar_bg,
            border=ft.Border(bottom=ft.BorderSide(width=1, color=CARD_BORDER)),
            padding=ft.Padding.symmetric(horizontal=16, vertical=8),
        )

        # ── Column headers ───────────────────────────────────────────────
        self._hdr_grp = ft.Text("Grupo", width=120, size=scaled(FS_SMALL), color=TEXT_SUB, weight=ft.FontWeight.W_600)
        self._hdr_ord = ft.Text("#", width=scaled(56), size=scaled(FS_SMALL), color=TEXT_SUB, weight=ft.FontWeight.W_600)
        self._hdr_typ = ft.Text("Tipo", width=60, size=scaled(FS_SMALL), color=TEXT_SUB, weight=ft.FontWeight.W_600)
        self._hdr_file = ft.Text("Archivo", expand=True, size=scaled(FS_SMALL), color=TEXT_SUB, weight=ft.FontWeight.W_600)
        self._hdr_sheet = ft.Text("Hoja(s)", width=200, size=scaled(FS_SMALL), color=TEXT_SUB, weight=ft.FontWeight.W_600)
        self._hdr_slot = ft.Text("Unir como", width=SLOT_COL_WIDTH, size=scaled(FS_SMALL), color=TEXT_SUB, weight=ft.FontWeight.W_600)
        self._hdr_slot_gap = ft.Container(width=SLOT_ACTION_GAP)
        self._hdr_act = ft.Text("Acciones", width=ACTION_COL_WIDTH, size=scaled(FS_SMALL), color=TEXT_SUB, weight=ft.FontWeight.W_600)
        self._list_header = ft.Container(
            content=ft.Row([
                self._hdr_grp, self._hdr_ord, self._hdr_typ, self._hdr_file,
                self._hdr_sheet, self._hdr_slot, self._hdr_slot_gap, self._hdr_act,
            ], spacing=ROW_COL_SPACING),
            bgcolor=p.list_header_bg,
            border=ft.Border(bottom=ft.BorderSide(width=1, color=CARD_BORDER)),
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            visible=False,
        )

        # ── Empty state ──────────────────────────────────────────────────
        self._empty_icon = ft.Icon(ft.Icons.UPLOAD_FILE_OUTLINED, size=56, color=p.empty_icon)
        self._empty_title = ft.Text(
            "Arrastra archivos aquí o usa los botones de arriba",
            size=scaled(FS_BODY), color=p.empty_text, weight=ft.FontWeight.W_500,
        )
        self._empty_sub = ft.Text(
            "PDF · Word · Excel · XML — en cualquier combinación",
            size=scaled(FS_SMALL), color=p.empty_sub,
        )
        self._empty_hint = ft.Container(
            content=ft.Column([
                self._empty_icon, self._empty_title, self._empty_sub,
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8),
            alignment=ft.Alignment(0, 0),
            expand=True,
        )

        # ── File list ────────────────────────────────────────────────────
        self._rows_col = ft.Column(spacing=2)
        self._list_body = ft.Container(
            content=ft.Column(
                [self._rows_col],
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            ),
            expand=True,
        )

        self._tip_text = ft.Text(
            "Mismo Grupo = un solo PDF final y un solo formato. Los tres iconos aparecen en "
            "cada archivo; al elegir uno se actualiza todo el grupo (otros grupos no cambian).",
            size=scaled(FS_SMALL), color=TEXT_SUB,
        )
        self._tip = ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.INFO_OUTLINE, size=14, color=ACCENT),
                self._tip_text,
            ], spacing=6),
            bgcolor=p.tip_bg,
            border=ft.Border(top=ft.BorderSide(width=1, color=p.tip_border)),
            padding=ft.Padding.symmetric(horizontal=16, vertical=6),
            visible=False,
        )

        self.view = ft.Column([
            self._toolbar,
            self._list_header,
            ft.Stack(
                [self._empty_hint, self._list_body],
                expand=True,
            ),
            self._tip,
        ], spacing=0, expand=True)

    # --- helpers -------------------------------------------------------------

    def refresh_visuals(self) -> None:
        """Reaplica paleta y tamaño de fuente a contenedores estáticos."""
        _sync_palette_aliases()
        p = get_palette()
        self._toolbar.bgcolor = p.toolbar_bg
        self._list_header.bgcolor = p.list_header_bg
        self._tip.bgcolor = p.tip_bg
        self._tip.border = ft.Border(top=ft.BorderSide(width=1, color=p.tip_border))
        self._hover_preview_panel.bgcolor = p.card_bg
        self._hover_preview_title.color = TEXT_MAIN
        self._hover_preview_title.size = scaled(FS_SMALL)
        self._toolbar_label.size = scaled(FS_SMALL)
        self._toolbar_label.color = TEXT_SUB
        for hdr in (
            self._hdr_grp, self._hdr_ord, self._hdr_typ, self._hdr_file,
            self._hdr_sheet, self._hdr_slot, self._hdr_act,
        ):
            hdr.size = scaled(FS_SMALL)
            hdr.color = TEXT_SUB
        self._empty_icon.color = p.empty_icon
        self._empty_title.size = scaled(FS_BODY)
        self._empty_title.color = p.empty_text
        self._empty_sub.size = scaled(FS_SMALL)
        self._empty_sub.color = p.empty_sub
        self._tip_text.size = scaled(FS_SMALL)
        self._tip_text.color = TEXT_SUB
        self._refresh_display()

    def _refresh_display(self):
        self._ensure_item_ids()
        self._rows_col.controls.clear()
        sorted_items = sorted(self.items, key=lambda x: (x["group"], x["order"]))
        self.items = sorted_items

        has = len(sorted_items) > 0
        self._empty_hint.visible  = not has
        self._list_body.visible   = has
        self._list_header.visible = has
        self._tip.visible         = has

        prev_group: int | None = None
        for it in sorted_items:
            g = int(it.get("group") or 1)
            self._rows_col.controls.append(
                self._build_row(it, group_break=prev_group is not None and g != prev_group)
            )
            prev_group = g

        self._notify_changed()
        self.page.update()

    def _set_slot_kind(self, item_key: str, slot_kind: str) -> None:
        it = self._find_item_by_key(item_key)
        if it is None:
            return
        self._set_group_slot_kind(int(it.get("group") or 1), slot_kind)

    def _build_slot_kind_cell(
        self,
        item_key: str,
        group: int,
        slot_kind: str,
        muted: str,
    ) -> ft.Control:
        icons = {
            "pdf": (ft.Icons.PICTURE_AS_PDF, DANGER),
            "word": (ft.Icons.ARTICLE, PRIMARY),
            "excel": (ft.Icons.TABLE_CHART, SUCCESS),
        }
        buttons: list[ft.Control] = []
        for sk in ("pdf", "word", "excel"):
            icon, color = icons[sk]
            selected = slot_kind == sk
            _, sel_bg = KIND_COLORS.get(sk, KIND_COLORS["unknown"])
            buttons.append(
                ft.Container(
                    content=ft.IconButton(
                        icon,
                        icon_color=color if selected else muted,
                        icon_size=24 if selected else 20,
                        tooltip=f"{SLOT_KIND_TOOLTIPS[sk]} · Grupo {group}",
                        style=ft.ButtonStyle(
                            padding=8,
                            overlay_color=f"{color}22" if selected else None,
                        ),
                        on_click=lambda _, k=item_key, s=sk: self._set_slot_kind(k, s),
                    ),
                    width=SLOT_BTN_SIZE,
                    height=SLOT_BTN_SIZE,
                    alignment=ft.Alignment(0, 0),
                    bgcolor=sel_bg if selected else None,
                    border=ft.Border.all(2 if selected else 1, color if selected else CARD_BORDER),
                    border_radius=10,
                )
            )
        return ft.Container(
            content=ft.Row(
                buttons,
                spacing=SLOT_BTN_GAP,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
            width=SLOT_COL_WIDTH,
            padding=ft.Padding.symmetric(horizontal=10),
            alignment=ft.Alignment(0, 0),
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
        )

    def _wrap_action_btn(self, btn: ft.Control) -> ft.Container:
        return ft.Container(
            content=btn,
            width=ACTION_BTN_SIZE,
            height=ACTION_BTN_SIZE,
            alignment=ft.Alignment(0, 0),
        )

    def _build_actions_divider(self) -> ft.Control:
        return ft.Container(
            width=SLOT_ACTION_GAP,
            content=ft.Container(
                width=1,
                height=ACTION_BTN_SIZE,
                bgcolor=CARD_BORDER,
                alignment=ft.Alignment(0, 0),
            ),
            alignment=ft.Alignment(0, 0),
        )

    def _build_row(self, it: dict, *, group_break: bool = False) -> ft.Control:
        p = get_palette()
        dis = p.disabled_icon
        item_key = self._item_key(it)
        path  = it["path"]
        kind  = it["kind"]
        group = it["group"]
        order = it["order"]
        slot_kind = self._get_group_slot_kind(group)

        gc, gbg   = KIND_COLORS.get(kind, KIND_COLORS["unknown"])
        grp_color = _group_color(group)
        fname     = os.path.basename(path)

        # ── Type badge ───────────────────────────────────────────────────
        badge = ft.Container(
            content=ft.Text(kind.upper(), size=10,
                            weight=ft.FontWeight.BOLD, color=gc),
            bgcolor=gbg, border_radius=4,
            padding=ft.Padding.symmetric(horizontal=6, vertical=2),
            width=52, alignment=ft.Alignment(0, 0),
        )

        # ── Group stepper: dot • [−] [N] [+] ──────────────────────────────
        grp_field = ft.TextField(
            value=str(group), dense=True, width=52,
            keyboard_type=ft.KeyboardType.NUMBER,
            text_size=14,
            text_align=ft.TextAlign.CENTER,
            content_padding=ft.Padding.symmetric(horizontal=0, vertical=8),
            border_color=grp_color,
            on_submit=lambda e, k=item_key: self._on_group_enter(k, e.control.value),
            on_blur  =lambda e, k=item_key: self._on_group_enter(k, e.control.value),
        )
        dec_btn = ft.IconButton(
            ft.Icons.REMOVE, icon_size=14, icon_color=TEXT_SUB,
            tooltip="Grupo anterior",
            on_click=lambda _, k=item_key, g=group: self._on_group_change(k, max(1, g - 1)),
        )
        inc_btn = ft.IconButton(
            ft.Icons.ADD, icon_size=14, icon_color=TEXT_SUB,
            tooltip="Siguiente grupo",
            on_click=lambda _, k=item_key, g=group: self._on_group_change(k, g + 1),
        )
        dot = ft.Container(width=8, height=8, bgcolor=grp_color, border_radius=4)
        grp_cell = ft.Row(
            [dot, dec_btn, grp_field, inc_btn], spacing=2, width=140,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        # ── Order: editable number field ─────────────────────────────────
        ord_field = ft.TextField(
            value=str(order), dense=True, width=scaled(56),
            keyboard_type=ft.KeyboardType.NUMBER,
            text_size=14,
            text_align=ft.TextAlign.CENTER,
            content_padding=ft.Padding.symmetric(horizontal=0, vertical=8),
            border_color=CARD_BORDER,
            tooltip="Escribe la posición dentro del grupo",
            on_submit=lambda e, k=item_key: self._on_order_enter(k, e.control.value),
            on_blur  =lambda e, k=item_key: self._on_order_enter(k, e.control.value),
        )

        # ── Sheet list (Excel only) ─────────────────────────────────────
        if kind == "excel":
            sheets = it.get("sheets") or ["portada"]
            cached = self._excel_sheet_cache.get(os.path.abspath(path), [])
            sheet_col = ft.Column(spacing=3)

            def _save_sheets():
                vals = []
                for r in sheet_col.controls:
                    ctrl = r.content.controls[0]
                    if ctrl.value:
                        vals.append(ctrl.value)
                for x in self.items:
                    if self._item_key(x) == item_key:
                        x["sheets"] = vals or ["portada"]
                        break

            def _make_sheet_row(val: str) -> None:
                option_keys = list(cached) if cached else ["portada"]
                if val and val not in option_keys:
                    option_keys.append(val)
                options = [ft.DropdownOption(key=s, text=s) for s in option_keys]
                dd = ft.Dropdown(
                    value=val if val in option_keys else option_keys[0],
                    options=options, dense=True, width=130,
                    border_color=CARD_BORDER,
                    on_select=lambda e: _save_sheets(),
                )

                def _rm(_):
                    for r in list(sheet_col.controls):
                        if r.content.controls[0] is dd:
                            if len(sheet_col.controls) > 1:
                                sheet_col.controls.remove(r)
                                _save_sheets()
                                try:
                                    self.page.update()
                                except Exception:
                                    pass
                            break

                rm_btn = ft.IconButton(
                    ft.Icons.REMOVE, icon_color=TEXT_SUB,
                    icon_size=14, tooltip="Quitar hoja",
                    on_click=_rm,
                )
                sheet_col.controls.append(
                    ft.Container(content=ft.Row([dd, rm_btn], spacing=2, tight=True))
                )

            for s in sheets:
                _make_sheet_row(s)

            def _add_sheet_row(_):
                _make_sheet_row(cached[0] if cached else "portada")
                _save_sheets()
                try:
                    self.page.update()
                except Exception:
                    pass

            add_row_btn = ft.IconButton(
                ft.Icons.ADD, icon_color=SUCCESS,
                icon_size=14, tooltip="Agregar hoja",
                on_click=_add_sheet_row,
            )
            sheet_cell = ft.Container(
                content=ft.Column([sheet_col, add_row_btn], spacing=2),
                width=200,
                padding=ft.Padding.only(right=8),
                clip_behavior=ft.ClipBehavior.HARD_EDGE,
            )
        else:
            sheet_cell = ft.Container(
                content=ft.Text("—", color=p.text_muted, size=scaled(FS_SMALL)),
                width=200,
                padding=ft.Padding.only(right=8),
            )

        slot_cell = self._build_slot_kind_cell(item_key, group, slot_kind, dis)

        # ── Actions ──────────────────────────────────────────────────────
        _act_style = ft.ButtonStyle(padding=8)

        preview_btn = self._wrap_action_btn(ft.IconButton(
            ft.Icons.VISIBILITY_OUTLINED,
            icon_color=SECONDARY if kind == "pdf" else dis,
            tooltip="Previsualizar (hover)" if kind == "pdf" else "Solo aplica para PDF",
            icon_size=20,
            disabled=kind != "pdf",
            style=_act_style,
            on_hover=lambda e, k=item_key: self._on_preview_hover(e, k),
        ))

        split_btn = self._wrap_action_btn(ft.IconButton(
            ft.Icons.CALL_SPLIT,
            icon_color=PRIMARY if kind == "pdf" else dis,
            tooltip="Dividir PDF (rangos o por hoja)" if kind == "pdf" else "Solo aplica para PDF",
            icon_size=20,
            disabled=kind != "pdf",
            style=_act_style,
            on_click=lambda _, k=item_key: self._on_split_pdf(k),
        ))

        pages_btn = self._wrap_action_btn(ft.IconButton(
            ft.Icons.FILTER_LIST,
            icon_color=WARNING if (kind == "pdf" and it.get("page_ranges")) else (PRIMARY if kind == "pdf" else dis),
            tooltip="Páginas a incluir al unir" if kind == "pdf" else "Solo aplica para PDF",
            icon_size=20,
            disabled=kind != "pdf",
            style=_act_style,
            on_click=lambda _, k=item_key: self._pdf_tools.show_page_ranges_dialog(
                k, lambda raw, key=item_key: self._save_page_ranges(key, raw),
            ),
        ))

        tools_btn = self._wrap_action_btn(ft.PopupMenuButton(
            icon=ft.Icons.BUILD,
            icon_color=PRIMARY if kind == "pdf" else dis,
            tooltip="Herramientas PDF" if kind == "pdf" else "Solo aplica para PDF",
            icon_size=20,
            disabled=kind != "pdf",
            items=[
                ft.PopupMenuItem(
                    content="Comprimir",
                    on_click=lambda _, k=item_key: self._pdf_tools.show_compress_dialog(k),
                ),
                ft.PopupMenuItem(
                    content="Rotar / eliminar páginas",
                    on_click=lambda _, k=item_key: self._pdf_tools.show_rotate_delete_dialog(k),
                ),
                ft.PopupMenuItem(
                    content="Marca de agua",
                    on_click=lambda _, k=item_key: self._pdf_tools.show_watermark_dialog(k),
                ),
                ft.PopupMenuItem(
                    content="Extraer texto",
                    on_click=lambda _, k=item_key: self._pdf_tools.show_extract_text_dialog(k),
                ),
                ft.PopupMenuItem(
                    content="Extraer imágenes",
                    on_click=lambda _, k=item_key: self._pdf_tools.show_extract_images_dialog(k),
                ),
                ft.PopupMenuItem(
                    content="Proteger con contraseña",
                    on_click=lambda _, k=item_key: self._pdf_tools.show_protect_dialog(k),
                ),
                ft.PopupMenuItem(
                    content="OCR",
                    on_click=lambda _, k=item_key: self._pdf_tools.show_ocr_dialog(k),
                ),
            ],
        ))

        del_btn = self._wrap_action_btn(ft.IconButton(
            ft.Icons.DELETE_OUTLINE, icon_color="#BDBDBD",
            tooltip="Quitar", icon_size=20,
            style=_act_style,
            on_click=lambda _, k=item_key: self._remove_item(k),
        ))

        action_cell = ft.Container(
            content=ft.Row(
                [preview_btn, split_btn, pages_btn, tools_btn, del_btn],
                spacing=ACTION_BTN_GAP,
                alignment=ft.MainAxisAlignment.START,
            ),
            width=ACTION_COL_WIDTH,
        )

        actions_divider = self._build_actions_divider()

        row_border = p.row_border
        row = ft.Container(
            content=ft.Row([
                grp_cell,
                ord_field,
                badge,
                ft.Text(fname, expand=True, size=scaled(FS_BODY),
                        overflow=ft.TextOverflow.ELLIPSIS, tooltip=path,
                        color=TEXT_MAIN),
                sheet_cell,
                slot_cell,
                actions_divider,
                action_cell,
            ], spacing=ROW_COL_SPACING, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor=p.card_bg,
            border=ft.Border(
                top=ft.BorderSide(width=3 if group_break else 0, color=grp_color if group_break else row_border),
                bottom=ft.BorderSide(width=1, color=row_border),
            ),
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            animate=ft.Animation(120, ft.AnimationCurve.EASE_OUT),
        )
        return row

    def _set_sheet(self, item_key: str, value: str | None):
        it = self._find_item_by_key(item_key)
        if it is not None:
            it["sheets"] = [value or "portada"]

    def _on_group_enter(self, item_key: str, raw: str):
        """Called when user types a group number directly in the field."""
        try:
            g = max(1, int(raw))
        except (ValueError, TypeError):
            return
        self._on_group_change(item_key, g)

    def _on_order_enter(self, item_key: str, raw: str):
        """Called when user types a position number directly in the field."""
        try:
            o = max(1, int(raw))
        except (ValueError, TypeError):
            return
        self._on_order_change(item_key, o)

    def _move_up(self, item_key: str):
        it = self._find_item_by_key(item_key)
        if it is None or it["order"] <= 1:
            return
        grp = it["group"]
        prev = next((x for x in self.items
                     if x["group"] == grp and x["order"] == it["order"] - 1), None)
        if prev:
            prev["order"], it["order"] = it["order"], prev["order"]
        self._normalize_orders()
        self._refresh_display()

    def _move_down(self, item_key: str):
        it = self._find_item_by_key(item_key)
        if it is None:
            return
        grp = it["group"]
        nxt = next((x for x in self.items
                    if x["group"] == grp and x["order"] == it["order"] + 1), None)
        if nxt:
            nxt["order"], it["order"] = it["order"], nxt["order"]
        self._normalize_orders()
        self._refresh_display()

    def _on_group_change(self, item_key: str, new_group: int):
        it = self._find_item_by_key(item_key)
        if it is None:
            return
        it["group"] = new_group
        it["order"] = 1
        self._group_slot_kind.setdefault(new_group, DEFAULT_SLOT_KIND)
        it["slot_kind"] = self._get_group_slot_kind(new_group)
        self._normalize_orders()
        self._sync_group_slot_kinds()
        self._refresh_display()

    def _on_order_change(self, item_key: str, new_order: int):
        # Swap with existing
        target_item = self._find_item_by_key(item_key)
        if target_item is None:
            return
        old_order = target_item["order"]
        grp = target_item["group"]
        if old_order != new_order:
            # find occupant of new_order in same group
            for other in self.items:
                if self._item_key(other) != item_key and other["group"] == grp and other["order"] == new_order:
                    other["order"] = old_order
                    break
        target_item["order"] = new_order
        self._normalize_orders()
        self._refresh_display()

    def _normalize_orders(self):
        from itertools import groupby
        groups: dict[int, list[dict]] = {}
        for it in self.items:
            groups.setdefault(it["group"], []).append(it)
        for grp_items in groups.values():
            grp_items.sort(key=lambda x: x["order"])
            for i, it in enumerate(grp_items, 1):
                it["order"] = i

    def _remove_item(self, item_key: str):
        self.items = [x for x in self.items if self._item_key(x) != item_key]
        self._normalize_orders()
        self._refresh_display()

    def _on_clear(self, _):
        self.items.clear()
        self._group_slot_kind = {1: DEFAULT_SLOT_KIND}
        self._refresh_display()

    def _on_pdf_to_excel_click(self, _):
        if self.on_pdf_to_excel:
            self.on_pdf_to_excel()
        else:
            _snack(self.page, "Conversión PDF → Excel no disponible.", color=WARNING)

    def _on_pdf_to_word_click(self, _):
        if self.on_pdf_to_word:
            self.on_pdf_to_word()
        else:
            _snack(self.page, "Conversión PDF → Word no disponible.", color=WARNING)

    def _sort_kind_first(self, kind_first: str):
        """Atajo: aplica formato a todos los grupos (usa los iconos por fila para un solo grupo)."""
        changed = False
        for g in sorted({int(it.get("group") or 1) for it in self.items}):
            if self._get_group_slot_kind(g) != kind_first:
                self._set_group_slot_kind(g, kind_first, refresh=False)
                changed = True
        if changed:
            self._refresh_display()
            _snack(
                self.page,
                f"Formato {kind_first.upper()} aplicado a todos los grupos. "
                "Para un solo grupo, usa los iconos en cualquier fila de ese grupo.",
                duration=4500,
            )

    def _build_pdf_preview_excerpt(self, path: str) -> tuple[int | None, str]:
        try:
            try:
                from pypdf import PdfReader
            except ImportError:
                from PyPDF2 import PdfReader
            reader = PdfReader(path)
            pages = len(reader.pages)
            snippets: list[str] = []
            for i, page in enumerate(reader.pages[:2], start=1):
                txt = (page.extract_text() or "").strip()
                txt = re.sub(r"\s+", " ", txt)
                if len(txt) > 260:
                    txt = txt[:260].rstrip() + "..."
                snippets.append(f"Hoja {i}: {txt or '[sin texto detectable]'}")
            return pages, "\n\n".join(snippets) if snippets else "No se pudo extraer texto del PDF."
        except Exception as exc:
            return None, f"No se pudo leer el contenido del PDF: {exc}"

    def _build_pdf_preview_image(self, path: str) -> tuple[str | None, str | None]:
        try:
            stat = os.stat(path)
            sig = f"{path}|{stat.st_mtime_ns}|{stat.st_size}"
            key = hashlib.sha1(sig.encode("utf-8")).hexdigest()[:12]
            cached = self._preview_image_cache.get(key)
            if cached and os.path.isfile(cached):
                return cached, None

            import pypdfium2 as pdfium

            doc = pdfium.PdfDocument(path)
            if len(doc) == 0:
                return None, "El PDF no contiene hojas para renderizar."

            page = doc[0]
            bitmap = page.render(scale=1.5)
            pil_img = bitmap.to_pil()
            page.close()
            doc.close()

            max_w = 520
            if pil_img.width > max_w:
                ratio = max_w / float(pil_img.width)
                pil_img = pil_img.resize((max_w, int(pil_img.height * ratio)))

            out_dir = Path(tempfile.gettempdir()) / "unificador_pdf_preview"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"preview_{key}.png"
            pil_img.save(out_path, format="PNG")

            out_str = str(out_path)
            self._preview_image_cache[key] = out_str
            return out_str, None
        except Exception as exc:
            return None, f"No se pudo renderizar la primera hoja: {exc}"

    def _hide_hover_preview(self, delayed: bool = True):
        self._hover_hide_seq += 1
        seq = self._hover_hide_seq

        self._hover_preview_panel.opacity = 0
        self._hover_preview_panel.offset = ft.Offset(0.06, 0.0)
        self._hover_preview_panel.scale = 0.98
        try:
            self.page.update()
        except Exception:
            return

        if not delayed:
            self._hover_preview_panel.visible = False
            try:
                self.page.update()
            except Exception:
                pass
            return

        def _final_hide():
            if seq != self._hover_hide_seq:
                return
            self._hover_preview_panel.visible = False
            try:
                self.page.update()
            except Exception:
                pass

        t = threading.Timer(0.19, _final_hide)
        t.daemon = True
        t.start()

    def _on_preview_hover(self, e: ft.ControlEvent, item_key: str):
        hovering = str(e.data).lower() == "true"
        if not hovering:
            self._hide_hover_preview(delayed=True)
            return

        it = self._find_item_by_key(item_key)
        if it is None or it.get("kind") != "pdf":
            self._hide_hover_preview(delayed=False)
            return

        path = os.path.abspath(it["path"])
        if not os.path.isfile(path):
            self._hide_hover_preview(delayed=False)
            return

        img_path, _img_err = self._build_pdf_preview_image(path)
        if not img_path:
            self._hide_hover_preview(delayed=False)
            return

        self._hover_hide_seq += 1
        self._hover_preview_title.value = os.path.basename(path)
        self._hover_preview_image.src = img_path
        self._hover_preview_panel.visible = True
        self._hover_preview_panel.opacity = 1
        self._hover_preview_panel.offset = ft.Offset(0.0, 0.0)
        self._hover_preview_panel.scale = 1.0
        try:
            self.page.update()
        except Exception:
            pass

    def _save_page_ranges(self, item_key: str, raw: str) -> None:
        it = self._find_item_by_key(item_key)
        if it is None:
            return
        it["page_ranges"] = raw.strip() or None
        self._refresh_display()

    def _on_split_pdf(self, item_key: str):
        it = self._find_item_by_key(item_key)
        if it is None:
            return
        if it.get("kind") != "pdf":
            _snack(self.page, "La división solo aplica a archivos PDF.", color=WARNING)
            return

        original_path = os.path.abspath(it["path"])
        if not os.path.isfile(original_path):
            _snack(self.page, "No se encontró el PDF en disco.", color=DANGER)
            return

        self._show_split_pdf_dialog(item_key, original_path)

    def _show_split_pdf_dialog(self, item_key: str, source_path: str):
        from Src.Model.pdf_split import (
            PageRange,
            PdfSplitError,
            build_summary_text,
            get_pdf_page_count,
        )

        source_name = os.path.basename(source_path)
        try:
            total_pages = get_pdf_page_count(Path(source_path))
        except PdfSplitError as exc:
            _snack(self.page, str(exc), color=DANGER)
            return

        mode_holder = ["per_range"]
        group_holder: list[str] = []
        range_rows: list[dict] = []
        summary_ctl = ft.Text("", size=12, color=TEXT_SUB)
        ranges_col = ft.Column(spacing=6)
        add_range_btn = ft.Button(
            content="+ Agregar rango",
            icon=ft.Icons.ADD,
            bgcolor="transparent",
            style=ft.ButtonStyle(
                color=PRIMARY,
                side=ft.BorderSide(width=1, color=PRIMARY),
                shape=ft.RoundedRectangleBorder(radius=8),
            ),
        )
        full_range_btn = _outline_btn(
            "Rango completo (1–N)",
            lambda _: None,
            icon=ft.Icons.SELECT_ALL,
        )
        ranges_section = ft.Container(
            content=ft.Column([
                ft.Text("Rangos de páginas", size=13, weight=ft.FontWeight.W_600, color=TEXT_MAIN),
                _micro_hint(
                    "Indica inicio y fin de cada bloque. Ej.: Inicio 1, Fin 7 y otra fila 8-11. "
                    "Las páginas que no entren en ningún rango no se exportan."
                ),
                ranges_col,
                ft.Row([add_range_btn, full_range_btn], spacing=8, wrap=True),
            ], spacing=8),
            visible=True,
        )

        existing_groups = sorted({it["group"] for it in self.items})
        new_grp = max(existing_groups, default=0) + 1
        group_options = []
        for g in existing_groups:
            n = sum(1 for x in self.items if x["group"] == g)
            group_options.append(ft.DropdownOption(
                key=str(g),
                text=f"Grupo {g}  —  {n} archivo{'s' if n != 1 else ''}",
            ))
        group_options.append(ft.DropdownOption(
            key=str(new_grp),
            text=f"Nuevo grupo  —  Grupo {new_grp}",
        ))
        group_holder.append(str(new_grp))
        group_dd = ft.Dropdown(
            hint_text="Selecciona grupo",
            value=str(new_grp),
            options=group_options,
            width=400,
            border_color=CARD_BORDER,
            on_select=lambda e: group_holder.__setitem__(0, e.control.value or str(new_grp)),
        )

        def _parse_ranges() -> list[PageRange]:
            out: list[PageRange] = []
            for row in range_rows:
                try:
                    start = int((row["start"].value or "").strip())
                    end = int((row["end"].value or "").strip())
                except ValueError:
                    raise PdfSplitError("Usa números válidos en inicio y fin de cada rango.")
                out.append(PageRange(start, end))
            return out

        def _refresh_summary(_=None):
            mode = mode_holder[0]
            try:
                if mode == "all_pages":
                    text, err = build_summary_text(mode, [], total_pages)
                else:
                    text, err = build_summary_text(mode, _parse_ranges(), total_pages)
            except PdfSplitError as exc:
                text, err = "", str(exc)
            if err:
                summary_ctl.value = err
                summary_ctl.color = DANGER
            else:
                summary_ctl.value = text
                summary_ctl.color = TEXT_SUB
            try:
                self.page.update()
            except Exception:
                pass

        def _remove_range_row(row_ui: ft.Control):
            if len(range_rows) <= 1:
                return
            if row_ui in ranges_col.controls:
                ranges_col.controls.remove(row_ui)
            range_rows[:] = [r for r in range_rows if r["row"] is not row_ui]
            _refresh_summary()

        def _add_range_row(start: str = "1", end: str = "1"):
            start_tf = ft.TextField(
                label="Inicio",
                value=start,
                width=90,
                dense=True,
                keyboard_type=ft.KeyboardType.NUMBER,
                border_color=CARD_BORDER,
                on_change=_refresh_summary,
            )
            end_tf = ft.TextField(
                label="Fin",
                value=end,
                width=90,
                dense=True,
                keyboard_type=ft.KeyboardType.NUMBER,
                border_color=CARD_BORDER,
                on_change=_refresh_summary,
            )
            row_ui = ft.Row([
                start_tf,
                end_tf,
                ft.IconButton(
                    ft.Icons.REMOVE_CIRCLE_OUTLINE,
                    icon_color=DANGER,
                    icon_size=18,
                    tooltip="Quitar rango",
                    on_click=lambda _, r=None: None,
                ),
            ], spacing=8)
            rm_btn = row_ui.controls[2]
            rm_btn.on_click = lambda _, ui=row_ui: _remove_range_row(ui)
            range_rows.append({"start": start_tf, "end": end_tf, "row": row_ui})
            ranges_col.controls.append(row_ui)
            _refresh_summary()

        def _on_mode_change(e: ft.ControlEvent):
            mode_holder[0] = e.control.value or "per_range"
            ranges_section.visible = mode_holder[0] != "all_pages"
            _refresh_summary()

        def _fill_full_range(_):
            ranges_col.controls.clear()
            range_rows.clear()
            _add_range_row("1", str(total_pages))

        add_range_btn.on_click = lambda _: _add_range_row()
        full_range_btn.on_click = _fill_full_range

        mode_radio = ft.RadioGroup(
            value="per_range",
            on_change=_on_mode_change,
            content=ft.Column([
                _split_mode_option(
                    "all_pages",
                    "Separar todas las hojas",
                    "Ej.: PDF de 20 páginas → 20 archivos (uno por hoja: doc_hoja_001, doc_hoja_002…).",
                ),
                _split_mode_option(
                    "per_range",
                    "Un PDF por cada rango",
                    "Ej.: rangos 1-7 y 8-11 → 2 archivos (uno con pág. 1-7 y otro con 8-11).",
                ),
                _split_mode_option(
                    "per_page_in_ranges",
                    "Un PDF por cada página (solo en los rangos)",
                    "Ej.: rangos 1-7 y 8-11 → 11 archivos (7 + 4, cada página por separado).",
                ),
                _split_mode_option(
                    "merge_ranges",
                    "Unir todos los rangos en un solo PDF",
                    "Ej.: 1-7 y 9-10 → 1 archivo con esas páginas; la 8 queda fuera si no la incluyes.",
                ),
            ], spacing=2),
        )

        _add_range_row("1", str(min(1, total_pages)))

        def _cancel(_):
            self.page.pop_dialog()

        def _confirm(_):
            mode = mode_holder[0]
            try:
                if mode != "all_pages":
                    ranges = _parse_ranges()
                    _, err = build_summary_text(mode, ranges, total_pages)
                    if err:
                        _snack(self.page, err, color=DANGER)
                        return
                else:
                    ranges = []
                    _, err = build_summary_text(mode, [], total_pages)
                    if err:
                        _snack(self.page, err, color=DANGER)
                        return
            except PdfSplitError as exc:
                _snack(self.page, str(exc), color=DANGER)
                return

            try:
                group = int(group_holder[0] or str(new_grp))
            except ValueError:
                group = new_grp

            self.page.pop_dialog()
            self._apply_split_pdf(item_key, group, mode, ranges)

        header = ft.Row([
            ft.Icon(ft.Icons.CALL_SPLIT, color=PRIMARY, size=22),
            ft.Column([
                ft.Text("Dividir PDF", size=16, weight=ft.FontWeight.BOLD, color=TEXT_MAIN),
                ft.Text(source_name, size=12, color=TEXT_SUB,
                        overflow=ft.TextOverflow.ELLIPSIS),
            ], spacing=2, expand=True),
            _chip_badge(f"Total: {total_pages} pág.", PRIMARY, "#EFF6FF"),
        ], spacing=10)

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Container(),
            content=ft.Container(
                content=ft.Column([
                    header,
                    ft.Divider(height=1, color=CARD_BORDER),
                    ft.Text("Modo de separación", size=13, weight=ft.FontWeight.W_600, color=TEXT_MAIN),
                    _micro_hint("Elige cómo quieres generar los PDFs a partir de este archivo."),
                    mode_radio,
                    ranges_section,
                    ft.Text("Grupo destino", size=13, weight=ft.FontWeight.W_600, color=TEXT_MAIN),
                    _micro_hint(
                        "Los archivos nuevos se agregarán a este grupo en la lista. "
                        "Puedes elegir uno existente o crear uno nuevo."
                    ),
                    group_dd,
                    ft.Text("Vista previa del resultado", size=12, weight=ft.FontWeight.W_500, color=TEXT_SUB),
                    ft.Container(
                        content=summary_ctl,
                        bgcolor="#F8FBFF",
                        border=ft.Border.all(1, "#D8E8FA"),
                        border_radius=8,
                        padding=10,
                    ),
                    ft.Text(
                        "El PDF original se quitará de la lista y se agregarán los archivos generados.",
                        size=11,
                        color=TEXT_SUB,
                    ),
                ], spacing=12, tight=True, scroll=ft.ScrollMode.AUTO),
                width=520,
                padding=ft.Padding.only(top=4),
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=_cancel),
                ft.ElevatedButton(
                    "Confirmar",
                    bgcolor=PRIMARY,
                    color="#FFFFFF",
                    on_click=_confirm,
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        _refresh_summary()
        self.page.show_dialog(dlg)

    def _apply_split_pdf(
        self,
        item_key: str,
        group: int,
        mode: str,
        ranges: list,
    ):
        from Src.Model.pdf_split import PageRange, PdfSplitError, split_pdf

        it = self._find_item_by_key(item_key)
        if it is None:
            return

        source_path = os.path.abspath(it["path"])
        source_name = os.path.basename(source_path)

        try:
            base_name = _safe_filename(Path(source_path).stem)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            split_dir = Path(tempfile.gettempdir()) / "unificador_pdf_split" / f"{base_name}_{stamp}"
            typed_ranges = [
                r if isinstance(r, PageRange) else PageRange(r.start, r.end)
                for r in ranges
            ]
            outputs = split_pdf(
                Path(source_path),
                mode,  # type: ignore[arg-type]
                typed_ranges,
                split_dir,
                base_name,
            )
            new_paths = [str(p) for p in outputs]

            self.items = [x for x in self.items if self._item_key(x) != item_key]
            max_order = max((x["order"] for x in self.items if x["group"] == group), default=0)
            grp_slot = self._get_group_slot_kind(group)
            for idx, p in enumerate(new_paths, start=1):
                self.items.append({
                    "id": self._new_item_id(),
                    "path": p,
                    "kind": "pdf",
                    "slot_kind": grp_slot,
                    "group": group,
                    "order": max_order + idx,
                    "sheets": ["portada"],
                })

            self._normalize_orders()
            self._refresh_display()
            _notify_task_done(
                self.page,
                "PDF dividido correctamente",
                f"{len(new_paths)} archivo(s) en grupo {group}",
            )
            self.log(f"✅ '{source_name}' dividido en {len(new_paths)} archivo(s) (modo {mode}).")

        except PdfSplitError as exc:
            _snack(self.page, str(exc), color=DANGER)
            self.log(f"❌ Error al dividir '{source_name}': {exc}")
        except Exception as exc:
            _snack(self.page, f"No se pudo dividir el PDF: {exc}", color=DANGER)
            self.log(f"❌ Error al dividir '{source_name}': {exc}")

    def _normalize_incoming_paths(self, raw_paths: list[str]) -> list[str]:
        unique: list[str] = []
        seen: set[str] = set()
        for p in raw_paths:
            ap = os.path.abspath(p)
            key = os.path.normcase(ap)
            if key in seen:
                continue
            seen.add(key)
            unique.append(ap)
        return unique

    def _add_with_group_picker(self, paths: list[str], allow_existing_duplicates: bool = False) -> None:
        if not paths:
            return
        if self.items:
            self._ask_group(lambda grp: self._add_paths_to_group(paths, grp, allow_existing_duplicates=allow_existing_duplicates))
        else:
            self._add_paths_to_group(paths, 1, allow_existing_duplicates=allow_existing_duplicates)

    def _handle_incoming_paths(self, raw_paths: list[str]) -> None:
        incoming = self._normalize_incoming_paths(raw_paths)
        if not incoming:
            return

        existing_keys = {os.path.normcase(it["path"]): it["path"] for it in self.items}
        duplicated = [p for p in incoming if os.path.normcase(p) in existing_keys]
        fresh = [p for p in incoming if os.path.normcase(p) not in existing_keys]

        if not duplicated:
            self._add_with_group_picker(incoming)
            return

        dup_names = [os.path.basename(p) for p in duplicated]
        preview = "\n".join(f"- {n}" for n in dup_names[:6])
        if len(dup_names) > 6:
            preview += f"\n- ... y {len(dup_names) - 6} archivo(s) más"

        def _cancel(_):
            self.page.pop_dialog()

        def _add_new_only(_):
            self.page.pop_dialog()
            if not fresh:
                _snack(self.page, "No hay archivos nuevos para agregar.", color=WARNING)
                return
            self._add_with_group_picker(fresh)

        def _add_anyway(_):
            self.page.pop_dialog()
            self._add_with_group_picker(incoming, allow_existing_duplicates=True)

        def _replace_existing(_):
            self.page.pop_dialog()
            dup_keys = {os.path.normcase(p) for p in duplicated}
            self.items = [
                it for it in self.items
                if os.path.normcase(it["path"]) not in dup_keys
            ]
            self._normalize_orders()
            self._add_with_group_picker(incoming)

        dlg = ft.AlertDialog(
            title=ft.Text("Archivos ya agregados"),
            content=ft.Container(
                content=ft.Column([
                    ft.Text(
                        "Estos archivos ya están en la lista:\n\n"
                        f"{preview}\n\n"
                        "Elige si quieres agregar solo los nuevos o reemplazar los existentes.",
                        size=12,
                        color=TEXT_SUB,
                    ),
                ], tight=True, spacing=10),
                padding=ft.Padding.only(top=6),
                width=420,
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=_cancel),
                ft.TextButton("Agregar solo nuevos", on_click=_add_new_only),
                ft.TextButton("Agregar de todas maneras", on_click=_add_anyway),
                ft.ElevatedButton(
                    "Reemplazar existentes",
                    bgcolor=DANGER,
                    color="#FFFFFF",
                    on_click=_replace_existing,
                ),
            ],
        )
        self.page.show_dialog(dlg)

    def _ask_group(self, callback) -> None:
        """Show a dialog so the user can choose an existing group or create a new one."""
        existing = sorted({it["group"] for it in self.items})
        new_grp  = max(existing, default=0) + 1

        options = []
        for g in existing:
            n = sum(1 for x in self.items if x["group"] == g)
            label = f"Grupo {g}  —  {n} archivo{'s' if n != 1 else ''}"
            options.append(ft.DropdownOption(key=str(g), text=label))
        options.append(ft.DropdownOption(
            key=str(new_grp),
            text=f"Nuevo grupo  —  Grupo {new_grp}",
        ))

        chosen = [str(new_grp)]
        dd = ft.Dropdown(
            value=str(new_grp),
            options=options,
            width=300,
            on_select=lambda e: chosen.__setitem__(0, e.control.value),
        )

        def _ok(_):
            grp = int(chosen[0]) if chosen[0] else new_grp
            self.page.pop_dialog()
            callback(grp)

        def _cancel(_):
            self.page.pop_dialog()

        dlg = ft.AlertDialog(
            title=ft.Text("¿En qué grupo agregar los archivos?"),
            content=ft.Container(
                content=ft.Column([
                    ft.Text(
                        "Elige dónde colocar los nuevos archivos.",
                        size=12, color=TEXT_SUB,
                    ),
                    dd,
                ], tight=True, spacing=12),
                padding=ft.Padding.only(top=6),
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=_cancel),
                ft.ElevatedButton(
                    "Agregar aquí",
                    bgcolor=PRIMARY, color="#FFFFFF",
                    on_click=_ok,
                ),
            ],
        )
        self.page.show_dialog(dlg)

    def _add_paths_to_group(self, paths: list[str], group: int,
                            allow_existing_duplicates: bool = False) -> None:
        from Src.Model.manual_merge import detect_kind
        existing_paths = {os.path.normcase(os.path.abspath(x["path"])) for x in self.items}
        added = 0
        for ap in paths:
            ap = os.path.abspath(ap)
            ap_key = os.path.normcase(ap)
            if not allow_existing_duplicates and ap_key in existing_paths:
                continue
            kind = detect_kind(Path(ap))
            sheets = ["portada"]
            if kind == "excel":
                sheets = self._load_excel_sheets(ap)
            max_order = max(
                (x["order"] for x in self.items if x["group"] == group), default=0
            ) + 1
            grp_slot = self._get_group_slot_kind(group)
            self.items.append({
                "id": self._new_item_id(),
                "path": ap, "kind": kind,
                "slot_kind": grp_slot,
                "group": group,
                "order": max_order, "sheets": sheets,
            })
            if not allow_existing_duplicates:
                existing_paths.add(ap_key)
            added += 1
        self._normalize_orders()
        self._refresh_display()
        if added:
            _snack(self.page, f"{added} archivo(s) agregado(s) al Grupo {group}.")

    def _on_add_files(self, _):
        self.picker.pick_files(
            self._after_add_files,
            allowed_extensions=["pdf", "doc", "docx", "xls", "xlsx", "xlsm", "xml"],
        )

    def _after_add_files(self, e: ft.FilePickerResultEvent):
        if not e.files:
            return
        pending = [f.path for f in e.files if f.path]
        self._handle_incoming_paths(pending)

    def _on_add_folder(self, _):
        self.picker.pick_dir(self._after_add_folder)

    def _after_add_folder(self, e: ft.FilePickerResultEvent):
        if not e.path:
            return
        supported = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".xml"}

        found: list[str] = []
        for root_dir, _dirs, files in os.walk(e.path):
            for fn in sorted(files, key=_natural_key):
                if fn.startswith("~$"):
                    continue
                if os.path.splitext(fn)[1].lower() in supported:
                    ap = os.path.abspath(os.path.join(root_dir, fn))
                    found.append(ap)

        if not found:
            return
        self._handle_incoming_paths(found)

    def _load_excel_sheets(self, path: str) -> list[str]:
        cached = self._excel_sheet_cache.get(path)
        if cached is not None:
            return cached
        names: list[str] = []
        try:
            import pythoncom, win32com.client  # type: ignore
            pythoncom.CoInitialize()
            excel = wb = None
            try:
                excel = win32com.client.DispatchEx("Excel.Application")
                excel.Visible = False; excel.DisplayAlerts = False
                wb = excel.Workbooks.Open(path, ReadOnly=True, UpdateLinks=0)
                for ws in wb.Worksheets:
                    n = str(ws.Name).strip()
                    if n:
                        names.append(n)
            finally:
                if wb: wb.Close(SaveChanges=False)
                if excel: excel.Quit()
                pythoncom.CoUninitialize()
        except Exception:
            names = ["portada"]
        self._excel_sheet_cache[path] = names or ["portada"]
        return self._excel_sheet_cache[path]

    def get_sheets_for(self, path: str) -> list[str]:
        it = next((x for x in self.items if x["path"] == path), None)
        if it is None:
            return ["portada"]
        col = None
        # Try to read from UI controls (sheet_col inside the row)
        # For simplicity we store sheets in items dict
        return it.get("sheets") or ["portada"]


# ===========================================================================
#  LOG PANEL
# ===========================================================================

class LogPanel:
    def __init__(self, page: ft.Page, picker: Picker | None = None, license_status=None):
        self.page = page
        self.picker = picker
        self.license_status = license_status
        self._lines: list[str] = []
        self._expanded = False
        p = get_palette()
        self._text = ft.Text("", size=scaled(FS_SMALL), font_family="monospace",
                             selectable=True, color=p.text_main)
        self._body = ft.Container(
            content=ft.Column([self._text], scroll=ft.ScrollMode.AUTO),
            bgcolor=p.log_bg,
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            height=140,
            visible=False,   # starts collapsed
        )
        self._toggle_icon = ft.Icon(ft.Icons.EXPAND_MORE, size=18, color=TEXT_SUB)
        self._count_label = ft.Text("0 entradas", size=scaled(FS_SMALL), color=TEXT_SUB)
        self._title_label = ft.Text(
            "Registro de actividad", size=scaled(FS_SMALL),
            weight=ft.FontWeight.W_500, color=TEXT_SUB,
        )

        self._toggle_row = ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.TERMINAL_OUTLINED, size=15, color=TEXT_SUB),
                self._title_label,
                self._count_label,
                ft.Container(expand=True),
                ft.IconButton(ft.Icons.SAVE_ALT, icon_color=PRIMARY,
                              tooltip="Exportar log", icon_size=16,
                              on_click=self._export),
                ft.IconButton(ft.Icons.DELETE_SWEEP, icon_color=p.text_muted,
                              tooltip="Limpiar", icon_size=16,
                              on_click=self._clear),
                self._toggle_icon,
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor=p.log_bar_bg,
            border=ft.Border(top=ft.BorderSide(width=1, color=CARD_BORDER)),
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            on_click=self._toggle,
        )

        self.view = ft.Column([self._toggle_row, self._body], spacing=0)

    def refresh_visuals(self) -> None:
        p = get_palette()
        self._text.size = scaled(FS_SMALL)
        self._text.color = p.text_main
        self._body.bgcolor = p.log_bg
        self._toggle_row.bgcolor = p.log_bar_bg
        self._toggle_row.border = ft.Border(top=ft.BorderSide(width=1, color=CARD_BORDER))
        self._title_label.size = scaled(FS_SMALL)
        self._title_label.color = TEXT_SUB
        self._count_label.size = scaled(FS_SMALL)
        self._count_label.color = TEXT_SUB
        self._toggle_icon.color = TEXT_SUB

    def _toggle(self, _):
        self._expanded = not self._expanded
        self._body.visible = self._expanded
        self._toggle_icon.name = (
            ft.Icons.EXPAND_LESS if self._expanded else ft.Icons.EXPAND_MORE
        )
        try:
            self.page.update()
        except Exception:
            pass

    def append(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self._lines.append(f"[{ts}] {msg}")
        if len(self._lines) > 2000:
            self._lines = self._lines[-2000:]
        self._text.value = "\n".join(self._lines)
        self._count_label.value = f"{len(self._lines)} entrada{'s' if len(self._lines) != 1 else ''}"

    def _clear(self, e):
        if getattr(e, "control", None):
            pass
        self._lines.clear()
        self._text.value = ""
        self._count_label.value = "0 entradas"
        try:
            self.page.update()
        except Exception:
            pass

    def _build_export_text(self) -> str:
        lic = self.license_status
        lic_line = "Sin licencia activa"
        if lic and getattr(lic, "valid", False) and lic.claims:
            lic_line = (
                f"Válida — {lic.claims.licensee} — vence {lic.claims.expires_on.isoformat()}"
            )
        elif lic:
            lic_line = lic.message
        header = "\n".join([
            f"{PRODUCT_NAME} v{APP_VERSION}",
            f"Fecha exportación: {datetime.now().isoformat(timespec='seconds')}",
            f"Sistema: {platform.system()} {platform.release()}",
            f"ID equipo: {get_machine_request_code()}",
            f"Licencia: {lic_line}",
            "---",
        ])
        return header + "\n" + "\n".join(self._lines)

    def _export(self, e):
        e.control.focus()
        if not self.picker:
            _snack(self.page, "Exportación no disponible.", color=WARNING)
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.picker.save_file(
            self._after_export_save,
            file_name=f"unificador_log_{stamp}.txt",
            allowed_extensions=["txt"],
        )

    def _after_export_save(self, e: ft.FilePickerResultEvent):
        if not e.path:
            return
        try:
            Path(e.path).write_text(self._build_export_text(), encoding="utf-8")
            _snack(self.page, f"Log exportado: {e.path}")
        except Exception as exc:
            _snack(self.page, f"No se pudo exportar: {exc}", color=DANGER)


# ===========================================================================
#  LICENSE GATE
# ===========================================================================

class LicenseGate:
    def __init__(self, page: ft.Page, on_success: Callable, initial_status):
        self.page = page
        self.on_success = on_success
        self.initial_status = initial_status
        self._token_field = ft.TextField(
            label="Licencia",
            hint_text="Pega aqui la licencia firmada",
            multiline=True,
            min_lines=4,
            max_lines=7,
            border_color=CARD_BORDER,
        )
        self._message = ft.Text("", size=12, color=TEXT_SUB)
        self._stored_status = ft.Text("", size=12, color=TEXT_SUB)
        self._machine_code = ft.TextField(
            label="ID del equipo",
            value=get_machine_request_code(),
            read_only=True,
            border_color=CARD_BORDER,
            text_style=ft.TextStyle(font_family="monospace"),
        )

    def _setup_page(self):
        p = self.page
        p.title = f"Activacion | {get_product_name()}"
        _apply_theme_from_settings(p, load_settings())
        p.theme = ft.Theme(
            color_scheme_seed=PRIMARY,
            visual_density=ft.VisualDensity.STANDARD,
        )
        p.bgcolor = get_palette().surface
        p.padding = 0
        p.window.width = 920
        p.window.height = 680
        p.window.min_width = 760
        p.window.min_height = 560
        p.fonts = {"monospace": "Consolas"}

    def _refresh_status(self):
        status = self.initial_status
        self._stored_status.value = status.message
        self._stored_status.color = WARNING if status.source == "stored" else TEXT_SUB
        if status.claims:
            self._message.value = (
                f"Cliente: {status.claims.licensee} · Vence: {status.claims.expires_on.isoformat()}"
            )
            self._message.color = TEXT_SUB
        else:
            self._message.value = "Solicita una licencia ligada a este equipo o una licencia abierta."
            self._message.color = TEXT_SUB

    def _copy_machine_code(self, _):
        try:
            page_clipboard = getattr(self.page, "set_clipboard", None)
            if callable(page_clipboard):
                page_clipboard(self._machine_code.value or "")
            else:
                _copy_text_to_clipboard(self._machine_code.value or "")
            _snack(self.page, "ID del equipo copiado.")
        except Exception as exc:
            _snack(self.page, f"No se pudo copiar el ID del equipo: {exc}", color=DANGER)

    def _clear_local_license(self, _):
        clear_installed_license()
        self.initial_status = load_installed_license()
        self._refresh_status()
        _snack(self.page, "Licencia local eliminada.", color=WARNING)
        self.page.update()

    def _activate(self, _):
        status = install_license_token(self._token_field.value or "")
        self._stored_status.value = status.message
        self._stored_status.color = SUCCESS if status.valid else DANGER
        if status.valid:
            self._token_field.value = ""
            self.page.update()
            self.on_success(status)
            return
        self.page.update()

    def show(self):
        self._setup_page()
        self._refresh_status()
        self.page.controls.clear()

        hero = ft.Container(
            content=ft.Column([
                ft.Icon(ft.Icons.LOCK_OPEN_ROUNDED, size=52, color=PRIMARY),
                ft.Text(
                    f"{get_product_name()} - Activacion",
                    size=24,
                    weight=ft.FontWeight.BOLD,
                    color=TEXT_MAIN,
                ),
                ft.Text(
                    "Antes de abrir la aplicacion, valida una licencia local con fecha de expiracion.",
                    size=13,
                    color=TEXT_SUB,
                    text_align=ft.TextAlign.CENTER,
                ),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=10),
        )

        machine_card = _card(
            _section_title("Equipo actual"),
            _section_hint("Comparte este ID; ese mismo valor se usa para generar la licencia ligada al equipo."),
            self._machine_code,
            ft.Row([
                _outline_btn("Copiar ID", self._copy_machine_code, icon=ft.Icons.CONTENT_COPY),
                _outline_btn("Borrar licencia local", self._clear_local_license, icon=ft.Icons.DELETE_OUTLINE, color=WARNING),
            ], spacing=10, wrap=True),
        )

        activation_card = _card(
            _section_title("Activar licencia"),
            _section_hint("Pega la licencia firmada y se guardara localmente para aperturas futuras."),
            self._token_field,
            self._stored_status,
            self._message,
            ft.Row([
                _primary_btn("Activar y abrir", self._activate, icon=ft.Icons.VERIFIED_USER),
            ], spacing=10),
        )

        self.page.add(
            ft.Container(
                content=ft.Column([
                    hero,
                    ft.Container(
                        content=ft.ResponsiveRow([
                            ft.Container(content=machine_card, col={"sm": 12, "md": 6}),
                            ft.Container(content=activation_card, col={"sm": 12, "md": 6}),
                        ], run_spacing=16, spacing=16),
                        width=920,
                    ),
                ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=18),
                alignment=ft.Alignment(0, 0),
                padding=ft.Padding.symmetric(horizontal=20, vertical=28),
                expand=True,
            )
        )
        self.page.update()


# ===========================================================================
#  MAIN APP
# ===========================================================================

class UnificadorApp:
    def __init__(self, page: ft.Page, license_status=None):
        self.page = page
        self.license_status = license_status
        self._settings = load_settings()
        self._last_output_paths: list[str] = []
        self._available_printers = []
        self._log_queue: queue.Queue = queue.Queue()
        self._running = False
        self._polling_active = True
        self._poll_timer: threading.Timer | None = None
        self._pending_pdf_excel_paths: list[str] = []
        self._pending_pdf_word_paths: list[str] = []
        self._active_mode = "Manual"
        self._init_status_controls()
        self._setup_page()
        self._build_ui()
        self.page.on_disconnect = self._on_page_disconnect
        self._poll_log()
        threading.Thread(target=self._check_updates_background, daemon=True).start()

    # --- page config ---------------------------------------------------------

    def _setup_page(self):
        p = self.page
        p.title = PRODUCT_NAME
        _apply_theme_from_settings(p, self._settings)
        p.theme = ft.Theme(
            color_scheme_seed=PRIMARY,
            visual_density=ft.VisualDensity.STANDARD,
        )
        p.bgcolor = SURFACE
        p.padding = 0
        p.window.width = 1100
        p.window.height = 750
        p.window.min_width = 900
        p.window.min_height = 600
        p.fonts = {"monospace": "Consolas"}

    def _init_status_controls(self) -> None:
        """Widgets de barra superior; deben existir antes de construir pestañas."""
        self._progress = ft.ProgressBar(
            value=0, color=PRIMARY, bgcolor="#E3F2FD",
            height=3, border_radius=0, visible=False,
        )
        self._progress_ring = ft.ProgressRing(
            width=18, height=18, stroke_width=2,
            color=PRIMARY, visible=False,
        )
        self._status_text = ft.Text("Listo.", size=FS_SMALL, color=TEXT_SUB)
        self._start_btn = ft.Button(
            content="Guardar y unir",
            icon=ft.Icons.MERGE_TYPE,
            bgcolor=SUCCESS, color="#FFFFFF",
            style=ft.ButtonStyle(
                animation_duration=200,
                shape=ft.RoundedRectangleBorder(radius=8),
            ),
            on_click=self._on_start,
        )

    # --- build ---------------------------------------------------------------

    def _build_ui(self):
        self.picker = Picker(self.page)
        self._init_status_controls()

        self._manual   = ManualTab(
            self.page, self.picker, self._qlog, self._sync_ui_state,
            on_pdf_to_excel=self._on_pdf_to_excel,
            on_pdf_to_word=self._on_pdf_to_word,
        )
        self._ingresos = IngresosTab(
            self.page, self.picker, self._qlog, self._sync_ui_state,
        )
        self._anexos = AnexosTab(
            self.page, self.picker, self._qlog, self._sync_ui_state,
        )
        self._log_panel = LogPanel(self.page, picker=self.picker, license_status=self.license_status)
        self._license_text = ft.Text(
            describe_installed_license(self.license_status),
            size=FS_SMALL,
            color="rgba(255,255,255,0.78)",
            overflow=ft.TextOverflow.ELLIPSIS,
            max_lines=1,
            no_wrap=False,
        )

        self._print_after_merge = ft.Checkbox(
            label="Imprimir PDFs unidos al terminar",
            value=False,
            check_color="#FFFFFF",
            fill_color=PRIMARY,
            active_color="#FFFFFF",
        )
        self._printer_dropdown = ft.Dropdown(
            width=340,
            dense=True,
            hint_text="Impresora",
            border_color=CARD_BORDER,
            on_select=lambda _: self._update_print_controls(),
        )
        self._printer_info = ft.Text("Cargando impresoras...", size=scaled(FS_SMALL), color=TEXT_SUB)
        self._refresh_printers_btn = ft.IconButton(
            ft.Icons.REFRESH,
            icon_color=PRIMARY,
            tooltip="Actualizar impresoras",
            icon_size=18,
            on_click=self._on_refresh_printers,
        )

        # ── CTA button (created early with status; see top of _build_ui) ───

        # ── Top app bar ──────────────────────────────────────────────────
        self._theme_btn = ft.IconButton(
            icon=ft.Icons.LIGHT_MODE if self._settings.theme_mode == "dark" else ft.Icons.DARK_MODE,
            icon_color="rgba(255,255,255,0.85)",
            tooltip="Tema claro/oscuro",
            icon_size=20,
            on_click=self._toggle_theme,
        )
        self._help_btn = ft.PopupMenuButton(
            icon=ft.Icons.HELP_OUTLINE,
            icon_color="rgba(255,255,255,0.85)",
            tooltip="Ayuda",
            items=[
                ft.PopupMenuItem(
                    content="Ver bienvenida",
                    on_click=lambda _: self._show_welcome_again(),
                ),
            ],
        )
        appbar = ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.PICTURE_AS_PDF, color="#FFFFFF", size=24),
                ft.Text(PRODUCT_NAME, size=FS_TITLE,
                        weight=ft.FontWeight.BOLD, color="#FFFFFF"),
                ft.Container(expand=True),
                ft.Container(
                    content=ft.Text(
                        f"v{APP_VERSION_SHORT}",
                        size=FS_MICRO,
                        color="rgba(255,255,255,0.6)",
                    ),
                    tooltip="Clic para texto normal (100%)",
                    on_click=lambda _: self._set_font_scale(1.0),
                ),
                self._help_btn,
                self._theme_btn,
                ft.IconButton(ft.Icons.TEXT_INCREASE, icon_color="rgba(255,255,255,0.7)",
                              tooltip="Texto grande", icon_size=18,
                              on_click=lambda _: self._set_font_scale(1.1)),
                ft.IconButton(ft.Icons.FORMAT_SIZE, icon_color="rgba(255,255,255,0.7)",
                              tooltip="Texto normal (100%)", icon_size=18,
                              on_click=lambda _: self._set_font_scale(1.0)),
                ft.IconButton(ft.Icons.TEXT_DECREASE, icon_color="rgba(255,255,255,0.7)",
                              tooltip="Texto pequeño", icon_size=18,
                              on_click=lambda _: self._set_font_scale(0.9)),
                ft.Container(
                    content=self._license_text,
                    width=200,
                ),
                self._progress_ring,
                self._status_text,
                self._start_btn,
                ft.IconButton(
                    ft.Icons.REFRESH, icon_color="rgba(255,255,255,0.7)",
                    tooltip="Reiniciar app", icon_size=20,
                    on_click=self._on_restart,
                ),
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            gradient=ft.LinearGradient(
                begin=ft.Alignment(-1, 0), end=ft.Alignment(1, 0),
                colors=[PRIMARY, "#1976D2"],
            ),
            padding=ft.Padding.symmetric(horizontal=20, vertical=12),
            shadow=ft.BoxShadow(blur_radius=6, color="#22000000",
                                offset=ft.Offset(0, 2)),
        )
        self._print_bar = ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.Icons.PRINT, size=18, color=PRIMARY),
                    self._printer_dropdown,
                    self._refresh_printers_btn,
                    self._print_after_merge,
                ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER, wrap=True),
                self._printer_info,
            ], spacing=6),
            bgcolor=get_palette().print_bar_bg,
            border=ft.Border(bottom=ft.BorderSide(width=1, color=CARD_BORDER)),
            padding=ft.Padding.symmetric(horizontal=16, vertical=8),
        )
        self._appbar = appbar
        self._title_text = appbar.content.controls[1]

        self._mode_tabs = ft.Tabs(
            length=3,
            selected_index=0,
            animation_duration=200,
            on_change=self._on_mode_tab_change,
            expand=True,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    ft.TabBar(
                        tabs=[
                            ft.Tab(label="Manual"),
                            ft.Tab(label="Ingresos"),
                            ft.Tab(label="Anexos"),
                        ],
                    ),
                    ft.TabBarView(
                        expand=True,
                        controls=[
                            ft.Container(content=self._manual.view, expand=True),
                            ft.Container(content=self._ingresos.view, expand=True),
                            ft.Container(content=self._anexos.view, expand=True),
                        ],
                    ),
                ],
            ),
        )

        # ── Main layout: appbar + list (expand) + thin log strip ─────────
        self.page.add(
            ft.Column([
                appbar,
                self._progress,
                self._print_bar,
                self._mode_tabs,
                self._log_panel.view,
            ], spacing=0, expand=True)
        )

        self._load_printers()
        self._log_panel.append("Listo. Agrega archivos y presiona 'Guardar y unir'.")
        self._apply_visual_refresh()

    def _load_printers(self, preferred: str | None = None):
        selected = preferred or self._printer_dropdown.value
        try:
            printers = list_printers()
        except Exception as exc:
            self._available_printers = []
            self._printer_dropdown.options = []
            self._printer_dropdown.value = None
            self._printer_dropdown.disabled = True
            self._printer_info.value = f"No se pudieron cargar las impresoras: {exc}"
            self._printer_info.color = DANGER
            self._update_print_controls()
            return

        self._available_printers = printers
        self._printer_dropdown.options = [
            ft.DropdownOption(
                key=printer.name,
                text=f"{printer.name} (predeterminada)" if printer.is_default else printer.name,
            )
            for printer in printers
        ]

        if not printers:
            self._printer_dropdown.value = None
            self._printer_dropdown.disabled = True
            self._printer_info.value = "No hay impresoras instaladas en Windows."
            self._printer_info.color = WARNING
            self._update_print_controls()
            return

        fallback = next((printer.name for printer in printers if printer.is_default), printers[0].name)
        valid_names = {printer.name for printer in printers}
        self._printer_dropdown.value = selected if selected in valid_names else fallback
        self._printer_dropdown.disabled = False
        self._printer_info.color = TEXT_SUB
        self._update_print_controls()

    def _update_print_controls(self):
        selected = self._printer_dropdown.value
        printer = next((item for item in self._available_printers if item.name == selected), None)

        if printer is None:
            if self._available_printers:
                self._printer_info.value = "Selecciona una impresora para imprimir."
                self._printer_info.color = WARNING
            return

        default_label = " · predeterminada" if printer.is_default else ""
        jobs_label = f" · {printer.jobs} trabajo(s)" if printer.jobs else ""
        batch_label = (
            f" · ultimo lote: {len(self._last_output_paths)} PDF(s)"
            if self._last_output_paths else ""
        )
        self._printer_info.value = f"{printer.name}{default_label} · {printer.status_text}{jobs_label}{batch_label}"
        self._printer_info.color = TEXT_SUB if printer.is_available else DANGER

    def _on_refresh_printers(self, _):
        current = self._printer_dropdown.value
        self._load_printers(preferred=current)
        try:
            self.page.update()
        except Exception:
            pass
        _snack(self.page, "Lista de impresoras actualizada.")

    def _print_output_batch(self, output_paths: list[str]) -> tuple[bool, str, str]:
        if not output_paths:
            return False, "Todavia no hay PDFs unidos para imprimir.", WARNING

        printer_name = self._printer_dropdown.value
        success_count = 0
        pdf_failures = 0
        printer_failures = 0
        unique_paths = []
        seen: set[str] = set()
        for raw in output_paths:
            resolved = str(Path(raw).resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            unique_paths.append(resolved)

        for raw in unique_paths:
            pdf_path = Path(raw)
            try:
                try:
                    pages = validate_pdf_for_print(pdf_path)
                except PdfPrintError as ve:
                    pdf_failures += 1
                    self._qlog(f"❌ PDF no listo para imprimir '{pdf_path.name}': {ve.message}")
                    continue
                size_mb = pdf_path.stat().st_size / (1024 * 1024)
                self._qlog(
                    f"📄 Listo para enviar a cola: {pdf_path.name} · {pages} pag. · {size_mb:.2f} MB"
                )
                result = print_pdf(pdf_path, printer_name=printer_name)
                self._qlog(
                    f"🖨️ {result.message} ({pdf_path.name}, {result.pages} pag., metodo={result.method})"
                )
                success_count += 1
            except subprocess.TimeoutExpired as exc:
                printer_failures += 1
                self._qlog(
                    f"❌ Tiempo agotado al imprimir '{pdf_path.name}' (impresora o motor sin respuesta): {exc}"
                )
            except PdfPrintError as exc:
                if exc.code.startswith("pdf_"):
                    pdf_failures += 1
                    self._qlog(f"❌ Error de PDF al imprimir '{pdf_path.name}': {exc.detail}")
                    continue

                printer_failures += 1
                self._qlog(f"❌ Error de impresora al imprimir '{pdf_path.name}': {exc.detail}")
                if exc.code in {"no_printers", "printer_missing", "printer_unavailable", "no_default_printer"}:
                    return False, exc.message, WARNING

        total = len(unique_paths)
        queue_hint = " Revisa la cola de la impresora en Windows si no sale papel."
        if success_count == total:
            label = "PDF" if total == 1 else "PDFs"
            return (
                True,
                f"Se enviaron {total} {label} a la cola de impresion de Windows.{queue_hint}",
                SUCCESS,
            )
        if success_count > 0:
            parts = [f"Se enviaron {success_count} de {total} PDF(s) a la cola de impresion."]
            if pdf_failures:
                parts.append(f"{pdf_failures} fallo(s) por PDF.")
            if printer_failures:
                parts.append(f"{printer_failures} fallo(s) por impresora.")
            parts.append("Revisa el registro.")
            parts.append(queue_hint.strip())
            return False, " ".join(parts), WARNING

        if pdf_failures:
            return False, "No se pudo imprimir ningun PDF unido porque hay archivos dañados o no legibles.", DANGER
        return False, "No se pudo enviar ningun PDF a la cola de impresion. Revisa el registro.", WARNING

    def _bg_print_after_merge(self, paths: list[str]) -> None:
        """Imprime en segundo plano; no bloquea la restauracion de la UI tras unir."""
        message = "Impresion enviada a la cola."
        color = SUCCESS
        try:
            printed, message, color = self._print_output_batch(paths)
            if not printed:
                self._qlog(
                    "ℹ️ Los PDFs unidos se generaron, pero la impresion por lote no se completo."
                )
        except Exception as exc:
            message = f"Error inesperado al imprimir: {exc}"
            color = DANGER
            self._qlog(f"❌ {message}")

        def _notify() -> None:
            ok = color == SUCCESS
            _notify_task_done(
                self.page,
                "Impresión enviada a cola" if ok else "Impresión con problemas",
                message,
                success=ok,
            )

        try:
            self.page.run_thread(_notify)
        except Exception:
            try:
                _notify()
            except Exception:
                pass

    def _apply_content_font_refresh(self) -> None:
        """Escala solo el área de trabajo; el appbar mantiene tamaño fijo."""
        self._printer_info.size = scaled(FS_SMALL)
        self._manual.refresh_visuals()
        self._log_panel.refresh_visuals()
        self.page.update()

    def _apply_visual_refresh(self) -> None:
        _apply_theme_from_settings(self.page, self._settings)
        self.page.bgcolor = get_palette().surface
        self._print_bar.bgcolor = get_palette().print_bar_bg
        self._print_bar.border = ft.Border(bottom=ft.BorderSide(width=1, color=CARD_BORDER))
        self._manual.refresh_visuals()
        self._log_panel.refresh_visuals()
        self.page.update()

    def _toggle_theme(self, _):
        dark = (self._settings.theme_mode or "light") == "dark"
        self._settings.theme_mode = "light" if dark else "dark"
        save_settings(self._settings)
        self._theme_btn.icon = (
            ft.Icons.LIGHT_MODE if self._settings.theme_mode == "dark" else ft.Icons.DARK_MODE
        )
        self._apply_visual_refresh()
        mode_label = "oscuro" if self._settings.theme_mode == "dark" else "claro"
        _snack(self.page, f"Tema {mode_label} activado.")

    def _on_mode_tab_change(self, e: ft.ControlEvent) -> None:
        try:
            idx = int(e.data) if e.data is not None else 0
        except (TypeError, ValueError):
            idx = getattr(e.control, "selected_index", 0) or 0
        modes = ("Manual", "Ingresos", "Anexos")
        self._active_mode = modes[idx] if 0 <= idx < len(modes) else "Manual"
        if hasattr(self, "_print_bar"):
            self._print_bar.visible = self._active_mode == "Manual"
        self._update_start_button_label()
        self._sync_ui_state()

    def _update_start_button_label(self) -> None:
        if not hasattr(self, "_start_btn"):
            return
        labels = {
            "Manual": "Guardar y unir",
            "Ingresos": "Procesar carpetas",
            "Anexos": "Generar anexos",
        }
        self._start_btn.content = labels.get(self._active_mode, "Guardar y unir")

    def _show_welcome_again(self) -> None:
        def _return_to_app() -> None:
            try:
                self.page.controls.clear()
                self.page.overlay.clear()
            except Exception:
                pass
            self._setup_page()
            self._build_ui()
            self._load_printers()
            self._sync_ui_state()
            self._log_panel.append("Pantalla de bienvenida cerrada.")

        WelcomeScreen(self.page, self._settings, _return_to_app).show()

    def _set_font_scale(self, scale: float):
        self._settings.font_scale = scale
        save_settings(self._settings)
        set_font_scale(scale)
        _sync_palette_aliases()
        self._apply_content_font_refresh()
        _snack(self.page, f"Tamaño de texto: {int(scale * 100)}%")

    def _report_progress(self, current: int, total: int, label: str) -> None:
        def _ui():
            self._status_text.value = f"{current} de {total} — {label}"
            self._status_text.color = "#FFFFFF"
            self._progress.value = (current / total) if total > 0 else None
            try:
                self.page.update()
            except Exception:
                pass
        try:
            self.page.run_thread(_ui)
        except Exception:
            _ui()

    def _check_updates_background(self) -> None:
        if not (UPDATE_MANIFEST_URL or "").strip():
            return
        from datetime import timedelta
        now = datetime.now()
        last = self._settings.last_update_check
        if last:
            try:
                prev = datetime.fromisoformat(last)
                if now - prev < timedelta(hours=24):
                    return
            except ValueError:
                pass
        info = fetch_update_info(UPDATE_MANIFEST_URL)
        self._settings.last_update_check = now.isoformat(timespec="seconds")
        save_settings(self._settings)
        if not info or not is_newer(info.version, APP_VERSION):
            return

        def _notify():
            def _open(_):
                if info.download_url:
                    webbrowser.open(info.download_url)
                self.page.pop_dialog()

            dlg = ft.AlertDialog(
                modal=True,
                title=ft.Text("Actualización disponible"),
                content=ft.Text(
                    f"Versión {info.version} disponible.\n\n{info.notes or ''}".strip(),
                    size=13,
                ),
                actions=[
                    ft.TextButton(content="Cerrar", on_click=lambda _: self.page.pop_dialog()),
                    ft.Button(content="Descargar", bgcolor=PRIMARY, color="#FFFFFF", on_click=_open),
                ],
            )
            self.page.show_dialog(dlg)

        try:
            self.page.run_thread(_notify)
        except Exception:
            pass

    def _sync_ui_state(self):
        if not hasattr(self, "_status_text"):
            return
        mode = self._active_mode
        if mode == "Manual":
            n = len(self._manual.items)
            g = len({it["group"] for it in self._manual.items})
            if n == 0:
                self._status_text.value = "Sin archivos"
                self._status_text.color = TEXT_SUB
            else:
                self._status_text.value = f"{n} archivo{'s' if n != 1 else ''}  ·  {g} grupo{'s' if g != 1 else ''}"
                self._status_text.color = "#FFFFFF"
        elif mode == "Ingresos":
            n = len(self._ingresos.folder_list)
            self._status_text.value = f"{n} carpeta{'s' if n != 1 else ''} en cola"
            self._status_text.color = "#FFFFFF" if n else TEXT_SUB
        elif mode == "Anexos":
            folder = self._anexos.folder
            self._status_text.value = (
                f"Anexos: {os.path.basename(folder)}" if folder else "Sin carpeta de anexos"
            )
            self._status_text.color = "#FFFFFF" if folder else TEXT_SUB
        if hasattr(self.page, "controls") and self.page.controls:
            try:
                self.page.update()
            except Exception:
                pass

    # --- PDF → Excel --------------------------------------------------------

    def _on_pdf_to_excel(self):
        if self._running:
            _snack(self.page, "Espera a que termine el proceso actual.", color=WARNING)
            return
        self.picker.pick_files(
            self._after_pick_pdfs_for_excel,
            allowed_extensions=["pdf"],
            allow_multiple=True,
        )

    def _after_pick_pdfs_for_excel(self, e: ft.FilePickerResultEvent):
        if not e.files:
            return
        paths = [f.path for f in e.files if f.path and f.path.lower().endswith(".pdf")]
        if not paths:
            _snack(self.page, "Selecciona al menos un archivo PDF.", color=WARNING)
            return
        self._pending_pdf_excel_paths = paths
        if len(paths) == 1:
            stem = Path(paths[0]).stem
            self.picker.save_file(
                self._after_pick_excel_output,
                file_name=f"{stem}.xlsx",
                allowed_extensions=["xlsx"],
            )
        else:
            self.picker.pick_dir(self._after_pick_excel_output_dir)

    def _after_pick_excel_output(self, e: ft.FilePickerResultEvent):
        if not e.path or not self._pending_pdf_excel_paths:
            self._pending_pdf_excel_paths = []
            return
        self._do_pdf_to_excel([self._pending_pdf_excel_paths[0]], e.path)
        self._pending_pdf_excel_paths = []

    def _after_pick_excel_output_dir(self, e: ft.FilePickerResultEvent):
        if not e.path or not self._pending_pdf_excel_paths:
            self._pending_pdf_excel_paths = []
            return
        out_dir = os.path.abspath(e.path)
        outputs: list[tuple[str, str]] = []
        for pdf in self._pending_pdf_excel_paths:
            stem = _safe_filename(Path(pdf).stem) or "exportado"
            out = _unique_xlsx_path(out_dir, stem)
            outputs.append((pdf, out))
        self._pending_pdf_excel_paths = []
        self._do_pdf_to_excel_batch(outputs)

    def _do_pdf_to_excel(self, pdf_paths: list[str], out_path: str):
        self._do_pdf_to_excel_batch([(p, out_path) for p in pdf_paths])

    def _do_pdf_to_excel_batch(self, jobs: list[tuple[str, str]]):
        self._running = True
        self._start_btn.disabled = True
        self._progress.visible = True
        self._progress.value = None
        self._progress_ring.visible = True
        n = len(jobs)
        self._status_text.value = f"Convirtiendo PDF → Excel ({n})…"
        self._status_text.color = "#FFFFFF"
        self.page.update()

        t = threading.Thread(target=self._run_pdf_to_excel, args=(jobs,), daemon=True)
        t.start()

    def _run_pdf_to_excel(self, jobs: list[tuple[str, str]]):
        from Src.Model.pdf_to_excel import PdfToExcelError, convert_pdf_to_excel

        ok = fail = 0
        last_output: str | None = None

        self._qlog(f"\n📊 Conversión PDF → Excel ({len(jobs)} archivo(s))…")
        total = len(jobs)

        for idx, (pdf_path, out_path) in enumerate(jobs, start=1):
            name = os.path.basename(pdf_path)
            self._report_progress(idx, total, name)
            try:
                convert_pdf_to_excel(
                    Path(pdf_path),
                    Path(out_path),
                    log=self._qlog,
                )
                ok += 1
                last_output = out_path
            except PdfToExcelError as exc:
                fail += 1
                self._qlog(f"  ❌ {name}: {exc}")
            except Exception as exc:
                fail += 1
                self._qlog(f"  ❌ {name}: {exc}")

        self._qlog(f"\nResumen conversión: {ok} OK, {fail} con errores.")

        if last_output:
            try:
                p = os.path.abspath(last_output)
                if os.path.isfile(p):
                    subprocess.Popen(["explorer", "/select,", p])
                else:
                    subprocess.Popen(["explorer", os.path.dirname(p)])
            except Exception:
                pass

        def _finish():
            self._running = False
            self._start_btn.disabled = False
            self._progress.value = 1
            self._progress_ring.visible = False
            if fail == 0:
                self._status_text.value = f"✅ {ok} Excel generado(s)"
                detail = os.path.basename(last_output) if last_output else f"{ok} archivo(s)"
                _notify_task_done(self.page, "Conversión a Excel completada", detail, success=True)
            else:
                self._status_text.value = f"⚠ {ok} OK · {fail} errores"
                _notify_task_done(
                    self.page,
                    "Conversión a Excel con errores",
                    f"{ok} OK, {fail} error(es). Revisa el registro.",
                    success=False,
                )
            self._status_text.color = "#FFFFFF"
            self.page.update()

        try:
            self.page.run_thread(_finish)
        except Exception:
            try:
                _finish()
            except Exception:
                pass

    # --- PDF → Word ---------------------------------------------------------

    def _on_pdf_to_word(self):
        if self._running:
            _snack(self.page, "Espera a que termine el proceso actual.", color=WARNING)
            return
        self.picker.pick_files(
            self._after_pick_pdfs_for_word,
            allowed_extensions=["pdf"],
            allow_multiple=True,
        )

    def _after_pick_pdfs_for_word(self, e: ft.FilePickerResultEvent):
        if not e.files:
            return
        paths = [f.path for f in e.files if f.path and f.path.lower().endswith(".pdf")]
        if not paths:
            _snack(self.page, "Selecciona al menos un archivo PDF.", color=WARNING)
            return
        self._pending_pdf_word_paths = paths
        if len(paths) == 1:
            stem = Path(paths[0]).stem
            self.picker.save_file(
                self._after_pick_word_output,
                file_name=f"{stem}.docx",
                allowed_extensions=["docx"],
            )
        else:
            self.picker.pick_dir(self._after_pick_word_output_dir)

    def _after_pick_word_output(self, e: ft.FilePickerResultEvent):
        if not e.path or not self._pending_pdf_word_paths:
            self._pending_pdf_word_paths = []
            return
        self._do_pdf_to_word([self._pending_pdf_word_paths[0]], e.path)
        self._pending_pdf_word_paths = []

    def _after_pick_word_output_dir(self, e: ft.FilePickerResultEvent):
        if not e.path or not self._pending_pdf_word_paths:
            self._pending_pdf_word_paths = []
            return
        out_dir = os.path.abspath(e.path)
        outputs: list[tuple[str, str]] = []
        for pdf in self._pending_pdf_word_paths:
            stem = _safe_filename(Path(pdf).stem) or "exportado"
            out = _unique_docx_path(out_dir, stem)
            outputs.append((pdf, out))
        self._pending_pdf_word_paths = []
        self._do_pdf_to_word_batch(outputs)

    def _do_pdf_to_word(self, pdf_paths: list[str], out_path: str):
        self._do_pdf_to_word_batch([(p, out_path) for p in pdf_paths])

    def _do_pdf_to_word_batch(self, jobs: list[tuple[str, str]]):
        self._running = True
        self._start_btn.disabled = True
        self._progress.visible = True
        self._progress.value = None
        self._progress_ring.visible = True
        n = len(jobs)
        self._status_text.value = f"Convirtiendo PDF → Word ({n})…"
        self._status_text.color = "#FFFFFF"
        self.page.update()

        t = threading.Thread(target=self._run_pdf_to_word, args=(jobs,), daemon=True)
        t.start()

    def _run_pdf_to_word(self, jobs: list[tuple[str, str]]):
        from Src.Model.pdf_to_word import PdfToWordError, convert_pdf_to_word

        ok = fail = 0
        last_output: str | None = None

        self._qlog(f"\n📝 Conversión PDF → Word ({len(jobs)} archivo(s))…")
        total = len(jobs)

        for idx, (pdf_path, out_path) in enumerate(jobs, start=1):
            name = os.path.basename(pdf_path)
            self._report_progress(idx, total, name)
            try:
                convert_pdf_to_word(
                    Path(pdf_path),
                    Path(out_path),
                    log=self._qlog,
                )
                ok += 1
                last_output = out_path
            except PdfToWordError as exc:
                fail += 1
                self._qlog(f"  ❌ {name}: {exc}")
            except Exception as exc:
                fail += 1
                self._qlog(f"  ❌ {name}: {exc}")

        self._qlog(f"\nResumen conversión Word: {ok} OK, {fail} con errores.")

        if last_output:
            try:
                p = os.path.abspath(last_output)
                if os.path.isfile(p):
                    subprocess.Popen(["explorer", "/select,", p])
                else:
                    subprocess.Popen(["explorer", os.path.dirname(p)])
            except Exception:
                pass

        def _finish():
            self._running = False
            self._start_btn.disabled = False
            self._progress.value = 1
            self._progress_ring.visible = False
            if fail == 0:
                self._status_text.value = f"✅ {ok} Word generado(s)"
                detail = os.path.basename(last_output) if last_output else f"{ok} archivo(s)"
                _notify_task_done(self.page, "Conversión a Word completada", detail, success=True)
            else:
                self._status_text.value = f"⚠ {ok} OK · {fail} errores"
                _notify_task_done(
                    self.page,
                    "Conversión a Word con errores",
                    f"{ok} OK, {fail} error(es). Revisa el registro.",
                    success=False,
                )
            self._status_text.color = "#FFFFFF"
            self.page.update()

        try:
            self.page.run_thread(_finish)
        except Exception:
            try:
                _finish()
            except Exception:
                pass

    # --- logging -------------------------------------------------------------

    def _qlog(self, msg: str):
        self._log_queue.put(msg)

    def _poll_log(self):
        """Called periodically to drain the log queue and update the UI."""
        if not self._polling_active:
            return
        changed = False
        try:
            while True:
                msg = self._log_queue.get_nowait()
                self._log_panel.append(msg)
                changed = True
        except queue.Empty:
            pass
        if changed:
            try:
                self.page.update()
            except Exception:
                self._polling_active = False
                return
        # Re-schedule
        timer = threading.Timer(0.12, self._poll_log)
        timer.daemon = True
        self._poll_timer = timer
        timer.start()

    def _on_page_disconnect(self, _):
        self._polling_active = False

    # --- merge ---------------------------------------------------------------

    def _on_start(self, _):
        if self._running:
            return
        mode = self._active_mode
        if mode == "Manual":
            if not self._manual.items:
                _snack(self.page, "Agrega archivos para unir.", color=DANGER)
                return
            self.picker.save_file(self._after_choose_save, "unificado.pdf")
        elif mode == "Ingresos":
            if not self._ingresos.folder_list:
                _snack(self.page, "Agrega al menos una carpeta principal.", color=DANGER)
                return
            if not self._ingresos.use_same_dir and not (self._ingresos.output_dir or "").strip():
                _snack(self.page, "Elige la carpeta de salida.", color=DANGER)
                return
            self._do_start_merge("Ingresos", None)
        elif mode == "Anexos":
            if not (self._anexos.folder or "").strip():
                _snack(self.page, "Selecciona la carpeta con PDFs y Excel.", color=DANGER)
                return
            if not (self._anexos.sheet or "").strip():
                _snack(self.page, "Indica el nombre de la hoja Excel.", color=DANGER)
                return
            if not self._anexos.use_same_dir and not (self._anexos.output_dir or "").strip():
                _snack(self.page, "Elige la carpeta de salida.", color=DANGER)
                return
            self._do_start_merge("Anexos", None)

    def _after_choose_save(self, e: ft.FilePickerResultEvent):
        if not e.path:
            return
        self._do_start_merge("Manual", manual_out=e.path)

    def _do_start_merge(self, mode: str, manual_out: str | None):
        self._running = True
        self._start_btn.disabled = True
        self._progress.visible = True
        self._progress.value = None   # indeterminate
        self._progress_ring.visible = True
        self._status_text.value = "Procesando…"
        self._status_text.color = "#FFFFFF"
        self.page.update()

        t = threading.Thread(
            target=self._run_merge,
            args=(mode, manual_out),
            daemon=True,
        )
        t.start()

    def _run_merge(self, mode: str, manual_out: str | None):
        ok = fail = 0
        last_output: str | None = None
        generated_outputs: list[str] = []
        print_paths: list[str] | None = None

        try:
            if mode == "Ingresos":
                folders = list(self._ingresos.folder_list)
                for folder in folders:
                    base = os.path.basename(folder.rstrip("\\/"))
                    out_dir = folder if self._ingresos.use_same_dir else self._ingresos.output_dir
                    result = merge_for_main_folder(folder, out_dir, self._qlog, overwrite=True)
                    if result:
                        ok += 1; last_output = result
                        generated_outputs.append(str(result))
                    else:
                        fail += 1

            elif mode == "Anexos":
                from Src.Model.anexos_merge import run_anexos_merge
                folder = self._anexos.folder
                sheet = self._anexos.sheet
                out_dir = Path(folder if self._anexos.use_same_dir else self._anexos.output_dir)
                match_mode = self._anexos.match_mode
                suffixes = self._anexos.get_suffixes()
                excel_first = self._anexos.excel_first
                outputs, errors = run_anexos_merge(
                    Path(folder), sheet, out_dir,
                    match_mode, suffixes, excel_first, self._qlog,
                )
                ok = len(outputs)
                fail = int(errors)
                if outputs:
                    last_output = str(outputs[-1])
                    generated_outputs.extend(str(p) for p in outputs)

            elif mode == "Manual":
                from Src.Model.manual_merge import ManualMergeItem, detect_kind, run_manual_merge
                from Src.Model.pdf_tools import get_page_count, parse_page_ranges

                if not manual_out:
                    self._qlog("❌ Sin archivo de salida."); return

                base_out = Path(manual_out).resolve()
                out_dir = base_out.parent
                base_stem = base_out.stem

                # Build groups (orden: grupo → bloque PDF/Word/Excel → # dentro del bloque)
                groups: dict[int, list[ManualMergeItem]] = {}
                for it in sorted(self._manual.items, key=_manual_merge_sort_key):
                    g = it["group"]
                    p = Path(it["path"])
                    kind = detect_kind(p)
                    sheets = it.get("sheets") or ["portada"]
                    page_ranges = None
                    raw_ranges = it.get("page_ranges")
                    if raw_ranges and kind == "pdf":
                        try:
                            page_ranges = parse_page_ranges(str(raw_ranges), get_page_count(p))
                        except Exception as exc:
                            self._qlog(f"⚠️ Rangos inválidos en {p.name}: {exc}")
                    groups.setdefault(g, []).append(
                        ManualMergeItem(
                            path=p, kind=kind, sheet_names=sheets, page_ranges=page_ranges,
                        )
                    )

                group_ids = sorted(groups)
                total_errors = 0
                total_items = sum(len(groups[g]) for g in group_ids)
                done_items = 0
                for g in group_ids:
                    if len(group_ids) == 1:
                        out_path = base_out
                    else:
                        out_path = out_dir / f"{base_stem}_{g}.pdf"
                    temp_dir = out_dir / f"_tmp_manual_{g}"
                    group_items = groups[g]

                    def _on_progress(step, total, label, base=done_items, gtotal=total_items):
                        self._report_progress(base + step, gtotal, label)

                    output, errors = run_manual_merge(
                        group_items, "portada", out_path, temp_dir, self._qlog,
                        on_progress=_on_progress,
                    )
                    done_items += len(group_items)
                    if output:
                        ok += 1; last_output = str(output)
                        generated_outputs.append(str(output))
                    total_errors += int(errors or 0)
                fail = total_errors

        except Exception as exc:
            self._qlog(f"❌ Error inesperado: {exc}")
            fail += 1

        self._qlog(f"\nResumen: {ok} OK, {fail} con errores.")

        if generated_outputs:
            self._last_output_paths = [str(Path(p).resolve()) for p in generated_outputs]
            if self._print_after_merge.value:
                print_paths = list(self._last_output_paths)

        if last_output:
            try:
                p = os.path.abspath(last_output)
                if os.path.isfile(p):
                    subprocess.Popen(["explorer", "/select,", p])
                else:
                    subprocess.Popen(["explorer", p])
            except Exception:
                pass

        # Restaurar UI primero; la impresion puede tardar (Sumatra / cola de Windows).
        def _finish():
            self._running = False
            self._start_btn.disabled = False
            self._progress.value = 1
            self._progress_ring.visible = False
            self._status_text.value = (
                f"✅ {ok} OK" if fail == 0 else f"⚠ {ok} OK · {fail} errores"
            )
            self._status_text.color = "#FFFFFF"
            self._update_print_controls()
            self.page.update()
            if fail == 0 and last_output:
                _notify_task_done(
                    self.page,
                    "PDF unido correctamente",
                    os.path.basename(last_output),
                    success=True,
                )
            elif fail > 0:
                _notify_task_done(
                    self.page,
                    "Unión completada con errores",
                    f"{ok} OK, {fail} error(es). Revisa el registro.",
                    success=False,
                )
            if print_paths:
                threading.Thread(
                    target=self._bg_print_after_merge,
                    args=(print_paths,),
                    daemon=True,
                ).start()

        try:
            self.page.run_thread(_finish)
        except Exception:
            try:
                _finish()
            except Exception:
                pass

    # --- restart -------------------------------------------------------------

    def _on_restart(self, _):
        self._polling_active = False
        try:
            subprocess.Popen([sys.executable] + sys.argv)
        except Exception as e:
            _snack(self.page, f"Error al reiniciar: {e}", color=DANGER)
            return
        async def _destroy():
            await self.page.window.destroy()
        self.page.run_task(_destroy)


# ---------------------------------------------------------------------------
#  Flet entry-point
# ---------------------------------------------------------------------------

class AppBootstrap:
    def __init__(self, page: ft.Page):
        self.page = page
        self._start()

    def _start(self):
        status = load_installed_license()
        if status.valid:
            self._launch_main(status)
            return
        self._launch_gate(status)

    def _launch_gate(self, status):
        try:
            self.page.controls.clear()
            self.page.overlay.clear()
        except Exception:
            pass
        LicenseGate(self.page, self._launch_main, status).show()

    def _launch_main(self, status):
        settings = load_settings()
        if not settings.skip_welcome:
            WelcomeScreen(self.page, settings, lambda: self._open_app(status)).show()
            return
        self._open_app(status)

    def _open_app(self, status):
        try:
            self.page.controls.clear()
            self.page.overlay.clear()
        except Exception:
            pass
        UnificadorApp(self.page, license_status=status)


def main(page: ft.Page):
    AppBootstrap(page)


def run_app():
    ft.run(main, view=ft.AppView.FLET_APP)


if __name__ == "__main__":
    run_app()
