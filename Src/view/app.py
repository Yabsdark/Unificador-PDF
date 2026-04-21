import os
import re
import threading
import queue
import subprocess
import sys
from datetime import datetime
import tkinter as tk
from tkinter import ttk
from tkinter import filedialog, messagebox
import tkinter.font as tkfont
from pathlib import Path

import ttkbootstrap as tb
from ttkbootstrap.constants import *
from ttkbootstrap.widgets.scrolled import ScrolledText
from ttkbootstrap.dialogs import Messagebox

try:
    from pypdf import PdfMerger
except ImportError:
    # Fallback (por si alguien tiene PyPDF2 en lugar de pypdf)
    from PyPDF2 import PdfMerger


def _ensure_src_importable() -> None:
    """Permite ejecutar este archivo directamente sin romper imports tipo 'Src.*'."""
    here = Path(__file__).resolve()
    src_dir = here.parents[1]  # .../Src
    root_dir = src_dir.parent  # project root
    for p in (str(root_dir), str(src_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)


_ensure_src_importable()


# ---------------------------
# Utilidades
# ---------------------------
def natural_key(s: str):
    """
    Orden "natural": '2.pdf' antes de '10.pdf'
    """
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", s)]


def list_pdfs(folder: str):
    if not os.path.isdir(folder):
        return []
    files = [f for f in os.listdir(folder) if f.lower().endswith(".pdf")]
    files.sort(key=natural_key)
    return [os.path.join(folder, f) for f in files]


def find_subfolder_case_insensitive(parent: str, expected_name: str):
    """
    Busca una subcarpeta por nombre ignorando mayúsculas/minúsculas.
    expected_name debe venir en minúsculas: 'complemento', 'evidencia', 'cfdi'
    """
    if not os.path.isdir(parent):
        return None
    expected = expected_name.casefold()
    for name in os.listdir(parent):
        p = os.path.join(parent, name)
        if os.path.isdir(p) and name.casefold() == expected:
            return p
    return None


def unique_output_path(output_dir: str, base_name: str):
    """
    Evita sobreescritura:
    base_name = 'F-8223' -> F-8223.pdf, F-8223 (1).pdf, ...
    """
    candidate = os.path.join(output_dir, f"{base_name}.pdf")
    if not os.path.exists(candidate):
        return candidate

    i = 1
    while True:
        candidate = os.path.join(output_dir, f"{base_name} ({i}).pdf")
        if not os.path.exists(candidate):
            return candidate
        i += 1


# ---------------------------
# Lógica principal de unión
# ---------------------------
ORDER_SUBFOLDERS = ["complemento", "evidencia", "cfdi"]


def merge_for_main_folder(main_folder: str, output_dir: str, log, overwrite: bool = False):
    """
    Une los PDFs dentro de:
      main_folder/complemento/*.pdf

      main_folder/evidencia/*.pdf
      main_folder/cfdi/*.pdf
    en ese orden.
    """
    main_folder = os.path.abspath(main_folder)
    base_name = os.path.basename(main_folder.rstrip("\\/"))

    log(f"\n📁 Procesando: {base_name}")
    merger = PdfMerger()
    total_added = 0

    for sub in ORDER_SUBFOLDERS:
        subpath = find_subfolder_case_insensitive(main_folder, sub)
        if not subpath:
            log(f"  ⚠️  No existe subcarpeta '{sub}' en {base_name}. Se omite.")
            continue

        pdfs = list_pdfs(subpath)
        if not pdfs:
            log(f"  ℹ️  Subcarpeta '{sub}' sin PDFs. Se omite.")
            continue

        log(f"  ✅ '{sub}': {len(pdfs)} PDF(s)")
        for pdf in pdfs:
            try:
                merger.append(pdf)
                total_added += 1
                log(f"     + {os.path.basename(pdf)}")
            except Exception as e:
                log(f"     ❌ Error al agregar {os.path.basename(pdf)}: {e}")

    if total_added == 0:
        try:
            merger.close()
        except Exception:
            pass
        log(f"  ❌ No se encontró ningún PDF para unir en {base_name}.")
        return None

    os.makedirs(output_dir, exist_ok=True)
    if overwrite:
        out_path = os.path.join(output_dir, f"{base_name}.pdf")
    else:
        out_path = unique_output_path(output_dir, base_name)

    try:
        merger.write(out_path)
        merger.close()
        log(f"  🎉 Generado: {out_path}")
        return out_path
    except Exception as e:
        try:
            merger.close()
        except Exception:
            pass
        log(f"  ❌ Error al generar PDF final: {e}")
        return None


# ---------------------------
# GUI
# ---------------------------
class App(tb.Window):
    def __init__(self):
        super().__init__(themename="flatly")
        self.title("Unificador de PDFs")
        self.geometry("980x620")
        self.minsize(900, 580)

        # Start maximized (Windows). Keep normal windowed behavior (not true fullscreen).
        try:
            self.after(0, lambda: self.state("zoomed"))
        except Exception:
            pass

        self.folder_list = []  # carpetas principales a procesar
        self.output_dir = tk.StringVar(value="")
        self.use_same_dir = tk.BooleanVar(value=True)

        self.mode = tk.StringVar(value="Ingresos")
        self.anexos_folder = tk.StringVar(value="")
        self.anexos_sheet = tk.StringVar(value="portada")
        self.anexos_match_mode = tk.StringVar(value="suffix")  # 'same' or 'suffix'
        self.anexos_suffix_vars: list[tk.StringVar] = []
        self.anexos_excel_first = tk.BooleanVar(value=False)

        self.log_queue = queue.Queue()

        self._base_tk_scaling = float(self.tk.call("tk", "scaling"))
        self._zoom_percent = 100
        self._zoom_min = 50
        self._zoom_max = 200
        self._zoom_step = 10
        self._named_fonts: dict[str, tuple[tkfont.Font, int]] = {}

        # Manual table refresh is scheduled (debounced) to avoid geometry timing issues.
        self._manual_refresh_scheduled = False

        # Keep a single instance of the Manual "Agregar por carpeta" dialog.
        self._manual_folder_picker_dlg = None

        self._build_ui()
        self._init_combobox_wheel_behavior()
        self._init_zoom_controls()
        self._poll_log_queue()

    def _init_combobox_wheel_behavior(self) -> None:
        """Prevent MouseWheel from changing Combobox values.

        On Windows, ttk Combobox can change selection with the wheel when focused.
        We block that and instead scroll the nearest ancestor Canvas (if any).
        """
        try:
            self.bind_class("TCombobox", "<MouseWheel>", self._on_combobox_mousewheel)
        except Exception:
            pass

    def _on_combobox_mousewheel(self, event):
        delta = getattr(event, "delta", 0)
        if not delta:
            return "break"

        units = int(-1 * (delta / 120))
        if units == 0:
            units = -1 if delta > 0 else 1

        w = getattr(event, "widget", None)
        # Find nearest ancestor Canvas and scroll it.
        while w is not None:
            try:
                if isinstance(w, tk.Canvas):
                    # Only scroll if the canvas actually has more content than visible area.
                    try:
                        bbox = w.bbox("all")
                    except Exception:
                        bbox = None
                    try:
                        view_h = int(w.winfo_height() or 0)
                    except Exception:
                        view_h = 0
                    content_h = 0
                    if bbox:
                        try:
                            content_h = int(bbox[3] - bbox[1])
                        except Exception:
                            content_h = 0

                    if view_h > 0 and content_h <= view_h:
                        try:
                            w.yview_moveto(0)
                        except Exception:
                            pass
                        return "break"
                    try:
                        w.yview_scroll(units, "units")
                    except Exception:
                        pass
                    return "break"
            except Exception:
                pass
            w = getattr(w, "master", None)

        # No scrollable parent found; still block wheel changing the combobox.
        return "break"

    def _init_zoom_controls(self):
        # Cache base sizes for the standard Tk named fonts so zoom is consistent.
        for name in (
            "TkDefaultFont",
            "TkTextFont",
            "TkFixedFont",
            "TkMenuFont",
            "TkHeadingFont",
            "TkCaptionFont",
            "TkSmallCaptionFont",
            "TkIconFont",
            "TkTooltipFont",
        ):
            try:
                f = tkfont.nametofont(name)
            except tk.TclError:
                continue
            try:
                size = int(f.cget("size"))
            except Exception:
                continue
            self._named_fonts[name] = (f, size)

        # Ctrl + scroll = zoom in/out (Windows/macOS). Linux uses Button-4/5.
        self.bind_all("<Control-MouseWheel>", self._on_ctrl_mousewheel, add=True)
        self.bind_all("<Control-Button-4>", self._on_ctrl_mousewheel_linux, add=True)
        self.bind_all("<Control-Button-5>", self._on_ctrl_mousewheel_linux, add=True)

    def _on_ctrl_mousewheel(self, event):
        direction = 1 if getattr(event, "delta", 0) > 0 else -1
        self._set_zoom_percent(self._zoom_percent + (self._zoom_step * direction))
        return "break"

    def _on_ctrl_mousewheel_linux(self, event):
        # Button-4 = up, Button-5 = down
        direction = 1 if getattr(event, "num", 0) == 4 else -1
        self._set_zoom_percent(self._zoom_percent + (self._zoom_step * direction))
        return "break"

    def _set_zoom_percent(self, percent: int):
        percent = int(max(int(getattr(self, "_zoom_min", 50)), min(int(getattr(self, "_zoom_max", 200)), percent)))
        if percent == self._zoom_percent:
            return
        self._zoom_percent = percent
        self._apply_zoom()

    def zoom_in(self):
        self._set_zoom_percent(self._zoom_percent + int(getattr(self, "_zoom_step", 10)))

    def zoom_out(self):
        self._set_zoom_percent(self._zoom_percent - int(getattr(self, "_zoom_step", 10)))

    def _apply_zoom(self):
        scale = (self._zoom_percent / 100.0)
        # Tk scaling influences point-to-pixel conversion; keep original DPI baseline.
        self.tk.call("tk", "scaling", self._base_tk_scaling * scale)

        def scale_size(base: int) -> int:
            # Tk font sizes can be negative (pixels). Preserve sign.
            sign = -1 if base < 0 else 1
            return sign * max(1, round(abs(base) * scale))

        for font_obj, base_size in self._named_fonts.values():
            try:
                font_obj.configure(size=scale_size(base_size))
            except tk.TclError:
                pass

        # Keep zoom button in sync (shows current %)
        try:
            if getattr(self, "zoom_btn", None) is not None:
                self.zoom_btn.configure(text=f"{int(self._zoom_percent)}%")
        except Exception:
            pass

        # Disable +/- at bounds
        try:
            zmin = int(getattr(self, "_zoom_min", 50))
            zmax = int(getattr(self, "_zoom_max", 200))
            if getattr(self, "zoom_minus_btn", None) is not None:
                self.zoom_minus_btn.configure(state=("disabled" if self._zoom_percent <= zmin else "normal"))
            if getattr(self, "zoom_plus_btn", None) is not None:
                self.zoom_plus_btn.configure(state=("disabled" if self._zoom_percent >= zmax else "normal"))
        except Exception:
            pass

    def reset_zoom_100(self):
        self._set_zoom_percent(100)

    def _open_in_file_explorer(self, path: str) -> None:
        """Abrir el Explorador de Windows en la ruta (selecciona el archivo si aplica)."""
        try:
            p = os.path.abspath(path)
            if os.path.isfile(p):
                subprocess.Popen(["explorer", "/select,", p])
            else:
                subprocess.Popen(["explorer", p])
        except Exception as e:
            self._log(f"⚠️ No se pudo abrir el explorador: {e}")

    def _build_ui(self):
        # Main split: upper content + Log (draggable separator)
        paned = tk.PanedWindow(
            self,
            orient=tk.VERTICAL,
            sashwidth=10,
            sashrelief="raised",
            showhandle=True,
            opaqueresize=True,
            bd=0,
            relief="flat",
        )
        paned.pack(fill=BOTH, expand=True)

        upper = tb.Frame(paned)
        paned.add(upper, stretch="always")

        # Top: modo + selección
        top = tb.Frame(upper, padding=12)
        top.pack(fill=BOTH, expand=True)

        mode_row = tb.Frame(top)
        mode_row.pack(fill=X)
        tb.Label(mode_row, text="Modo:", font=("Segoe UI", 11, "bold")).pack(side=LEFT)
        self.mode_cb = tb.Combobox(
            mode_row,
            textvariable=self.mode,
            values=["Ingresos", "Anexos", "Manual"],
            state="readonly",
            width=18,
        )
        self.mode_cb.pack(side=LEFT, padx=(10, 0))
        self.mode_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_mode_changed())

        # --- Ingresos UI ---
        self.ingresos_frame = tb.Frame(top)
        self.ingresos_frame.pack(fill=X, pady=(10, 0))

        tb.Label(self.ingresos_frame, text="Carpetas principales (ej. F-8223):", font=("Segoe UI", 11, "bold")).pack(anchor=W)

        row = tb.Frame(self.ingresos_frame)
        row.pack(fill=X, pady=(6, 0))

        self.lb = tk.Listbox(row, height=6, selectmode=tk.EXTENDED)
        self.lb.pack(side=LEFT, fill=X, expand=True)

        btns = tb.Frame(row)
        btns.pack(side=LEFT, padx=10)

        tb.Button(btns, text="Agregar carpeta…", bootstyle=PRIMARY, command=self.add_folder).pack(fill=X, pady=2)
        tb.Button(btns, text="Cargar desde raíz…", bootstyle=INFO, command=self.load_from_root).pack(fill=X, pady=2)
        tb.Button(btns, text="Quitar seleccionadas", bootstyle=WARNING, command=self.remove_selected).pack(fill=X, pady=2)
        tb.Button(btns, text="Limpiar lista", bootstyle=SECONDARY, command=self.clear_list).pack(fill=X, pady=2)

        # --- Anexos UI ---
        self.anexos_frame = tb.Frame(top)
        # starts hidden; toggled by _on_mode_changed

        tb.Label(self.anexos_frame, text="Carpeta con PDFs + Excel (_CONC / _CONC_DOL):", font=("Segoe UI", 11, "bold")).pack(anchor=W)
        anex_row = tb.Frame(self.anexos_frame)
        anex_row.pack(fill=X, pady=(6, 0))
        self.anexos_entry = tb.Entry(anex_row, textvariable=self.anexos_folder)
        self.anexos_entry.pack(side=LEFT, fill=X, expand=True)
        tb.Button(anex_row, text="Elegir…", bootstyle=PRIMARY, command=self.pick_anexos_folder).pack(side=LEFT, padx=8)

        sheet_row = tb.Frame(self.anexos_frame)
        sheet_row.pack(fill=X, pady=(8, 0))
        tb.Label(sheet_row, text="Hoja Excel a exportar:").pack(side=LEFT)
        self.sheet_entry = tb.Entry(sheet_row, textvariable=self.anexos_sheet, width=22)
        self.sheet_entry.pack(side=LEFT, padx=(8, 0))
        tb.Label(sheet_row, text="(default: portada)").pack(side=LEFT, padx=(8, 0))

        order_row = tb.Frame(self.anexos_frame)
        order_row.pack(fill=X, pady=(10, 0))
        tb.Label(order_row, text="Orden:").pack(side=LEFT)
        tb.Checkbutton(
            order_row,
            text="Excel primero (orden inverso)",
            variable=self.anexos_excel_first,
            bootstyle="success-round-toggle",
        ).pack(side=LEFT, padx=(10, 0))

        match_row = tb.Frame(self.anexos_frame)
        match_row.pack(fill=X, pady=(10, 0))
        tb.Label(match_row, text="Buscar Excel por:").pack(side=LEFT)
        tb.Radiobutton(
            match_row,
            text="Mismo nombre (sin sufijo)",
            variable=self.anexos_match_mode,
            value="same",
            command=self._on_anexos_match_changed,
        ).pack(side=LEFT, padx=(10, 0))
        tb.Radiobutton(
            match_row,
            text="Parecido (contiene nombre del PDF)",
            variable=self.anexos_match_mode,
            value="contains",
            command=self._on_anexos_match_changed,
        ).pack(side=LEFT, padx=(10, 0))
        tb.Radiobutton(
            match_row,
            text="Sufijo(s)",
            variable=self.anexos_match_mode,
            value="suffix",
            command=self._on_anexos_match_changed,
        ).pack(side=LEFT, padx=(10, 0))

        self.anexos_suffix_frame = tb.Frame(self.anexos_frame)
        self.anexos_suffix_frame.pack(fill=X, pady=(8, 0))

        suf_head = tb.Frame(self.anexos_suffix_frame)
        suf_head.pack(fill=X)
        tb.Label(suf_head, text="Sufijos (ej. _CONC):").pack(side=LEFT)
        tb.Button(suf_head, text="+", width=3, bootstyle=INFO, command=self.add_anexos_suffix).pack(side=LEFT, padx=8)

        self.anexos_suffix_list = tb.Frame(self.anexos_suffix_frame)
        self.anexos_suffix_list.pack(fill=X, pady=(6, 0))

        # Defaults
        self.add_anexos_suffix("_CONC")
        self.add_anexos_suffix("_CONC_DOL")
        self._on_anexos_match_changed()

        # --- Manual UI ---
        self.manual_frame = tb.Frame(top)
        # starts hidden; toggled by _on_mode_changed

        tb.Label(self.manual_frame, text="Archivos a unir (PDF / Word / Excel):", font=("Segoe UI", 11, "bold")).pack(anchor=W)

        manual_buttons = tb.Frame(self.manual_frame)
        manual_buttons.pack(fill=X, pady=(6, 0))
        tb.Button(manual_buttons, text="Agregar archivos…", bootstyle=PRIMARY, command=self.manual_add_files).pack(side=LEFT)
        tb.Button(manual_buttons, text="Limpiar lista", bootstyle=SECONDARY, command=self.manual_clear).pack(side=LEFT)
        tb.Button(manual_buttons, text="Agregar por carpeta…(las carpetas se agregaran por grupo)", bootstyle=SECONDARY, command=self.manual_add_folder).pack(side=LEFT)

        # Quick sort helpers (red buttons) to prioritize a file type within each group.
        tb.Button(
            manual_buttons,
            text="Ordenar primero los PDF",
            bootstyle=DANGER,
            command=lambda: self.manual_sort_kind_first("pdf"),
        ).pack(side=LEFT, padx=(10, 0))
        tb.Button(
            manual_buttons,
            text="Ordenar primero los Excel",
            bootstyle=SUCCESS,
            command=lambda: self.manual_sort_kind_first("excel"),
        ).pack(side=LEFT, padx=(8, 0))
        tb.Button(
            manual_buttons,
            text="Ordenar primero los Word",
            bootstyle=PRIMARY,
            command=lambda: self.manual_sort_kind_first("word"),
        ).pack(side=LEFT, padx=(8, 0))
        table_wrap = tb.Labelframe(self.manual_frame, text="Tabla", padding=6)
        table_wrap.pack(fill=BOTH, expand=True, pady=(8, 0))

        # Header
        header = tb.Frame(table_wrap)
        header.pack(fill=X)

        # Manual table columns (pixel-based widths; resizable via drag handle)
        self._manual_table_width_px = 0
        self._manual_col_fixed = {
            "grupo": 80,
            "orden": 80,
            "swatch": 34,
            "delete": 44,
            "tipo": 110,
        }
        self._manual_col_file_px = 520
        self._manual_col_sheets_min_px = 180

        self.manual_header = header
        # grid columns: 0 swatch, 1 grupo, 2 orden, 3 delete, 4 archivo, 5 handle, 6 tipo, 7 hojas
        tb.Label(header, text="", width=2).grid(row=0, column=0, sticky="w", padx=(6, 8))
        tb.Label(header, text="Archivo").grid(row=0, column=1, sticky="w", padx=(0, 8))
        tb.Label(header, text="Orden").grid(row=0, column=2, sticky="w", padx=(0, 8))
        tb.Label(header, text="").grid(row=0, column=3, sticky="w")
        tb.Label(header, text="NOMBRE DEL ARCHIVO").grid(row=0, column=4, sticky="w")

        # Visible resize grip between "Archivo" and the rest
        self._manual_resize_handle = tb.Frame(header, width=14, bootstyle="secondary", cursor="sb_h_double_arrow")
        self._manual_resize_handle.grid(row=0, column=5, sticky="ns", padx=(6, 6))
        tb.Label(
            self._manual_resize_handle,
            text="⋮⋮",
            font=("Segoe UI", 10, "bold"),
            foreground="#4d4d4d",
        ).pack(fill=Y, expand=True)

        tb.Label(header, text="Tipo").grid(row=0, column=6, sticky="w", padx=(8, 0))
        tb.Label(header, text="Hojas (solo Excel)").grid(row=0, column=7, sticky="w", padx=(10, 0))

        for c in range(8):
            header.grid_columnconfigure(c, weight=0)
        header.grid_columnconfigure(4, weight=0)
        header.grid_columnconfigure(7, weight=1)

        self.manual_rows_canvas = tk.Canvas(table_wrap, height=160, highlightthickness=0)
        self.manual_rows_scroll = tb.Scrollbar(table_wrap, orient="vertical", command=self.manual_rows_canvas.yview)
        self.manual_rows_canvas.configure(yscrollcommand=self.manual_rows_scroll.set)
        self.manual_rows_canvas.pack(side=LEFT, fill=BOTH, expand=True)
        self.manual_rows_scroll.pack(side=LEFT, fill=Y)

        self.manual_rows_container = tb.Frame(self.manual_rows_canvas)
        self._manual_rows_window = self.manual_rows_canvas.create_window((0, 0), window=self.manual_rows_container, anchor="nw")

        def _manual_can_scroll() -> bool:
            try:
                bbox = self.manual_rows_canvas.bbox("all")
            except Exception:
                bbox = None
            if not bbox:
                return False
            try:
                content_h = int(bbox[3] - bbox[1])
            except Exception:
                content_h = 0
            try:
                view_h = int(self.manual_rows_canvas.winfo_height() or 0)
            except Exception:
                view_h = 0
            return view_h > 0 and content_h > view_h

        def _on_manual_configure(_e):
            try:
                bbox = self.manual_rows_canvas.bbox("all")
            except Exception:
                bbox = None
            if bbox:
                try:
                    self.manual_rows_canvas.configure(scrollregion=bbox)
                except Exception:
                    pass
            else:
                # If bbox is None, keep scrollregion minimal so we don't keep an old, oversized region.
                try:
                    self.manual_rows_canvas.configure(scrollregion=(0, 0, 0, 0))
                except Exception:
                    pass

            # If nothing to scroll, snap back to top.
            try:
                if not _manual_can_scroll():
                    self.manual_rows_canvas.yview_moveto(0)
            except Exception:
                pass

        self.manual_rows_container.bind("<Configure>", _on_manual_configure)

        def _on_manual_canvas_configure(e):
            # Keep the inner frame the same width as the canvas so it scrolls vertically nicely.
            try:
                self.manual_rows_canvas.itemconfigure(self._manual_rows_window, width=e.width)
            except Exception:
                pass
            try:
                self._manual_table_width_px = int(e.width)
            except Exception:
                self._manual_table_width_px = 0
            try:
                self._manual_apply_column_layout()
            except Exception:
                pass

        self.manual_rows_canvas.bind("<Configure>", _on_manual_canvas_configure)

        def _pointer_is_over_manual_table(event) -> bool:
            try:
                w = self.winfo_containing(event.x_root, event.y_root)
            except Exception:
                w = None
            while w is not None:
                if (w == self.manual_rows_canvas) or (w == self.manual_rows_container):
                    return True
                w = getattr(w, "master", None)
            return False

        def _manual_mousewheel(event):
            if not _pointer_is_over_manual_table(event):
                return
            delta = getattr(event, "delta", 0)
            if not delta:
                return
            if not _manual_can_scroll():
                try:
                    self.manual_rows_canvas.yview_moveto(0)
                except Exception:
                    pass
                return "break"
            # Windows: delta is typically 120 per notch
            units = int(-1 * (delta / 120))
            if units == 0:
                units = -1 if delta > 0 else 1
            self.manual_rows_canvas.yview_scroll(units, "units")
            return "break"

        def _manual_mousewheel_linux(event):
            if not _pointer_is_over_manual_table(event):
                return
            if not _manual_can_scroll():
                try:
                    self.manual_rows_canvas.yview_moveto(0)
                except Exception:
                    pass
                return "break"
            # Button-4 = up, Button-5 = down
            direction = 1 if getattr(event, "num", 0) == 4 else -1
            self.manual_rows_canvas.yview_scroll(-direction, "units")
            return "break"

        # Enable scrolling with mouse wheel even over embedded widgets (entries/buttons).
        self.bind_all("<MouseWheel>", _manual_mousewheel, add=True)
        self.bind_all("<Button-4>", _manual_mousewheel_linux, add=True)
        self.bind_all("<Button-5>", _manual_mousewheel_linux, add=True)

        # Also bind directly on container/canvas so wheel works even if some widgets swallow events.
        try:
            self.manual_rows_canvas.bind("<MouseWheel>", _manual_mousewheel, add=True)
            self.manual_rows_canvas.bind("<Button-4>", _manual_mousewheel_linux, add=True)
            self.manual_rows_canvas.bind("<Button-5>", _manual_mousewheel_linux, add=True)
        except Exception:
            pass
        try:
            self.manual_rows_container.bind("<MouseWheel>", _manual_mousewheel, add=True)
            self.manual_rows_container.bind("<Button-4>", _manual_mousewheel_linux, add=True)
            self.manual_rows_container.bind("<Button-5>", _manual_mousewheel_linux, add=True)
        except Exception:
            pass

        self.manual_items: list[dict] = []

        def _start_drag(event):
            self._manual_drag_start_x = int(getattr(event, "x_root", 0) or 0)
            self._manual_drag_start_file = int(self._manual_col_file_px)

        def _drag(event):
            dx = int(getattr(event, "x_root", 0) or 0) - int(getattr(self, "_manual_drag_start_x", 0) or 0)
            new_w = int(getattr(self, "_manual_drag_start_file", self._manual_col_file_px)) + dx
            self._manual_set_file_column_width(new_w)

        try:
            self._manual_resize_handle.bind("<ButtonPress-1>", _start_drag)
            self._manual_resize_handle.bind("<B1-Motion>", _drag)
        except Exception:
            pass

        # Default sheet name used when an Excel row has no sheets configured
        self.manual_sheet_fallback = tk.StringVar(value="portada")

        # Cache Excel workbook sheet names by absolute path (Manual mode combobox).
        # Reading via COM is relatively expensive; cache keeps UI snappy.
        self._excel_sheet_cache: dict[str, list[str]] = {}

        # Optional labels for Manual groups (used for nicer output names when multiple groups).
        self._manual_group_labels: dict[int, str] = {}

        help_row = tb.Frame(self.manual_frame)
        help_row.pack(fill=X, pady=(10, 0))
        tb.Label(
            help_row,
            text="Tip: Archivos con el mismo número de 'Archivo' se unirán en un PDF.\n"
            "Ej: Archivo 1 → PDF_1, Archivo 2 → PDF_2, etc.",
            justify=LEFT,
        ).pack(anchor=W)

        # (Selection removed) Rows are removed using the per-row "X" button.

        # Manual ordering: remember last row whose 'Orden' was edited
        self._manual_last_order_change: str | None = None
        # Track previous order per row so we can swap orders when the user picks an occupied position.
        self._manual_prev_order_by_path: dict[str, int] = {}

        # Color palette for groups (base colors). We generate lighter shades per order.
        self._manual_group_base_colors: dict[int, str] = {
            1: "#2ecc71",  # green
            2: "#e74c3c",  # red
            3: "#3498db",  # blue
            4: "#f1c40f",  # yellow
            5: "#9b59b6",  # purple
            6: "#e67e22",  # orange
            7: "#ff88001e",  # teal
            8: "#9b9b9b",  # gray/blue
        }

        # Output options (Ingresos/Anexos). Manual mode hides this section.
        self.out_frame = tb.Labelframe(upper, text="Salida", padding=12)
        self.out_frame.pack(fill=X, padx=12, pady=(0, 10))

        r1 = tb.Radiobutton(self.out_frame, text="Guardar PDFs unidos en la MISMA carpeta principal",
                            variable=self.use_same_dir, value=True, command=self._toggle_output_controls)
        r1.pack(anchor=W)

        r2row = tb.Frame(self.out_frame)
        r2row.pack(fill=X, pady=(6, 0))

        r2 = tb.Radiobutton(r2row, text="Guardar en carpeta de salida:", variable=self.use_same_dir, value=False,
                            command=self._toggle_output_controls)
        r2.pack(side=LEFT)

        self.out_entry = tb.Entry(r2row, textvariable=self.output_dir)
        self.out_entry.pack(side=LEFT, fill=X, expand=True, padx=8)

        self.out_btn = tb.Button(r2row, text="Elegir…", command=self.pick_output_dir)
        self.out_btn.pack(side=LEFT)

        self._toggle_output_controls()

        # Actions
        actions = tb.Frame(upper, padding=(12, 0, 12, 10))
        actions.pack(fill=X)

        # Keep a Progressbar instance for internal updates, but don't show the horizontal bar.
        self.progress = tb.Progressbar(actions, mode="determinate")

        self.start_btn = tb.Button(actions, text="Iniciar unión", bootstyle=SUCCESS, command=self.start_merge)
        self.start_btn.pack(side=LEFT, padx=10)

        self.restart_btn = tb.Button(actions, text="Reiniciar App", bootstyle=DANGER, command=self.restart_app)
        self.restart_btn.pack(side=LEFT, padx=(0, 10))

        self.zoom_minus_btn = tb.Button(actions, text="-", width=3, bootstyle=SECONDARY, command=self.zoom_out)
        self.zoom_minus_btn.pack(side=LEFT, padx=(0, 4))

        self.zoom_btn = tb.Button(actions, text=f"{int(getattr(self, '_zoom_percent', 100))}%", bootstyle=SECONDARY, command=self.reset_zoom_100)
        self.zoom_btn.pack(side=LEFT)

        self.zoom_plus_btn = tb.Button(actions, text="+", width=3, bootstyle=SECONDARY, command=self.zoom_in)
        self.zoom_plus_btn.pack(side=LEFT, padx=(4, 0))

        # Spacer at the end so buttons remain left-aligned
        self._actions_spacer = tb.Frame(actions)
        self._actions_spacer.pack(side=LEFT, fill=X, expand=True)

        # Log (bottom pane)
        logf = tb.Labelframe(paned, text="Log", padding=10)
        paned.add(logf, stretch="always")

        self.logbox = ScrolledText(logf, height=15, autohide=True)
        self.logbox.pack(fill=BOTH, expand=True)
        self._log("Listo. Elige modo y presiona 'Iniciar unión'.")

        self._on_mode_changed()

    def _get_excel_sheet_names(self, excel_path: str) -> list[str]:
        """Best-effort list of sheet names for an Excel file.

        Uses Excel COM automation because it supports .xls/.xlsx/.xlsm uniformly.
        Returns [] if unavailable.
        """
        try:
            ap = os.path.abspath(excel_path)
        except Exception:
            ap = excel_path

        cached = self._excel_sheet_cache.get(ap)
        if cached is not None:
            return cached

        names: list[str] = []
        try:
            if not ap or not os.path.exists(ap):
                self._excel_sheet_cache[ap] = []
                return []

            try:
                import pythoncom  # type: ignore
                import win32com.client  # type: ignore
            except Exception:
                # pywin32 is optional for launching UI; if missing, just don't populate.
                self._excel_sheet_cache[ap] = []
                return []

            pythoncom.CoInitialize()
            excel = None
            wb = None
            try:
                excel = win32com.client.DispatchEx('Excel.Application')
                excel.Visible = False
                excel.DisplayAlerts = False

                # Open ReadOnly; avoid prompts and link updates.
                try:
                    wb = excel.Workbooks.Open(ap, ReadOnly=True, UpdateLinks=0, AddToMru=False)
                except Exception:
                    wb = excel.Workbooks.Open(ap, ReadOnly=True)

                try:
                    for ws in wb.Worksheets:
                        try:
                            n = str(ws.Name).strip()
                            if n:
                                names.append(n)
                        except Exception:
                            pass
                except Exception:
                    pass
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
        except Exception:
            names = []

        # De-dup while preserving order
        seen: set[str] = set()
        unique: list[str] = []
        for n in names:
            if n not in seen:
                seen.add(n)
                unique.append(n)

        self._excel_sheet_cache[ap] = unique
        return unique

    def _on_mode_changed(self):
        mode = (self.mode.get() or "").strip()
        if mode == "Anexos":
            try:
                self.ingresos_frame.pack_forget()
            except Exception:
                pass
            try:
                self.manual_frame.pack_forget()
            except Exception:
                pass
            self.anexos_frame.pack(fill=X, pady=(10, 0))
            try:
                self.out_frame.pack(fill=X, padx=12, pady=(0, 10))
            except Exception:
                pass
        elif mode == "Manual":
            try:
                self.ingresos_frame.pack_forget()
            except Exception:
                pass
            try:
                self.anexos_frame.pack_forget()
            except Exception:
                pass
            self.manual_frame.pack(fill=BOTH, expand=True, pady=(10, 0))
            try:
                self.out_frame.pack_forget()
            except Exception:
                pass
        else:
            try:
                self.anexos_frame.pack_forget()
            except Exception:
                pass
            try:
                self.manual_frame.pack_forget()
            except Exception:
                pass
            self.ingresos_frame.pack(fill=X, pady=(10, 0))
            try:
                self.out_frame.pack(fill=X, padx=12, pady=(0, 10))
            except Exception:
                pass

    # -------- Manual mode helpers --------
    def _manual_sync_table_layout(self) -> None:
        """Synchronize header/row column widths immediately.

        Tk sometimes delays the canvas <Configure> event until the user interacts
        (e.g., scroll/resize). We manually apply the same sizing so columns align
        right after adding files.
        """
        try:
            self.update_idletasks()
        except Exception:
            pass

        canvas = getattr(self, "manual_rows_canvas", None)
        win_id = getattr(self, "_manual_rows_window", None)
        if canvas is None or win_id is None:
            return

        try:
            w = int(canvas.winfo_width() or 0)
        except Exception:
            w = 0
        if w <= 1:
            # Not realized yet; try again shortly.
            try:
                self.after(30, self._manual_sync_table_layout)
            except Exception:
                pass
            return

        try:
            canvas.itemconfigure(win_id, width=w)
        except Exception:
            pass
        try:
            self._manual_table_width_px = int(w)
        except Exception:
            self._manual_table_width_px = 0
        try:
            self._manual_apply_column_layout()
        except Exception:
            pass

    def _manual_schedule_refresh(self) -> None:
        if getattr(self, "_manual_refresh_scheduled", False):
            return
        self._manual_refresh_scheduled = True

        def _do_refresh():
            try:
                self._manual_refresh_scheduled = False
            except Exception:
                pass
            try:
                self._manual_refresh_group_options()
            except Exception:
                pass
            try:
                self._manual_sync_table_layout()
            except Exception:
                pass

        try:
            self.after_idle(_do_refresh)
        except Exception:
            # Fallback: do it immediately.
            _do_refresh()

    def _manual_prompt_folder_add_mode(self, existing_groups: list[int], parent=None) -> tuple[str, int | None] | None:
        """Ask user how to map folders to 'Archivo' (group) for Manual folder import.

        Returns:
            None if cancelled, else (mode, existing_group).
            mode in: 'single' | 'split' | 'existing'
            existing_group is only set when mode == 'existing'.
        """

        owner = parent if parent is not None else self
        dlg = tb.Toplevel(owner)
        dlg.title("Agregar por carpeta")
        dlg.geometry("560x320")
        dlg.minsize(560, 320)
        dlg.resizable(False, False)
        try:
            if parent is not None:
                dlg.transient(parent)
        except Exception:
            pass
        try:
            dlg.grab_set()
        except Exception:
            pass
        try:
            dlg.lift()
        except Exception:
            pass
        try:
            dlg.focus_force()
        except Exception:
            pass

        result: dict[str, object] = {"mode": None, "existing_group": None}

        tb.Label(
            dlg,
            text=(
                "¿Cómo quieres agregar las carpetas?\n\n"
                "• Un solo archivo: todas las carpetas se agregan a un Archivo NUEVO (siguiente número).\n"
                "• Archivos por carpeta: cada carpeta se agrega a un Archivo NUEVO distinto.\n"
                "• Archivo existente: eliges a qué Archivo existente se agregan."
            ),
            justify=LEFT,
        ).pack(fill=X, padx=14, pady=(14, 10))

        btns = tb.Frame(dlg)
        btns.pack(fill=X, padx=14, pady=(0, 12))

        def choose(mode: str | None, existing_group: int | None = None):
            result["mode"] = mode
            result["existing_group"] = existing_group
            try:
                dlg.destroy()
            except Exception:
                pass

        tb.Button(btns, text="Un solo archivo", bootstyle=SUCCESS, command=lambda: choose("single")).pack(fill=X, pady=4)
        tb.Button(btns, text="Archivos por carpeta", bootstyle=INFO, command=lambda: choose("split")).pack(fill=X, pady=4)

        # Existing group selector (only shown when there are existing groups)
        if existing_groups:
            row = tb.Frame(btns)
            row.pack(fill=X, pady=6)
            tb.Label(row, text="Archivo existente:").pack(side=LEFT)
            existing_var = tk.IntVar(value=int(existing_groups[0]))
            tb.Combobox(
                row,
                width=8,
                state="readonly",
                values=list(existing_groups),
                textvariable=existing_var,
            ).pack(side=LEFT, padx=(8, 8))
            tb.Button(
                row,
                text="Agregar a ese archivo",
                bootstyle=PRIMARY,
                command=lambda: choose("existing", int(existing_var.get() or 1)),
            ).pack(side=LEFT, fill=X, expand=True)

        tb.Button(dlg, text="Cancelar", bootstyle=SECONDARY, command=lambda: choose(None)).pack(anchor=E, padx=14, pady=(0, 14))

        try:
            dlg.wait_window(dlg)
        except Exception:
            pass

        mode = result.get("mode")
        if not mode:
            return None
        mode = str(mode)
        if mode == "existing":
            try:
                g = int(result.get("existing_group") or (existing_groups[0] if existing_groups else 1))
            except Exception:
                g = int(existing_groups[0]) if existing_groups else 1
            return ("existing", int(g))
        return (mode, None)

    def _manual_prompt_add_files_target(self, existing_groups: list[int], parent=None) -> tuple[str, int | None] | None:
        """For 'Agregar archivos…': choose NEW group or EXISTING group.

        Returns:
            None if cancelled
            ("new", None)
            ("existing", group_number)
        """
        owner = parent if parent is not None else self
        dlg = tb.Toplevel(owner)
        dlg.title("Agregar archivos")
        dlg.geometry("520x220")
        dlg.minsize(520, 220)
        dlg.resizable(False, False)
        try:
            if parent is not None:
                dlg.transient(parent)
        except Exception:
            pass
        try:
            dlg.grab_set()
        except Exception:
            pass
        try:
            dlg.lift()
        except Exception:
            pass
        try:
            dlg.focus_force()
        except Exception:
            pass

        result: dict[str, object] = {"mode": None, "existing_group": None}

        tb.Label(
            dlg,
            text=(
                "¿A qué Archivo quieres agregar estos archivos?\n\n"
                "• Nuevo: se crea un Archivo nuevo (siguiente número).\n"
                "• Existente: se agregan a un Archivo ya existente."
            ),
            justify=LEFT,
        ).pack(fill=X, padx=14, pady=(14, 10))

        btns = tb.Frame(dlg)
        btns.pack(fill=X, padx=14, pady=(0, 10))

        def choose(mode: str | None, existing_group: int | None = None):
            result["mode"] = mode
            result["existing_group"] = existing_group
            try:
                dlg.destroy()
            except Exception:
                pass

        tb.Button(btns, text="Archivo nuevo", bootstyle=SUCCESS, command=lambda: choose("new")).pack(fill=X, pady=4)
        if existing_groups:
            row = tb.Frame(btns)
            row.pack(fill=X, pady=4)
            tb.Label(row, text="Archivo existente:").pack(side=LEFT)
            existing_var = tk.IntVar(value=int(existing_groups[0]))
            tb.Combobox(
                row,
                width=8,
                state="readonly",
                values=list(existing_groups),
                textvariable=existing_var,
            ).pack(side=LEFT, padx=(8, 8))
            tb.Button(
                row,
                text="Agregar",
                bootstyle=PRIMARY,
                command=lambda: choose("existing", int(existing_var.get() or 1)),
            ).pack(side=LEFT, fill=X, expand=True)

        tb.Button(dlg, text="Cancelar", bootstyle=SECONDARY, command=lambda: choose(None)).pack(anchor=E, padx=14, pady=(0, 14))

        try:
            dlg.wait_window(dlg)
        except Exception:
            pass

        mode = result.get("mode")
        if not mode:
            return None
        mode = str(mode)
        if mode == "existing":
            try:
                g = int(result.get("existing_group") or (existing_groups[0] if existing_groups else 1))
            except Exception:
                g = int(existing_groups[0]) if existing_groups else 1
            return ("existing", int(g))
        return ("new", None)

    def manual_add_files(self):
        paths = filedialog.askopenfilenames(
            title="Selecciona archivos (PDF/Word/Excel)",
            parent=self,
            filetypes=[
                ("Soportados", "*.pdf *.doc *.docx *.xls *.xlsx *.xlsm"),
                ("PDF", "*.pdf"),
                ("Word", "*.doc *.docx"),
                ("Excel", "*.xls *.xlsx *.xlsm"),
                ("Todos", "*.*"),
            ],
        )
        if not paths:
            return

        from Src.Model.manual_merge import detect_kind

        # Only keep new files (avoid prompting if everything is duplicated)
        existing_names = {os.path.basename(it["path"]).lower() for it in self.manual_items}
        
        new_abs_paths: list[str] = []
        duplicated_names: list[str] = []
        
        for p in paths:
            ap = os.path.abspath(p)
            bname = os.path.basename(ap)
            
            if bname.lower() in existing_names:
                if bname not in duplicated_names:
                    duplicated_names.append(bname)
            else:
                new_abs_paths.append(ap)
                existing_names.add(bname.lower())
                
        if duplicated_names:
            msg = "Los siguientes archivos ya existen en la lista y no se agregarán:\n\n"
            if len(duplicated_names) > 10:
                msg += "\n".join(f"- {n}" for n in duplicated_names[:10])
                msg += f"\n\n... y {len(duplicated_names) - 10} más."
            else:
                msg += "\n".join(f"- {n}" for n in duplicated_names)
            messagebox.showwarning("Archivos duplicados", msg, parent=self)

        if not new_abs_paths:
            return

        # Choose group target for these files
        existing_groups: list[int] = []
        try:
            for it in self.manual_items:
                try:
                    g = int(it.get("group") or 1)
                except Exception:
                    g = 1
                if g >= 1:
                    existing_groups.append(g)
        except Exception:
            existing_groups = []
        existing_groups = sorted(set(existing_groups))

        if existing_groups:
            res = self._manual_prompt_add_files_target(existing_groups, parent=self)
            if not res:
                return
            mode, picked_existing = res
            if mode == "existing":
                try:
                    group_for_files = int(picked_existing or existing_groups[0])
                except Exception:
                    group_for_files = int(existing_groups[0])
            else:
                group_for_files = int(max(existing_groups)) + 1
        else:
            # No groups yet: first group is 1
            group_for_files = 1

        for ap in new_abs_paths:
            kind = detect_kind(Path(ap))
            self._manual_add_row(ap, kind, group=group_for_files)

        self._manual_schedule_refresh()

    def _manual_add_row(self, path: str, kind: str, group: int = 1):
        row = tb.Frame(self.manual_rows_container)
        row.pack(fill=X, pady=2)

        # grid columns match header: 0 swatch,1 grupo,2 orden,3 delete,4 archivo,5 handle,6 tipo,7 hojas
        for c in range(8):
            row.grid_columnconfigure(c, weight=0)
        row.grid_columnconfigure(4, weight=0)
        row.grid_columnconfigure(7, weight=1)

        try:
            group = int(group)
        except Exception:
            group = 1
        if group < 1:
            group = 1

        # Small color swatch to visualize group (constant color; no order shading)
        swatch = tk.Label(row, text=" ", width=2, relief="groove")
        swatch.grid(row=0, column=0, sticky="w", padx=(6, 8), pady=2)

        group_var = tk.IntVar(value=group)
        group_cb = tb.Combobox(
            row,
            width=4,
            state="readonly",
            values=[1],
            textvariable=group_var,
        )
        group_cb.grid(row=0, column=1, sticky="w", padx=(0, 8), pady=1)
        group_cb.bind("<<ComboboxSelected>>", lambda _e, p=path: self._manual_on_group_changed(p))

        order_var = tk.IntVar(value=0)  # assigned in refresh
        order_cb = tb.Combobox(
            row,
            width=4,
            state="readonly",
            values=[1],
            textvariable=order_var,
        )
        order_cb.grid(row=0, column=2, sticky="w", padx=(0, 8), pady=1)
        # Capture current order before the user changes it (needed for swap behavior).
        try:
            order_cb.bind(
                "<ButtonPress-1>",
                lambda _e, p=path, v=order_var: self._manual_prev_order_by_path.__setitem__(p, int(v.get() or 0)),
                add=True,
            )
        except Exception:
            pass
        order_cb.bind("<<ComboboxSelected>>", lambda _e, p=path: self._manual_on_order_changed(p))

        tb.Button(
            row,
            text="X",
            width=2,
            bootstyle=DANGER,
            command=lambda p=path: self._manual_remove_path(p),
        ).grid(row=0, column=3, sticky="w", padx=(0, 10), pady=1)

        tb.Label(row, text=os.path.basename(path), anchor=W).grid(row=0, column=4, sticky="ew")

        # Spacer for the header resize-handle column so subsequent columns align.
        _row_handle_spacer = tb.Frame(row, width=14)
        try:
            _row_handle_spacer.grid_propagate(False)
        except Exception:
            pass
        _row_handle_spacer.grid(row=0, column=5, sticky="ns", padx=(6, 6))

        # Tipo badge (border + subtle fill)
        kind_norm = (kind or "").strip().lower()
        badge_border = "#6c757d"
        badge_bg = "#f2f2f2"
        badge_fg = "#222222"
        if kind_norm == "excel":
            badge_border = "#2ecc71"
            badge_bg = "#e9f7ef"
            badge_fg = "#1e7e34"
        elif kind_norm == "pdf":
            badge_border = "#e74c3c"
            badge_bg = "#fdecea"
            badge_fg = "#a93226"
        elif kind_norm == "word":
            badge_border = "#3498db"
            badge_bg = "#eaf3fb"
            badge_fg = "#1f6fb2"

        badge = tk.Frame(row, highlightthickness=1, highlightbackground=badge_border, bg=badge_bg)
        tk.Label(
            badge,
            text=(kind_norm or "-").upper(),
            bg=badge_bg,
            fg=badge_fg,
            font=("Segoe UI", 9, "bold"),
            padx=8,
            pady=2,
        ).pack()
        badge.grid(row=0, column=6, sticky="w", padx=(8, 0), pady=1)

        excel_sheet_vars: list[tk.StringVar] = []
        excel_sheet_rows: list[tb.Frame] = []
        excel_sheet_minus_buttons: list[tk.Widget] = []

        sheet_values: list[str] = []
        if kind == "excel":
            try:
                sheet_values = self._get_excel_sheet_names(path)
            except Exception:
                sheet_values = []

        sheets_wrap = tb.Frame(row)
        sheets_wrap.grid(row=0, column=7, sticky="ew", padx=(10, 0))

        def _sync_sheet_remove_buttons():
            # If there is only one sheet, don't allow removing it.
            can_remove = len(excel_sheet_vars) >= 2
            state = "normal" if can_remove else "disabled"
            for b in list(excel_sheet_minus_buttons):
                try:
                    b.configure(state=state)
                except Exception:
                    pass

        def add_sheet(value: str = ""):
            v = tk.StringVar(value=value)
            excel_sheet_vars.append(v)
            r = tb.Frame(sheets_wrap)
            r.pack(fill=X, pady=1)

            if kind == "excel" and sheet_values:
                # If a default was provided but doesn't exist, pick first available.
                if value and value not in sheet_values:
                    try:
                        v.set(sheet_values[0])
                    except Exception:
                        pass
                if not (v.get() or "").strip():
                    try:
                        v.set(sheet_values[0])
                    except Exception:
                        pass

                tb.Combobox(
                    r,
                    textvariable=v,
                    values=sheet_values,
                    state="readonly",
                    width=18,
                ).pack(side=LEFT)
            else:
                tb.Entry(r, textvariable=v, width=18).pack(side=LEFT)

            tb.Button(r, text="+", width=3, bootstyle=INFO, command=lambda: add_sheet("")).pack(side=LEFT, padx=(6, 0))
            btn_minus = tb.Button(
                r,
                text="-",
                width=3,
                bootstyle=WARNING,
                command=lambda rv=r, vv=v: remove_sheet(rv, vv),
            )
            btn_minus.pack(side=LEFT, padx=(4, 0))
            excel_sheet_minus_buttons.append(btn_minus)
            excel_sheet_rows.append(r)
            _sync_sheet_remove_buttons()

        def remove_sheet(rm_row: tb.Frame, rm_var: tk.StringVar):
            # Don't allow deleting the last remaining sheet.
            if len(excel_sheet_vars) <= 1:
                _sync_sheet_remove_buttons()
                return

            try:
                rm_row.destroy()
            except Exception:
                pass
            try:
                if rm_var in excel_sheet_vars:
                    excel_sheet_vars.remove(rm_var)
            except Exception:
                pass

            # Safety: if something ever leaves the list empty, re-add a default.
            if kind == "excel" and not excel_sheet_vars:
                default_sheet = (self.manual_sheet_fallback.get() or "portada").strip() or "portada"
                if sheet_values and default_sheet not in sheet_values:
                    default_sheet = sheet_values[0]
                add_sheet(default_sheet)

            _sync_sheet_remove_buttons()

        if kind == "excel":
            default_sheet = "portada"
            if sheet_values and default_sheet not in sheet_values:
                default_sheet = sheet_values[0]
            add_sheet(default_sheet)
        else:
            tb.Label(sheets_wrap, text="-").pack(anchor=W)

        def bind_wheel_recursive(w):
            try:
                w.bind("<MouseWheel>", lambda e: self.manual_rows_canvas.yview_scroll(int(-1 * (getattr(e, "delta", 0) / 120)) or (-1 if getattr(e, "delta", 0) > 0 else 1), "units"), add=True)
                w.bind("<Button-4>", lambda e: self.manual_rows_canvas.yview_scroll(-1, "units"), add=True)
                w.bind("<Button-5>", lambda e: self.manual_rows_canvas.yview_scroll(1, "units"), add=True)
            except Exception:
                pass
            try:
                for c in w.winfo_children():
                    bind_wheel_recursive(c)
            except Exception:
                pass

        # Ensure wheel scroll works when hovering this row or its widgets.
        bind_wheel_recursive(row)

        self.manual_items.append(
            {
                "path": path,
                "kind": kind,
                "row": row,
                "excel_sheet_vars": excel_sheet_vars,
                "group_var": group_var,
                "group_cb": group_cb,
                "order_var": order_var,
                "order_cb": order_cb,
                "swatch": swatch,
            }
        )

        try:
            self._manual_prev_order_by_path[path] = int(order_var.get() or 0)
        except Exception:
            self._manual_prev_order_by_path[path] = 0

        self._manual_schedule_refresh()

    def manual_add_folder(self):
        """Agregar archivos por carpeta: cada carpeta seleccionada = un grupo."""
        try:
            if self._manual_folder_picker_dlg is not None and bool(self._manual_folder_picker_dlg.winfo_exists()):
                try:
                    self._manual_folder_picker_dlg.deiconify()
                except Exception:
                    pass
                try:
                    self._manual_folder_picker_dlg.lift()
                except Exception:
                    pass
                try:
                    self._manual_folder_picker_dlg.focus_force()
                except Exception:
                    pass
                return
        except Exception:
            pass

        self._open_manual_direct_folder_picker()

    def manual_sort_kind_first(self, kind_first: str) -> None:
        """Reorder items within each group so the given kind appears first.

        Kinds: 'pdf' | 'excel' | 'word'
        The function updates the Order values (1..n) per group and refreshes the UI.
        """
        kind_first = (kind_first or "").strip().lower()
        if kind_first not in ("pdf", "excel", "word"):
            return

        if not getattr(self, "manual_items", None):
            return

        # Stable tie-breaker based on current insertion order.
        index_map = {it.get("path"): idx for idx, it in enumerate(self.manual_items)}

        def _kind_prio(k: str) -> int:
            k = (k or "").strip().lower()
            return 0 if k == kind_first else 1

        # Group rows
        group_rows: dict[int, list[dict]] = {}
        for it in self.manual_items:
            try:
                g = int(it.get("group_var").get())
            except Exception:
                g = 1
            if g < 1:
                g = 1
            group_rows.setdefault(g, []).append(it)

        # Reassign orders inside each group based on type priority.
        for g, rows in group_rows.items():
            def _row_key(r: dict):
                try:
                    o = int(r.get("order_var").get())
                except Exception:
                    o = 10**9
                if o < 1:
                    o = 10**9
                return (
                    _kind_prio(str(r.get("kind", ""))),
                    o,
                    index_map.get(r.get("path"), 10**9),
                )

            ordered = list(rows)
            ordered.sort(key=_row_key)
            for pos, r in enumerate(ordered, start=1):
                try:
                    r.get("order_var").set(pos)
                except Exception:
                    pass
                try:
                    self._manual_prev_order_by_path[r.get("path")] = int(pos)
                except Exception:
                    pass

        self._manual_last_order_change = None
        self._manual_schedule_refresh()

    def _open_manual_direct_folder_picker(self) -> None:
        # Determine existing groups in the Manual table (for "Archivo existente")
        existing_groups: list[int] = []
        try:
            gs = set()
            for it in getattr(self, "manual_items", []) or []:
                try:
                    gs.add(int(it.get("group_var").get()))
                except Exception:
                    pass
            existing_groups = sorted([g for g in gs if g >= 1])
        except Exception:
            existing_groups = []

        dlg = tb.Toplevel(self)
        dlg.title("Agregar por carpeta (Manual)")
        dlg.geometry("860x520")
        dlg.minsize(860, 520)
        dlg.resizable(True, True)
        dlg.grab_set()

        # Register as the single active dialog instance.
        self._manual_folder_picker_dlg = dlg

        def _cleanup_folder_picker():
            try:
                if getattr(self, "_manual_folder_picker_dlg", None) is dlg:
                    self._manual_folder_picker_dlg = None
            except Exception:
                pass

        def _close_folder_picker():
            _cleanup_folder_picker()
            try:
                dlg.destroy()
            except Exception:
                pass

        try:
            dlg.protocol("WM_DELETE_WINDOW", _close_folder_picker)
        except Exception:
            pass
        try:
            dlg.bind("<Destroy>", lambda _e: _cleanup_folder_picker(), add=True)
        except Exception:
            pass

        def _release_grab_safe():
            try:
                dlg.grab_release()
            except Exception:
                pass

        def _regrab_safe():
            try:
                if bool(dlg.winfo_exists()):
                    dlg.grab_set()
            except Exception:
                pass

        tb.Label(
            dlg,
            text=(
                "Agrega una o varias carpetas.\n"
                "Cada carpeta puede pertenecer a un Grupo (puedes elegirlo).\n"
                "Se tomarán PDFs/Word/Excel que estén dentro de cada carpeta."
            ),
            justify=LEFT,
        ).pack(fill=X, padx=12, pady=(12, 6))

        # Buttons on top
        btns = tb.Frame(dlg)
        btns.pack(fill=X, padx=12, pady=(0, 8))

        list_row = tb.Frame(dlg)
        # packed after the buttons so it stays below
        list_row.pack(fill=BOTH, expand=True, padx=12, pady=(0, 10))

        # Max existing group number (0 when there are no existing groups)
        max_existing_group = 0
        try:
            if existing_groups:
                max_existing_group = int(max(existing_groups))
        except Exception:
            max_existing_group = 0
        for it in getattr(self, "manual_items", []):
            try:
                v = int(it.get("group_var").get())
                if v > max_existing_group:
                    max_existing_group = v
            except Exception:
                continue

        existing_group_values = existing_groups[:] if existing_groups else [1]

        # Scrollable "table" with per-folder group combobox
        table_wrap = tb.Labelframe(list_row, text="Carpetas", padding=6)
        table_wrap.pack(side=LEFT, fill=BOTH, expand=True)

        header = tb.Frame(table_wrap)
        header.pack(fill=X)
        tb.Label(header, text="Archivo", width=8).pack(side=LEFT, padx=(6, 6))
        tb.Label(header, text="Orden", width=8).pack(side=LEFT, padx=(0, 6))
        tb.Label(header, text="Carpeta").pack(side=LEFT, padx=(0, 8))

        canvas = tk.Canvas(table_wrap, highlightthickness=0)
        sb = tb.Scrollbar(table_wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side=LEFT, fill=BOTH, expand=True)
        sb.pack(side=LEFT, fill=Y)

        inner = tb.Frame(canvas)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _on_inner_configure(_e=None):
            try:
                canvas.configure(scrollregion=canvas.bbox("all"))
            except Exception:
                pass

        def _on_canvas_configure(e):
            try:
                canvas.itemconfigure(win, width=e.width)
            except Exception:
                pass

        inner.bind("<Configure>", _on_inner_configure)
        canvas.bind("<Configure>", _on_canvas_configure)

        folder_entries: list[dict] = []
        _prev_order_by_folder: dict[str, int] = {}
        _last_order_change: str | None = None

        # Track group numbers the user has actually used/seen in this dialog.
        # This keeps the combobox options small while still allowing switching back.
        seen_groups: set[int] = set()
        try:
            for g in existing_groups or []:
                try:
                    gi = int(g)
                    if gi >= 1:
                        seen_groups.add(gi)
                except Exception:
                    pass
        except Exception:
            pass

        def _current_existing_groups() -> list[int]:
            """Groups that already exist (Manual table + rows already added in this dialog)."""
            gs: set[int] = set()
            try:
                for g in existing_groups or []:
                    if int(g) >= 1:
                        gs.add(int(g))
            except Exception:
                pass
            for ent in folder_entries:
                try:
                    gv = int(ent.get("group_var").get())
                    if gv >= 1:
                        gs.add(int(gv))
                except Exception:
                    continue
            out = sorted(gs)
            return out

        def _combo_values_editable() -> list[int]:
            # Values shown for editable rows: seen/current groups + next (max+1).
            cur: set[int] = set(seen_groups)
            for ent in folder_entries:
                try:
                    gv = int(ent.get("group_var").get())
                    if gv >= 1:
                        cur.add(gv)
                except Exception:
                    pass
            if not cur:
                cur.add(1)
            out = sorted(cur)
            nxt = max(out) + 1
            out.append(int(nxt))
            return out

        def _combo_values_existing() -> list[int]:
            # Values shown for 'Archivo existente': only groups that exist now (no next).
            vals = _current_existing_groups()
            return vals if vals else [1]

        # Scroll with wheel inside the table (bind to many widgets so it works everywhere)
        def _wheel(event):
            delta = getattr(event, "delta", 0)
            if not delta:
                return
            units = int(-1 * (delta / 120))
            if units == 0:
                units = -1 if delta > 0 else 1
            try:
                canvas.yview_scroll(units, "units")
            except Exception:
                pass
            return "break"

        def _bind_wheel_recursive(w):
            try:
                w.bind("<MouseWheel>", _wheel, add=True)
            except Exception:
                pass
            try:
                for c in w.winfo_children():
                    _bind_wheel_recursive(c)
            except Exception:
                pass

        _bind_wheel_recursive(table_wrap)

        def _next_fresh_group() -> int:
            cur = max_existing_group
            for ent in folder_entries:
                try:
                    gv = int(ent.get("group_var").get())
                    if gv > cur:
                        cur = gv
                except Exception:
                    continue
            nxt = int(cur) + 1
            return nxt if nxt >= 1 else 1

        def _next_default_order(group: int) -> int:
            m = 0
            for ent in folder_entries:
                try:
                    g = int(ent.get("group_var").get())
                except Exception:
                    g = 1
                if g != group:
                    continue
                try:
                    o = int(ent.get("order_var").get())
                except Exception:
                    o = 0
                if o > m:
                    m = o
            return int(m) + 1 if m >= 1 else 1

        def _repack_rows():
            for ent in folder_entries:
                r = ent.get("row")
                if r is None:
                    continue
                try:
                    r.pack_forget()
                except Exception:
                    pass
            for ent in folder_entries:
                r = ent.get("row")
                if r is None:
                    continue
                try:
                    r.pack(fill=X, pady=1)
                except Exception:
                    pass

        def _refresh_group_values():
            # Rows created as "existing" must stay limited to existing groups.
            # Other rows keep their group locked (disabled) and can use a broad values list.
            cur = max_existing_group
            for ent in folder_entries:
                try:
                    gv = int(ent.get("group_var").get())
                    if gv > cur:
                        cur = gv
                except Exception:
                    continue

            broad_values = _combo_values_editable()

            for ent in folder_entries:
                cb = ent.get("group_cb")
                if cb is None:
                    continue
                row_mode = ent.get("row_mode")
                if row_mode == "existing":
                    values_now = _combo_values_existing()
                    try:
                        cb.configure(values=values_now, state="readonly")
                    except Exception:
                        pass
                else:
                    try:
                        cb.configure(values=broad_values, state="readonly")
                    except Exception:
                        pass

        def _refresh_order_values():
            # Order values depend on how many folders are in each group
            counts: dict[int, int] = {}
            for ent in folder_entries:
                try:
                    g = int(ent.get("group_var").get())
                except Exception:
                    g = 1
                if g < 1:
                    g = 1
                counts[g] = counts.get(g, 0) + 1

            for ent in folder_entries:
                ocb = ent.get("order_cb")
                ov = ent.get("order_var")
                if ocb is None or ov is None:
                    continue
                try:
                    g = int(ent.get("group_var").get())
                except Exception:
                    g = 1
                if g < 1:
                    g = 1
                n = max(1, int(counts.get(g, 1)))
                values = list(range(1, n + 1))
                try:
                    ocb.configure(values=values)
                except Exception:
                    pass
                try:
                    cur = int(ov.get())
                except Exception:
                    cur = 1
                if cur < 1:
                    cur = 1
                if cur > n:
                    cur = n
                try:
                    ov.set(cur)
                except Exception:
                    pass
                try:
                    _prev_order_by_folder[str(ent.get("path") or "")] = int(cur)
                except Exception:
                    pass

        def _normalize_and_sort():
            nonlocal _last_order_change
            # Normalize unique orders per group (1..n), then sort visual rows by (group, order, name)
            index_map = {ent.get("path"): idx for idx, ent in enumerate(folder_entries)}
            group_rows: dict[int, list[dict]] = {}
            for ent in folder_entries:
                try:
                    g = int(ent.get("group_var").get())
                except Exception:
                    g = 1
                if g < 1:
                    g = 1
                group_rows.setdefault(g, []).append(ent)

            for g, rows in group_rows.items():
                n = max(1, len(rows))

                def _row_key(r: dict):
                    try:
                        o = int(r.get("order_var").get())
                    except Exception:
                        o = 10**9
                    if o < 1 or o > n:
                        o = 10**9
                    return (o, index_map.get(r.get("path"), 10**9))

                target = None
                if _last_order_change:
                    for r in rows:
                        if r.get("path") == _last_order_change:
                            target = r
                            break

                if target is not None:
                    try:
                        desired = int(target.get("order_var").get())
                    except Exception:
                        desired = n
                    if desired < 1:
                        desired = 1
                    if desired > n:
                        desired = n
                    others = [r for r in rows if r is not target]
                    others.sort(key=_row_key)
                    ordered = list(others)
                    ordered.insert(desired - 1, target)
                else:
                    ordered = list(rows)
                    ordered.sort(key=_row_key)

                for pos, r in enumerate(ordered, start=1):
                    try:
                        r.get("order_var").set(pos)
                    except Exception:
                        pass

            _refresh_group_values()
            _refresh_order_values()

            def _sort_key(ent: dict):
                try:
                    g = int(ent.get("group_var").get())
                except Exception:
                    g = 1
                if g < 1:
                    g = 1
                try:
                    o = int(ent.get("order_var").get())
                except Exception:
                    o = 10**9
                if o < 1:
                    o = 10**9
                nm = os.path.basename(str(ent.get("path") or ""))
                return (g, o, natural_key(nm))

            folder_entries.sort(key=_sort_key)
            _repack_rows()

            _last_order_change = None

        def _add_folder_path(
            p: str,
            row_mode: str,
            group_override: int | None = None,
            order_override: int | None = None,
        ):
            if not p:
                return
            ap = os.path.abspath(p)
            if any(ent.get("path") == ap for ent in folder_entries):
                return

            row = tb.Frame(inner)
            row.pack(fill=X, pady=1)
            # grid: 0 grupo, 1 orden, 2 delete, 3 path
            row.grid_columnconfigure(0, weight=0)
            row.grid_columnconfigure(1, weight=0)
            row.grid_columnconfigure(2, weight=0)
            row.grid_columnconfigure(3, weight=1)

            if group_override is None:
                if row_mode == "single":
                    gv = tk.IntVar(value=1)
                elif row_mode == "split":
                    gv = tk.IntVar(value=_next_fresh_group())
                else:
                    try:
                        vals = _combo_values_existing()
                        gv = tk.IntVar(value=int(vals[0]))
                    except Exception:
                        gv = tk.IntVar(value=1)
            else:
                try:
                    gv = tk.IntVar(value=int(group_override))
                except Exception:
                    if row_mode == "split":
                        gv = tk.IntVar(value=_next_fresh_group())
                    elif row_mode == "single":
                        gv = tk.IntVar(value=1)
                    else:
                        gv = tk.IntVar(value=1)

            g_state = "readonly"
            if row_mode == "existing":
                g_values = _combo_values_existing()
            else:
                g_values = _combo_values_editable()
            gcb = tb.Combobox(row, width=4, state=g_state, values=g_values, textvariable=gv)
            gcb.grid(row=0, column=0, sticky="w", padx=(6, 6))

            if order_override is None:
                ov = tk.IntVar(value=_next_default_order(int(gv.get() or 1)))
            else:
                try:
                    ov = tk.IntVar(value=int(order_override))
                except Exception:
                    ov = tk.IntVar(value=_next_default_order(int(gv.get() or 1)))
            ocb = tb.Combobox(row, width=4, state="readonly", values=[1], textvariable=ov)
            ocb.grid(row=0, column=1, sticky="w", padx=(0, 6))

            xbtn = tb.Button(
                row,
                text="X",
                width=2,
                bootstyle=DANGER,
                command=lambda a=ap: _remove_folder_path(a),
            )
            xbtn.grid(row=0, column=2, sticky="w", padx=(0, 6))

            lbl = tb.Label(row, text=ap, anchor=W)
            lbl.grid(row=0, column=3, sticky="ew", padx=(0, 6))

            # Ensure wheel scroll works over embedded widgets too.
            _bind_wheel_recursive(row)

            ent = {
                "path": ap,
                "row_mode": row_mode,
                "group_var": gv,
                "group_cb": gcb,
                "order_var": ov,
                "order_cb": ocb,
                "row": row,
            }
            folder_entries.append(ent)

            # Mark this group number as seen.
            try:
                gi = int(gv.get() or 0)
                if gi >= 1:
                    seen_groups.add(gi)
            except Exception:
                pass

            def _on_group_changed(_e=None, path=ap):
                nonlocal _last_order_change
                # Remember group number so it remains selectable later.
                try:
                    for r in folder_entries:
                        if r.get("path") == path:
                            gi = int(r.get("group_var").get() or 0)
                            if gi >= 1:
                                seen_groups.add(gi)
                            break
                except Exception:
                    pass
                # Reset order when moving groups so it gets placed cleanly
                for r in folder_entries:
                    if r.get("path") == path:
                        try:
                            r.get("order_var").set(0)
                        except Exception:
                            pass
                        break
                try:
                    _prev_order_by_folder[path] = 0
                except Exception:
                    pass
                _last_order_change = None
                _normalize_and_sort()

            def _on_order_changed(_e=None, path=ap):
                nonlocal _last_order_change
                cur = None
                for r in folder_entries:
                    if r.get("path") == path:
                        cur = r
                        break
                if cur is None:
                    return
                try:
                    g = int(cur.get("group_var").get())
                except Exception:
                    g = 1
                if g < 1:
                    g = 1
                try:
                    new_order = int(cur.get("order_var").get())
                except Exception:
                    new_order = 1
                if new_order < 1:
                    new_order = 1

                old_order = int(_prev_order_by_folder.get(path, new_order) or 0)

                # Swap if occupied and we had a previous valid order
                if old_order >= 1 and old_order != new_order:
                    replaced = None
                    for other in folder_entries:
                        if other.get("path") == path:
                            continue
                        try:
                            og = int(other.get("group_var").get())
                        except Exception:
                            og = 1
                        if og != g:
                            continue
                        try:
                            oo = int(other.get("order_var").get())
                        except Exception:
                            oo = 0
                        if oo == new_order:
                            replaced = other
                            break
                    if replaced is not None:
                        try:
                            replaced.get("order_var").set(old_order)
                            _prev_order_by_folder[str(replaced.get("path") or "")] = int(old_order)
                        except Exception:
                            pass
                    _last_order_change = None
                else:
                    _last_order_change = path

                _prev_order_by_folder[path] = int(new_order)
                _normalize_and_sort()

            try:
                gcb.bind("<<ComboboxSelected>>", _on_group_changed, add=True)
            except Exception:
                pass
            try:
                ocb.bind(
                    "<ButtonPress-1>",
                    lambda _e, p=ap, v=ov: _prev_order_by_folder.__setitem__(p, int(v.get() or 0)),
                    add=True,
                )
            except Exception:
                pass
            try:
                ocb.bind("<<ComboboxSelected>>", _on_order_changed, add=True)
            except Exception:
                pass

            _normalize_and_sort()

        def _remove_folder_path(ap: str):
            for ent in list(folder_entries):
                if ent.get("path") == ap:
                    try:
                        ent.get("row").destroy()
                    except Exception:
                        pass
                    try:
                        folder_entries.remove(ent)
                    except Exception:
                        pass
                    break
            try:
                _prev_order_by_folder.pop(ap, None)
            except Exception:
                pass
            _normalize_and_sort()

        def _prompt_mode_after_pick() -> str | None:
            _release_grab_safe()
            try:
                prompt_groups = _current_existing_groups()
                target = self._manual_prompt_folder_add_mode(prompt_groups, parent=dlg)
            finally:
                _regrab_safe()
            if not target:
                return None

            mode, picked_existing = target
            if mode == "existing":
                try:
                    g = int(picked_existing or 1)
                except Exception:
                    g = 1
                return f"existing:{g}"
            return str(mode)

        def add_one():
            _release_grab_safe()
            try:
                p = filedialog.askdirectory(parent=dlg, title="Selecciona carpeta")
            finally:
                _regrab_safe()
            if not p:
                return
            chosen = _prompt_mode_after_pick()
            if not chosen:
                return
            if chosen == "single":
                # Use a NEW group number (max+1) so it doesn't reuse 1/2/... when they already exist.
                g = _next_fresh_group()
                _add_folder_path(p, row_mode="single", group_override=g)
            elif chosen == "split":
                g = _next_fresh_group()
                _add_folder_path(p, row_mode="split", group_override=g)
                try:
                    self._manual_group_labels[int(g)] = os.path.basename(p)
                except Exception:
                    pass
            else:
                # existing:<group>
                try:
                    g0 = int(str(chosen).split(":", 1)[1])
                except Exception:
                    g0 = int(existing_group_values[0]) if existing_group_values else 1
                _add_folder_path(p, row_mode="existing", group_override=int(g0))

        def select_root():
            _release_grab_safe()
            try:
                root = filedialog.askdirectory(parent=dlg, title="Selecciona la carpeta raíz")
            finally:
                _regrab_safe()
            if not root:
                return
            root = os.path.abspath(root)
            try:
                items = [
                    os.path.join(root, name)
                    for name in os.listdir(root)
                    if os.path.isdir(os.path.join(root, name))
                ]
            except Exception as e:
                Messagebox.show_error(f"No se pudo leer la carpeta: {e}", title="Error")
                return

            items.sort(key=lambda p: natural_key(os.path.basename(p)))
            if not items:
                Messagebox.show_warning("No se encontraron subcarpetas dentro de la raíz.", title="Sin carpetas")
                return

            chosen = _prompt_mode_after_pick()
            if not chosen:
                return

            for p in items:
                if chosen == "single":
                    # One NEW group for all selected folders in this batch.
                    pass
                elif chosen == "split":
                    g = _next_fresh_group()
                    _add_folder_path(p, row_mode="split", group_override=g)
                    try:
                        self._manual_group_labels[int(g)] = os.path.basename(p)
                    except Exception:
                        pass
                else:
                    pass

            # Apply batch behavior for single/existing after the loop decision.
            if chosen == "single":
                g_single = _next_fresh_group()
                for p in items:
                    _add_folder_path(p, row_mode="single", group_override=int(g_single))
            elif str(chosen).startswith("existing:"):
                try:
                    g0 = int(str(chosen).split(":", 1)[1])
                except Exception:
                    g0 = int(existing_group_values[0]) if existing_group_values else 1
                for p in items:
                    _add_folder_path(p, row_mode="existing", group_override=int(g0))

        def remove_selected():
            # For this UI, each row has its own X. Keep this button as a no-op.
            Messagebox.show_info("Usa el botón X de cada fila para quitar una carpeta.", title="Quitar")

        def clear_all():
            for ent in list(folder_entries):
                try:
                    ent.get("row").destroy()
                except Exception:
                    pass
            folder_entries.clear()
            try:
                _prev_order_by_folder.clear()
            except Exception:
                pass
            _normalize_and_sort()

        def add_confirm():
            if not folder_entries:
                Messagebox.show_warning("Agrega al menos una carpeta.", title="Sin carpetas")
                return
            try:
                _close_folder_picker()
            except Exception:
                pass
            pairs: list[tuple[str, int, int]] = []
            for ent in folder_entries:
                try:
                    p = str(ent.get("path") or "").strip()
                except Exception:
                    p = ""
                if not p:
                    continue
                try:
                    g = int(ent.get("group_var").get())
                except Exception:
                    g = 1
                if g < 1:
                    g = 1
                try:
                    o = int(ent.get("order_var").get())
                except Exception:
                    o = 1
                if o < 1:
                    o = 1
                pairs.append((p, int(g), int(o)))
            self._manual_add_from_folders_with_groups(pairs)

        tb.Button(btns, text="Agregar carpeta…", bootstyle=PRIMARY, command=add_one).pack(side=LEFT)
        tb.Button(btns, text="Seleccionar raíz…", bootstyle=INFO, command=select_root).pack(side=LEFT, padx=8)
        tb.Button(btns, text="Limpiar", bootstyle=SECONDARY, command=clear_all).pack(side=LEFT)
        tb.Button(btns, text="Agregar", bootstyle=SUCCESS, command=add_confirm).pack(side=RIGHT)
        tb.Button(btns, text="Cancelar", bootstyle=SECONDARY, command=_close_folder_picker).pack(side=RIGHT, padx=8)

    # (Removed) _open_manual_subfolder_selector: root selection is embedded in the folder picker dialog.

    def _manual_add_from_folders(self, folders: list[str]) -> None:
        pairs: list[tuple[str, int]] = []
        for idx, folder in enumerate(folders or []):
            try:
                pairs.append((folder, idx + 1))
            except Exception:
                pass
        self._manual_add_from_folders_with_groups(pairs)

    def _manual_add_from_folders_with_groups(self, folders_with_groups) -> None:
        from Src.Model.manual_merge import detect_kind

        # Start groups after the current max when a group is not explicitly provided.
        max_group = 1
        for it in self.manual_items:
            try:
                v = int(it.get("group_var").get())
                if v > max_group:
                    max_group = v
            except Exception:
                continue

        supported = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".xlsm"}

        # Normalize input entries and sort by (group, folder_order)
        normalized: list[tuple[str, int, int, int]] = []
        # (folder, group, folder_order, original_index)
        for idx, entry in enumerate(folders_with_groups or []):
            try:
                folder = entry[0]
            except Exception:
                continue
            try:
                group_in = entry[1] if len(entry) > 1 else 0
            except Exception:
                group_in = 0
            try:
                order_in = entry[2] if len(entry) > 2 else (idx + 1)
            except Exception:
                order_in = idx + 1

            try:
                folder = os.path.abspath(str(folder))
            except Exception:
                folder = str(folder)

            try:
                group = int(group_in)
            except Exception:
                group = 0
            try:
                folder_order = int(order_in)
            except Exception:
                folder_order = idx + 1
            if folder_order < 1:
                folder_order = idx + 1

            normalized.append((folder, group, folder_order, idx))

        def _norm_key(t: tuple[str, int, int, int]):
            folder, group, folder_order, idx = t
            gk = group if group >= 1 else (10**9)
            return (gk, folder_order, idx)

        normalized.sort(key=_norm_key)

        added = 0
        for idx, (folder, group_in, _folder_order, _orig_idx) in enumerate(normalized):
            group = int(group_in) if isinstance(group_in, int) else 0
            if group < 1:
                group = max_group + idx + 1 if self.manual_items else (idx + 1)

            found: list[str] = []
            for root_dir, _dirs, files in os.walk(folder):
                for fn in files:
                    if fn.startswith("~$"):
                        continue
                    ext = os.path.splitext(fn)[1].lower()
                    if ext in supported:
                        found.append(os.path.abspath(os.path.join(root_dir, fn)))

            # Stable sort by relative path so the folder structure doesn't feel random
            found.sort(key=lambda p: natural_key(os.path.relpath(p, folder)))

            for ap in found:
                if any(it["path"] == ap for it in self.manual_items):
                    continue
                kind = detect_kind(Path(ap))
                self._manual_add_row(ap, kind, group=group)
                added += 1

        self._manual_schedule_refresh()
        if added:
            self._log(f"Manual: se agregaron {added} archivo(s) desde {len(normalized)} carpeta(s).")
        else:
            self._log("Manual: no se agregaron archivos (ya estaban o no había soportados).")

    def _manual_find_item(self, path: str) -> dict | None:
        for it in self.manual_items:
            if it.get("path") == path:
                return it
        return None

    def _manual_on_group_changed(self, path: str) -> None:
        it = self._manual_find_item(path)
        if it is not None:
            # When moving to another group, reset order so it gets placed cleanly
            try:
                it.get("order_var").set(0)
            except Exception:
                pass
        try:
            self._manual_prev_order_by_path[path] = 0
        except Exception:
            pass
        self._manual_last_order_change = None
        self._manual_schedule_refresh()

    def _manual_on_order_changed(self, path: str) -> None:
        it = self._manual_find_item(path)
        if it is None:
            return

        try:
            g = int(it.get("group_var").get())
        except Exception:
            g = 1
        if g < 1:
            g = 1

        try:
            new_order = int(it.get("order_var").get())
        except Exception:
            new_order = 1
        if new_order < 1:
            new_order = 1

        old_order = int(self._manual_prev_order_by_path.get(path, new_order) or 0)

        # If the row already had a valid order, swap with the row currently occupying the chosen order.
        # This matches the user's expectation: replace == swap.
        if old_order >= 1 and old_order != new_order:
            replaced = None
            for other in self.manual_items:
                if other.get("path") == path:
                    continue
                try:
                    og = int(other.get("group_var").get())
                except Exception:
                    og = 1
                if og != g:
                    continue
                try:
                    oo = int(other.get("order_var").get())
                except Exception:
                    oo = 0
                if oo == new_order:
                    replaced = other
                    break

            if replaced is not None:
                try:
                    replaced.get("order_var").set(old_order)
                    self._manual_prev_order_by_path[replaced.get("path")] = old_order
                except Exception:
                    pass

            # No shifting logic needed; just normalize/refresh visuals.
            self._manual_last_order_change = None
        else:
            # If it had no prior order (0) (e.g., moved groups), keep the old insertion/shift behavior.
            self._manual_last_order_change = path

        self._manual_prev_order_by_path[path] = new_order
        self._manual_schedule_refresh()

    def _manual_set_file_column_width(self, px: int) -> None:
        # Clamp and apply; sheets column will take remaining space.
        try:
            px = int(px)
        except Exception:
            return
        px = max(240, min(1200, px))
        self._manual_col_file_px = px
        self._manual_apply_column_layout()

    def _manual_apply_column_layout(self) -> None:
        # Compute remaining space for sheets column
        w = int(getattr(self, "_manual_table_width_px", 0) or 0)
        fixed = sum(self._manual_col_fixed.values())
        # plus some padding allowances
        fixed += 40
        file_w = int(getattr(self, "_manual_col_file_px", 520) or 520)
        if w <= 0:
            return
        sheets_w = max(int(getattr(self, "_manual_col_sheets_min_px", 180) or 180), w - fixed - file_w)

        # Apply to header
        try:
            h = self.manual_header
            h.grid_columnconfigure(0, minsize=self._manual_col_fixed["swatch"], weight=0)
            h.grid_columnconfigure(1, minsize=self._manual_col_fixed["grupo"], weight=0)
            h.grid_columnconfigure(2, minsize=self._manual_col_fixed["orden"], weight=0)
            h.grid_columnconfigure(3, minsize=self._manual_col_fixed["delete"], weight=0)
            h.grid_columnconfigure(4, minsize=file_w, weight=0)
            h.grid_columnconfigure(5, minsize=14, weight=0)
            h.grid_columnconfigure(6, minsize=self._manual_col_fixed["tipo"], weight=0)
            h.grid_columnconfigure(7, minsize=sheets_w, weight=1)
        except Exception:
            pass

        # Apply to all rows
        for it in getattr(self, "manual_items", []):
            r = it.get("row")
            if r is None:
                continue
            try:
                r.grid_columnconfigure(0, minsize=self._manual_col_fixed["swatch"], weight=0)
                r.grid_columnconfigure(1, minsize=self._manual_col_fixed["grupo"], weight=0)
                r.grid_columnconfigure(2, minsize=self._manual_col_fixed["orden"], weight=0)
                r.grid_columnconfigure(3, minsize=self._manual_col_fixed["delete"], weight=0)
                r.grid_columnconfigure(4, minsize=file_w, weight=0)
                r.grid_columnconfigure(5, minsize=14, weight=0)
                r.grid_columnconfigure(6, minsize=self._manual_col_fixed["tipo"], weight=0)
                r.grid_columnconfigure(7, minsize=sheets_w, weight=1)
            except Exception:
                pass

    def _manual_remove_path(self, path: str) -> None:
        for it in list(self.manual_items):
            if it.get("path") == path:
                try:
                    it["row"].destroy()
                except Exception:
                    pass
                try:
                    self.manual_items.remove(it)
                except Exception:
                    pass
                break

        try:
            self._manual_prev_order_by_path.pop(path, None)
        except Exception:
            pass

        self._manual_last_order_change = None
        self._manual_schedule_refresh()

    def manual_remove_selected(self):
        # Removed from UI (rows now have an "X" button).
        return

    def manual_clear(self):
        for it in list(self.manual_items):
            try:
                it["row"].destroy()
            except Exception:
                pass
        self.manual_items.clear()
        try:
            self._manual_prev_order_by_path.clear()
        except Exception:
            pass
        try:
            self._manual_group_labels.clear()
        except Exception:
            pass
        self._manual_schedule_refresh()

    def _manual_safe_filename_part(self, s: str) -> str:
        s = (s or "").strip()
        if not s:
            return ""
        bad = '<>:"/\\|?*'
        out: list[str] = []
        for ch in s:
            o = ord(ch)
            if o < 32 or ch in bad:
                out.append("_")
            else:
                out.append(ch)
        cleaned = "".join(out).strip().strip(".")
        return cleaned[:80] if cleaned else ""

    def _manual_refresh_group_options(self):
        """Dynamic numbering for Group + Order, and update color swatches."""

        # --- Group combobox values (1..max+1) ---
        max_group = 1
        for it in self.manual_items:
            try:
                v = int(it["group_var"].get())
                if v > max_group:
                    max_group = v
            except Exception:
                continue

        group_values = list(range(1, max_group + 2))
        for it in self.manual_items:
            cb = it.get("group_cb")
            gv = it.get("group_var")
            if cb is None or gv is None:
                continue
            try:
                cb.configure(values=group_values)
            except Exception:
                pass
            try:
                cur = int(gv.get())
            except Exception:
                cur = 1
            if cur not in group_values:
                try:
                    gv.set(1)
                except Exception:
                    pass

        # --- Order combobox values per group ---
        group_counts: dict[int, int] = {}
        for it in self.manual_items:
            try:
                g = int(it["group_var"].get())
            except Exception:
                g = 1
            if g < 1:
                g = 1
            group_counts[g] = group_counts.get(g, 0) + 1

        # --- Normalize orders per group so they are unique 1..n ---
        index_map = {it.get("path"): idx for idx, it in enumerate(self.manual_items)}
        group_rows: dict[int, list[dict]] = {}
        for it in self.manual_items:
            try:
                g = int(it.get("group_var").get())
            except Exception:
                g = 1
            if g < 1:
                g = 1
            group_rows.setdefault(g, []).append(it)

        for g, rows in group_rows.items():
            n = max(1, len(rows))

            def _row_key(r: dict):
                try:
                    o = int(r.get("order_var").get())
                except Exception:
                    o = 10**9
                if o < 1 or o > n:
                    o = 10**9
                return (o, index_map.get(r.get("path"), 10**9))

            last_path = self._manual_last_order_change
            target = None
            if last_path:
                for r in rows:
                    if r.get("path") == last_path:
                        target = r
                        break

            if target is not None:
                # Place the edited row at its chosen position, shift others around it.
                try:
                    desired = int(target.get("order_var").get())
                except Exception:
                    desired = n
                if desired < 1:
                    desired = 1
                if desired > n:
                    desired = n

                others = [r for r in rows if r is not target]
                others.sort(key=_row_key)
                ordered = list(others)
                ordered.insert(desired - 1, target)
            else:
                # No specific edited row: just normalize stably
                ordered = list(rows)
                ordered.sort(key=_row_key)

            for pos, r in enumerate(ordered, start=1):
                try:
                    r.get("order_var").set(pos)
                except Exception:
                    pass

        for it in self.manual_items:
            try:
                g = int(it["group_var"].get())
            except Exception:
                g = 1
            if g < 1:
                g = 1

            n = max(1, int(group_counts.get(g, 1)))
            order_values = list(range(1, n + 1))

            ocb = it.get("order_cb")
            ov = it.get("order_var")
            if ocb is not None:
                try:
                    ocb.configure(values=order_values)
                except Exception:
                    pass

            cur_order = 1
            try:
                cur_order = int(ov.get()) if ov is not None else 1
            except Exception:
                cur_order = 1
            if cur_order < 1:
                cur_order = 1
            if cur_order > n:
                cur_order = n
                try:
                    if ov is not None:
                        ov.set(n)
                except Exception:
                    pass

            # Keep the "previous order" cache synced so swap behavior works reliably
            # even after normalization or when the user changes order via keyboard.
            try:
                self._manual_prev_order_by_path[it.get("path")] = int(cur_order)
            except Exception:
                pass

            # Update swatch color based on group base (constant color).
            base = self._manual_group_base_colors.get(g)
            if not base:
                # deterministic fallback: cycle palette
                palette = list(self._manual_group_base_colors.values())
                base = palette[(g - 1) % len(palette)]
            sw = it.get("swatch")
            if sw is not None:
                try:
                    sw.configure(bg=base)
                except Exception:
                    pass

        # --- Reorder visual rows by (Group, Order) so the table stays tidy ---
        # Keep a stable tie-breaker based on current order.
        try:
            index_map2 = {it.get("path"): idx for idx, it in enumerate(self.manual_items)}

            def _sort_key(it: dict):
                try:
                    gg = int(it.get("group_var").get())
                except Exception:
                    gg = 1
                if gg < 1:
                    gg = 1
                try:
                    oo = int(it.get("order_var").get())
                except Exception:
                    oo = 10**9
                if oo < 1:
                    oo = 10**9
                return (gg, oo, index_map2.get(it.get("path"), 10**9))

            sorted_items = sorted(list(self.manual_items), key=_sort_key)
            if sorted_items:
                self.manual_items = sorted_items
                for it in self.manual_items:
                    r = it.get("row")
                    if r is None:
                        continue
                    try:
                        r.pack_forget()
                    except Exception:
                        pass
                    try:
                        r.pack(fill=X, pady=2)
                    except Exception:
                        pass
        except Exception:
            # Best-effort only; never break UI refresh.
            pass

        # Force geometry refresh so the new pack order is reflected immediately
        # (otherwise it may appear unsorted until the user scrolls).
        try:
            if getattr(self, "manual_rows_container", None) is not None:
                self.manual_rows_container.update_idletasks()
            if getattr(self, "manual_rows_canvas", None) is not None:
                bbox = self.manual_rows_canvas.bbox("all")
                self.manual_rows_canvas.configure(scrollregion=bbox if bbox else (0, 0, 0, 0))
        except Exception:
            pass

    def _on_anexos_match_changed(self):
        mode = (self.anexos_match_mode.get() or "").strip()
        if mode in ("same", "contains"):
            try:
                self.anexos_suffix_frame.pack_forget()
            except Exception:
                pass
        else:
            self.anexos_suffix_frame.pack(fill=X, pady=(8, 0))

    def add_anexos_suffix(self, value: str = ""):
        var = tk.StringVar(value=value)
        self.anexos_suffix_vars.append(var)

        row = tb.Frame(self.anexos_suffix_list)
        row.pack(fill=X, pady=2)
        tb.Entry(row, textvariable=var, width=18).pack(side=LEFT)
        tb.Button(row, text="-", width=3, bootstyle=WARNING, command=lambda v=var, r=row: self._remove_anexos_suffix(v, r)).pack(side=LEFT, padx=(8, 0))
        tb.Label(row, text="(ej. _CONC)").pack(side=LEFT, padx=(8, 0))

    def _remove_anexos_suffix(self, var: tk.StringVar, row: tb.Frame) -> None:
        try:
            if var in self.anexos_suffix_vars:
                self.anexos_suffix_vars.remove(var)
        except Exception:
            pass
        try:
            row.destroy()
        except Exception:
            pass

    def _get_anexos_suffixes(self) -> list[str]:
        mode = (self.anexos_match_mode.get() or "").strip()
        if mode in ("same", "contains"):
            return [""]

        suffixes: list[str] = []
        for v in self.anexos_suffix_vars:
            s = (v.get() or "").strip()
            if not s:
                continue
            if not s.startswith("_"):
                s = f"_{s}"
            if s not in suffixes:
                suffixes.append(s)
        return suffixes

    def pick_anexos_folder(self):
        path = filedialog.askdirectory(title="Selecciona carpeta (contiene PDFs y Excels)")
        if not path:
            return
        self.anexos_folder.set(os.path.abspath(path))

    def _toggle_output_controls(self):
        use_same = self.use_same_dir.get()
        state = "disabled" if use_same else "normal"
        self.out_entry.configure(state=state)
        self.out_btn.configure(state=state)

    def _log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self.logbox.insert(tk.END, f"[{ts}] {msg}\n")
        self.logbox.see(tk.END)

    def _poll_log_queue(self):
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self._log(msg)
        except queue.Empty:
            pass
        self.after(120, self._poll_log_queue)

    def add_folder(self):
        path = filedialog.askdirectory(title="Selecciona una carpeta principal (ej. F-8223)")
        if not path:
            return
        path = os.path.abspath(path)
        if path not in self.folder_list:
            self.folder_list.append(path)
            self.lb.insert(tk.END, path)

    def load_from_root(self):
        root = filedialog.askdirectory(title="Selecciona una carpeta raíz (contiene F-8223, F-8224, ...)")
        if not root:
            return
        root = os.path.abspath(root)

        subfolders = []
        for name in sorted(os.listdir(root), key=natural_key):
            p = os.path.join(root, name)
            if os.path.isdir(p):
                subfolders.append(p)

        if not subfolders:
            Messagebox.show_warning("No se encontraron subcarpetas en la raíz seleccionada.", title="Sin carpetas")
            return

        self._open_root_selector(root, subfolders)

    def _add_paths(self, paths):
        added = 0
        for p in paths:
            p = os.path.abspath(p)
            if p not in self.folder_list:
                self.folder_list.append(p)
                self.lb.insert(tk.END, p)
                added += 1
        return added

    def _open_root_selector(self, root: str, subfolders: list[str]):
        dlg = tb.Toplevel(self)
        dlg.title("Seleccionar carpetas")
        dlg.geometry("720x480")
        dlg.minsize(720, 480)
        dlg.resizable(True, True)
        dlg.grab_set()

        tb.Label(
            dlg,
            text=f"Raíz: {root}\nSelecciona una o varias carpetas y presiona 'Agregar seleccionadas'",
            justify=LEFT,
        ).pack(fill=X, padx=12, pady=(12, 6))

        filter_var = tk.StringVar(value="")
        filter_row = tb.Frame(dlg)
        filter_row.pack(fill=X, padx=12)
        tb.Label(filter_row, text="Filtro:").pack(side=LEFT)
        filter_entry = tb.Entry(filter_row, textvariable=filter_var)
        filter_entry.pack(side=LEFT, fill=X, expand=True, padx=(8, 0))

        list_row = tb.Frame(dlg)
        list_row.pack(fill=BOTH, expand=True, padx=12, pady=10)

        lb = tk.Listbox(list_row, selectmode=tk.EXTENDED)
        sb = tb.Scrollbar(list_row, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        lb.pack(side=LEFT, fill=BOTH, expand=True)
        sb.pack(side=LEFT, fill=Y)

        shown: list[str] = []

        def repopulate(*_):
            nonlocal shown
            needle = filter_var.get().strip().casefold()
            lb.delete(0, tk.END)
            if not needle:
                shown = subfolders[:]
            else:
                shown = [p for p in subfolders if needle in os.path.basename(p).casefold()]
            for p in shown:
                lb.insert(tk.END, os.path.basename(p))

        filter_var.trace_add("write", repopulate)
        repopulate()
        filter_entry.focus_set()

        btns = tb.Frame(dlg)
        btns.pack(fill=X, padx=12, pady=(0, 12))

        def add_selected():
            idxs = list(lb.curselection())
            if not idxs:
                Messagebox.show_warning("Selecciona al menos una carpeta.", title="Sin selección")
                return
            paths = [shown[i] for i in idxs]
            added = self._add_paths(paths)
            self._log(f"Se agregaron {added} carpeta(s) desde: {root}")
            dlg.destroy()

        def add_all():
            added = self._add_paths(subfolders)
            self._log(f"Se agregaron {added} carpeta(s) desde: {root}")
            dlg.destroy()

        tb.Button(btns, text="Agregar seleccionadas", bootstyle=SUCCESS, command=add_selected).pack(side=LEFT)
        tb.Button(btns, text="Agregar todas", bootstyle=INFO, command=add_all).pack(side=LEFT, padx=8)
        tb.Button(btns, text="Cancelar", bootstyle=SECONDARY, command=dlg.destroy).pack(side=RIGHT)

        # Indicador/handle para redimensionar (útil si no se nota el borde)
        try:
            ttk.Sizegrip(btns).pack(side=RIGHT, padx=(0, 8))
        except Exception:
            pass

        dlg.wait_window(dlg)

    def remove_selected(self):
        sel = list(self.lb.curselection())
        if not sel:
            return
        for idx in reversed(sel):
            path = self.lb.get(idx)
            if path in self.folder_list:
                self.folder_list.remove(path)
            self.lb.delete(idx)

    def clear_list(self):
        self.folder_list.clear()
        self.lb.delete(0, tk.END)

    def pick_output_dir(self):
        path = filedialog.askdirectory(title="Selecciona carpeta de salida")
        if not path:
            return
        self.output_dir.set(os.path.abspath(path))

    def start_merge(self):
        mode = (self.mode.get() or "").strip()

        manual_out_file: str | None = None

        if mode == "Manual":
            if not self.manual_items:
                Messagebox.show_warning("Agrega archivos para unir.", title="Faltan archivos")
                return

            # Importante: los diálogos de Tk deben correr en el hilo principal.
            manual_out_file = filedialog.asksaveasfilename(
                title="Guardar PDF(s) unidos como...",
                defaultextension=".pdf",
                filetypes=[("PDF", "*.pdf")],
            )
            if not manual_out_file:
                return
        elif mode == "Anexos":
            if not self.anexos_folder.get().strip():
                Messagebox.show_warning("Selecciona una carpeta con PDFs y Excels.", title="Falta carpeta")
                return
            if not self.anexos_sheet.get().strip():
                Messagebox.show_warning("Especifica el nombre de la hoja (ej. portada).", title="Falta hoja")
                return
            match_mode = (self.anexos_match_mode.get() or "").strip()
            if match_mode == "suffix":
                if not self._get_anexos_suffixes():
                    Messagebox.show_warning("Agrega al menos un sufijo (ej. _CONC) o usa 'Mismo nombre'.", title="Faltan sufijos")
                    return
        else:
            if not self.folder_list:
                Messagebox.show_warning("Agrega al menos una carpeta principal para procesar.", title="Faltan carpetas")
                return

        if (not self.use_same_dir.get()) and (not self.output_dir.get().strip()):
            Messagebox.show_warning("Selecciona una carpeta de salida o usa la opción de guardar en la misma carpeta.",
                                    title="Falta salida")
            return

        ingresos_folders_with_overwrite = None
        if mode not in ("Manual", "Anexos"):
            ingresos_folders_with_overwrite = []
            for folder in self.folder_list:
                base_name = os.path.basename(folder.rstrip("\\/"))
                if self.use_same_dir.get():
                    out_dir = folder
                else:
                    out_dir = self.output_dir.get().strip()
                target_pdf = os.path.join(out_dir, f"{base_name}.pdf")
                
                if os.path.exists(target_pdf):
                    ans = messagebox.askyesno(
                        title="Confirmar reemplazo",
                        message=f"El archivo '{target_pdf}' ya existe.\n¿Deseas reemplazarlo?\n\n(Sí = Reemplazar, No = Omitir)",
                        parent=self
                    )
                    if ans:
                        ingresos_folders_with_overwrite.append((folder, True))
                    else:
                        continue
                else:
                    ingresos_folders_with_overwrite.append((folder, False))
            
            if not ingresos_folders_with_overwrite:
                return

        self.start_btn.configure(state="disabled")
        # progress maximum is set in worker depending on mode
        self.progress.configure(value=0, maximum=1)

        t = threading.Thread(target=self._run_merge, args=(manual_out_file, ingresos_folders_with_overwrite), daemon=True)
        t.start()

    def _run_merge(self, manual_out_file: str | None = None, ingresos_folders_with_overwrite: list = None):
        ok = 0
        fail = 0
        last_output: str | None = None
        mode = (self.mode.get() or "").strip()

        def qlog(m):  # log a UI vía cola
            self.log_queue.put(m)

        if mode == "Manual":
            from Src.Model.manual_merge import ManualMergeItem, detect_kind, run_manual_merge
            out_file = manual_out_file
            if not out_file:
                qlog("❌ No se seleccionó archivo de salida.")
                self.after(0, lambda: self.start_btn.configure(state="normal"))
                return

            sheet_fallback = (self.manual_sheet_fallback.get() or "").strip()

            base_out = Path(out_file).resolve()
            out_dir = base_out.parent
            base_stem = base_out.stem

            # group items by group number, and sort within group by "Orden"
            groups: dict[int, list[ManualMergeItem]] = {}
            grouped_rows: dict[int, list[tuple[int, int, dict]]] = {}
            # (order_value, insertion_index, row_dict)
            for idx0, row in enumerate(self.manual_items):
                try:
                    g = int(row["group_var"].get())
                except Exception:
                    g = 1
                if g < 1:
                    g = 1
                try:
                    o = int(row.get("order_var").get())
                except Exception:
                    o = 999999
                grouped_rows.setdefault(g, []).append((o, idx0, row))

            for g, triples in grouped_rows.items():
                triples.sort(key=lambda t: (t[0], t[1]))
                for _o, _idx, row in triples:
                    p = row["path"]
                    kind = detect_kind(Path(p))
                    sheets: list[str] = []
                    if kind == "excel":
                        sheets = [v.get() for v in row["excel_sheet_vars"]]
                    groups.setdefault(g, []).append(ManualMergeItem(path=Path(p), kind=kind, sheet_names=sheets))

            group_ids = sorted(groups.keys())
            self.after(0, lambda m=max(1, len(group_ids)): self.progress.configure(value=0, maximum=m))

            outputs: list[Path] = []
            total_errors = 0
            for idx, g in enumerate(group_ids, start=1):
                items = groups[g]

                # output name: if only one group, respect exact chosen filename
                if len(group_ids) == 1:
                    out_path = base_out
                else:
                    label = None
                    try:
                        label = self._manual_group_labels.get(int(g))
                    except Exception:
                        label = None
                    safe_label = self._manual_safe_filename_part(str(label or ""))
                    if safe_label:
                        out_path = out_dir / f"{base_stem}_{safe_label}.pdf"
                        # Avoid collisions when folder names repeat.
                        try:
                            if out_path.exists():
                                out_path = out_dir / f"{base_stem}_{safe_label}_{g}.pdf"
                        except Exception:
                            pass
                    else:
                        out_path = out_dir / f"{base_stem}_{g}.pdf"

                temp_dir = out_dir / f"_tmp_manual_pdf_{g}"
                output, errors = run_manual_merge(items, sheet_fallback, out_path, temp_dir, qlog)
                if output:
                    outputs.append(output)
                    last_output = str(output)
                    ok += 1
                total_errors += int(errors or 0)

                self.after(0, lambda v=idx: self.progress.configure(value=v))

            # fail = number of conversion/merge errors encountered
            fail = total_errors

        elif mode == "Anexos":
            from Src.Model.anexos_merge import plan_outputs, run_anexos_merge

            folder = self.anexos_folder.get().strip()
            sheet = self.anexos_sheet.get().strip()
            match_mode = (self.anexos_match_mode.get() or "").strip() or "suffix"
            suffixes = self._get_anexos_suffixes()
            excel_first = bool(self.anexos_excel_first.get())

            if self.use_same_dir.get():
                out_dir = Path(folder)
            else:
                out_dir = Path(self.output_dir.get().strip())

            planned = plan_outputs(Path(folder), output_dir=out_dir, match_mode=match_mode, suffixes=suffixes)
            self.after(0, lambda m=max(1, len(planned)): self.progress.configure(value=0, maximum=m))

            outputs: list[Path] = []
            error_jobs = 0
            try:
                outputs, error_jobs = run_anexos_merge(Path(folder), sheet, out_dir, match_mode, suffixes, excel_first, qlog)
            except Exception as e:  # noqa: BLE001
                qlog(f"❌ Error: {e}")

            # progress best-effort
            for i in range(1, max(1, len(planned)) + 1):
                self.after(0, lambda v=i: self.progress.configure(value=v))

            ok = len(outputs)
            # En anexos: contamos errores reales aunque se haya generado el PDF.
            fail = int(error_jobs)
            if outputs:
                last_output = str(outputs[-1])

        else:
            folders_to_process = ingresos_folders_with_overwrite or []
            self.after(0, lambda m=len(folders_to_process): self.progress.configure(value=0, maximum=max(1, m)))
            for i, (main_folder, overwrite) in enumerate(folders_to_process, start=1):
                if self.use_same_dir.get():
                    out_dir = main_folder
                else:
                    out_dir = self.output_dir.get().strip()

                result = merge_for_main_folder(main_folder, out_dir, qlog, overwrite=overwrite)
                if result:
                    ok += 1
                    last_output = result
                else:
                    fail += 1

                # actualiza progress en hilo principal
                self.after(0, lambda v=i: self.progress.configure(value=v))

        self.log_queue.put(f"\nResumen: {ok} OK, {fail} con errores / sin PDFs.")
        if last_output:
            self.after(0, lambda p=last_output: self._open_in_file_explorer(p))
            
        def finish_and_prompt():
            self.start_btn.configure(state="normal")
            ans = messagebox.askyesno(
                title="Proceso terminado",
                message=f"Resumen: {ok} OK, {fail} con errores.\n\nPara evitar fallos futuros, ¿deseas reiniciar la aplicación ahora?",
                parent=self
            )
            if ans:
                self.restart_app()

        self.after(500, finish_and_prompt)

    def restart_app(self):
        try:
            subprocess.Popen([sys.executable] + sys.argv)
        except Exception as e:
            self._log(f"Error al reiniciar: {e}")
        self.destroy()
        sys.exit(0)



def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
