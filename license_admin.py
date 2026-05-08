#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
LICENSE_DIR = ROOT / "licenses"
APPROVED_FILE = LICENSE_DIR / "approved_licenses.json"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _load_approved() -> dict:
    if not APPROVED_FILE.is_file():
        return {"licenses": []}
    try:
        obj = json.loads(APPROVED_FILE.read_text(encoding="utf-8"))
        if isinstance(obj, dict) and isinstance(obj.get("licenses"), list):
            return obj
    except Exception:
        pass
    return {"licenses": []}


def _save_approved(obj: dict) -> None:
    LICENSE_DIR.mkdir(parents=True, exist_ok=True)
    APPROVED_FILE.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def issue_license(owner: str, days: int, max_devices: int) -> dict:
    data = _load_approved()
    token = secrets.token_urlsafe(18).replace("-", "").replace("_", "")
    key = f"SAT-{token[:6]}-{token[6:12]}-{token[12:18]}".upper()
    lic = {
        "license_key": key,
        "owner": str(owner).strip() or "unknown",
        "created_at_utc": _now_utc().isoformat(),
        "expires_at_utc": (_now_utc() + timedelta(days=int(max(days, 1)))).isoformat(),
        "status": "ACTIVE",
        "max_devices": int(max(1, max_devices)),
        "devices": [],
    }
    data["licenses"].append(lic)
    _save_approved(data)
    return lic


def main() -> int:
    p = argparse.ArgumentParser(description="Admin licensing tool for Shiva Algo Trading.")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("issue", help="Issue and approve a new license")
    i.add_argument("--owner", required=True)
    i.add_argument("--days", type=int, default=365)
    i.add_argument("--max-devices", type=int, default=2)
    sub.add_parser("list", help="List approved licenses")
    args = p.parse_args()

    if args.cmd == "issue":
        lic = issue_license(args.owner, int(args.days), int(args.max_devices))
        print(json.dumps(lic, ensure_ascii=False, indent=2))
        return 0

    data = _load_approved()
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

