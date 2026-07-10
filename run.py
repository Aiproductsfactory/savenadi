"""Convenience launcher: seed (if needed) then start the SaveNadi server.

    python run.py            # start server on 127.0.0.1:8000
    python run.py --reset    # wipe & reseed the database first
"""
from __future__ import annotations

import sys

import uvicorn

from savenadi.config import settings
from savenadi.seed import seed


def main() -> None:
    reset = "--reset" in sys.argv
    info = seed(reset=reset)
    print(f"[seed] {info}")
    print(f"[server] http://{settings.host}:{settings.port}  (dashboard at /)")
    uvicorn.run("savenadi.main:app", host=settings.host, port=settings.port, reload=False)


if __name__ == "__main__":
    main()
