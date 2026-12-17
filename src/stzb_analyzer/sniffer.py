"""Npcap 网络旁路嗅探引擎。

直接加载 Windows 官方安装的 wpcap.dll (或 System32\\Npcap\\wpcap.dll)，
枚举系统物理与回环网卡，基于 BPF 过滤器在后台线程监听 TCP 流量。
提供统计指标（捕获包数、字节数、活跃连接）与原始数据包回调，
为网络战报流重组和免 root 抓包提供底层引擎。
"""
from __future__ import annotations

import ctypes
import os
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .npcap import _system32, detect_npcap


class _PcapWriter:
    """最小 pcap 写入器：离线取证用，一个网卡一个文件（链路类型不能混写）。"""

    def __init__(self, path: Path, linktype: int, snaplen: int, limit_bytes: int = 64 * 1024 * 1024):
        self.path = path
        self.snaplen = snaplen
        self.limit_bytes = limit_bytes
        self.written = 0
        self.dropped = 0
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = open(path, "wb")
        # 全局头：小端 magic/2.4/时区0/精度0/snaplen/链路类型
        self._handle.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, snaplen, linktype))

    def append(self, packet: bytes, orig_len: int) -> None:
        with self._lock:
            if self.written + len(packet) + 16 > self.limit_bytes:
                self.dropped += 1
                return
            now = time.time()
            self._handle.write(struct.pack("<IIII", int(now), int((now % 1) * 1_000_000),
                                           len(packet), orig_len))
            self._handle.write(packet)
            self.written += len(packet) + 16

    def close(self) -> None:
        with self._lock:
            try:
                self._handle.flush()
                self._handle.close()
            except OSError:
                pass


# libpcap 结构体与类型映射
class _BpfProgram(ctypes.Structure):
    _fields_ = [
        ("bf_len", ctypes.c_uint),
        ("bf_insns", ctypes.c_void_p),
    ]

class _TimeVal(ctypes.Structure):
    _fields_ = [
        ("tv_sec", ctypes.c_long),
        ("tv_usec", ctypes.c_long),
    ]

class _PcapPkthdr(ctypes.Structure):
    _fields_ = [
        ("ts", _TimeVal),
        ("caplen", ctypes.c_uint),
        ("len", ctypes.c_uint),
    ]

class _PcapIf(ctypes.Structure):
    pass

_PcapIf._fields_ = [
    ("next", ctypes.POINTER(_PcapIf)),
    ("name", ctypes.c_char_p),
    ("description", ctypes.c_char_p),
    ("addresses", ctypes.c_void_p),
    ("flags", ctypes.c_uint),
]


@dataclass(slots=True)
class SnifferStats:
    running: bool = False
    packets_captured: int = 0
    bytes_captured: int = 0
    active_devices: int = 0
    last_packet_time: float = 0.0
    error: str = ""
    callback_errors: int = 0


class NpcapSniffer:
    """Npcap 异步网络嗅探器：可在多网卡同时监听游戏通信流量。"""

    def __init__(self, filter_exp: str = "tcp", *, snaplen: int = 65535, promisc: int = 1,
                 timeout_ms: int = 100, dump_dir: Path | None = None,
                 dump_limit_bytes: int = 64 * 1024 * 1024):
        self.filter_exp = filter_exp
        self.dump_dir = Path(dump_dir) if dump_dir else None
        self.dump_limit_bytes = dump_limit_bytes
        self._writers: list[_PcapWriter] = []
        self.snaplen = snaplen
        self.promisc = promisc
        self.timeout_ms = timeout_ms

        self.stats = SnifferStats()
        self.on_packet: Callable[[bytes, int, int], None] | None = None
        self.on_packet_with_linktype: Callable[[bytes, int], None] | None = None
        self._handles: list[ctypes.c_void_p] = []
        self._threads: list[threading.Thread] = []
        self._stop_event = threading.Event()
        self._callback_lock = threading.Lock()
        self._pcap_lib = None
        self._init_lib()

    def _init_lib(self) -> bool:
        if self._pcap_lib is not None:
            return True
        for dll_path in (_system32("Npcap", "wpcap.dll"), _system32("wpcap.dll")):
            try:
                if dll_path.is_file():
                    with os.add_dll_directory(str(dll_path.parent)):
                        self._pcap_lib = ctypes.CDLL(str(dll_path))
                    break
            except OSError:
                continue
        if self._pcap_lib is None:
            self.stats.error = "无法加载 wpcap.dll"
            return False

        lib = self._pcap_lib
        lib.pcap_findalldevs.argtypes = [ctypes.POINTER(ctypes.POINTER(_PcapIf)), ctypes.POINTER(ctypes.c_char)]
        lib.pcap_findalldevs.restype = ctypes.c_int
        lib.pcap_freealldevs.argtypes = [ctypes.POINTER(_PcapIf)]
        lib.pcap_freealldevs.restype = None
        lib.pcap_setnonblock.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_char)]
        lib.pcap_setnonblock.restype = ctypes.c_int
        lib.pcap_datalink.argtypes = [ctypes.c_void_p]
        lib.pcap_datalink.restype = ctypes.c_int
        # pcap_open_live(const char *device, int snaplen, int promisc, int to_ms, char *ebuf)
        lib.pcap_open_live.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_char_p]
        lib.pcap_open_live.restype = ctypes.c_void_p

        # pcap_compile(pcap_t *p, struct bpf_program *fp, const char *str, int optimize, bpf_u_int32 netmask)
        lib.pcap_compile.argtypes = [ctypes.c_void_p, ctypes.POINTER(_BpfProgram), ctypes.c_char_p, ctypes.c_int, ctypes.c_uint32]
        lib.pcap_compile.restype = ctypes.c_int

        # pcap_setfilter(pcap_t *p, struct bpf_program *fp)
        lib.pcap_setfilter.argtypes = [ctypes.c_void_p, ctypes.POINTER(_BpfProgram)]
        lib.pcap_setfilter.restype = ctypes.c_int

        # pcap_freecode(struct bpf_program *fp)
        lib.pcap_freecode.argtypes = [ctypes.POINTER(_BpfProgram)]
        lib.pcap_freecode.restype = None

        # pcap_next_ex(pcap_t *p, struct pcap_pkthdr **pkt_header, const u_char **pkt_data)
        lib.pcap_next_ex.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(_PcapPkthdr)), ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte))]
        lib.pcap_next_ex.restype = ctypes.c_int

        # pcap_close(pcap_t *p)
        lib.pcap_close.argtypes = [ctypes.c_void_p]
        lib.pcap_close.restype = None

        if hasattr(lib, "pcap_setbuff"):
            lib.pcap_setbuff.argtypes = [ctypes.c_void_p, ctypes.c_int]
            lib.pcap_setbuff.restype = ctypes.c_int

        return True

    def list_devices(self) -> list[tuple[str, str]]:
        """列出系统中所有可用网络适配器 (设备标识, 友好描述)。"""
        if not self._init_lib():
            return []
        lib = self._pcap_lib
        head = ctypes.POINTER(_PcapIf)()
        errbuf = ctypes.create_string_buffer(256)
        devs = []
        if lib.pcap_findalldevs(ctypes.byref(head), errbuf) == 0 and head:
            node = head
            while node:
                name = node.contents.name.decode("utf-8", errors="replace") if node.contents.name else ""
                desc = node.contents.description.decode("utf-8", errors="replace") if node.contents.description else ""
                if name:
                    devs.append((name, desc))
                node = node.contents.next
            lib.pcap_freealldevs(head)
        return devs

    def start(self, devices: list[str] | None = None) -> bool:
        """在指定或全部网卡上启动监听。"""
        if self.stats.running:
            return True
        if not self._init_lib():
            return False

        all_devs = self.list_devices()
        if not all_devs:
            self.stats.error = "没有枚举到可用网卡设备"
            return False

        target_names = devices if devices else [d[0] for d in all_devs]
        self._stop_event.clear()
        self._handles.clear()
        self._threads.clear()

        lib = self._pcap_lib
        errbuf = ctypes.create_string_buffer(256)

        opened = 0
        for dev_name in target_names:
            handle = lib.pcap_open_live(
                dev_name.encode("utf-8"),
                self.snaplen,
                self.promisc,
                self.timeout_ms,
                errbuf,
            )
            if not handle:
                continue

            # 增大 Windows Npcap 内核接收环形缓冲至 8MB，防止极速滑屏/并发 OCR 时驱动层丢包
            if hasattr(lib, "pcap_setbuff"):
                try:
                    lib.pcap_setbuff(handle, 8 * 1024 * 1024)
                except Exception:
                    pass

            # 设置 BPF 过滤器
            if self.filter_exp:
                bpf = _BpfProgram()
                ret = lib.pcap_compile(handle, ctypes.byref(bpf), self.filter_exp.encode("utf-8"), 1, 0)
                if ret != 0:
                    self.stats.error = f"BPF编译失败: {dev_name}"
                    lib.pcap_close(handle)
                    continue
                try:
                    ret = lib.pcap_setfilter(handle, ctypes.byref(bpf))
                finally:
                    lib.pcap_freecode(ctypes.byref(bpf))
                if ret != 0:
                    self.stats.error = f"BPF应用失败: {dev_name}"
                    lib.pcap_close(handle)
                    continue
            if lib.pcap_setnonblock(handle, 1, errbuf) != 0:
                self.stats.error = f"非阻塞监听启动失败: {dev_name}"
                lib.pcap_close(handle)
                continue

            writer = None
            if self.dump_dir is not None:
                linktype_now = lib.pcap_datalink(handle)
                safe = "".join(ch if ch.isalnum() else "_" for ch in dev_name.rsplit("}", 1)[-1])[:24]
                writer = _PcapWriter(
                    self.dump_dir / f"{time.strftime('%Y%m%d_%H%M%S')}_{opened:02d}_{safe}.pcap",
                    linktype_now, self.snaplen, self.dump_limit_bytes)
                self._writers.append(writer)
            self._handles.append(handle)
            th = threading.Thread(target=self._capture_worker, args=(handle, writer), daemon=True,
                                  name=f"pcap-worker-{opened}")
            self._threads.append(th)
            th.start()
            opened += 1

        self.stats.active_devices = opened
        self.stats.running = opened > 0
        return self.stats.running

    def _capture_worker(self, handle: ctypes.c_void_p, writer=None) -> None:
        lib = self._pcap_lib
        hdr_ptr = ctypes.POINTER(_PcapPkthdr)()
        data_ptr = ctypes.POINTER(ctypes.c_ubyte)()
        linktype = lib.pcap_datalink(handle)

        while not self._stop_event.is_set():
            res = lib.pcap_next_ex(handle, ctypes.byref(hdr_ptr), ctypes.byref(data_ptr))
            if res == 1:  # 成功读取到 1 个包
                if hdr_ptr and data_ptr:
                    length = hdr_ptr.contents.caplen
                    if not 0 < length <= self.snaplen:
                        continue
                    packet_bytes = ctypes.string_at(data_ptr, length)
                    if writer is not None:
                        writer.append(packet_bytes, hdr_ptr.contents.len)
                    # 二进制包允许以00开头，不能用char_p.value作真实性判断。
                    with self._callback_lock:
                        self.stats.packets_captured += 1
                        self.stats.bytes_captured += length
                        self.stats.last_packet_time = time.time()
                        try:
                            if self.on_packet_with_linktype:
                                self.on_packet_with_linktype(packet_bytes, linktype)
                            elif self.on_packet:
                                self.on_packet(packet_bytes, length, hdr_ptr.contents.len)
                        except Exception as error:
                            self.stats.callback_errors += 1
                            self.stats.error = f"解码回调失败: {type(error).__name__}: {error}"
            elif res == 0:
                # 非阻塞读取；可被stop立即唤醒，不忙等。
                self._stop_event.wait(0.005)
                continue
            elif res < 0:
                # 出错或设备断开
                break

    def stop(self) -> None:
        self._stop_event.set()
        # 先等读取线程退出，禁止关闭另一个线程仍在使用的pcap句柄。
        for thread in self._threads:
            thread.join(timeout=2)
        if any(thread.is_alive() for thread in self._threads):
            self.stats.error = "网卡线程未退出，保留句柄避免并发释放"
            return
        lib = self._pcap_lib
        for handle in self._handles:
            try:
                if lib and handle:
                    lib.pcap_close(handle)
            except Exception:
                pass
        self._handles.clear()
        self._threads.clear()
        for writer in self._writers:
            writer.close()
        self._writers.clear()
        self.stats.running = False

    def describe(self) -> str:
        if not self.stats.running:
            return "Npcap 嗅探器已停止"
        return f"Npcap 嗅探器运行中 · 监听 {self.stats.active_devices} 个网卡 · 捕获 {self.stats.packets_captured} 个包 ({self.stats.bytes_captured // 1024} KB)"
