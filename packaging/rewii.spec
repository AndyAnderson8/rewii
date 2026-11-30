# PyInstaller spec: builds a single-file `rewii` executable for the current OS.
#   uv run pyinstaller packaging/rewii.spec --noconfirm
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

datas = collect_data_files("rewii", includes=["assets/**/*"])
datas += copy_metadata("rewii")          # rewii.__version__ reads the version from the package metadata
binaries = []
hidden = ["rewii.tui.panes." + m for m in
          ("home", "drive", "games", "channels", "homebrew", "saves", "backups", "system", "guides", "settings")]
for pkg in ("textual", "libWiiPy", "rich"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hidden += h

# The icon shows on Windows (Explorer, taskbar). macOS and Linux show no icon for a
# bare executable. Regenerate with tools/make_icon.py.
ICON = os.path.join(SPECPATH, "icon.ico") if sys.platform == "win32" else None

a = Analysis(["rewii_entry.py"], pathex=["../src"], binaries=binaries, datas=datas,
             hiddenimports=hidden, excludes=["tkinter", "pytest"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="rewii", console=True,
          upx=False, strip=False, icon=ICON)
