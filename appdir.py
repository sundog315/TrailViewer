# -*- coding: utf-8 -*-
"""
Where the tools keep their files (results, logs, settings).

Run from source, that is the folder of the scripts. Packaged with PyInstaller
the scripts live inside the bundle, so the files go next to the executable
instead - or, when that folder is read-only, into a per-user folder.
AUTOFILTER_APP_DIR overrides the choice (used by the tests).

    打包.bat                builds the standalone program (see build_exe.py)
"""
import os
import sys


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def _writable(folder):
    probe = os.path.join(folder, ".autofilter-write-test")
    try:
        with open(probe, "w"):
            pass
        os.remove(probe)
        return True
    except OSError:
        return False


def app_dir():
    forced = os.environ.get("AUTOFILTER_APP_DIR")
    if forced:
        folder = os.path.abspath(forced)
    elif not is_frozen():
        return os.path.dirname(os.path.abspath(__file__))
    else:
        folder = os.path.dirname(os.path.abspath(sys.executable))
        if not _writable(folder):
            folder = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "AstroTrailFilter")
    os.makedirs(folder, exist_ok=True)
    return folder
