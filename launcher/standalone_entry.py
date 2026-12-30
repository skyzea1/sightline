"""PyInstaller standalone Windows GUI entrypoint for Sightline.exe."""
import multiprocessing
import os
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    os.environ.setdefault("SIGHTLINE_APP", "1")
    from sightline.__main__ import main
    raise SystemExit(main())
