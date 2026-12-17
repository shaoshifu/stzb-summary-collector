"""Standalone pure-network summary collector. Never starts collection on launch."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))


def self_test(output: Path) -> int:
    import struct
    import tempfile
    import zlib

    from stzb_analyzer.collector import CollectorOptions, LiveCollector, caught_up_reached
    from stzb_analyzer.database import Database
    from stzb_analyzer.dedup_index import load_sealed_ids
    from stzb_analyzer.mappings import MappingBundle, load_mappings
    from stzb_analyzer.network_decoder import StzbNetworkDecoder
    from stzb_analyzer.parser import parse_profile_entry
    from stzb_analyzer.paths import bundled_source_root
    from stzb_analyzer.storage_policy import CompactCaptureStore

    def _build_eth_ipv4_tcp(payload: bytes, seq: int = 1000) -> bytes:
        eth = b"\x00\x11\x22\x33\x44\x55\x66\x77\x88\x99\xaa\xbb\x08\x00"
        tcp_hdr = struct.pack("!HHIIHHHH", 8001, 51234, seq, 1, (5 << 12) | 0x18, 65535, 0, 0)
        ip_total = 20 + len(tcp_hdr) + len(payload)
        ip_hdr = struct.pack(
            "!BBHHHBBH4s4s",
            0x45, 0, ip_total, 1, 0, 64, 6, 0,
            b"\x0a\x00\x00\x01", b"\x0a\x00\x00\x02",
        )
        return eth + ip_hdr + tcp_hdr + payload

    checks: dict[str, bool] = {}
    opts = CollectorOptions()
    checks["pure_network_summary_options"] = (
        opts.channel_mode == "network"
        and opts.summary_only is True
        and opts.auto_fetch_details is False
        and opts.storage_mode == "compact"
    )
    checks["sealed_manifest"] = bool(load_sealed_ids(bundled_source_root()))
    checks["mappings_loaded"] = bool(load_mappings(bundled_source_root()).heroes)

    decoder = StzbNetworkDecoder()
    summary_payload = {
        "battle_id": "900001",
        "time": 1797435000,
        "result": 1,
        "npc": 0,
        "is_ai": 0,
        "attack_name": "攻方甲",
        "defend_name": "守方乙",
        "attack_advance": "0,0,0;0,1,1;0,1,1;0,1,1;",
        "defend_advance": "0,1,1;0,1,1;0,1,1;0,0,0;",
        "attack_all_hero_info": ";".join(f"{100000 + i},45,8000,5000,1" for i in (1, 2, 3)) + ";",
        "defend_all_hero_info": ";".join(f"{100000 + i},45,8000,4000,1" for i in (4, 5, 6)) + ";",
    }
    detail_payload = {"battle_id": "900001", "report": "14,1,100001;205,1,45,8000;"}
    body_sum = zlib.compress(json.dumps(summary_payload).encode("utf-8"))
    body_det = zlib.compress(json.dumps(detail_payload).encode("utf-8"))
    wire = (
        struct.pack("!II", len(body_sum) + 4, 0x005C)
        + body_sum
        + struct.pack("!II", len(body_det) + 4, 0x1857)
        + body_det
    )
    entries = decoder.process_raw_packet(_build_eth_ipv4_tcp(wire), linktype=1)
    checks["decoder_emits_only_summary"] = (
        len(entries) == 1
        and entries[0]["key"] == "900001"
        and decoder.diagnostics()["detail_frames_ignored"] == 1
    )

    with tempfile.TemporaryDirectory(prefix="stzb-summary-selftest-") as raw_dir:
        tmp = Path(raw_dir)
        db = Database(tmp / "analysis.sqlite")
        db.initialize()
        col = LiveCollector(db, tmp, options=CollectorOptions(), mappings=MappingBundle())
        col.sealing_known = True
        known: set[str] = set()
        checks["ingested_summary"] = col._ingest_summary_batch(entries, known) == 1 and "900001" in known
        checks["detail_rejected_by_collector"] = (
            col._ingest_network_report({"key": "900002", "data": detail_payload}, known) is False
            and col.metrics.get("detail_frames_ignored", 0) == 1
        )
        checks["caught_up_logic"] = (
            caught_up_reached(100, 0, True, CollectorOptions(stop_when_caught_up=True), 100)
            and not caught_up_reached(99, 0, True, CollectorOptions(stop_when_caught_up=True), 99)
        )
        with db.connect() as conn:
            checks["battle_saved"] = conn.execute(
                "SELECT count(*) FROM battle WHERE battle_id='900001' AND has_detail=0"
            ).fetchone()[0] == 1
        store = CompactCaptureStore(db)
        checks["storage_policy_ok"] = isinstance(store.pending_ids(), set)

    result = {
        "ok": all(checks.values()),
        "checks": checks,
        "mode": "pure_network_summary_only",
        "frozen": bool(getattr(sys, "frozen", False)),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="率土纯网络概要战报采集器")
    parser.add_argument("--self-test-output", help="运行纯网络概要自检并写入 JSON")
    parser.add_argument("--quit-after-ms", type=int, default=0, help="启动窗口并在指定毫秒后退出（测试用）")
    args = parser.parse_args()

    if args.self_test_output:
        return self_test(Path(args.self_test_output))

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from stzb_analyzer.database import Database
    from stzb_analyzer.mappings import load_mappings
    from stzb_analyzer.paths import asset_dir, database_path
    from stzb_analyzer.ui.summary_collector_window import SummaryCollectorWindow
    from stzb_analyzer.ui.typography import load_ui_fonts

    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication(sys.argv)
    app.setApplicationName("率土纯网络概要战报采集器")
    icon_path = asset_dir() / "app_icon.ico"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    load_ui_fonts()

    db = Database(database_path())
    db.initialize()
    mappings = load_mappings()
    window = SummaryCollectorWindow(db, mappings)
    window.show()

    if args.quit_after_ms > 0:
        QTimer.singleShot(args.quit_after_ms, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
