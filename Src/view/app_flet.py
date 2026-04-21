"""
Unificador de PDFs — interfaz Flet (Material Design 3, animaciones fluidas).
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import getpass
import hmac
import json
import os
import queue
import re
import hashlib
import platform
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

import flet as ft

try:
    import win32crypt  # type: ignore
except Exception:
    win32crypt = None

try:
    import winreg
except Exception:
    winreg = None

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

# ---------------------------------------------------------------------------
# Palette & theme helpers
# ---------------------------------------------------------------------------

PRIMARY    = "#1565C0"   # deep blue
SECONDARY  = "#283593"
ACCENT     = "#42A5F5"   # light blue
SUCCESS    = "#2E7D32"
WARNING    = "#E65100"
DANGER     = "#C62828"
SURFACE    = "#FAFAFA"
CARD_BG    = "#FFFFFF"
CARD_BORDER= "#E0E0E0"
LOG_BG     = "#F5F5F5"
TEXT_MAIN  = "#212121"
TEXT_SUB   = "#616161"
ICON_COLOR = "#1565C0"

GROUP_COLORS = ["#1976D2","#C62828","#2E7D32","#F57F17","#6A1B9A",
                "#00695C","#AD1457","#4527A0"]

def _group_color(g: int) -> str:
    return GROUP_COLORS[(g - 1) % len(GROUP_COLORS)]


# ---------------------------------------------------------------------------
# Trial access protection
# ---------------------------------------------------------------------------

TRIAL_STATE_MAGIC = b"UPTRIAL1"
TRIAL_CONFIG_FILE = "trial_config.json"
TRIAL_REGISTRY_PATH = r"Software\UnificadorPDF\Trial"
TRIAL_REGISTRY_VALUE = "state_b64"
DEFAULT_TRIAL_CONFIG = {
    "password": "Produccion2026!",
    "duration_minutes": 30,
    "max_attempts": 3,
    "pbkdf2_iterations": 240000,
    "password_salt_hex": "819cca333ec1808bf66108aff8bc8fd8",
}


def _runtime_root_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def _load_trial_config() -> dict:
    cfg_path = _runtime_root_dir() / TRIAL_CONFIG_FILE
    config = dict(DEFAULT_TRIAL_CONFIG)

    if not cfg_path.exists():
        return config

    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            config.update(loaded)
    except (OSError, json.JSONDecodeError):
        return config

    try:
        config["duration_minutes"] = max(1, int(config.get("duration_minutes", 30)))
    except (TypeError, ValueError):
        config["duration_minutes"] = 30
    try:
        config["max_attempts"] = max(1, int(config.get("max_attempts", 3)))
    except (TypeError, ValueError):
        config["max_attempts"] = 3
    try:
        config["pbkdf2_iterations"] = max(100000, int(config.get("pbkdf2_iterations", 240000)))
    except (TypeError, ValueError):
        config["pbkdf2_iterations"] = 240000

    config["password"] = str(config.get("password") or DEFAULT_TRIAL_CONFIG["password"])
    config["password_salt_hex"] = str(config.get("password_salt_hex") or DEFAULT_TRIAL_CONFIG["password_salt_hex"])
    return config


class TrialAccessGuard:
    def __init__(self):
        config = _load_trial_config()
        self._trial_duration_seconds = int(config["duration_minutes"]) * 60
        self._max_login_attempts = int(config["max_attempts"])
        self._pbkdf2_iterations = int(config["pbkdf2_iterations"])
        self._password = str(config["password"])
        try:
            self._password_salt = bytes.fromhex(str(config["password_salt_hex"]))
        except ValueError:
            self._password_salt = bytes.fromhex(str(DEFAULT_TRIAL_CONFIG["password_salt_hex"]))

        self._primary_state_path, self._secondary_state_path, self._tertiary_state_path = self._resolve_state_paths()
        self._machine_fingerprint = self._build_machine_fingerprint()
        self._session_last_tick: float | None = None
        self._state = self._load_state()

    def _resolve_state_paths(self) -> tuple[Path, Path, Path | None]:
        home = Path.home()
        app_name = "UnificadorPDF"
        file_name = "trial_state.dat"

        if sys.platform == "win32":
            local_root = Path(os.getenv("LOCALAPPDATA", str(home / "AppData" / "Local")))
            roaming_root = Path(os.getenv("APPDATA", str(home / "AppData" / "Roaming")))
            primary = local_root / app_name / file_name
            secondary = roaming_root / app_name / file_name
            return primary, secondary, None

        if sys.platform == "darwin":
            support_root = home / "Library" / "Application Support"
            prefs_root = home / "Library" / "Preferences"
            cache_root = home / "Library" / "Caches"
            primary = support_root / app_name / file_name
            secondary = prefs_root / app_name / file_name
            tertiary = cache_root / app_name / file_name
            return primary, secondary, tertiary

        data_root = Path(os.getenv("XDG_DATA_HOME", str(home / ".local" / "share")))
        config_root = Path(os.getenv("XDG_CONFIG_HOME", str(home / ".config")))
        cache_root = Path(os.getenv("XDG_CACHE_HOME", str(home / ".cache")))
        primary = data_root / app_name / file_name
        secondary = config_root / app_name / file_name
        tertiary = cache_root / app_name / file_name
        return primary, secondary, tertiary

    def _build_machine_fingerprint(self) -> str:
        try:
            username = getpass.getuser()
        except Exception:
            username = os.getenv("USERNAME", "")
        raw = "|".join([
            platform.system(),
            platform.node(),
            username,
            os.getenv("COMPUTERNAME", ""),
            os.getenv("USERNAME", ""),
            hex(uuid.getnode()),
        ])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _crypto_key(self) -> bytes:
        seed = f"{self._machine_fingerprint}|UNIFICADOR_PDF_TRIAL_V1"
        return hashlib.sha256(seed.encode("utf-8")).digest()

    def _xor_cipher(self, data: bytes) -> bytes:
        key = self._crypto_key()
        return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))

    def _encrypt_blob(self, data: bytes) -> bytes:
        if win32crypt is not None:
            return win32crypt.CryptProtectData(data, "Unificador PDF Trial", None, None, None, 0)
        return self._xor_cipher(data)

    def _decrypt_blob(self, data: bytes) -> bytes:
        if win32crypt is not None:
            return win32crypt.CryptUnprotectData(data, None, None, None, 0)[1]
        return self._xor_cipher(data)

    def _default_state(self) -> dict:
        return {
            "version": 1,
            "machine": self._machine_fingerprint,
            "first_success_ts": None,
            "used_seconds": 0,
            "failed_attempts": 0,
            "blocked": False,
            "blocked_reason": "",
            "updated_at": int(time.time()),
        }

    def _encode_state(self, state: dict) -> bytes:
        payload = json.dumps(state, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        signature = hmac.new(self._crypto_key(), payload, hashlib.sha256).digest()
        blob = TRIAL_STATE_MAGIC + signature + payload
        encrypted = self._encrypt_blob(blob)
        return base64.b64encode(encrypted)

    def _decode_state(self, raw: bytes) -> dict:
        encrypted = base64.b64decode(raw)
        blob = self._decrypt_blob(encrypted)
        if not blob.startswith(TRIAL_STATE_MAGIC):
            raise ValueError("invalid magic")
        min_size = len(TRIAL_STATE_MAGIC) + hashlib.sha256().digest_size
        if len(blob) <= min_size:
            raise ValueError("invalid blob")
        start = len(TRIAL_STATE_MAGIC)
        end = start + hashlib.sha256().digest_size
        signature = blob[start:end]
        payload = blob[end:]
        expected = hmac.new(self._crypto_key(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError("invalid signature")
        return json.loads(payload.decode("utf-8"))

    def _read_state_file(self, path: Path) -> bytes | None:
        try:
            if not path.exists():
                return None
            return path.read_bytes()
        except OSError:
            return None

    def _write_state_file(self, path: Path, raw: bytes) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        except OSError:
            pass

    def _read_state_registry(self) -> bytes | None:
        if sys.platform != "win32" or winreg is None:
            return None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, TRIAL_REGISTRY_PATH, 0, winreg.KEY_READ) as key:
                value, _ = winreg.QueryValueEx(key, TRIAL_REGISTRY_VALUE)
            if isinstance(value, bytes):
                return value
            if isinstance(value, str):
                return value.encode("ascii")
        except OSError:
            return None
        return None

    def _write_state_registry(self, raw: bytes) -> None:
        if sys.platform != "win32" or winreg is None:
            return
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, TRIAL_REGISTRY_PATH, 0, winreg.KEY_WRITE) as key:
                winreg.SetValueEx(key, TRIAL_REGISTRY_VALUE, 0, winreg.REG_SZ, raw.decode("ascii"))
        except OSError:
            pass

    def _save_state(self) -> None:
        self._state["updated_at"] = int(time.time())
        raw = self._encode_state(self._state)
        self._write_state_file(self._primary_state_path, raw)
        self._write_state_file(self._secondary_state_path, raw)
        if self._tertiary_state_path is not None:
            self._write_state_file(self._tertiary_state_path, raw)
        self._write_state_registry(raw)

    def _load_state(self) -> dict:
        sources: list[bytes] = []
        primary_raw = self._read_state_file(self._primary_state_path)
        secondary_raw = self._read_state_file(self._secondary_state_path)
        tertiary_raw = None if self._tertiary_state_path is None else self._read_state_file(self._tertiary_state_path)
        reg_raw = self._read_state_registry()

        for raw in (primary_raw, secondary_raw, tertiary_raw, reg_raw):
            if raw is not None:
                sources.append(raw)

        decoded_states: list[dict] = []
        for raw in sources:
            try:
                decoded_states.append(self._decode_state(raw))
            except (ValueError, json.JSONDecodeError, binascii.Error):
                continue

        if decoded_states:
            state = max(decoded_states, key=lambda s: int(s.get("updated_at", 0)))
        elif sources:
            state = self._default_state()
            state["blocked"] = True
            state["blocked_reason"] = "integrity_error"
        else:
            state = self._default_state()

        if state.get("machine") != self._machine_fingerprint:
            state["blocked"] = True
            state["blocked_reason"] = "machine_mismatch"

        state.setdefault("first_success_ts", None)
        state.setdefault("used_seconds", 0)
        state.setdefault("failed_attempts", 0)
        state.setdefault("blocked", False)
        state.setdefault("blocked_reason", "")
        self._state = state
        self._save_state()
        return state

    def _set_blocked(self, reason: str) -> None:
        if self._state.get("blocked"):
            return
        self._state["blocked"] = True
        self._state["blocked_reason"] = reason
        self._save_state()

    def is_blocked(self) -> bool:
        if self._state.get("blocked"):
            return True

        if int(self._state.get("failed_attempts", 0)) >= self._max_login_attempts:
            self._set_blocked("too_many_attempts")
            return True

        if self.remaining_seconds() <= 0:
            self._set_blocked("trial_expired")
            return True
        return False

    def remaining_seconds(self) -> int:
        used = int(self._state.get("used_seconds", 0))
        return max(self._trial_duration_seconds - used, 0)

    def attempts_left(self) -> int:
        return max(self._max_login_attempts - int(self._state.get("failed_attempts", 0)), 0)

    def trial_minutes(self) -> int:
        return self._trial_duration_seconds // 60

    def verify_password(self, candidate: str) -> bool:
        candidate_hash = hashlib.pbkdf2_hmac(
            "sha256", candidate.encode("utf-8"), self._password_salt, self._pbkdf2_iterations
        )
        expected_hash = hashlib.pbkdf2_hmac(
            "sha256", self._password.encode("utf-8"), self._password_salt, self._pbkdf2_iterations
        ).hex()
        return hmac.compare_digest(candidate_hash.hex(), expected_hash)

    def register_failed_attempt(self) -> None:
        self._state["failed_attempts"] = int(self._state.get("failed_attempts", 0)) + 1
        if int(self._state["failed_attempts"]) >= self._max_login_attempts:
            self._state["blocked"] = True
            self._state["blocked_reason"] = "too_many_attempts"
        self._save_state()

    def register_success(self) -> None:
        if self._state.get("first_success_ts") is None:
            self._state["first_success_ts"] = int(time.time())
        self._state["failed_attempts"] = 0
        self._save_state()

    def start_usage_session(self) -> None:
        if self._session_last_tick is None:
            self._session_last_tick = time.perf_counter()

    def consume_usage_time(self) -> None:
        if self._session_last_tick is None:
            return
        now = time.perf_counter()
        elapsed = now - self._session_last_tick
        whole_seconds = int(elapsed)
        if whole_seconds <= 0:
            return
        self._state["used_seconds"] = int(self._state.get("used_seconds", 0)) + whole_seconds
        self._session_last_tick += whole_seconds
        self._save_state()

    def end_usage_session(self) -> None:
        self.consume_usage_time()
        self._session_last_tick = None

    def force_expired_block(self) -> None:
        self._state["blocked"] = True
        self._state["blocked_reason"] = "trial_expired"
        self._save_state()

    def blocked_message(self) -> str:
        reason = self._state.get("blocked_reason") or "manual"
        minutes = self.trial_minutes()
        messages = {
            "trial_expired": f"La prueba de {minutes} minutos ha finalizado y esta version quedo bloqueada.",
            "too_many_attempts": "Se supero el limite de intentos fallidos. La aplicacion quedo bloqueada.",
            "integrity_error": "Se detecto manipulacion o corrupcion de la licencia de prueba.",
            "machine_mismatch": "Esta licencia de prueba no pertenece a este equipo.",
            "manual": "Aplicacion bloqueada.",
        }
        return messages.get(reason, messages["manual"])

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
    return ft.Text(text, size=14, weight=ft.FontWeight.BOLD, color=TEXT_MAIN)

def _section_hint(text: str) -> ft.Text:
    return ft.Text(text, size=12, color=TEXT_SUB)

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
        bgcolor="#F7FAFF",
        border=ft.Border.all(1, "#D8E8FA"),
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

    def save_file(self, callback: Callable, file_name: str = "output.pdf") -> None:
        async def _task():
            path = await self._save_picker.save_file(file_name=file_name, allowed_extensions=["pdf"])
            callback(Picker._DirResult(path))
        self.page.run_task(_task)

# ---------------------------------------------------------------------------
# SnackBar helper
# ---------------------------------------------------------------------------

def _snack(page: ft.Page, msg: str, color: str = SUCCESS) -> None:
    page.show_dialog(ft.SnackBar(
        content=ft.Text(msg, color="#FFFFFF"),
        bgcolor=color,
        duration=3000,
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
            self._add_suffix_row(initial=s)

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

    def _add_suffix_row(self, _=None, initial: str = ""):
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
    "unknown": ("#616161", "#F5F5F5"),
}

class ManualTab:
    def __init__(self, page: ft.Page, picker: Picker, log_fn: Callable,
                 on_change: Callable[[], None] | None = None):
        self.page = page
        self.picker = picker
        self.log = log_fn
        self.on_change = on_change
        self.items: list[dict] = []   # {path, kind, group, order, sheets, controls}
        self._group_counter = 1
        self._next_item_id = 1
        self._excel_sheet_cache: dict[str, list[str]] = {}
        self._preview_image_cache: dict[str, str] = {}
        self._hover_hide_seq = 0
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

    def _build(self):
        self._hover_preview_title = ft.Text(
            "Previsualizacion",
            size=12,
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
                    bgcolor="#FAFAFA",
                    border=ft.Border.all(1, "#E0E0E0"),
                    border_radius=8,
                    padding=6,
                    alignment=ft.Alignment(0, 0),
                ),
            ], spacing=8, tight=True),
            width=290,
            bgcolor="#FFFFFF",
            border=ft.Border.all(1, "#DDE3EA"),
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

        # ── Toolbar ──────────────────────────────────────────────────────
        toolbar = ft.Container(
            content=ft.Row([
                _primary_btn("Agregar archivos", self._on_add_files,
                             icon=ft.Icons.ADD_CIRCLE),
                _outline_btn("Agregar carpeta", self._on_add_folder,
                             icon=ft.Icons.FOLDER_OPEN),
                ft.Container(width=1, height=28,
                             bgcolor=CARD_BORDER, margin=ft.Margin(0, 0, 0, 0)),
                ft.Text("Orden rápido:", size=12, color=TEXT_SUB),
                ft.IconButton(ft.Icons.PICTURE_AS_PDF, icon_color=DANGER,
                              tooltip="PDF primero", icon_size=20,
                              on_click=lambda _: self._sort_kind_first("pdf")),
                ft.IconButton(ft.Icons.TABLE_CHART, icon_color=SUCCESS,
                              tooltip="Excel primero", icon_size=20,
                              on_click=lambda _: self._sort_kind_first("excel")),
                ft.IconButton(ft.Icons.ARTICLE, icon_color=PRIMARY,
                              tooltip="Word primero", icon_size=20,
                              on_click=lambda _: self._sort_kind_first("word")),
                ft.Container(expand=True),
                _outline_btn("Limpiar", self._on_clear,
                             icon=ft.Icons.DELETE_SWEEP, color=DANGER),
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor="#F0F4FF",
            border=ft.Border(bottom=ft.BorderSide(width=1, color=CARD_BORDER)),
            padding=ft.Padding.symmetric(horizontal=16, vertical=8),
        )

        # ── Column headers ───────────────────────────────────────────────
        self._list_header = ft.Container(
            content=ft.Row([
                ft.Text("Grupo", width=120, size=11, color=TEXT_SUB,
                        weight=ft.FontWeight.W_600),
                ft.Text("#", width=46, size=11, color=TEXT_SUB,
                        weight=ft.FontWeight.W_600),
                ft.Text("Tipo", width=60, size=11, color=TEXT_SUB,
                        weight=ft.FontWeight.W_600),
                ft.Text("Archivo", expand=True, size=11, color=TEXT_SUB,
                        weight=ft.FontWeight.W_600),
                ft.Text("Hoja(s)", width=195, size=11, color=TEXT_SUB,
                        weight=ft.FontWeight.W_600),
                ft.Text("Acciones", width=124, size=11, color=TEXT_SUB,
                    weight=ft.FontWeight.W_600),
            ], spacing=8),
            bgcolor="#F5F7FA",
            border=ft.Border(bottom=ft.BorderSide(width=1, color=CARD_BORDER)),
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            visible=False,
        )

        # ── Empty state ──────────────────────────────────────────────────
        self._empty_hint = ft.Container(
            content=ft.Column([
                ft.Icon(ft.Icons.UPLOAD_FILE_OUTLINED, size=56, color="#C5CAE9"),
                ft.Text("Arrastra archivos aquí o usa los botones de arriba",
                        size=14, color="#9E9E9E",
                        weight=ft.FontWeight.W_500),
                ft.Text("PDF · Word · Excel — en cualquier combinación",
                        size=12, color="#BDBDBD"),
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

        # hint tip at the very bottom of the list area
        self._tip = ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.INFO_OUTLINE, size=14, color=ACCENT),
                ft.Text(
                    "Mismo Grupo = mismo PDF final. Usa ↑↓ para cambiar el orden dentro del grupo.",
                    size=11, color=TEXT_SUB,
                ),
            ], spacing=6),
            bgcolor="#EFF6FF",
            border=ft.Border(top=ft.BorderSide(width=1, color="#BBDEFB")),
            padding=ft.Padding.symmetric(horizontal=16, vertical=6),
            visible=False,
        )

        self.view = ft.Column([
            toolbar,
            self._list_header,
            ft.Stack(
                [self._empty_hint, self._list_body],
                expand=True,
            ),
            self._tip,
        ], spacing=0, expand=True)

    # --- helpers -------------------------------------------------------------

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

        for it in sorted_items:
            self._rows_col.controls.append(self._build_row(it))

        self._notify_changed()
        self.page.update()

    def _build_row(self, it: dict) -> ft.Control:
        item_key = self._item_key(it)
        path  = it["path"]
        kind  = it["kind"]
        group = it["group"]
        order = it["order"]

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
            value=str(order), dense=True, width=40,
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.CENTER,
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
                width=188,
            )
        else:
            sheet_cell = ft.Container(
                content=ft.Text("—", color="#BDBDBD", size=12), width=188,
            )

        # ── Actions ──────────────────────────────────────────────────────
        preview_btn = ft.IconButton(
            ft.Icons.VISIBILITY_OUTLINED,
            icon_color=SECONDARY if kind == "pdf" else "#CFD8DC",
            tooltip="Previsualizar (hover)" if kind == "pdf" else "Solo aplica para PDF",
            icon_size=18,
            disabled=kind != "pdf",
            on_hover=lambda e, k=item_key: self._on_preview_hover(e, k),
        )

        split_btn = ft.IconButton(
            ft.Icons.CALL_SPLIT,
            icon_color=PRIMARY if kind == "pdf" else "#CFD8DC",
            tooltip="Separar todas las hojas" if kind == "pdf" else "Solo aplica para PDF",
            icon_size=18,
            disabled=kind != "pdf",
            on_click=lambda _, k=item_key: self._on_split_pdf(k),
        )

        del_btn = ft.IconButton(
            ft.Icons.DELETE_OUTLINE, icon_color="#BDBDBD",
            tooltip="Quitar", icon_size=18,
            on_click=lambda _, k=item_key: self._remove_item(k),
        )

        action_cell = ft.Container(
            content=ft.Row([preview_btn, split_btn, del_btn], spacing=2, tight=True),
            width=124,
        )

        row = ft.Container(
            content=ft.Row([
                grp_cell,
                ord_field,
                badge,
                ft.Text(fname, expand=True, size=13,
                        overflow=ft.TextOverflow.ELLIPSIS, tooltip=path,
                        color=TEXT_MAIN),
                sheet_cell,
                action_cell,
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor=CARD_BG,
            border=ft.Border(bottom=ft.BorderSide(width=1, color="#F0F0F0")),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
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
        self._normalize_orders()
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
        self._refresh_display()

    def _sort_kind_first(self, kind_first: str):
        groups: dict[int, list[dict]] = {}
        for it in self.items:
            groups.setdefault(it["group"], []).append(it)
        for grp_items in groups.values():
            grp_items.sort(key=lambda x: (0 if x["kind"] == kind_first else 1, x["order"]))
            for i, it in enumerate(grp_items, 1):
                it["order"] = i
        self._refresh_display()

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

    def _on_split_pdf(self, item_key: str):
        it = self._find_item_by_key(item_key)
        if it is None:
            return
        if it.get("kind") != "pdf":
            _snack(self.page, "La separación solo aplica a archivos PDF.", color=WARNING)
            return

        original_path = os.path.abspath(it["path"])
        if not os.path.isfile(original_path):
            _snack(self.page, "No se encontró el PDF en disco.", color=DANGER)
            return

        def _after_confirm():
            self._ask_group(lambda grp: self._split_pdf_to_group(item_key, grp))

        _confirm(
            self.page,
            "Separar PDF en hojas",
            "Se separará el PDF en una lista de archivos, uno por hoja. "
            "El PDF original se quitará de la lista actual. ¿Seguro que deseas continuar?",
            on_yes=_after_confirm,
        )

    def _split_pdf_to_group(self, item_key: str, group: int):
        it = self._find_item_by_key(item_key)
        if it is None:
            return

        source_path = os.path.abspath(it["path"])
        source_name = os.path.basename(source_path)

        try:
            try:
                from pypdf import PdfReader, PdfWriter
            except ImportError:
                from PyPDF2 import PdfReader, PdfWriter

            reader = PdfReader(source_path)
            pages = len(reader.pages)
            if pages == 0:
                _snack(self.page, "El PDF no contiene hojas para separar.", color=WARNING)
                return

            base_name = _safe_filename(Path(source_path).stem)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            split_dir = Path(tempfile.gettempdir()) / "unificador_pdf_split" / f"{base_name}_{stamp}"
            split_dir.mkdir(parents=True, exist_ok=True)

            new_paths: list[str] = []
            for i, page in enumerate(reader.pages, start=1):
                writer = PdfWriter()
                writer.add_page(page)
                out_path = split_dir / f"{base_name}_hoja_{i:03d}.pdf"
                with out_path.open("wb") as fh:
                    writer.write(fh)
                new_paths.append(str(out_path))

            # Replace original row by new split files in selected group.
            self.items = [x for x in self.items if self._item_key(x) != item_key]
            max_order = max((x["order"] for x in self.items if x["group"] == group), default=0)
            for idx, p in enumerate(new_paths, start=1):
                self.items.append({
                    "id": self._new_item_id(),
                    "path": p,
                    "kind": "pdf",
                    "group": group,
                    "order": max_order + idx,
                    "sheets": ["portada"],
                })

            self._normalize_orders()
            self._refresh_display()
            _snack(self.page, f"PDF separado en {len(new_paths)} hoja(s).")
            self.log(f"✅ '{source_name}' separado en {len(new_paths)} hoja(s).")

        except Exception as exc:
            _snack(self.page, f"No se pudo separar el PDF: {exc}", color=DANGER)
            self.log(f"❌ Error al separar '{source_name}': {exc}")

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
            self.items.append({
                "id": self._new_item_id(),
                "path": ap, "kind": kind, "group": group,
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
            allowed_extensions=["pdf", "doc", "docx", "xls", "xlsx", "xlsm"],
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
        supported = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".xlsm"}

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
    def __init__(self, page: ft.Page):
        self.page = page
        self._lines: list[str] = []
        self._expanded = False
        self._text = ft.Text("", size=11, font_family="monospace",
                             selectable=True, color="#37474F")
        self._body = ft.Container(
            content=ft.Column([self._text], scroll=ft.ScrollMode.AUTO),
            bgcolor="#F8F9FA",
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            height=140,
            visible=False,   # starts collapsed
        )
        self._toggle_icon = ft.Icon(ft.Icons.EXPAND_MORE, size=18, color=TEXT_SUB)
        self._count_label = ft.Text("0 entradas", size=11, color=TEXT_SUB)

        toggle_row = ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.TERMINAL_OUTLINED, size=15, color=TEXT_SUB),
                ft.Text("Registro de actividad", size=12,
                        weight=ft.FontWeight.W_500, color=TEXT_SUB),
                self._count_label,
                ft.Container(expand=True),
                ft.IconButton(ft.Icons.DELETE_SWEEP, icon_color="#BDBDBD",
                              tooltip="Limpiar", icon_size=16,
                              on_click=self._clear),
                self._toggle_icon,
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor="#F5F5F5",
            border=ft.Border(top=ft.BorderSide(width=1, color=CARD_BORDER)),
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            on_click=self._toggle,
        )

        self.view = ft.Column([toggle_row, self._body], spacing=0)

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

    def _clear(self, _):
        self._lines.clear()
        self._text.value = ""
        self._count_label.value = "0 entradas"
        try:
            self.page.update()
        except Exception:
            pass


# ===========================================================================
#  MAIN APP
# ===========================================================================

class UnificadorApp:
    def __init__(self, page: ft.Page, trial_guard: TrialAccessGuard | None = None):
        self.page = page
        self._trial_guard = trial_guard
        if self._trial_guard is not None:
            self._trial_guard.start_usage_session()
        self._log_queue: queue.Queue = queue.Queue()
        self._running = False
        self._polling_active = True
        self._poll_timer: threading.Timer | None = None
        self._setup_page()
        self._build_ui()
        self.page.on_disconnect = self._on_page_disconnect
        self._poll_log()

    # --- page config ---------------------------------------------------------

    def _setup_page(self):
        p = self.page
        p.title = "Unificador de PDFs"
        p.theme_mode = ft.ThemeMode.LIGHT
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

    # --- build ---------------------------------------------------------------

    def _build_ui(self):
        self.picker    = Picker(self.page)
        self._manual   = ManualTab(self.page, self.picker, self._qlog, self._sync_ui_state)
        self._log_panel = LogPanel(self.page)
        self._trial_timer_text = ft.Text(
            "",
            size=12,
            color="#FFF59D",
            weight=ft.FontWeight.BOLD,
            visible=self._trial_guard is not None,
        )
        self._trial_timer_icon = ft.Icon(
            ft.Icons.TIMER_OUTLINED,
            size=16,
            color="#FFF59D",
            visible=self._trial_guard is not None,
        )

        # ── Progress & status ─────────────────────────────────────────────
        self._progress = ft.ProgressBar(
            value=0, color=PRIMARY, bgcolor="#E3F2FD",
            height=3, border_radius=0, visible=False,
        )
        self._progress_ring = ft.ProgressRing(
            width=18, height=18, stroke_width=2,
            color=PRIMARY, visible=False,
        )
        self._status_text = ft.Text("Listo.", size=12, color=TEXT_SUB)

        # ── CTA button ───────────────────────────────────────────────────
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

        # ── Top app bar ──────────────────────────────────────────────────
        appbar = ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.PICTURE_AS_PDF, color="#FFFFFF", size=24),
                ft.Text("Unificador de PDFs", size=16,
                        weight=ft.FontWeight.BOLD, color="#FFFFFF"),
                ft.Container(expand=True),
                self._trial_timer_icon,
                self._trial_timer_text,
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

        # ── Main layout: appbar + list (expand) + thin log strip ─────────
        self.page.add(
            ft.Column([
                appbar,
                self._progress,
                ft.Container(
                    content=self._manual.view,
                    expand=True,
                ),
                self._log_panel.view,
            ], spacing=0, expand=True)
        )

        self._log_panel.append("Listo. Agrega archivos y presiona 'Guardar y unir'.")
        self._start_trial_countdown()

    def _start_trial_countdown(self):
        if not self._trial_guard:
            return

        async def _task():
            while self._polling_active:
                self._trial_guard.consume_usage_time()
                if self._trial_guard.is_blocked() or self._trial_guard.remaining_seconds() <= 0:
                    self._trial_guard.end_usage_session()
                    self._trial_guard.force_expired_block()
                    self._show_blocked_screen(self._trial_guard.blocked_message())
                    return

                remaining = self._trial_guard.remaining_seconds()
                minutes, seconds = divmod(remaining, 60)
                self._trial_timer_text.value = f"Prueba: {minutes:02d}:{seconds:02d}"
                try:
                    self.page.update()
                except Exception:
                    return
                await asyncio.sleep(1)

        self.page.run_task(_task)

    def _show_blocked_screen(self, message: str):
        self._polling_active = False
        if self._trial_guard is not None:
            self._trial_guard.end_usage_session()
        if self._poll_timer is not None:
            try:
                self._poll_timer.cancel()
            except Exception:
                pass
        self.page.clean()
        self.page.add(_build_blocked_content(message))
        try:
            self.page.update()
        except Exception:
            pass

    def _sync_ui_state(self):
        # update status text with file count
        n = len(self._manual.items)
        g = len({it["group"] for it in self._manual.items})
        if n == 0:
            self._status_text.value = "Sin archivos"
            self._status_text.color = TEXT_SUB
        else:
            self._status_text.value = f"{n} archivo{'s' if n != 1 else ''}  ·  {g} grupo{'s' if g != 1 else ''}"
            self._status_text.color = "#FFFFFF"
        if hasattr(self.page, "controls") and self.page.controls:
            try:
                self.page.update()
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
        if self._trial_guard is not None:
            self._trial_guard.end_usage_session()

    # --- merge ---------------------------------------------------------------

    def _on_start(self, _):
        if self._running:
            return
        if not self._manual.items:
            _snack(self.page, "Agrega archivos para unir.", color=DANGER)
            return
        self.picker.save_file(self._after_choose_save, "unificado.pdf")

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

        try:
            if mode == "Ingresos":
                folders = list(self._ingresos.folder_list)
                for folder in folders:
                    base = os.path.basename(folder.rstrip("\\/"))
                    out_dir = folder if self._ingresos.use_same_dir else self._ingresos.output_dir
                    result = merge_for_main_folder(folder, out_dir, self._qlog, overwrite=True)
                    if result:
                        ok += 1; last_output = result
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

            elif mode == "Manual":
                from Src.Model.manual_merge import ManualMergeItem, detect_kind, run_manual_merge

                if not manual_out:
                    self._qlog("❌ Sin archivo de salida."); return

                base_out = Path(manual_out).resolve()
                out_dir = base_out.parent
                base_stem = base_out.stem

                # Build groups
                groups: dict[int, list[ManualMergeItem]] = {}
                for it in sorted(self._manual.items, key=lambda x: (x["group"], x["order"])):
                    g = it["group"]
                    p = Path(it["path"])
                    kind = detect_kind(p)
                    sheets = it.get("sheets") or ["portada"]
                    groups.setdefault(g, []).append(
                        ManualMergeItem(path=p, kind=kind, sheet_names=sheets)
                    )

                group_ids = sorted(groups)
                total_errors = 0
                for g in group_ids:
                    if len(group_ids) == 1:
                        out_path = base_out
                    else:
                        out_path = out_dir / f"{base_stem}_{g}.pdf"
                    temp_dir = out_dir / f"_tmp_manual_{g}"
                    output, errors = run_manual_merge(
                        groups[g], "portada", out_path, temp_dir, self._qlog
                    )
                    if output:
                        ok += 1; last_output = str(output)
                    total_errors += int(errors or 0)
                fail = total_errors

        except Exception as exc:
            self._qlog(f"❌ Error inesperado: {exc}")
            fail += 1

        self._qlog(f"\nResumen: {ok} OK, {fail} con errores.")

        if last_output:
            try:
                p = os.path.abspath(last_output)
                if os.path.isfile(p):
                    subprocess.Popen(["explorer", "/select,", p])
                else:
                    subprocess.Popen(["explorer", p])
            except Exception:
                pass

        # Restore UI in Flet's main thread
        def _finish():
            self._running = False
            self._start_btn.disabled = False
            self._progress.value = 1
            self._progress_ring.visible = False
            self._status_text.value = (
                f"✅ {ok} OK" if fail == 0 else f"⚠ {ok} OK · {fail} errores"
            )
            self._status_text.color = "#FFFFFF"
            self.page.update()

        # Schedule on main thread via run_task or direct call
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
        if self._trial_guard is not None:
            self._trial_guard.end_usage_session()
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

def _build_blocked_content(message: str) -> ft.Control:
    return ft.Container(
        content=ft.Column([
            ft.Icon(ft.Icons.LOCK_OUTLINE, size=54, color=DANGER),
            ft.Text("Aplicacion bloqueada", size=22,
                    weight=ft.FontWeight.BOLD, color=TEXT_MAIN),
            ft.Text(message, size=13, color=TEXT_SUB, text_align=ft.TextAlign.CENTER),
            ft.Text("Contacta al administrador para una version habilitada.",
                    size=12, color=TEXT_SUB, text_align=ft.TextAlign.CENTER),
        ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=10),
        alignment=ft.Alignment(0, 0),
        expand=True,
        padding=24,
    )


def _show_blocked_page(page: ft.Page, guard: TrialAccessGuard) -> None:
    page.title = "Unificador de PDFs - Bloqueado"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 0
    page.bgcolor = SURFACE
    page.clean()
    page.add(_build_blocked_content(guard.blocked_message()))
    page.update()


def _show_login_page(page: ft.Page, guard: TrialAccessGuard) -> None:
    page.title = "Unificador de PDFs - Acceso"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 0
    page.bgcolor = SURFACE

    attempts_text = ft.Text(
        f"Intentos restantes: {guard.attempts_left()}",
        size=12,
        color=TEXT_SUB,
    )
    feedback_text = ft.Text("", size=12, color=DANGER)
    password_field = ft.TextField(
        label="Contrasena de acceso",
        password=True,
        can_reveal_password=True,
        autofocus=True,
        width=320,
    )

    def _login(_):
        if guard.is_blocked():
            _show_blocked_page(page, guard)
            return

        if guard.verify_password(password_field.value or ""):
            guard.register_success()
            if guard.is_blocked():
                _show_blocked_page(page, guard)
                return
            page.clean()
            UnificadorApp(page, trial_guard=guard)
            return

        guard.register_failed_attempt()
        if guard.is_blocked():
            _show_blocked_page(page, guard)
            return

        password_field.value = ""
        feedback_text.value = "Contrasena incorrecta."
        attempts_text.value = f"Intentos restantes: {guard.attempts_left()}"
        page.update()

    password_field.on_submit = _login

    card = ft.Container(
        content=ft.Column([
            ft.Icon(ft.Icons.ADMIN_PANEL_SETTINGS_OUTLINED, size=48, color=PRIMARY),
            ft.Text("Version de prueba protegida", size=20,
                    weight=ft.FontWeight.BOLD, color=TEXT_MAIN),
            ft.Text(
                f"Ingresa la contrasena para iniciar. Esta version dura {guard.trial_minutes()} minutos desde el primer acceso valido.",
                size=12,
                color=TEXT_SUB,
                text_align=ft.TextAlign.CENTER,
                width=360,
            ),
            password_field,
            attempts_text,
            feedback_text,
            ft.Button(
                content="Ingresar",
                icon=ft.Icons.LOCK_OPEN,
                on_click=_login,
                bgcolor=PRIMARY,
                color="#FFFFFF",
                style=ft.ButtonStyle(
                    animation_duration=200,
                    shape=ft.RoundedRectangleBorder(radius=8),
                ),
            ),
        ], spacing=10, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        bgcolor=CARD_BG,
        border=ft.Border.all(1, CARD_BORDER),
        border_radius=14,
        padding=24,
    )

    page.clean()
    page.add(
        ft.Container(
            content=card,
            alignment=ft.Alignment(0, 0),
            expand=True,
            padding=22,
        )
    )
    page.update()


def main(page: ft.Page):
    guard = TrialAccessGuard()
    if guard.is_blocked():
        _show_blocked_page(page, guard)
        return
    _show_login_page(page, guard)


def run_app():
    ft.run(main, view=ft.AppView.FLET_APP)


if __name__ == "__main__":
    run_app()
