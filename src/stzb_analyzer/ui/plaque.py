"""牌匾质感：把「深红横幅」从平涂色块做成有厚度的漆面板。

分层（自下而上）：
  1 多段竖向渐变  2 椭圆受光  3 顶部内高光  4 底部内阴影
  5 细噪点纹理    6 金色渐变包边 + 内圈细线
另附 BackdropStack（页面暗角 + 噪点）与 SoftCard（卡片顶部内高光）。
"""
from __future__ import annotations

import random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QFrame, QStackedWidget, QWidget

from ..constants import COLORS
from .materials import paint_banner, copper_frame, tone

_NOISE: QPixmap | None = None


def noise_pixmap() -> QPixmap:
    """固定种子的 64×64 噪点，用来给色块加“材质”。"""
    global _NOISE
    if _NOISE is None:
        size = 64
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        rng = random.Random(20261022)
        for y in range(size):
            for x in range(size):
                painter.setPen(QColor(255, 255, 255, rng.randint(0, 30)))
                painter.drawPoint(x, y)
        painter.end()
        _NOISE = pixmap
    return _NOISE


def _plate_path(rect: QRectF, radius: float, square_bottom: bool) -> QPainterPath:
    radius = min(radius, rect.height() / 2, rect.width() / 2)
    if radius <= 0:
        path = QPainterPath()
        path.addRect(rect)
        return path
    bottom_left = 0.0 if square_bottom else radius
    bottom_right = 0.0 if square_bottom else radius
    path = QPainterPath()
    path.moveTo(rect.left() + radius, rect.top())
    path.lineTo(rect.right() - radius, rect.top())
    path.arcTo(QRectF(rect.right() - 2 * radius, rect.top(), 2 * radius, 2 * radius), 90, -90)
    path.lineTo(rect.right(), rect.bottom() - bottom_right)
    path.arcTo(QRectF(rect.right() - 2 * bottom_right, rect.bottom() - 2 * bottom_right, 2 * bottom_right, 2 * bottom_right), 0, -90)
    path.lineTo(rect.left() + bottom_left, rect.bottom())
    path.arcTo(QRectF(rect.left(), rect.bottom() - 2 * bottom_left, 2 * bottom_left, 2 * bottom_left), 270, -90)
    path.lineTo(rect.left(), rect.top() + radius)
    path.arcTo(QRectF(rect.left(), rect.top(), 2 * radius, 2 * radius), 180, -90)
    path.closeSubpath()
    return path


class PlaqueBand(QWidget):
    """深色牌匾条：所有层次在 paintEvent 里一次画完。"""

    def __init__(self, radius: float = 12, square_bottom: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self._radius = radius
        self._square_bottom = square_bottom
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        paint_banner(painter, QRectF(self.rect()).adjusted(.5,.5,-.5,-.5), hero=self.height()>75)


class BackdropStack(QStackedWidget):
    """页面背景：底渐变 + 顶部暖光 + 四角暗角 + 细噪点。"""

    def paintEvent(self, event):  # noqa: N802 - Qt 命名
        painter = QPainter(self)
        rect = QRectF(self.rect())
        wide, high = rect.width(), rect.height()

        base = QLinearGradient(0, 0, 0, high)
        base.setColorAt(0.0, QColor(COLORS["bg_soft"]))
        base.setColorAt(1.0, QColor(COLORS["bg"]))
        painter.fillRect(rect, base)

        light = QRadialGradient(QPointF(wide * 0.42, -high * 0.12), max(wide, high) * 0.85)
        warm = QColor(255, 190, 140)
        warm.setAlpha(16)
        fade = QColor(255, 190, 140)
        fade.setAlpha(0)
        light.setColorAt(0.0, warm)
        light.setColorAt(1.0, fade)
        painter.fillRect(rect, light)

        # 顶栏牌匾投在内容上的阴影（模拟外投影，避免用 graphics effect）
        cast = QLinearGradient(0, 0, 0, 26)
        cast.setColorAt(0.0, QColor(0, 0, 0, 110))
        cast.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(QRectF(0, 0, wide, 26), cast)

        vignette = QRadialGradient(QPointF(wide * 0.5, high * 0.46), max(wide, high) * 0.72)
        vignette.setColorAt(0.55, QColor(0, 0, 0, 0))
        vignette.setColorAt(1.0, QColor(0, 0, 0, 96))
        painter.fillRect(rect, vignette)

        painter.setOpacity(0.4)
        painter.drawTiledPixmap(self.rect(), noise_pixmap())


class SoftCard(QFrame):
    """卡片：在 QSS 背景之上补顶部内高光与底部内阴影。"""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter=QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(tone("text",18),1))
        painter.drawLine(5,1,self.width()-5,1)
