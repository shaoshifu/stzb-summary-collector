from __future__ import annotations

import json
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from stzb_analyzer.collector import CAUGHT_UP_TEXT, CollectorOptions, LiveCollector, caught_up_reached
from stzb_analyzer.database import Database
from stzb_analyzer.dedup_index import load_sealed_ids
from stzb_analyzer.mappings import MappingBundle, load_mappings
from stzb_analyzer.network_decoder import StzbNetworkDecoder
from stzb_analyzer.parser import parse_profile_entry
from stzb_analyzer.paths import bundled_source_root
from stzb_analyzer.storage_policy import CompactCaptureStore
from stzb_analyzer.ui.summary_collector_window import SummaryCollectorWindow


def _app() -> QApplication:
    inst = QApplication.instance()
    return inst if inst is not None else QApplication([])


def _eth_ipv4_tcp(payload: bytes, *, seq: int = 1000, sport: int = 8001, dport: int = 51000) -> bytes:
    eth = b"\x00\x11\x22\x33\x44\x55\x66\x77\x88\x99\xaa\xbb\x08\x00"
    tcp_hdr = struct.pack("!HHIIHHHH", sport, dport, seq, 1, (5 << 12) | 0x18, 65535, 0, 0)
    ip_total = 20 + len(tcp_hdr) + len(payload)
    ip_hdr = struct.pack(
        "!BBHHHBBH4s4s",
        0x45,
        0,
        ip_total,
        1,
        0,
        64,
        6,
        0,
        b"\x0a\x00\x00\x01",
        b"\x0a\x00\x00\x02",
    )
    return eth + ip_hdr + tcp_hdr + payload


def _summary_dict(bid: str = "800100", *, lv: int = 45, hp: int = 8000, awaken: int = 1) -> dict:
    aw = ";".join(f"0,{awaken},{awaken}" for _ in range(3)) + ";"
    return {
        "battle_id": bid,
        "time": 1797435000,
        "result": 1,
        "npc": 0,
        "is_ai": 0,
        "attack_name": "玩家甲",
        "defend_name": "玩家乙",
        "attack_advance": "0,0,0;" + aw,
        "defend_advance": aw + "0,0,0;",
        "attack_all_hero_info": ";".join(f"{100000 + i},{lv},{hp},5000,1" for i in (1, 2, 3)) + ";",
        "defend_all_hero_info": ";".join(f"{100000 + i},{lv},{hp},4000,1" for i in (4, 5, 6)) + ";",
    }


class SummaryPackageHygieneTests(unittest.TestCase):
    def test_no_memory_or_detail_modules_or_assets(self):
        root = Path(__file__).resolve().parents[1]
        self.assertFalse((root / "assets" / "frida").exists())
        self.assertFalse((root / "assets" / "headless").exists())
        forbidden_imports = (
            "import frida",
            "detail_collector",
            "detail_pipeline",
            "screen_recovery",
            "rapidocr",
            "DetailCollector",
            "libcollector.so",
            "libmono_resolve_reports",
        )
        for py_file in (root / "src").rglob("*.py"):
            content = py_file.read_text(encoding="utf-8")
            for marker in forbidden_imports:
                self.assertNotIn(marker, content, f"Forbidden reference {marker!r} in {py_file}")
        self.assertTrue(load_sealed_ids(bundled_source_root()))
        self.assertTrue(load_mappings(bundled_source_root()).heroes)


class SummaryDecoderTests(unittest.TestCase):
    def test_decoder_extracts_summary_and_ignores_detail_frames(self):
        decoder = StzbNetworkDecoder(emit_repeated_summaries=True)
        s_bytes = zlib.compress(json.dumps(_summary_dict("800101")).encode("utf-8"))
        d_bytes = zlib.compress(json.dumps({"battle_id": "800101", "report": "14,1,100001;"}).encode("utf-8"))
        b_bytes = zlib.compress(json.dumps({"battle_id": "800102", "brief_report": "14,1,100001;"}).encode("utf-8"))
        wire = (
            struct.pack("!II", len(s_bytes) + 4, 0x005C)
            + s_bytes
            + struct.pack("!II", len(d_bytes) + 4, 0x1857)
            + d_bytes
            + struct.pack("!II", len(b_bytes) + 4, 0x1857)
            + b_bytes
        )
        out = decoder.process_raw_packet(_eth_ipv4_tcp(wire, seq=100), linktype=1)
        self.assertEqual([e["key"] for e in out], ["800101"])
        self.assertEqual(decoder.diagnostics()["detail_frames_ignored"], 2)

        # Repeated summary emitted cleanly when emit_repeated_summaries=True
        out2 = decoder.process_raw_packet(
            _eth_ipv4_tcp(struct.pack("!II", len(s_bytes) + 4, 0x005C) + s_bytes, seq=100 + len(wire)),
            linktype=1,
        )
        self.assertEqual([e["key"] for e in out2], ["800101"])


class SummaryCollectorCoreTests(unittest.TestCase):
    def test_rejects_non_network_channel(self):
        with tempfile.TemporaryDirectory() as td:
            db = Database(Path(td) / "test.sqlite")
            db.initialize()
            with self.assertRaises(ValueError):
                LiveCollector(db, Path(td), options=CollectorOptions(channel_mode="memory"))

    def test_manual_mode_skips_adb_and_rejects_detail_frames(self):
        with tempfile.TemporaryDirectory() as td:
            db = Database(Path(td) / "test.sqlite")
            db.initialize()
            col = LiveCollector(
                db,
                Path(td),
                options=CollectorOptions(manual_mode=True, auto_scroll=False),
                mappings=MappingBundle(),
            )
            self.assertEqual(col.adb_bin, "")
            known: set[str] = set()
            self.assertFalse(col._ingest_network_report({"key": "77", "data": {"battle_id": "77", "report": "14,1,1;"}}, known))
            self.assertEqual(col.metrics.get("detail_frames_ignored"), 1)
            entries = [
                {"key": "8801", "data": _summary_dict("8801", lv=45, hp=8000)},
                {"key": "8802", "data": _summary_dict("8802", lv=30, hp=2000)},
            ]
            self.assertEqual(col._ingest_summary_batch(entries, known), 2)
            self.assertEqual(known, {"8801", "8802"})
            with db.connect() as conn:
                rows = {r["battle_id"]: r["qualify_status"] for r in conn.execute("SELECT battle_id, qualify_status FROM battle")}
            self.assertEqual(rows, {"8801": "strict_qualified", "8802": "excluded"})

    def test_existing_detail_battle_never_downgraded(self):
        with tempfile.TemporaryDirectory() as td:
            db = Database(Path(td) / "test.sqlite")
            db.initialize()
            entry = {"key": "8901", "data": _summary_dict("8901")}
            battle = parse_profile_entry(entry, MappingBundle())
            battle.has_detail = 1
            battle.raw_sha256 = "abc123"
            db.upsert_battle(battle, entry)
            store = CompactCaptureStore(db)
            errors, tiers = store.store_batch([(battle, entry)], verified_entry=True)
            self.assertEqual(errors, {})
            self.assertEqual(tiers.get("8901"), "protected")
            with db.connect() as conn:
                row = conn.execute("SELECT has_detail, raw_sha256 FROM battle WHERE battle_id='8901'").fetchone()
            self.assertEqual((row["has_detail"], row["raw_sha256"]), (1, "abc123"))

    def test_caught_up_and_run_loop_with_mock_sniffer(self):
        with tempfile.TemporaryDirectory() as td:
            db = Database(Path(td) / "test.sqlite")
            db.initialize()
            col = LiveCollector(
                db,
                Path(td),
                options=CollectorOptions(manual_mode=True, auto_scroll=False, duration_seconds=0),
                mappings=MappingBundle(),
            )
            fake_sniffer = Mock()
            fake_sniffer.stats = Mock(packets_captured=3, bytes_captured=512, active_devices=2, error="")
            fake_sniffer.start.side_effect = lambda: (
                col._queue_network_report({"key": "9100", "data": _summary_dict("9100")}),
                col.request_stop(),
                True,
            )[-1]
            ready_npc = Mock(installed=True, service_running=True, device_count=2, version="1.79", detail="ok", ready=True)
            with patch("stzb_analyzer.collector.detect_npcap", return_value=ready_npc), patch(
                "stzb_analyzer.collector.NpcapSniffer", return_value=fake_sniffer
            ):
                col.run()
            self.assertEqual(col.metrics.get("network_committed"), 1)
            self.assertTrue(caught_up_reached(100, 0, True, CollectorOptions(stop_when_caught_up=True), 100))
            self.assertEqual(CAUGHT_UP_TEXT, "已追平至既有战报")


class SummaryWindowTests(unittest.TestCase):
    def test_window_modes_timer_and_capture_rows(self):
        _app()
        with tempfile.TemporaryDirectory() as td:
            db = Database(Path(td) / "ui.sqlite")
            db.initialize()
            win = SummaryCollectorWindow(db, MappingBundle())
            view = win.view
            self.assertEqual(view.cmb_capture_mode.count(), 2)
            # Manual mode disables ADB/scroll controls
            idx_manual = view.cmb_capture_mode.findData("manual_summary")
            view.cmb_capture_mode.setCurrentIndex(idx_manual)
            manual_opts = view._make_collector_options()
            self.assertEqual(manual_opts.channel_mode, "network")
            self.assertTrue(manual_opts.summary_only)
            self.assertFalse(manual_opts.auto_fetch_details)
            self.assertTrue(manual_opts.manual_mode)
            self.assertFalse(manual_opts.auto_scroll)

            # Timed stop mode exposes manual minute spinbox (default 300)
            idx_timed = view.cmb_duration.findData(-1)
            view.cmb_duration.setCurrentIndex(idx_timed)
            self.assertFalse(view.spin_custom.isHidden())
            self.assertEqual(view.spin_custom.value(), 300)

            view._on_battle_captured(
                {
                    "battle_id": "9901",
                    "time_text": "2026-12-17 12:00:00",
                    "wid_name": "洛阳",
                    "attack_team": "曹操+荀彧+郭嘉",
                    "defend_team": "吕蒙+陆逊+周瑜",
                    "result_name": "胜利",
                    "attack_troops": 29000,
                    "defend_troops": 28500,
                    "is_strict_qualify": 1,
                }
            )
            self.assertEqual(view.table.rowCount(), 1)
            self.assertEqual(view.table.item(0, 0).text(), "9901")
            win.close()


if __name__ == "__main__":
    unittest.main()
