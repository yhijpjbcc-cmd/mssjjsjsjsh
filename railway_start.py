#!/usr/bin/env python3
"""Railway entry point for the Mazaji Flask (WSGI) application.

This project uses Flask, so it must be served by a WSGI server such as
Gunicorn. Do not launch it through Uvicorn as an ASGI application.
"""

import os
import sys
from pathlib import Path


def main() -> None:
    project_root = Path(__file__).resolve().parent
    os.chdir(project_root)

    raw_port = os.environ.get("PORT", "8080").strip()
    try:
        port = int(raw_port)
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        print(
            f"[Mazaji launcher] Invalid PORT value: {raw_port!r}. "
            "PORT must be an integer from 1 to 65535.",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(1)

    try:
        import gunicorn  # noqa: F401
    except ImportError:
        print(
            "[Mazaji launcher] Gunicorn is missing. Railway must install "
            "the dependencies from requirements.txt before starting.",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(1)

    command = [
        sys.executable,
        "-m",
        "gunicorn",
        "app:app",
        "--bind",
        f"0.0.0.0:{port}",
        "--workers",
        "1",
        "--threads",
        "4",
        "--timeout",
        "120",
        "--graceful-timeout",
        "30",
        "--access-logfile",
        "-",
        "--error-logfile",
        "-",
    ]

    print(
        f"[Mazaji launcher] Starting Flask WSGI application on 0.0.0.0:{port}",
        flush=True,
    )
    os.execv(sys.executable, command)


if __name__ == "__main__":
    main()
