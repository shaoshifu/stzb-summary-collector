"""Live Qt iron, woven flag and bronze trim, sampled only from non-data art.

No page or table screenshot is used as a background. Source rectangles are
listed explicitly so decorative extraction is auditable.
"""
from functools import lru_cache
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap, QPainterPath
from PySide6.QtWidgets import QFrame, QWidget, QPushButton
from ..constants import COLORS
from ..paths import asset_dir
from .typography import ui_font


def tone(role,alpha=255):
    c=QColor(COLORS[role]);c.setAlpha(alpha);return c

def red_theme():
    return QColor(COLORS['bg']).lightness()<120

@lru_cache(maxsize=1)
def master_art():
    """The original concept sheet; QPixmap requires a live QApplication."""
    return QPixmap(str(asset_dir() / 'ui' / 'concept_master.png'))

@lru_cache(maxsize=1)
def faded_map():
    art=master_art(); result=art.copy(1110,62,472,181)
    layer=QPixmap(result.size());layer.fill(Qt.GlobalColor.transparent)
    q=QPainter(layer);q.drawPixmap(0,0,result)
    q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    fade=QLinearGradient(0,0,472,0)
    fade.setColorAt(0,QColor(255,255,255,0));fade.setColorAt(.38,QColor(255,255,255,255));fade.setColorAt(1,QColor(255,255,255,255))
    q.fillRect(layer.rect(),fade);q.end();return layer


def copper_frame(painter,rect,corners=True):
    painter.save();painter.setBrush(Qt.BrushStyle.NoBrush)
    grad=QLinearGradient(rect.topLeft(),rect.bottomLeft())
    for pos,col in ((0,tone('gold')),(.08,tone('gold_line')),(.5,tone('gold_line',140)),(.95,tone('accent2')),(1,tone('gold_line'))):grad.setColorAt(pos,col)
    painter.setPen(QPen(grad,1.4));painter.drawRect(rect.adjusted(1,1,-1,-1))
    painter.setPen(QPen(tone('gold_line',65),1));painter.drawRect(rect.adjusted(4,4,-4,-4))
    if corners and red_theme() and not master_art().isNull():
        # The four 42px source patches contain bronze guards only: no labels.
        size=min(42.,rect.height()*.45)
        patches=[(252,58,rect.left(),rect.top()),(1543,58,rect.right()-size,rect.top()),(252,208,rect.left(),rect.bottom()-size),(1543,208,rect.right()-size,rect.bottom()-size)]
        for i,(x,y,dx,dy) in enumerate(patches):
            painter.save()
            # Only the triangular guard is painted; the opaque corner square is
            # not copied into the live textile field.
            tl,tr,bl,br=QPointF(dx,dy),QPointF(dx+size,dy),QPointF(dx,dy+size),QPointF(dx+size,dy+size)
            points=((tl,tr,bl),(tl,tr,br),(tl,bl,br),(tr,bl,br))[i]
            path=QPainterPath(points[0]);path.lineTo(points[1]);path.lineTo(points[2]);path.closeSubpath()
            painter.setClipPath(path)
            painter.drawPixmap(QRectF(dx,dy,size,size),master_art(),QRectF(x,y,42,42))
            painter.restore()
    painter.restore()


def paint_banner(painter,rect,hero=False):
    painter.save();painter.setClipRect(rect)
    grad=QLinearGradient(rect.topLeft(),rect.bottomLeft())
    grad.setColorAt(0,tone('band'));grad.setColorAt(1,tone('band2'))
    painter.fillRect(rect,grad)
    art=master_art()
    if red_theme() and not art.isNull():
        # Continuous folds, not a tiny swatch stretched into horizontal streaks.
        painter.setOpacity(.94)
        painter.drawPixmap(rect,art,QRectF(655,68,245,89))
        shade=QLinearGradient(rect.topLeft(),rect.bottomLeft())
        shade.setColorAt(0,tone('band2',10));shade.setColorAt(1,tone('band2',90));painter.fillRect(rect,shade)
        if hero:
            width=min(620.,rect.width()*.47)
            painter.setOpacity(.94)
            painter.drawPixmap(QRectF(rect.right()-width,rect.top()+3,width,rect.height()-6),faded_map(),QRectF(0,0,472,181))
    painter.restore();copper_frame(painter,rect,True)


class SidebarFrame(QFrame):
    def paintEvent(self,event):
        super().paintEvent(event)
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r=QRectF(self.rect());art=master_art()
        if red_theme() and not art.isNull():
            # Quiet hammered iron from a clean field between brand and navigation.
            p.setOpacity(.8)
            for y in range(0,self.height(),90):
                p.drawPixmap(QRectF(0,y,self.width(),90),art,QRectF(91,193,135,35))
            p.setOpacity(1)
            # Large isolated flag strip and castle silhouette at the perimeter.
            p.drawPixmap(QRectF(0,0,54,208),art,QRectF(0,0,43,170))
            p.setOpacity(.48)
            p.drawPixmap(QRectF(0,self.height()-148,self.width(),70),art,QRectF(0,891,239,42))
            p.setOpacity(1)
            # Thin side armor is a no-text strip running along the art edge.
            p.drawPixmap(QRectF(self.width()-11,0,11,self.height()),art,QRectF(229,430,10,115))
            p.drawPixmap(QRectF(self.width()-42,0,42,28),art,QRectF(195,0,42,28))
            p.drawPixmap(QRectF(self.width()-42,self.height()-44,42,44),art,QRectF(195,948,42,44))
        p.setPen(QPen(tone('gold_line'),1));p.drawLine(self.width()-1,0,self.width()-1,self.height())


class BrandPlaque(QWidget):
    def __init__(self,parent=None):
        super().__init__(parent);self.setFixedHeight(187)
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mid=self.width()/2
        if red_theme():
            # Generated seal is a decorative brand mark, not report data or text UI.
            p.drawPixmap(QRectF(mid-34,18,68,71),master_art(),QRectF(89,27,68,71))
        else:
            p.setPen(QPen(tone('gold_line'),2));p.drawRect(QRectF(mid-29,20,58,66));p.setFont(ui_font(36,True,True));p.drawText(QRectF(mid-29,20,58,66),Qt.AlignmentFlag.AlignCenter,'率')
        p.setPen(tone('sidebar_text'));p.setFont(ui_font(39,True,True));p.drawText(QRectF(0,97,self.width(),52),Qt.AlignmentFlag.AlignCenter,'率土战报')
        p.setPen(tone('accent2'));p.setFont(ui_font(16,True,True));p.drawText(QRectF(0,150,self.width(),24),Qt.AlignmentFlag.AlignCenter,'赤旌 · 玄甲')
        p.setPen(QPen(tone('gold_line'),1));p.drawLine(16,184,self.width()-10,184)


class WarNavButton(QPushButton):
    def paintEvent(self,event):
        if self.isChecked():
            p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
            paint_banner(p,QRectF(self.rect()).adjusted(1,1,-1,-1))
            p.setPen(QPen(tone('gold'),3));p.drawLine(3,5,3,self.height()-5);p.end()
        super().paintEvent(event)


class CreatorSignature(QWidget):
    """Five live glyphs cast in bronze, without a secondary tagline."""
    text = '烧大仙出品'

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('creatorSignature')
        self.setAccessibleName(self.text)
        self.setFixedHeight(78)

    def paintEvent(self, event):
        from PySide6.QtGui import QFont, QTransform
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(ui_font(32, True, True))
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.5)
        path = QPainterPath()
        path.addText(0, 0, font, self.text)
        bounds = path.boundingRect()
        path.translate((self.width()-bounds.width())/2-bounds.left(),
                       (self.height()-bounds.height())/2-bounds.top())
        p.fillPath(QTransform().translate(0, 2).map(path), tone('bg'))
        gradient = QLinearGradient(0, 20, 0, 59)
        for position, role in ((0, 'text'), (.25, 'gold'), (.55, 'accent2'),
                               (.64, 'gold'), (1, 'gold_line')):
            gradient.setColorAt(position, tone(role))
        p.setPen(QPen(tone('gold_line'), .55))
        p.setBrush(gradient)
        p.drawPath(path)
