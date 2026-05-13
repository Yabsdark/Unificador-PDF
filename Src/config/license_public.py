from __future__ import annotations

import base64

PRODUCT_CODE = "UnificadorPDF"
PRODUCT_NAME = "Unificador de PDFs"
KEY_ALGORITHM = "ed25519"

_PUBLIC_KEY_PARTS = [
    "Au-kwAOxCcazLoi8E1Cr0dxJFYoXA+#&",
    "&Q$M39Lp",
]


def load_public_key_bytes() -> bytes:
    return base64.b85decode("".join(_PUBLIC_KEY_PARTS).encode("ascii"))
