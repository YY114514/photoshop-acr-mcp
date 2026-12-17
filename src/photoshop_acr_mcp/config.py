"""Environment discovery, format definitions, and paths for photoshop-acr-mcp."""

from __future__ import annotations

import os
import shutil
import subprocess
import winreg
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
LOCAL_EXIFTOOL = PACKAGE_ROOT / "bin" / "exiftool" / "exiftool.exe"

# Proprietary RAW formats using external sibling .xmp sidecars
PROPRIETARY_RAW_EXTS: frozenset[str] = frozenset({
    ".cr3", ".cr2", ".crw",      # Canon (incl. C-RAW .CR3)
    ".arw", ".srf", ".sr2",      # Sony
    ".nef", ".nrw",              # Nikon
    ".raf",                      # Fujifilm
    ".orf",                      # Olympus / OM System
    ".rw2",                      # Panasonic Lumix
    ".pef",                      # Pentax
    ".srw",                      # Samsung
    ".3fr", ".fff",              # Hasselblad
    ".iiq",                      # Phase One
    ".rwl",                      # Leica
    ".x3f",                      # Sigma
    ".erf",                      # Epson
    ".kdc", ".dcr",              # Kodak
    ".mrw",                      # Minolta
    ".mos",                      # Leaf
})

# Open RAW formats supporting embedded XMP metadata
EMBEDDED_XMP_RAW_EXTS: frozenset[str] = frozenset({
    ".dng",
})

# Standard raster formats supported by Photoshop / ACR Filter
RASTER_EXTS: frozenset[str] = frozenset({
    ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".psd", ".psb", ".webp", ".bmp", ".heic", ".avif",
})

ALL_RAW_EXTS: frozenset[str] = PROPRIETARY_RAW_EXTS | EMBEDDED_XMP_RAW_EXTS

ADOBE_PROFILES_DIR = Path(r"C:\ProgramData\Adobe\CameraRaw\Settings\Adobe\Profiles")
ACR_PLUGIN_CANDIDATES = [
    Path(r"C:\Program Files\Common Files\Adobe\Plug-Ins\CC\File Formats\Camera Raw.8bi"),
    Path(r"C:\Program Files\Common Files\Adobe\Plug-Ins\CS6\File Formats\Camera Raw.8bi"),
]


def classify_image_format(path: str | Path) -> str:
    """Return 'proprietary_raw', 'dng', 'raster', or 'unknown'."""
    ext = Path(path).suffix.lower()
    if ext in PROPRIETARY_RAW_EXTS:
        return "proprietary_raw"
    if ext in EMBEDDED_XMP_RAW_EXTS:
        return "dng"
    if ext in RASTER_EXTS:
        return "raster"
    return "unknown"


def find_exiftool() -> str | None:
    """Locate ExifTool via PS_ACR_EXIFTOOL_PATH env var, optional local bin/, or system PATH."""
    env_et = os.environ.get("PS_ACR_EXIFTOOL_PATH", "").strip()
    if env_et and Path(env_et).is_file():
        return str(Path(env_et).resolve())
    if LOCAL_EXIFTOOL.exists():
        return str(LOCAL_EXIFTOOL)
    return shutil.which("exiftool") or shutil.which("exiftool(-k)")


def get_file_version_win(path: Path) -> str | None:
    """Query PE FileVersion/ProductVersion on Windows via ctypes or PowerShell fallback."""
    if not path.exists():
        return None
    try:
        import win32api  # type: ignore

        info = win32api.GetFileVersionInfo(str(path), "\\")
        ms = info["ProductVersionMS"]
        ls = info["ProductVersionLS"]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-Item -LiteralPath '{path}').VersionInfo.ProductVersion",
            ],
            text=True,
            timeout=5,
        ).strip()
        return out or None
    except Exception:
        return None


def detect_photoshop_install() -> dict[str, Any]:
    """Detect installed Photoshop executable, version, COM ProgID, and Camera Raw plugin version."""
    result: dict[str, Any] = {
        "photoshop_exe": None,
        "photoshop_version": None,
        "com_progid": None,
        "camera_raw_plugin": None,
        "camera_raw_version": None,
        "exiftool_path": find_exiftool(),
        "exiftool_version": None,
        "adobe_profiles_dir": str(ADOBE_PROFILES_DIR) if ADOBE_PROFILES_DIR.exists() else None,
    }

    # 1. Registry App Paths
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Photoshop.exe",
        ) as key:
            exe_path, _ = winreg.QueryValueEx(key, "")
            if exe_path and Path(exe_path).exists():
                result["photoshop_exe"] = exe_path
                result["photoshop_version"] = get_file_version_win(Path(exe_path))
    except OSError:
        pass

    # 2. COM CurVer
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Photoshop.Application\CurVer") as key:
            curver, _ = winreg.QueryValueEx(key, "")
            result["com_progid"] = curver
    except OSError:
        pass

    # 3. Camera Raw plugin
    for candidate in ACR_PLUGIN_CANDIDATES:
        if candidate.exists():
            result["camera_raw_plugin"] = str(candidate)
            result["camera_raw_version"] = get_file_version_win(candidate)
            break

    # 4. ExifTool version
    if result["exiftool_path"]:
        try:
            ver = subprocess.check_output(
                [result["exiftool_path"], "-ver"],
                text=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).strip()
            result["exiftool_version"] = ver
        except Exception:
            pass

    return result


def default_work_dir(image_path: str | Path) -> Path:
    """Return a clean non-polluting working directory for previews/logs (PS_ACR_WORK_DIR or sibling folder)."""
    env_dir = os.environ.get("PS_ACR_WORK_DIR", "").strip()
    if env_dir:
        p = Path(env_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p
    p = Path(image_path).resolve().parent / "_ps_acr_previews"
    p.mkdir(parents=True, exist_ok=True)
    return p
