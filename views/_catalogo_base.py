# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Base común de las dos vistas-catálogo: Insumos y Biblioteca de CU.

``views/recursos_view.py`` y ``views/biblioteca_view.py`` son la misma
pantalla —tabla con filtros, KPIs, menú contextual y CRUD— sobre dos tablas
distintas de la BD. Nacieron por copia, y cinco de sus métodos eran idénticos
carácter por carácter: un arreglo en una no llegaba a la otra.

Acá vive lo que de verdad es el mismo concepto. Lo específico de cada catálogo
(las columnas, el SQL, los diálogos de import/export) se queda en su vista.

**Contrato** — la vista concreta debe aportar:

* ``self.tbl``      — el ``QTableWidget``; la columna 0 lleva el id en
  ``Qt.UserRole`` (lo lee `_rid_at`).
* ``_editar_id(id)`` · ``_duplicar_id(id)`` · ``_eliminar_id(id)`` ·
  ``_eliminar_ids([id])`` — las acciones que dispara el menú contextual.
* Opcionales: ``_donde_se_usa_id(id)`` y ``_reemplazar_id(id)`` (#70) — si
  la vista los define, el menú ofrece «¿Dónde se usa?» y «Reemplazar por…».

El borrado va por dos caminos a propósito: `_eliminar_id` para una fila y
`_eliminar_ids` para varias, porque cada catálogo valida distinto (los
insumos en uso por un ACU no se pueden borrar; los CU sí, con CASCADE).
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QWidget, QFrame, QMenu, QPushButton,
                               QStyledItemDelegate)

from utils.i18n import tr
from utils.icons import icon
from utils.theme import SLATE_700, SILVER_300, BTN_PRIMARY_SS



# Botón secundario sobre la barra oscura: el mismo que usan «← Inicio» en
# Nuevo proyecto y «← Presupuesto» en el Cronograma.
BTN_ON_DARK_SS = (
    "QPushButton { background:rgba(255,255,255,0.12); color:white;"
    " border:1px solid rgba(255,255,255,0.25); border-radius:6px;"
    " font-size:11px; font-weight:600; padding:4px 12px; }"
    "QPushButton:hover { background:rgba(255,255,255,0.22); }"
    "QPushButton:disabled { color:rgba(255,255,255,0.4);"
    " border-color:rgba(255,255,255,0.12); }"
    "QPushButton::menu-indicator { width:0; }"
)


def armar_marco_catalogo(vista, icono: str, titulo: str, subtitulo: str = ""):
    """El marco común de un catálogo: barra oscura arriba, contenido, y una
    franja informativa abajo. Devuelve ``(layout_contenido, top, pie)``.

    * ``top`` — la barra oscura de 44 px de Configuración, Nuevo proyecto y
      Cronograma: icono, título, un rótulo secundario (`vista.lbl_subt`) y
      el stretch; la vista agrega ahí sus botones de acción con
      `_mk_btn(…, on_dark=True)`.
    * ``pie`` — la franja de 36 px pegada al borde inferior de la ventana,
      como el pie de la pestaña Insumos del proyecto; la vista agrega ahí
      sus KPI con `crear_kpi_pie` y cierra con `pie.addStretch(1)`.

    Historia (8 sep 2026): los KPI eran una fila de tarjetas grandes entre el
    título y los filtros. Marco: «toda esa fila es informativa, debe estar
    abajo». La tabla gana esa altura.
    """
    from PySide6.QtWidgets import QVBoxLayout, QHBoxLayout, QLabel, QWidget
    outer = QVBoxLayout(vista)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)

    bar = QFrame()
    bar.setObjectName("topbarCatalogo")
    bar.setAttribute(Qt.WA_StyledBackground, True)
    bar.setFixedHeight(44)
    bar.setStyleSheet(
        f"QFrame#topbarCatalogo {{ background:{SLATE_700}; border:none; }}")
    top = QHBoxLayout(bar)
    top.setContentsMargins(16, 0, 16, 0)
    top.setSpacing(10)
    ico = QLabel()
    ico.setPixmap(icon(icono).pixmap(20, 20))
    ico.setFixedSize(20, 20)
    ico.setStyleSheet("background:transparent; border:none;")
    top.addWidget(ico)
    lbl = QLabel(titulo)
    lbl.setStyleSheet(
        "color:white; font-size:13px; font-weight:700; letter-spacing:0.5px;"
        " background:transparent; border:none;")
    top.addWidget(lbl)
    vista.lbl_subt = QLabel(subtitulo)
    vista.lbl_subt.setStyleSheet(
        "color:rgba(255,255,255,0.6); font-size:11px; padding-left:6px;"
        " background:transparent; border:none;")
    top.addWidget(vista.lbl_subt)
    top.addStretch(1)
    outer.addWidget(bar)

    contenido = QWidget()
    layout = QVBoxLayout(contenido)
    layout.setContentsMargins(20, 14, 20, 12)
    layout.setSpacing(12)
    outer.addWidget(contenido, 1)

    pie_frame = QFrame()
    pie_frame.setObjectName("pieCatalogo")
    pie_frame.setAttribute(Qt.WA_StyledBackground, True)
    pie_frame.setFixedHeight(36)
    pie_frame.setStyleSheet(
        f"QFrame#pieCatalogo {{ background:#EEF1F5;"
        f" border-top:2px solid {SILVER_300}; }}")
    pie = QHBoxLayout(pie_frame)
    pie.setContentsMargins(6, 0, 12, 0)
    pie.setSpacing(0)
    outer.addWidget(pie_frame)
    return layout, top, pie


def crear_kpi_pie(etiqueta: str, valor: str, color: str) -> QWidget:
    """Un KPI de la franja inferior: «Etiqueta: valor», con separador a la
    izquierda. Expone ``lbl_etiqueta`` y ``lbl_valor`` igual que
    `theme.crear_kpi_card`, así las vistas refrescan el número sin cambiar
    una línea. Es la misma forma que los subtotales MO/MAT/EQ del pie de la
    pestaña Insumos del proyecto."""
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget
    w = QWidget()
    w.setStyleSheet("background:transparent;")
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(0)
    sep = QFrame()
    sep.setFrameShape(QFrame.VLine)
    sep.setStyleSheet(f"border:none; border-left:1px solid {SILVER_300}; margin:6px 8px;")
    sep.setFixedWidth(17)
    h.addWidget(sep)
    w.lbl_etiqueta = QLabel(f"{etiqueta}:")
    w.lbl_etiqueta.setStyleSheet(
        f"color:{color}; font-size:10px; font-weight:700; border:none;"
        " background:transparent; padding:0 4px 0 2px;")
    h.addWidget(w.lbl_etiqueta)
    w.lbl_valor = QLabel(valor)
    w.lbl_valor.setStyleSheet(
        f"color:{SLATE_700}; font-size:11px; font-weight:700; border:none;"
        " background:transparent; padding:0 4px 0 0;")
    h.addWidget(w.lbl_valor)
    return w


class EditorPlenoDelegate(QStyledItemDelegate):
    """Hace que el editor de celda ocupe la celda ENTERA.

    `QTableWidget::item { padding: 4px 6px }` no solo separa el texto al
    pintar: recorta también el rectángulo que recibe el EDITOR. Medido en la
    matriz de índices, una celda de 57×27 px daba un editor de 45×19, y un
    valor como «1234.56» —47 px de ancho— no cabía: el texto se entrecortaba
    mientras se escribía y solo se veía entero al confirmar.

    Vive acá porque le pasa a cualquier tabla editable con relleno de celda,
    no a una sola.
    """

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)


class CatalogoTablaMixin:
    """Widgets y acciones compartidos por las dos vistas-catálogo."""

    # ── construcción de widgets ─────────────────────────────────────────────
    def _mk_btn(self, text: str, primary: bool = False,
                icon_name: str | None = None, on_dark: bool = False) -> QPushButton:
        """Botón de la barra de acciones del catálogo.

        Sin ``primary`` ni ``on_dark`` se deja sin stylesheet: hereda el QSS
        global de `main.py`, que es lo que da el aspecto de botón secundario.
        ``on_dark`` es el secundario para la barra oscura del título.
        """
        b = QPushButton(text)
        b.setCursor(Qt.PointingHandCursor)
        b.setMinimumHeight(32 if not on_dark else 30)
        if icon_name:
            b.setIcon(icon(icon_name))
            b.setIconSize(QSize(18, 18))
        if primary:
            b.setStyleSheet(BTN_PRIMARY_SS)
        elif on_dark:
            b.setStyleSheet(BTN_ON_DARK_SS)
        return b

    def _armar_marco_catalogo(self, icono: str, titulo: str, subtitulo: str = ""):
        """Ver `armar_marco_catalogo`."""
        return armar_marco_catalogo(self, icono, titulo, subtitulo)

    def _mk_kpi(self, etiqueta: str, valor: str, color: str) -> QWidget:
        """KPI de la franja inferior (antes, tarjeta de la fila superior)."""
        return crear_kpi_pie(etiqueta, valor, color)

    # ── lectura de la tabla ─────────────────────────────────────────────────
    def _rid_at(self, row: int) -> int | None:
        """Id de BD de la fila, o None si la fila no existe o está vacía."""
        if row < 0 or row >= self.tbl.rowCount():
            return None
        it = self.tbl.item(row, 0)
        v = it.data(Qt.UserRole) if it else None
        return int(v) if v is not None else None

    def _ids_seleccionados(self) -> list[int]:
        """Ids de las filas seleccionadas, sin repetir y en orden de tabla."""
        filas = sorted({i.row() for i in self.tbl.selectedIndexes()})
        return [i for i in (self._rid_at(r) for r in filas) if i is not None]

    # ── acciones ────────────────────────────────────────────────────────────
    def _eliminar_seleccion(self):
        """Atajo Supr: borra lo seleccionado. Sin selección no hace nada."""
        ids = self._ids_seleccionados()
        if ids:
            self._eliminar_ids(ids)

    def _menu_contextual(self, pos):
        """Editar · Duplicar · Eliminar sobre la fila bajo el cursor.

        «Eliminar» pasa a plural cuando hay varias filas seleccionadas;
        editar y duplicar siempre actúan sobre la fila del clic.
        """
        idx = self.tbl.indexAt(pos)
        if not idx.isValid():
            return
        rid = self._rid_at(idx.row())
        if rid is None:
            return
        ids_sel = self._ids_seleccionados()

        m = QMenu(self)
        a_edit = QAction(icon("editar"), tr("Editar"), self)
        a_edit.triggered.connect(lambda: self._editar_id(rid))
        m.addAction(a_edit)
        a_dup = QAction(icon("duplicar"), tr("Duplicar"), self)
        a_dup.triggered.connect(lambda: self._duplicar_id(rid))
        m.addAction(a_dup)
        # «¿Dónde se usa?» y «Reemplazar por…» (#70), si el catálogo los tiene.
        if hasattr(self, '_donde_se_usa_id'):
            a_donde = QAction(icon("buscar"), tr("¿Dónde se usa?"), self)
            a_donde.triggered.connect(lambda: self._donde_se_usa_id(rid))
            m.addAction(a_donde)
        if hasattr(self, '_reemplazar_id'):
            a_reemp = QAction(tr("Reemplazar por…"), self)
            a_reemp.triggered.connect(lambda: self._reemplazar_id(rid))
            m.addAction(a_reemp)
        m.addSeparator()
        if len(ids_sel) > 1:
            a_del = QAction(icon("eliminar"),
                            tr("Eliminar {n} seleccionados").format(n=len(ids_sel)), self)
            a_del.triggered.connect(lambda: self._eliminar_ids(ids_sel))
        else:
            a_del = QAction(icon("eliminar"), tr("Eliminar"), self)
            a_del.triggered.connect(lambda: self._eliminar_id(rid))
        m.addAction(a_del)
        m.exec(self.tbl.viewport().mapToGlobal(pos))


class UnidadSuperindiceMixin:
    """Auto-superíndice del campo Unidad de los diálogos de alta/edición.

    Escribir ``m2`` deja ``m²``. Vive acá porque los dos formularios —el de
    insumo y el de CU— tienen el mismo campo ``inp_unidad`` y llevaban el
    mismo método copiado.
    """

    def _auto_superindice_unidad(self, txt: str):
        from utils.formatting import superindice_unidad
        nuevo = superindice_unidad(txt)
        if nuevo is None:
            return
        self.inp_unidad.blockSignals(True)
        self.inp_unidad.setText(nuevo)
        self.inp_unidad.blockSignals(False)


def poner_completador_proveedores(inp) -> None:
    """Autocompleta un campo «Proveedor» con los ya escritos en el catálogo
    (issue #60): sin él, «Ferretería Sol» y «Ferreteria Sol» acaban en dos
    grupos de compra distintos. Lo usan el formulario del Catálogo y el
    «Editar insumo» de la pestaña Insumos del proyecto."""
    from PySide6.QtWidgets import QCompleter
    from core.database import get_db, proveedores_existentes
    conn = get_db()
    try:
        lista = proveedores_existentes(conn)
    finally:
        conn.close()
    if not lista:
        return
    comp = QCompleter(lista, inp)
    comp.setCaseSensitivity(Qt.CaseInsensitive)
    comp.setFilterMode(Qt.MatchContains)
    inp.setCompleter(comp)
