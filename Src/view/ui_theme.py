"""Paleta visual y escala de fuente para tema claro/oscuro."""
from __future__ import annotations

from dataclasses import dataclass

# Tamaños base (se multiplican por font_scale)
FS_TITLE = 16
FS_BODY = 13
FS_SMALL = 11
FS_MICRO = 10

# Acentos de marca (no cambian con tema)
PRIMARY = "#1565C0"
SECONDARY = "#283593"
ACCENT = "#42A5F5"
SUCCESS = "#2E7D32"
WARNING = "#E65100"
DANGER = "#C62828"
ICON_COLOR = "#1565C0"

GROUP_COLORS = [
    "#1976D2", "#C62828", "#2E7D32", "#F57F17", "#6A1B9A",
    "#00695C", "#AD1457", "#4527A0",
]


@dataclass(frozen=True, slots=True)
class UiPalette:
    surface: str
    card_bg: str
    card_border: str
    text_main: str
    text_sub: str
    text_muted: str
    toolbar_bg: str
    list_header_bg: str
    row_border: str
    log_bg: str
    log_bar_bg: str
    print_bar_bg: str
    tip_bg: str
    tip_border: str
    empty_icon: str
    empty_text: str
    empty_sub: str
    input_bg: str
    metric_bg: str
    metric_border: str
    hover_preview_bg: str
    disabled_icon: str


PALETTE_LIGHT = UiPalette(
    surface="#FAFAFA",
    card_bg="#FFFFFF",
    card_border="#E0E0E0",
    text_main="#212121",
    text_sub="#616161",
    text_muted="#9E9E9E",
    toolbar_bg="#F0F4FF",
    list_header_bg="#F5F7FA",
    row_border="#F0F0F0",
    log_bg="#F8F9FA",
    log_bar_bg="#F5F5F5",
    print_bar_bg="#F8FBFF",
    tip_bg="#EFF6FF",
    tip_border="#BBDEFB",
    empty_icon="#C5CAE9",
    empty_text="#9E9E9E",
    empty_sub="#BDBDBD",
    input_bg="#FFFFFF",
    metric_bg="#F7FAFF",
    metric_border="#D8E8FA",
    hover_preview_bg="#FAFAFA",
    disabled_icon="#CFD8DC",
)

PALETTE_DARK = UiPalette(
    surface="#121212",
    card_bg="#1E1E1E",
    card_border="#333333",
    text_main="#E8E8E8",
    text_sub="#B0B0B0",
    text_muted="#757575",
    toolbar_bg="#1A2332",
    list_header_bg="#252525",
    row_border="#2C2C2C",
    log_bg="#1A1A1A",
    log_bar_bg="#1E1E1E",
    print_bar_bg="#1A2332",
    tip_bg="#1A2744",
    tip_border="#2A4A7A",
    empty_icon="#455A64",
    empty_text="#9E9E9E",
    empty_sub="#757575",
    input_bg="#2A2A2A",
    metric_bg="#1E2A3A",
    metric_border="#334155",
    hover_preview_bg="#2A2A2A",
    disabled_icon="#555555",
)

_theme_mode = "light"
_font_scale = 1.0
_active_palette = PALETTE_LIGHT


def get_palette() -> UiPalette:
    return _active_palette


def get_theme_mode() -> str:
    return _theme_mode


def get_font_scale() -> float:
    return _font_scale


def scaled(n: int | float) -> int:
    return max(8, int(round(float(n) * _font_scale)))


def set_theme_mode(mode: str) -> UiPalette:
    global _theme_mode, _active_palette
    _theme_mode = "dark" if mode == "dark" else "light"
    _active_palette = PALETTE_DARK if _theme_mode == "dark" else PALETTE_LIGHT
    return _active_palette


def set_font_scale(scale: float) -> None:
    global _font_scale
    _font_scale = max(0.85, min(1.25, float(scale)))


def init_from_settings(theme_mode: str, font_scale: float) -> UiPalette:
    set_font_scale(font_scale)
    return set_theme_mode(theme_mode)

