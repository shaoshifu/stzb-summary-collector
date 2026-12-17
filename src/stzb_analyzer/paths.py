from __future__ import annotations

import hashlib
import os
import platform
import sys
import uuid
from pathlib import Path

from .constants import DEFAULT_SOURCE_CANDIDATES


def asset_dir() -> Path:
    """Return the bundled assets directory for source and PyInstaller runs.

    In a one-dir build PyInstaller sets ``sys._MEIPASS`` to ``_internal``;
    ``__file__`` otherwise points inside ``src/stzb_analyzer``.
    """
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)) / "assets"
    return Path(__file__).resolve().parents[2] / "assets"


def bundled_source_root() -> Path:
    """Read-only runtime seed, never a location for captures or user databases."""
    return asset_dir() / "runtime_seed"


def app_data_dir() -> Path:
    override = os.environ.get("STZB_ANALYZER_DATA_DIR")
    if override:
        root = Path(override)
    else:
        local = os.environ.get("LOCALAPPDATA")
        root = Path(local) / "STZBReportAnalyzer" if local else Path.home() / ".stzb_report_analyzer"
    root.mkdir(parents=True, exist_ok=True)
    return root


def database_path() -> Path:
    return app_data_dir() / "analysis.sqlite"


def device_id() -> str:
    """Stable anonymous device token; no hardware, MAC or account identifiers."""
    path = app_data_dir() / "device_id"
    try:
        value = path.read_text(encoding="ascii").strip()
        if 8 <= len(value) <= 128 and all(ch.isalnum() or ch in "-_" for ch in value):
            return value
    except OSError:
        pass
    value = uuid.uuid4().hex
    try:
        path.write_text(value, encoding="ascii")
    except OSError:
        pass
    return value


def machine_id() -> str:
    """Hardware-anchored machine code for one-trial-per-machine & invite binding.

    Reads Windows Cryptography MachineGuid from HKLM so deleting app_data_dir
    does not reset the machine identity. Supports STZB_MACHINE_ID override in tests.
    """
    override = os.environ.get("STZB_MACHINE_ID", "").strip()
    if 8 <= len(override) <= 128 and all(ch.isalnum() or ch in "-_" for ch in override):
        return override
    parts: list[str] = []
    if os.name == "nt":
        try:
            import winreg
            access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                access,
            ) as key:
                guid, _ = winreg.QueryValueEx(key, "MachineGuid")
                if guid and str(guid).strip():
                    parts.append(f"wguid:{str(guid).strip().lower()}")
        except Exception:
            pass
    try:
        node = uuid.getnode()
        if node:
            parts.append(f"mac:{node:012x}")
    except Exception:
        pass
    parts.append(f"sys:{platform.system()}:{platform.machine()}:{platform.node()}")
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32].upper()
    return f"HW-{digest}"


def export_dir() -> Path:
    path = app_data_dir() / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def detect_source_root() -> Path | None:
    env = os.environ.get("STZB_SOURCE_ROOT")
    candidates = ([Path(env)] if env else []) + DEFAULT_SOURCE_CANDIDATES
    for path in candidates:
        if path and ((path / "exports" / "runtime_recon" / "b4dump").is_dir()
                     or (path / "exports" / "runtime_recon" / "profile_layouts.json").is_file()):
            return path
    bundled = bundled_source_root()
    if (bundled / "exports" / "runtime_recon" / "profile_layouts.json").is_file():
        return bundled
    return None
