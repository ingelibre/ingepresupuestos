# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Textos que el usuario ve cortados o con otra fecha (caza visual, 30-11-2026).

- La columna Und. del ACU dejaba «%…» en lugar de «%MO»: el ensanche
  automático sumaba 12 px de margen y el estilo necesita 14.
- En la lista del Inicio, un portafolio largo salía cortado por ambos lados
  («nda y desarrollo url»): el delegado centraba el texto sin elidirlo.
- Las fechas del Inicio y de Usuarios eran las de UTC: en Perú, lo guardado
  después de las 19:00 aparecía con la fecha de mañana.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sys
import tempfile
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QMainWindow             # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                           # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _DB = tempfile.mkstemp(suffix='_textos.db')
os.close(_fd)
shutil.copy(SEED, _DB)
d.DB_PATH = _DB
d.init_db()
_VIVAS = []


def _admin():
    from models.usuario import Usuario
    return Usuario(id=1, nombre="t", rol="admin")


# ── Und. del ACU ─────────────────────────────────────────────────────────────

def _cabe_en_celda(tbl, fila, col):
    """¿El texto de la celda se dibuja entero? Mismo cálculo que el estilo:
    rectángulo de texto del ítem menos el margen de texto a cada lado."""
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem
    idx = tbl.model().index(fila, col)
    opt = QStyleOptionViewItem()
    opt.initFrom(tbl)
    opt.font = tbl.font()           # como initViewItemOption: la de la vista
    tbl.itemDelegateForIndex(idx).initStyleOption(opt, idx)
    opt.rect = tbl.visualRect(idx)
    st = tbl.style()
    rect = st.subElementRect(QStyle.SE_ItemViewItemText, opt, tbl)
    margen = st.pixelMetric(QStyle.PM_FocusFrameHMargin, None, tbl) + 1
    # Con fracción, como mide Qt al decidir si elide (27,4 px no caben en 27).
    from PySide6.QtGui import QFontMetricsF
    return QFontMetricsF(opt.font).horizontalAdvance(opt.text) <= rect.width() - 2 * margen


def test_la_unidad_pct_mo_del_acu_no_sale_con_puntos_suspensivos():
    from views.proyecto_view import ProyectoView
    c = d.get_db()
    part = c.execute(
        "SELECT ai.partida_id FROM acu_items ai JOIN recursos r ON r.id=ai.recurso_id"
        " JOIN partidas p ON p.id=ai.partida_id"
        " WHERE r.unidad='%MO' AND p.proyecto_id=397 LIMIT 1").fetchone()[0]
    c.close()
    win = QMainWindow()
    v = ProyectoView(397, _admin())
    win.setCentralWidget(v)
    win.resize(1366, 768)
    win.show()
    _VIVAS.append(win)
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _app.processEvents()       # la carga inicial deja elegido un título: ACU vacío
    v.cargar_acu(part)
    _app.processEvents()
    t = v.tbl_acu
    filas = [f for f in range(t.rowCount())
             if t.item(f, 2) and t.item(f, 2).text() == '%MO']
    assert filas, "la partida debía tener herramientas en %MO"
    # La fuente de la tabla depende del equipo (el QSS pone 11 px y la familia
    # cae en la del sistema): se prueba con varias, cada una desde los 40 px
    # de fábrica. Con Ubuntu Sans «%MO» mide 27,4 px: sin redondear hacia
    # arriba quedaba en 41 px y Qt la elidía igual.
    from PySide6.QtGui import QFont, QFontDatabase
    for ttf in ('Inter.ttf', 'RobotoCondensed-Regular.ttf'):
        QFontDatabase.addApplicationFont(os.path.join(
            os.path.dirname(__file__), '..', 'resources', 'fonts', ttf))
    familias = [f for f in ('Inter', 'Roboto Condensed', 'Ubuntu Sans', 'DejaVu Sans',
                            'Segoe UI', 'Arial') if f in QFontDatabase.families()]
    assert familias
    original = QFont(t.font())
    for fam in familias:
        fuente = QFont(fam)
        fuente.setPixelSize(11)
        t.setFont(fuente)
        t.setColumnWidth(2, 40)
        v._ajustar_columnas_acu()
        for f in filas:
            assert _cabe_en_celda(t, f, 2), f"{fam}: Und. mide {t.columnWidth(2)} px"
    t.setFont(original)


# ── Lista del Inicio ─────────────────────────────────────────────────────────

class _Pintor:
    """Lo mínimo de QPainter que usa el delegado; guarda lo que se escribe."""

    def __init__(self, fm):
        self._fm = fm
        self.textos = []

    def fontMetrics(self):
        return self._fm

    def drawText(self, *args):
        self.textos.append(args[-1])

    def __getattr__(self, nombre):
        return lambda *a, **k: None


def test_un_portafolio_largo_se_elide_en_la_lista_del_inicio():
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QStyleOptionViewItem, QTableWidget, QTableWidgetItem
    from views.dashboard_view import _RowColorDelegate
    tbl = QTableWidget(1, 6)
    _VIVAS.append(tbl)
    nombre = "Vivienda y desarrollo urbano"
    it = QTableWidgetItem(nombre)
    from PySide6.QtCore import Qt
    it.setTextAlignment(Qt.AlignCenter | Qt.AlignVCenter)
    tbl.setItem(0, 5, it)
    opt = QStyleOptionViewItem()
    opt.rect = QRect(0, 0, 110, 38)               # el ancho de la columna Portafolio
    opt.fontMetrics = tbl.fontMetrics()
    pintor = _Pintor(tbl.fontMetrics())
    _RowColorDelegate(tbl).paint(pintor, opt, tbl.model().index(0, 5))
    assert pintor.textos, "no se dibujó el texto"
    dibujado = pintor.textos[-1]
    assert dibujado != nombre and dibujado.endswith('…')
    assert tbl.fontMetrics().horizontalAdvance(dibujado) <= 110 - 16


# ── Fechas en hora local ─────────────────────────────────────────────────────

@pytest.fixture
def en_lima():
    if not hasattr(time, 'tzset'):
        pytest.skip("sin tzset (Windows)")
    antes = os.environ.get('TZ')
    os.environ['TZ'] = 'America/Lima'
    time.tzset()
    yield
    if antes is None:
        os.environ.pop('TZ', None)
    else:
        os.environ['TZ'] = antes
    time.tzset()


def test_fecha_local_convierte_la_marca_utc_de_sqlite(en_lima):
    from utils.formatting import fecha_local
    assert fecha_local('2026-12-01 04:11:47') == '2026-11-30'
    assert fecha_local('2026-12-01 12:00:00') == '2026-12-01'
    assert fecha_local('2026-12-01') == '2026-12-01'      # sin hora: tal cual
    assert fecha_local('') == ''
    assert fecha_local(None) == ''


def test_la_lista_del_inicio_muestra_la_fecha_local(en_lima):
    from views.dashboard_view import DashboardView
    c = d.get_db()
    c.execute("UPDATE proyectos SET modificado_en='2026-12-01 03:00:00'")
    c.commit()
    c.close()
    win = QMainWindow()
    dv = DashboardView(_admin())
    win.setCentralWidget(dv)
    _VIVAS.extend([win, dv])
    dv.cargar_proyectos()
    dv._cambiar_modo('lista')
    _app.processEvents()
    tbl = dv._list_view.tbl if hasattr(dv, '_list_view') else None
    if tbl is None:
        from views.dashboard_view import _ListView
        tbl = dv.findChild(_ListView).tbl
    fechas = {tbl.item(r, 9).text() for r in range(tbl.rowCount())}
    assert fechas == {'2026-11-30'}


# ── Gantt ────────────────────────────────────────────────────────────────────

def test_las_fechas_en_negrita_del_gantt_caben_enteras():
    """El resumen del proyecto, el hito y los títulos llevan la fecha en
    negrita con la fuente de la app: en 80 px salía «30/11/20…»."""
    from views.cronograma_view import CronogramaView
    c = d.get_db()
    proy = dict(c.execute("SELECT * FROM proyectos WHERE id=397").fetchone())
    c.close()
    win = QMainWindow()
    v = CronogramaView(397, proy, lambda: None)
    win.setCentralWidget(v)
    win.resize(1366, 768)
    win.show()
    _VIVAS.append(win)
    v.cargar()
    g = v._gantt_w
    g.cargar()
    _app.processEvents()
    t = g.tbl
    negritas = [(f, col) for f in range(t.rowCount()) for col in (5, 6)
                if t.item(f, col) and t.item(f, col).text() and t.item(f, col).font().bold()]
    assert len(negritas) >= 4
    for f, col in negritas:
        assert _cabe_en_celda(t, f, col), (t.item(f, col).text(), t.columnWidth(col))


# ── Editar proyecto ──────────────────────────────────────────────────────────

def test_editar_proyecto_muestra_el_principio_de_cada_campo():
    """setText deja el cursor al final: el Cliente, angosto, mostraba
    «d Distrital de Ñaña» en vez de «Municipalidad Distrital de Ñaña»."""
    from views.nuevo_proyecto_view import NuevoProyectoView
    c = d.get_db()
    c.execute("UPDATE proyectos SET cliente=?, administrador=?, grupo_analisis=?"
              " WHERE id=397", ("Municipalidad Distrital de Ñaña y anexos",
                                "Gestiones Ibéricas Construcción y Administración SL",
                                "Grupo de análisis de prueba con nombre largo"))
    c.commit()
    c.close()
    e = NuevoProyectoView(_admin(), proyecto_id=397)
    e.resize(1366, 728)
    e.show()
    _VIVAS.append(e)
    _app.processEvents()
    for inp in (e.inp_cliente, e.inp_admin, e.inp_ubic, e.inp_sub, e.inp_grupo):
        assert inp.cursorPosition() == 0, (inp.text(), inp.cursorPosition())
