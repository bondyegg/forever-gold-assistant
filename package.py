"""Build a portable x64 Windows folder from a local CPython installation."""
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


def build(stage, output):
    here = Path(__file__).resolve().parent
    base = Path(sys.base_prefix)
    app = stage / "app"
    runtime = stage / "runtime"
    licenses = stage / "licenses"
    for directory in (app, runtime, licenses):
        directory.mkdir(parents=True, exist_ok=True)
    for name in ("app.py", "engine.py", "data.py", "catalog.json", "alchemy_reference.tsv"):
        shutil.copy2(here / name, app)
    for name in ("README.txt",):
        shutil.copy2(here / name, stage)
    for name in ("python.exe", "pythonw.exe", "python3.dll", f"python{sys.version_info.major}{sys.version_info.minor}.dll",
                 "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copy2(base / name, runtime)
    shutil.copy2(base / "LICENSE.txt", licenses / "Python.txt")
    for source in (base / "DLLs").iterdir():
        if source.suffix.lower() in (".pyd", ".dll") and not source.name.startswith(("_test", "_ctypes_test")):
            shutil.copy2(source, runtime)
    for name in ("tcl8", "tcl8.6", "tk8.6"):
        shutil.copytree(base / "tcl" / name, runtime / "tcl" / name, dirs_exist_ok=True)
    exclude = {"site-packages", "test", "tests", "__pycache__", "idlelib", "tkintertest", "ensurepip"}
    # Retain encodings in Lib so this portable runtime starts without registry paths.
    with ZipFile(runtime / f"python{sys.version_info.major}{sys.version_info.minor}.zip", "w", ZIP_DEFLATED) as z:
        for source in sorted((base / "Lib").rglob("*.py")):
            relative = source.relative_to(base / "Lib")
            if not exclude.intersection(relative.parts):
                z.write(source, relative.as_posix())
    csc = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
    subprocess.run([str(csc), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
                    "/r:System.Windows.Forms.dll", "/out:" + str(stage / "Forever Gold Assistant.exe"),
                    str(here / "Launcher.cs")], check=True)
    with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=7) as z:
        for source in sorted(stage.rglob("*")):
            if source.is_file():
                z.write(source, (Path("Forever Gold Assistant") / source.relative_to(stage)).as_posix())


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
