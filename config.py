import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"), interpolate=False)


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing {name}")
    return value


def firebase_settings() -> tuple[dict, str]:
    url = required("FIREBASE_DATABASE_URL").rstrip("/")
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.path or parts.query or parts.fragment
            or parts.netloc != parts.hostname
            or not parts.netloc.endswith((".firebaseio.com", ".firebasedatabase.app"))):
        raise ValueError("Invalid Firebase database root URL")
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        raw = Path(required("FIREBASE_SERVICE_ACCOUNT_PATH")).read_text(encoding="utf-8-sig")
    account = json.loads(raw)
    if not isinstance(account, dict) or account.get("type") != "service_account":
        raise ValueError("Invalid Firebase service account")
    return account, url
