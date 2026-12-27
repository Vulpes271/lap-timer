"""Build a portable Windows distribution from the installed CPython runtime."""

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


HERE = Path(__file__).resolve().parent


def build():
    if os.name != "nt" or sys.version_info < (3, 11) or struct.calcsize("P") != 8:
        raise SystemExit("Za gradnjo uporabi Windows in 64-bitni CPython 3.11 ali novejši.")
    root = Path(sys.base_prefix)
    windir = Path(os.environ["WINDIR"])
    compilers = [windir / "Microsoft.NET" / folder / "v4.0.30319" / "csc.exe"
                 for folder in ("Framework64", "Framework")]
    compiler = next((path for path in compilers if path.is_file()), None)
    if not compiler or not (root / "Lib").is_dir():
        raise SystemExit("Za gradnjo potrebuješ nameščena CPython in .NET Framework 4.")
    version = f"{sys.version_info.major}{sys.version_info.minor}"
    dist = HERE / "dist"
    dist.mkdir(exist_ok=True)
    filename = dist / "LapTimer-Windows-x64.zip"
    with tempfile.TemporaryDirectory(prefix="lap-package-") as directory:
        target = Path(directory) / "LapTimer"
        runtime = target / "runtime"
        runtime.mkdir(parents=True)
        shutil.copytree(root / "DLLs", runtime / "DLLs", ignore=shutil.ignore_patterns("*.lib", "*.pdb", "*test*"))
        for name in ("pythonw.exe", f"python{version}.dll", "python3.dll", "LICENSE.txt"):
            shutil.copy2(root / name, runtime / name)
        for dll in root.glob("vcruntime*.dll"):
            shutil.copy2(dll, runtime / dll.name)
        with zipfile.ZipFile(runtime / f"python{version}.zip", "w", zipfile.ZIP_DEFLATED) as library:
            for path in (root / "Lib").rglob("*.py"):
                relative = path.relative_to(root / "Lib")
                if {"site-packages", "test", "tests", "ensurepip", "idlelib", "tkinter"} & set(relative.parts):
                    continue
                library.write(path, relative.as_posix())
        (runtime / f"python{version}._pth").write_text(f"python{version}.zip\n.\nDLLs\n..\\app\n", encoding="ascii")
        app = target / "app"
        shutil.copytree(HERE / "web", app / "web")
        for name in ("main.py", "storage.py", "timer.py", "drive.py", "telemetry.py", "demo.py", "card.py"):
            shutil.copy2(HERE / name, app / name)
        shutil.copy2(HERE / "README.md", target / "Navodila.md")
        (target / "Odpri v brskalniku.cmd").write_text('@echo off\nstart "" "%~dp0LapTimer.exe" --browser\n', encoding="ascii")
        subprocess.run([str(compiler), "/nologo", "/target:winexe", "/reference:System.Windows.Forms.dll",
                        f"/out:{target / 'LapTimer.exe'}", str(HERE / "windows-launcher.cs")], check=True)
        with zipfile.ZipFile(filename, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in target.rglob("*"):
                if path.is_file():
                    archive.write(path, path.relative_to(target.parent).as_posix())
    print(filename)


if __name__ == "__main__":
    build()
