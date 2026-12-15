# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Centro de Reportes — vista anclada con vista previa PDF + acciones de exportación.

Layout:
- Topbar: ← Volver | título | total proyecto
- Sidebar izquierdo (290px): tarjetas con los tipos de reporte
- Área central: QPdfView con la vista previa del PDF generado
- Barra inferior: Guardar PDF / Guardar Excel / Imprimir
"""
from __future__ import annotations

import contextlib
import functools
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

from shiboken6 import isValid
from PySide6.QtCore import Qt, QSize, QThread, Signal, QPoint, QSettings, QTimer
from PySide6.QtCore import QPointF, QRectF, QMimeData
from PySide6.QtGui import QColor, QDrag, QFont, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtPrintSupport import QPrinter, QPrintDialog
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
    QSpacerItem, QStackedLayout, QToolButton, QVBoxLayout, QWidget,
)

from core import pdf_reports, word_reports, odt_reports, ods_reports
from core import reporte_sub
from core import cache_reportes
from utils.icons import icon
from utils.i18n import tr, N_

# Tipos soportados por cada exportador (PDF y Print aplican siempre).
_EXCEL_TIPOS = {'presupuesto', 'acus', 'insumos', 'insumos_sub', 'metrados',
                'gastos_generales',
                'completo', 'cronograma_valorizado', 'cronograma_adquisiciones'}
_WORD_TIPOS = word_reports.tipos_soportados()
_ODT_TIPOS = odt_reports.tipos_soportados()
_ODS_TIPOS = ods_reports.tipos_soportados() | {
    'cronograma_valorizado', 'cronograma_adquisiciones',
}
_MPP_TIPOS = {'cronograma'}

# Secciones del Reporte Completo (código, etiqueta corta de la casilla).
# Las 8 primeras son secciones del núcleo HTML (pdf_reports, A4 portrait);
# las 'cron_*' usan los renderizadores ricos de cronograma (papel auto).
# El orden de esta lista ES el orden del documento final.
_SECCIONES_COMPLETO = [
    ('memoria_descriptiva',  N_('Memoria')),
    ('resumen',              N_('Resumen')),
    ('presupuesto',          N_('Presupuesto')),
    ('gastos_generales',     N_('Pie')),
    ('insumos',              N_('Insumos')),
    ('insumos_sub',          N_('Insumos x Sub')),
    ('acus',                 N_('ACU')),
    ('metrados',             N_('Metrados')),
    ('especificaciones',     N_('Especif.')),
    ('cron_gantt',           N_('Gantt')),
    ('cron_valorizado',      N_('Valorizado')),
    ('cron_adquisiciones',   N_('Adquisic.')),
    ('cron_curva',           N_('Curva S')),
]
_SECCIONES_NUCLEO = {c for c, _ in _SECCIONES_COMPLETO[:9]}

# Tarjeta del sidebar → sección del Reporte Completo. El orden de las
# tarjetas (arrastrables) define el orden de las secciones del Completo.
# 'completo' no mapea (es el agregado).
_CARD_A_SECCION = {
    'memoria_descriptiva':      'memoria_descriptiva',
    'resumen':                  'resumen',
    'presupuesto':              'presupuesto',
    'gastos_generales':         'gastos_generales',
    'insumos':                  'insumos',
    'insumos_sub':              'insumos_sub',
    'acus':                     'acus',
    'metrados':                 'metrados',
    'especificaciones':         'especificaciones',
    'cronograma':               'cron_gantt',
    'cronograma_valorizado':    'cron_valorizado',
    'cronograma_adquisiciones': 'cron_adquisiciones',
    'cronograma_curva_s':       'cron_curva',
}

# ── Paleta ────────────────────────────────────────────────────────────────────
ORANGE      = "#F37329"
ORANGE_DARK = "#C0621A"
ORANGE_SOFT = "#FEF5EB"
SLATE_900   = "#1F2A38"
SLATE_700   = "#2E3C52"
SLATE_500   = "#485A6C"
SLATE_300   = "#94A3B8"
SLATE_100   = "#E2E8F0"
SILVER_50   = "#FAFBFC"
SILVER_100  = "#F8F9FA"
WHITE       = "#FFFFFF"


# ── Tarjeta de reporte ────────────────────────────────────────────────────────

class _ReportCard(QPushButton):
    """Tarjeta clickeable para seleccionar un tipo de reporte."""
    def __init__(self, codigo: str, titulo: str, descripcion: str, icono: str, parent=None):
        super().__init__(parent)
        self.codigo = codigo
        self.setObjectName("reportCard")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(82)
        self.setMaximumHeight(82)

        hl = QHBoxLayout(self)
        hl.setContentsMargins(14, 12, 14, 12)
        hl.setSpacing(12)

        # Ícono cuadrado a la izquierda — pixmap del SVG elementary
        ico = QLabel()
        ico.setFixedSize(40, 40)
        ico.setAlignment(Qt.AlignCenter)
        ico.setPixmap(icon(icono).pixmap(26, 26))
        ico.setStyleSheet(
            f"background:{ORANGE_SOFT}; border-radius:8px;"
        )
        self._ico = ico
        self._icono_nombre = icono
        hl.addWidget(ico)

        # Texto: título + descripción
        col = QVBoxLayout()
        col.setSpacing(2)
        col.setContentsMargins(0, 0, 0, 0)
        # Título en una línea y descripción en dos, con «…» si no caben: con
        # QLabel a secas «Desagregado del Pie de Presupuesto» se salía de la
        # tarjeta y la tercera línea de la descripción quedaba cortada por
        # el alto fijo. El texto entero va en el tooltip de la tarjeta.
        from widgets.label_elidido import LabelElidido
        self._lbl_t = LabelElidido(tr(titulo), tooltip=False)
        self._lbl_t.setStyleSheet(f"color:{SLATE_900}; font-size:13px; font-weight:600;")
        self._lbl_d = LabelElidido(tr(descripcion), lineas=2, tooltip=False)
        self._lbl_d.setStyleSheet(f"color:{SLATE_500}; font-size:11px;")
        self._lbl_d.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        col.addWidget(self._lbl_t)
        col.addWidget(self._lbl_d, stretch=1)
        hl.addLayout(col, stretch=1)

        self._press_pos: QPoint | None = None

        # Pista de descubrimiento: la tarjeta se puede arrastrar para
        # reordenar (y ese orden gobierna el Reporte Completo).
        from utils.tooltip import set_tooltip
        set_tooltip(self, tr(titulo) + "\n" + tr(descripcion) + "\n\n"
                    + tr("Clic para ver el reporte.") + "\n↕ "
                    + tr("Arrastra para cambiar el orden — también define "
                         "el orden de las secciones del Reporte Completo."))

        self._update_style(False)

    # ── Arrastre para reordenar (el orden define el del Reporte Completo) ──
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press_pos = e.position().toPoint()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if (self._press_pos is not None
                and (e.buttons() & Qt.LeftButton)
                and ((e.position().toPoint() - self._press_pos).manhattanLength()
                     >= QApplication.startDragDistance())):
            self.setDown(False)
            md = QMimeData()
            md.setData(_CardsPanel.MIME, self.codigo.encode('utf-8'))
            drag = QDrag(self)
            drag.setMimeData(md)
            pm = self.grab()
            drag.setPixmap(pm)
            drag.setHotSpot(self._press_pos)
            self._press_pos = None
            drag.exec(Qt.MoveAction)
            return
        super().mouseMoveEvent(e)

    def _update_style(self, active: bool):
        # Reglas comunes: los QLabels internos deben llevar background
        # transparente y border:none — si no, Qt les pinta su rectángulo
        # blanco por defecto y se ve "sucio" cuando el card está naranja.
        labels_ss = (
            "QPushButton#reportCard QLabel {"
            " background:transparent; border:none; }"
        )
        if active:
            self.setStyleSheet(
                f"QPushButton#reportCard {{ background:{ORANGE_SOFT};"
                f"  border:2px solid {ORANGE}; border-radius:10px;"
                f"  padding:0px; text-align:left; }}"
                f"QPushButton#reportCard:hover {{ background:{ORANGE_SOFT}; }}"
                + labels_ss
            )
            self._ico.setStyleSheet(
                f"background:{ORANGE}; border-radius:8px;"
            )
        else:
            self.setStyleSheet(
                f"QPushButton#reportCard {{ background:{WHITE};"
                f"  border:1px solid {SLATE_100}; border-radius:10px;"
                f"  padding:0px; text-align:left; }}"
                f"QPushButton#reportCard:hover {{ background:{SILVER_100};"
                f"  border-color:{ORANGE}; }}"
                + labels_ss
            )
            self._ico.setStyleSheet(
                f"background:{ORANGE_SOFT}; border-radius:8px;"
            )

    def nextCheckState(self):
        # Solo permitir activar; desactivación la maneja el grupo
        if not self.isChecked():
            self.setChecked(True)

    def setChecked(self, checked: bool):
        super().setChecked(checked)
        self._update_style(checked)


# ── Worker thread para generar PDF sin bloquear UI ────────────────────────────

class _CardsPanel(QWidget):
    """Contenedor de las tarjetas del sidebar con reordenamiento por arrastre.
    Al soltar, reordena el layout y emite el nuevo orden de códigos."""

    MIME = 'application/x-ingeppto-reportcard'
    orden_cambiado = Signal(list)   # códigos en el nuevo orden visual

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._vl = QVBoxLayout(self)
        self._vl.setContentsMargins(12, 12, 12, 12)
        self._vl.setSpacing(8)
        self._drop_y: float | None = None   # y de la línea indicadora de drop

    def layout_cards(self) -> QVBoxLayout:
        return self._vl

    def _cards(self) -> list:
        out = []
        for i in range(self._vl.count()):
            w = self._vl.itemAt(i).widget()
            if isinstance(w, _ReportCard):
                out.append(w)
        return out

    def _target_index(self, y: float, cards: list) -> int:
        """Índice de inserción: primera tarjeta cuyo centro queda bajo el cursor."""
        for i, c in enumerate(cards):
            if y < c.y() + c.height() / 2:
                return i
        return len(cards)

    def _gap_y(self, target: int, cards: list) -> float:
        """Posición vertical del hueco `target` (donde se dibuja la línea)."""
        if target <= 0:
            return max(3.0, cards[0].y() - self._vl.spacing() / 2)
        if target >= len(cards):
            c = cards[-1]
            return c.y() + c.height() + self._vl.spacing() / 2
        arriba = cards[target - 1]
        return (arriba.y() + arriba.height() + cards[target].y()) / 2

    def _set_drop_y(self, val):
        if val != self._drop_y:
            self._drop_y = val
            self.update()

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(self.MIME):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if not e.mimeData().hasFormat(self.MIME):
            return
        e.acceptProposedAction()
        cards = self._cards()
        if not cards:
            return
        y = e.position().y()
        # Auto-scroll del QScrollArea cuando el cursor ronda los bordes
        viewport = self.parentWidget()
        sa = viewport.parentWidget() if viewport is not None else None
        if isinstance(sa, QScrollArea):
            y_vp = self.mapTo(viewport, e.position().toPoint()).y()
            sb = sa.verticalScrollBar()
            if y_vp < 50:
                sb.setValue(sb.value() - 14)
            elif y_vp > viewport.height() - 50:
                sb.setValue(sb.value() + 14)
        # Línea indicadora del punto de inserción. Si soltar ahí no cambia
        # nada (mismo lugar de la tarjeta arrastrada), no se muestra.
        codigo = bytes(e.mimeData().data(self.MIME)).decode('utf-8')
        target = self._target_index(y, cards)
        idx_src = next((i for i, c in enumerate(cards) if c.codigo == codigo), None)
        if idx_src is not None and target in (idx_src, idx_src + 1):
            self._set_drop_y(None)
        else:
            self._set_drop_y(self._gap_y(target, cards))

    def dragLeaveEvent(self, e):
        self._set_drop_y(None)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._drop_y is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        m = self._vl.contentsMargins()
        x1, x2 = m.left() + 2.0, self.width() - m.right() - 2.0
        pen = QPen(QColor(ORANGE), 3)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(x1 + 6, self._drop_y), QPointF(x2, self._drop_y))
        p.setBrush(QColor(ORANGE))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(x1 + 3, self._drop_y), 4.0, 4.0)
        p.end()

    def dropEvent(self, e):
        self._set_drop_y(None)
        if not e.mimeData().hasFormat(self.MIME):
            return
        codigo = bytes(e.mimeData().data(self.MIME)).decode('utf-8')
        cards = self._cards()
        src = next((c for c in cards if c.codigo == codigo), None)
        if src is None:
            return
        target = self._target_index(e.position().y(), cards)
        idx_src = cards.index(src)
        if idx_src < target:
            target -= 1
        cards.remove(src)
        cards.insert(min(target, len(cards)), src)
        # Reinsertar en el nuevo orden (el stretch final queda al fondo)
        for c in cards:
            self._vl.removeWidget(c)
        for i, c in enumerate(cards):
            self._vl.insertWidget(i, c)
        e.acceptProposedAction()
        self.orden_cambiado.emit([c.codigo for c in cards])


def _del_proyecto(metodo):
    """Lo que se genere dentro sale con el tema de este proyecto (también el
    Gantt y la Curva S, que no pasan por los generadores decorados)."""
    @functools.wraps(metodo)
    def envoltura(self, *a, **k):
        from utils.formatting import proyecto_documento
        with proyecto_documento(self.pid):
            return metodo(self, *a, **k)
    return envoltura


class _PdfWorker(QThread):
    finished_ok = Signal(str)        # path al PDF temporal
    failed      = Signal(str)        # mensaje de error

    def __init__(self, tipo: str, pid: int, parent=None, sub=None):
        super().__init__(parent)
        self.tipo = tipo
        self.pid  = pid
        self.sub  = sub          # un solo sub-presupuesto (#77) o None

    def run(self):
        try:
            # Solo el reporte completo lleva carátula principal; los demás
            # van sin portada — ahorra páginas y tinta. En completo además
            # se insertan mini-portadas para separar las secciones.
            with_cover = (self.tipo == 'completo')
            # Del caché si ya se generó igual (core/cache_reportes).
            ruta = cache_reportes.pdf_simple(self.tipo, self.pid, self.sub,
                                             with_cover)
            self.finished_ok.emit(ruta)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.failed.emit(f"{type(e).__name__}: {e}")


@contextlib.contextmanager
def _en_compuesto(comp: dict):
    """`comp` es el reporte compuesto activo de `pdf_reports` SOLO mientras
    dura el bloque. El Completo paso a paso vuelve al bucle de eventos entre
    paso y paso, y ahí puede generarse otra cosa (Ctrl+P, un pack, otro
    reporte en su hilo) que no debe ver ni la caché de maquetación ni el
    modo «solo contar hojas» de esta generación."""
    previo = pdf_reports._COMPUESTO
    pdf_reports._COMPUESTO = comp
    try:
        yield comp
    finally:
        pdf_reports._COMPUESTO = previo


def _hojas_pdf(ruta: Optional[str]) -> int:
    if not ruta:
        return 0
    from pypdf import PdfReader
    try:
        with open(ruta, 'rb') as fh:
            return len(PdfReader(fh).pages)
    except Exception:                                # noqa: BLE001
        return 0


def _borrar(ruta: Optional[str]):
    if ruta:
        try:
            os.unlink(ruta)
        except OSError:
            pass


class _TrabajoCompleto:
    """El Reporte Completo, un paso a la vez (`paso()`), con la numeración
    global «Página n de N».

    N se sabe recién cuando se ha contado todo, pero no hace falta dibujar
    dos veces. Una pieza 'maquetado' (el núcleo, Valorizado, Adquisiciones)
    se maqueta primero «solo contando hojas» (`reporte_compuesto`: la
    maquetación queda guardada y dibujar después es barato); una 'dibujado'
    (Gantt, Curva S) solo se cuenta dibujándola. Así que se cuentan primero
    todas las 'maquetado' y los divisores, y luego las 'dibujado' con el N
    del momento. Las 'maquetado' se dibujan:
    - sin `provisional` (Ctrl+P, imprimir, packs), al final, con el N ya
      sabido: una sola vez;
    - con `provisional` (la vista previa del Centro), en cuanto ya no queda
      ninguna 'maquetado' por contar: el N que falta es el de las 'dibujado'
      (1 hoja, o lo que salieron la última vez: `recordadas`), así que casi
      siempre es el final; y además las que se
      terminan de contar en los primeros `PROVISIONAL_S` segundos (y siempre
      la primera), con un «de N» provisional: para que la vista previa tenga
      algo que mostrar enseguida.
    Al final se redibuja lo que se dibujó con otro offset o con otro N (lo
    provisional, o todo si un Gantt cambió de hojas) y se une con pypdf: el
    PDF es el mismo que con las dos pasadas de antes.

    `listas()` dice qué piezas del principio ya están dibujadas (la vista
    previa provisional). `cancelar()` borra los temporales.
    """

    PROVISIONAL_S = 0.8

    def __init__(self, piezas: list[dict], *, provisional: bool,
                 recordadas: Optional[dict] = None):
        self.piezas = piezas
        self.provisional = provisional
        self.recordadas = recordadas or {}
        # El dict de `reporte_compuesto` tal como lo arma pdf_reports, pero
        # activo solo durante cada paso (`_en_compuesto`).
        rc = pdf_reports.reporte_compuesto()
        self.comp = rc.__enter__()
        rc.__exit__(None, None, None)
        n = len(piezas)
        self.hojas: list[Optional[int]] = [None] * n
        self.rutas: list[Optional[str]] = [None] * n
        self.usado: list[Optional[tuple]] = [None] * n   # (offset, total) dibujados
        self._orden = ([i for i, p in enumerate(piezas) if p['tipo'] != 'dibujado']
                       + [i for i, p in enumerate(piezas) if p['tipo'] == 'dibujado'])
        self._por_contar = 0                # posición en `_orden`
        self._diferidas: list[int] = []
        self._dibujar: list[int] = []       # cola de piezas a dibujar ya
        self._final = False                 # ya se sabe N: redibujar/unir
        self._hechos = 0
        self.resultado: Optional[str] = None
        self.terminado = False
        self.cancelado = False
        self.t0 = time.perf_counter()

    # ── Cuentas ──────────────────────────────────────────────────────────
    def _estimadas(self, i: int) -> int:
        h = self.hojas[i]
        return h if h is not None else self.recordadas.get(self.piezas[i]['clave'], 1)

    def _offset(self, i: int) -> int:
        return sum(self._estimadas(j) for j in range(i))

    def total_estimado(self) -> int:
        return max(1, sum(self._estimadas(j) for j in range(len(self.piezas))))

    def _quedan_maquetado(self) -> bool:
        return any(self.piezas[i]['tipo'] == 'maquetado'
                   for i in self._orden[self._por_contar:])

    def queda_poco(self) -> bool:
        """Todo lo maquetado ya está dibujado: solo faltan el Gantt y la
        Curva S (si los hay), lo provisional por redibujar y unir. Una vista
        provisional más ya no compensa lo que cuesta unirla."""
        return (self._final or not (
            self._quedan_maquetado() or self._diferidas
            or any(self.piezas[i]['tipo'] == 'maquetado' for i in self._dibujar)))

    def hojas_por_clave(self) -> dict:
        return {p['clave']: h for p, h in zip(self.piezas, self.hojas)
                if h is not None}

    # ── Progreso ─────────────────────────────────────────────────────────
    def fraccion(self) -> float:
        n = len(self.piezas)
        estimados = n + sum(1 for p in self.piezas if p['tipo'] == 'maquetado') + 1
        return min(1.0, self._hechos / max(1, estimados))

    def _indice_paso(self) -> int:
        if self._dibujar:
            return self._dibujar[0]
        return self._orden[min(self._por_contar, len(self._orden) - 1)]

    def nombre_paso(self) -> str:
        if not self._dibujar and self._por_contar >= len(self._orden):
            return N_('uniendo')
        return self.piezas[self._indice_paso()]['nombre']

    def _prefijo(self) -> int:
        """Cuántas piezas del principio del documento ya están dibujadas
        (provisionales o finales)."""
        for i in range(len(self.piezas)):
            if self.hojas[i] is None or (self.rutas[i] is None and self.hojas[i]):
                return i                       # sin contar / sin dibujar
        return len(self.piezas)

    def seccion_en_curso(self) -> Optional[int]:
        """N.º de la primera sección (1…) que la vista previa aún no tiene:
        solo avanza, aunque el trabajo cuente unas piezas antes que otras.
        None = ya solo falta numerar las páginas y unir."""
        i = self._prefijo()
        if self._final or i >= len(self.piezas):
            return None
        return self.piezas[i]['num']

    def hojas_listas(self) -> int:
        return sum(self.hojas[i] or 0 for i in range(self._prefijo()))

    def listas(self) -> list[str]:
        """Rutas de las piezas del PRINCIPIO del documento que ya están
        dibujadas, en orden: lo que puede mostrar la vista previa sin
        huecos (un cronograma vacío no aporta hojas)."""
        return [r for r in self.rutas[:self._prefijo()] if r]

    # ── Pasos ────────────────────────────────────────────────────────────
    def paso(self):
        """Un paso: contar una pieza, dibujar una, o unir todo al final."""
        if self.terminado:
            return
        with _en_compuesto(self.comp):
            if self._dibujar:
                self._dibujar_pieza(self._dibujar.pop(0))
            elif self._por_contar < len(self._orden):
                self._contar_pieza(self._orden[self._por_contar])
                self._por_contar += 1
                # Sin vista previa que llenar, lo maquetado espera a que el
                # Gantt y la Curva S digan sus hojas: dibujarlo antes, con un
                # N estimado, obligaba a redibujarlo entero si no acertaba.
                if (self.provisional and self._diferidas
                        and not self._quedan_maquetado()):
                    self._dibujar.extend(self._diferidas)
                    self._diferidas = []
            elif not self._final:
                self._final = True
                self._diferidas = []           # las dibuja el bucle de abajo
                total = self.total_estimado()          # ya es el exacto
                for i, p in enumerate(self.piezas):
                    if p['tipo'] == 'divisor' or (self.rutas[i] is None
                                                  and not self.hojas[i]):
                        continue               # sin número / sin nada que dibujar
                    if self.usado[i] != (self._offset(i), total):
                        self._dibujar.append(i)
                if self._dibujar:
                    self._dibujar_pieza(self._dibujar.pop(0))
                else:
                    self._unir()
            else:
                self._unir()
        self._hechos += 1

    def _contar_pieza(self, i: int):
        p = self.piezas[i]
        if p['tipo'] == 'divisor':
            self.rutas[i] = p['fn']()
            self.hojas[i] = _hojas_pdf(self.rutas[i])
        elif p['tipo'] == 'dibujado':
            # Contarlo es dibujarlo: con el N que se estima ahora.
            self._dibujar_pieza(i)
            self.hojas[i] = _hojas_pdf(self.rutas[i])
        else:
            self.comp['contar'] = True
            try:
                ruta = p['fn'](0, 1)
            finally:
                self.comp['contar'] = False
            self.hojas[i] = _hojas_pdf(ruta)
            _borrar(ruta)
            if self.provisional and (
                    time.perf_counter() - self.t0 < self.PROVISIONAL_S
                    or not self.listas()):
                self._dibujar.append(i)
            else:
                self._diferidas.append(i)

    def _dibujar_pieza(self, i: int):
        p = self.piezas[i]
        offset, total = self._offset(i), self.total_estimado()
        ruta = p['fn'](offset, total)
        _borrar(self.rutas[i])
        self.rutas[i] = ruta
        self.usado[i] = (offset, total)

    def _unir(self):
        from pypdf import PdfWriter
        writer = PdfWriter()
        for p in self.rutas:
            if not p:
                continue
            try:
                writer.append(p)
            except Exception as e:                   # noqa: BLE001
                print(f"[completo] merge omitido {p}: {e}")
        out = tempfile.NamedTemporaryFile(
            prefix='reporte_completo_', suffix='.pdf', delete=False)
        out.close()
        with open(out.name, 'wb') as f:
            writer.write(f)
        writer.close()
        self._limpiar_piezas()
        self.resultado = out.name
        self.terminado = True

    def _limpiar_piezas(self):
        for i, r in enumerate(self.rutas):
            _borrar(r)
            self.rutas[i] = None

    def cancelar(self):
        """Corta la generación y borra los temporales de las piezas."""
        self.cancelado = True
        self.terminado = True
        self._limpiar_piezas()


# ── Vista principal anclada ──────────────────────────────────────────────────


class _BarraDesplazable(QScrollArea):
    """La barra de exportar se desplaza de lado si no cabe, en vez de
    aplastar los botones uno encima del otro. La barra de desplazamiento
    solo ocupa alto cuando hace falta."""

    def __init__(self, barra: QWidget):
        super().__init__()
        self._barra = barra
        self.setWidget(barra)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.horizontalScrollBar().setStyleSheet(
            "QScrollBar:horizontal { height:6px; background:transparent; }"
            "QScrollBar::handle:horizontal { background:#C9D3DC;"
            " border-radius:3px; min-width:30px; }"
            "QScrollBar::add-line, QScrollBar::sub-line { width:0; }")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._ajustar_alto()

    def _ajustar_alto(self):
        extra = 6 if self._barra.minimumSizeHint().width() > self.viewport().width() else 0
        self.setFixedHeight(self._barra.height() + extra
                            if self._barra.height() > 0 else 60 + extra)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._ajustar_alto()

    def minimumSizeHint(self):
        return QSize(0, self.height())

class ReportesView(QWidget):
    """Centro de Reportes anclado al stack del proyecto.
    Sidebar de tipos + vista previa PDF + acciones de exportación.
    """

    def __init__(self, proyecto_id: int, proyecto_nombre: str = '',
                 on_back: Optional[Callable[[], None]] = None, parent=None,
                 autoselect: bool = True):
        super().__init__(parent)
        self.pid = proyecto_id
        self._proy_nombre = proyecto_nombre
        self._on_back = on_back
        self._tipo_actual: Optional[str] = None
        self._tmp_pdf: Optional[str] = None
        self._cards: dict[str, _ReportCard] = {}
        self._worker: Optional[_PdfWorker] = None
        # Reporte Completo paso a paso (vista previa que se va llenando).
        self._trabajo: Optional[_TrabajoCompleto] = None
        self._firma_trabajo = None
        self._parcial_w = None              # PdfWriter de la vista provisional
        self._parcial_n = 0                 # piezas que ya muestra
        self._parcial_hojas = 0             # y sus hojas
        self._parcial_t: Optional[float] = None
        self._parciales: list[str] = []     # PDFs provisionales en disco
        self._mos_mode_on = False
        self._mosaico_cols = 2

        self.setStyleSheet(f"background:{SILVER_100};")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._build_ui()
        # Auto-seleccionar primer reporte (Resumen Ejecutivo). Con
        # `autoselect=False` (impresión rápida, Ctrl+P) no se arranca ninguna
        # vista previa: la vista se crea solo para generar el PDF.
        if autoselect and pdf_reports.REPORT_TYPES:
            self._on_card_clicked(pdf_reports.REPORT_TYPES[0][0])

    def cargar(self):
        """Hook llamado al activar la vista (para refrescar)."""
        if self._tipo_actual:
            self._regenerar_preview()
        elif pdf_reports.REPORT_TYPES:
            # Creada sin auto-selección (por Ctrl+P) y ahora se abre de verdad.
            self._on_card_clicked(pdf_reports.REPORT_TYPES[0][0])

    @_del_proyecto
    def generar_pdf_sincrono(self, tipo: str, *, rapido: bool = True,
                             progress=None) -> Optional[str]:
        """El MISMO PDF que la vista previa de este Centro para `tipo`, con
        la configuración que tenga ahora (período, papel, una sola hoja…),
        generado en el hilo actual. `rapido` = sin carátula ni separadores:
        es lo que quiere Ctrl+P (Marco, 9 sep 2026: el atajo generaba un
        Gantt básico con otra configuración y con portada). Devuelve la ruta
        del PDF temporal o None."""
        from core import pdf_reports as _pr
        if tipo == 'cronograma':
            return self._render_gantt_rich_pdf()
        if tipo in ('cronograma_valorizado', 'cronograma_adquisiciones'):
            return self._render_cronograma_tabular_pdf(tipo)
        if tipo == 'cronograma_curva_s':
            return self._render_curva_s_rich_pdf()
        if tipo == 'completo':
            return self._render_completo_merged_pdf(progress=progress, rapido=rapido)
        return cache_reportes.pdf_simple(tipo, self.pid, None, False)

    # ─── UI builders ─────────────────────────────────────────────────────────

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_topbar())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_preview_area(), stretch=1)

        body_w = QWidget()
        body_w.setLayout(body)
        root.addWidget(body_w, stretch=1)

        root.addWidget(_BarraDesplazable(self._build_actionbar()))

    def _build_topbar(self) -> QWidget:
        bar = QFrame()
        bar.setFixedHeight(44)
        bar.setStyleSheet(f"background:{SLATE_700}; border:none;")
        hl = QHBoxLayout(bar)
        hl.setContentsMargins(10, 0, 10, 0)
        hl.setSpacing(10)

        # Botón Atrás
        btn_back = QPushButton(tr("Presupuesto"))
        btn_back.setIcon(icon("atras"))
        btn_back.setIconSize(QSize(18, 18))
        btn_back.setCursor(Qt.PointingHandCursor)
        btn_back.setStyleSheet(
            f"QPushButton {{ background:rgba(255,255,255,0.12); color:white;"
            f" border:1px solid rgba(255,255,255,0.25); border-radius:6px;"
            f" font-size:11px; padding:4px 12px; }}"
            f"QPushButton:hover {{ background:rgba(255,255,255,0.22); }}"
        )
        if self._on_back:
            btn_back.clicked.connect(self._on_back)
        hl.addWidget(btn_back)

        # Título central — sin nombre del proyecto al lado (es redundante,
        # ya aparece en la barra de título de la ventana).
        lbl_title = QLabel(tr("CENTRO DE REPORTES"))
        lbl_title.setStyleSheet(
            "color:white; font-size:13px; font-weight:700; letter-spacing:0.5px;"
        )
        lbl_title.setAlignment(Qt.AlignCenter)
        hl.addWidget(lbl_title, stretch=1)

        return bar

    def _build_sidebar(self) -> QWidget:
        side = QFrame()
        side.setFixedWidth(290)
        side.setStyleSheet(f"background:{WHITE}; border-right:1px solid {SLATE_100};")

        outer = QVBoxLayout(side)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        hdr = QLabel("  " + tr("Tipos de reporte"))
        hdr.setFixedHeight(38)
        hdr.setStyleSheet(
            f"color:{SLATE_500}; font-size:10px; font-weight:700;"
            f" letter-spacing:1px; padding-left:14px;"
            f" border-bottom:1px solid {SLATE_100}; background:{SILVER_50};"
        )
        outer.addWidget(hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(f"background:{WHITE};")

        cont = _CardsPanel()
        cont.orden_cambiado.connect(self._on_orden_cards)
        vl = cont.layout_cards()

        iconos = {
            'memoria_descriptiva':      'rep-especificaciones',
            'resumen':                  'rep-resumen',
            'presupuesto':              'rep-presupuesto',
            'acus':                     'rep-acus',
            'metrados':                 'rep-metrados',
            'insumos':                  'rep-insumos',
            'insumos_sub':              'rep-insumos',
            'especificaciones':         'rep-especificaciones',
            'gastos_generales':         'rep-presupuesto',
            'cronograma':               'rep-cronograma',
            'cronograma_valorizado':    'rep-valorizado',
            'cronograma_curva_s':       'rep-curva-s',
            'cronograma_adquisiciones': 'rep-adquisiciones',
            'presupuesto_cerrado':      'rep-presupuesto',
            'presupuesto_formula':      'rep-presupuesto',
            'completo':                 'rep-completo',
        }
        # Orden de tarjetas: el guardado por el usuario (arrastre) primero;
        # los tipos no listados (nuevos) se agregan al final en orden default.
        qs = QSettings('ingePresupuestos', 'reportes')
        # Orden POR PROYECTO (sufijo pid): cada proyecto recuerda el suyo.
        guardado = (qs.value(f'orden_tarjetas_{self.pid}', '', type=str) or '').split(',')
        por_codigo = {t[0]: t for t in pdf_reports.REPORT_TYPES}
        orden = [c for c in guardado if c in por_codigo]
        orden += [c for c, _t, _d in pdf_reports.REPORT_TYPES if c not in orden]
        self._orden_cards = orden

        # «Insumos por Sub-presupuesto» solo tiene sentido si el proyecto
        # tiene más de uno; si no, sería una tarjeta que duplica a «Insumos».
        try:
            _tiene_subs = bool(pdf_reports.subpresupuestos_de(self.pid))
        except Exception:
            _tiene_subs = False
        if not _tiene_subs:
            orden = [c for c in orden if c != 'insumos_sub']
            self._orden_cards = orden

        for codigo in orden:
            _c, titulo, descripcion = por_codigo[codigo]
            card = _ReportCard(codigo, titulo, descripcion, iconos.get(codigo, 'document'))
            card.clicked.connect(lambda _=False, c=codigo: self._on_card_clicked(c))
            self._cards[codigo] = card
            vl.addWidget(card)

        vl.addStretch(1)
        scroll.setWidget(cont)
        outer.addWidget(scroll, stretch=1)
        return side

    def _build_preview_area(self) -> QWidget:
        cont = QFrame()
        cont.setStyleSheet(f"background:{SILVER_100};")
        vl = QVBoxLayout(cont)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(0)

        # Sub-toolbar de vista previa
        sub = QFrame()
        sub.setFixedHeight(44)
        sub.setStyleSheet(f"background:{WHITE}; border-bottom:1px solid {SLATE_100};")
        sl = QHBoxLayout(sub)
        sl.setContentsMargins(14, 0, 14, 0)
        sl.setSpacing(8)

        from widgets.label_elidido import LabelElidido
        self._lbl_titulo = LabelElidido(tr("Vista previa"))
        self._lbl_titulo.setStyleSheet(f"color:{SLATE_900}; font-size:13px; font-weight:600;")
        self._lbl_titulo.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        sl.addWidget(self._lbl_titulo)
        self._build_selector_sub(sl)

        # Opciones específicas por tipo de reporte (visibles según contexto)
        from PySide6.QtWidgets import QComboBox, QCheckBox
        self._opts_frame = QFrame()
        self._opts_frame.setStyleSheet("background:transparent; border:none;")
        op_hl = QHBoxLayout(self._opts_frame)
        op_hl.setContentsMargins(16, 0, 0, 0); op_hl.setSpacing(6)
        # Período
        lbl_per = QLabel(tr("Período") + ":")
        self._lbl_per = lbl_per
        lbl_per.setStyleSheet(f"color:{SLATE_500}; font-size:11px;")
        op_hl.addWidget(lbl_per)
        self._cmb_periodo = QComboBox()
        self._cmb_periodo.addItems([tr("Auto"), tr("Semanal"), tr("Mensual")])
        self._cmb_periodo.setCurrentIndex(2)  # default Mensual (Marco)
        # Popup styling cubierto por `install_global_popup_styles(app)`.
        combo_qss = (
            "QComboBox { min-height:0; padding:2px 8px; font-size:11px;"
            f" border:1px solid {SLATE_100}; border-radius:4px;"
            f" background:white; color:{SLATE_700}; }}"
            f"QComboBox::drop-down {{ border:none; width:18px; }}"
        )
        self._cmb_periodo.setStyleSheet(combo_qss)
        self._cmb_periodo.currentIndexChanged.connect(
            lambda _i: self._regenerar_preview()
        )
        op_hl.addWidget(self._cmb_periodo)
        # Tamaño de papel
        lbl_pap = QLabel(tr("Papel") + ":")
        self._lbl_pap = lbl_pap
        lbl_pap.setStyleSheet(f"color:{SLATE_500}; font-size:11px; padding-left:8px;")
        op_hl.addWidget(lbl_pap)
        self._cmb_papel = QComboBox()
        self._cmb_papel.addItems([tr("Auto"), "A4", "A3", "A2", "A1", "A0"])
        self._cmb_papel.setCurrentIndex(1)   # A4 por defecto (Gantt usa su propio gran formato)
        self._cmb_papel.setStyleSheet(combo_qss)
        self._cmb_papel.currentIndexChanged.connect(
            lambda _i: self._regenerar_preview()
        )
        op_hl.addWidget(self._cmb_papel)
        # Toggle "Una sola hoja"
        self._chk_unahoja = QCheckBox(tr("Una sola hoja"))
        self._chk_unahoja.setChecked(True)
        self._chk_unahoja.setStyleSheet(
            f"QCheckBox {{ color:{SLATE_500}; font-size:11px; padding:0 8px; }}"
        )
        self._chk_unahoja.toggled.connect(lambda _o: self._regenerar_preview())
        op_hl.addWidget(self._chk_unahoja)
        self._opts_frame.setVisible(False)
        sl.addWidget(self._opts_frame)

        sl.addStretch(1)

        # «Generando… sección 4 de 12» mientras el Completo se va armando
        # (la vista previa ya se puede leer); desaparece al terminar.
        self._lbl_generando = QLabel()
        self._lbl_generando.setStyleSheet(
            f"color:{ORANGE_DARK}; font-size:11px; font-style:italic;")
        self._lbl_generando.setVisible(False)
        sl.addWidget(self._lbl_generando)

        # Zoom
        self._btn_zoom_out = self._mk_subtbtn("−", tr("Reducir zoom"))
        self._btn_zoom_out.clicked.connect(lambda: self._cambiar_zoom(-0.1))
        sl.addWidget(self._btn_zoom_out)
        self._lbl_zoom = QLabel("100%")
        self._lbl_zoom.setFixedWidth(46)
        self._lbl_zoom.setAlignment(Qt.AlignCenter)
        self._lbl_zoom.setStyleSheet(f"color:{SLATE_500}; font-size:11px;")
        sl.addWidget(self._lbl_zoom)
        self._btn_zoom_in = self._mk_subtbtn("+", tr("Aumentar zoom"))
        self._btn_zoom_in.clicked.connect(lambda: self._cambiar_zoom(+0.1))
        sl.addWidget(self._btn_zoom_in)
        self._btn_fit = self._mk_subtbtn("", tr("Ajustar al ancho"))
        self._btn_fit.setIcon(icon("ajustar"))
        self._btn_fit.setIconSize(QSize(18, 18))
        self._btn_fit.clicked.connect(self._fit_width)
        sl.addWidget(self._btn_fit)

        # Separador visual
        sep = QFrame()
        sep.setFixedSize(1, 20)
        sep.setStyleSheet(f"background:{SLATE_100};")
        sl.addWidget(sep)

        # Vista — combo único que reemplaza los toggles Página/Mosaico y el
        # selector de cols (Marco: "el botón está de más, solo el desplegable").
        # "📄 Página" = vista de página; "▦ N cols" = mosaico con N columnas.
        self._cmb_vista = QComboBox()
        self._cmb_vista.addItem(tr("📄  Página"), userData=('pagina', None))
        for n in (1, 2, 3, 4, 5, 6):
            etiqueta = (tr("▦  {n} col").format(n=n) if n == 1
                        else tr("▦  {n} cols").format(n=n))
            self._cmb_vista.addItem(etiqueta, userData=('mosaico', n))
        self._cmb_vista.setCurrentIndex(0)
        self._mosaico_cols = 2
        # Popup styling cubierto por `install_global_popup_styles(app)`.
        self._cmb_vista.setStyleSheet(
            f"QComboBox {{ background:white; color:{SLATE_700};"
            f" border:1px solid {SLATE_100}; border-radius:4px;"
            f" font-size:11px; padding:2px 8px; min-height:24px;"
            f" min-width:96px; }}"
            f"QComboBox::drop-down {{ border:none; width:16px; }}"
        )
        self._cmb_vista.currentIndexChanged.connect(self._on_vista_cambiada)
        from utils.tooltip import set_tooltip
        set_tooltip(self._cmb_vista, tr("Modo de vista del PDF"))
        sl.addWidget(self._cmb_vista)

        vl.addWidget(sub)

        # Fila «Secciones» — casillas para elegir qué incluye el Reporte
        # Completo (solo visible con ese reporte activo). La numeración de
        # secciones y páginas se recalcula sobre lo seleccionado.
        self._sec_frame = QFrame()
        self._sec_frame.setStyleSheet(
            f"background:{WHITE}; border-bottom:1px solid {SLATE_100};")
        sec_hl = QHBoxLayout(self._sec_frame)
        sec_hl.setContentsMargins(14, 4, 14, 6)
        sec_hl.setSpacing(10)
        lbl_sec = QLabel(tr("Secciones") + ":")
        lbl_sec.setStyleSheet(
            f"color:{SLATE_500}; font-size:11px; font-weight:600;")
        sec_hl.addWidget(lbl_sec)
        self._chk_sec: dict[str, QCheckBox] = {}
        _qs_sec = QSettings('ingePresupuestos', 'reportes')
        # Selección POR PROYECTO (sufijo pid)
        _guardadas = _qs_sec.value(f'completo_secciones_{self.pid}', '', type=str) or ''
        _marcadas = set(_guardadas.split(',')) if _guardadas else None  # None=todas
        # Debounce: regenerar el Completo es caro; esperar a que el usuario
        # termine de marcar/desmarcar antes de regenerar la vista previa.
        self._sec_timer = QTimer(self)
        self._sec_timer.setSingleShot(True)
        self._sec_timer.setInterval(700)
        self._sec_timer.timeout.connect(self._on_secciones_cambiadas)
        self._sec_hl = sec_hl
        _etiqueta_sec = dict(_SECCIONES_COMPLETO)
        for cod_s in self._orden_secciones():
            chk = QCheckBox(tr(_etiqueta_sec.get(cod_s, cod_s)))
            chk.setChecked(_marcadas is None or cod_s in _marcadas)
            chk.setStyleSheet(
                f"QCheckBox {{ color:{SLATE_700}; font-size:11px; }}")
            chk.toggled.connect(lambda _o: self._sec_timer.start())
            self._chk_sec[cod_s] = chk
            sec_hl.addWidget(chk)
        sec_hl.addStretch(1)
        # Toggle «Sin separadores»: omite las páginas divisoras «— SECCIÓN n —»
        # entre secciones (presupuesto rápido, ahorra papel). El encabezado de
        # página ya identifica cada sección, así que siguen distinguibles.
        _sin_sep = _qs_sec.value(
            f'completo_sin_separadores_{self.pid}', False, type=bool)
        self._chk_sin_sep = QCheckBox(tr("Sin separadores"))
        self._chk_sin_sep.setChecked(bool(_sin_sep))
        self._chk_sin_sep.setStyleSheet(
            f"QCheckBox {{ color:{SLATE_500}; font-size:11px; font-weight:600; }}")
        set_tooltip(self._chk_sin_sep, tr(
            "Imprime el Reporte Completo sin las páginas divisoras «— SECCIÓN n —» "
            "entre secciones. Cada sección se identifica igual por el encabezado."))
        self._chk_sin_sep.toggled.connect(self._on_sin_sep_cambiado)
        sec_hl.addWidget(self._chk_sin_sep)
        self._sec_frame.setVisible(False)
        vl.addWidget(self._sec_frame)

        # Stack: vista previa PDF | mensaje "generando..."
        self._preview_stack = QStackedLayout()
        self._preview_stack.setContentsMargins(0, 0, 0, 0)

        # PDF view
        self._pdf_view = QPdfView(self)
        # El visor conserva referencias al documento y a su renderizador.
        # Hacer que el documento viva dentro del visor evita que el padre
        # común destruya el documento mientras el visor todavía lo usa.
        self._pdf_doc = QPdfDocument(self._pdf_view)
        self._pdf_view.setDocument(self._pdf_doc)
        self._pdf_view.setPageMode(QPdfView.PageMode.MultiPage)
        self._pdf_view.setZoomMode(QPdfView.ZoomMode.Custom)
        self._pdf_view.setZoomFactor(1.0)
        self._pdf_view.setStyleSheet(f"background:{SILVER_100}; border:none;")
        # Ctrl+wheel = zoom in/out — instalamos eventFilter en el viewport
        # (los wheel events vienen ahí, no en el QPdfView mismo).
        self._pdf_view.viewport().installEventFilter(self)

        self._lbl_state = QLabel(tr("Selecciona un reporte"))
        self._lbl_state.setAlignment(Qt.AlignCenter)
        self._lbl_state.setStyleSheet(
            f"color:{SLATE_300}; background:{SILVER_100};"
            " font-size:13px; font-style:italic;"
        )

        self._pdf_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        w_pdf = QWidget(); l_pdf = QVBoxLayout(w_pdf)
        l_pdf.setContentsMargins(0, 0, 0, 0); l_pdf.addWidget(self._pdf_view)
        w_pdf.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # Barra de progreso para reportes que se generan en el hilo principal
        # (Completo, cronogramas): le da feedback al usuario y evita que crea
        # que la app se colgó. Oculta salvo durante la generación.
        self._progress = QProgressBar()
        self._progress.setVisible(False)
        self._progress.setFixedWidth(260)
        self._progress.setFixedHeight(8)
        self._progress.setTextVisible(False)
        self._progress.setStyleSheet(
            f"QProgressBar {{ background:{SILVER_100}; border:1px solid {SLATE_300};"
            f" border-radius:4px; }}"
            f"QProgressBar::chunk {{ background:{ORANGE}; border-radius:3px; }}"
        )

        w_lbl = QWidget(); l_lbl = QVBoxLayout(w_lbl)
        l_lbl.setContentsMargins(0, 0, 0, 0)
        l_lbl.addStretch(1)
        l_lbl.addWidget(self._lbl_state)
        l_lbl.addSpacing(12)
        l_lbl.addWidget(self._progress, 0, Qt.AlignHCenter)
        l_lbl.addStretch(1)
        w_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # Vista mosaico: scroll area + grid de thumbnails
        self._mos_scroll = QScrollArea()
        self._mos_scroll.setWidgetResizable(True)
        self._mos_scroll.setStyleSheet(f"QScrollArea {{ background:{SILVER_100}; border:none; }}")
        self._mos_container = QWidget()
        self._mos_container.setStyleSheet(f"background:{SILVER_100};")
        self._mos_grid = QGridLayout(self._mos_container)
        self._mos_grid.setContentsMargins(16, 16, 16, 16)
        self._mos_grid.setSpacing(14)
        self._mos_scroll.setWidget(self._mos_container)

        self._preview_stack.addWidget(w_lbl)              # 0 = mensaje
        self._preview_stack.addWidget(w_pdf)              # 1 = pdf
        self._preview_stack.addWidget(self._mos_scroll)   # 2 = mosaico

        wrap = QWidget(); wrap.setLayout(self._preview_stack)
        wrap.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        vl.addWidget(wrap, stretch=1)
        cont.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        return cont

    # ─── Reporte de un solo sub-presupuesto (issue #77) ──────────────────────

    def _build_selector_sub(self, layout):
        """«Sub-presupuesto: Todos / <cada uno>». Solo con más de uno."""
        self._lbl_sub = QLabel(tr("Sub-presupuesto") + ":")
        self._lbl_sub.setStyleSheet(
            f"color:{SLATE_500}; font-size:11px; padding-left:14px;")
        self._cmb_sub = QComboBox()
        self._cmb_sub.setStyleSheet(
            "QComboBox { min-height:0; padding:2px 8px; font-size:11px;"
            f" border:1px solid {SLATE_100}; border-radius:4px;"
            f" background:white; color:{SLATE_700}; }}"
            f"QComboBox::drop-down {{ border:none; width:18px; }}")
        self._cmb_sub.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self._cmb_sub.setMaximumWidth(260)
        self._cmb_sub.addItem(tr("Todos"), None)
        try:
            subs = pdf_reports.subpresupuestos_de(self.pid)
        except Exception:
            subs = []
        for s in subs:
            self._cmb_sub.addItem(s['nombre'], reporte_sub.clave(s['id']))
            self._cmb_sub.setItemData(self._cmb_sub.count() - 1, s['nombre'],
                                      Qt.ToolTipRole)
        self._tip_sub = tr(
            "Saca el reporte con las partidas de un solo sub-presupuesto: "
            "su nombre en el encabezado y su costo directo con el pie del "
            "proyecto.")
        self._cmb_sub.setToolTip(self._tip_sub)
        # Nota cuando el reporte a la vista no se puede filtrar.
        self._lbl_sub_nota = QLabel(tr("(todo el proyecto)"))
        self._lbl_sub_nota.setStyleSheet(
            f"color:{ORANGE_DARK}; font-size:11px; font-style:italic;")
        self._lbl_sub_nota.setVisible(False)
        self._cmb_sub.currentIndexChanged.connect(self._on_sub_cambiado)
        for w in (self._lbl_sub, self._cmb_sub):
            w.setVisible(bool(subs))
            layout.addWidget(w)
        layout.addWidget(self._lbl_sub_nota)

    def _sub_seleccionado(self):
        """Lo elegido en el selector (None = Todos), aplique o no al reporte."""
        cmb = getattr(self, '_cmb_sub', None)
        if cmb is None or cmb.isHidden():
            return None
        return cmb.currentData()

    def _sub_elegido(self):
        """El sub-presupuesto con el que sale el reporte a la vista: None si
        se eligió «Todos» o si este reporte es siempre del proyecto entero."""
        if self._tipo_actual not in reporte_sub.TIPOS_PDF:
            return None
        return self._sub_seleccionado()

    def _on_sub_cambiado(self, _i: int):
        if self._tipo_actual:
            self._actualizar_visibilidad_export(self._tipo_actual)
            if self._tipo_actual in reporte_sub.TIPOS_PDF:
                self._regenerar_preview()

    def _aplicar_sub_a_botones(self, codigo: str):
        """Con un sub elegido: el selector se apaga en los reportes que son
        del proyecto entero (el Completo incluido), y Excel/ODS/Word/ODT se
        apagan donde esa salida no sabe filtrar, con un tooltip que lo dice."""
        sub = self._sub_seleccionado()
        filtra = codigo in reporte_sub.TIPOS_PDF
        if codigo == 'completo':
            nota = tr("El Reporte Completo es siempre del proyecto entero: "
                      "para un solo sub-presupuesto, saca cada reporte por separado.")
        else:
            nota = tr("Este reporte es siempre del proyecto entero.")
        self._cmb_sub.setEnabled(filtra)
        self._cmb_sub.setToolTip(self._tip_sub if filtra else nota)
        self._lbl_sub_nota.setVisible(sub is not None and not filtra)
        self._lbl_sub_nota.setToolTip(nota)
        aviso = tr("Esta salida no sale por sub-presupuesto. Usa PDF, o elige "
                   "«Todos» en Sub-presupuesto.")
        for btn, tipos in ((self._btn_xlsx, reporte_sub.TIPOS_EXCEL),
                           (self._btn_ods, reporte_sub.TIPOS_EXCEL),
                           (self._btn_word, reporte_sub.TIPOS_WORD),
                           (self._btn_odt, reporte_sub.TIPOS_WORD)):
            if not hasattr(btn, '_tip_base'):
                btn._tip_base = btn.toolTip()
            ok = sub is None or not filtra or codigo in tipos
            btn.setEnabled(ok)
            btn.setToolTip(btn._tip_base if ok else aviso)

    def _mk_subtbtn(self, text: str, tooltip: str = '') -> QToolButton:
        b = QToolButton()
        b.setText(text)
        b.setToolTip(tooltip)
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedSize(30, 28)
        b.setStyleSheet(
            f"QToolButton {{ background:{WHITE}; border:1px solid {SLATE_100};"
            f"  border-radius:6px; color:{SLATE_700}; font-size:14px; }}"
            f"QToolButton:hover {{ background:{ORANGE_SOFT}; border-color:{ORANGE};"
            f"  color:{ORANGE_DARK}; }}"
        )
        return b

    def _build_actionbar(self) -> QWidget:
        bar = QFrame()
        bar.setFixedHeight(60)
        bar.setStyleSheet(f"background:{WHITE}; border-top:1px solid {SLATE_100};")
        hl = QHBoxLayout(bar)
        hl.setContentsMargins(18, 8, 18, 8)
        hl.setSpacing(10)

        # Botón "Configurar formato…" — abre diálogo para editar logo, color, encabezados
        btn_fmt = QPushButton(tr("Configurar formato") + "…")
        btn_fmt.setIcon(icon("palette"))
        btn_fmt.setIconSize(QSize(18, 18))
        btn_fmt.setCursor(Qt.PointingHandCursor)
        btn_fmt.setFixedHeight(38)
        btn_fmt.setStyleSheet(
            f"QPushButton {{ background:{WHITE}; color:{SLATE_700};"
            f"  border:1px solid {SLATE_100}; border-radius:8px;"
            f"  font-weight:500; font-size:12px; padding:0 14px; }}"
            f"QPushButton:hover {{ background:{ORANGE_SOFT}; border-color:{ORANGE};"
            f"  color:{ORANGE_DARK}; }}"
        )
        btn_fmt.clicked.connect(self._abrir_editor_formato)
        # Ancho medido con la fuente del QSS (12 px, 500) + icono, padding y
        # borde: con la escala al 200 % el sizeHint quedaba corto y el texto
        # salía «Configurar format» sin «…» (ronda visual 3.2.10).
        from PySide6.QtGui import QFont, QFontMetrics
        _f = QFont(btn_fmt.font())
        _f.setPixelSize(12)
        _f.setWeight(QFont.Weight.Medium)
        btn_fmt.setMinimumWidth(max(
            btn_fmt.sizeHint().width(),
            QFontMetrics(_f).horizontalAdvance(btn_fmt.text()) + 18 + 8 + 28 + 2 + 10))
        hl.addWidget(btn_fmt)

        # Tema de los reportes (complementos de aspecto)
        from PySide6.QtWidgets import QMenu
        self._btn_tema = QPushButton(tr("Tema"))
        self._btn_tema.setCursor(Qt.PointingHandCursor)
        self._btn_tema.setFixedHeight(38)
        self._btn_tema.setStyleSheet(btn_fmt.styleSheet())
        menu_tema = QMenu(self._btn_tema)
        menu_tema.setToolTipsVisible(True)
        menu_tema.aboutToShow.connect(self._llenar_menu_tema)
        self._btn_tema.setMenu(menu_tema)
        hl.addWidget(self._btn_tema)
        self._lbl_tema = QLabel()
        self._lbl_tema.setWordWrap(True)
        self._lbl_tema.setTextFormat(Qt.PlainText)
        self._lbl_tema.setStyleSheet(f"color:{ORANGE_DARK}; font-size:11px;")
        hl.addWidget(self._lbl_tema)
        self._avisar_tema()

        hl.addStretch(1)

        def mk(text: str, primary: bool, handler):
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(38)
            # 140 fijos sumaban 1800 px con todos los botones: a 1366 al
            # 160 % la barra se aplastaba y montaba «Tema» sobre «Configurar
            # formato…» (ronda visual 3.2.10). Ahora el ancho es el del texto.
            if primary:
                from utils.theme import BTN_PRIMARY_SS
                b.setStyleSheet(BTN_PRIMARY_SS)
            else:
                b.setStyleSheet(
                    f"QPushButton {{ background:{WHITE}; color:{SLATE_700};"
                    f"  border:1px solid {SLATE_100}; border-radius:8px;"
                    f"  font-weight:500; font-size:12px; padding:0 14px; }}"
                    f"QPushButton:hover {{ background:{SILVER_100}; border-color:{ORANGE};"
                    f"  color:{ORANGE_DARK}; }}"
                )
            b.ensurePolished()
            b.setMinimumWidth(max(72, b.sizeHint().width()))
            b.clicked.connect(lambda _=False, h=handler: self._con_aviso_precios(h))
            return b

        self._btn_xlsx = mk("Excel", False, self._guardar_excel)
        hl.addWidget(self._btn_xlsx)
        self._btn_ods = mk("ODS", False, self._guardar_ods)
        hl.addWidget(self._btn_ods)
        self._btn_word = mk("Word", False, self._guardar_word)
        hl.addWidget(self._btn_word)
        self._btn_odt = mk("ODT", False, self._guardar_odt)
        hl.addWidget(self._btn_odt)
        self._btn_mpp = mk("MPP", False, self._guardar_mpp)
        self._btn_mpp.setToolTip(tr(
            "Exportar a Microsoft Project (XML). Incluye plazo, calendario "
            "peruano, dependencias y colores."
        ))
        hl.addWidget(self._btn_mpp)
        self._btn_png = mk("PNG", False, self._guardar_png)
        self._btn_png.setToolTip(tr(
            "Exportar la vista previa como imagen PNG (fondo blanco, sin "
            "transparencias). Si el reporte tiene varias páginas se guarda "
            "una PNG por página."
        ))
        hl.addWidget(self._btn_png)
        # Packs (solo visibles en Reporte Completo)
        self._btn_pack_office = mk("📦 Pack Office", False, self._guardar_pack_office)
        self._btn_pack_office.setToolTip(tr(
            "Descarga TODOS los archivos editables Office en una sola carpeta:\n"
            "Word (.docx) + Excel (.xlsx) + MPP (.xml)"
        ))
        hl.addWidget(self._btn_pack_office)
        self._btn_pack_libre = mk("📦 Pack LibreOffice", False,
                                     self._guardar_pack_libre)
        self._btn_pack_libre.setToolTip(tr(
            "Descarga TODOS los archivos editables ODF en una sola carpeta:\n"
            "ODT (.odt) + ODS (.ods). Requiere LibreOffice instalado."
        ))
        hl.addWidget(self._btn_pack_libre)
        self._btn_print = mk(tr("Imprimir") + "…", False, self._imprimir)
        hl.addWidget(self._btn_print)
        self._btn_pdf = mk(tr("Guardar") + " PDF", True, self._guardar_pdf)
        hl.addWidget(self._btn_pdf)

        return bar

    def _con_aviso_precios(self, accion):
        """Antes de imprimir o exportar: avisa si hay partidas con precio de
        relleno o sin precio (issue #53)."""
        from views.aviso_partidas_dialog import confirmar_salida
        if confirmar_salida(self, self.pid, self._tipo_actual or ''):
            accion()

    # ─── Editor de formato ───────────────────────────────────────────────────

    def _abrir_editor_formato(self):
        from views.formato_reporte_dialog import FormatoReporteDialog
        dlg = FormatoReporteDialog(self)
        if dlg.exec() == FormatoReporteDialog.Accepted:
            # Regenerar la vista previa con el nuevo formato
            self._cancelar_trabajo()
            self._regenerar_preview()

    def _llenar_menu_tema(self):
        from utils.auth import usuario_actual
        from views.temas_ui import llenar_menu
        llenar_menu(self._btn_tema.menu(), self, self.pid, self._tema_cambiado,
                    invitado=getattr(usuario_actual(), 'es_invitado', False))

    def _tema_cambiado(self):
        self._avisar_tema()
        self._cancelar_trabajo()
        self._regenerar_preview()

    def _avisar_tema(self):
        from views.temas_ui import texto_aviso
        try:
            texto = texto_aviso(self.pid)
        except Exception:
            texto = ''
        self._lbl_tema.setText(texto)
        self._lbl_tema.setVisible(bool(texto))

    # ─── Lógica ──────────────────────────────────────────────────────────────

    def _on_card_clicked(self, codigo: str):
        for c, card in self._cards.items():
            card.setChecked(c == codigo)
        self._tipo_actual = codigo
        titulo = next((t[1] for t in pdf_reports.REPORT_TYPES if t[0] == codigo), codigo)
        self._lbl_titulo.setText(tr(titulo))
        self._regenerar_preview()
        self._actualizar_visibilidad_export(codigo)

    def _odf_export_oculto(self) -> bool:
        """True si hay que OCULTAR los botones ODS/ODT/Pack-LibreOffice: solo en
        la edición Flathub (Flatpak sin LibreOffice del host). Ver
        core.soffice.odf_export_ofrecible()."""
        from core.soffice import odf_export_ofrecible
        return not odf_export_ofrecible()

    def _actualizar_visibilidad_export(self, codigo: str):
        """Muestra/oculta Excel/ODS/Word/ODT/MPP según si el tipo soporta el formato.
        Para 'completo' solo se permite Guardar PDF + Imprimir."""
        es_completo = (codigo == 'completo')
        odf_oculto  = self._odf_export_oculto()   # Flathub sin LibreOffice del host
        # Word / ODT — además de los tipos del módulo, agregar curva_s
        word_ok = ((codigo in _WORD_TIPOS) or (codigo == 'cronograma_curva_s'))
        odt_ok  = ((codigo in _ODT_TIPOS)  or (codigo == 'cronograma_curva_s'))
        self._btn_xlsx.setVisible((codigo in _EXCEL_TIPOS) and not es_completo)
        self._btn_ods.setVisible((codigo in _ODS_TIPOS) and not es_completo and not odf_oculto)
        self._btn_word.setVisible(word_ok and not es_completo)
        self._btn_odt.setVisible(odt_ok and not es_completo and not odf_oculto)
        self._btn_mpp.setVisible((codigo in _MPP_TIPOS) and not es_completo)
        # PNG aplica a todos los reportes excepto el Completo.
        self._btn_png.setVisible(not es_completo)
        # Packs solo en Reporte Completo
        self._btn_pack_office.setVisible(es_completo)
        self._btn_pack_libre.setVisible(es_completo and not odf_oculto)
        # Fila de casillas de secciones solo en Reporte Completo
        if hasattr(self, '_sec_frame'):
            self._sec_frame.setVisible(es_completo)
        # Opciones contextuales (combo Período / Papel / Una sola hoja):
        if hasattr(self, '_opts_frame'):
            en_cron_tabular = codigo in ('cronograma_valorizado',
                                            'cronograma_adquisiciones')
            en_cron_curva = (codigo == 'cronograma_curva_s')
            self._opts_frame.setVisible(
                en_cron_tabular or en_cron_curva or es_completo
            )
            try:
                # Período aplica para cronogramas individuales y para completo
                self._cmb_periodo.setVisible(
                    en_cron_tabular or en_cron_curva or es_completo
                )
                self._lbl_per.setVisible(
                    en_cron_tabular or en_cron_curva or es_completo
                )
                # Papel y "Una sola hoja" no aplican en completo (cada
                # sección se auto-ajusta).
                self._cmb_papel.setVisible(en_cron_tabular or en_cron_curva)
                self._lbl_pap.setVisible(en_cron_tabular or en_cron_curva)
                self._chk_unahoja.setVisible(en_cron_tabular)
            except Exception:
                pass
        if hasattr(self, '_cmb_sub'):
            self._aplicar_sub_a_botones(codigo)

    def _orden_secciones(self) -> list[str]:
        """Códigos de sección del Completo en el ORDEN DE LAS TARJETAS del
        sidebar (reordenables por arrastre). Secciones sin tarjeta mapeada
        caen al final en el orden del catálogo."""
        orden = [_CARD_A_SECCION[c] for c in getattr(self, '_orden_cards', [])
                 if c in _CARD_A_SECCION]
        orden += [c for c, _ in _SECCIONES_COMPLETO if c not in orden]
        # «Insumos x Sub» solo si el proyecto tiene más de un sub-presupuesto
        # (igual que su tarjeta): si no, duplicaría la sección «Insumos».
        try:
            if not pdf_reports.subpresupuestos_de(self.pid):
                orden = [c for c in orden if c != 'insumos_sub']
        except Exception:
            orden = [c for c in orden if c != 'insumos_sub']
        return orden

    def _on_orden_cards(self, codes: list):
        """Tras arrastrar una tarjeta: persistir orden, reordenar las casillas
        del Completo y regenerar la vista previa si el Completo está activo."""
        qs = QSettings('ingePresupuestos', 'reportes')
        qs.setValue(f'orden_tarjetas_{self.pid}', ','.join(codes))
        self._orden_cards = list(codes)
        if hasattr(self, '_sec_hl'):
            for i, sec in enumerate(self._orden_secciones(), start=1):
                chk = self._chk_sec.get(sec)
                if chk is not None:
                    self._sec_hl.removeWidget(chk)
                    self._sec_hl.insertWidget(i, chk)
        if getattr(self, '_tipo_actual', None) == 'completo':
            self._sec_timer.start()

    def _secciones_completo_sel(self) -> list[str]:
        """Códigos de sección marcados, en el orden elegido por el usuario."""
        return [c for c in self._orden_secciones()
                if self._chk_sec[c].isChecked()]

    def _on_secciones_cambiadas(self):
        """Persiste la selección y regenera la vista previa del Completo."""
        qs = QSettings('ingePresupuestos', 'reportes')
        qs.setValue(f'completo_secciones_{self.pid}',
                    ','.join(self._secciones_completo_sel()))
        if self._tipo_actual == 'completo':
            self._regenerar_preview()

    def _sin_separadores(self) -> bool:
        """True si el usuario pidió el Completo sin páginas divisoras."""
        chk = getattr(self, '_chk_sin_sep', None)
        return bool(chk is not None and chk.isChecked())

    def _on_sin_sep_cambiado(self, _checked: bool):
        """Persiste el toggle «Sin separadores» y regenera la vista previa."""
        qs = QSettings('ingePresupuestos', 'reportes')
        qs.setValue(f'completo_sin_separadores_{self.pid}',
                    self._sin_separadores())
        if getattr(self, '_tipo_actual', None) == 'completo':
            self._sec_timer.start()

    def _set_busy_cursor(self, on: bool):
        """Cursor de espera balanceado (evita push/pop desbalanceado)."""
        if on and not getattr(self, '_cursor_busy', False):
            QApplication.setOverrideCursor(Qt.WaitCursor)
            self._cursor_busy = True
        elif not on and getattr(self, '_cursor_busy', False):
            QApplication.restoreOverrideCursor()
            self._cursor_busy = False

    def _progreso(self, frac, mensaje=None):
        """Callback de progreso para reportes síncronos (Completo/cronogramas).
        `frac` 0..1 (o None = indeterminado). Repinta YA con processEvents."""
        if mensaje is not None:
            self._lbl_state.setText(mensaje)
        if frac is None:
            self._progress.setRange(0, 0)        # indeterminado (rebote)
        else:
            self._progress.setRange(0, 100)
            self._progress.setValue(max(0, min(100, int(frac * 100))))
        QApplication.processEvents()

    @_del_proyecto
    def _regenerar_preview(self):
        if not self._tipo_actual:
            return
        # Un Completo a medio generar: si se pide lo mismo (volver a la
        # vista, `cargar()`) sigue; si no, se corta limpio y se genera lo
        # pedido.
        if self._trabajo is not None:
            if (self._tipo_actual == 'completo'
                    and self._firma_completo() == self._firma_trabajo):
                return
            self._cancelar_trabajo()
        # Guard de reentrada: el progreso usa processEvents() y la vista
        # previa va en un hilo, así que el usuario puede clicar otro reporte
        # u otro sub-presupuesto mientras se genera. No se lanza un segundo
        # trabajo, pero se recuerda: al terminar el que corre, si ya no es lo
        # pedido, se descarta y se genera lo de ahora (antes se ignoraba y
        # quedaba, p. ej., la Memoria bajo el rótulo «Presupuesto»).
        clave = (self._tipo_actual, self._sub_elegido())
        if getattr(self, '_generando', False):
            if clave != getattr(self, '_clave_generando', None):
                self._regen_pendiente = True
            return
        self._generando = True
        self._regen_pendiente = False
        self._clave_generando = clave
        from utils.i18n import tr as _tr_rep
        self._lbl_state.setText(_tr_rep("Generando vista previa") + "…")
        self._progress.setRange(0, 0)            # indeterminado por defecto
        self._progress.setVisible(True)
        self._preview_stack.setCurrentIndex(0)
        for b in (self._btn_pdf, self._btn_print):
            b.setEnabled(False)
        # Cursor de espera + repintar la página de carga ANTES del trabajo
        # pesado (los reportes síncronos bloquean el hilo principal y, sin
        # esto, el usuario no veía nada y creía que la app se colgó).
        self._set_busy_cursor(True)
        QApplication.processEvents()

        if self._worker and self._worker.isRunning():
            self._worker.quit()
            self._worker.wait(500)

        # Cronograma — usa el renderizador rico (CronogramaView), no el HTML.
        # Se ejecuta en main thread porque construye QGraphicsScenes.
        if self._tipo_actual == 'cronograma':
            try:
                path = self._render_gantt_rich_pdf()
                if path:
                    self._on_pdf_listo(path)
                else:
                    self._on_pdf_falla(tr("No se pudo cargar el proyecto."))
            except Exception as e:
                import traceback; traceback.print_exc()
                self._on_pdf_falla(f"{type(e).__name__}: {e}")
            return

        # Cronograma valorizado / adquisiciones — forzar una sola hoja y auto-papel.
        if self._tipo_actual in ('cronograma_valorizado', 'cronograma_adquisiciones'):
            try:
                path = self._render_cronograma_tabular_pdf(self._tipo_actual)
                if path:
                    self._on_pdf_listo(path)
                else:
                    self._on_pdf_falla(tr("No se pudo cargar el proyecto."))
            except Exception as e:
                import traceback; traceback.print_exc()
                self._on_pdf_falla(f"{type(e).__name__}: {e}")
            return

        # Curva S — render rico (gráfico + KPIs + tabla) en una sola hoja.
        if self._tipo_actual == 'cronograma_curva_s':
            try:
                path = self._render_curva_s_rich_pdf()
                if path:
                    self._on_pdf_listo(path)
                else:
                    self._on_pdf_falla(tr("No se pudo cargar el proyecto."))
            except Exception as e:
                import traceback; traceback.print_exc()
                self._on_pdf_falla(f"{type(e).__name__}: {e}")
            return

        # Reporte Completo — merge de PDFs (núcleo HTML + cronogramas
        # ricos), paso a paso: la vista previa se va llenando sección por
        # sección y la interfaz responde entre paso y paso.
        if self._tipo_actual == 'completo':
            # El trabajo paso a paso lleva su propia guarda (`_trabajo`):
            # otro pedido mientras corre lo corta, no espera a que termine.
            self._generando = False
            try:
                self._iniciar_completo_progresivo()
            except Exception as e:
                import traceback; traceback.print_exc()
                self._cancelar_trabajo()
                self._on_pdf_falla(f"{type(e).__name__}: {e}")
            return

        self._worker = _PdfWorker(self._tipo_actual, self.pid, parent=self,
                                  sub=self._sub_elegido())
        self._worker.finished_ok.connect(self._on_pdf_listo)
        self._worker.failed.connect(self._on_pdf_falla)
        self._worker.start()

    @cache_reportes.cacheado('gantt', 'reporte_gantt_')
    @_del_proyecto
    def _render_gantt_rich_pdf(self) -> Optional[str]:
        """Renderiza el Gantt usando el pipeline rico de CronogramaView
        (con barras gráficas redondeadas, flechas tipadas, hitos coloreados,
        línea HOY, sombreado de feriados, etc.) en lugar del HTML básico.

        Auto-selecciona tamaño de papel según volumen del proyecto y fuerza
        modo 'fit' (todo en una sola hoja apaisada). Retorna la ruta al PDF
        temporal o None si no hay datos."""
        try:
            self._ensure_cron_helper()
        except Exception:
            return None

        partidas = getattr(self._cron_helper, '_partidas', []) or []
        tasks    = getattr(self._cron_helper, '_tasks', {}) or {}
        if not partidas:
            return None
        n_partidas = sum(1 for p in partidas if not p.get('es_titulo'))
        n_dias = max((t.get('EF', 0) for t in tasks.values()), default=0)
        plazo  = self._cron_helper._proy.get('plazo') or 0
        n_dias = max(n_dias, plazo, 30)

        # Auto-selección de papel — buscar que todo entre cómodo en una hoja
        if n_partidas <= 25 and n_dias <= 60:
            papel = 'A4'
        elif n_partidas <= 60 and n_dias <= 180:
            papel = 'A3'
        elif n_partidas <= 120 and n_dias <= 360:
            papel = 'A2'
        else:
            papel = 'A1'

        tmp = tempfile.NamedTemporaryFile(
            prefix="reporte_gantt_", suffix='.pdf', delete=False
        )
        tmp.close()
        gantt = self._cron_helper._gantt_w
        gantt._render_pdf_completo(
            tmp.name,
            modo='fit', orient='landscape',
            incluir_pred=False, escala='auto',
            hojas_x=0, papel=papel,
            # encabezado / pie / leyenda / página: según el formato de reportes
        )
        return tmp.name

    @cache_reportes.cacheado('tabular', 'reporte_cronograma_')
    def _render_cronograma_tabular_pdf(self, tipo: str) -> Optional[str]:
        """Genera Cronograma Valorizado o Adquisición de Insumos en una sola
        hoja apaisada con papel auto-seleccionado. Usa el renderizador HTML
        con `periodos_por_pagina=-1` para comprimir todo en una hoja."""
        from core import pdf_reports as _pr
        from core.database import get_db, calcular_totales
        from core.cronograma import get_cronograma_map

        conn = get_db()
        row = conn.execute("SELECT * FROM proyectos WHERE id=?",
                              (self.pid,)).fetchone()
        if not row:
            conn.close()
            return None
        proy = dict(row)
        items, _ = calcular_totales(self.pid)
        cron_map = get_cronograma_map(conn, self.pid)
        conn.close()

        plazo = int(proy.get('plazo') or 30)
        max_end = 0
        for cd in cron_map.values():
            end = (cd.get('inicio_dia') or 1) + (cd.get('duracion') or 0) - 1
            max_end = max(max_end, end)
        n_partidas = sum(1 for entry in items
                          if not entry['partida'].get('es_titulo'))

        # Selección de escala — combo del usuario manda (Auto/Semanal/Mensual).
        n_dias = max(max_end, plazo, 7)
        sel_per = (self._cmb_periodo.currentIndex()
                    if hasattr(self, '_cmb_periodo') else 0)
        if sel_per == 1:        # Semanal
            escala, period_days = 'semana', 7
        elif sel_per == 2:      # Mensual
            escala, period_days = 'mes', 30
        else:                    # Auto
            # Default Mensual (Marco preferencia general). Para plazos muy
            # cortos (≤ 60 días, ~2 meses) cae a Semanal porque mostrar 1-2
            # columnas de mes pierde detalle.
            escala, period_days = 'mes', 30
            if n_dias <= 60:
                escala, period_days = 'semana', 7
        n_periods = max(1, (n_dias + period_days - 1) // period_days)

        # Toggle: una sola hoja vs multipágina
        una_hoja = (self._chk_unahoja.isChecked()
                     if hasattr(self, '_chk_unahoja') else True)

        # Papel: combo del usuario manda; Auto = elegir según volumen.
        sel_pap = (self._cmb_papel.currentIndex()
                    if hasattr(self, '_cmb_papel') else 0)
        if sel_pap == 0:
            # Auto — papel más generoso para mejor legibilidad
            if n_periods <= 10 and n_partidas <= 25:
                papel = 'A4'
            elif n_periods <= 20 and n_partidas <= 50:
                papel = 'A3'
            elif n_periods <= 36 and n_partidas <= 100:
                papel = 'A2'
            elif n_periods <= 60 and n_partidas <= 180:
                papel = 'A1'
            else:
                papel = 'A0'
        else:
            papel = ["A4", "A3", "A2", "A1", "A0"][sel_pap - 1]

        # Configurar el helper compartido y generar
        _pr._BUILD_HTML_PAPER['paper'] = papel
        _pr._BUILD_HTML_PAPER['orient'] = 'landscape'
        _pr._BUILD_HTML_PAPER['escala'] = escala
        _pr._BUILD_HTML_PAPER['periodos_por_pagina'] = (-1 if una_hoja else 0)
        _pr._BUILD_HTML_PAPER['show_fechas'] = False

        prefix = ('reporte_valorizado_' if tipo == 'cronograma_valorizado'
                   else 'reporte_adquisiciones_')
        tmp = tempfile.NamedTemporaryFile(
            prefix=prefix, suffix='.pdf', delete=False
        )
        tmp.close()
        _pr.generar_pdf_archivo(
            tipo, self.pid, tmp.name,
            with_cover=False, paper=papel, orient='landscape',
        )
        return tmp.name

    @cache_reportes.cacheado('curva_s', 'reporte_curva_s_')
    def _render_curva_s_rich_pdf(self) -> Optional[str]:
        """Genera la Curva S usando el renderizador pulido del CurvaSWidget
        (header + KPIs + gráfico embebido + tabla). Papel auto-seleccionado;
        el usuario puede sobreescribirlo desde el combo Papel."""
        try:
            self._ensure_cron_helper()
        except Exception:
            return None
        curva = getattr(self._cron_helper, '_curva_w', None)
        if curva is None:
            return None
        self._aplicar_periodo_curva(curva)
        # Forzar recarga para tener _last_data fresco con el período aplicado.
        curva.cargar()
        data = getattr(curva, '_last_data', None)
        if not data or data.get('total_general', 0) <= 0:
            return None
        n_periods = data.get('n_periods', 0)

        # Papel: combo del usuario o auto.
        sel_pap = (self._cmb_papel.currentIndex()
                    if hasattr(self, '_cmb_papel') else 0)
        if sel_pap == 0:
            # Auto — Curva S tiene chart + tabla; el ancho de tabla depende
            # del número de períodos.
            if n_periods <= 16:
                papel = 'A4'
            elif n_periods <= 30:
                papel = 'A3'
            elif n_periods <= 60:
                papel = 'A2'
            else:
                papel = 'A1'
        else:
            papel = ["A4", "A3", "A2", "A1", "A0"][sel_pap - 1]

        tmp = tempfile.NamedTemporaryFile(
            prefix="reporte_curva_s_", suffix='.pdf', delete=False
        )
        tmp.close()
        curva._render_pdf(tmp.name, paper=papel, orient='portrait')
        return tmp.name

    # ── Reporte Completo paso a paso ────────────────────────────────────
    # La vista previa del Completo no espera al PDF final: `_TrabajoCompleto`
    # hace un paso por vuelta del bucle de eventos (QTimer 0) y, cada tanto,
    # lo que ya está dibujado del principio se une en un PDF provisional
    # que se carga en la vista sin perder la posición de lectura. Lo que se
    # guarda o imprime es solo el final: Guardar e Imprimir siguen apagados
    # hasta `_on_completo_listo`. No va en un hilo: el Gantt y la Curva S se
    # dibujan con widgets, y maquetar un QTextDocument retiene el GIL, así
    # que un hilo tampoco dejaría respirar a la interfaz.

    def _firma_completo(self) -> tuple:
        """Lo que cambia el Completo además del tipo: si cambia a mitad de
        generación, se vuelve a empezar."""
        return (tuple(self._secciones_completo_sel()), self._sin_separadores(),
                self._cmb_periodo.currentIndex())

    def _iniciar_completo_progresivo(self):
        # Ya generado igual (core/cache_reportes): la misma clave que el
        # Completo de una vez (`_render_completo_merged_pdf(rapido=False)`),
        # que da el mismo PDF.
        ruta, self._ficha_cache = cache_reportes.buscar_centro(
            self, 'completo', 'reporte_completo_', rapido=False)
        if ruta:
            # Lo de una generación anterior no vale aquí: con `_parcial_t`
            # viejo, `_on_completo_listo` creía que ya se veía la provisional
            # y la vista previa se quedaba en «Generando…» para siempre
            # (ronda de Windows, 30-11-2026).
            self._parcial_t = None
            self._parcial_w = None
            self._on_completo_listo(ruta)
            return
        piezas = self._plan_completo(rapido=False)
        if not piezas:
            self._on_pdf_falla(tr("No se pudo generar el reporte."))
            return
        self._trabajo = _TrabajoCompleto(piezas, provisional=True,
                                         recordadas=self._hojas_recordadas())
        self._firma_trabajo = self._firma_completo()
        self._n_secciones = max(p['num'] for p in piezas)
        self._parcial_w = None
        self._parcial_n = 0
        self._parcial_hojas = 0
        self._parcial_t = None
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._actualizar_indicador()
        QTimer.singleShot(0, self, self._paso_completo)

    def _paso_completo(self):
        trabajo = self._trabajo
        if trabajo is None or trabajo.terminado:
            return
        try:
            from utils.formatting import proyecto_documento
            with proyecto_documento(self.pid):
                trabajo.paso()
        except Exception as e:                       # noqa: BLE001
            import traceback; traceback.print_exc()
            trabajo.cancelar()
            if self._trabajo is trabajo:
                self._cancelar_trabajo()
                self._on_pdf_falla(f"{type(e).__name__}: {e}")
            return
        if self._trabajo is not trabajo:     # se cortó mientras (eventos anidados)
            trabajo.cancelar()
            _borrar(trabajo.resultado)
            return
        if trabajo.terminado:
            self._trabajo = None
            cache_reportes.guardar(getattr(self, '_ficha_cache', None),
                                   trabajo.resultado)
            self._ficha_cache = None
            self._recordar_hojas(trabajo)
            self._ocultar_indicador()
            self._on_completo_listo(trabajo.resultado)
            return
        self._actualizar_indicador()
        if self._vista_parcial(trabajo):
            self._seguir_cuando_se_pinte()
        else:
            QTimer.singleShot(0, self, self._paso_completo)

    def _seguir_cuando_se_pinte(self):
        """Tras cargar una vista provisional, el paso siguiente espera a que
        la vista pinte la hoja: QPdfView la dibuja en otro hilo (~30 ms) y
        la entrega por el bucle de eventos, y un paso largo (maquetar los
        ACU, ~2 s) la dejaría en blanco todo ese rato. Tope: 150 ms."""
        from PySide6.QtPdf import QPdfPageRenderer
        rend = self._pdf_view.findChild(QPdfPageRenderer)
        if rend is None:
            QTimer.singleShot(0, self, self._paso_completo)
            return
        if not getattr(self, '_rend_conectado', False):
            rend.pageRendered.connect(self._on_hoja_pintada)
            self._rend_conectado = True
        self._esperando_pintar = True
        self._espera_n = getattr(self, '_espera_n', 0) + 1
        n = self._espera_n
        QTimer.singleShot(150, self, lambda: self._on_hoja_pintada(espera=n))

    def _on_hoja_pintada(self, *_a, espera=None):
        if not getattr(self, '_esperando_pintar', False):
            return
        if espera is not None and espera != self._espera_n:
            return                    # tope de una espera anterior
        self._esperando_pintar = False
        # Que la hoja recién llegada quede pintada antes del paso siguiente.
        self._pdf_view.viewport().repaint()
        QTimer.singleShot(0, self, self._paso_completo)

    def _actualizar_indicador(self):
        t = self._trabajo
        if t is None:
            return
        sec = t.seccion_en_curso()
        if sec is None:
            texto = tr("Generando… numerando las páginas")
        else:
            texto = tr("Generando… sección {i} de {n}").format(
                i=sec, n=self._n_secciones)
        self._lbl_generando.setText(texto)
        self._lbl_generando.setVisible(True)
        # Mientras no hay nada que mostrar, la página de carga lleva la barra.
        self._lbl_state.setText(tr("Generando reporte completo… ({nombre})").format(
            nombre=tr(t.nombre_paso())))
        self._progress.setValue(int(t.fraccion() * 100))

    def _ocultar_indicador(self):
        self._lbl_generando.setVisible(False)
        self._lbl_generando.clear()

    # Cada vista provisional cuesta: unirla y escribirla (~1 ms por hoja,
    # pypdf) y que la vista la vuelva a pintar (~30 ms). Entre una y otra
    # pasan al menos 4 ms por hoja (o 0,15 s), y solo se publica si la vista
    # al menos se duplica o gana 20 hojas.
    _PARCIAL_S_POR_HOJA = 0.004
    _PARCIAL_MIN_S = 0.15
    _PARCIAL_MIN_HOJAS = 20

    def _vista_parcial(self, trabajo: _TrabajoCompleto) -> bool:
        """Muestra lo que ya está dibujado del principio del Completo.
        True si cargó una vista nueva."""
        if self._mos_mode_on:
            return False              # el mosaico se arma con el PDF final
        hojas = trabajo.hojas_listas()
        if self._parcial_t is not None:
            if trabajo.queda_poco():
                return False          # el final llega enseguida
            if (hojas < 2 * self._parcial_hojas
                    and hojas - self._parcial_hojas < self._PARCIAL_MIN_HOJAS):
                return False
            espera = max(self._PARCIAL_MIN_S, self._PARCIAL_S_POR_HOJA * hojas)
            if time.perf_counter() - self._parcial_t < espera:
                return False
        listas = trabajo.listas()
        if len(listas) <= self._parcial_n:
            return False
        from pypdf import PdfWriter
        if self._parcial_w is None:
            self._parcial_w = PdfWriter()
        for ruta in listas[self._parcial_n:]:
            self._parcial_w.append(ruta)
        self._parcial_n = len(listas)
        self._parcial_hojas = hojas
        tmp = tempfile.NamedTemporaryFile(prefix='reporte_completo_parcial_',
                                          suffix='.pdf', delete=False)
        tmp.close()
        with open(tmp.name, 'wb') as fh:
            self._parcial_w.write(fh)
        primera = self._parcial_t is None
        self._cargar_conservando_vista(tmp.name)
        self._parciales.append(tmp.name)
        self._borrar_parciales(excepto=tmp.name)
        if primera:
            self._progress.setVisible(False)
            self._set_busy_cursor(False)
            self._preview_stack.setCurrentIndex(1)
            self._fit_width()
        self._parcial_t = time.perf_counter()
        return True

    def _cargar_conservando_vista(self, path: str):
        """Carga `path` en la vista previa sin volver a la primera hoja."""
        vsb = self._pdf_view.verticalScrollBar()
        hsb = self._pdf_view.horizontalScrollBar()
        v, h = vsb.value(), hsb.value()
        self._pdf_doc.load(path)
        vsb.setValue(v)
        hsb.setValue(h)

    def _borrar_parciales(self, excepto: Optional[str] = None):
        quedan = []
        for p in self._parciales:
            if p == excepto:
                quedan.append(p)
                continue
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass
            except OSError:
                quedan.append(p)      # Windows: aún abierto; otra vez luego
        self._parciales = quedan

    def _on_completo_listo(self, path: Optional[str]):
        if not path:
            self._on_pdf_falla(tr("No se pudo generar el reporte."))
            return
        if self._parcial_t is None or self._mos_mode_on:
            self._on_pdf_listo(path)
            self._borrar_parciales()
            return
        # Ya se estaba leyendo la versión provisional: el final la reemplaza
        # en el mismo sitio (sin `_fit_width`, que volvería a la hoja 1).
        self._progress.setVisible(False)
        self._set_busy_cursor(False)
        if self._tmp_pdf and self._tmp_pdf != path:
            try:
                os.unlink(self._tmp_pdf)
            except OSError:
                pass
        self._tmp_pdf = path
        self._cargar_conservando_vista(path)
        self._parcial_w = None
        self._parcial_t = None      # terminada: la próxima vez no hay provisional
        self._borrar_parciales()
        for b in (self._btn_pdf, self._btn_print):
            b.setEnabled(True)

    def _cancelar_trabajo(self):
        """Corta el Completo en curso (si lo hay) y borra sus temporales."""
        t, self._trabajo = self._trabajo, None
        self._firma_trabajo = None
        self._parcial_w = None
        self._parcial_n = 0
        self._parcial_hojas = 0
        self._parcial_t = None
        self._esperando_pintar = False
        self._ocultar_indicador()
        if t is not None:
            t.cancelar()

    def _rehacer_si_cambio(self, path: str | None = None) -> bool:
        """Tras un trabajo: si mientras corría se pidió otro reporte u otro
        sub-presupuesto, descarta lo generado y genera lo pedido."""
        if not getattr(self, '_regen_pendiente', False):
            return False
        self._regen_pendiente = False
        if (self._tipo_actual, self._sub_elegido()) == getattr(
                self, '_clave_generando', None):
            return False
        if path and path != self._tmp_pdf:
            try:
                os.unlink(path)
            except OSError:
                pass
        QTimer.singleShot(0, self, self._regenerar_preview)
        return True

    def _on_pdf_listo(self, path: str):
        self._generando = False
        if self._rehacer_si_cambio(path):
            return
        self._progress.setVisible(False)
        self._set_busy_cursor(False)
        # Limpiar PDF temporal anterior
        if self._tmp_pdf and self._tmp_pdf != path:
            try:
                os.unlink(self._tmp_pdf)
            except OSError:
                pass
        self._tmp_pdf = path
        self._pdf_doc.load(path)
        self._borrar_parciales()     # vista provisional de un Completo cortado
        # Restaurar vista activa (página o mosaico)
        if getattr(self, '_mos_mode_on', False):
            self._rebuild_mosaico()
            self._preview_stack.setCurrentIndex(2)
        else:
            self._preview_stack.setCurrentIndex(1)
            self._fit_width()
        for b in (self._btn_pdf, self._btn_print):
            b.setEnabled(True)

    # ── Vista (Página / Mosaico) ───────────────────────────────────────
    def _on_vista_cambiada(self, idx: int):
        """Handler del combo único: índice 0 = Página, 1-6 = Mosaico Ncol."""
        data = self._cmb_vista.itemData(idx)
        if not data:
            return
        modo, cols = data
        self._mos_mode_on = (modo == 'mosaico')
        if cols:
            self._mosaico_cols = int(cols)
        # Zoom +/-/fit aplica a vista de página solamente
        for b in (self._btn_zoom_in, self._btn_zoom_out, self._btn_fit):
            b.setEnabled(not self._mos_mode_on)
        if self._mos_mode_on:
            if self._pdf_doc.pageCount() <= 0:
                return
            self._rebuild_mosaico()
            self._preview_stack.setCurrentIndex(2)
        else:
            self._preview_stack.setCurrentIndex(1)

    def _rebuild_mosaico(self):
        """Renderiza cada página del PDF y la coloca en la grilla."""
        # Limpiar grilla previa
        while self._mos_grid.count():
            it = self._mos_grid.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
        n = self._pdf_doc.pageCount()
        if n <= 0:
            return
        # Cap a `cols ≤ n` — si el user pidió 4 cols y solo hay 3 páginas,
        # las 3 ocupan TODO el ancho (no se ven aplastadas en 3/4).
        cols = max(1, min(int(self._mosaico_cols), n))
        # Limpiar stretch de cols previos (si antes había más).
        prev_cols = max(1, int(self._mosaico_cols))
        for c in range(prev_cols + 1):
            self._mos_grid.setColumnStretch(c, 0)
        # Calcular ancho disponible del scroll area para distribuir las páginas
        avail = max(400, self._mos_scroll.viewport().width() - 32)
        thumb_w = max(140, int((avail - (cols - 1) * 14) / cols) - 4)
        for i in range(n):
            # Tamaño de la página en puntos → píxeles a 96dpi
            page_pts = self._pdf_doc.pagePointSize(i)
            if page_pts.width() <= 0 or page_pts.height() <= 0:
                continue
            aspect = page_pts.height() / page_pts.width()
            tw = thumb_w
            th = int(tw * aspect)
            img = self._pdf_doc.render(i, QSize(tw, th))
            pix = QPixmap.fromImage(img)
            # Card contenedor: sombra simulada + número de página
            card = QFrame()
            card.setStyleSheet(
                f"QFrame {{ background:{WHITE}; border:1px solid {SLATE_100};"
                f" border-radius:4px; }}"
                f"QFrame:hover {{ border:1px solid {ORANGE}; }}"
            )
            cv = QVBoxLayout(card)
            cv.setContentsMargins(4, 4, 4, 4)
            cv.setSpacing(2)
            lbl = QLabel()
            lbl.setPixmap(pix)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("background:white; border:none;")
            cv.addWidget(lbl)
            cap = QLabel(tr("Página {p} de {n}").format(p=i + 1, n=n))
            cap.setAlignment(Qt.AlignCenter)
            cap.setStyleSheet(
                f"color:{SLATE_500}; font-size:10px; padding:2px 0;"
                " background:transparent; border:none;"
            )
            cv.addWidget(cap)
            # Doble clic en la página → cambiar a vista normal en esa página
            lbl.mouseDoubleClickEvent = (
                lambda _e, page=i: self._abrir_pagina_en_vista(page)
            )
            self._mos_grid.addWidget(card, i // cols, i % cols)
        # Stretch para que las columnas no se desperdiguen
        for c in range(cols):
            self._mos_grid.setColumnStretch(c, 1)

    def _abrir_pagina_en_vista(self, page_index: int):
        """Doble clic en una página del mosaico → vuelve a vista de página
        y navega a esa página."""
        self._cmb_vista.setCurrentIndex(0)   # 0 = Página
        try:
            self._pdf_view.pageNavigator().jump(page_index, QPoint(0, 0), 1.0)
        except Exception:
            pass

    def _on_pdf_falla(self, msg: str):
        self._generando = False
        if self._rehacer_si_cambio():
            return
        self._progress.setVisible(False)
        self._set_busy_cursor(False)
        self._lbl_state.setText(tr("Error al generar el reporte:\n\n{msg}").format(msg=msg))
        self._preview_stack.setCurrentIndex(0)
        for b in (self._btn_pdf, self._btn_print):
            b.setEnabled(True)

    # ─── Zoom ────────────────────────────────────────────────────────────────

    def _cambiar_zoom(self, delta: float):
        z = self._pdf_view.zoomFactor() + delta
        z = max(0.4, min(3.0, z))
        self._pdf_view.setZoomMode(QPdfView.ZoomMode.Custom)
        self._pdf_view.setZoomFactor(z)
        self._lbl_zoom.setText(f"{int(z * 100)}%")

    def eventFilter(self, obj, event):
        """Sobre el viewport del QPdfView:
        - Ctrl+wheel  → zoom in/out
        - Mid-click + drag → pan (manito) — clásico de visores PDF.
        """
        from PySide6.QtCore import QEvent
        # Al destruirse la vista, Qt puede haber borrado ya el visor y seguir
        # mandando eventos: usarla lanzaría dentro del filtro.
        if not isValid(self._pdf_view):
            return False
        if obj is not self._pdf_view.viewport():
            return super().eventFilter(obj, event)

        et = event.type()
        # ── Zoom con Ctrl+rueda ───────────────────────────────────────────
        if et == QEvent.Wheel and (event.modifiers() & Qt.ControlModifier):
            angle = event.angleDelta().y()
            if angle != 0:
                self._cambiar_zoom(0.1 if angle > 0 else -0.1)
            return True

        # ── Pan con mid-click ─────────────────────────────────────────────
        if et == QEvent.MouseButtonPress and event.button() == Qt.MiddleButton:
            self._pan_start_pos = event.position().toPoint()
            sb_h = self._pdf_view.horizontalScrollBar()
            sb_v = self._pdf_view.verticalScrollBar()
            self._pan_start_h = sb_h.value() if sb_h else 0
            self._pan_start_v = sb_v.value() if sb_v else 0
            self._pdf_view.viewport().setCursor(Qt.ClosedHandCursor)
            return True
        if et == QEvent.MouseMove and (event.buttons() & Qt.MiddleButton):
            if getattr(self, '_pan_start_pos', None) is not None:
                delta = event.position().toPoint() - self._pan_start_pos
                sb_h = self._pdf_view.horizontalScrollBar()
                sb_v = self._pdf_view.verticalScrollBar()
                if sb_h:
                    sb_h.setValue(self._pan_start_h - delta.x())
                if sb_v:
                    sb_v.setValue(self._pan_start_v - delta.y())
            return True
        if et == QEvent.MouseButtonRelease and event.button() == Qt.MiddleButton:
            self._pan_start_pos = None
            self._pdf_view.viewport().unsetCursor()
            return True

        return super().eventFilter(obj, event)

    def _fit_width(self):
        self._pdf_view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        # Estimar zoom para mostrar en label (aproximado)
        self._lbl_zoom.setText(tr("Ajus."))

    # ─── Acciones ────────────────────────────────────────────────────────────

    def _resumen_nombre_obra(self, n_palabras: int = 5) -> str:
        """Toma el nombre del proyecto, lo recorta a `n_palabras` palabras y
        lo sanitiza para uso como nombre de archivo. Espejo de la regla
        validada con Marco: primero el tipo de reporte, después el nombre
        de la obra resumido (≤5 palabras) para evitar paths kilométricos.
        """
        import re
        s = (self._proy_nombre or 'proyecto').strip()
        palabras = re.split(r'\s+', s)
        s = ' '.join(palabras[:n_palabras])
        s = re.sub(r'[^\w\-_. ]', '_', s)
        s = re.sub(r'\s+', '_', s)
        return s or 'proyecto'

    def _nombre_archivo(self, ext: str) -> str:
        """Nombre sugerido: `<tipo>_<obra resumida>.<ext>`."""
        tipo = self._tipo_actual or 'reporte'
        obra = self._resumen_nombre_obra()
        if self._sub_elegido() is not None:      # un solo sub-presupuesto (#77)
            obra = f"{self._safe_name(self._cmb_sub.currentText(), 3)}_{obra}"
        return f"{tipo}_{obra}.{ext}"

    def _dir_descargas(self) -> str:
        """Última carpeta usada para guardar reportes (persistida en QSettings).
        Por defecto la ruta configurada, luego Descargas, luego HOME."""
        s = QSettings("ingePresupuestos", "reportes")
        guardado = s.value("last_export_dir", "")
        if guardado and os.path.isdir(guardado):
            return guardado
        from core.database import get_config
        ruta_cfg = get_config('ruta_exportacion', '')
        if ruta_cfg and os.path.isdir(ruta_cfg):
            return ruta_cfg
        candidatos = [os.path.expanduser("~/Descargas"),
                      os.path.expanduser("~/Downloads"),
                      os.path.expanduser("~")]
        return next((c for c in candidatos if os.path.isdir(c)), os.getcwd())

    def _save_dir(self, path: str):
        """Persiste la carpeta del archivo recién guardado."""
        if not path:
            return
        d = os.path.dirname(path)
        if d and os.path.isdir(d):
            QSettings("ingePresupuestos", "reportes").setValue("last_export_dir", d)

    def _ruta_default(self, ext: str) -> str:
        return os.path.join(self._dir_descargas(), self._nombre_archivo(ext))

    def _guardar_pdf(self):
        if not self._tmp_pdf or not os.path.exists(self._tmp_pdf):
            QMessageBox.warning(self, tr("Reportes"), tr("Aún no hay un PDF generado."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Guardar PDF"), self._ruta_default('pdf'), "PDF (*.pdf)"
        )
        if not path:
            return
        self._save_dir(path)
        try:
            import shutil
            shutil.copyfile(self._tmp_pdf, path)
            QMessageBox.information(self, tr("Reportes"), tr("Guardado en:\n{path}").format(path=path))
        except Exception as e:
            QMessageBox.critical(self, tr("Reportes"), tr("No se pudo guardar:\n{e}").format(e=e))

    def _render_pdf_pagina_a_png(self, page: int, path: str, dpi: int = 200):
        """Renderiza una página del PDF temporal a PNG sin transparencia.
        El render de QPdfDocument incluye alfa; lo componemos sobre un
        QImage RGB32 con fondo blanco para asegurar opacidad total."""
        pts = self._pdf_doc.pagePointSize(page)
        if pts.width() <= 0 or pts.height() <= 0:
            raise RuntimeError(f"Página {page + 1} con dimensiones inválidas.")
        scale = dpi / 72.0
        w = max(1, int(round(pts.width()  * scale)))
        h = max(1, int(round(pts.height() * scale)))
        rendered = self._pdf_doc.render(page, QSize(w, h))
        out = QImage(w, h, QImage.Format_RGB32)
        out.fill(Qt.white)
        p = QPainter(out)
        p.drawImage(0, 0, rendered)
        p.end()
        if not out.save(path, "PNG"):
            raise RuntimeError("Qt no pudo escribir el PNG en el disco.")

    def _guardar_png(self):
        if not self._tmp_pdf or not os.path.exists(self._tmp_pdf):
            QMessageBox.warning(self, tr("Reportes"), tr("Aún no hay un PDF generado."))
            return
        n = self._pdf_doc.pageCount()
        if n <= 0:
            QMessageBox.warning(self, tr("Reportes"), tr("El PDF no tiene páginas."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Guardar PNG"), self._ruta_default('png'), "PNG (*.png)"
        )
        if not path:
            return
        self._save_dir(path)
        try:
            if n == 1:
                self._render_pdf_pagina_a_png(0, path)
                QMessageBox.information(self, tr("Reportes"),
                                            tr("Guardado en:\n{path}").format(path=path))
                return
            # Varias páginas → sufijo _pNN al stem elegido por el usuario.
            base, ext = os.path.splitext(path)
            if not ext:
                ext = '.png'
            ancho = len(str(n))
            archivos = []
            for i in range(n):
                out = f"{base}_p{str(i + 1).zfill(ancho)}{ext}"
                self._render_pdf_pagina_a_png(i, out)
                archivos.append(out)
            QMessageBox.information(self, tr("Reportes"),
                tr("Guardadas {n} imágenes en:\n{carpeta}\n\n"
                   "Primera: {primera}\n"
                   "Última:  {ultima}").format(
                    n=n, carpeta=os.path.dirname(path),
                    primera=os.path.basename(archivos[0]),
                    ultima=os.path.basename(archivos[-1]))
            )
        except Exception as e:
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, tr("Reportes"),
                tr("No se pudo exportar a PNG:\n{e}").format(e=e))

    @_del_proyecto
    def _guardar_excel(self):
        if not self._tipo_actual:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Guardar Excel"), self._ruta_default('xlsx'), "Excel (*.xlsx)"
        )
        if not path:
            return
        self._save_dir(path)
        try:
            # Cronograma valorizado / adquisiciones → render directo desde
            # los widgets enriquecidos (mismo .xlsx que el botón de la vista).
            if self._tipo_actual in ('cronograma_valorizado',
                                       'cronograma_adquisiciones'):
                self._ensure_cron_helper()
                if self._tipo_actual == 'cronograma_valorizado':
                    self._cron_helper._valorz_w._build_xlsx_valorizado(path)
                else:
                    self._cron_helper._insumos_w._build_xlsx(path)
                QMessageBox.information(self, tr("Reportes"),
                                            tr("Guardado en:\n{path}").format(path=path))
                return
            from core.exporter import (
                exportar_presupuesto, exportar_acus,
                exportar_insumos, exportar_metrados,
                exportar_gastos_generales, exportar_reporte_completo,
            )
            fn = {
                'presupuesto':      exportar_presupuesto,
                'acus':             exportar_acus,
                'insumos':          exportar_insumos,
                'insumos_sub':      lambda pid, **k: exportar_insumos(pid, por_sub=True, **k),
                'metrados':         exportar_metrados,
                'gastos_generales': exportar_gastos_generales,
                'completo':         exportar_reporte_completo,
            }.get(self._tipo_actual)
            if not fn:
                QMessageBox.warning(self, tr("Reportes"),
                                    tr("Excel no disponible para este tipo de reporte."))
                return
            sub = self._sub_elegido()
            buf = fn(self.pid) if sub is None else fn(self.pid, sub=sub)
            with open(path, 'wb') as f:
                f.write(buf.getvalue())
            QMessageBox.information(self, tr("Reportes"), tr("Guardado en:\n{path}").format(path=path))
        except Exception as e:
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, tr("Reportes"), tr("No se pudo exportar a Excel:\n{e}").format(e=e))

    @_del_proyecto
    def _guardar_word(self):
        if not self._tipo_actual:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Guardar Word"), self._ruta_default('docx'),
            "Word (*.docx)"
        )
        if not path:
            return
        self._save_dir(path)
        try:
            # Curva S — usa el _build_docx del CurvaSWidget
            if self._tipo_actual == 'cronograma_curva_s':
                self._ensure_cron_helper()
                curva = self._cron_helper._curva_w
                self._aplicar_periodo_curva(curva)
                curva.cargar()
                curva._build_docx(path)
                QMessageBox.information(self, tr("Reportes"),
                                            tr("Guardado en:\n{path}").format(path=path))
                return
            from core import word_reports
            word_reports.generar_word(self._tipo_actual, self.pid, path,
                                      sub=self._sub_elegido())
            QMessageBox.information(self, tr("Reportes"), tr("Guardado en:\n{path}").format(path=path))
        except NotImplementedError as e:
            QMessageBox.warning(self, tr("Reportes"),
                tr("Este reporte aún no tiene export a Word.\n\n{e}\n\n"
                   "Usa PDF mientras tanto.").format(e=e))
        except Exception as e:
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, tr("Reportes"),
                tr("No se pudo exportar a Word:\n{e}").format(e=e))

    @_del_proyecto
    def _guardar_odt(self):
        if not self._tipo_actual:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Guardar ODT"), self._ruta_default('odt'),
            "OpenDocument Text (*.odt)"
        )
        if not path:
            return
        self._save_dir(path)
        try:
            # Curva S — generamos .docx y lo convertimos a .odt
            if self._tipo_actual == 'cronograma_curva_s':
                import os, subprocess, tempfile
                from core.soffice import find_soffice, mensaje_instalacion
                soffice = find_soffice()
                if not soffice:
                    QMessageBox.warning(self, tr("Exportar ODT"),
                                          mensaje_instalacion())
                    return
                self._ensure_cron_helper()
                curva = self._cron_helper._curva_w
                self._aplicar_periodo_curva(curva)
                curva.cargar()
                tmp_fd, tmp_docx = tempfile.mkstemp(suffix='.docx',
                                                       prefix='curva_odt_')
                os.close(tmp_fd)
                try:
                    curva._build_docx(tmp_docx)
                    out_dir = os.path.dirname(os.path.abspath(path))
                    subprocess.run(
                        [soffice, '--headless', '--convert-to', 'odt',
                         '--outdir', out_dir, tmp_docx],
                        check=True, capture_output=True, timeout=60,
                    )
                    generated = os.path.join(
                        out_dir,
                        os.path.splitext(os.path.basename(tmp_docx))[0] + '.odt'
                    )
                    if os.path.exists(generated) and generated != path:
                        os.replace(generated, path)
                    if not os.path.exists(path):
                        raise RuntimeError("LibreOffice no generó el .odt")
                finally:
                    try: os.unlink(tmp_docx)
                    except Exception: pass
                QMessageBox.information(self, tr("Reportes"),
                                            tr("Guardado en:\n{path}").format(path=path))
                return
            from core import odt_reports
            odt_reports.generar_odt(self._tipo_actual, self.pid, path,
                                    sub=self._sub_elegido())
            QMessageBox.information(self, tr("Reportes"), tr("Guardado en:\n{path}").format(path=path))
        except NotImplementedError as e:
            QMessageBox.warning(self, tr("Reportes"),
                tr("Este reporte aún no tiene export a ODT.\n\n{e}\n\n"
                   "Usa PDF mientras tanto.").format(e=e))
        except Exception as e:
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, tr("Reportes"),
                tr("No se pudo exportar a ODT:\n{e}").format(e=e))

    @_del_proyecto
    def _guardar_ods(self):
        if not self._tipo_actual:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Guardar ODS"), self._ruta_default('ods'),
            "OpenDocument Spreadsheet (*.ods)"
        )
        if not path:
            return
        self._save_dir(path)
        try:
            # Cronograma valorizado / adquisiciones → reuso del flujo del
            # widget (xlsx temporal + LibreOffice convert-to ods).
            if self._tipo_actual in ('cronograma_valorizado',
                                       'cronograma_adquisiciones'):
                import os, subprocess, tempfile
                from core.soffice import find_soffice, mensaje_instalacion
                soffice = find_soffice()
                if not soffice:
                    QMessageBox.warning(self, tr("Exportar ODS"),
                                          mensaje_instalacion())
                    return
                self._ensure_cron_helper()
                tmp_fd, tmp_xlsx = tempfile.mkstemp(suffix='.xlsx',
                                                       prefix='cron_ods_')
                os.close(tmp_fd)
                try:
                    if self._tipo_actual == 'cronograma_valorizado':
                        self._cron_helper._valorz_w._build_xlsx_valorizado(tmp_xlsx)
                    else:
                        self._cron_helper._insumos_w._build_xlsx(tmp_xlsx)
                    out_dir = os.path.dirname(os.path.abspath(path))
                    subprocess.run(
                        [soffice, '--headless', '--convert-to', 'ods',
                         '--outdir', out_dir, tmp_xlsx],
                        check=True, capture_output=True, timeout=60,
                    )
                    generated = os.path.join(
                        out_dir,
                        os.path.splitext(os.path.basename(tmp_xlsx))[0] + '.ods'
                    )
                    if os.path.exists(generated) and generated != path:
                        os.replace(generated, path)
                    if not os.path.exists(path):
                        raise RuntimeError("LibreOffice no generó el .ods")
                finally:
                    try: os.unlink(tmp_xlsx)
                    except Exception: pass
                QMessageBox.information(self, tr("Reportes"),
                                            tr("Guardado en:\n{path}").format(path=path))
                return
            from core import ods_reports
            ods_reports.generar_ods(self._tipo_actual, self.pid, path,
                                    sub=self._sub_elegido())
            QMessageBox.information(self, tr("Reportes"), tr("Guardado en:\n{path}").format(path=path))
        except NotImplementedError as e:
            QMessageBox.warning(self, tr("Reportes"),
                tr("Este reporte aún no tiene export a ODS.\n\n{e}\n\n"
                   "Usa Excel mientras tanto.").format(e=e))
        except Exception as e:
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, tr("Reportes"),
                tr("No se pudo exportar a ODS:\n{e}").format(e=e))

    def _guardar_mpp(self):
        """Exporta el cronograma actual a Microsoft Project XML (.xml)."""
        if self._tipo_actual != 'cronograma':
            return
        import os
        sugerido = os.path.join(self._dir_descargas(),
                                  f"gantt_{self.pid}.xml")
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Guardar como MS Project (.xml)"),
            sugerido, "MS Project XML (*.xml)"
        )
        if not path:
            return
        self._save_dir(path)
        try:
            self._ensure_cron_helper()
            gantt = self._cron_helper._gantt_w
            # _exportar_mpp del GanttWidget escribe el XML directamente; lo
            # invocamos pasando el path destino vía save_dir bypass.
            from PySide6.QtCore import QSettings
            QSettings("ingePresupuestos", "exports").setValue("last_dir_gantt", os.path.dirname(path))
            self._mpp_a_path(gantt, path)
            QMessageBox.information(self, tr("Reportes"),
                                       tr("Cronograma exportado a:\n{path}").format(path=path))
        except Exception as e:
            import traceback; traceback.print_exc()
            QMessageBox.critical(self, tr("Reportes"),
                tr("No se pudo exportar a MPP:\n{e}").format(e=e))

    def _render_section_divider_pdf(self, n: int, nombre: str,
                                       descripcion: str = '') -> str:
        """Renderiza un divisor de sección como PDF de una sola página A4
        portrait, con título grande naranja + número + descripción centrados."""
        from PySide6.QtGui import QPdfWriter, QPageSize
        from PySide6.QtCore import QMarginsF
        from PySide6.QtGui import QPageLayout as _QPL
        tmp = tempfile.NamedTemporaryFile(
            prefix='completo_div_', suffix='.pdf', delete=False
        )
        tmp.close()
        writer = QPdfWriter(tmp.name)
        writer.setResolution(150)
        writer.setPageSize(QPageSize(QPageSize.A4))
        layout = _QPL(writer.pageLayout())
        layout.setOrientation(_QPL.Portrait)
        layout.setMargins(QMarginsF(20, 20, 20, 20))
        writer.setPageLayout(layout)
        painter = QPainter(writer)
        try:
            from core.pdf_reports import sin_alternativas
            painter.setFont(sin_alternativas(painter.font()))
            painter.setRenderHint(QPainter.Antialiasing, True)
            dpi = writer.logicalDpiX()
            mm = lambda v: v * dpi / 25.4
            paint_rect = writer.pageLayout().paintRect(_QPL.Unit.Point)
            page_w = paint_rect.width() * dpi / 72.0
            page_h = paint_rect.height() * dpi / 72.0
            # Centro vertical ~ 35% desde arriba
            cy = page_h * 0.32

            from PySide6.QtCore import QRectF as _QRectF
            painter.setPen(QColor("#F37329"))
            f = painter.font(); f.setPointSizeF(13); f.setBold(True)
            painter.setFont(f)
            painter.drawText(_QRectF(0, cy, page_w, mm(8)),
                                Qt.AlignCenter, f"— SECCIÓN {n} —")
            cy += mm(18)
            painter.setPen(QColor("#1F2A38"))
            f.setPointSizeF(26); painter.setFont(f)
            painter.drawText(_QRectF(0, cy, page_w, mm(18)),
                                Qt.AlignCenter, nombre)
            cy += mm(22)
            painter.setPen(QPen(QColor("#F37329"), 2.0))
            line_w = page_w * 0.28
            painter.drawLine(QPointF((page_w - line_w) / 2, cy),
                                QPointF((page_w + line_w) / 2, cy))
            if descripcion:
                cy += mm(8)
                painter.setPen(QColor("#485A6C"))
                f.setPointSizeF(11); f.setBold(False); f.setItalic(True)
                painter.setFont(f)
                painter.drawText(
                    _QRectF(page_w * 0.12, cy, page_w * 0.76, mm(25)),
                    int(Qt.AlignCenter) | int(Qt.TextWordWrap), descripcion
                )
        finally:
            painter.end()
        return tmp.name

    def _plan_completo(self, rapido: bool = False) -> Optional[list[dict]]:
        """Las piezas del Reporte Completo, en el orden del documento:
        - una por sección del núcleo HTML A4 (memoria → resumen → presupuesto
          → ACU → metrados → insumos → especificaciones), la primera con la
          portada principal;
        - por cada cronograma elegido, su divisor (salvo «Sin separadores»)
          y el reporte rico (Gantt, Valorizado, Adquisiciones, Curva S, cada
          uno con su papel).

        Cada pieza es un dict con `tipo` ('maquetado': HTML, se cuenta
        maquetando sin dibujar · 'dibujado': Gantt y Curva S, QPainter ·
        'divisor'), `fn` (`fn(offset, total)`, para el «Página n de N»
        global; divisor: `fn()`, no lleva número), `num` (n.º de sección),
        `nombre` (para el progreso) y `clave` (para recordar cuántas hojas
        salió la última vez). Devuelve None si no hay nada que generar (ya
        avisó al usuario). Quién y en qué orden las genera: `_TrabajoCompleto`.
        """
        try:
            import pypdf  # noqa: F401
        except ImportError:
            QMessageBox.warning(self, tr("Reporte Completo"),
                tr("Se necesita el paquete `pypdf`. Instálalo con:\n"
                   "  pip install pypdf"))
            return None

        from core import pdf_reports as _pr
        from core.database import get_db
        # Verificar que el proyecto existe
        conn = get_db()
        if not conn.execute("SELECT id FROM proyectos WHERE id=?",
                               (self.pid,)).fetchone():
            conn.close()
            return None
        conn.close()

        # Renderizadores parametrizables por offset+total (cada uno devuelve
        # una ruta a PDF). Los divisores son siempre 1 página y no muestran
        # número (decisión de diseño — son "tabs" entre secciones).
        def _r_sec_nucleo(code, num, cover, cover_title, offset, total):
            # Cada sección del núcleo es un PDF propio: su encabezado de
            # página muestra el nombre de la sección (no «Expediente
            # Técnico»), para distinguir las hojas en documentos gruesos.
            p = tempfile.NamedTemporaryFile(prefix=f'completo_{code}_',
                                              suffix='.pdf', delete=False)
            p.close()
            _pr.generar_pdf_seccion_archivo(code, num, self.pid, p.name,
                                              with_cover=cover,
                                              titulo_cover=cover_title,
                                              pie_offset=offset,
                                              pie_total=total,
                                              con_divisor=not sin_sep)
            return p.name

        def _r_divider(num, titulo, desc):
            # Divisores son páginas "tab" — no participan en la numeración
            # de pie, pero ocupan 1 página en el merge final.
            return self._render_section_divider_pdf(num, titulo, desc)

        def _r_gantt(offset, total):
            try:
                self._ensure_cron_helper()
            except Exception:
                return None
            gantt = getattr(self._cron_helper, '_gantt_w', None)
            if gantt is None:
                return None
            from core.database import get_db as _gdb
            cn = _gdb()
            cnt_part = cn.execute(
                "SELECT COUNT(*) FROM partidas_ppto WHERE proyecto_id=? AND es_titulo=0",
                (self.pid,)).fetchone()[0] or 0
            cn.close()
            if cnt_part == 0:
                return None
            from views.cronograma_view import GanttWidget as _GW
            day_w = getattr(gantt, 'DAY_W', _GW.DAY_W)
            papel = 'A4'
            if day_w >= 8 or cnt_part > 40:
                papel = 'A3'
            if day_w >= 16 or cnt_part > 100:
                papel = 'A2'
            if cnt_part > 200:
                papel = 'A1'
            tmp = tempfile.NamedTemporaryFile(prefix="reporte_gantt_",
                                                  suffix='.pdf', delete=False)
            tmp.close()
            try:
                gantt._render_pdf_completo(
                    tmp.name, 'fit', 'landscape', True, escala='auto',
                    hojas_x=0, papel=papel,
                    pie_offset=offset, pie_total=total,
                )
                return tmp.name
            except Exception:
                return None

        def _r_tabular(tipo, offset, total):
            from core import pdf_reports as _pr2
            from core.database import get_db as _gdb, calcular_totales
            from core.cronograma import get_cronograma_map
            cn = _gdb()
            row = cn.execute("SELECT * FROM proyectos WHERE id=?",
                                (self.pid,)).fetchone()
            if not row: cn.close(); return None
            proy = dict(row)
            items, _ = calcular_totales(self.pid)
            cron_map = get_cronograma_map(cn, self.pid)
            cn.close()
            plazo = int(proy.get('plazo') or 30)
            max_end = 0
            for cd in cron_map.values():
                end = (cd.get('inicio_dia') or 1) + (cd.get('duracion') or 0) - 1
                max_end = max(max_end, end)
            n_partidas = sum(1 for e in items if not e['partida'].get('es_titulo'))
            n_dias = max(max_end, plazo, 7)
            # Auto: mensual por default
            escala, period_days = 'mes', 30
            if n_dias <= 60:
                escala, period_days = 'semana', 7
            n_periods = max(1, (n_dias + period_days - 1) // period_days)
            if n_periods <= 10 and n_partidas <= 25: papel = 'A4'
            elif n_periods <= 20 and n_partidas <= 50: papel = 'A3'
            elif n_periods <= 36 and n_partidas <= 100: papel = 'A2'
            elif n_periods <= 60 and n_partidas <= 180: papel = 'A1'
            else: papel = 'A0'
            _pr2._BUILD_HTML_PAPER['paper'] = papel
            _pr2._BUILD_HTML_PAPER['orient'] = 'landscape'
            _pr2._BUILD_HTML_PAPER['escala'] = escala
            _pr2._BUILD_HTML_PAPER['periodos_por_pagina'] = -1
            _pr2._BUILD_HTML_PAPER['show_fechas'] = False
            prefix = ('reporte_valorizado_' if tipo == 'cronograma_valorizado'
                       else 'reporte_adquisiciones_')
            tmp = tempfile.NamedTemporaryFile(prefix=prefix, suffix='.pdf',
                                                  delete=False)
            tmp.close()
            _pr2.generar_pdf_archivo(tipo, self.pid, tmp.name,
                                       with_cover=False, paper=papel,
                                       orient='landscape',
                                       pie_offset=offset, pie_total=total)
            return tmp.name

        def _r_curva(offset, total):
            try:
                self._ensure_cron_helper()
            except Exception:
                return None
            curva = getattr(self._cron_helper, '_curva_w', None)
            if curva is None:
                return None
            self._aplicar_periodo_curva(curva)
            curva.cargar()
            data = getattr(curva, '_last_data', None)
            if not data or data.get('total_general', 0) <= 0:
                return None
            tmp = tempfile.NamedTemporaryFile(prefix="reporte_curva_s_",
                                                  suffix='.pdf', delete=False)
            tmp.close()
            curva._render_pdf(tmp.name, paper='A4', orient='portrait',
                                 pie_offset=offset, pie_total=total)
            return tmp.name

        # ── Secciones según las casillas marcadas ──
        # La numeración «SECCIÓN n» es secuencial SOLO sobre lo seleccionado,
        # igual que la numeración global de páginas.
        sel = self._secciones_completo_sel()
        if not sel:
            QMessageBox.information(self, tr("Reporte Completo"),
                tr("Marca al menos una sección en la fila «Secciones:»."))
            return None
        etiqueta_de = dict(_SECCIONES_COMPLETO)
        # Título de la carátula: todo seleccionado → «Expediente Técnico»;
        # subconjunto → lista de secciones (o genérico si no cabe).
        if len(sel) == len(_SECCIONES_COMPLETO):
            titulo_cover = 'Expediente Técnico — Reporte Completo'
        else:
            unido = ' · '.join(etiqueta_de[c] for c in sel)
            titulo_cover = (f'Reporte — {unido}' if len(unido) <= 52
                            else 'Reporte del Proyecto')
        cron_info = {
            'cron_gantt': ('Cronograma — Diagrama Gantt',
                'Tabla y barras Gantt con duración, inicio, fin y predecesoras.',
                _r_gantt),
            'cron_valorizado': ('Cronograma — Valorizado',
                'Distribución del costo por semana o mes a lo largo del plazo.',
                lambda o, t: _r_tabular('cronograma_valorizado', o, t)),
            'cron_adquisiciones': ('Cronograma — Adquisiciones',
                'Insumos a comprar por período, agrupados por categoría.',
                lambda o, t: _r_tabular('cronograma_adquisiciones', o, t)),
            'cron_curva': ('Cronograma — Curva S',
                'Avance acumulado del proyecto en porcentaje, gráfico y tabla.',
                _r_curva),
        }
        # La portada principal va en la PRIMERA sección de núcleo seleccionada.
        # `rapido` (Ctrl+P): sin carátula principal ni separadores.
        sin_sep = rapido or self._sin_separadores()
        primera_nucleo = next((c for c in sel if c in _SECCIONES_NUCLEO), None)
        piezas: list[dict] = []
        for num, code in enumerate(sel, start=1):
            if code in _SECCIONES_NUCLEO:
                cover = code == primera_nucleo and not rapido
                piezas.append(dict(
                    tipo='maquetado', num=num, nombre=etiqueta_de[code],
                    clave=f'{code}:{int(cover)}:{int(not sin_sep)}',
                    fn=lambda o, t, c=code, n=num, cv=cover: _r_sec_nucleo(
                        c, n, cv, titulo_cover, o, t)))
            else:
                titulo_c, desc_c, fn_c = cron_info[code]
                # La divisora de cronograma es una página aparte; con «Sin
                # separadores» se omite (el reporte de cronograma trae su
                # propio encabezado, así que sigue identificándose).
                if not sin_sep:
                    piezas.append(dict(
                        tipo='divisor', num=num, nombre=N_('preparando'),
                        clave=f'{code}:div',
                        fn=lambda n=num, tt=titulo_c, dd=desc_c: _r_divider(n, tt, dd)))
                # Valorizado y Adquisiciones son HTML (`generar_pdf_archivo`):
                # se cuentan maquetando, como el núcleo. El Gantt y la Curva
                # S se dibujan con QPainter: contarlos es dibujarlos.
                tipo_c = ('maquetado' if code in ('cron_valorizado',
                                                  'cron_adquisiciones')
                          else 'dibujado')
                piezas.append(dict(tipo=tipo_c, num=num,
                                   nombre=etiqueta_de[code], clave=code, fn=fn_c))
        return piezas

    def _hojas_recordadas(self) -> dict:
        """Hojas de cada pieza del Completo la última vez (solo una
        estimación para el «de N» mientras se genera; ver `_TrabajoCompleto`)."""
        try:
            crudo = QSettings('ingePresupuestos', 'reportes').value(
                f'completo_hojas_{self.pid}', '', type=str) or ''
            datos = json.loads(crudo) if crudo else {}
            return {str(k): int(v) for k, v in datos.items()}
        except Exception:                            # noqa: BLE001
            return {}

    def _recordar_hojas(self, trabajo: '_TrabajoCompleto'):
        try:
            QSettings('ingePresupuestos', 'reportes').setValue(
                f'completo_hojas_{self.pid}', json.dumps(trabajo.hojas_por_clave()))
        except Exception:                            # noqa: BLE001
            pass

    @cache_reportes.cacheado('completo', 'reporte_completo_')
    @_del_proyecto
    def _render_completo_merged_pdf(self, progress=None, rapido: bool = False) -> Optional[str]:
        """El Reporte Completo de una vez, en el hilo actual (Ctrl+P, la
        impresión, los packs): las piezas de `_plan_completo` unidas con
        pypdf y con «Página n de N» global. Lo hace `_TrabajoCompleto` sin
        vista previa provisional; la vista previa del Centro usa el mismo
        trabajo paso a paso (`_iniciar_completo_progresivo`) y sale el mismo
        PDF."""
        piezas = self._plan_completo(rapido=rapido)
        if not piezas:
            return None
        trabajo = _TrabajoCompleto(piezas, provisional=False,
                                   recordadas=self._hojas_recordadas())
        try:
            while not trabajo.terminado:
                if progress:
                    progress(trabajo.fraccion(),
                             tr("Generando reporte completo… ({nombre})").format(
                                 nombre=tr(trabajo.nombre_paso())))
                trabajo.paso()
        except BaseException:
            trabajo.cancelar()
            raise
        self._recordar_hojas(trabajo)
        return trabajo.resultado

    def _aplicar_periodo_curva(self, curva):
        """Aplica la selección del combo Período al CurvaSWidget oculto."""
        sel_per = (self._cmb_periodo.currentIndex()
                    if hasattr(self, '_cmb_periodo') else 0)
        if sel_per == 1:
            curva._period_days = 7
        elif sel_per == 2:
            curva._period_days = 30
        else:
            # Auto: mensual por default; para plazos ≤ 60 días cae a semanal.
            plazo = int(self._cron_helper._proy.get('plazo') or 0)
            curva._period_days = 7 if plazo <= 60 else 30

    # ── Packs (Office / LibreOffice) ──────────────────────────────────
    def _safe_name(self, s: str, n_palabras: int = 5) -> str:
        """Sanitiza un string para usar como nombre de archivo, recortando
        a las primeras `n_palabras` palabras (default 5 — regla de Marco
        para mantener nombres cortos)."""
        import re
        s = (s or 'proyecto').strip()
        palabras = re.split(r'\s+', s)
        s = ' '.join(palabras[:n_palabras])
        s = re.sub(r'[^\w\-_. ]', '_', s)
        s = re.sub(r'\s+', '_', s)
        return s or 'proyecto'

    def _proyecto_nombre(self) -> str:
        from core.database import get_db
        conn = get_db()
        row = conn.execute("SELECT nombre FROM proyectos WHERE id=?",
                              (self.pid,)).fetchone()
        conn.close()
        return (row['nombre'] if row else '') or f"proyecto_{self.pid}"

    def _pedir_carpeta(self, titulo: str) -> Optional[str]:
        d = QFileDialog.getExistingDirectory(self, titulo, self._dir_descargas())
        if not d:
            return None
        self._save_dir(os.path.join(d, "_"))
        return d

    @_del_proyecto
    def _guardar_pack_office(self):
        """Descarga todos los archivos editables Office (Word/Excel/MPP) en
        una carpeta. Reporta al final qué se generó y qué falló."""
        carpeta = self._pedir_carpeta(tr("Carpeta para Pack Office"))
        if not carpeta:
            return
        base = self._safe_name(self._proyecto_nombre())
        from core import word_reports
        from core.exporter import (
            exportar_presupuesto, exportar_acus,
            exportar_insumos, exportar_metrados,
            exportar_gastos_generales,
        )

        ok, fallos = [], []

        def _try(nombre, fn):
            try:
                fn()
                ok.append(nombre)
            except Exception as e:
                fallos.append(f"{nombre}: {e}")

        def _xlsx_from_exporter(suffix, exp_fn):
            path = os.path.join(carpeta, f"{suffix}_{base}.xlsx")
            buf = exp_fn(self.pid)
            with open(path, 'wb') as f:
                f.write(buf.getvalue())

        # Word
        _try("memoria_descriptiva.docx",
              lambda: word_reports.generar_word('memoria_descriptiva', self.pid,
                          os.path.join(carpeta, f"memoria_descriptiva_{base}.docx")))
        _try("resumen.docx",
              lambda: word_reports.generar_word('resumen', self.pid,
                          os.path.join(carpeta, f"resumen_{base}.docx")))
        _try("especificaciones.docx",
              lambda: word_reports.generar_word('especificaciones', self.pid,
                          os.path.join(carpeta, f"especificaciones_{base}.docx")))
        # Excel
        _try("presupuesto.xlsx",
              lambda: _xlsx_from_exporter('presupuesto', exportar_presupuesto))
        _try("desagregado_pie.xlsx",
              lambda: _xlsx_from_exporter('desagregado_pie', exportar_gastos_generales))
        _try("acus.xlsx",
              lambda: _xlsx_from_exporter('acus', exportar_acus))
        _try("insumos.xlsx",
              lambda: _xlsx_from_exporter('insumos', exportar_insumos))
        _try("metrados.xlsx",
              lambda: _xlsx_from_exporter('metrados', exportar_metrados))

        # Cronogramas (necesitan cron_helper cargado)
        try:
            self._ensure_cron_helper()
        except Exception as e:
            fallos.append(f"cronograma_view: {e}")
            self._mostrar_pack_resultado("Pack Office", carpeta, ok, fallos)
            return

        # Valorizado xlsx
        _try("cronograma_valorizado.xlsx",
              lambda: self._cron_helper._valorz_w._build_xlsx_valorizado(
                  os.path.join(carpeta, f"cronograma_valorizado_{base}.xlsx")))
        # Adquisiciones xlsx
        _try("cronograma_adquisiciones.xlsx",
              lambda: self._cron_helper._insumos_w._build_xlsx(
                  os.path.join(carpeta, f"cronograma_adquisiciones_{base}.xlsx")))
        # Curva S docx
        def _curva_docx():
            self._aplicar_periodo_curva(self._cron_helper._curva_w)
            self._cron_helper._curva_w.cargar()
            self._cron_helper._curva_w._build_docx(
                os.path.join(carpeta, f"curva_s_{base}.docx"))
        _try("curva_s.docx", _curva_docx)
        # Gantt → XML de Microsoft Project (MSPDI). No es .mpp binario (formato
        # propietario que solo MS Project o tooling pago pueden escribir); este
        # XML lo abre Project nativamente con Archivo → Abrir.
        def _gantt_mpp():
            self._mpp_a_path(self._cron_helper._gantt_w,
                              os.path.join(carpeta, f"gantt_msproject_{base}.xml"))
        _try("gantt_msproject.xml", _gantt_mpp)

        nota = (tr("El Gantt se exporta como XML de Microsoft Project (MSPDI), no como "
                   ".mpp binario. Ábrelo en MS Project con Archivo → Abrir; una vez "
                   "abierto, si quieres el binario, usa Guardar como → .mpp.")
                if any(o.startswith('gantt') for o in ok) else None)
        self._mostrar_pack_resultado("Pack Office", carpeta, ok, fallos, nota=nota)

    @_del_proyecto
    def _guardar_pack_libre(self):
        """Descarga todos los archivos editables LibreOffice (ODT/ODS).
        Convierte vía LibreOffice headless."""
        import subprocess
        from core.soffice import find_soffice, mensaje_instalacion
        soffice = find_soffice()
        if not soffice:
            QMessageBox.warning(self, "Pack LibreOffice",
                                  mensaje_instalacion())
            return
        carpeta = self._pedir_carpeta(tr("Carpeta para Pack LibreOffice"))
        if not carpeta:
            return
        base = self._safe_name(self._proyecto_nombre())
        from core import odt_reports
        ok, fallos = [], []

        def _try(nombre, fn):
            try:
                fn()
                ok.append(nombre)
            except Exception as e:
                fallos.append(f"{nombre}: {e}")

        def _xlsx_to_ods(suffix, xlsx_builder):
            """Genera xlsx temp, lo convierte a ods con soffice."""
            import tempfile
            target = os.path.join(carpeta, f"{suffix}_{base}.ods")
            fd, tmp_xlsx = tempfile.mkstemp(suffix='.xlsx', prefix='pack_')
            os.close(fd)
            try:
                xlsx_builder(tmp_xlsx)
                subprocess.run(
                    [soffice, '--headless', '--convert-to', 'ods',
                     '--outdir', carpeta, tmp_xlsx],
                    check=True, capture_output=True, timeout=60,
                )
                gen = os.path.join(carpeta,
                                      os.path.splitext(os.path.basename(tmp_xlsx))[0] + '.ods')
                if os.path.exists(gen):
                    os.replace(gen, target)
                if not os.path.exists(target):
                    raise RuntimeError("LibreOffice no generó el .ods")
            finally:
                try: os.unlink(tmp_xlsx)
                except Exception: pass

        # ODT — memoria, resumen y especificaciones
        _try("memoria_descriptiva.odt",
              lambda: odt_reports.generar_odt('memoria_descriptiva', self.pid,
                          os.path.join(carpeta, f"memoria_descriptiva_{base}.odt")))
        _try("resumen.odt",
              lambda: odt_reports.generar_odt('resumen', self.pid,
                          os.path.join(carpeta, f"resumen_{base}.odt")))
        _try("especificaciones.odt",
              lambda: odt_reports.generar_odt('especificaciones', self.pid,
                          os.path.join(carpeta, f"especificaciones_{base}.odt")))

        # ODS — vía xlsx + soffice convert
        from core.exporter import (
            exportar_presupuesto, exportar_acus,
            exportar_insumos, exportar_metrados,
            exportar_gastos_generales,
        )
        def _build_xlsx_via_exporter(exp_fn, dest):
            buf = exp_fn(self.pid)
            with open(dest, 'wb') as f:
                f.write(buf.getvalue())

        _try("presupuesto.ods",
              lambda: _xlsx_to_ods('presupuesto',
                  lambda p: _build_xlsx_via_exporter(exportar_presupuesto, p)))
        _try("desagregado_pie.ods",
              lambda: _xlsx_to_ods('desagregado_pie',
                  lambda p: _build_xlsx_via_exporter(exportar_gastos_generales, p)))
        _try("acus.ods",
              lambda: _xlsx_to_ods('acus',
                  lambda p: _build_xlsx_via_exporter(exportar_acus, p)))
        _try("insumos.ods",
              lambda: _xlsx_to_ods('insumos',
                  lambda p: _build_xlsx_via_exporter(exportar_insumos, p)))
        _try("metrados.ods",
              lambda: _xlsx_to_ods('metrados',
                  lambda p: _build_xlsx_via_exporter(exportar_metrados, p)))

        # Cronogramas
        try:
            self._ensure_cron_helper()
        except Exception as e:
            fallos.append(f"cronograma_view: {e}")
            self._mostrar_pack_resultado("Pack LibreOffice", carpeta, ok, fallos)
            return

        _try("cronograma_valorizado.ods",
              lambda: _xlsx_to_ods('cronograma_valorizado',
                  self._cron_helper._valorz_w._build_xlsx_valorizado))
        _try("cronograma_adquisiciones.ods",
              lambda: _xlsx_to_ods('cronograma_adquisiciones',
                  self._cron_helper._insumos_w._build_xlsx))

        # Curva S → docx → odt
        def _curva_odt():
            import tempfile
            self._aplicar_periodo_curva(self._cron_helper._curva_w)
            self._cron_helper._curva_w.cargar()
            target = os.path.join(carpeta, f"curva_s_{base}.odt")
            fd, tmp_docx = tempfile.mkstemp(suffix='.docx', prefix='curva_pack_')
            os.close(fd)
            try:
                self._cron_helper._curva_w._build_docx(tmp_docx)
                subprocess.run(
                    [soffice, '--headless', '--convert-to', 'odt',
                     '--outdir', carpeta, tmp_docx],
                    check=True, capture_output=True, timeout=60,
                )
                gen = os.path.join(carpeta,
                                      os.path.splitext(os.path.basename(tmp_docx))[0] + '.odt')
                if os.path.exists(gen):
                    os.replace(gen, target)
                if not os.path.exists(target):
                    raise RuntimeError("LibreOffice no generó el .odt")
            finally:
                try: os.unlink(tmp_docx)
                except Exception: pass
        _try("curva_s.odt", _curva_odt)

        self._mostrar_pack_resultado("Pack LibreOffice", carpeta, ok, fallos)

    def _mostrar_pack_resultado(self, titulo: str, carpeta: str,
                                   ok: list, fallos: list, nota: str = None):
        ok_txt = ('\n  • ' + '\n  • '.join(ok)) if ok else "\n  " + tr("(ninguno)")
        msg = tr(
            "Carpeta destino:\n{carpeta}\n\n"
            "Generados ({n}):{lista}"
        ).format(carpeta=carpeta, n=len(ok), lista=ok_txt)
        if fallos:
            fl_txt = '\n  • ' + '\n  • '.join(fallos[:8])
            if len(fallos) > 8:
                fl_txt += "\n  • … " + tr("{n} más").format(n=len(fallos) - 8)
            msg += "\n\n" + tr("Fallaron ({n}):{lista}").format(n=len(fallos), lista=fl_txt)
        if nota:
            msg += f"\n\nℹ {nota}"
        QMessageBox.information(self, titulo, msg)

    def _ensure_cron_helper(self):
        """Garantiza que existe el CronogramaView oculto con datos cargados
        en todos sus sub-widgets (Gantt, Valorizado, CurvaS, Insumos)."""
        from views.cronograma_view import CronogramaView
        from core.database import get_db
        from core import pdf_reports as _pr
        # Dentro de un Reporte Completo (dos pasadas, Gantt y Curva S) basta
        # cargarlo una vez: los datos no cambian mientras se genera.
        comp = _pr._COMPUESTO
        if (comp is not None and getattr(self, '_cron_helper', None)
                and comp.get('cron_cargado') is self._cron_helper):
            return
        if not getattr(self, '_cron_helper', None):
            conn = get_db()
            row = conn.execute("SELECT * FROM proyectos WHERE id=?",
                                  (self.pid,)).fetchone()
            conn.close()
            if not row:
                raise RuntimeError("Proyecto no encontrado.")
            self._cron_helper = CronogramaView(
                self.pid, dict(row), on_back=lambda: None, parent=None
            )
        self._cron_helper.cargar()
        # Cargar sub-widgets que usan QTableWidget — necesarios para Excel/ODS
        for w_attr in ('_valorz_w', '_insumos_w'):
            try:
                w = getattr(self._cron_helper, w_attr, None)
                if w is not None and hasattr(w, 'cargar'):
                    w.cargar()
            except Exception:
                pass
        if comp is not None:
            comp['cron_cargado'] = self._cron_helper

    def _mpp_a_path(self, gantt, path: str):
        """Helper: invoca la lógica del MPP del GanttWidget escribiendo al
        path indicado. Replica la parte de I/O sin abrir el QFileDialog."""
        # _exportar_mpp del GanttWidget se basa en preguntar al usuario el
        # path. Aquí monkey-patchamos QFileDialog.getSaveFileName para
        # devolver el path elegido y dejar que la función haga su trabajo.
        from PySide6.QtWidgets import QFileDialog as _QFD
        orig = _QFD.getSaveFileName
        def _fake(*args, **kwargs):
            return (path, '')
        _QFD.getSaveFileName = staticmethod(_fake)
        try:
            gantt._exportar_mpp()
        finally:
            _QFD.getSaveFileName = orig

    def _imprimir(self):
        if not self._tmp_pdf or not os.path.exists(self._tmp_pdf):
            QMessageBox.warning(self, tr("Reportes"), tr("Aún no hay un PDF generado."))
            return
        # El PDF ya está a la vista en el propio Centro: se va directo al
        # diálogo de impresión, con el papel y la orientación de la primera
        # página (Gantt apaisado). Antes abría el QPrintPreviewDialog de Qt,
        # cuyo icono de imprimir no se veía en Windows (David Ramos, 15 sep 2026).
        printer = QPrinter(QPrinter.HighResolution)
        from utils.impresion import ajustar_printer_al_pdf, pintar_pdf_en_printer
        ajustar_printer_al_pdf(printer, self._tmp_pdf)
        dlg = QPrintDialog(printer, self)
        dlg.setWindowTitle(tr("Imprimir"))
        if dlg.exec() != QPrintDialog.Accepted:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            pintar_pdf_en_printer(printer, self._tmp_pdf)
        except Exception as e:                      # noqa: BLE001
            QMessageBox.warning(self, tr("Error de impresión"), str(e))
        finally:
            QApplication.restoreOverrideCursor()

    # ─── Cleanup ─────────────────────────────────────────────────────────────

    def closeEvent(self, ev):
        self._cancelar_trabajo()
        try:
            if self._worker and self._worker.isRunning():
                self._worker.quit()
                self._worker.wait(500)
        except Exception:
            pass
        try:
            self._pdf_doc.close()
        except Exception:
            pass
        if self._tmp_pdf and os.path.exists(self._tmp_pdf):
            try:
                os.unlink(self._tmp_pdf)
            except OSError:
                pass
        self._borrar_parciales()
        super().closeEvent(ev)
