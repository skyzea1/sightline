"""Sightline: a desktop agent for Windows and macOS that works with any model."""
import os
import sys

# Sightline.exe starts a copy of Python that carries our name (launcher/Sightline.cs). Helper processes must start from it too: Python would
# look for that file in its own folder. This has to come before anything imports multiprocessing.
if sys.platform == "win32" and not os.path.exists(getattr(sys, "_base_executable", None) or sys.executable):
    sys._base_executable = sys.executable
