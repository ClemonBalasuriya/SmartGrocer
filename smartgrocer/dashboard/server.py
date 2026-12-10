"""
Run the owner dashboard on this PC (the Main Till or a standalone till).

From the till app: Network screen -> "Owner Dashboard" starts it and shows
the address to open on a phone/laptop on the shop Wi-Fi. From a terminal:

    python -m smartgrocer.dashboard            (https://<this-pc>:8800)
    python -m smartgrocer.dashboard --http     (plain http, testing only)

HTTPS uses the same self-signed certificate as the phone scanner, so a
phone that already accepted it once won't be asked again.
"""

from __future__ import annotations

import argparse
import secrets
import threading
from pathlib import Path

from .. import db as db_module

DEFAULT_PORT = 8800


def _secret_key() -> str:
    """A random key kept in exports/, so logins survive a restart of the till app."""
    path = db_module.ensure_output_dir() / "dashboard_secret.txt"
    if path.exists():
        key = path.read_text().strip()
        if len(key) >= 32:
            return key
    key = secrets.token_hex(32)
    path.write_text(key)
    return key


class DashboardServer:
    def __init__(self, db_path: Path | str, port: int = DEFAULT_PORT, https: bool = True):
        self.db_path = Path(db_path)
        self.port = port
        self.https = https
        self._server = None
        self._thread: threading.Thread | None = None
        self.url = ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> str:
        if self.running:
            return self.url
        import uvicorn  # imported here so the till still starts if the dashboard packages are missing
        from ..mobile_scan import _ensure_self_signed_cert, get_lan_ip
        from .app import create_app

        lan_ip = get_lan_ip()
        app = create_app(self.db_path, secret_key=_secret_key(), https=self.https)
        kwargs = {}
        if self.https:
            cert, key = _ensure_self_signed_cert(lan_ip)
            kwargs = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
        config = uvicorn.Config(app, host="0.0.0.0", port=self.port, log_level="warning", **kwargs)
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        self.url = f"{'https' if self.https else 'http'}://{lan_ip}:{self.port}/"
        return self.url

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._server = None
        self._thread = None


def main() -> None:
    parser = argparse.ArgumentParser(description="SmartGrocer owner dashboard")
    parser.add_argument("--db", default=str(db_module.DEFAULT_DB_PATH))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--http", action="store_true", help="plain HTTP (testing only)")
    args = parser.parse_args()
    server = DashboardServer(args.db, args.port, https=not args.http)
    print("Owner dashboard:", server.start(), "- press Ctrl+C to stop")
    try:
        server._thread.join()
    except KeyboardInterrupt:
        server.stop()


if __name__ == "__main__":
    main()
