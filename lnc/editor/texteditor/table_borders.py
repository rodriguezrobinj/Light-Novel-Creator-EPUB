"""Diagrama interactivo y utilidades de bordes individuales por celda para el diálogo «Editar tabla»."""

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from lnc.motor import convert

CELL_BORDER_ROLE = Qt.ItemDataRole.UserRole + 1

EDGE_LABELS = {
    "top": "Borde superior",
    "bottom": "Borde inferior",
    "left": "Borde izquierdo",
    "right": "Borde derecho",
    "inner_h": "Borde interior horizontal",
    "inner_v": "Borde interior vertical",
}

CELL_BORDER_STYLES = (
    ("Sólido", "solid"),
    ("Doble", "double"),
    ("Punteado", "dotted"),
    ("Discontinuo", "dashed"),
    ("Sin borde", "none"),
)


def summarize_selection_edges(rects, bmap, selected, options, rows, cols, colors=None, style=""):
    """Estado efectivo de cada lado de las celdas selected: ({edge: (ancho, estilo, color) | None si mixto},
    hay_interior_h, hay_interior_v)."""
    if not selected:
        return {}, False, False
    occ = {}
    for r, c, rs, cs in rects:
        for rr in range(r, r + rs):
            for cc in range(c, c + cs):
                occ[rr, cc] = (r, c, rs, cs)

    def neighbors_of(r, c, rs, cs, side):
        if side == "top":
            return {occ[r - 1, cc] for cc in range(c, c + cs) if (r - 1, cc) in occ}
        if side == "bottom":
            return {occ[r + rs, cc] for cc in range(c, c + cs) if (r + rs, cc) in occ}
        if side == "left":
            return {occ[rr, c - 1] for rr in range(r, r + rs) if (rr, c - 1) in occ}
        return {occ[rr, c + cs] for rr in range(r, r + rs) if (rr, c + cs) in occ}

    samples = {edge: [] for edge in EDGE_LABELS}
    colors = convert.table_colors(options) if colors is None else colors
    for r, c, rs, cs in rects:
        if (r, c) not in selected:
            continue
        first_r, last_r = r == 0, r + rs == rows
        first_c, last_c = c == 0, c + cs == cols
        own = bmap.get((r, c)) or {}
        for side in convert.BORDER_SIDES:
            nbs = neighbors_of(r, c, rs, cs, side)
            has_in = any((nr, nc) in selected for nr, nc, _, _ in nbs)
            has_out = not nbs or any((nr, nc) not in selected for nr, nc, _, _ in nbs)
            eff = convert.effective_cell_border(
                options, side, first_r, last_r, first_c, last_c, own.get(side), colors, style
            )
            if has_out:
                samples[side].append(eff)
            if has_in:
                samples["inner_h" if side in ("top", "bottom") else "inner_v"].append(eff)

    states = {}
    for edge, vals in samples.items():
        if not vals:
            continue
        first_v = vals[0]
        states[edge] = first_v if all(v == first_v for v in vals) else None
    return states, bool(samples["inner_h"]), bool(samples["inner_v"])


def edge_matches_spec(states, edge, spec, options, colors=None, style=""):
    """True si todos los lados afectados por edge ya tienen exactamente el borde que produciría spec."""
    if not spec or spec.get("style") == "none":
        return False
    colors = convert.table_colors(options) if colors is None else colors
    t_style = style or next((o for o in options if o in convert.TABLE_STYLES), "")
    base_col = colors.get("borde") or ("#00219b" if t_style == "juego" else "#888888")
    want_style = spec.get("style") or "solid"
    want_w = int(spec.get("width") or 0) or (3 if want_style == "double" else 1)
    if want_style == "double" and want_w < 3:
        want_w = 3
    want_col = (spec.get("color") or base_col).lower()
    want = (want_w, want_style, want_col)

    if edge == "outer":
        keys = [k for k in ("top", "bottom", "left", "right") if k in states]
    elif edge == "all":
        keys = list(states)
    else:
        keys = [edge] if edge in states else []
    if not keys:
        return False
    for k in keys:
        cur = states.get(k)
        if cur is None:
            return False
        if (cur[0], cur[1], (cur[2] or "").lower()) != want:
            return False
    return True


class BorderPreviewWidget(QWidget):
    """Diagrama interactivo de las celdas elegidas: muestra cada borde real y permite pulsarlo para aplicarlo o quitarlo."""
    edge_clicked = Signal(str)

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self._colors = colors
        self._states = {}
        self._inner_h = False
        self._inner_v = False
        self._hover = ""
        self.setFixedSize(108, 76)
        self.setMouseTracking(True)
        self.setToolTip("Pulsa directamente sobre un borde para aplicarlo o quitarlo")

    def set_state(self, states, inner_h=False, inner_v=False):
        self._states = dict(states or {})
        self._inner_h = bool(inner_h)
        self._inner_v = bool(inner_v)
        self.update()

    def _box(self):
        return QRectF(16, 14, self.width() - 32, self.height() - 28)

    def _edge_at(self, pos):
        box = self._box()
        x, y = pos.x(), pos.y()
        cx, cy = box.center().x(), box.center().y()
        tol = 9
        candidates = []
        if box.left() - tol <= x <= box.right() + tol:
            candidates.append((abs(y - box.top()), "top"))
            candidates.append((abs(y - box.bottom()), "bottom"))
            if self._inner_h:
                candidates.append((abs(y - cy), "inner_h"))
        if box.top() - tol <= y <= box.bottom() + tol:
            candidates.append((abs(x - box.left()), "left"))
            candidates.append((abs(x - box.right()), "right"))
            if self._inner_v:
                candidates.append((abs(x - cx), "inner_v"))
        best = min(candidates, default=(tol + 1, ""))
        return best[1] if best[0] <= tol else ""

    def mouseMoveEvent(self, event):
        edge = self._edge_at(event.position())
        if edge != self._hover:
            self._hover = edge
            self.setCursor(Qt.CursorShape.PointingHandCursor if edge else Qt.CursorShape.ArrowCursor)
            self.setToolTip(f"{EDGE_LABELS[edge]} — clic para aplicar o quitar"
                            if edge else "Pulsa directamente sobre un borde para aplicarlo o quitarlo")
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover:
            self._hover = ""
            self.unsetCursor()
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            edge = self._edge_at(event.position())
            if edge:
                self.edge_clicked.emit(edge)
                return
        super().mousePressEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(self._colors["line"]), 1))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(outer, 6, 6)

        box = self._box()
        cx, cy = box.center().x(), box.center().y()
        # Guías de esquina suaves para ubicar los bordes aunque estén ocultos
        tick = 5
        guide_pen = QPen(QColor("#cccccc"), 1)
        p.setPen(guide_pen)
        for px, py, dx, dy in (
            (box.left(), box.top(), -1, -1), (box.right(), box.top(), 1, -1),
            (box.left(), box.bottom(), -1, 1), (box.right(), box.bottom(), 1, 1),
        ):
            p.drawLine(QPointF(px, py), QPointF(px + dx * tick, py))
            p.drawLine(QPointF(px, py), QPointF(px, py + dy * tick))

        # Simula texto dentro de cada subcelda
        text_pen = QPen(QColor("#d8d8d8"), 2)
        p.setPen(text_pen)
        rows = [(box.top(), cy), (cy, box.bottom())] if self._inner_h else [(box.top(), box.bottom())]
        cols = [(box.left(), cx), (cx, box.right())] if self._inner_v else [(box.left(), box.right())]
        for y0, y1 in rows:
            ym = (y0 + y1) / 2
            for x0, x1 in cols:
                pad = max(6, (x1 - x0) * 0.22)
                p.drawLine(QPointF(x0 + pad, ym), QPointF(x1 - pad, ym))

        segments = [
            ("top", QLineF(box.left(), box.top(), box.right(), box.top()), True),
            ("bottom", QLineF(box.left(), box.bottom(), box.right(), box.bottom()), True),
            ("left", QLineF(box.left(), box.top(), box.left(), box.bottom()), False),
            ("right", QLineF(box.right(), box.top(), box.right(), box.bottom()), False),
        ]
        if self._inner_h:
            segments.append(("inner_h", QLineF(box.left(), cy, box.right(), cy), True))
        if self._inner_v:
            segments.append(("inner_v", QLineF(cx, box.top(), cx, box.bottom()), False))

        acc = QColor(self._colors["acc"])
        for edge, line, horizontal in segments:
            hovered = edge == self._hover
            state = self._states.get(edge, (0, "none", ""))
            if hovered:
                hl = QColor(acc)
                hl.setAlpha(46)
                p.setPen(QPen(hl, 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(line)
            if state is None:
                # Lados mixtos entre celdas seleccionadas
                pen = QPen(QColor("#999999"), 1.5, Qt.PenStyle.DashDotLine)
                p.setPen(pen)
                p.drawLine(line)
                continue
            bw, bs, bc = state
            if bw <= 0 or bs == "none":
                if hovered:
                    p.setPen(QPen(acc, 1, Qt.PenStyle.DashLine))
                    p.drawLine(line)
                continue
            col = QColor(bc) if bc and QColor(bc).isValid() else QColor("#555555")
            if bs == "double":
                pen = QPen(col, 1, Qt.PenStyle.SolidLine)
                p.setPen(pen)
                for off in (-1.3, 1.3):
                    if horizontal:
                        p.drawLine(line.translated(0, off))
                    else:
                        p.drawLine(line.translated(off, 0))
            else:
                qt_st = {
                    "dotted": Qt.PenStyle.DotLine,
                    "dashed": Qt.PenStyle.DashLine,
                }.get(bs, Qt.PenStyle.SolidLine)
                pen = QPen(col, max(1.0, min(3.5, float(bw))), qt_st)
                p.setPen(pen)
                p.drawLine(line)
        p.end()
