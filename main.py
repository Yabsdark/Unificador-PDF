from __future__ import annotations

import sys
from pathlib import Path


def _ensure_src_on_path() -> None:
    root = Path(__file__).resolve().parent
    src = root / "Src"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))


def _venv_python(root: Path) -> Path | None:
    candidate = root / ".venv" / "Scripts" / "python.exe"
    return candidate if candidate.is_file() else None


def _print_run_help(missing: str) -> None:
    root = Path(__file__).resolve().parent
    venv_py = _venv_python(root)
    print(f"Error: falta el módulo '{missing}'.", file=sys.stderr)
    print(file=sys.stderr)
    if venv_py:
        print("Usa el entorno virtual del proyecto:", file=sys.stderr)
        print(f'  "{venv_py}" "{root / "main.py"}"', file=sys.stderr)
        print("O ejecuta:", file=sys.stderr)
        print(f'  powershell -ExecutionPolicy Bypass -File "{root / "run.ps1"}"', file=sys.stderr)
    else:
        print("Crea el entorno e instala dependencias:", file=sys.stderr)
        print(f"  cd \"{root}\"", file=sys.stderr)
        print("  python -m venv .venv", file=sys.stderr)
        print("  .\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt", file=sys.stderr)


def main() -> None:
    _ensure_src_on_path()
    try:
        from Src.view.app_flet import run_app
    except ModuleNotFoundError as exc:
        _print_run_help(exc.name or "desconocido")
        raise SystemExit(1) from exc

    run_app()


# Entry point for PyInstaller

if __name__ == "__main__":
    main()


#entonces como se puede mejorar el iq es algo moldeable