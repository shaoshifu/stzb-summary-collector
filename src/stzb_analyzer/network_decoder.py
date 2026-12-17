"""有界的 TCP 概要战报解码器（仅提取 0x005c 概要，忽略详细战报帧）。

只验证流中的完整 zlib 成员，或 4 字节大端长度 + 4 字节命令号 + zlib/JSON 载荷。
不解密、不解析 IPv6、不重组 IP 分片，也不处理或入库详细战报原文。
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import threading
import time
import zlib
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable


StreamKey = tuple[bytes, int, bytes, int]


@dataclass(slots=True)
class StreamBuffer:
    """单向 TCP 连续区及有限乱序区，next_seq 使用展开后的序号。"""

    buffer: bytearray = field(default_factory=bytearray)
    last_seen: float = 0.0
    next_seq: int = 0
    syn_seq: int | None = None
    pending: dict[int, bytes] = field(default_factory=dict)
    fin_seq: int | None = None
    inflater: Any = None
    zoutput: bytearray = field(default_factory=bytearray)
    zinput: int = 0

    def retained_bytes(self) -> int:
        return len(self.buffer) + len(self.zoutput) + sum(map(len, self.pending.values()))


class StzbNetworkDecoder:
    """严格链路解析、有限 TCP 重组和概要战报 JSON 提取。"""

    def __init__(
        self,
        on_report_found: Callable[[dict[str, Any]], None] | None = None,
        *,
        emit_repeated_summaries: bool = False,
    ):
        self.on_report_found = on_report_found
        self.emit_repeated_summaries = emit_repeated_summaries
        self.streams: dict[StreamKey, StreamBuffer] = {}
        self.reports_decoded = 0
        self.json_packets_found = 0
        self.zlib_decompress_count = 0
        self._lock = threading.Lock()
        self._counts: Counter[str] = Counter()
        self._max_stream_buffer = 4 * 1024 * 1024
        self._max_total_buffer = 16 * 1024 * 1024
        self._max_streams = 128
        self._max_pending_segments = 128
        self._max_gap = 1024 * 1024
        self._max_frame = 1024 * 1024
        self._max_zlib_input = 1024 * 1024
        self._max_decompressed = 2 * 1024 * 1024
        self._stream_ttl = 300.0
        self._bid_ttl = 3600.0
        self._max_known_bids = 10000
        self._max_bid_cache_bytes = 2 * 1024 * 1024
        self._known_bid_bytes = 0
        self._known_bids: OrderedDict[str, float] = OrderedDict()

    def diagnostics(self) -> dict[str, int]:
        """仅计数的线程安全快照；不包含 IP、端口或原始载荷。"""
        with self._lock:
            result = {
                key: self._counts[key]
                for key in (
                    "packets_seen",
                    "invalid_packets",
                    "unsupported_linktypes",
                    "ip_fragments",
                    "tcp_payloads",
                    "tcp_payload_bytes",
                    "tcp_retransmissions",
                    "tcp_out_of_order",
                    "streams_expired",
                    "streams_evicted",
                    "resource_drops",
                    "zlib_invalid",
                    "zlib_oversize",
                    "candidate_frames",
                    "callback_errors",
                    "tls_records",
                    "detail_frames_ignored",
                )
            }
            result.update(
                zlib_complete=self.zlib_decompress_count,
                json_packets_found=self.json_packets_found,
                reports_decoded=self.reports_decoded,
                active_streams=len(self.streams),
                buffered_bytes=self._retained_bytes(),
                known_bids=len(self._known_bids),
                known_bid_bytes=self._known_bid_bytes,
            )
            return result

    def process_raw_packet(self, data: bytes, linktype: int = 1) -> list[dict[str, Any]]:
        """按声明的 linktype 解析 IPv4/TCP 载荷并提取概要战报。"""
        with self._lock:
            self._counts["packets_seen"] += 1
            now = time.monotonic()
            self._cleanup_idle_streams(now)
            segment = self._parse_packet(data, linktype)
            extracted = []
            if segment is not None:
                key, seq, flags, payload = segment
                extracted = self._feed_stream(key, seq, flags, payload, now)
        for report in extracted:
            if self.on_report_found:
                try:
                    self.on_report_found(report)
                except Exception:
                    with self._lock:
                        self._counts["callback_errors"] += 1
        return extracted

    def _parse_packet(self, data: bytes, linktype: int):
        def invalid():
            self._counts["invalid_packets"] += 1
            return None

        if linktype == 1:
            if len(data) < 14:
                return invalid()
            offset, protocol = 14, struct.unpack_from("!H", data, 12)[0]
            tags = 0
            while protocol in (0x8100, 0x88A8, 0x9100):
                if tags >= 4 or len(data) < offset + 4:
                    return invalid()
                protocol = struct.unpack_from("!H", data, offset + 2)[0]
                offset += 4
                tags += 1
            if protocol != 0x0800:
                return None
        elif linktype in (0, 108):
            if len(data) < 4:
                return invalid()
            families = (
                (struct.unpack_from("!I", data)[0],)
                if linktype == 108
                else (struct.unpack_from("<I", data)[0], struct.unpack_from(">I", data)[0])
            )
            if 2 not in families:
                return None
            offset = 4
        elif linktype in (12, 101, 228):
            offset = 0
        else:
            self._counts["unsupported_linktypes"] += 1
            return None
        if len(data) < offset + 20 or data[offset] >> 4 != 4:
            return invalid()
        ihl = (data[offset] & 15) * 4
        total = struct.unpack_from("!H", data, offset + 2)[0]
        if ihl < 20 or total < ihl or offset + total > len(data):
            return invalid()
        fragment = struct.unpack_from("!H", data, offset + 6)[0]
        if fragment & 0x3FFF:
            self._counts["ip_fragments"] += 1
            return None
        if fragment & 0x8000:
            return invalid()
        if data[offset + 9] != 6:
            return None
        tcp = offset + ihl
        end = offset + total
        if tcp + 20 > end:
            return invalid()
        sport, dport, seq = struct.unpack_from("!HHI", data, tcp)
        header = (data[tcp + 12] >> 4) * 4
        if header < 20 or tcp + header > end:
            return invalid()
        flags = data[tcp + 13]
        key = (data[offset + 12 : offset + 16], sport, data[offset + 16 : offset + 20], dport)
        payload = data[tcp + header : end]
        if payload:
            self._counts["tcp_payloads"] += 1
            self._counts["tcp_payload_bytes"] += len(payload)
            if payload[:3] in (b"\x16\x03\x01", b"\x16\x03\x03", b"\x17\x03\x03"):
                self._counts["tls_records"] += 1
        return key, seq, flags, payload

    def _retained_bytes(self) -> int:
        return sum(stream.retained_bytes() for stream in self.streams.values())

    def _drop_stream(self, key: StreamKey) -> None:
        self.streams.pop(key, None)
        self._counts["resource_drops"] += 1

    def _feed_stream(
        self, key: StreamKey, seq: int, flags: int, payload: bytes, now: float
    ) -> list[dict[str, Any]]:
        if flags & 4:
            self.streams.pop(key, None)
            return []
        stream = self.streams.get(key)
        if flags & 2:
            if stream is not None and stream.syn_seq != seq:
                self.streams.pop(key, None)
                stream = None
        if stream is None:
            if not payload and not flags & 2:
                return []
            while len(self.streams) >= self._max_streams:
                oldest = min(self.streams, key=lambda k: self.streams[k].last_seen)
                del self.streams[oldest]
                self._counts["streams_evicted"] += 1
            stream = StreamBuffer(
                last_seen=now,
                next_seq=(seq + bool(flags & 2)) & 0xFFFFFFFF,
                syn_seq=seq if flags & 2 else None,
            )
            self.streams[key] = stream
        stream.last_seen = now
        wire_seq = (seq + bool(flags & 2)) & 0xFFFFFFFF
        delta = ((wire_seq - stream.next_seq + 0x80000000) & 0xFFFFFFFF) - 0x80000000
        start = stream.next_seq + delta
        if flags & 1:
            stream.fin_seq = start + len(payload)
        if payload:
            if delta < 0:
                self._counts["tcp_retransmissions"] += 1
                payload = payload[min(-delta, len(payload)) :]
                start = stream.next_seq
            if payload:
                if start > stream.next_seq:
                    self._counts["tcp_out_of_order"] += 1
                    if start - stream.next_seq > self._max_gap:
                        self._drop_stream(key)
                        return []
                if start in stream.pending:
                    self._counts["tcp_retransmissions"] += 1
                    previous = stream.pending[start]
                    if len(payload) > len(previous):
                        stream.pending[start] = previous + payload[len(previous) :]
                else:
                    stream.pending[start] = payload
        if (
            len(stream.pending) > self._max_pending_segments
            or stream.retained_bytes() > self._max_stream_buffer
            or self._retained_bytes() > self._max_total_buffer
        ):
            self._drop_stream(key)
            return []
        for position in sorted(stream.pending):
            if position > stream.next_seq:
                break
            chunk = stream.pending.pop(position)
            trim = stream.next_seq - position
            if trim < len(chunk):
                stream.buffer.extend(chunk[trim:])
                stream.next_seq = position + len(chunk)
        reports = self._scan_candidates(stream)
        if (
            stream.retained_bytes() > self._max_stream_buffer
            or self._retained_bytes() > self._max_total_buffer
        ):
            self._drop_stream(key)
        elif stream.fin_seq is not None and stream.next_seq >= stream.fin_seq:
            self.streams.pop(key, None)
        return reports

    @staticmethod
    def _zlib_header(data: bytes | bytearray) -> bool:
        return (
            len(data) >= 2
            and data[0] & 15 == 8
            and data[0] >> 4 <= 7
            and ((data[0] << 8) | data[1]) % 31 == 0
        )

    def _scan_candidates(self, stream: StreamBuffer) -> list[dict[str, Any]]:
        reports: list[dict[str, Any]] = []
        buf = stream.buffer
        while buf or stream.inflater is not None:
            if stream.inflater is not None or self._zlib_header(buf):
                if stream.inflater is None:
                    stream.inflater = zlib.decompressobj()
                    stream.zinput = 0
                if not buf:
                    break
                try:
                    compressed = bytes(buf)
                    output_budget = min(
                        self._max_decompressed - len(stream.zoutput),
                        self._max_stream_buffer - stream.retained_bytes() + len(buf),
                        self._max_total_buffer - self._retained_bytes() + len(buf),
                    )
                    if output_budget < 0:
                        self._counts["resource_drops"] += 1
                        self._reset_inflater(stream)
                        buf.clear()
                        break
                    output = stream.inflater.decompress(compressed, output_budget + 1)
                    if len(output) > output_budget:
                        self._counts["zlib_oversize"] += 1
                        self._reset_inflater(stream)
                        buf.clear()
                        break
                    used = len(compressed) - len(stream.inflater.unused_data)
                    stream.zinput += used
                    if stream.zinput > self._max_zlib_input:
                        self._counts["zlib_oversize"] += 1
                        self._reset_inflater(stream)
                        buf.clear()
                        break
                    del buf[:used]
                    stream.zoutput.extend(output)
                    if not stream.inflater.eof:
                        break
                    self.zlib_decompress_count += 1
                    reports.extend(self._parse_json_reports(bytes(stream.zoutput)))
                    self._reset_inflater(stream)
                    continue
                except zlib.error:
                    self._counts["zlib_invalid"] += 1
                    self._reset_inflater(stream)
                    skip = 1
                    while skip + 1 < len(buf) and not self._zlib_header(buf[skip : skip + 2]):
                        skip += 1
                    del buf[:skip]
                    continue
            if len(buf) < 4:
                break
            length = struct.unpack_from("!I", buf)[0]
            consumed = False
            for total, p_end in ((4 + length, 4 + length), (length, length)):
                if 8 <= total <= self._max_frame and len(buf) >= total:
                    payload = bytes(buf[8:p_end])
                    rep = self._decode_payload(payload)
                    if rep:
                        del buf[:total]
                        self._counts["candidate_frames"] += 1
                        reports.extend(rep)
                        consumed = True
                        break
            if consumed:
                continue

            if 4 <= length <= self._max_frame and len(buf) >= 4 + length:
                del buf[: 4 + length]
                self._counts["candidate_frames"] += 1
                continue
            elif 8 <= length <= self._max_frame and len(buf) >= length:
                del buf[:length]
                self._counts["candidate_frames"] += 1
                continue
            elif 4 <= length <= self._max_frame:
                break

            skip = 1
            while len(buf) - skip >= 4:
                possible = struct.unpack_from("!I", buf, skip)[0]
                if 4 <= possible <= self._max_frame or self._zlib_header(buf[skip : skip + 2]):
                    break
                skip += 1
            del buf[:skip]
        return reports

    @staticmethod
    def _reset_inflater(stream: StreamBuffer) -> None:
        stream.inflater = None
        stream.zoutput.clear()
        stream.zinput = 0

    def _decode_payload(self, payload: bytes, cmd_id: int = 0) -> list[dict[str, Any]]:
        if not payload:
            return []
        if payload[:1] in (b"[", b"{"):
            if len(payload) <= self._max_decompressed:
                return self._parse_json_reports(payload)
            self._counts["zlib_oversize"] += 1
            return []
        for skip in range(0, min(32, len(payload) - 1)):
            if self._zlib_header(payload[skip : skip + 2]):
                compressed = payload[skip:]
                if len(compressed) > self._max_zlib_input:
                    self._counts["zlib_oversize"] += 1
                    continue
                try:
                    inflater = zlib.decompressobj()
                    output = inflater.decompress(compressed, self._max_decompressed + 1)
                    if len(output) > self._max_decompressed:
                        self._counts["zlib_oversize"] += 1
                    elif inflater.eof:
                        self.zlib_decompress_count += 1
                        rep = self._parse_json_reports(output)
                        if rep:
                            return rep
                    else:
                        self._counts["zlib_invalid"] += 1
                except zlib.error:
                    self._counts["zlib_invalid"] += 1
        return []

    def _parse_json_reports(self, data: bytes) -> list[dict[str, Any]]:
        if not data:
            return []
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = data.decode("gbk")
            except UnicodeDecodeError:
                return []
        try:
            parsed = json.loads(text)
        except (ValueError, RecursionError):
            try:
                fixed_text = re.sub(r'([{,]\s*)(\d+)(\s*:)', r'\1"\2"\3', text)
                parsed = json.loads(fixed_text)
            except Exception:
                return []
        self.json_packets_found += 1
        candidates: list[Any] = []
        stack = [(parsed, 0)]
        while stack:
            node, depth = stack.pop()
            if depth > 32:
                continue
            if isinstance(node, list):
                for elem in reversed(node):
                    stack.append((elem, depth + 1))
            elif isinstance(node, dict):
                if self._is_battle_dict(node):
                    candidates.append(node)
                else:
                    for v in node.values():
                        if isinstance(v, list):
                            for elem in reversed(v):
                                stack.append((elem, depth + 1))
                        elif isinstance(v, dict):
                            stack.append((v, depth + 1))
        reports: list[dict[str, Any]] = []
        for item in candidates:
            if isinstance(item, dict) and self._is_battle_dict(item):
                entry = self._normalize_report_dict(item)
                if entry:
                    reports.append(entry)
        return reports

    @staticmethod
    def _is_battle_dict(d: dict[str, Any]) -> bool:
        return (
            "battle_id" in d
            or "<battle_id>k__BackingField" in d
            or ("fight_type" in d and ("attack_name" in d or "defend_name" in d))
        )

    def _normalize_report_dict(self, raw_item: dict[str, Any]) -> dict[str, Any] | None:
        bid = str(
            raw_item.get("battle_id") or raw_item.get("<battle_id>k__BackingField") or ""
        ).strip()
        if not bid:
            return None
        # 纯概要模式：明确忽略任何详细战报帧 (report / brief_report)
        is_detail = "report" in raw_item or (
            "brief_report" in raw_item
            and "attack_all_hero_info" not in raw_item
            and "defend_all_hero_info" not in raw_item
        )
        if is_detail:
            self._counts["detail_frames_ignored"] += 1
            return None
        body = json.dumps(
            raw_item, sort_keys=True, ensure_ascii=True, separators=(",", ":")
        ).encode("ascii")
        cache_key = bid + ":" + hashlib.sha256(body).hexdigest()
        if cache_key in self._known_bids:
            if self.emit_repeated_summaries:
                return {"key": bid, "data": raw_item, "source": "npcap_network_sniffer"}
            return None
        bid_size = len(cache_key) * 4
        if bid_size <= self._max_bid_cache_bytes:
            self._known_bids[cache_key] = time.monotonic()
            self._known_bid_bytes += bid_size
            while (
                len(self._known_bids) > self._max_known_bids
                or self._known_bid_bytes > self._max_bid_cache_bytes
            ):
                old_bid, _ = self._known_bids.popitem(last=False)
                self._known_bid_bytes -= len(old_bid) * 4
        self.reports_decoded += 1
        return {"key": bid, "data": raw_item, "source": "npcap_network_sniffer"}

    def _cleanup_idle_streams(self, now: float) -> None:
        for key in [k for k, value in self.streams.items() if now - value.last_seen > self._stream_ttl]:
            del self.streams[key]
            self._counts["streams_expired"] += 1
        while self._known_bids:
            bid, timestamp = next(iter(self._known_bids.items()))
            if self._bid_ttl > 0 and now - timestamp <= self._bid_ttl:
                break
            del self._known_bids[bid]
            self._known_bid_bytes -= len(bid) * 4
