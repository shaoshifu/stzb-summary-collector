"""纯网络旁路概要战报采集核心（免 Root、零内存注入、不采集详细战报）。"""
from __future__ import annotations

import logging
import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable

from .database import Database
from .dedup_index import load_sealed_ids
from .devices import choose_device, discover_devices, find_adb
from .mappings import MappingBundle, load_mappings
from .network_decoder import StzbNetworkDecoder
from .npcap import detect_npcap
from .parser import BattleData, parse_profile_entry
from .paths import app_data_dir, detect_source_root
from .sniffer import NpcapSniffer
from .storage_policy import CompactCaptureStore
from .winput import CREATE_NO_WINDOW, FastTouchChannel, ScrollEngine

CAUGHT_UP_DUPLICATE_LIMIT = 100
CAUGHT_UP_TEXT = "已追平至既有战报"
STOP_REASON_TEXT = {
    "caught_up": CAUGHT_UP_TEXT,
    "duration": "定时采集完成",
    "manual": "已手动停止",
    "component_not_ready": "Npcap 组件未就绪",
    "device_not_ready": "未找到在线模拟器",
    "network_start_failed": "网络监听启动失败",
    "unrecoverable_error": "采集异常结束",
}


@dataclass
class CollectorOptions:
    serial: str = ""
    adb_path: str = ""
    duration_seconds: int = 0  # 0 = run until stopped / caught up
    interval_seconds: float = 0.5
    auto_scroll: bool = True
    manual_mode: bool = False
    scroll_every_n_rounds: int = 1
    stop_when_caught_up: bool = True
    channel_mode: str = "network"  # 仅保留 network 纯旁路概要通道
    summary_only: bool = True
    auto_fetch_details: bool = False
    storage_mode: str = "compact"
    network_bpf_filter: str = "tcp port 8001"
    dump_pcap: bool | None = False


@dataclass
class CaughtUpProgress:
    """连续确认收到 100 封不同 ID 的既有概要后才判定追平。"""

    duplicate_count: int = 0
    confirmed_ids: set[str] = field(default_factory=set)
    observed_ids: set[str] = field(default_factory=set)

    def reset(self, *, new_session: bool = False) -> None:
        self.duplicate_count = 0
        self.confirmed_ids.clear()
        if new_session:
            self.observed_ids.clear()

    def observe(
        self,
        report_ids,
        committed_ids: set[str],
        *,
        read_ok: bool = True,
        pending_new: bool = False,
    ) -> None:
        if not read_ok:
            self.reset()
            return
        ids = list(
            dict.fromkeys(str(bid).strip() for bid in report_ids if bid and str(bid).strip())
        )
        fresh_ids = [bid for bid in ids if bid not in self.observed_ids]
        self.observed_ids.update(ids)
        if pending_new or any(bid not in committed_ids for bid in ids):
            self.reset()
            return
        for bid in fresh_ids:
            self.confirmed_ids.add(bid)
            self.duplicate_count += 1


def advance_list_progress(
    stagnant_rounds: int,
    scrolls_since_change: int,
    key_count: int,
    high_water: int,
    captured_any: bool,
    scrolled: bool,
) -> tuple[int, int, int]:
    scrolls = scrolls_since_change + (1 if scrolled else 0)
    if key_count > high_water or captured_any:
        return 0, 0, max(key_count, high_water)
    return stagnant_rounds + 1, scrolls, high_water


def caught_up_reached(
    stagnant_rounds: int,
    scrolls_since_change: int,
    read_ok: bool,
    options: CollectorOptions,
    entry_count: int,
) -> bool:
    return bool(
        options.stop_when_caught_up
        and read_ok
        and entry_count > 0
        and stagnant_rounds >= CAUGHT_UP_DUPLICATE_LIMIT
    )


class LiveCollector:
    """纯 Npcap 网络旁路概要战报采集器（不读取内存，不抓取详情）。"""

    def __init__(
        self,
        db: Database,
        source_root: Path | None = None,
        options: CollectorOptions | None = None,
        mappings: MappingBundle | None = None,
    ):
        self.db = db
        self.source_root = source_root or detect_source_root()
        self.options = options or CollectorOptions()
        if self.options.channel_mode != "network":
            raise ValueError("概要采集器仅支持纯网络旁路通道 (channel_mode='network')")
        self.options.summary_only = True
        self.options.auto_fetch_details = False
        if self.options.storage_mode not in ("compact", "full"):
            raise ValueError("无效存储模式")
        self.mappings = mappings or load_mappings(self.source_root)
        self.adb_bin = "" if self.options.manual_mode else find_adb(self.options.adb_path)

        self._compact_store: CompactCaptureStore | None = None
        self._rescan_ids: set[str] = set()
        self._transient_scan_ids: set[str] = set()
        self._scroll_engine: ScrollEngine | None = None
        self._fast_touch: FastTouchChannel | None = None
        self._sniffer: NpcapSniffer | None = None
        self._network_decoder: StzbNetworkDecoder | None = None
        self._network_reports: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=8192)
        self._caught_up_progress = CaughtUpProgress()
        self._caught_up_queue_drops = 0
        self._db_write_lock = threading.RLock()

        self.running: bool = False
        self._stop_requested: bool = False
        self.stop_reason: str = ""
        self.start_time: float = 0.0
        self.sealed_ids: set[str] = set()
        self.sealing_known: bool = False
        self.game_package: str = ""

        self.on_status: Callable[[str, bool], None] | None = None
        self.on_log: Callable[[str, str], None] | None = None
        self.on_metrics: Callable[[dict[str, Any]], None] | None = None
        self.on_battle_captured: Callable[[dict[str, Any]], None] | None = None

        self.metrics: dict[str, Any] = {
            "rounds": 0,
            "total_captured": 0,
            "strict_captured": 0,
            "elapsed_seconds": 0,
            "status": "idle",
        }

    def _storage(self) -> CompactCaptureStore:
        if self._compact_store is None:
            self._compact_store = CompactCaptureStore(self.db)
            self._rescan_ids.update(self._compact_store.pending_ids())
        return self._compact_store

    def _is_manual_mode(self) -> bool:
        return bool(getattr(self.options, "manual_mode", False))

    def _wants_profile(self, entry: dict[str, Any], known_ids: set[str]) -> bool:
        bid = str(entry.get("key") or "").strip()
        if not bid:
            return False
        store = self._storage()
        if self.options.storage_mode == "compact":
            if bid in self._rescan_ids:
                return store.eligible(entry)
            if bid not in known_ids:
                return True
        elif bid in self._rescan_ids:
            return True
        return bid not in known_ids

    def _store_profiles(self, prepared: list[tuple[BattleData, dict[str, Any]]]):
        with self._db_write_lock:
            if self.options.storage_mode == "full":
                store = self._storage()
                compact = [(b, e) for b, e in prepared if b.battle_id in self._rescan_ids]
                ordinary = [(b, e) for b, e in prepared if b.battle_id not in self._rescan_ids]
                errors = self.db.upsert_battles_batch(ordinary, verified_entry=True)
                ce, ct = (
                    store.store_batch(compact, force_full=True, verified_entry=True)
                    if compact
                    else ({}, {})
                )
                errors.update(ce)
                return errors, {**{b.battle_id: "full" for b, _ in ordinary}, **ct}
            return self._storage().store_batch(prepared, verified_entry=True)

    def _commit_profile_side_effects(
        self,
        prepared: list[tuple[BattleData, dict[str, Any]]],
        known_ids: set[str],
        tiers: dict[str, str],
    ) -> list[tuple[BattleData, str]]:
        committed: list[tuple[BattleData, str]] = []
        manual = self._is_manual_mode()
        for battle, _entry in prepared:
            bid = str(battle.battle_id)
            tier = tiers.get(bid, "full")
            self.metrics["storage_" + tier] = self.metrics.get("storage_" + tier, 0) + 1
            if tier != "full":
                self.log(
                    f"精简保存 {bid}："
                    + {
                        "light": "轻摘要（非主力）",
                        "review": "待核验（正文短期暂存）",
                        "receipt": "NPC/AI 仅记录指纹",
                        "protected": "已有历史证据保护，未覆盖",
                    }.get(tier, tier),
                    "info",
                )
            if tier in ("light", "review", "receipt"):
                self._rescan_ids.add(bid)
            else:
                self._rescan_ids.discard(bid)
            if tier == "receipt":
                self._transient_scan_ids.add(bid)
                committed.append((battle, tier))
                continue
            was_known = bid in known_ids
            known_ids.add(bid)
            self.metrics["total_captured"] = self.metrics.get("total_captured", 0) + int(not was_known)
            if battle.is_strict_qualify and not was_known:
                self.metrics["strict_captured"] = self.metrics.get("strict_captured", 0) + 1
            if manual and not was_known:
                self.metrics["manual_summaries"] = self.metrics.get("manual_summaries", 0) + 1
            self.log(
                f"[网络概要] {bid} 保存={tier} ({battle.attack_name} vs {battle.defend_name}) [{battle.result_name}]",
                "success",
            )
            if self.on_battle_captured:
                self.on_battle_captured(
                    {
                        "battle_id": battle.battle_id,
                        "time_text": battle.time_text,
                        "wid_name": battle.wid_name,
                        "result_name": battle.result_name,
                        "attack_team": battle.attack_side.team_name if battle.attack_side else battle.attack_name,
                        "defend_team": battle.defend_side.team_name if battle.defend_side else battle.defend_name,
                        "attack_troops": battle.attack_hp,
                        "defend_troops": battle.defend_hp,
                        "is_strict_qualify": battle.is_strict_qualify,
                    }
                )
            committed.append((battle, tier))
        self.metrics["database_total"] = len(known_ids)
        return committed

    def _ingest_summary_batch(self, entries: list[dict[str, Any]], known_ids: set[str]) -> int:
        prepared: list[tuple[BattleData, dict[str, Any]]] = []
        sim_known = set(known_ids)
        for entry in entries:
            bid = str(entry.get("key") or "").strip()
            if not bid or bid in self.sealed_ids:
                continue
            if not self._wants_profile(entry, sim_known):
                continue
            try:
                battle = parse_profile_entry(entry, self.mappings, source_name="npcap_network_sniffer")
            except Exception as ex:
                self.log(f"网络概要 {bid} 解析异常: {ex}", "warn")
                continue
            if not battle:
                continue
            prepared.append((battle, entry))
            sim_known.add(bid)
        if not prepared:
            return 0
        errors, tiers = self._store_profiles(prepared)
        good = [(b, e) for b, e in prepared if str(b.battle_id) not in errors]
        if good:
            self._commit_profile_side_effects(good, known_ids, tiers)
            self.update_metrics()
        return len(good)

    def _ingest_network_report(self, entry: dict[str, Any], known_ids: set[str]) -> bool:
        bid = str(entry.get("key") or "").strip()
        if not bid or bid in self.sealed_ids:
            return False
        data = entry.get("data", {})
        if isinstance(data, dict) and data.get("report"):
            self.metrics["detail_frames_ignored"] = self.metrics.get("detail_frames_ignored", 0) + 1
            return False
        if not self._wants_profile(entry, known_ids):
            return False
        try:
            battle = parse_profile_entry(entry, self.mappings, source_name="npcap_network_sniffer")
            if not battle:
                return False
            errors, tiers = self._store_profiles([(battle, entry)])
            if bid in errors:
                return False
            self._commit_profile_side_effects([(battle, entry)], known_ids, tiers)
            self.update_metrics()
            return True
        except Exception as ex:
            self.log(f"网络概要 {bid} 解析异常: {ex}", "warn")
            return False

    def _queue_network_report(self, entry: dict[str, Any]) -> None:
        try:
            self._network_reports.put_nowait(entry)
        except queue.Full:
            drops = self.metrics.get("network_queue_drops", 0) + 1
            self.metrics["network_queue_drops"] = drops
            if drops in (1, 10, 50) or drops % 100 == 0:
                self.log(f"⚠️ 网络接收队列已满，累计丢弃 {drops} 帧（建议略放慢滑屏速度）", "warn")

    def _drain_network_reports(self, known_ids: set[str]) -> None:
        batch: list[dict[str, Any]] = []
        for _ in range(1024):
            try:
                batch.append(self._network_reports.get_nowait())
            except queue.Empty:
                break
        if batch:
            ingest_fn = getattr(self._ingest_network_report, "__func__", None)
            can_batch = (
                "_ingest_network_report" not in self.__dict__
                and ingest_fn is LiveCollector._ingest_network_report
            )
            if not can_batch:
                for entry in batch:
                    bid = str(entry.get("key") or "").strip()
                    data = entry.get("data")
                    if isinstance(data, dict) and not data.get("report"):
                        self._caught_up_progress.observe(
                            [bid] if bid else [],
                            known_ids,
                            read_ok=bool(bid),
                            pending_new=bool(bid and self._wants_profile(entry, known_ids)),
                        )
                    if self._ingest_network_report(entry, known_ids):
                        self.metrics["network_committed"] = self.metrics.get("network_committed", 0) + 1
            else:
                summaries: list[dict[str, Any]] = []
                sim_known = set(known_ids)
                for entry in batch:
                    bid = str(entry.get("key") or "").strip()
                    data = entry.get("data")
                    if isinstance(data, dict) and data.get("report"):
                        self.metrics["detail_frames_ignored"] = (
                            self.metrics.get("detail_frames_ignored", 0) + 1
                        )
                        continue
                    is_new_wanted = bool(bid and self._wants_profile(entry, sim_known))
                    self._caught_up_progress.observe(
                        [bid] if bid else [],
                        sim_known,
                        read_ok=bool(bid),
                        pending_new=is_new_wanted,
                    )
                    if bid and bid not in self.sealed_ids:
                        sim_known.add(bid)
                    summaries.append(entry)
                if summaries:
                    committed_sum = self._ingest_summary_batch(summaries, known_ids)
                    if committed_sum:
                        self.metrics["network_committed"] = (
                            self.metrics.get("network_committed", 0) + committed_sum
                        )
        drops = self.metrics.get("network_queue_drops", 0)
        if drops != self._caught_up_queue_drops:
            self._caught_up_progress.reset()
            self._caught_up_queue_drops = drops
        self.metrics["caught_up_duplicates"] = self._caught_up_progress.duplicate_count

    def _wait_for_device_and_game(self, timeout_seconds: int = 15, poll_seconds: float = 2.0) -> int:
        deadline = time.monotonic() + timeout_seconds
        last_note = ""
        while time.monotonic() < deadline:
            if self._stop_requested:
                return 0
            try:
                devices = discover_devices(self.adb_bin)
                selected, note = choose_device(devices, self.options.serial)
                dev_res = selected
            except Exception as ex:
                dev_res = None
                note = f"ADB 探测异常: {ex}"
            if dev_res is not None:
                if int(dev_res.get("game_pid") or 0):
                    self.options.serial = dev_res["serial"]
                    self.game_package = dev_res.get("game_package") or self.game_package
                    self.log(
                        f"已选择模拟器 {self.options.serial} / PID {dev_res['game_pid']} / 包名 {self.game_package or '待确认'}",
                        "info",
                    )
                    return int(dev_res["game_pid"])
                note = note or "模拟器已连接，等待率土之滨游戏进程启动..."
            else:
                note = note or "等待在线模拟器；多开时请在界面选择目标设备。"
            if note != last_note:
                self.log(f"⏳ {note}", "warn")
                self.set_status(note, True)
                last_note = note
            for _ in range(int(poll_seconds * 10)):
                if self._stop_requested:
                    return 0
                time.sleep(0.1)
        return 0

    def _ensure_scroll_engine(self) -> ScrollEngine:
        if self._scroll_engine is None:
            self._scroll_engine = ScrollEngine(self.adb_bin, self.options.serial, log=self.log)
            self.log(f"⚡ 下翻通道就绪: {self._scroll_engine.describe()}", "info")
        return self._scroll_engine

    def _swipe_list_down(self) -> None:
        """纯列表下翻（y=430 -> y=140，绝不执行任何点击）。"""
        fast_touch = getattr(self, "_fast_touch", None)
        if (
            fast_touch is not None
            and getattr(fast_touch, "_use_evdev", False)
            and type(self)._ensure_scroll_engine is LiveCollector._ensure_scroll_engine
        ):
            try:
                if fast_touch.swipe(480, 430, 480, 140, duration_ms=150, steps=9):
                    self.metrics["scroll_channel"] = fast_touch.describe()
                    return
            except Exception:
                pass
        try:
            self._ensure_scroll_engine().scroll()
        except Exception as exc:
            self.log(f"滑动列表异常: {exc}", "warn")

    def log(self, msg: str, level: str = "info") -> None:
        try:
            log_dir = self.db.path.parent / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            line = f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{level}\t{msg}"
            handler = getattr(self, "_compact_log_handler", None)
            if handler is None:
                handler = RotatingFileHandler(
                    log_dir / "compact_capture.log",
                    maxBytes=4 * 1024 * 1024,
                    backupCount=2,
                    encoding="utf-8",
                    delay=True,
                )
                self._compact_log_handler = handler
            handler.emit(logging.LogRecord("compact", logging.INFO, "", 0, line, (), None))
            handler.close()
        except OSError:
            pass
        if self.on_log:
            self.on_log(msg, level)

    def set_status(self, status: str, running: bool) -> None:
        self.metrics["status"] = status
        if self.on_status:
            self.on_status(status, running)

    def update_metrics(self) -> None:
        if self.running and self.start_time > 0:
            self.metrics["elapsed_seconds"] = int(time.monotonic() - self.start_time)
        if self.on_metrics:
            self.on_metrics(self.metrics)

    def request_stop(self) -> None:
        self._stop_requested = True
        self.log("🛑 收到停止指令，正在保存剩余概要战报...", "warn")

    def run(self) -> None:
        self.running = True
        self._stop_requested = False
        self.stop_reason = ""
        self.start_time = time.monotonic()
        self._caught_up_progress.reset(new_session=True)
        self._caught_up_queue_drops = 0
        self.db.initialize()

        manual = self._is_manual_mode()
        if not manual and not self.adb_bin:
            self.adb_bin = find_adb(self.options.adb_path)

        known_ids: set[str] = set()
        with self.db.connect() as conn:
            for row in conn.execute("SELECT battle_id FROM battle"):
                known_ids.add(str(row[0]))
        self.metrics = {
            "rounds": 0,
            "total_captured": 0,
            "strict_captured": 0,
            "network_committed": 0,
            "database_total": len(known_ids),
            "elapsed_seconds": 0,
            "status": "running",
        }
        try:
            self.sealed_ids = load_sealed_ids(self.source_root)
            self.sealing_known = True
            self.db.set_sealed_ids(self.sealed_ids)
            self.log(f"🔒 已加载封存集保护: {len(self.sealed_ids)} 场", "info")
        except (OSError, ValueError):
            self.sealed_ids = set()
            self.sealing_known = False

        if manual:
            self.log("✋ 启动纯手动概要采集：零 ADB 介入 / Npcap 纯旁路监听（手动滑屏即录概要）", "info")
        else:
            self.log("🌐 启动纯网络自动概要采集：Npcap 旁路嗅探 + 列表极速自动下翻（不点开战报详情）", "info")

        npc = detect_npcap()
        self.log(
            f"Npcap 诊断：installed={npc.installed} service_running={npc.service_running} "
            f"devices={npc.device_count} version={npc.version or '?'}; {npc.detail}",
            "info",
        )
        if not npc.ready:
            self.running = False
            self.stop_reason = "component_not_ready"
            self.log("网络通道未启动：" + npc.detail, "error")
            self.set_status("Npcap 未就绪，请先安装或启动 Npcap 驱动", False)
            return

        if self.options.auto_scroll and not manual:
            if not self._wait_for_device_and_game(timeout_seconds=15):
                self.running = False
                self.stop_reason = "device_not_ready"
                self.set_status("自动下翻需要在线游戏设备，可关闭自动下翻或切换手动采集模式", False)
                return
            if self.options.serial and self.adb_bin:
                self._fast_touch = FastTouchChannel(self.adb_bin, self.options.serial, log=self.log)
                self._fast_touch.probe()
                self.metrics["scroll_channel"] = self._fast_touch.describe()

        emit_repeats = (not manual) or bool(self.options.stop_when_caught_up)
        self._network_decoder = StzbNetworkDecoder(
            on_report_found=self._queue_network_report,
            emit_repeated_summaries=emit_repeats,
        )
        capture_dir = app_data_dir() / "captures"
        use_pcap = (
            self.options.storage_mode == "full"
            if self.options.dump_pcap is None
            else bool(self.options.dump_pcap)
        )
        bpf_filter = str(self.options.network_bpf_filter or "tcp port 8001")
        self._sniffer = NpcapSniffer(
            filter_exp=bpf_filter,
            dump_dir=capture_dir if use_pcap else None,
        )
        self.log(
            f"精简概要采集（过滤={bpf_filter}）：实时解包概要战报，不保存 PCAP 与详情原文",
            "info",
        )
        self._sniffer.on_packet_with_linktype = (
            lambda pkt, linktype: self._network_decoder.process_raw_packet(pkt, linktype=linktype)
        )
        try:
            if not self._sniffer.start():
                self.stop_reason = "network_start_failed"
                self.set_status(f"网络监听启动失败: {self._sniffer.stats.error}", False)
                return
            self.log(
                f"🌐 网络嗅探已启动：并发监听 {self._sniffer.stats.active_devices} 个网卡，等待概要战报流...",
                "info",
            )
            if self.options.stop_when_caught_up and not manual:
                self.log("追平停止已开启：连续确认收到 100 封已收录概要后自动停止。", "info")

            limit = self.options.duration_seconds
            last_log = 0.0
            decode_logged = False
            while not self._stop_requested:
                elapsed = time.monotonic() - self.start_time
                if limit and elapsed >= limit:
                    self.stop_reason = "duration"
                    break
                self.metrics["rounds"] += 1
                self._drain_network_reports(known_ids)
                if self._network_reports.empty() and caught_up_reached(
                    self._caught_up_progress.duplicate_count,
                    0,
                    True,
                    self.options,
                    len(self._caught_up_progress.confirmed_ids),
                ):
                    self.stop_reason = "caught_up"
                    break
                if (
                    self.options.auto_scroll
                    and not manual
                    and self.metrics["rounds"] % max(1, self.options.scroll_every_n_rounds) == 0
                ):
                    self._swipe_list_down()

                self.metrics["npcap_packets"] = self._sniffer.stats.packets_captured
                self.metrics["npcap_bytes"] = self._sniffer.stats.bytes_captured
                committed = self.metrics.get("network_committed", 0)
                diag = self._network_decoder.diagnostics()
                self.metrics["network_decode"] = diag

                if manual:
                    status_text = f"手动概要采集中：包 {self._sniffer.stats.packets_captured} · 已录 {committed} 场"
                else:
                    status_text = f"自动概要采集中：包 {self._sniffer.stats.packets_captured} · 已录 {committed} 场"
                    if self.options.stop_when_caught_up:
                        status_text += f" · 重复确认 {self._caught_up_progress.duplicate_count}/100"
                self.set_status(status_text, True)

                if elapsed - last_log >= 10:
                    drops = self.metrics.get("network_queue_drops", 0)
                    drop_note = f"，队列丢包={drops}" if drops else ""
                    self.log(
                        f"🌐 网络监控：捕获TCP包={self._sniffer.stats.packets_captured}，解包概要={diag.get('reports_decoded', 0)}，成功入库={committed} 场{drop_note}",
                        "info",
                    )
                    last_log = elapsed
                if not decode_logged and diag.get("reports_decoded", 0) > 0:
                    decode_logged = True
                    self.log(
                        f"🎉 成功解包概要战报！累计解包 {diag.get('reports_decoded')} 份并实时入库！",
                        "success",
                    )
                self.update_metrics()

                sleep_interval = 0.03 if manual else max(0.08, self.options.interval_seconds)
                deadline = time.monotonic() + sleep_interval
                while not self._stop_requested and time.monotonic() < deadline:
                    time.sleep(min(0.03, sleep_interval))
        except Exception as error:
            self.stop_reason = (
                self.stop_reason if self.stop_reason not in ("", "manual") else "unrecoverable_error"
            )
            self.log(f"概要采集异常结束：{type(error).__name__}；不自动重启。", "error")
            raise
        finally:
            if self._sniffer:
                self._sniffer.stop()
            self._drain_network_reports(known_ids)
            if self._fast_touch is not None:
                self._fast_touch.close()
                self._fast_touch = None
            if self._scroll_engine:
                self._scroll_engine.close()
                self._scroll_engine = None
            self._sniffer = None
            self.running = False
            self.stop_reason = self.stop_reason or "manual"
            self.metrics["stop_reason"] = self.stop_reason
            committed = self.metrics.get("network_committed", 0)
            text = (
                f"{CAUGHT_UP_TEXT}：本次保存 {committed} 场"
                if self.stop_reason == "caught_up"
                else f"概要采集结束：本次入库 {committed} 场 [结束原因={self.stop_reason}]"
            )
            self.log(text, "info" if committed else "warn")
            self.set_status(text, False)
            self.update_metrics()
