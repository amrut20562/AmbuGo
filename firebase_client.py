from threading import Lock

import firebase_admin
from firebase_admin import credentials

from config import firebase_settings

_lock = Lock()


def firebase_app():
    # Lazy initialization lets /health run without calling Firebase.
    with _lock:
        try:
            return firebase_admin.get_app()
        except ValueError:
            account, url = firebase_settings()
            return firebase_admin.initialize_app(
                credentials.Certificate(account), {"databaseURL": url, "httpTimeout": 10}
            )
