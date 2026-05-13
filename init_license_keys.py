from __future__ import annotations

import argparse
import base64
import textwrap
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


ROOT = Path(__file__).resolve().parent
PRIVATE_KEY_PATH = ROOT / ".secrets" / "license_ed25519_private.pem"
PUBLIC_MODULE_PATH = ROOT / "Src" / "config" / "license_public.py"


def _load_or_create_private_key(force: bool) -> Ed25519PrivateKey:
    if PRIVATE_KEY_PATH.exists() and not force:
        return serialization.load_pem_private_key(PRIVATE_KEY_PATH.read_bytes(), password=None)

    PRIVATE_KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    PRIVATE_KEY_PATH.write_bytes(pem)
    return key


def _write_public_module(private_key: Ed25519PrivateKey) -> None:
    public_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    encoded = base64.b85encode(public_bytes).decode("ascii")
    parts = textwrap.wrap(encoded, 32)
    body = """from __future__ import annotations

import base64

PRODUCT_CODE = "UnificadorPDF"
PRODUCT_NAME = "Unificador de PDFs"
KEY_ALGORITHM = "ed25519"

_PUBLIC_KEY_PARTS = [
{parts}
]


def load_public_key_bytes() -> bytes:
    return base64.b85decode("".join(_PUBLIC_KEY_PARTS).encode("ascii"))
"""
    formatted_parts = "\n".join(f'    "{part}",' for part in parts)
    PUBLIC_MODULE_PATH.write_text(body.format(parts=formatted_parts), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Inicializa el par de llaves local para licencias.")
    parser.add_argument("--force", action="store_true", help="Regenera una llave nueva y reemplaza la publica.")
    args = parser.parse_args()

    key = _load_or_create_private_key(force=args.force)
    _write_public_module(key)

    print(f"Private key: {PRIVATE_KEY_PATH}")
    print(f"Public module: {PUBLIC_MODULE_PATH}")


if __name__ == "__main__":
    main()
