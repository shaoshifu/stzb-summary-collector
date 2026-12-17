from __future__ import annotations

import traceback
from typing import Any

from PySide6.QtCore import QThread, Signal

from ..collector import CollectorOptions, LiveCollector
from ..database import Database
from ..mappings import MappingBundle


class CollectorThread(QThread):
    sig_status = Signal(str, bool)
    sig_log = Signal(str, str)
    sig_metrics = Signal(dict)
    sig_battle_captured = Signal(dict)
    sig_finished = Signal()

    def __init__(
        self,
        db: Database,
        options: CollectorOptions,
        mappings: MappingBundle | None = None,
        parent: Any = None,
        collector_type: type[LiveCollector] = LiveCollector,
    ):
        super().__init__(parent)
        self.db = db
        self.options = options
        self.mappings = mappings

        self.collector = collector_type(
            db=self.db,
            options=self.options,
            mappings=self.mappings,
        )
        self.collector.on_status = lambda s, r: self.sig_status.emit(s, r)
        self.collector.on_log = lambda m, lvl: self.sig_log.emit(m, lvl)
        self.collector.on_metrics = lambda m: self.sig_metrics.emit(m)
        self.collector.on_battle_captured = lambda b: self.sig_battle_captured.emit(b)

    def run(self) -> None:
        try:
            self.collector.run()
        except Exception as error:
            self.collector.running = False
            if self.collector.stop_reason in ("", "manual"):
                self.collector.stop_reason = "unrecoverable_error"
            tb = traceback.format_exc().strip().splitlines()
            tail = tb[-3:] if len(tb) >= 3 else tb
            self.collector.log(
                f"采集线程异常 ({type(error).__name__}: {error}): {' | '.join(tail)}",
                "error",
            )
            self.sig_log.emit(
                f"采集线程异常：{type(error).__name__}: {error}，结束原因={self.collector.stop_reason}",
                "error",
            )
            self.sig_status.emit("采集异常结束，请检查日志", False)
        finally:
            self.sig_finished.emit()

    def stop(self) -> None:
        self.collector.request_stop()
