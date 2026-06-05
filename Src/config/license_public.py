from __future__ import annotations

import base64

PRODUCT_CODE = "UnificadorPDF"
PRODUCT_NAME = "Unificador de PDFs"
KEY_ALGORITHM = "ed25519"

_PUBLIC_KEY_PARTS = [
    "v0tzrv%7rnc;=`oRe`k^5L_~sFQuvtn&",
    "e$r$^j?j",
]


def load_public_key_bytes() -> bytes:
    return base64.b85decode("".join(_PUBLIC_KEY_PARTS).encode("ascii"))
