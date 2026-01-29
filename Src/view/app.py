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


def merge_for_main_folder(main_folder: str, output_dir: str, log):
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
        self._named_fonts: dict[str, tuple[tkfont.Font, int]] = {}

        self._build_ui()
        self._init_zoom_controls()
        self._poll_log_queue()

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
        self._set_zoom_percent(self._zoom_percent + (10 * direction))
        return "break"

    def _on_ctrl_mousewheel_linux(self, event):
        # Button-4 = up, Button-5 = down
        direction = 1 if getattr(event, "num", 0) == 4 else -1
        self._set_zoom_percent(self._zoom_percent + (10 * direction))
        return "break"

    def _set_zoom_percent(self, percent: int):
        percent = int(max(50, min(200, percent)))
        if percent == self._zoom_percent:
            return
        self._zoom_percent = percent
        self._apply_zoom()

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
        # Main split: upper content + Log (draggable sash)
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
        # grid columns: 0 grupo, 1 orden, 2 swatch, 3 delete, 4 archivo, 5 handle, 6 tipo, 7 hojas
        tb.Label(header, text="Grupo").grid(row=0, column=0, sticky="w", padx=(6, 8))
        tb.Label(header, text="Orden").grid(row=0, column=1, sticky="w", padx=(0, 8))
        tb.Label(header, text="", width=2).grid(row=0, column=2, sticky="w")
        tb.Label(header, text="").grid(row=0, column=3, sticky="w")
        tb.Label(header, text="Archivo").grid(row=0, column=4, sticky="w")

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

        def _on_manual_configure(_e):
            self.manual_rows_canvas.configure(scrollregion=self.manual_rows_canvas.bbox("all"))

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
            # Windows: delta is typically 120 per notch
            units = int(-1 * (delta / 120))
            if units == 0:
                units = -1 if delta > 0 else 1
            self.manual_rows_canvas.yview_scroll(units, "units")
            return "break"

        def _manual_mousewheel_linux(event):
            if not _pointer_is_over_manual_table(event):
                return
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

        help_row = tb.Frame(self.manual_frame)
        help_row.pack(fill=X, pady=(10, 0))
        tb.Label(
            help_row,
            text="Tip: Archivos con el mismo número de 'Grupo' se unirán en un PDF.\n"
            "Ej: Grupo 1 → PDF_1, Grupo 2 → PDF_2, etc.",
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
            7: "#1abc9c",  # teal
            8: "#34495e",  # gray/blue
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

        self.progress = tb.Progressbar(actions, mode="determinate")
        self.progress.pack(side=LEFT, fill=X, expand=True)

        self.start_btn = tb.Button(actions, text="Iniciar unión", bootstyle=SUCCESS, command=self.start_merge)
        self.start_btn.pack(side=LEFT, padx=10)

        self.zoom_btn = tb.Button(actions, text="100%", bootstyle=SECONDARY, command=self.reset_zoom_100)
        self.zoom_btn.pack(side=LEFT)

        # Log (bottom pane)
        logf = tb.Labelframe(paned, text="Log", padding=10)
        paned.add(logf, stretch="always")

        self.logbox = ScrolledText(logf, height=15, autohide=True)
        self.logbox.pack(fill=BOTH, expand=True)
        self._log("Listo. Elige modo y presiona 'Iniciar unión'.")

        self._on_mode_changed()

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
    def manual_add_files(self):
        paths = filedialog.askopenfilenames(
            title="Selecciona archivos (PDF/Word/Excel)",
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

        for p in paths:
            ap = os.path.abspath(p)
            if any(it["path"] == ap for it in self.manual_items):
                continue
            kind = detect_kind(Path(ap))
            self._manual_add_row(ap, kind)

        self._manual_refresh_group_options()

    def _manual_add_row(self, path: str, kind: str):
        row = tb.Frame(self.manual_rows_container)
        row.pack(fill=X, pady=2)

        # grid columns match header: 0 grupo,1 orden,2 swatch,3 delete,4 archivo,6 tipo,7 hojas
        for c in range(8):
            row.grid_columnconfigure(c, weight=0)
        row.grid_columnconfigure(4, weight=0)
        row.grid_columnconfigure(7, weight=1)

        group_var = tk.IntVar(value=1)
        group_cb = tb.Combobox(
            row,
            width=4,
            state="readonly",
            values=[1],
            textvariable=group_var,
        )
        group_cb.grid(row=0, column=0, sticky="w", padx=(6, 8), pady=1)
        group_cb.bind("<<ComboboxSelected>>", lambda _e, p=path: self._manual_on_group_changed(p))

        order_var = tk.IntVar(value=0)  # assigned in refresh
        order_cb = tb.Combobox(
            row,
            width=4,
            state="readonly",
            values=[1],
            textvariable=order_var,
        )
        order_cb.grid(row=0, column=1, sticky="w", padx=(0, 8), pady=1)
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

        # Small color swatch to visualize group/order
        swatch = tk.Label(row, text=" ", width=2, relief="groove")
        swatch.grid(row=0, column=2, sticky="w", padx=(0, 8), pady=2)

        tb.Button(
            row,
            text="X",
            width=2,
            bootstyle=DANGER,
            command=lambda p=path: self._manual_remove_path(p),
        ).grid(row=0, column=3, sticky="w", padx=(0, 10), pady=1)

        tb.Label(row, text=os.path.basename(path), anchor=W).grid(row=0, column=4, sticky="ew")
        tb.Label(row, text=kind.upper(), width=10, anchor=W).grid(row=0, column=6, sticky="w", padx=(8, 0))

        excel_sheet_vars: list[tk.StringVar] = []
        excel_sheet_rows: list[tb.Frame] = []

        sheets_wrap = tb.Frame(row)
        sheets_wrap.grid(row=0, column=7, sticky="ew", padx=(10, 0))

        def add_sheet(value: str = ""):
            v = tk.StringVar(value=value)
            excel_sheet_vars.append(v)
            r = tb.Frame(sheets_wrap)
            r.pack(fill=X, pady=1)
            tb.Entry(r, textvariable=v, width=18).pack(side=LEFT)
            tb.Button(r, text="+", width=3, bootstyle=INFO, command=lambda: add_sheet("")).pack(side=LEFT, padx=(6, 0))
            tb.Button(r, text="-", width=3, bootstyle=WARNING, command=lambda rv=r, vv=v: remove_sheet(rv, vv)).pack(side=LEFT, padx=(4, 0))
            excel_sheet_rows.append(r)

        def remove_sheet(rm_row: tb.Frame, rm_var: tk.StringVar):
            try:
                rm_row.destroy()
            except Exception:
                pass
            try:
                if rm_var in excel_sheet_vars:
                    excel_sheet_vars.remove(rm_var)
            except Exception:
                pass

        if kind == "excel":
            add_sheet("portada")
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

        self._manual_refresh_group_options()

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
        self._manual_refresh_group_options()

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
        self._manual_refresh_group_options()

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
            h.grid_columnconfigure(0, minsize=self._manual_col_fixed["grupo"], weight=0)
            h.grid_columnconfigure(1, minsize=self._manual_col_fixed["orden"], weight=0)
            h.grid_columnconfigure(2, minsize=self._manual_col_fixed["swatch"], weight=0)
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
                r.grid_columnconfigure(0, minsize=self._manual_col_fixed["grupo"], weight=0)
                r.grid_columnconfigure(1, minsize=self._manual_col_fixed["orden"], weight=0)
                r.grid_columnconfigure(2, minsize=self._manual_col_fixed["swatch"], weight=0)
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
        self._manual_refresh_group_options()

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
        self._manual_refresh_group_options()

    def _manual_refresh_group_options(self):
        """Dynamic numbering for Group + Order, and update color swatches."""

        def _hex_to_rgb(h: str) -> tuple[int, int, int]:
            h = (h or "").lstrip("#")
            if len(h) != 6:
                return (0, 0, 0)
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

        def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
            r, g, b = rgb
            return f"#{max(0, min(255, r)):02x}{max(0, min(255, g)):02x}{max(0, min(255, b)):02x}"

        def _mix(c1: str, c2: str, t: float) -> str:
            r1, g1, b1 = _hex_to_rgb(c1)
            r2, g2, b2 = _hex_to_rgb(c2)
            r = round(r1 + (r2 - r1) * t)
            g = round(g1 + (g2 - g1) * t)
            b = round(b1 + (b2 - b1) * t)
            return _rgb_to_hex((r, g, b))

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

            # Update swatch color based on group base + order shade.
            base = self._manual_group_base_colors.get(g)
            if not base:
                # deterministic fallback: cycle palette
                palette = list(self._manual_group_base_colors.values())
                base = palette[(g - 1) % len(palette)]
            # Shade: first order = darker base; later = lighter towards white.
            t = 0.0
            if n > 1:
                t = (cur_order - 1) / (n - 1)
            # cap the lightening so it still looks like the group
            t = 0.55 * max(0.0, min(1.0, t))
            color = _mix(base, "#ffffff", t)
            sw = it.get("swatch")
            if sw is not None:
                try:
                    sw.configure(bg=color)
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

        self.start_btn.configure(state="disabled")
        # progress maximum is set in worker depending on mode
        self.progress.configure(value=0, maximum=1)

        t = threading.Thread(target=self._run_merge, args=(manual_out_file,), daemon=True)
        t.start()

    def _run_merge(self, manual_out_file: str | None = None):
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
            self.after(0, lambda m=len(self.folder_list): self.progress.configure(value=0, maximum=max(1, m)))
            for i, main_folder in enumerate(self.folder_list, start=1):
                if self.use_same_dir.get():
                    out_dir = main_folder
                else:
                    out_dir = self.output_dir.get().strip()

                result = merge_for_main_folder(main_folder, out_dir, qlog)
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
        self.after(0, lambda: self.start_btn.configure(state="normal"))


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
