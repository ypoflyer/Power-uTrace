"""Include user documentation and original dependency notices in portable builds."""
from importlib import metadata
import json
from pathlib import Path
import shutil


def stage_distribution(root, destination=None):
    destination = Path(destination) if destination else root / "dist/Power-uTrace"
    if not destination.is_dir():
        raise RuntimeError("Build the application before staging documentation")
    for name in ("README.md", "THIRD_PARTY.md", "VALIDATION.md", "CALIBRATION.md", "DISPLAY_PRECISION.md"):
        source = root / name
        if source.exists():
            shutil.copy2(source, destination / name)
    verification = root.parents[1]/"06_Testing/usb_meter_500/artifacts/latest"
    if verification.is_dir():
        reports = destination/"test-results"
        reports.mkdir(exist_ok=True)
        for name in ("all_report.md", "all_results.json"):
            source = verification/name
            if source.exists():
                shutil.copy2(source, reports/name)
        for name in ("catalog.csv", "catalog.json", "results.json", "junit.xml", "report.md", "run.log"):
            source = verification/"suite500"/name
            if source.exists():
                shutil.copy2(source, reports/name)
    notices = destination / "third_party"
    notices.mkdir(exist_ok=True)
    packages = []
    for name in ("PySide6-Essentials", "shiboken6", "pyserial"):
        distribution = metadata.distribution(name)
        target = notices / name
        target.mkdir(exist_ok=True)
        for item in distribution.files or ():
            # Preserve the metadata and notices actually supplied by each wheel.
            if any(part.endswith(".dist-info") for part in item.parts):
                relative = Path(*item.parts[1:])
                if relative.name in ("RECORD", "INSTALLER", "direct_url.json"):
                    continue
                copied = target / relative
                copied.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(distribution.locate_file(item), copied)
        packages.append({"name": name, "version": distribution.version,
                         "license_expression": distribution.metadata.get("License-Expression"),
                         "license": distribution.metadata.get("License"),
                         "project_urls": distribution.metadata.get_all("Project-URL", [])})
    import serial
    shutil.copy2(Path(serial.__file__), notices / "pyserial/serial-init-original.py")
    shutil.copy2(root / "power_utrace_studio/assets/OFL-Noto.txt", notices / "OFL-Noto.txt")
    (notices / "components.json").write_text(
        json.dumps(packages, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    stage_distribution(Path(__file__).resolve().parents[1])
