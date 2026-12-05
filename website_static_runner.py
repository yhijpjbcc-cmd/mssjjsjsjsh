#!/usr/bin/env python3
"""Static site runner with SPA history fallback for React/Vue/etc. routes."""
from __future__ import annotations

import os
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote


class SPAStaticHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, directory=None, **kwargs):
        super().__init__(*args, directory=directory, **kwargs)

    def _is_private_path(self, request_path: str) -> bool:
        """Never expose hidden files, runtime state, logs, secrets, or dependency trees."""
        normalized = os.path.normpath(unquote(request_path).replace("\\", "/"))
        parts = [part for part in normalized.split("/") if part and part not in {".", ".."}]
        blocked_names = {
            ".env", ".git", ".venv", "venv", "node_modules", "__pycache__",
            ".mazagi-home", ".mazagi-tmp", ".mazagi-build", ".mazagi-publish",
            "out.log", "errors.log", "database.sql", "db.json", "composer.lock",
        }
        for part in parts:
            lower = part.lower()
            if lower in blocked_names:
                return True
            if part.startswith(".") and lower != ".well-known":
                return True
            if lower.endswith((".env", ".sql", ".sqlite", ".sqlite3", ".db", ".log", ".zip", ".bak")):
                return True
        return False

    def send_head(self):
        request_path = unquote(urlsplit(self.path).path)
        if self._is_private_path(request_path):
            self.send_error(404, "Not Found")
            return None
        translated = self.translate_path(request_path)
        if not os.path.exists(translated):
            # Unknown extensionless routes belong to the single-page app router.
            basename = os.path.basename(request_path.rstrip("/"))
            if "." not in basename:
                static_root = self.directory or os.getcwd()
                index_name = "index.html" if os.path.isfile(os.path.join(static_root, "index.html")) else "index.htm"
                index_path = os.path.join(static_root, index_name)
                if os.path.isfile(index_path):
                    self.path = "/" + index_name
        return super().send_head()

    def log_message(self, fmt, *args):
        print("[website-static] " + (fmt % args), flush=True)


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: website_static_runner.py PORT SITE_ROOT")
    try:
        port = int(sys.argv[1])
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise SystemExit("PORT must be between 1 and 65535")
    root = os.path.realpath(sys.argv[2])
    if not os.path.isdir(root) or not (os.path.isfile(os.path.join(root, "index.html")) or os.path.isfile(os.path.join(root, "index.htm"))):
        raise SystemExit("SITE_ROOT must contain index.html or index.htm")
    handler = partial(SPAStaticHandler, directory=root)
    server = ThreadingHTTPServer(("0.0.0.0", port), handler)
    server.daemon_threads = True
    print(f"[website-static] serving {root} on 0.0.0.0:{port} (SPA fallback enabled)", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
