from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class UpdateInfo:
    version: str
    download_url: str
    notes: str


def _parse_version_tuple(raw: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", raw or "")
    if not parts:
        return (0,)
    return tuple(int(p) for p in parts)


def is_newer(remote: str, current: str) -> bool:
    return _parse_version_tuple(remote) > _parse_version_tuple(current)


def fetch_update_info(url: str, timeout: float = 5.0) -> UpdateInfo | None:
    if not (url or "").strip():
        return None
    try:
        req = urllib.request.Request(
            url.strip(),
            headers={"User-Agent": "UnificadorPDF-UpdateChecker/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return None

    version = str(payload.get("version") or "").strip()
    if not version:
        return None
    return UpdateInfo(
        version=version,
        download_url=str(payload.get("download_url") or "").strip(),
        notes=str(payload.get("notes") or "").strip(),
    )
