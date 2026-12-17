"""Bounded, read-only ADB discovery and deterministic emulator selection."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Iterable

GAME_PACKAGE = "com.netease.stzb.netease"
# Channel builds ship under different package names. Only the official one was
# ever probed, so 应用宝/腾讯 users always saw "未发现游戏".
GAME_PACKAGES = (
    "com.netease.stzb.netease",
    "com.netease.stzb.tmgp",
    "com.tencent.tmgp.stzb",
    "com.netease.stzb",
)
_PACKAGE_LINE = re.compile(r"package:([A-Za-z0-9_.]+)")
DISCOVERY_TIMEOUT = 8.0


def _pid_of(adb_path: str, serial: str, package: str, timeout: float) -> int:
    process = _run_adb(adb_path, ["-s", serial, "shell", "pidof", package], timeout)
    return next((int(value) for value in process.stdout.split()
                 if re.fullmatch(r"[1-9]\d*", value)), 0)


def find_game_package(adb_path: str, serial: str, timeout: float = 2.0) -> tuple[str, int]:
    """Return the running channel package and pid; never guess a non-StZB app."""
    last_error: Exception | None = None
    answered = 0
    for package in GAME_PACKAGES:
        try:
            pid = _pid_of(adb_path, serial, package, timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            last_error = exc
            continue
        answered += 1
        if pid:
            return package, pid
    if not answered and last_error is not None:
        # Every probe timed out: report the transport failure instead of
        # pretending the game is simply not running.
        raise last_error
    # Unknown channel: list installed packages once and probe only StZB names.
    try:
        listed = _run_adb(adb_path, ["-s", serial, "shell", "pm", "list", "packages"], min(2.5, timeout + 0.5))
    except (OSError, subprocess.SubprocessError):
        return "", 0
    candidates = [match.group(1) for match in
                  (_PACKAGE_LINE.search(line) for line in listed.stdout.splitlines()) if match]
    for package in candidates:
        if "stzb" not in package.lower() or package in GAME_PACKAGES:
            continue
        try:
            pid = _pid_of(adb_path, serial, package, timeout)
        except (OSError, subprocess.SubprocessError):
            continue
        if pid:
            return package, pid
    return "", 0


def _registry_install_dirs() -> Iterable[str]:
    """Read a fixed set of emulator keys, never scan the disk or registry tree."""
    try:
        import winreg
    except ImportError:
        return
    keys = (
        r"SOFTWARE\leidian\LDPlayer",
        r"SOFTWARE\leidian\LDPlayer9",
        r"SOFTWARE\leidian\LDPlayer14",
        r"SOFTWARE\ChangZhi\dnplayer",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\LDPlayer",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\LDPlayer9",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\雷电模拟器",
    )
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (0, getattr(winreg, "KEY_WOW64_32KEY", 0)):
            for name in keys:
                try:
                    with winreg.OpenKey(hive, name, 0, winreg.KEY_READ | view) as key:
                        for value in ("InstallLocation", "InstallDir", "InstallPath", "Path"):
                            try:
                                path, _ = winreg.QueryValueEx(key, value)
                                if isinstance(path, str) and path.strip():
                                    yield path.strip().strip('"')
                            except OSError:
                                continue
                except OSError:
                    continue


def _windows_adb_candidates() -> Iterable[Path]:
    for directory in _registry_install_dirs():
        root = Path(os.path.expandvars(directory))
        yield root / "adb.exe"
        yield root / "adb" / "adb.exe"
    roots = [Path(os.environ[key]) for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
             if os.environ.get(key)]
    roots.extend(Path(f"{drive}:/") for drive in "CDEFGH")
    # Fixed relative paths cover ordinary and portable LDPlayer installations.
    for root in roots:
        for relative in ("LDPlayer", "LDPlayer9", "LDPlayer4", "LDPlayer14",
                         "LDPlayer/LDPlayer9", "LDPlayer/LDPlayer4", "LDPlayer/LDPlayer14",
                         "Leidian/LDPlayer14", "leidian/LDPlayer9",
                         "leidian/LDPlayer4", "leidian/LDPlayer", "雷电模拟器/LDPlayer9",
                         "ChangZhi/dnplayer2", "dnplayer2"):
            yield root / relative / "adb.exe"


def find_adb(preferred: str = "") -> str:
    """Resolve explicit path, environment, PATH, then bounded Windows locations."""
    for candidate in (preferred, os.environ.get("STZB_ADB_PATH", "")):
        if candidate:
            candidate = os.path.expandvars(os.path.expanduser(candidate.strip().strip('"')))
            if Path(candidate).is_file():
                return candidate
            resolved = shutil.which(candidate)
            if resolved:
                return resolved
    resolved = shutil.which("adb")
    if resolved:
        return resolved
    if os.name == "nt":
        for candidate in _windows_adb_candidates():
            if candidate.is_file():
                return str(candidate)
    return "adb"


def _run_adb(adb_path: str, args: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(
        [adb_path or "adb", *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def discover_devices(adb_path: str) -> list[dict[str, Any]]:
    """List devices without -s, then check the game only on online serials.

    The entire discovery has a time budget, including process checks. Offline
    entries remain visible; failures never turn them into another target.
    """
    deadline = time.monotonic() + DISCOVERY_TIMEOUT
    try:
        result = _run_adb(adb_path, ["devices", "-l"], min(3.0, DISCOVERY_TIMEOUT))
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"ADB 设备查询失败: {exc}") from exc
    if result.returncode:
        raise RuntimeError(f"ADB 设备查询失败: {(result.stderr or result.stdout).strip()[:240]}")
    devices: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in result.stdout.splitlines():
        fields = line.strip().split()
        if len(fields) < 2 or fields[0] in ("List", "*", "adb:"):
            continue
        serial, state = fields[:2]
        if state not in ("device", "offline", "unauthorized", "recovery", "bootloader", "sideload", "no"):
            continue
        if serial in seen:
            continue
        seen.add(serial)
        model = next((value.split(":", 1)[1] for value in fields[2:] if value.startswith("model:")), "")
        device: dict[str, Any] = {"serial": serial, "state": state, "model": model, "game_pid": 0}
        devices.append(device)
        if state != "device":
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            device["error"] = "设备刷新超时，请重试"
            continue
        try:
            package, pid = find_game_package(adb_path, serial, min(1.5, remaining))
            device["game_pid"] = pid
            device["game_package"] = package
        except (OSError, subprocess.SubprocessError) as exc:
            device["error"] = f"游戏进程查询失败: {exc}"
    return devices


def choose_device(devices: list[dict[str, Any]], preferred: str = "") -> tuple[dict[str, Any] | None, str]:
    """Never guess between multiple games or switch away from an explicit serial."""
    if preferred:
        chosen = next((device for device in devices if device.get("serial") == preferred), None)
        if chosen is None:
            return None, f"指定设备 {preferred} 未连接；不会切换到其他设备"
        if chosen.get("state") != "device":
            return None, f"指定设备 {preferred} 不在线（{chosen.get('state', 'unknown')}）；不会切换到其他设备"
        if chosen.get("error"):
            return None, str(chosen["error"])
        return chosen, "" if chosen.get("game_pid") else "等待指定设备启动游戏"
    online = [device for device in devices if device.get("state") == "device"]
    running = [device for device in online if device.get("game_pid", 0)]
    if len(running) > 1:
        return None, "多个模拟器正在运行游戏，请选择目标模拟器"
    if any(device.get("error") for device in online):
        return None, "部分设备的游戏进程查询失败，请刷新或明确选择目标模拟器"
    if len(running) == 1:
        return running[0], ""
    if len(online) == 1:
        return online[0], "等待唯一在线设备启动游戏"
    if len(online) > 1:
        return None, "多个模拟器在线且未发现游戏，请选择目标模拟器"
    return None, "未发现在线模拟器，请启动模拟器后刷新"
