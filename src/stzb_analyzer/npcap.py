"""Npcap 驱动检测与自动安装（网络旁路采集通道的前置条件）。

三级穿透检测，避免只看到某个程序自带的 wpcap.dll 就误判：
  1. 文件层：System32\\Npcap\\wpcap.dll + Packet.dll
  2. 注册表层：HKLM\\SOFTWARE\\Npcap 版本号
  3. 服务层：Windows 服务 npcap 是否存在、是否 RUNNING

普通版只允许交互安装，/S 仅限 OEM。本软件不随包分发普通版安装器：
用户确认后从官方 HTTPS 下载、核对固定 SHA256，再打开安装向导。
驱动就绪不代表已收到战报；实际解包结果以运行日志为准。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import os
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .paths import app_data_dir

SERVICE_NAME = "npcap"
REG_PATH = r"SOFTWARE\Npcap"
# 固定版本及已核验官方签名样本的 SHA256，避免执行被替换的下载内容。
INSTALLER_URL = "https://npcap.com/dist/npcap-1.79.exe"
INSTALLER_SHA256 = "a95577ebbc67fc45b319e2ef3a55f4e9b211fe82ed4cb9d8be6b1a9e2425ce53"
INSTALLER_MAX_BYTES = 20 * 1024 * 1024
INSTALLER_TIMEOUT = 900.0


@dataclass(slots=True)
class NpcapStatus:
    """一次检测的完整快照。字段各自独立，便于界面逐条展示。"""

    platform_ok: bool = False
    files_ok: bool = False
    registry_ok: bool = False
    service_present: bool = False
    service_running: bool = False
    version: str = ""
    device_count: int = 0
    detail: str = ""

    @property
    def installed(self) -> bool:
        return self.files_ok or self.registry_ok or self.service_present

    @property
    def ready(self) -> bool:
        """只有驱动真的在跑、且能枚举出网卡，才算可抓包。"""
        return self.service_running and self.device_count > 0

    @property
    def needs_elevation(self) -> bool:
        """已安装但服务没起来：可能被安全软件停用，需要提权拉起。"""
        return self.installed and not self.service_running

    def summary(self) -> str:
        if not self.platform_ok:
            return "非 Windows 平台，不启用网络旁路采集"
        if self.ready:
            return f"Npcap 已就绪 · v{self.version or '?'} · 网卡 {self.device_count} 个"
        if self.installed and not self.service_running:
            return "Npcap 已安装，但驱动服务未运行（可能被安全软件停用）"
        if self.installed:
            return f"Npcap 已安装（v{self.version or '?'}），但没有枚举到可用网卡"
        return "未安装 Npcap 驱动，网络旁路采集不可用"


def _system32(*parts: str) -> Path:
    root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    return root.joinpath("System32", *parts)


def _detect_files() -> bool:
    # Npcap 官方把 dll 放 System32\Npcap，老版本或 WinPcap 兼容模式会放在 System32 根下。
    for folder in (_system32("Npcap"), _system32()):
        try:
            if all((folder / name).is_file() for name in ("wpcap.dll", "Packet.dll")):
                return True
        except OSError:
            continue
    return False


def _detect_registry() -> tuple[bool, str]:
    try:
        import winreg
    except ImportError:
        return False, ""
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_PATH, 0,
                                winreg.KEY_READ | view) as key:
                version = ""
                try:
                    value, _ = winreg.QueryValueEx(key, "Version")
                    version = str(value).strip()
                except OSError:
                    pass
                # 默认值是安装路径，不是版本号；不把C:\\Program Files\\Npcap显示为v版本。
                if not version:
                    try:
                        uninstall = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\NpcapInst"
                        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, uninstall, 0,
                                            winreg.KEY_READ | view) as installed:
                            version = str(winreg.QueryValueEx(installed, "DisplayVersion")[0]).strip()
                    except OSError:
                        version = ""
                return True, version
        except OSError:
            continue
    return False, ""


def _query_service() -> tuple[bool, bool]:
    """返回 (服务存在, 正在运行)。

    直接走 advapi32，不依赖 sc.exe：既快，也不受 PATH 与安全软件命令行拦截影响。
    """
    if os.name != "nt":
        return False, False
    SC_MANAGER_CONNECT = 0x0001
    SERVICE_QUERY_STATUS = 0x0004
    SERVICE_RUNNING = 0x00000004
    advapi = ctypes.windll.advapi32
    advapi.OpenSCManagerW.restype = wt.HANDLE
    advapi.OpenSCManagerW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]
    advapi.OpenServiceW.restype = wt.HANDLE
    advapi.OpenServiceW.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.DWORD]
    advapi.QueryServiceStatus.argtypes = [
        wt.HANDLE, ctypes.c_void_p,
    ]
    advapi.CloseServiceHandle.argtypes = [wt.HANDLE]

    class _SERVICE_STATUS(ctypes.Structure):
        _fields_ = [
            ("dwServiceType", wt.DWORD),
            ("dwCurrentState", wt.DWORD),
            ("dwControlsAccepted", wt.DWORD),
            ("dwWin32ExitCode", wt.DWORD),
            ("dwServiceSpecificExitCode", wt.DWORD),
            ("dwCheckPoint", wt.DWORD),
            ("dwWaitHint", wt.DWORD),
        ]

    manager = advapi.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
    if not manager:
        return False, False
    try:
        service = advapi.OpenServiceW(manager, SERVICE_NAME, SERVICE_QUERY_STATUS)
        if not service:
            return False, False
        try:
            status = _SERVICE_STATUS()
            if not advapi.QueryServiceStatus(service, ctypes.byref(status)):
                return True, False
            return True, status.dwCurrentState == SERVICE_RUNNING
        finally:
            advapi.CloseServiceHandle(service)
    finally:
        advapi.CloseServiceHandle(manager)


_wpcap_handle = None


def _enumerate_device_count() -> int:
    """真正加载 wpcap.dll 调 pcap_findalldevs，这是"能不能用"的唯一硬证据。"""
    global _wpcap_handle
    if os.name != "nt":
        return 0
    if _wpcap_handle is None:
        # libpcap 使用 cdecl；只从系统绝对路径加载，不搜索当前目录 DLL。
        load_errors = []
        for dll_path in (_system32("Npcap", "wpcap.dll"), _system32("wpcap.dll")):
            try:
                with os.add_dll_directory(str(dll_path.parent)):
                    _wpcap_handle = ctypes.CDLL(str(dll_path))
                break
            except OSError as exc:
                load_errors.append(f'{dll_path}: {exc}')
        if _wpcap_handle is None:
            raise OSError('wpcap.dll 加载失败；' + '; '.join(load_errors))

    class _PcapIf(ctypes.Structure):
        pass

    _PcapIf._fields_ = [
        ("next", ctypes.POINTER(_PcapIf)),
        ("name", ctypes.c_char_p),
        ("description", ctypes.c_char_p),
        ("addresses", ctypes.c_void_p),
        ("flags", ctypes.c_uint),
    ]

    try:
        findalldevs = _wpcap_handle.pcap_findalldevs
    except AttributeError as exc:
        raise OSError('wpcap.dll 缺少 pcap_findalldevs：' + str(getattr(_wpcap_handle, '_name', 'unknown'))) from exc
    findalldevs.restype = ctypes.c_int
    findalldevs.argtypes = [ctypes.POINTER(ctypes.POINTER(_PcapIf)),
                           ctypes.POINTER(ctypes.c_char)]
    head = ctypes.POINTER(_PcapIf)()
    # PCAP_ERRBUF_SIZE=256；旧代码错误地传 char**，可能导致越界写。
    errbuf = ctypes.create_string_buffer(256)
    freealldevs = _wpcap_handle.pcap_freealldevs
    freealldevs.argtypes = [ctypes.POINTER(_PcapIf)]
    freealldevs.restype = None
    try:
        if findalldevs(ctypes.byref(head), errbuf) != 0:
            raise OSError(errbuf.value.decode("utf-8", errors="replace") or "网卡枚举失败")
        count = 0
        node = head
        while node:
            count += 1
            node = node.contents.next
        return count
    finally:
        if head:
            freealldevs(head)


def detect_npcap(*, probe_devices: bool = True) -> NpcapStatus:
    status = NpcapStatus(platform_ok=(os.name == "nt"))
    if not status.platform_ok:
        status.detail = "仅 Windows 支持网络旁路采集"
        return status
    status.files_ok = _detect_files()
    status.registry_ok, status.version = _detect_registry()
    status.service_present, status.service_running = _query_service()
    if probe_devices and status.service_running:
        try:
            status.device_count = _enumerate_device_count()
        except Exception as error:  # 驱动异常不应让整个检测崩掉
            status.detail = f"网卡枚举异常: {type(error).__name__}: {error}"
            status.device_count = 0
    if not status.detail:
        status.detail = status.summary()
    return status


def _valid_installer(path: Path) -> bool:
    try:
        if not 500_000 < path.stat().st_size <= INSTALLER_MAX_BYTES:
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == INSTALLER_SHA256
    except OSError:
        return False


def prepare_installer() -> Path:
    """用户确认后从官方获取；不把普通版安装器纳入应用分发包。"""
    folder = app_data_dir() / "downloads"
    folder.mkdir(parents=True, exist_ok=True)
    installer = folder / "npcap-1.79.exe"
    if _valid_installer(installer):
        return installer
    temporary = None
    try:
        request = urllib.request.Request(INSTALLER_URL, headers={"User-Agent": "STZBReportAnalyzer"})
        with urllib.request.urlopen(request, timeout=45) as response:
            if response.geturl() != INSTALLER_URL:
                raise ValueError("安装器下载地址发生变化，请通过 https://npcap.com/ 手动下载")
            with tempfile.NamedTemporaryFile("wb", dir=folder, suffix=".part", delete=False) as handle:
                temporary = Path(handle.name)
                size = 0
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > INSTALLER_MAX_BYTES:
                        raise ValueError("安装器下载内容超过大小限制")
                    handle.write(chunk)
        if not _valid_installer(temporary):
            raise ValueError("官方安装器 SHA256 校验失败，已拒绝启动")
        temporary.replace(installer)
        return installer
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("fMask", ctypes.c_ulong),
        ("hwnd", wt.HWND),
        ("lpVerb", wt.LPCWSTR),
        ("lpFile", wt.LPCWSTR),
        ("lpParameters", wt.LPCWSTR),
        ("lpDirectory", wt.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wt.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wt.LPCWSTR),
        ("hkeyClass", wt.HKEY),
        ("dwHotKey", wt.DWORD),
        ("hIcon", wt.HANDLE),
        ("hProcess", wt.HANDLE),
    ]


def _run_elevated(executable: Path, arguments: str, timeout: float = INSTALLER_TIMEOUT) -> tuple[bool, str]:
    """ShellExecuteExW(runas) 提权执行并等待结束；用户点"否"返回明确原因。"""
    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SEE_MASK_NOASYNC = 0x00000100
    info = _SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.lpVerb = "runas"
    info.lpFile = str(executable)
    info.lpParameters = arguments
    info.nShow = 1  # SW_SHOWNORMAL，显示官方安装向导
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    shell.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
    shell.ShellExecuteExW.restype = wt.BOOL
    kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel.WaitForSingleObject.restype = wt.DWORD
    kernel.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    kernel.GetExitCodeProcess.restype = wt.BOOL
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    kernel.CloseHandle.restype = wt.BOOL

    if not shell.ShellExecuteExW(ctypes.byref(info)):
        code = ctypes.get_last_error()
        if code == 1223:  # ERROR_CANCELLED
            return False, "已取消管理员授权"
        return False, f"提权启动失败 (错误码 {code})"
    if not info.hProcess:
        return False, "安装器未能启动"
    try:
        wait = kernel.WaitForSingleObject(info.hProcess, int(timeout * 1000))
        if wait == 258:  # WAIT_TIMEOUT，绝不强杀驱动安装器
            return False, "安装向导仍未结束，请完成或取消向导后点击“重新检测”"
        if wait != 0:
            return False, f"等待安装器失败 (错误码 {ctypes.get_last_error()})"
        exit_code = wt.DWORD()
        if not kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(exit_code)):
            return False, "无法读取安装器退出状态，请重新检测"
        messages = {
            0: "安装向导已结束",
            1: "用户已取消安装",
            2: "安装脚本已中止，请查看安装器提示",
            350: "安装失败，请重启 Windows 后重试",
            1618: "已有其它安装任务，请完成后重试",
            1633: "当前 Windows 平台不受支持",
            3010: "安装成功，需要重启 Windows 后重新检测",
        }
        return exit_code.value in (0, 3010), messages.get(
            exit_code.value, f"安装程序退出码 {exit_code.value}")
    finally:
        kernel.CloseHandle(info.hProcess)


def start_npcap_service() -> tuple[bool, str]:
    """已装但服务停了：尝试拉起，避免让用户重装一遍。"""
    if os.name != "nt":
        return False, "非 Windows 平台"
    SC_MANAGER_CONNECT = 0x0001
    SERVICE_START = 0x0010
    advapi = ctypes.windll.advapi32
    advapi.OpenSCManagerW.restype = wt.HANDLE
    advapi.OpenSCManagerW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]
    advapi.OpenServiceW.restype = wt.HANDLE
    advapi.OpenServiceW.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.DWORD]
    advapi.StartServiceW.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p]
    advapi.CloseServiceHandle.argtypes = [wt.HANDLE]

    manager = advapi.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
    if not manager:
        return False, "无法打开服务管理器（需要管理员权限）"
    try:
        service = advapi.OpenServiceW(manager, SERVICE_NAME, SERVICE_START)
        if not service:
            return False, "无法打开 npcap 服务（需要管理员权限）"
        try:
            if advapi.StartServiceW(service, 0, None):
                return True, "服务已启动"
            code = ctypes.windll.kernel32.GetLastError()
            if code == 1056:  # ERROR_SERVICE_ALREADY_RUNNING
                return True, "服务已在运行"
            return False, f"启动服务失败 (错误码 {code})"
        finally:
            advapi.CloseServiceHandle(service)
    finally:
        advapi.CloseServiceHandle(manager)


def install_npcap(*, timeout: float = INSTALLER_TIMEOUT) -> tuple[bool, str, NpcapStatus]:
    """打开普通版交互向导，复检实际安装结果；绝不传 OEM 专属 /S。"""
    try:
        installer = prepare_installer()
        ok, message = _run_elevated(installer, "", timeout=timeout)
    except (OSError, ValueError) as error:
        message = f"获取或启动安装器失败: {error}；可从 https://npcap.com/ 手动安装"
        status = detect_npcap()
        status.detail = message
        return False, message, status
    status = detect_npcap()
    if ok and not status.ready and "需要重启" not in message:
        # 驱动完成注册存在短暂延迟。只复检，不再次启动安装器。
        for _ in range(3):
            time.sleep(0.5)
            status = detect_npcap()
            if status.ready:
                break
    if status.ready:
        message = "驱动安装已通过复检；网络战报解码尚未接通，仍使用内存采集"
    elif ok and "需要重启" not in message:
        message += "，但驱动尚未通过复检；请点击“重新检测”查看状态"
    status.detail = message
    return status.ready, message, status


def ensure_npcap(
    *,
    allow_install: bool = True,
    log=None,
) -> tuple[bool, NpcapStatus]:
    """采集前的统一入口：就绪直接用；装了没跑就拉起；没有就装。失败一律不抛异常。"""
    def emit(text: str, level: str = "info") -> None:
        if log is not None:
            try:
                log(text, level)
            except Exception:
                pass

    status = detect_npcap()
    if status.ready:
        emit(f"✅ {status.summary()}", "success")
        return True, status
    if not status.installed:
        if not allow_install:
            emit("网络旁路驱动未安装，网络概要采集不可用", "warn")
            return False, status
        emit("未检测到 Npcap，将从官方下载安装器并打开交互向导（需要管理员授权）...", "warn")
        ok, message, status = install_npcap()
        emit(f"{'✅' if ok else '⚠️'} Npcap 安装：{message}", "success" if ok else "warn")
        return ok, status
    if status.needs_elevation:
        emit("Npcap 已安装但服务未运行，正在尝试启动...", "warn")
        started, detail = start_npcap_service()
        status = detect_npcap()
        if started and status.ready:
            emit(f"✅ {status.summary()}", "success")
            return True, status
        status.detail = f"驱动服务启动失败: {detail}；请通过官方向导修复或以管理员身份重新检测"
        emit(status.detail, "warn")
        return False, status
    emit(f"⚠️ {status.summary()}", "warn")
    return False, status
