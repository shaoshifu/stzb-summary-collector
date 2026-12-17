"""Bundled, offline UI fonts. No application/data-layer dependency changes."""
from __future__ import annotations

from functools import lru_cache
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
from ..paths import asset_dir

BODY_FAMILY = "Noto Sans SC"
TITLE_FAMILY = "Source Han Serif SC"
NUMBER_FAMILY = "Inter"
_loaded = False


def load_ui_fonts() -> None:
    global _loaded, BODY_FAMILY, TITLE_FAMILY, NUMBER_FAMILY
    if _loaded or QApplication.instance() is None:
        return
    root = asset_dir() / "ui" / "fonts"
    for filename, role in (("NotoSansSC-Regular.otf", "body"),
                           ("NotoSansSC-Medium.otf", "body-medium"),
                           ("SourceHanSerifSC-Heavy.ttf", "title"),
                           ("InterVariable.ttf", "number")):
        file = root / filename
        if not file.exists():
            continue
        identifier = QFontDatabase.addApplicationFont(str(file))
        families = QFontDatabase.applicationFontFamilies(identifier)
        if not families:
            continue
        if role == "body": BODY_FAMILY = families[0]
        elif role == "title": TITLE_FAMILY = families[0]
        elif role == "number": NUMBER_FAMILY = families[0]
    _loaded = True
    ui_font.cache_clear()
    QApplication.instance().setFont(ui_font(14))


@lru_cache(maxsize=80)
def ui_font(px: int, bold: bool = False, serif: bool = False, *, numeric: bool = False) -> QFont:
    families = ([TITLE_FAMILY, BODY_FAMILY, "Microsoft YaHei UI"] if serif else
                [NUMBER_FAMILY, BODY_FAMILY, "Microsoft YaHei UI"] if numeric else
                [BODY_FAMILY, "Microsoft YaHei UI"])
    font = QFont()
    font.setFamilies(families)
    font.setPixelSize(px)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    if numeric and hasattr(font, "setFeature"):
        font.setFeature(QFont.Tag("tnum"), 1)
    return font
