from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from Src.config.license_public import PRODUCT_CODE, PRODUCT_NAME, load_public_key_bytes

try:  # pragma: no cover - Windows-only detail
    import winreg
except ImportError:  # pragma: no cover
    winreg = None


TOKEN_PREFIX = "UPDF1"
APP_STORAGE_DIR = "UnificadorPDF"
LICENSE_FILE_NAME = "activation.dat"


@dataclass(frozen=True, slots=True)
class LicenseClaims:
    product: str
    licensee: str
    expires_on: date
    machine_fingerprint: str
    issued_at: str
    serial: str
    features: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LicenseStatus:
    valid: bool
    message: str
    claims: LicenseClaims | None = None
    days_remaining: int | None = None
    source: str = "memory"


def _urlsafe_b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _urlsafe_b64decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode((raw + padding).encode("ascii"))


def _canonical_payload_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def canonicalize_license_payload(payload: dict[str, Any]) -> bytes:
    return _canonical_payload_bytes(payload)


def build_license_token(payload: dict[str, Any], signature: bytes) -> str:
    return ".".join(
        [
            TOKEN_PREFIX,
            _urlsafe_b64encode(_canonical_payload_bytes(payload)),
            _urlsafe_b64encode(signature),
        ]
    )


def _registry_machine_guid() -> str:
    if winreg is None:  # pragma: no cover
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
            return str(value or "").strip()
    except Exception:
        return ""


def get_machine_fingerprint() -> str:
    parts = [
        PRODUCT_CODE,
        _registry_machine_guid(),
        os.environ.get("COMPUTERNAME", ""),
        platform.machine(),
        platform.node(),
    ]
    raw = "|".join(parts).encode("utf-8", errors="ignore")
    return hashlib.sha256(raw).hexdigest()


def _compact_machine_code(raw: str) -> str:
    return "".join(ch for ch in (raw or "").upper() if ch.isalnum())


def normalize_machine_code(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return "ANY"

    upper = raw.upper()
    if upper in {"ANY", "*"}:
        return "ANY"

    compact = _compact_machine_code(upper)
    if len(compact) == 20 and all(ch in "0123456789ABCDEF" for ch in compact):
        return "-".join(compact[i : i + 4] for i in range(0, 20, 4))

    return upper


def get_machine_request_code() -> str:
    compact = get_machine_fingerprint().upper()[:20]
    return normalize_machine_code(compact)


def get_license_storage_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / APP_STORAGE_DIR
    else:
        base = Path.home() / f".{APP_STORAGE_DIR.casefold()}"
    return base / LICENSE_FILE_NAME


def _wrap_token_for_storage(token: str) -> dict[str, str | int]:
    machine = get_machine_fingerprint()
    blob = _urlsafe_b64encode(token.encode("utf-8"))
    checksum = hashlib.sha256(f"{blob}|{machine}|{PRODUCT_CODE}".encode("utf-8")).hexdigest()
    return {
        "version": 1,
        "machine_hint": machine[:12],
        "blob": blob,
        "checksum": checksum,
    }


def _unwrap_token_from_storage(payload: dict[str, Any]) -> str:
    blob = str(payload.get("blob") or "")
    checksum = str(payload.get("checksum") or "")
    machine_hint = str(payload.get("machine_hint") or "")
    machine = get_machine_fingerprint()
    expected = hashlib.sha256(f"{blob}|{machine}|{PRODUCT_CODE}".encode("utf-8")).hexdigest()
    if not blob or checksum != expected or machine_hint != machine[:12]:
        raise RuntimeError("La licencia almacenada no es valida para este equipo.")
    return _urlsafe_b64decode(blob).decode("utf-8")


def save_installed_license(token: str) -> Path:
    path = get_license_storage_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_wrap_token_for_storage(token), ensure_ascii=True, indent=2),
        encoding="utf-8",
    )
    return path


def clear_installed_license() -> None:
    path = get_license_storage_path()
    try:
        if path.exists():
            path.unlink()
    except Exception:
        pass


def _load_public_key() -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(load_public_key_bytes())


def _parse_claims(payload: dict[str, Any]) -> LicenseClaims:
    expires_on = date.fromisoformat(str(payload["expires_on"]))
    features = tuple(str(item).strip() for item in payload.get("features", []) if str(item).strip())
    return LicenseClaims(
        product=str(payload["product"]),
        licensee=str(payload["licensee"]).strip(),
        expires_on=expires_on,
        machine_fingerprint=normalize_machine_code(str(payload.get("machine") or "ANY")),
        issued_at=str(payload.get("issued_at") or ""),
        serial=str(payload.get("serial") or ""),
        features=features,
    )


def validate_license_token(token: str, *, source: str = "manual") -> LicenseStatus:
    token = (token or "").strip()
    if not token:
        return LicenseStatus(False, "Pega una licencia para continuar.", source=source)

    try:
        prefix, payload_part, signature_part = token.split(".", 2)
    except ValueError:
        return LicenseStatus(False, "Formato de licencia invalido.", source=source)

    if prefix != TOKEN_PREFIX:
        return LicenseStatus(False, "Prefijo de licencia no reconocido.", source=source)

    try:
        payload_bytes = _urlsafe_b64decode(payload_part)
        signature = _urlsafe_b64decode(signature_part)
        payload = json.loads(payload_bytes.decode("utf-8"))
        _load_public_key().verify(signature, _canonical_payload_bytes(payload))
        claims = _parse_claims(payload)
    except InvalidSignature:
        return LicenseStatus(False, "La firma digital de la licencia no es valida.", source=source)
    except Exception as exc:
        return LicenseStatus(False, f"No se pudo leer la licencia: {exc}", source=source)

    if claims.product != PRODUCT_CODE:
        return LicenseStatus(False, "La licencia no corresponde a este producto.", claims=claims, source=source)

    today = datetime.now(UTC).date()
    days_remaining = (claims.expires_on - today).days
    if days_remaining < 0:
        return LicenseStatus(
            False,
            f"Tu licencia vencio el {claims.expires_on.isoformat()}.",
            claims=claims,
            days_remaining=days_remaining,
            source=source,
        )

    current_machine = get_machine_fingerprint().upper()
    current_request = get_machine_request_code()
    current_request_compact = _compact_machine_code(current_request)
    expected_machine = normalize_machine_code(claims.machine_fingerprint)
    expected_compact = _compact_machine_code(expected_machine)
    if expected_machine not in {"", "*", "ANY"} and expected_machine not in {
        current_machine,
        current_request,
        current_request_compact,
    }:
        return LicenseStatus(
            False,
            "Esta licencia fue emitida para otro equipo.",
            claims=claims,
            days_remaining=days_remaining,
            source=source,
        )

    label = f"Licencia activa para {claims.licensee}."
    if days_remaining == 0:
        label += " Vence hoy."
    else:
        label += f" Vigente {days_remaining} dia(s) mas."
    return LicenseStatus(True, label, claims=claims, days_remaining=days_remaining, source=source)


def install_license_token(token: str) -> LicenseStatus:
    status = validate_license_token(token, source="manual")
    if status.valid:
        save_installed_license(token)
    return status


def load_installed_license() -> LicenseStatus:
    path = get_license_storage_path()
    if not path.exists():
        return LicenseStatus(False, "No hay una licencia activada en este equipo.", source="stored")

    try:
        wrapped = json.loads(path.read_text(encoding="utf-8"))
        token = _unwrap_token_from_storage(wrapped)
    except Exception as exc:
        return LicenseStatus(False, f"No se pudo leer la licencia guardada: {exc}", source="stored")

    return validate_license_token(token, source="stored")


def describe_installed_license(status: LicenseStatus | None) -> str:
    if not status or not status.valid or not status.claims:
        return "Sin licencia"
    return (
        f"{status.claims.licensee} · vence {status.claims.expires_on.isoformat()} "
        f"· {max(status.days_remaining or 0, 0)} dia(s)"
    )


def build_trial_payload(*, licensee: str, expires_on: date, machine: str = "ANY") -> dict[str, Any]:
    machine_value = normalize_machine_code(machine)
    return {
        "product": PRODUCT_CODE,
        "licensee": licensee.strip(),
        "expires_on": expires_on.isoformat(),
        "issued_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "machine": machine_value,
        "serial": hashlib.sha1(f"{licensee}|{expires_on.isoformat()}|{machine_value}".encode("utf-8")).hexdigest()[:16].upper(),
        "features": ["manual_merge", "anexos", "xml_to_pdf"],
    }


def get_product_name() -> str:
    return PRODUCT_NAME
