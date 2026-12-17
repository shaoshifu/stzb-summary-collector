"""列表自动下翻触控通道：原生窗口消息 / 常驻 evdev 滑动 / 常驻 ADB input swipe。

仅用于同盟战报列表自动下滑加载概要战报，不执行任何点击、截图或详情操作。
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import os
import queue
import re
import struct
import subprocess
import threading
import time

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_MOUSEMOVE = 0x0200
MK_LBUTTON = 0x0001

_EV_SYN = 0x00
_EV_KEY = 0x01
_EV_ABS = 0x03
_SYN_REPORT = 0x00
_BTN_TOUCH = 0x14A
_ABS_MT_SLOT = 0x2F
_ABS_MT_POSITION_X = 0x35
_ABS_MT_POSITION_Y = 0x36
_ABS_MT_TRACKING_ID = 0x39
_ABS_MT_PRESSURE = 0x3A


def _client_size(hwnd: int) -> tuple[int, int]:
    rect = wt.RECT()
    if not ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return 0, 0
    return rect.right - rect.left, rect.bottom - rect.top


def _window_title(hwnd: int) -> str:
    length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 2)
    ctypes.windll.user32.GetWindowTextW(hwnd, buffer, length + 2)
    return buffer.value


def _window_class(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def _find_child_by_class(parent: int, class_name: str) -> list[int]:
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _lparam):
        if _window_class(hwnd) == class_name:
            found.append(hwnd)
        return True

    ctypes.windll.user32.EnumChildWindows(parent, callback, 0)
    return found


def find_render_window(min_width: int = 400, min_height: int = 400) -> tuple[int, str]:
    """找到唯一一个可见、非最小化、带 RenderWindow 子窗的雷电实例。"""
    if os.name != "nt":
        return 0, "非 Windows 平台"
    candidates: list[tuple[int, str, tuple[int, int]]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _lparam):
        if not ctypes.windll.user32.IsWindowVisible(hwnd):
            return True
        if _window_class(hwnd) != "LDPlayerMainFrame":
            return True
        if ctypes.windll.user32.IsIconic(hwnd):
            return True
        children = _find_child_by_class(hwnd, "RenderWindow")
        for child in children:
            width, height = _client_size(child)
            if width >= min_width and height >= min_height:
                candidates.append((child, _window_title(hwnd), (width, height)))
                break
        return True

    ctypes.windll.user32.EnumWindows(callback, 0)
    if len(candidates) == 1:
        return candidates[0][0], candidates[0][1]
    if not candidates:
        return 0, "没有可见的雷电渲染窗口"
    return 0, f"检测到 {len(candidates)} 个可见雷电窗口，无法自动定位"


def native_drag(hwnd: int, *, duration_ms: int = 120, steps: int = 8) -> tuple[bool, str]:
    """在渲染窗口上做一次自下而上的拖拽（列表下翻）。"""
    if not hwnd:
        return False, "无有效窗口"
    width, height = _client_size(hwnd)
    if width < 100 or height < 200:
        return False, f"窗口尺寸异常 {width}x{height}"
    x = width // 2
    y_start = int(height * 0.72)
    y_end = int(height * 0.28)
    lparam = lambda x_, y_: (y_ << 16) | (x_ & 0xFFFF)  # noqa: E731
    try:
        ctypes.windll.user32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lparam(x, y_start))
        for index in range(1, steps + 1):
            y = y_start + (y_end - y_start) * index // steps
            ctypes.windll.user32.PostMessageW(hwnd, WM_MOUSEMOVE, MK_LBUTTON, lparam(x, y))
            if duration_ms > 0:
                time.sleep(duration_ms / 1000.0 / max(1, steps))
        ctypes.windll.user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam(x, y_end))
        return True, "native"
    except OSError as error:
        return False, f"PostMessage 失败: {error}"


class PersistentAdbShell:
    """常驻 `adb -s <serial> shell`，避免每次翻页重复启动子进程。"""

    def __init__(self, adb_bin: str, serial: str):
        self.adb_bin = adb_bin
        self.serial = serial
        self.process: subprocess.Popen | None = None
        self._lines: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self.last_error = ""

    def start(self) -> bool:
        if self.process is not None and self.process.poll() is None:
            return True
        if not self.serial:
            return False
        try:
            self.process = subprocess.Popen(
                [self.adb_bin, "-s", self.serial, "shell"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
                bufsize=0,
            )
        except OSError as error:
            self.last_error = str(error)
            self.process = None
            return False
        threading.Thread(target=self._pump, daemon=True, name="adb-shell-pump").start()
        return True

    def _pump(self) -> None:
        process = self.process
        if process is None or process.stdout is None:
            return
        for raw in iter(process.stdout.readline, b""):
            try:
                self._lines.put(raw.decode("utf-8", errors="replace").rstrip())
            except Exception:
                pass

    def send(self, command: str) -> bool:
        if not self.start() or self.process is None or self.process.stdin is None:
            return False
        with self._lock:
            try:
                self.process.stdin.write((command + "\n").encode("utf-8"))
                self.process.stdin.flush()
                return True
            except (OSError, ValueError) as error:
                self.last_error = str(error)
                self.stop()
                return False

    def send_and_wait_marker(
        self, command: str, marker: str, timeout: float = 2.0
    ) -> tuple[bool, list[str]]:
        self.drain()
        if not self.send(f"{command}; echo {marker}"):
            return False, []
        lines: list[str] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0.01, deadline - time.monotonic())
            try:
                line = self._lines.get(timeout=min(0.05, remaining))
                if line.strip() == marker:
                    return True, lines
                lines.append(line)
            except queue.Empty:
                if self.process is None or self.process.poll() is not None:
                    return False, lines
        return False, lines

    def drain(self) -> list[str]:
        lines: list[str] = []
        while True:
            try:
                lines.append(self._lines.get_nowait())
            except queue.Empty:
                return lines

    def stop(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()
        except OSError:
            pass
        try:
            process.terminate()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                process.kill()
            except OSError:
                pass


class FastTouchChannel:
    """极速滑动通道：优先常驻 shell 写内核 /dev/input/eventX，失败降级常驻 `input swipe`。"""

    def __init__(self, adb_bin: str, serial: str, *, log=None):
        self.adb_bin = adb_bin
        self.serial = serial
        self.log = log
        self.shell = PersistentAdbShell(adb_bin, serial)
        self._evdev_path = ""
        self._max_x = 959
        self._max_y = 539
        self._screen_w = 960
        self._screen_h = 540
        self._struct_fmt = "<QQHHi"
        self._has_pressure = False
        self._has_slot = True
        self._use_evdev = False
        self._evdev_failures = 0
        self._tracking_id = 100
        self._probed = False
        self._lock = threading.Lock()

    def _emit(self, text: str, level: str = "info") -> None:
        if self.log:
            try:
                self.log(text, level)
            except Exception:
                pass

    def probe(self) -> None:
        if self._probed:
            return
        self._probed = True
        if os.environ.get("STZB_DISABLE_EVDEV") == "1" or not self.serial:
            return
        if not self.shell.start():
            return
        ok, lines = self.shell.send_and_wait_marker(
            "uname -m; wm size; getevent -p",
            "__STZB_PROBE_DONE__",
            timeout=3.0,
        )
        if not ok or not lines:
            return
        arch = lines[0].strip()
        if arch not in ("x86_64", "aarch64", "arm64"):
            return
        cur_dev = ""
        cur_has_x = False
        cur_has_y = False
        cur_has_tid = False
        cur_has_slot = False
        cur_has_press = False
        max_x = 959
        max_y = 539
        best_dev = None

        def commit_cur():
            nonlocal best_dev
            if cur_dev and cur_has_x and cur_has_y and cur_has_tid and best_dev is None:
                best_dev = (cur_dev, max_x, max_y, cur_has_slot, cur_has_press)

        for raw_line in lines[1:]:
            line = raw_line.strip()
            m_size = re.search(r"Physical size:\s*(\d+)x(\d+)", line)
            if m_size:
                self._screen_w = int(m_size.group(1))
                self._screen_h = int(m_size.group(2))
            if line.startswith("add device "):
                commit_cur()
                m_dev = re.search(r"(/dev/input/event\d+)", line)
                cur_dev = m_dev.group(1) if m_dev else ""
                cur_has_x = cur_has_y = cur_has_tid = cur_has_slot = cur_has_press = False
                max_x, max_y = 959, 539
            elif cur_dev:
                if line.startswith("002f"):
                    cur_has_slot = True
                elif line.startswith("0035"):
                    cur_has_x = True
                    m_max = re.search(r"max\s+(\d+)", line)
                    if m_max:
                        max_x = int(m_max.group(1))
                elif line.startswith("0036"):
                    cur_has_y = True
                    m_max = re.search(r"max\s+(\d+)", line)
                    if m_max:
                        max_y = int(m_max.group(1))
                elif line.startswith("0039"):
                    cur_has_tid = True
                elif line.startswith("003a"):
                    cur_has_press = True
        commit_cur()

        if best_dev is None:
            return
        dev_path, max_x, max_y, has_slot, has_press = best_dev
        ok_w, w_lines = self.shell.send_and_wait_marker(
            f"test -w {dev_path} && echo WRITABLE || echo READONLY",
            "__STZB_WR_DONE__",
            timeout=1.5,
        )
        if not ok_w or not any("WRITABLE" in ln for ln in w_lines):
            return
        self._evdev_path = dev_path
        self._max_x = max(1, max_x)
        self._max_y = max(1, max_y)
        self._has_slot = has_slot
        self._has_pressure = has_press
        self._use_evdev = True
        self._emit(
            f"⚡ 极速滑屏通道已就绪: {dev_path} ({self._max_x + 1}x{self._max_y + 1}, 免ART启动延迟)",
            "info",
        )

    def _scale_xy(self, x: int, y: int) -> tuple[int, int]:
        sw = max(1, self._screen_w)
        sh = max(1, self._screen_h)
        sx = max(0, min(self._max_x, round(x * self._max_x / max(1, sw - 1))))
        sy = max(0, min(self._max_y, round(y * self._max_y / max(1, sh - 1))))
        return sx, sy

    def _pack_events(self, events: list[tuple[int, int, int]]) -> bytes:
        fmt = self._struct_fmt
        return b"".join(struct.pack(fmt, 0, 0, etype, code, val) for etype, code, val in events)

    def _write_evdev(self, events: list[tuple[int, int, int]]) -> bool:
        b64 = base64.b64encode(self._pack_events(events)).decode("ascii")
        return self.shell.send(f"echo {b64} | base64 -d > {self._evdev_path}")

    def degrade(self, reason: str = "") -> None:
        self._evdev_failures += 1
        if self._use_evdev and self._evdev_failures >= 2:
            self._use_evdev = False
            self._emit(f"⚠️ evdev 滑屏降级为常驻 ADB input（{reason or '写入失败'}）", "warn")

    def describe(self) -> str:
        if self._use_evdev:
            return f"evdev 极速滑屏 ({self._evdev_path}, {self._max_x + 1}x{self._max_y + 1})"
        return "常驻 ADB input swipe"

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 150, steps: int = 9) -> bool:
        self.probe()
        with self._lock:
            if self._use_evdev:
                self._tracking_id = (self._tracking_id + 1) % 60000 + 1
                sx1, sy1 = self._scale_xy(x1, y1)
                sx2, sy2 = self._scale_xy(x2, y2)
                down: list[tuple[int, int, int]] = []
                if self._has_slot:
                    down.append((_EV_ABS, _ABS_MT_SLOT, 0))
                down.extend([
                    (_EV_ABS, _ABS_MT_TRACKING_ID, self._tracking_id),
                    (_EV_ABS, _ABS_MT_POSITION_X, sx1),
                    (_EV_ABS, _ABS_MT_POSITION_Y, sy1),
                ])
                if self._has_pressure:
                    down.append((_EV_ABS, _ABS_MT_PRESSURE, 1))
                down.extend([(_EV_KEY, _BTN_TOUCH, 1), (_EV_SYN, _SYN_REPORT, 0)])
                if not self._write_evdev(down):
                    self.degrade("evdev swipe down failed")
                    return self.shell.send_and_wait_marker(
                        f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration_ms)}",
                        "__SWIPE_OK__",
                        timeout=4.0,
                    )[0]
                step_dt = max(0.008, (duration_ms / 1000.0) / max(1, steps))
                for idx in range(1, steps + 1):
                    time.sleep(step_dt)
                    nx = round(sx1 + (sx2 - sx1) * idx / steps)
                    ny = round(sy1 + (sy2 - sy1) * idx / steps)
                    if not self._write_evdev([
                        (_EV_ABS, _ABS_MT_POSITION_X, nx),
                        (_EV_ABS, _ABS_MT_POSITION_Y, ny),
                        (_EV_SYN, _SYN_REPORT, 0),
                    ]):
                        break
                for _ in range(2):
                    time.sleep(0.045)
                    self._write_evdev([
                        (_EV_ABS, _ABS_MT_POSITION_X, sx2),
                        (_EV_ABS, _ABS_MT_POSITION_Y, sy2),
                        (_EV_SYN, _SYN_REPORT, 0),
                    ])
                time.sleep(0.025)
                self._write_evdev([
                    (_EV_ABS, _ABS_MT_TRACKING_ID, -1),
                    (_EV_KEY, _BTN_TOUCH, 0),
                    (_EV_SYN, _SYN_REPORT, 0),
                ])
                return True
            return self.shell.send_and_wait_marker(
                f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration_ms)}",
                "__SWIPE_OK__",
                timeout=5.0,
            )[0]

    def close(self) -> None:
        self.shell.stop()


class ScrollEngine:
    """统一列表下翻引擎：常驻 ADB / 可选原生窗口消息。"""

    def __init__(self, adb_bin: str, serial: str, *, log=None):
        self.adb_shell = PersistentAdbShell(adb_bin, serial)
        self.log = log
        self.native_enabled = os.environ.get("STZB_NATIVE_SCROLL") == "1"
        self.native_failures = 0
        self.native_disabled = not self.native_enabled
        self.native_ok_count = 0
        self.last_channel = "adb"
        self._hwnd = 0

    def _emit(self, text: str, level: str = "info") -> None:
        if self.log:
            try:
                self.log(text, level)
            except Exception:
                pass

    def _refresh_window(self) -> int:
        if self._hwnd and ctypes.windll.user32.IsWindow(self._hwnd):
            return self._hwnd
        self._hwnd, title = find_render_window()
        if self._hwnd:
            self._emit(f"🪟 已绑定原生渲染窗口: {title}（下翻走窗口消息）", "info")
        return self._hwnd

    def scroll(self) -> str:
        if self.native_enabled and not self.native_disabled:
            hwnd = self._refresh_window()
            ok, reason = native_drag(hwnd)
            if ok:
                self.last_channel = "native"
                self.native_ok_count += 1
                return "native"
            self.native_failures += 1
            if self.native_failures >= 3:
                self.native_disabled = True
                self._emit(f"⚠️ 原生下翻连续失败（{reason}），已切换为常驻 ADB 模式", "warn")
        if self.adb_shell.send("input swipe 480 450 480 150 260"):
            self.last_channel = "adb"
            return "adb"
        try:
            subprocess.run(
                [self.adb_shell.adb_bin, "-s", self.adb_shell.serial, "shell", "input", "swipe", "480", "450", "480", "150", "260"],
                capture_output=True,
                timeout=10,
                creationflags=CREATE_NO_WINDOW,
            )
            self.last_channel = "adb-oneshot"
        except (OSError, subprocess.TimeoutExpired):
            self.last_channel = "failed"
        return self.last_channel

    def confirm_native(self, grew: bool) -> None:
        if self.last_channel != "native":
            return
        if grew:
            self.native_ok_count += 1
            self.native_failures = 0
            return
        self.native_failures += 1
        if self.native_failures >= 4:
            self.native_disabled = True
            self._emit(
                f"⚠️ 原生下翻 {self.native_failures} 次未带来新数据，已自动切换为常驻 ADB 下翻",
                "warn",
            )

    def close(self) -> None:
        self.adb_shell.stop()

    def describe(self) -> str:
        if not self.native_enabled:
            return "常驻 ADB 会话（免起进程）"
        if self.native_disabled:
            return f"常驻 ADB（原生失败 {self.native_failures} 次后降级）"
        if self.native_ok_count:
            return f"原生窗口消息 · 成功 {self.native_ok_count} 次"
        return "原生窗口消息（待验证）"
