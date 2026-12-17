"""Wrapping filter controls without changing their signals or query behavior."""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QWidget


class FlowLayout(QLayout):
    def __init__(self,parent=None):
        super().__init__(parent)
        self._items=[]
        self._pending_label=None

    def addWidget(self,widget):
        if isinstance(widget,QLabel):
            if self._pending_label is not None:
                super().addWidget(self._pending_label)
            self._pending_label=widget
            return
        if self._pending_label is not None:
            group=QWidget()
            row=QHBoxLayout(group)
            row.setContentsMargins(0,0,0,0)
            row.setSpacing(6)
            row.addWidget(self._pending_label)
            row.addWidget(widget)
            self._pending_label=None
            super().addWidget(group)
        else:
            super().addWidget(widget)

    def addItem(self,item): self._items.append(item)
    def count(self): return len(self._items)
    def itemAt(self,index): return self._items[index] if 0<=index<len(self._items) else None
    def takeAt(self,index): return self._items.pop(index) if 0<=index<len(self._items) else None
    def addStretch(self,*args): pass
    def expandingDirections(self): return Qt.Orientation(0)
    def hasHeightForWidth(self): return True
    def heightForWidth(self,width): return self._arrange(QRect(0,0,width,0),True)
    def setGeometry(self,rect):
        super().setGeometry(rect)
        self._arrange(rect,False)

    def sizeHint(self): return self.minimumSize()

    def minimumSize(self):
        size=QSize(0,0)
        for item in self._items:
            if not item.isEmpty(): size=size.expandedTo(item.minimumSize())
        m=self.contentsMargins()
        return size+QSize(m.left()+m.right(),m.top()+m.bottom())

    def _arrange(self,rect,test):
        m=self.contentsMargins()
        area=rect.adjusted(m.left(),m.top(),-m.right(),-m.bottom())
        x,y,h=area.x(),area.y(),0
        gap=max(0,self.spacing())
        for item in self._items:
            if item.isEmpty(): continue
            hint=item.sizeHint()
            if hint.width()<=0 or hint.height()<=0: continue
            w=min(hint.width(),max(1,area.width()))
            if x>area.x() and x+w>area.right()+1:
                x=area.x();y+=h+gap;h=0
            if not test: item.setGeometry(QRect(x,y,w,hint.height()))
            x+=w+gap;h=max(h,hint.height())
        return y+h-rect.y()+m.bottom()
