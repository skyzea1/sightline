"""PyInstaller standalone Windows GUI entrypoint for ZeroDive.exe."""
import multiprocessing
import os
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    os.environ.setdefault("ZERODIVE_APP", "1")
    from zerodive.__main__ import main
    raise SystemExit(main())
