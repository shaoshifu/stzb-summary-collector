from __future__ import annotations

import html
import threading
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..collector import CAUGHT_UP_TEXT, STOP_REASON_TEXT, CollectorOptions
from ..constants import APP_VERSION, COLORS
from ..database import Database
from ..devices import choose_device, discover_devices, find_adb
from ..mappings import MappingBundle
from ..npcap import detect_npcap, install_npcap
from .collector_thread import CollectorThread
from .page_frame import PageHeader, SectionCard
from .theme_manager import apply_theme, current_theme, load_theme, set_theme_stylesheet
from .widgets import StatCard, export_table_to_csv, make_table_item, setup_table_header


class _DeviceDiscoveryWorker(QObject):
    result = Signal(str, list, str)
    finished = Signal()

    def __init__(self, preferred_adb: str):
        super().__init__()
        self.preferred_adb = preferred_adb

    @Slot()
    def run(self):
        adb_path = self.preferred_adb
        try:
            adb_path = find_adb(adb_path)
            self.result.emit(adb_path, discover_devices(adb_path), "")
        except Exception as exc:
            self.result.emit(adb_path, [], str(exc))
        finally:
            self.finished.emit()


class _NpcapWorker(QObject):
    result = Signal(bool, str, str)
    finished = Signal()

    def __init__(self, install: bool):
        super().__init__()
        self.install = install

    @Slot()
    def run(self):
        try:
            if self.install:
                ok, message, status = install_npcap()
                self.result.emit(ok, status.summary(), message)
            else:
                status = detect_npcap()
                self.result.emit(status.ready, status.summary(), status.detail)
        except Exception as exc:
            self.result.emit(False, f"检测异常: {type(exc).__name__}: {exc}", "")
        finally:
            self.finished.emit()


class SummaryCollectorView(QWidget):
    """纯粹网络旁路概要战报采集面板（不含内存注入，不含详细战报）。"""

    collection_stopped = Signal()

    def __init__(self, db: Database, mappings: MappingBundle | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.db = db
        self.mappings = mappings
        self._thread: CollectorThread | None = None
        self._device_thread: QThread | None = None
        self._device_worker: _DeviceDiscoveryWorker | None = None
        self._npcap_thread: threading.Thread | None = None
        self._npcap_worker: _NpcapWorker | None = None
        self._npcap_busy = False
        self._npcap_ready_cached = False
        self._npcap_diagnostics = ""
        self._adb_path = ""
        self._devices: list[dict[str, Any]] = []
        self._captured_items: list[dict[str, Any]] = []
        self._diagnostic_logs: list[str] = []

        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        header = PageHeader(
            "网络概要战报采集器",
            "纯网络旁路极速采集概要战报：支持【自动下翻列表】与【手动极速滑屏】，零内存注入、不点击/不抓取详细战报。",
            badge="纯网络概要",
        )
        layout.addWidget(header)

        self._notice_banner = QLabel(
            "使用步骤：1. 确认右侧 Npcap 驱动已就绪；2. 打开游戏「同盟战报」列表；3. 选择采集模式后点击开始（不涉及详情弹窗与内存注入）。"
        )
        self._notice_banner.setWordWrap(True)
        layout.addWidget(self._notice_banner)

        ctrl_frame = QFrame()
        ctrl_frame.setObjectName("collectorControls")
        ctrl_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        set_theme_stylesheet(
            ctrl_frame,
            "QFrame#collectorControls { background: {color:surface}; border: 1px solid {color:border}; border-radius: 16px; }",
        )
        ctrl_layout = QVBoxLayout(ctrl_frame)
        ctrl_layout.setContentsMargins(14, 10, 14, 10)
        ctrl_layout.setSpacing(8)

        # Row 1: 目标设备 + Npcap 状态
        row1 = QHBoxLayout()
        row1.setSpacing(10)

        device_group = QGroupBox("目标模拟器（仅自动下翻需要）")
        device_group.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        device_group.setMinimumHeight(56)
        device_layout = QHBoxLayout(device_group)
        device_layout.setContentsMargins(10, 8, 10, 8)
        device_layout.setSpacing(8)
        self.cmb_device = QComboBox()
        self.cmb_device.setMinimumHeight(28)
        self.cmb_device.addItem("自动检测（唯一游戏实例）", "")
        device_layout.addWidget(self.cmb_device, 1)
        self.btn_refresh_devices = QPushButton("刷新设备")
        self.btn_refresh_devices.setMinimumHeight(28)
        self.btn_refresh_devices.clicked.connect(self.refresh_devices)
        device_layout.addWidget(self.btn_refresh_devices)
        self.btn_adb_path = QPushButton("连接设置")
        self.btn_adb_path.setMinimumHeight(28)
        self.btn_adb_path.clicked.connect(self._choose_adb_path)
        device_layout.addWidget(self.btn_adb_path)
        self.lbl_device_status = QLabel("就绪")
        set_theme_stylesheet(self.lbl_device_status, "color: {color:muted}; font-size: 11px;")
        device_layout.addWidget(self.lbl_device_status)
        self.cmb_device.currentIndexChanged.connect(self._on_target_device_changed)
        row1.addWidget(device_group, 5)

        channel_group = QGroupBox("网络旁路通道 · Npcap 状态")
        channel_group.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        channel_group.setMinimumHeight(56)
        channel_layout = QHBoxLayout(channel_group)
        channel_layout.setContentsMargins(10, 8, 10, 8)
        channel_layout.setSpacing(8)
        self.lbl_npcap = QLabel("正在检测 Npcap 驱动…")
        self.lbl_npcap.setStyleSheet("font-size: 11px;")
        self.lbl_npcap.setWordWrap(True)
        channel_layout.addWidget(self.lbl_npcap, 1)
        self.btn_npcap = QPushButton("安装 / 修复 Npcap")
        self.btn_npcap.setMinimumHeight(28)
        self.btn_npcap.clicked.connect(self._on_npcap_action)
        channel_layout.addWidget(self.btn_npcap)
        self.btn_npcap_check = QPushButton("重新检测")
        self.btn_npcap_check.setMinimumHeight(28)
        self.btn_npcap_check.clicked.connect(self.refresh_npcap_status)
        channel_layout.addWidget(self.btn_npcap_check)
        row1.addWidget(channel_group, 5)

        ctrl_layout.addLayout(row1)

        # Row 2: 模式、停止条件、间隔、操作按钮
        timing_group = QGroupBox("概要采集控制")
        timing_group.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        timing_group.setMinimumHeight(58)
        r1 = QHBoxLayout(timing_group)
        r1.setContentsMargins(10, 8, 10, 8)
        r1.setSpacing(8)

        r1.addWidget(QLabel("采集模式:"))
        self.cmb_capture_mode = QComboBox()
        self.cmb_capture_mode.setMinimumHeight(28)
        self.cmb_capture_mode.addItem("模式1 · 自动极速概要（Npcap + 自动下翻）", "auto_summary")
        self.cmb_capture_mode.addItem("模式2 · 手动极速概要（零 ADB 滑屏即录）", "manual_summary")
        self.cmb_capture_mode.currentIndexChanged.connect(self._on_capture_mode_changed)
        r1.addWidget(self.cmb_capture_mode)

        r1.addWidget(QLabel("结束条件:"))
        self.cmb_duration = QComboBox()
        self.cmb_duration.setMinimumHeight(28)
        self.cmb_duration.addItem("追平100封已收录战报后停", -2)
        self.cmb_duration.addItem("定时自动停止 · 手动输入分钟", -1)
        self.cmb_duration.addItem("无限时间采集 · 手动停止", 0)
        self.cmb_duration.currentIndexChanged.connect(self._on_duration_changed)
        r1.addWidget(self.cmb_duration)

        self.spin_custom = QSpinBox()
        self.spin_custom.setRange(1, 2880)
        self.spin_custom.setValue(300)
        self.spin_custom.setMinimumWidth(110)
        self.spin_custom.setSuffix(" 分钟")
        self.spin_custom.setVisible(False)
        r1.addWidget(self.spin_custom)

        r1.addWidget(QLabel("翻页间隔:"))
        self.cmb_interval = QComboBox()
        self.cmb_interval.setMinimumHeight(28)
        for label, val in (
            ("0.5 秒（极速）", 0.5),
            ("1 秒", 1.0),
            ("3 秒", 3.0),
            ("5 秒", 5.0),
            ("10 秒", 10.0),
        ):
            self.cmb_interval.addItem(label, val)
        self.cmb_interval.setCurrentIndex(0)
        r1.addWidget(self.cmb_interval)

        self.chk_scroll = QCheckBox("自动下翻列表")
        self.chk_scroll.setChecked(True)
        r1.addWidget(self.chk_scroll)

        self.chk_port_filter = QCheckBox("仅8001端口极速嗅探")
        self.chk_port_filter.setChecked(True)
        r1.addWidget(self.chk_port_filter)

        r1.addStretch(1)

        self.btn_start = QPushButton("▶ 开始概要采集")
        self.btn_start.setProperty("class", "primaryButton")
        self.btn_start.setMinimumHeight(34)
        self.btn_start.setMinimumWidth(135)
        self.btn_start.setStyleSheet("font-weight: bold; font-size: 13px; padding: 4px 16px;")
        self.btn_start.clicked.connect(self.start_collection)
        r1.addWidget(self.btn_start)

        self.btn_stop = QPushButton("⏹ 停止采集")
        self.btn_stop.setEnabled(False)
        self.btn_stop.setMinimumHeight(34)
        self.btn_stop.setMinimumWidth(95)
        set_theme_stylesheet(
            self.btn_stop,
            "background: {color:red}; color: white; font-weight: bold; font-size: 13px; padding: 4px 14px; border-radius: 8px;",
        )
        self.btn_stop.clicked.connect(self.stop_collection)
        r1.addWidget(self.btn_stop)

        ctrl_layout.addWidget(timing_group)

        self.lbl_storage_policy = QLabel(
            f"存储位置：{self.db.path}（与分析器/采集器共用库；仅入库概要与队伍配置，绝不修改既有详细战报）。"
        )
        self.lbl_storage_policy.setWordWrap(True)
        ctrl_layout.addWidget(self.lbl_storage_policy)

        layout.addWidget(ctrl_frame)

        # 4 Stat Cards
        grid = QGridLayout()
        grid.setSpacing(12)
        self.card_status = StatCard("采集状态", "未运行", "等待启动", COLORS["muted"])
        self.card_total = StatCard("已保存概要", "0 场", "保存在本机", COLORS["blue"])
        self.card_strict = StatCard("主力概要", "0 场", "双方每将≥40级、≥5000兵", COLORS["accent"])
        self.card_storage = StatCard("轻摘要 / 待核验", "0 场", "非主力或待补全记录", COLORS["accent2"])
        for col, card in enumerate((self.card_status, self.card_total, self.card_strict, self.card_storage)):
            grid.setColumnStretch(col, 1)
            grid.addWidget(card, 0, col)
        layout.addLayout(grid)

        # Splitter: Table + Logs
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setHandleWidth(6)

        top_part = QWidget()
        top_layout = QVBoxLayout(top_part)
        top_layout.setContentsMargins(0, 0, 0, 0)
        card_table = SectionCard("本次采集概要战报", "共计 0 场")
        self.card_table = card_table
        self.lbl_tbl_count = card_table.lbl_meta
        top_layout.addWidget(card_table, 1)

        self.table = QTableWidget()
        self.table.setStyleSheet("QTableWidget { font-size: 13px; }")
        headers = [
            ("战报 ID", 90, Qt.AlignmentFlag.AlignCenter),
            ("对战时间", 140, Qt.AlignmentFlag.AlignCenter),
            ("交战地点", 110, Qt.AlignmentFlag.AlignLeft),
            ("进攻方阵容", 220, Qt.AlignmentFlag.AlignLeft),
            ("防守方阵容", 220, Qt.AlignmentFlag.AlignLeft),
            ("战果", 75, Qt.AlignmentFlag.AlignCenter),
            ("兵力 (攻/守)", 115, Qt.AlignmentFlag.AlignCenter),
            ("战报分类", 90, Qt.AlignmentFlag.AlignCenter),
        ]
        setup_table_header(self.table, headers)
        card_table.add_table(self.table)
        btn_export = QPushButton("导出本次概要 CSV")
        btn_export.clicked.connect(lambda: export_table_to_csv(self.table, self, "概要战报采集.csv"))
        card_table.add_band_action(btn_export)
        splitter.addWidget(top_part)

        bot_part = QWidget()
        bot_layout = QVBoxLayout(bot_part)
        bot_layout.setContentsMargins(0, 0, 0, 0)
        card_log = SectionCard("采集日志", "实时")
        bot_layout.addWidget(card_log, 1)
        btn_clear_log = QPushButton("清空日志")
        btn_clear_log.clicked.connect(self._clear_log)
        card_log.add_band_action(btn_clear_log)
        self.btn_copy_log = QPushButton("复制日志")
        self.btn_copy_log.clicked.connect(self._copy_diagnostics)
        card_log.add_band_action(self.btn_copy_log)

        self.txt_log = QTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.document().setMaximumBlockCount(3000)
        self.txt_log.setStyleSheet(
            f"background: transparent; color: {COLORS['text']}; font-family: Consolas, 'Microsoft YaHei', monospace; "
            "font-size: 12px; border: none; padding: 10px 12px;"
        )
        card_log.body.setContentsMargins(1, 0, 1, 1)
        card_log.body.addWidget(self.txt_log, 1)
        splitter.addWidget(bot_part)
        splitter.setSizes([420, 180])
        layout.addWidget(splitter, 1)

        self._npcap_probe_timer = QTimer(self)
        self._npcap_probe_timer.setSingleShot(True)
        self._npcap_probe_timer.timeout.connect(self.refresh_npcap_status)
        self._npcap_probe_timer.start(250)

        self._on_capture_mode_changed()

    def _capture_mode_key(self) -> str:
        return str(self.cmb_capture_mode.currentData() or "auto_summary")

    def _collection_running(self) -> bool:
        return bool(self._thread and self._thread.isRunning())

    def _on_capture_mode_changed(self, *_args):
        mode = self._capture_mode_key()
        running = self._collection_running()
        is_manual = mode == "manual_summary"
        self.chk_scroll.setChecked(not is_manual)
        self.chk_scroll.setEnabled((not is_manual) and (not running))
        self.cmb_interval.setEnabled((not is_manual) and (not running))
        self._set_device_controls_enabled((not is_manual) and (not running))
        if is_manual:
            self.btn_start.setText("▶ 开始手动概要采集")
            self._notice_banner.setText(
                "手动极速概要模式：零 ADB 介入！点击开始后直接在模拟器内快速下滑列表，Npcap 实时解码并保存全盟概要（不抓取详情）。"
            )
        else:
            self.btn_start.setText("▶ 开始自动概要采集")
            self._notice_banner.setText(
                "自动极速概要模式：打开游戏「同盟战报」列表并点击开始，自动下翻并实时保存概要（不点击卡片、不触发详情或退出弹窗）。"
            )

    def _on_duration_changed(self, _idx: int):
        self.spin_custom.setVisible(self.cmb_duration.currentData() == -1)

    def _set_device_controls_enabled(self, enabled: bool):
        refreshing = bool(self._device_thread and self._device_thread.isRunning())
        self.cmb_device.setEnabled(enabled and not refreshing)
        self.btn_refresh_devices.setEnabled(enabled and not refreshing)
        self.btn_adb_path.setEnabled(enabled and not refreshing)

    @Slot()
    def refresh_devices(self):
        if self._collection_running() or self._device_thread is not None:
            return
        thread = QThread(self)
        worker = _DeviceDiscoveryWorker(self._adb_path)
        worker.moveToThread(thread)
        self._device_thread = thread
        self._device_worker = worker
        thread.started.connect(worker.run)
        worker.result.connect(self._on_devices_discovered)
        worker.finished.connect(thread.quit, Qt.ConnectionType.DirectConnection)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._on_device_discovery_finished)
        thread.finished.connect(thread.deleteLater)
        self.lbl_device_status.setText("正在查询模拟器...")
        self.btn_start.setEnabled(False)
        self._set_device_controls_enabled(False)
        thread.start()

    @Slot(str, list, str)
    def _on_devices_discovered(self, adb_path: str, devices: list, error: str):
        self._adb_path = adb_path
        self.btn_adb_path.setToolTip(adb_path or "自动查找 ADB")
        if error:
            self.lbl_device_status.setText(error)
            self.append_log(error, "error")
            return
        self._devices = devices
        selected = str(self.cmb_device.currentData() or "")
        self.cmb_device.clear()
        self.cmb_device.addItem("自动检测（唯一游戏实例）", "")
        for device in devices:
            serial = device["serial"]
            model = device.get("model") or "模拟器"
            state = device.get("state", "unknown")
            game = "游戏运行中" if device.get("game_pid") else "未发现游戏"
            self.cmb_device.addItem(f"{serial} · {model} · {state} · {game}", serial)
        self.cmb_device.setCurrentIndex(max(0, self.cmb_device.findData(selected)))
        chosen, reason = choose_device(devices, selected)
        self.lbl_device_status.setText(reason or f"已发现游戏实例：{chosen['serial']}")

    @Slot(int)
    def _on_target_device_changed(self, _index: int):
        if not self._devices:
            return
        selected = str(self.cmb_device.currentData() or "")
        chosen, reason = choose_device(self._devices, selected)
        self.lbl_device_status.setText(reason or f"已发现游戏实例：{chosen['serial']}")

    @Slot()
    def _on_device_discovery_finished(self):
        self._device_thread = None
        self._device_worker = None
        self._on_capture_mode_changed()
        self.btn_start.setEnabled(not self._collection_running())

    def _choose_adb_path(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 ADB 可执行文件", self._adb_path, "ADB 可执行文件 (adb.exe adb);;所有文件 (*)"
        )
        if path:
            self._adb_path = path
            self.refresh_devices()

    def refresh_npcap_status(self):
        self._run_npcap_task(install=False)

    def _on_npcap_action(self):
        answer = QMessageBox.question(
            self,
            "安装 Npcap 驱动",
            "将从 https://npcap.com/ 下载并校验官方安装器。\n现在下载并打开安装向导吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._run_npcap_task(install=True)

    def _run_npcap_task(self, *, install: bool):
        if self._npcap_busy:
            return
        self._npcap_busy = True
        self.btn_npcap.setEnabled(False)
        self.btn_npcap_check.setEnabled(False)
        self.lbl_npcap.setText("正在安装 Npcap…" if install else "正在检测 Npcap…")
        worker = _NpcapWorker(install)
        worker.result.connect(self._on_npcap_result)
        worker.finished.connect(self._on_npcap_thread_done)
        self._npcap_worker = worker
        thread = threading.Thread(target=worker.run, name="npcap-probe", daemon=True)
        self._npcap_thread = thread
        thread.start()

    def _on_npcap_thread_done(self):
        self._npcap_thread = None
        self._npcap_worker = None
        self._npcap_busy = False
        self.btn_npcap.setEnabled(True)
        self.btn_npcap_check.setEnabled(True)

    def _on_npcap_result(self, ready: bool, summary: str, detail: str):
        self._npcap_ready_cached = bool(ready)
        self._npcap_diagnostics = f"{summary}\n{detail}".strip()
        if ready:
            self.lbl_npcap.setText(f"{summary} · 网络概要采集就绪")
            set_theme_stylesheet(self.lbl_npcap, "color: {color:pos}; font-size: 11px;")
        else:
            self.lbl_npcap.setText(f"⚠️ {summary} · 请先安装或启动 Npcap")
            set_theme_stylesheet(self.lbl_npcap, "color: {color:yellow}; font-size: 11px;")
        self.lbl_npcap.setToolTip(self._npcap_diagnostics)

    def append_log(self, msg: str, level: str = "info"):
        now_str = datetime.now().strftime("%H:%M:%S")
        color_map = {"info": "#39736D", "success": "#26705A", "warn": "#9C742C", "error": "#B84D4D"}
        c = color_map.get(level, COLORS["text"])
        self._diagnostic_logs.append(f"[{now_str}] [{level}] {msg}")
        del self._diagnostic_logs[:-3000]
        display = html.escape(msg)
        markup = (
            f"<span style='color: #78877F;'>[{now_str}]</span> "
            f"<span style='color: {c}; font-weight: {'bold' if level in ('success', 'error') else 'normal'};'>{display}</span>"
        )
        self.txt_log.append(markup)
        self.txt_log.moveCursor(QTextCursor.MoveOperation.End)

    def _clear_log(self):
        self.txt_log.clear()
        self._diagnostic_logs.clear()

    def _copy_diagnostics(self):
        lines = [
            f"率土纯网络概要采集器 v{APP_VERSION}",
            f"时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"采集模式：{self.cmb_capture_mode.currentText()}",
            f"Npcap：{self._npcap_diagnostics or self.lbl_npcap.text()}",
            "--- 控制台日志 ---",
            "\n".join(self._diagnostic_logs)[-20000:],
        ]
        QApplication.clipboard().setText("\n".join(lines))
        self.btn_copy_log.setText("已复制 ✓")
        QTimer.singleShot(1500, lambda: self.btn_copy_log.setText("复制日志"))

    def _make_collector_options(self, **kwargs) -> CollectorOptions:
        mode = self._capture_mode_key()
        bpf = "tcp port 8001" if self.chk_port_filter.isChecked() else "tcp"
        clean = dict(kwargs)
        clean["channel_mode"] = "network"
        clean["summary_only"] = True
        clean["auto_fetch_details"] = False
        clean["storage_mode"] = "compact"
        clean["dump_pcap"] = False
        clean.setdefault("network_bpf_filter", bpf)
        if mode == "manual_summary":
            clean["manual_mode"] = True
            clean["auto_scroll"] = False
        else:
            clean["manual_mode"] = False
        return CollectorOptions(**clean)

    def _make_collector_thread(self, **kwargs) -> CollectorThread:
        return CollectorThread(**kwargs)

    def start_collection(self):
        if self._collection_running() or (self._device_thread and self._device_thread.isRunning()):
            return
        if not self._npcap_ready_cached:
            status = detect_npcap()
            self._on_npcap_result(status.ready, status.summary(), status.detail)
        if not self._npcap_ready_cached:
            QMessageBox.warning(
                self,
                "Npcap 组件未就绪",
                "纯网络概要采集需要 Npcap 驱动处于运行状态。\n请先点击【安装 / 修复 Npcap】或【重新检测】。",
            )
            return

        dur_choice = self.cmb_duration.currentData()
        caught_up = dur_choice == -2
        if caught_up:
            duration_seconds = 0
        elif dur_choice == -1:
            duration_seconds = self.spin_custom.value() * 60
        else:
            duration_seconds = int(dur_choice)

        options = self._make_collector_options(
            serial=str(self.cmb_device.currentData() or ""),
            adb_path=self._adb_path,
            duration_seconds=duration_seconds,
            interval_seconds=float(self.cmb_interval.currentData() or 0.5),
            auto_scroll=self.chk_scroll.isChecked(),
            stop_when_caught_up=caught_up,
        )

        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.cmb_capture_mode.setEnabled(False)
        self.cmb_duration.setEnabled(False)
        self.spin_custom.setEnabled(False)
        self.cmb_interval.setEnabled(False)
        self.chk_scroll.setEnabled(False)
        self.chk_port_filter.setEnabled(False)
        self._set_device_controls_enabled(False)
        self.card_status.set_data("正在启动", "初始化 Npcap 网络旁路...", COLORS["yellow"])
        self.append_log("▶ 开始纯网络概要采集...", "info")

        self._thread = self._make_collector_thread(
            db=self.db,
            options=options,
            mappings=self.mappings,
            parent=self,
        )
        self._thread.sig_status.connect(self._on_status_updated)
        self._thread.sig_log.connect(self.append_log)
        self._thread.sig_metrics.connect(self._on_metrics_updated)
        self._thread.sig_battle_captured.connect(self._on_battle_captured)
        self._thread.sig_finished.connect(self._on_collection_finished)
        self._thread.start()

    def stop_collection(self):
        if self._thread and self._thread.isRunning():
            self.btn_stop.setEnabled(False)
            self._thread.stop()

    def _on_status_updated(self, status: str, is_running: bool):
        color = COLORS["green"] if is_running else COLORS["muted"]
        self.card_status.set_data(status, "网络概要监听中" if is_running else "已停止", color)

    def _on_metrics_updated(self, m: dict[str, Any]):
        total = int(m.get("total_captured", 0) or 0)
        strict = int(m.get("strict_captured", 0) or 0)
        elapsed = int(m.get("elapsed_seconds", 0) or 0)
        mins, secs = divmod(elapsed, 60)
        hours, mins = divmod(mins, 60)
        time_str = f"{hours:02d}:{mins:02d}:{secs:02d}"

        database_total = int(m.get("database_total", 0) or 0)
        self.card_total.set_data(f"{database_total:,} 场", f"本次新增 {total:,} 场 · 已运行 {time_str}")
        self.card_strict.set_data(f"+{strict:,} 场", "双方每将≥40级、≥5000兵")
        light = int(m.get("storage_light", 0) or 0)
        review = int(m.get("storage_review", 0) or 0)
        receipt = int(m.get("storage_receipt", 0) or 0)
        self.card_storage.set_data(f"{light + review + receipt:,} 场", f"轻摘要 {light + receipt} · 待核验 {review}")

    def _on_battle_captured(self, b: dict[str, Any]):
        self._captured_items.insert(0, b)
        self.lbl_tbl_count.setText(f"共计 {len(self._captured_items)} 场")

        self.table.insertRow(0)
        self.table.setItem(0, 0, make_table_item(str(b.get("battle_id", "")), Qt.AlignmentFlag.AlignCenter, bold=True))
        self.table.setItem(0, 1, make_table_item(b.get("time_text", ""), Qt.AlignmentFlag.AlignCenter, COLORS["muted"]))
        self.table.setItem(0, 2, make_table_item(b.get("wid_name", ""), Qt.AlignmentFlag.AlignLeft))
        self.table.setItem(0, 3, make_table_item(b.get("attack_team", ""), Qt.AlignmentFlag.AlignLeft))
        self.table.setItem(0, 4, make_table_item(b.get("defend_team", ""), Qt.AlignmentFlag.AlignLeft))

        res_str = b.get("result_name", "未知")
        res_color = COLORS["pos"] if "胜" in res_str else (COLORS["neg"] if "败" in res_str else COLORS["yellow"])
        self.table.setItem(0, 5, make_table_item(res_str, Qt.AlignmentFlag.AlignCenter, res_color, bold=True))

        troops_str = f"{b.get('attack_troops', 0):,} / {b.get('defend_troops', 0):,}"
        self.table.setItem(0, 6, make_table_item(troops_str, Qt.AlignmentFlag.AlignCenter))

        is_strict = b.get("is_strict_qualify") == 1
        self.table.setItem(
            0,
            7,
            make_table_item("主力" if is_strict else "其他", Qt.AlignmentFlag.AlignCenter, COLORS["accent"] if is_strict else COLORS["muted"], bold=is_strict),
        )
        if self.table.rowCount() > 500:
            self.table.removeRow(self.table.rowCount() - 1)

    def _on_collection_finished(self):
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.cmb_capture_mode.setEnabled(True)
        self.cmb_duration.setEnabled(True)
        self.spin_custom.setEnabled(True)
        self.chk_port_filter.setEnabled(True)
        self._on_capture_mode_changed()

        collector = getattr(self._thread, "collector", None) if self._thread else None
        reason = getattr(collector, "stop_reason", "") if collector is not None else ""
        metrics = dict(getattr(collector, "metrics", {}) or {}) if collector is not None else {}
        if reason == "caught_up":
            captured = int(metrics.get("total_captured", 0) or 0)
            self.card_status.set_data(CAUGHT_UP_TEXT, f"本次新增 {captured:,} 场概要", COLORS["gold"])
        else:
            self.card_status.set_data(STOP_REASON_TEXT.get(reason, "已停止"), "点击开始继续采集概要", COLORS["muted"])
        self.collection_stopped.emit()

    def shutdown_workers(self) -> bool:
        if self._npcap_thread is not None and self._npcap_thread.is_alive():
            self._npcap_thread.join(timeout=3.0)
            if self._npcap_thread.is_alive():
                return False
        if self._device_thread is not None and self._device_thread.isRunning():
            self._device_thread.requestInterruption()
            self._device_thread.quit()
            return self._device_thread.wait(5000)
        return True


class SummaryCollectorWindow(QMainWindow):
    def __init__(self, db: Database, mappings: MappingBundle | None = None):
        super().__init__()
        self.db = db
        self.mappings = mappings
        self.setWindowTitle("率土纯网络概要战报采集器")
        self.resize(1280, 860)

        root = QWidget(self)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        top_bar = QFrame(root)
        top_bar.setObjectName("summaryTopNav")
        set_theme_stylesheet(
            top_bar,
            "QFrame#summaryTopNav { background: {color:surface}; border-bottom: 1px solid {color:border}; }",
        )
        bar_layout = QHBoxLayout(top_bar)
        bar_layout.setContentsMargins(18, 8, 18, 8)
        brand = QLabel("率土战报采集器 · 纯网络概要版")
        set_theme_stylesheet(brand, "font-size: 15px; font-weight: bold; color: {color:accent};")
        bar_layout.addWidget(brand)
        bar_layout.addStretch(1)

        self.btn_theme = QPushButton("")
        self.btn_theme.setMinimumHeight(30)
        self.btn_theme.clicked.connect(self._toggle_theme)
        bar_layout.addWidget(self.btn_theme)
        root_layout.addWidget(top_bar)

        self.view = SummaryCollectorView(db, mappings, root)
        root_layout.addWidget(self.view, 1)
        self.setCentralWidget(root)

        active_theme = load_theme()
        apply_theme(self, active_theme, persist=False)
        self._sync_theme_button()

    def _sync_theme_button(self):
        self.btn_theme.setText("🎨 主题：赤旌·玄甲" if current_theme() == "red" else "🎨 主题：松绿")

    def _toggle_theme(self):
        next_name = "green" if current_theme() == "red" else "red"
        apply_theme(self, next_name, persist=True)
        self._sync_theme_button()

    def closeEvent(self, event):
        if self.view._thread and self.view._thread.isRunning():
            self.view.stop_collection()
            QMessageBox.information(self, "正在停止", "正在安全停止概要采集并落盘，完成后请再次关闭窗口。")
            event.ignore()
            return
        if not self.view.shutdown_workers():
            event.ignore()
            return
        event.accept()
