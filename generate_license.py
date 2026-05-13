from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives import serialization

from Src.Model.license_guard import (
    build_license_token,
    build_trial_payload,
    canonicalize_license_payload,
    get_machine_request_code,
    normalize_machine_code,
)


ROOT = Path(__file__).resolve().parent
DEFAULT_PRIVATE_KEY = ROOT / ".secrets" / "license_ed25519_private.pem"


def _load_private_key(path: Path):
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


def _resolve_expiration(raw_date: str | None, days: int | None) -> datetime:
    if raw_date:
        return datetime.fromisoformat(raw_date).replace(tzinfo=UTC)
    if days is None:
        days = 30
    return datetime.now(UTC) + timedelta(days=days)


def main() -> None:
    parser = argparse.ArgumentParser(description="Genera una licencia local firmada para UnificadorPDF.")
    parser.add_argument("--licensee", required=True, help="Nombre del cliente o empresa.")
    parser.add_argument("--expires", help="Fecha de expiracion en formato YYYY-MM-DD.")
    parser.add_argument("--days", type=int, help="Dias de vigencia a partir de hoy.")
    parser.add_argument(
        "--machine",
        default="ANY",
        help="ID del equipo mostrado por la app. Usa CURRENT para este equipo o ANY para licencia abierta.",
    )
    parser.add_argument("--out", help="Archivo donde se escribira la licencia.")
    parser.add_argument("--private-key", default=str(DEFAULT_PRIVATE_KEY), help="Ruta del PEM privado.")
    args = parser.parse_args()

    expires_at = _resolve_expiration(args.expires, args.days)
    machine = args.machine.strip()
    if machine.upper() == "CURRENT":
        machine = get_machine_request_code()
    else:
        machine = normalize_machine_code(machine)

    payload = build_trial_payload(
        licensee=args.licensee,
        expires_on=expires_at.date(),
        machine=machine or "ANY",
    )
    payload["issued_at"] = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    private_key = _load_private_key(Path(args.private_key))
    signature = private_key.sign(canonicalize_license_payload(payload))
    token = build_license_token(payload, signature)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(token, encoding="utf-8")
        print(out_path)
    else:
        print(token)


if __name__ == "__main__":
    main()
