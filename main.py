"""Entry point for Postcard Print Studio (native Windows desktop application)."""

from __future__ import annotations

import sys

from app.application import run_application


def main() -> int:
    return run_application(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
