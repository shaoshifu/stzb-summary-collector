from __future__ import annotations

import json
import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette, QTextCursor
from PySide6.QtWidgets import QApplication, QLabel, QTableWidget, QTextEdit, QWidget

from ..constants import COLORS, GREEN_PALETTE, RED_PALETTE, THEME_PALETTES
from ..paths import app_data_dir
from .theme import build_theme_qss

_CURRENT_THEME = "red"
_HEX = re.compile(r"#[0-9a-fA-F]{6}(?![0-9a-fA-F])")
_TOKEN = re.compile(r"\{color:([a-z0-9_]+)\}")
_LEGACY_ROLES = {
    "#e4e1d7": "border", "#dfe9df": "selection", "#d9e1d7": "disabled_bg",
    "#39736d": "blue", "#26705a": "green", "#9c742c": "yellow",
    "#b84d4d": "red", "#78877f": "faint",
}


def current_theme() -> str:
    return _CURRENT_THEME


def _preferences_path() -> Path:
    return app_data_dir() / "ui_preferences.json"


def _read_preferences() -> dict:
    try:
        value = json.loads(_preferences_path().read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _select_theme(name: str) -> str:
    global _CURRENT_THEME
    name = name if isinstance(name, str) and name in THEME_PALETTES else "red"
    COLORS.update(THEME_PALETTES[name])
    _CURRENT_THEME = name
    return name


def load_theme() -> str:
    """在构建窗口前载入主题；缺少或无效设置默认红黑金。"""
    return _select_theme(_read_preferences().get("theme", "red"))


def _color_roles(source: dict[str, str]) -> dict[str, str]:
    roles = dict(_LEGACY_ROLES)
    # 优先本次切换前的颜色，兼容尚未改写的旧绿色局部样式。
    for palette in (GREEN_PALETTE, RED_PALETTE, source):
        for role, color in reversed(tuple(palette.items())):
            roles[color.lower()] = role
    return roles


def _tokenize(text: str, roles: dict[str, str]) -> str:
    return _HEX.sub(lambda match: "{color:" + roles[match[0].lower()] + "}"
                    if match[0].lower() in roles else match[0], text)


def _render(template: str) -> str:
    return _TOKEN.sub(lambda match: COLORS[match[1]], template)


def set_theme_stylesheet(widget: QWidget, template: str) -> None:
    """局部样式使用 {color:角色} 标记，避免不同角色同色时丢失语义。"""
    rendered = _render(template)
    widget.setStyleSheet(rendered)
    widget._theme_style_state = (rendered, template)


def _refresh_text(widget: QWidget, roles: dict[str, str]) -> None:
    style = widget.styleSheet()
    if style:
        previous, template = getattr(widget, "_theme_style_state", (None, None))
        if style != previous:
            template = _tokenize(style, roles)
        rendered = _render(template)
        if rendered != style:
            widget.setStyleSheet(rendered)
        widget._theme_style_state = (rendered, template)
    if isinstance(widget, QLabel) and widget.textFormat() != Qt.TextFormat.PlainText:
        text = widget.text()
        if "<" in text and _HEX.search(text):
            previous, template = getattr(widget, "_theme_text_state", (None, None))
            if text != previous:
                template = _tokenize(text, roles)
            rendered = _render(template)
            if rendered != text:
                widget.setText(rendered)
            widget._theme_text_state = (rendered, template)


def _refresh_table(table: QTableWidget, roles: dict[str, str]) -> None:
    blocked = table.blockSignals(True)
    try:
        for row in range(table.rowCount()):
            for column in range(table.columnCount()):
                item = table.item(row, column)
                if item is None or item.foreground().style() == Qt.BrushStyle.NoBrush:
                    continue
                color = item.foreground().color().name().lower()
                role = roles.get(color)
                if role and color != COLORS[role].lower():
                    item.setForeground(QColor(COLORS[role]))
    finally:
        table.blockSignals(blocked)


def _refresh_document(editor: QTextEdit, roles: dict[str, str]) -> None:
    # 只改已有字符格式，保留日志文本、滚动位置和光标，不重设 HTML。
    document = editor.document()
    changes = []
    block = document.begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid():
                fmt = fragment.charFormat()
                role = roles.get(fmt.foreground().color().name().lower())
                if role:
                    changes.append((fragment.position(), fragment.length(), role))
            iterator += 1
        block = block.next()
    for position, length, role in changes:
        cursor = QTextCursor(document)
        cursor.setPosition(position)
        cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
        fmt = cursor.charFormat()
        fmt.setForeground(QColor(COLORS[role]))
        cursor.mergeCharFormat(fmt)


def apply_theme(root: QWidget, name: str, persist: bool = True) -> str:
    """实时换色，不创建页面、不触发数据刷新、不改变采集线程或授权状态。"""
    roles = _color_roles(dict(COLORS))
    name = _select_theme(name)
    widgets = [root, *root.findChildren(QWidget)]
    updates_enabled = root.updatesEnabled()
    root.setUpdatesEnabled(False)
    try:
        for widget in widgets:
            if widget is not root:
                _refresh_text(widget, roles)
            if isinstance(widget, QTableWidget):
                _refresh_table(widget, roles)
            elif isinstance(widget, QTextEdit) and not widget.property("nativeThemeDocument"):
                _refresh_document(widget, roles)
        root.setStyleSheet(build_theme_qss())
        root.setProperty("theme", name)
        app = QApplication.instance()
        if app is not None:
            palette = QPalette(app.palette())
            for role, token in (
                (QPalette.ColorRole.Window, "bg"), (QPalette.ColorRole.WindowText, "text"),
                (QPalette.ColorRole.Base, "surface"), (QPalette.ColorRole.AlternateBase, "table_alt"),
                (QPalette.ColorRole.Text, "text"), (QPalette.ColorRole.Button, "surface2"),
                (QPalette.ColorRole.ButtonText, "text"), (QPalette.ColorRole.Highlight, "selection"),
                (QPalette.ColorRole.HighlightedText, "accent2"),
                (QPalette.ColorRole.PlaceholderText, "faint"),
            ):
                palette.setColor(role, QColor(COLORS[token]))
            app.setPalette(palette)
        for widget in widgets:
            hook = getattr(widget, "_on_app_theme_changed", None)
            if callable(hook):
                hook(name)
            widget.update()
    finally:
        root.setUpdatesEnabled(updates_enabled)
        root.update()
    if persist:
        preferences = _read_preferences()
        preferences["theme"] = name
        path = _preferences_path()
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(preferences, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
    return name
