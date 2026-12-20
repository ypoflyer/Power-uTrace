"""Build on the target operating system (Windows, macOS, or Linux)."""
from pathlib import Path
import argparse
import subprocess
import sys
from power_utrace_studio import APPLICATION_NAME, DEVELOPER, __version__

from tools.stage_distribution import stage_distribution

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--distpath", default="dist", help="Portable app output directory")
parser.add_argument("--workpath", default="build", help="PyInstaller intermediate directory")
options = parser.parse_args()
distpath = Path(options.distpath)
workpath = Path(options.workpath)
if not distpath.is_absolute():
    distpath = root / distpath
if not workpath.is_absolute():
    workpath = root / workpath
args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", APPLICATION_NAME, "--exclude-module", "PyQt6", "--exclude-module", "PyQt5",
        "--exclude-module", "PySide2", "--distpath", str(distpath), "--workpath", str(workpath),
        "--specpath", str(workpath), "--add-data", str(root/"power_utrace_studio/assets")+":power_utrace_studio/assets"]
assets = root/"power_utrace_studio/assets"
if sys.platform == "win32":
    version_file = workpath/"windows-version.txt"
    version_file.parent.mkdir(parents=True, exist_ok=True)
    version = tuple(map(int, __version__.split(".")))+(0,)
    strings = {"CompanyName": DEVELOPER, "FileDescription": APPLICATION_NAME,
               "FileVersion": __version__, "InternalName": APPLICATION_NAME,
               "OriginalFilename": APPLICATION_NAME+".exe", "ProductName": APPLICATION_NAME,
               "ProductVersion": __version__}
    entries = ",\n".join(f"StringStruct({key!r}, {value!r})" for key, value in strings.items())
    version_file.write_text(f"VSVersionInfo(ffi=FixedFileInfo(filevers={version!r}, prodvers={version!r}, "
        "mask=0x3f, flags=0, OS=0x40004, fileType=0x1, subtype=0, date=(0,0)), "
        f"kids=[StringFileInfo([StringTable('080404B0', [{entries}])]), "
        "VarFileInfo([VarStruct('Translation', [2052,1200])])])", encoding="utf-8")
    args += ["--icon", str(assets/"power-utrace.ico"), "--version-file", str(version_file)]
elif sys.platform == "darwin":
    args += ["--icon", str(assets/"power-utrace.icns")]
args.append(str(root/"run_studio.py"))
subprocess.run(args, cwd=root, check=True)
stage_distribution(root, distpath/APPLICATION_NAME)
print(distpath/APPLICATION_NAME)
