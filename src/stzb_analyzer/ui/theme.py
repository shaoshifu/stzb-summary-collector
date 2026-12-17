from __future__ import annotations

from ..constants import COLORS
from . import typography


def build_theme_qss() -> str:
    """按当前语义色生成样式，不缓存主题切换前的颜色。"""
    C = COLORS
    return f"""
QWidget {{
    color: {C['text']}; font-family: "{typography.BODY_FAMILY}", "Microsoft YaHei UI";
    font-size: 14px; selection-background-color: {C['selection']};
    selection-color: {C['accent2']};
}}
QMainWindow, QDialog {{ background: {C['bg']}; }}
QWidget#appRoot {{ background: {C['bg']}; }}
QStackedWidget {{ background: {C['bg']}; }}
QLabel {{ background: transparent; border: none; }}
QLabel[role="eyebrow"] {{ color: {C['faint']}; font-size: 10px; letter-spacing: 2px; }}
QLabel[role="section"] {{ color: {C['accent2']}; font-family: "{typography.TITLE_FAMILY}"; font-size: 14px; font-weight: 600; }}
#topHeader {{ background: {C['surface']}; border: none; border-bottom: 1px solid {C['border']}; }}
#topHeader QLabel {{ background: transparent; border: none; }}
#sidebar {{ background: {C['sidebar']}; border: none; }}
#sidebar QLabel {{ color: {C['sidebar_muted']}; }}
#sidebar QLabel#sideBrand {{ color: {C['sidebar_text']}; font-family: "{typography.TITLE_FAMILY}"; font-size: 25px; font-weight: bold; }}
#sidebar QLabel#sideSection {{ color: {C['sidebar_muted']}; font-size: 10px; letter-spacing: 2px; padding: 16px 12px 6px 12px; }}
#sidebar QScrollArea, #sidebar QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
#navButton {{
    background: transparent; color: {C['sidebar_muted']}; border: 1px solid transparent;
    border-radius: 10px; padding: 10px 12px; text-align: left; font-size: 13px;
}}
#navButton:hover {{ background: {C['sidebar_hover']}; color: {C['sidebar_text']}; }}
#navButton:checked {{ background: {C['nav_checked']}; color: {C['sidebar_text']}; border: 1px solid {C['nav_border']}; font-weight: 600; }}
QFrame[class="CardWidget"], QWidget[class="CardWidget"] {{
    background: {C['surface']}; border: 1px solid {C['border']}; border-radius: 16px;
}}
QFrame[class="CardWidget"] QLabel {{ border: none; background: transparent; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {C['surface']}; color: {C['text']}; border: 1px solid {C['border']};
    border-radius: 9px; padding: 7px 10px; min-height: 20px;
    font-size: 13px; selection-background-color: {C['selection']};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {C['accent']}; background: {C['focus']}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {C['disabled_text']}; background: {C['disabled_bg']}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{ background: {C['surface']}; color: {C['text']}; border: 1px solid {C['border']}; padding: 6px; selection-background-color: {C['selection']}; }}
QPushButton, QToolButton {{
    background: {C['surface']}; color: {C['text']}; border: 1px solid {C['border']};
    border-radius: 9px; padding: 8px 13px; font-size: 13px; min-height: 18px; font-weight: 500;
}}
QPushButton:hover, QToolButton:hover {{ background: {C['surface2']}; border-color: {C['hover_border']}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {C['selection']}; }}
QPushButton:disabled, QToolButton:disabled {{ background: {C['disabled_bg']}; color: {C['disabled_text']}; border-color: {C['border']}; }}
QPushButton[class="primaryButton"], QPushButton#primaryButton {{ background: {C['primary']}; color: {C['primary_text']}; border: 1px solid {C['primary']}; font-weight: 600; }}
QPushButton[class="primaryButton"]:hover, QPushButton#primaryButton:hover {{ background: {C['primary_hover']}; color: {C['primary_text']}; }}
QPushButton[class="primaryButton"]:disabled, QPushButton#primaryButton:disabled {{ background: {C['disabled_bg']}; color: {C['disabled_text']}; border-color: {C['disabled_bg']}; }}
QTableWidget {{
    background: {C['surface']}; alternate-background-color: {C['table_alt']};
    color: {C['text']}; border: 1px solid {C['border']}; border-radius: 12px;
    gridline-color: {C['border']}; selection-background-color: {C['selection']};
    selection-color: {C['accent2']}; outline: none; font-size: 13px;
}}
QTableWidget::item {{ padding: 8px 8px; border: none; border-bottom: 1px solid {C['line']}; }}
QTableWidget::item:selected {{ background: {C['selection']}; color: {C['accent2']}; }}
QHeaderView {{ background: {C['surface2']}; border: none; }}
QHeaderView::section {{ background: {C['surface2']}; color: {C['muted']}; border: none; border-bottom: 1px solid {C['border']}; padding: 9px 10px; font-size: 12px; font-weight: 600; }}
QHeaderView::section:hover {{ color: {C['accent']}; background: {C['surface3']}; }}
QTableCornerButton::section {{ background: {C['surface2']}; border: none; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {C['scroll_handle']}; border-radius: 3px; min-height: 28px; }}
QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {C['scroll_handle']}; border-radius: 3px; min-width: 28px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QCheckBox {{ spacing: 8px; color: {C['muted']}; font-size: 12px; padding: 4px 0; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 1px solid {C['indicator_border']}; background: {C['surface']}; }}
QCheckBox::indicator:hover {{ border: 1px solid {C['accent']}; }}
QCheckBox::indicator:checked {{ background: {C['primary']}; border: 1px solid {C['indicator_checked']}; }}
QProgressBar {{ border: none; border-radius: 6px; background: {C['surface3']}; text-align: center; color: {C['text']}; min-height: 12px; }}
QProgressBar::chunk {{ border-radius: 6px; background: {C['accent']}; }}
QGroupBox {{ background: transparent; border: 1px solid {C['line']}; border-radius: 11px; margin-top: 14px; padding-top: 10px; font-weight: 600; font-size: 12px; color: {C['accent2']}; }}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 16px; padding: 0 6px; }}
QTabWidget::pane {{ background: transparent; border: none; padding: 2px; }}
QTabBar::tab {{ background: {C['bg_soft']}; color: {C['muted']}; border: none; border-radius: 8px; padding: 7px 18px; margin: 2px 5px 2px 0; }}
QTabBar::tab:selected {{ background: {C['selection']}; color: {C['accent2']}; font-weight: 600; }}
QTextEdit, QPlainTextEdit {{ background: {C['surface']}; border: 1px solid {C['border']}; border-radius: 12px; padding: 12px; color: {C['text']}; }}
QSplitter::handle {{ background: transparent; width: 8px; height: 8px; }}
QSplitter::handle:hover {{ background: {C['selection']}; border-radius: 3px; }}
QToolTip {{ background: {C['primary']}; color: {C['primary_text']}; border: 1px solid {C['gold_line']}; padding: 8px; }}
QFrame#panelCard {{ background: {C['surface']}; border: 1px solid {C['card_border']}; border-radius: 14px; }}
#bandBar QLabel {{ background: transparent; border: none; }}
QFrame#noteBar {{
    background: {C['surface2']}; border: 1px solid {C['line']};
    border-left: 2px solid {C['gold_line']}; border-radius: 9px;
}}
QTableWidget#tableInCard {{ border: none; border-radius: 0; background: transparent; alternate-background-color: transparent; }}
QTableWidget#tableInCard::item {{ border-bottom: 1px solid {C['line']}; }}
QFrame#panelCard QLabel {{ background: transparent; border: none; }}
QListWidget#teamList, QListWidget#variantList {{ background: transparent; border: none; outline: none; }}
QListWidget#teamList::item, QListWidget#variantList::item {{ background: transparent; border: none; }}
QListWidget#teamList::item:selected, QListWidget#variantList::item:selected {{ background: transparent; color: {C['text']}; }}
QListWidget#teamList::item:hover, QListWidget#variantList::item:hover {{ background: transparent; }}
QLineEdit#searchField {{ background: {C['surface2']}; border: 1px solid {C['border']}; border-radius: 9px; padding: 6px 10px; font-size: 12px; }}

/* 赤旌 · 玄甲: compact native controls, clean data surfaces. */
#topHeader {{ background: {C['bg_soft']}; border-bottom: 1px solid {C['gold_line']}; }}
#sidebar QScrollArea QWidget {{ background: transparent; }}
#sidebar QLabel#sideSection {{ font-size: 11px; padding: 10px 10px 5px 10px; letter-spacing: 1px; }}
#navButton {{ border-radius: 4px; padding: 8px 10px; min-height: 18px; font-size: 13px; }}
#navButton:checked {{ border-left: 3px solid {C['nav_border']}; padding-left: 8px; }}
QFrame[class="CardWidget"], QWidget[class="CardWidget"], QFrame#panelCard {{ border-radius: 5px; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ border-radius: 4px; padding: 6px 9px; min-height: 20px; font-size: 13px; }}
QPushButton, QToolButton {{ border-radius: 4px; padding: 6px 11px; min-height: 18px; font-size: 13px; }}
QPushButton[class="primaryButton"] {{ border-color: {C['nav_border']}; }}
QTableWidget {{ border-radius: 4px; font-size: 14px; }}
QTableWidget::item {{ padding: 8px; }}
QHeaderView::section {{ font-size: 12px; background: {C['surface2']}; padding: 10px 8px; }}
QTableWidget#tableInCard {{ background: {C['surface']}; alternate-background-color: {C['table_alt']}; }}
QFrame#noteBar {{ border-radius: 4px; }}
QTabBar::tab {{ border-radius: 4px; }}
QGroupBox, QTextEdit, QPlainTextEdit {{ border-radius: 5px; }}
QLineEdit#searchField {{ border-radius: 4px; }}

/* 专项精修：冷黑数据层，织物仅进入仪式性区域。 */
#sidebar QLabel#sideSection {{ font-size: 14px; padding: 10px 14px 4px 14px; letter-spacing: 1px; }}
#navButton {{ border-radius: 2px; padding: 8px 14px; min-height: 25px; font-size: 18px; }}
#navButton:checked {{ color: {C['sidebar_text']}; border: none; padding-left: 14px; background: transparent; }}
QFrame#panelCard {{ background: {C['surface']}; border: 1px solid {C['line']}; border-radius: 2px; }}
QHeaderView::section {{ background: {C['band2']}; color: {C['band_text']}; font-size: 16px; font-weight: 500; }}
QTableWidget#tableInCard {{ background: {C['surface']}; }}
QFrame#noteBar {{ background: transparent; border: none; border-top: 1px solid {C['line']}; }}
QPushButton[role="rowArrow"] {{ border: none; background: transparent; font-size: 26px; padding: 0; }}
"""


# 保留历史导出；运行时切换请调用 build_theme_qss()。
DARK_THEME_QSS = build_theme_qss()
