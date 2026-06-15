"""Pantalla de bienvenida al primer arranque."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

import flet as ft

from Src.config.app_version import APP_VERSION, PRODUCT_NAME
from Src.Model.app_config import AppSettings, save_settings
from Src.view.ui_theme import (
    FS_BODY,
    FS_SMALL,
    PRIMARY,
    WARNING,
    get_palette,
    scaled,
)


class WelcomeScreen:
    def __init__(self, page: ft.Page, settings: AppSettings, on_continue: Callable[[], None]):
        self.page = page
        self.settings = settings
        self.on_continue = on_continue
        self._skip = ft.Checkbox(label="No volver a mostrar", value=False)

    def show(self) -> None:
        p = get_palette()
        root = Path(__file__).resolve().parents[2]
        license_doc = root / "ACTIVAR_LICENCIA.md"

        def _open_license(_):
            if license_doc.is_file():
                os.startfile(str(license_doc))
            else:
                page = self.page
                page.show_dialog(ft.SnackBar(
                    ft.Text("No se encontró ACTIVAR_LICENCIA.md en el proyecto."),
                    bgcolor=WARNING,
                ))

        def _start(_):
            if self._skip.value:
                self.settings.skip_welcome = True
                save_settings(self.settings)
            try:
                self.page.controls.clear()
                self.page.overlay.clear()
            except Exception:
                pass
            self.on_continue()

        self.page.controls.clear()
        self.page.bgcolor = p.surface
        self.page.add(
            ft.Container(
                content=ft.Column([
                    ft.Icon(ft.Icons.PICTURE_AS_PDF, size=56, color=PRIMARY),
                    ft.Text(
                        PRODUCT_NAME,
                        size=scaled(24),
                        weight=ft.FontWeight.BOLD,
                        color=p.text_main,
                    ),
                    ft.Text(f"Versión {APP_VERSION}", size=scaled(FS_SMALL), color=p.text_sub),
                    ft.Container(height=8),
                    ft.Text(
                        "Une PDF, Word, Excel y XML. Modos Ingresos y Anexos. "
                        "Divide PDFs, convierte a Excel o Word, OCR en escaneados, "
                        "comprime, protege con contraseña, marcas de agua y más.",
                        size=scaled(FS_BODY),
                        color=p.text_sub,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Container(
                        content=ft.Column([
                            ft.Text("Primeros pasos", weight=ft.FontWeight.BOLD, size=scaled(FS_BODY)),
                            ft.Text("1. Agrega archivos con los botones superiores", size=scaled(FS_SMALL), color=p.text_sub),
                            ft.Text("2. Mismo Grupo = mismo PDF final", size=scaled(FS_SMALL), color=p.text_sub),
                            ft.Text("3. Herramientas PDF: menú llave en cada fila PDF", size=scaled(FS_SMALL), color=p.text_sub),
                        ], spacing=4),
                        bgcolor=p.metric_bg,
                        border=ft.Border.all(1, p.metric_border),
                        border_radius=12,
                        padding=16,
                        width=520,
                    ),
                    ft.TextButton(
                        content="Cómo activar licencia",
                        icon=ft.Icons.HELP_OUTLINE,
                        on_click=_open_license,
                    ),
                    self._skip,
                    ft.Button(
                        content="Comenzar",
                        icon=ft.Icons.ARROW_FORWARD,
                        bgcolor=PRIMARY,
                        color="#FFFFFF",
                        on_click=_start,
                    ),
                ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=12),
                alignment=ft.Alignment(0, 0),
                expand=True,
                padding=32,
            )
        )
        self.page.update()
