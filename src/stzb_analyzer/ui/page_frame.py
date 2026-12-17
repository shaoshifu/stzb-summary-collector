"""统一页面骨架：横幅（PageHeader）→ 摘要指标条（MetricStrip）→ 框体（SectionCard）。

三个部件构成全站母版，所有榜单页只声明内容、不重复实现版式：
  PageHeader    金色竖脉 + 宋体大标题 + 副题 + 徽标 chip + 右侧操作区
  MetricStrip   等宽指标格 + 竖分割线 + 右侧脚注（放口径句子，不占版面）
  SectionCard   牌匾抬头（PlaqueBand）+ 无边框内容区，表格嵌在卡里
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QTableWidget,
    QToolButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .plaque import PlaqueBand, SoftCard
from .theme_manager import set_theme_stylesheet
from .typography import ui_font
from . import typography


def elide(text: str, width: int, px: int = 12) -> str:
    return QFontMetrics(ui_font(px)).elidedText(text, Qt.TextElideMode.ElideRight, width)


class Chip(QLabel):
    """小徽标：金线描边 + 角色色文字，用来标“高红 / 白板 / 中红”这类口径。"""

    def __init__(self, text: str, role: str = "gold", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_theme_stylesheet(
            self,
            f"color: {{color:{role}}}; background: {{color:bg_soft}};"
            f"border: 1px solid {{color:card_border}}; border-radius: 9px;"
            "padding: 3px 9px; font-size: 11px;",
        )


class PageHeader(PlaqueBand):
    """横幅：全站页面顶部的指挥条。"""

    def __init__(self, title: str, subtitle: str = "", *, badge: str = "", badge_role: str = "accent", parent=None):
        super().__init__(radius=4, parent=parent)
        self.setMinimumHeight(192)
        self.setMaximumHeight(192)
        row=QHBoxLayout(self)
        row.setContentsMargins(40,16,28,16)
        row.setSpacing(18)
        titles=QVBoxLayout()
        titles.setSpacing(1)
        self.lbl_title=QLabel(title)
        set_theme_stylesheet(self.lbl_title, f"color: {{color:band_text}}; font-family: '{typography.TITLE_FAMILY}'; font-size: 56px; font-weight: 600; background: transparent;")
        self.lbl_title.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        titles.addWidget(self.lbl_title)
        self.lbl_tagline=QLabel({"战报概览":"看历史战绩，了解阵容表现", "阵容战绩榜":"看换兵表现，不只看胜负", "配置对比":"同一队武将，不同战法怎么选"}.get(title,""))
        set_theme_stylesheet(self.lbl_tagline,f"color: {{color:band_text}}; font-family: '{typography.TITLE_FAMILY}'; font-size: 26px; font-weight: 600; background: transparent;")
        self.lbl_tagline.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        titles.addWidget(self.lbl_tagline)
        if not self.lbl_tagline.text(): self.lbl_tagline.hide()

        self.lbl_subtitle=QLabel(subtitle)
        self.lbl_subtitle.setWordWrap(True)
        set_theme_stylesheet(self.lbl_subtitle,"color: {color:band_text}; font-size: 18px; background: transparent;")
        titles.addWidget(self.lbl_subtitle)
        row.addLayout(titles,1)
        if not subtitle: self.lbl_subtitle.hide()
        self.badge=None
        if badge:
            self.badge=Chip(badge,"accent2")
            self.badge.setToolTip(badge)
        self._metric=QWidget()
        self._metric.setFixedWidth(650)
        col=QVBoxLayout(self._metric)
        col.setContentsMargins(24,4,0,4)
        set_theme_stylesheet(self._metric,"QWidget {border-left: 1px solid {color:gold_line}; background: transparent;} QLabel {border: none;}")
        col.setSpacing(1)
        self.lbl_metric_title=QLabel("")
        self.lbl_metric_value=QLabel("—")
        self.lbl_metric_note=QLabel("")
        self.lbl_metric_note.setWordWrap(True)
        set_theme_stylesheet(self.lbl_metric_title,"color: {color:band_text}; font-size: 18px; border: none;")
        set_theme_stylesheet(self.lbl_metric_value,f"color: {{color:gold}}; font-family: '{typography.NUMBER_FAMILY}'; font-size: 72px; font-weight: 600;")
        set_theme_stylesheet(self.lbl_metric_note,"color: {color:band_text}; font-size: 15px; border: none;")
        for w in (self.lbl_metric_title,self.lbl_metric_value,self.lbl_metric_note): col.addWidget(w)
        row.addWidget(self._metric,0,Qt.AlignmentFlag.AlignVCenter)
        self._metric.hide()
        self._actions=QHBoxLayout()
        self._actions.setSpacing(8)
        row.addLayout(self._actions)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        compact=self.width()<1150
        height=158 if compact else 192
        if self.minimumHeight()!=height:
            self.setFixedHeight(height)
        self._metric.setFixedWidth(300 if compact else 650)
        title_size=38 if compact else 56
        set_theme_stylesheet(self.lbl_tagline,f"color: {{color:band_text}}; font-family: '{typography.TITLE_FAMILY}'; font-size: {22 if compact else 26}px; font-weight: 600; background: transparent;")
        value_size=52 if compact else 72
        set_theme_stylesheet(self.lbl_title,f"color: {{color:band_text}}; font-family: '{typography.TITLE_FAMILY}'; font-size: {title_size}px; font-weight: 600; background: transparent;")
        set_theme_stylesheet(self.lbl_metric_value,f"color: {{color:gold}}; font-family: '{typography.NUMBER_FAMILY}'; font-size: {value_size}px; font-weight: 600; border: none; background: transparent;")

    def set_metric(self, title: str, value: str, note: str = "") -> None:
        self.lbl_metric_title.setText(title)
        self.lbl_metric_value.setText(value)
        self.lbl_metric_note.setText(note)
        self._metric.show()

    def add_action(self, widget: QWidget) -> QWidget:
        self._actions.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        return widget

    def set_subtitle(self, text: str) -> None:
        self.lbl_subtitle.setText(text)
        self.lbl_subtitle.setVisible(bool(text))


class MetricStrip(SoftCard):
    """摘要指标条：横排指标 + 竖分割；单位跟在数字后面，右端放一行口径脚注。

    版式只有两层：10px 小标签 / 22px 宋体数字 + 11px 单位。
    以前把单位单独放第三行，10 条指标时会把数字挤到卡片外，这里改成同一行。
    """

    def __init__(self, specs: list[tuple[str, str, str]], parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("panelCard")
        self.setFixedHeight(92)
        self._cells: list[tuple[QLabel, QLabel]] = []

        row = QHBoxLayout(self)
        row.setContentsMargins(18, 10, 16, 10)
        row.setSpacing(0)

        for index, (label, value, unit) in enumerate(specs):
            if index:
                row.addSpacing(16)
                divider = QFrame()
                divider.setFixedSize(1, 34)
                set_theme_stylesheet(divider, "background: {color:line}; border: none;")
                row.addWidget(divider, 0, Qt.AlignmentFlag.AlignVCenter)
                row.addSpacing(16)

            cell = QVBoxLayout()
            cell.setSpacing(3)
            cell.setContentsMargins(0, 0, 0, 0)

            lbl = QLabel(label)
            set_theme_stylesheet(lbl, "color: {color:muted}; font-size: 15px; letter-spacing: 1px;")
            cell.addWidget(lbl)

            value_row = QHBoxLayout()
            value_row.setSpacing(3)
            value_row.setContentsMargins(0, 0, 0, 0)
            val = QLabel(value)
            val.setFont(ui_font(22, True, numeric=True))
            set_theme_stylesheet(val, f"color: {{color:text}}; font-family: '{typography.NUMBER_FAMILY}'; font-size: 30px; font-weight: 600; background: transparent;")
            value_row.addWidget(val, 0, Qt.AlignmentFlag.AlignBottom)

            unit_lbl = QLabel(unit)
            set_theme_stylesheet(
                unit_lbl,
                "color: {color:faint}; font-size: 11px; background: transparent; padding-bottom: 3px;",
            )
            value_row.addWidget(unit_lbl, 0, Qt.AlignmentFlag.AlignBottom)
            # 先入布局再隐藏：提前 setVisible(True) 会让它在构造期闪成顶层小窗。
            if not unit:
                unit_lbl.hide()
            value_row.addStretch(1)
            cell.addLayout(value_row)

            holder = QWidget()
            holder.setLayout(cell)
            row.addWidget(holder,1)
            self._cells.append((val, unit_lbl))

        row.addStretch(1)
        self.lbl_footnote = QLabel("")
        self.lbl_footnote.setWordWrap(False)
        self.lbl_footnote.setMaximumWidth(300)
        self.lbl_footnote.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_footnote.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        set_theme_stylesheet(self.lbl_footnote, "color: {color:faint}; font-size: 10px;")
        row.addWidget(self.lbl_footnote, 0, Qt.AlignmentFlag.AlignBottom)

    def set_value(self, index: int, value: str, color: str | None = None) -> None:
        if not 0 <= index < len(self._cells):
            return
        label = self._cells[index][0]
        label.setText(value)
        if color:
            set_theme_stylesheet(label, f"color: {{color:{color}}}; font-family: '{typography.NUMBER_FAMILY}'; font-size: 30px; font-weight: 600; background: transparent;")

    def set_footnote(self, text: str) -> None:
        self.lbl_footnote.setText(text)
        self.lbl_footnote.setToolTip(text)


class SectionCard(SoftCard):
    """框体：牌匾抬头 + 内容区。table 放进来后自动去边框。"""

    def __init__(self, title: str, meta: str = "", *, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("panelCard")
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)

        head = PlaqueBand(radius=4, square_bottom=True)
        head.setObjectName("bandBar")
        head.setFixedHeight(56)
        head_row = QHBoxLayout(head)
        head_row.setContentsMargins(16, 0, 16, 0)
        head_row.setSpacing(8)
        pip = QLabel("◆")
        set_theme_stylesheet(pip, "color: {color:accent2}; font-size: 7px; background: transparent;")
        head_row.addWidget(pip)
        self.lbl_title = QLabel(title)
        set_theme_stylesheet(
            self.lbl_title,
            "color: {color:band_text}; font-family: 'Source Han Serif SC'; font-size: 23px; font-weight: 600; background: transparent;",
        )
        head_row.addWidget(self.lbl_title)
        head_row.addStretch(1)
        self.lbl_meta = QLabel(meta)
        set_theme_stylesheet(self.lbl_meta, "color: {color:band_muted}; font-size: 10px; background: transparent;")
        head_row.addWidget(self.lbl_meta)
        self._head_row = head_row
        box.addWidget(head)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(1, 0, 1, 1)
        self.body.setSpacing(0)
        body_holder = QWidget()
        body_holder.setLayout(self.body)
        box.addWidget(body_holder, 1)

    def set_meta(self, text: str) -> None:
        self.lbl_meta.setText(text)

    def add_band_action(self, widget: QWidget) -> QWidget:
        """把紧凑按钮放进牌匾抬头右侧（高度受限于 34px 条带）。"""
        widget.setProperty("class", "tinyButton")
        set_theme_stylesheet(
            widget,
            "color: {color:band_text}; background: {color:band2};"
            "border: 1px solid {color:gold_line}; border-radius: 7px;"
            "padding: 2px 10px; font-size: 11px; min-height: 14px;",
        )
        self._head_row.addWidget(widget)
        return widget

    def set_title(self, text: str) -> None:
        self.lbl_title.setText(text)

    def add_table(self, table: QTableWidget) -> QTableWidget:
        table.setObjectName("tableInCard")
        table.setFrameShape(QFrame.Shape.NoFrame)
        table.setAlternatingRowColors(False)
        # 表格与卡片同底：行只留分隔线，四角由卡片的圆角负责，避免方角溢出
        table.viewport().setAutoFillBackground(False)
        self.body.addWidget(table, 1)
        return table


class NoteBar(QFrame):
    """口径说明条：金线左脉 + 淡底，替代原来平涂的 CardWidget 提示块。"""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("noteBar")
        box=QVBoxLayout(self)
        box.setContentsMargins(10,4,10,4)
        box.setSpacing(4)
        button=QToolButton()
        button.setText("查看统计口径")
        button.setCheckable(True)
        button.setToolTip(text)
        button.setStyleSheet("border: none; padding: 2px; min-height: 18px; background: transparent;")
        box.addWidget(button,0,Qt.AlignmentFlag.AlignLeft)
        self.lbl=QLabel(text)
        self.lbl.setWordWrap(True)
        set_theme_stylesheet(self.lbl,"color: {color:muted}; font-size: 12px; background: transparent;")
        box.addWidget(self.lbl)
        self.lbl.hide()
        button.toggled.connect(self.lbl.setVisible)
        button.toggled.connect(lambda checked: button.setText("收起统计口径" if checked else "查看统计口径"))

    def set_text(self, text: str) -> None:
        self.lbl.setText(text)


class FilterCard(QFrame):
    """过滤条卡：与 FilterBar 同层级的视觉容器，供自定义控件的页面复用。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setProperty("class", "CardWidget")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(14, 9, 14, 9)
        self.box.setSpacing(8)

    def add_row(self, spacing: int = 10) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(spacing)
        self.box.addLayout(row)
        return row

    def finish_row(self, row: QHBoxLayout, export_slot=None) -> QHBoxLayout:
        row.addStretch(1)
        if export_slot is not None:
            row.addWidget(export_slot)
        return row


def field_label(text: str) -> QLabel:
    """过滤条里的小标签，与 FilterBar 的字号一致。"""
    label = QLabel(text)
    set_theme_stylesheet(label, "color: {color:muted}; font-size: 12px;")
    return label


def add_fields(row: QHBoxLayout, pairs: list[tuple[str | None, QWidget]]) -> QHBoxLayout:
    """按 (标签, 控件) 顺序往一行里塞，标签为空则只放控件。"""
    for label, widget in pairs:
        if label:
            row.addWidget(field_label(label))
        row.addWidget(widget)
    return row



def hint_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    set_theme_stylesheet(label, "color: {color:faint}; font-size: 11px; padding-left: 2px;")
    return label


def page_margins() -> tuple[int, int, int, int]:
    """全站统一页边距，保证换页时标题基线不跳动。"""
    return 12, 0, 16, 14


def make_page_layout(page: QWidget, spacing: int = 11) -> QVBoxLayout:
    layout = QVBoxLayout(page)
    layout.setContentsMargins(*page_margins())
    layout.setSpacing(spacing)
    return layout
