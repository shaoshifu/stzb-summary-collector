from __future__ import annotations

import csv
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHeaderView,
    QLabel,
    QMessageBox,
    QStyle,
    QStyleOptionHeader,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..constants import COLORS
from . import typography
from .display_text import has_position, strip_positions
from .typography import ui_font


class StatCard(QFrame):
    """指标卡：标题 + 大数字 + 备注。"""

    def __init__(
        self,
        title: str,
        value: str = "0",
        subtitle: str = "",
        accent_color: str | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setProperty("class", "CardWidget")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 13, 18, 13)
        layout.setSpacing(3)
        self.value_font_size = 24

        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet(f"color: {COLORS['faint']}; font-size: 10px; letter-spacing: 1px;")

        self.lbl_value = QLabel(value)
        color = accent_color or COLORS["text"]
        self.lbl_value.setStyleSheet(
            f"color: {color}; font-family: '{typography.NUMBER_FAMILY}'; font-size: {self.value_font_size}px; font-weight: bold;"
        )

        self.lbl_sub = QLabel(subtitle)
        self.lbl_sub.setStyleSheet(f"color: {COLORS['muted']}; font-size: 10px;")
        self.lbl_sub.setWordWrap(True)

        layout.addWidget(self.lbl_title)
        layout.addWidget(self.lbl_value)
        layout.addWidget(self.lbl_sub)

    def set_data(self, value: str, subtitle: str | None = None, color: str | None = None):
        self.lbl_value.setText(str(value))
        if subtitle is not None:
            self.lbl_sub.setText(subtitle)
        if color:
            self.lbl_value.setStyleSheet(
                f"color: {color}; font-family: '{typography.NUMBER_FAMILY}';"
                f"font-size: {self.value_font_size}px; font-weight: bold;"
            )


class DisplayHeader(QHeaderView):
    def paintSection(self, painter, rect, logicalIndex):
        overrides = self.property("displayCaptionOverrides") or {}
        caption = overrides.get(str(logicalIndex))
        if caption is None:
            return super().paintSection(painter, rect, logicalIndex)
        option = QStyleOptionHeader()
        self.initStyleOptionForIndex(option, logicalIndex)
        option.rect = rect
        option.text = caption
        self.style().drawControl(QStyle.ControlElement.CE_Header, option, painter, self)


def setup_table_header(table: QTableWidget, headers: list[tuple[str, int, Qt.AlignmentFlag]]):
    table.setHorizontalHeader(DisplayHeader(Qt.Orientation.Horizontal, table))
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels([h[0] for h in headers])
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(52)
    table.horizontalHeader().setMinimumHeight(44)
    table.horizontalHeader().setHighlightSections(False)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
    table.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)

    for i, (_, width, _) in enumerate(headers):
        if width > 0:
            table.setColumnWidth(i, width)
        else:
            table.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)


def make_table_item(
    text: Any,
    align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
    color: str | None = None,
    bold: bool = False,
) -> QTableWidgetItem:
    raw = str(text)
    shown = strip_positions(raw) if has_position(raw) else raw
    item = QTableWidgetItem(shown)
    item.setFont(ui_font(18, bold, numeric=not any("\u4e00" <= c <= "\u9fff" for c in shown)))
    item.setToolTip(raw)
    item.setTextAlignment(align)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    if color:
        item.setForeground(QColor(color))
    if bold:
        f = item.font()
        f.setBold(True)
        item.setFont(f)
    return item


def _cell_export_text(item: QTableWidgetItem | None) -> str:
    if item is None:
        return ""
    tip = item.toolTip()
    return tip if tip else item.text()


def export_table_to_csv(table: QTableWidget, parent: QWidget | None = None, default_name: str = "summary_export.csv") -> None:
    path, _ = QFileDialog.getSaveFileName(parent, "导出为 CSV 表格", default_name, "CSV Files (*.csv)")
    if not path:
        return
    try:
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            headers = [table.horizontalHeaderItem(col).text() for col in range(table.columnCount())]
            writer.writerow(headers)
            for row in range(table.rowCount()):
                row_data = [
                    _cell_export_text(table.item(row, col))
                    for col in range(table.columnCount())
                ]
                writer.writerow(row_data)
        QMessageBox.information(parent, "导出成功", f"表格数据已成功导出至:\n{path}")
    except Exception as exc:
        QMessageBox.critical(parent, "导出失败", f"无法写入文件:\n{exc}")
