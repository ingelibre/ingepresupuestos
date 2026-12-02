# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Detalles de diseño en pantalla que encontró la ronda visual (1-12-2026).

- Al 200 % (≈960 px lógicos) la barra de menú del proyecto cortaba
  «Fórmula Polinómica» y lo de su derecha no se alcanzaba.
- Diálogos de tamaño fijo más grandes que una pantalla lógica pequeña.
- Textos que se cortaban sin «…»: tarjetas del Centro de Reportes, pestaña
  del proyecto, filas de la biblioteca de ACU.
- Cabeceras de las columnas numéricas del árbol alineadas a la izquierda
  mientras los valores van a la derecha.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRect, Qt                                # noqa: E402
from PySide6.QtGui import QScreen                                   # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow     # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                           # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _DB = tempfile.mkstemp(suffix='_pantalla_chica.db')
os.close(_fd)
shutil.copy(SEED, _DB)
d.DB_PATH = _DB
d.init_db()
_VIVAS = []
PID = 397


def _admin():
    from models.usuario import Usuario
    return Usuario(id=1, nombre="t", rol="admin")


def _pump(n=5):
    for _ in range(n):
        _app.processEvents()


@pytest.fixture
def idioma():
    from utils import i18n
    previo = i18n.idioma_actual()

    def poner(codigo):
        i18n.set_idioma(codigo)
    yield poner
    i18n.set_idioma(previo)


@pytest.fixture
def pantalla(monkeypatch):
    """Simula una pantalla lógica de ancho × alto disponibles (1920×1080
    al 200 % ≈ 960×1040−barra de tareas)."""
    def poner(ancho, alto):
        monkeypatch.setattr(QScreen, 'availableGeometry',
                            lambda self: QRect(0, 0, ancho, alto))
    return poner


def _vista(ancho=1366, alto=728):
    from views.proyecto_view import ProyectoView
    win = QMainWindow()
    v = ProyectoView(PID, _admin())
    win.setCentralWidget(v)
    win.resize(ancho, alto)
    win.show()
    _pump(10)
    _VIVAS.append(win)
    return v


# ── 1. Barra de menú con desborde ────────────────────────────────────────────

@pytest.mark.parametrize('codigo', ['es', 'en', 'pt_BR'])
def test_a_960_px_todo_el_menu_del_proyecto_es_alcanzable(idioma, codigo):
    idioma(codigo)
    v = _vista(960, 500)
    barra = v._barra_menu
    from PySide6.QtWidgets import QPushButton
    botones = [b for b in barra.findChildren(QPushButton) if b is not barra._mas]
    assert len(botones) >= 12
    ocultos = barra.botones_ocultos()
    if codigo != 'en':   # en inglés los rótulos son cortos y caben
        assert ocultos, "a 960 px algo tiene que ir al «»»"
    assert barra._mas.isVisible() == bool(ocultos)
    for b in botones:
        if b in ocultos:
            assert b.isHidden()
        else:
            # Visible ENTERO: ni cortado ni tapado por el «»».
            assert b.isVisible()
            assert b.width() >= b.sizeHint().width(), b.text()
            limite = (barra._mas.geometry().left() if ocultos
                      else barra.width())
            assert b.geometry().right() < limite, b.text()
    # El menú del «»» trae cada botón escondido, con su submenú si lo tiene.
    menu = barra._menu_desborde()
    textos = [a.text() for a in menu.actions()]
    assert len(textos) == len(ocultos)
    for b in ocultos:
        assert b.text().replace(' ▾', '').strip() in textos
        if b.menu() is not None:
            act = next(a for a in menu.actions() if a.menu() is b.menu())
            assert act is not None


def test_a_1366_px_el_menu_cabe_entero_sin_desborde(idioma):
    idioma('es')
    v = _vista(1366, 728)
    assert v._barra_menu.botones_ocultos() == []
    assert not v._barra_menu._mas.isVisible()


# ── 2. Diálogos acotados a la pantalla ───────────────────────────────────────

def _cabe(dlg, ancho, alto):
    assert dlg.width() <= ancho and dlg.height() <= alto, (dlg.width(), dlg.height())
    assert dlg.minimumWidth() <= ancho and dlg.minimumHeight() <= alto


def test_acotar_a_pantalla_respeta_el_tamano_si_cabe(pantalla):
    from PySide6.QtWidgets import QDialog
    from utils.pantalla import acotar_a_pantalla
    pantalla(1366, 728)
    dlg = QDialog()
    dlg.setMinimumSize(900, 540)
    acotar_a_pantalla(dlg, 1060, 620)
    assert (dlg.width(), dlg.height()) == (1060, 620)
    assert (dlg.minimumWidth(), dlg.minimumHeight()) == (900, 540)


def test_el_dialogo_fsr_cabe_en_una_pantalla_al_200(pantalla):
    from views.cuadrillas_tab import ParametrosFSRDialog
    pantalla(960, 500)
    dlg = ParametrosFSRDialog(PID)
    _VIVAS.append(dlg)
    _cabe(dlg, 960, 500)


def _asignar():
    from views.agregar_partida_dialog import AsignarAcuDialog
    c = d.get_db()
    ids = [r[0] for r in c.execute(
        "SELECT id FROM partidas WHERE proyecto_id=? AND es_titulo=0 LIMIT 2", (PID,))]
    c.close()
    dlg = AsignarAcuDialog(PID, ids)
    _VIVAS.append(dlg)
    return dlg


def test_asignar_acu_cabe_en_una_pantalla_al_200(pantalla):
    pantalla(960, 500)
    _cabe(_asignar(), 960, 500)


def test_asignar_acu_sin_barra_horizontal_a_1366(pantalla):
    pantalla(1366, 728)
    dlg = _asignar()
    dlg.show()
    _pump(10)
    assert dlg._cu_rows, "la biblioteca del seed trae ACU"
    sb = dlg._scroll_bib.horizontalScrollBar()
    assert sb.maximum() == 0
    # La descripción larga se elide con «…» y entera en el tooltip.
    largas = [f for f in dlg._cu_rows if f.lbl_desc.recortado()]
    assert largas, "alguna descripción del seed no cabe en la lista"
    lbl = largas[0].lbl_desc
    assert lbl.texto_visible().endswith('…')
    assert lbl.toolTip() == lbl.text()


# ── 3. Tarjetas del Centro de Reportes ───────────────────────────────────────

def test_las_tarjetas_de_reportes_eliden_titulo_y_descripcion():
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    from views.reportes_view import _ReportCard
    titulo = "Desagregado del Pie de Presupuesto"
    desc = ("Desglose del pie por rubro (GG, Supervisión, Expediente, "
            "Liquidación) con su detalle y sustento de cada monto")
    panel = QWidget()
    vl = QVBoxLayout(panel)
    card = _ReportCard('gastos_generales', titulo, desc, 'rep-presupuesto')
    vl.addWidget(card)
    vl.addStretch()
    panel.resize(266, 300)
    panel.show()
    _pump(10)
    _VIVAS.append(panel)
    t, dsc = card._lbl_t, card._lbl_d
    assert t.recortado() and t.texto_visible().endswith('…')
    assert t.fontMetrics().horizontalAdvance(t.texto_visible()) <= t.width()
    # Dentro de la tarjeta, no por fuera de su borde.
    assert t.geometry().right() < card.width()
    lineas = dsc.texto_visible().split('\n')
    assert len(lineas) == 2 and lineas[-1].endswith('…')
    for ln in lineas:
        assert dsc.fontMetrics().horizontalAdvance(ln) <= dsc.width()
    # La tarjeta tiene alto para los dos renglones y el texto entero va al tooltip.
    assert dsc.geometry().bottom() <= card.height()
    assert dsc.height() >= dsc.fontMetrics().lineSpacing() + dsc.fontMetrics().height()
    from utils.tooltip import _TooltipFilter
    tip = card.findChild(_TooltipFilter)._text
    assert titulo in tip and desc in tip


def test_una_descripcion_corta_no_lleva_puntos_suspensivos():
    from widgets.label_elidido import LabelElidido
    lbl = LabelElidido("Recursos consolidados.", lineas=2)
    lbl.resize(300, 40)
    _pump()
    assert not lbl.recortado()
    assert lbl.texto_visible() == "Recursos consolidados."
    assert lbl.toolTip() == ''


# ── 4. Pestaña del proyecto ──────────────────────────────────────────────────

def test_el_nombre_largo_en_la_pestana_del_proyecto_termina_en_puntos():
    from views.proyecto_view import _LabelElidido
    largo = ("Ampliación del Centro de Salud Ñaña — módulo de emergencias y "
             "consultorios externos")
    c = d.get_db()
    previo = c.execute("SELECT nombre FROM proyectos WHERE id=?", (PID,)).fetchone()[0]
    c.execute("UPDATE proyectos SET nombre=? WHERE id=?", (largo, PID))
    c.commit()
    try:
        v = _vista(1366, 728)
    finally:
        c.execute("UPDATE proyectos SET nombre=? WHERE id=?", (previo, PID))
        c.commit()
        c.close()
    lbls = [w for w in v._tabs_proy_frame.findChildren(_LabelElidido)
            if w.text() == largo]
    assert lbls
    lbl = lbls[0]
    visible = super(_LabelElidido, lbl).text()
    assert visible.endswith('…') and len(visible) < len(largo)
    assert lbl.fontMetrics().horizontalAdvance(visible) <= lbl.width()
    assert lbl.toolTip() == largo


# ── 5. Árbol del presupuesto ─────────────────────────────────────────────────

def test_las_cabeceras_numericas_del_arbol_van_a_la_derecha():
    v = _vista()
    hi = v.tree.headerItem()
    for c in (3, 4, 5):     # Cantidad, P.U., Parcial
        al = Qt.Alignment(hi.textAlignment(c))
        assert al & Qt.AlignRight, hi.text(c)
    for c in (0, 1):        # Ítem y Descripción siguen a la izquierda
        assert not (Qt.Alignment(hi.textAlignment(c)) & Qt.AlignRight)


def test_la_sangria_de_la_fila_seleccionada_lleva_el_color_de_seleccion():
    """Con el QSS de la app, la sangría de Descripción de la fila
    seleccionada quedaba blanca con dos esquinas azules."""
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QTreeWidgetItemIterator
    from core.config import BASE_DIR
    from views.proyecto_view import _SEL_ARBOL
    qss = (BASE_DIR / "resources" / "styles" / "main.qss").read_text(encoding="utf-8")
    _app.setStyleSheet(qss)
    try:
        v = _vista()
        t = v.tree
        it = QTreeWidgetItemIterator(t)
        while it.value() and (it.value().data(0, Qt.UserRole + 1)
                              or it.value().parent() is None):
            it += 1
        item = it.value()
        assert item is not None
        t.setFocus()
        t.setCurrentItem(item, 1)
        _pump(10)
        img = t.viewport().grab().toImage()
        r = t.visualItemRect(item)
        x0 = t.header().sectionPosition(1)
        sangria = t.indentation() * 2            # partida bajo un título raíz
        azules = [(x, y) for x in range(x0, x0 + sangria)
                  for y in range(r.top(), r.bottom() + 1)
                  if (lambda c: c.blue() > c.red() + 40)(QColor(img.pixel(x, y)))]
        assert not azules, azules[:4]
        assert QColor(img.pixel(x0 + 4, r.center().y())).name() == QColor(_SEL_ARBOL).name()
    finally:
        _app.setStyleSheet('')


# ── 7. Combo de proveedores en Insumos ───────────────────────────────────────

def test_el_combo_de_proveedores_tiene_el_estilo_de_los_demas_combos():
    """Los estilos sin selector de la barra de Insumos y del panel derecho
    los heredaba el combo: salía con el fondo gris de la barra y sin borde."""
    from PySide6.QtGui import QColor
    from core.config import BASE_DIR
    qss = (BASE_DIR / "resources" / "styles" / "main.qss").read_text(encoding="utf-8")
    _app.setStyleSheet(qss)
    try:
        v = _vista()
        cmb = v.cmb_prov_ins
        cmb.addItem("Distribuidora Ñañez Hermanos E.I.R.L.", "x")
        cmb.setVisible(True)
        _pump(10)
        img = cmb.grab().toImage()
        assert QColor(img.pixel(img.width() // 2, 3)).name() == '#ffffff'   # fondo blanco
        # Con el borde de los combos de main.qss (#D4D4D4), no el de la barra.
        assert QColor(img.pixel(0, img.height() // 2)).name() == '#d4d4d4'
        assert QColor(img.pixel(img.width() - 1, img.height() // 2)).name() == '#d4d4d4'
    finally:
        _app.setStyleSheet('')


# ── Ronda visual en Windows de la 3.2.10 ─────────────────────────────────────
# 1366×768 al 125 % deja ~580 px lógicos útiles: la ventana no bajaba de
# ~620 (barra lateral) y ~700 (vista de proyecto), y el inicio de sesión
# medía 658.

def _ventana_principal():
    from views.main_window import MainWindow
    mw = MainWindow(usuario=_admin())
    mw.show()
    _pump(10)
    _VIVAS.append(mw)
    return mw


def test_la_ventana_principal_cabe_en_580_px_de_alto():
    mw = _ventana_principal()
    assert mw.minimumHeight() <= 520
    assert mw.centralWidget().minimumSizeHint().height() <= 520
    # «Salir» sigue alcanzable: la barra lateral se desplaza.
    assert mw._sb_scroll.widget() is mw._sb_content


def test_la_vista_de_proyecto_no_exige_700_px():
    v = _vista()
    assert v.minimumSizeHint().height() <= 520, v.minimumSizeHint()


def test_el_inicio_de_sesion_cabe_en_una_pantalla_baja(pantalla):
    from views.login_dialog import LoginDialog
    pantalla(1093, 560)           # 1366×768 al 125 %, sin la barra de tareas
    dlg = LoginDialog()
    dlg.show()
    _pump()
    _VIVAS.append(dlg)
    assert dlg.height() <= 560 - 80
    assert dlg.minimumSizeHint().height() <= 300


def test_las_cabeceras_numericas_del_acu_e_insumos_van_a_la_derecha():
    from views.proyecto_view import _COL_DESP_ACU
    v = _vista()
    v._completar_panel_tabs()
    _pump()
    for tbl, cols in ((v.tbl_acu, (3, 4, 5, 6, _COL_DESP_ACU)),
                      (v.tbl_ins, (3, 4, 5))):
        for c in cols:
            al = Qt.Alignment(tbl.horizontalHeaderItem(c).textAlignment())
            assert al & Qt.AlignRight, tbl.horizontalHeaderItem(c).text()


def test_los_titulos_de_especificaciones_y_metrados_eliden():
    from views.proyecto_view import _LabelElidido
    v = _vista()
    v._completar_panel_tabs()
    _pump()
    for lbl in (v.lbl_spec_titulo, v.lbl_met_titulo):
        assert isinstance(lbl, _LabelElidido)
        lbl.resize(120, 20)
        lbl.setText("01.01  " + "PARTIDA DE NOMBRE MUY LARGO " * 4)
        assert lbl.toolTip().startswith("01.01")
        assert QLabel.text(lbl).endswith("…")


def test_configurar_formato_no_se_corta():
    from PySide6.QtWidgets import QPushButton
    from views.reportes_view import ReportesView
    rv = ReportesView(PID, autoselect=False)
    _VIVAS.append(rv)
    b = next(b for b in rv.findChildren(QPushButton)
             if b.text().startswith("Configurar formato"))
    assert b.minimumWidth() >= b.fontMetrics().horizontalAdvance(b.text()) + 18


# ── Reverificación en Windows (ronda visual 3.2.10, segunda vuelta) ─────────

def test_completar_el_panel_dos_veces_no_deja_widgets_borrados():
    # En Windows el QTimer de 30 ms llegaba antes que la llamada directa
    # y la segunda reconstruía el panel: «C++ object already deleted».
    v = _vista()
    v._completar_panel_tabs()
    tbl = v.tbl_acu
    v._completar_panel_tabs()
    _pump()
    assert v.tbl_acu is tbl
    assert tbl.horizontalHeaderItem(3) is not None


def test_la_barra_de_exportar_se_desplaza_en_vez_de_aplastarse():
    from views.reportes_view import ReportesView, _BarraDesplazable
    win = QMainWindow()
    rv = ReportesView(PID, autoselect=False)
    win.setCentralWidget(rv)
    win.resize(760, 600)
    win.show()
    _pump(10)
    _VIVAS.append(win)
    sa = rv.findChild(_BarraDesplazable)
    assert sa is not None
    # Ningún botón queda más angosto que su texto.
    from PySide6.QtWidgets import QPushButton
    for b in sa.widget().findChildren(QPushButton):
        if b.isVisible():
            assert b.width() >= max(b.minimumWidth(), b.sizeHint().width()), b.text()
    assert sa.horizontalScrollBar().maximum() > 0
    # Los botones de exportar ya no piden 140 px cada uno.
    assert rv._btn_xlsx.minimumWidth() < 140


def test_el_titulo_de_la_vista_previa_elide():
    from views.reportes_view import ReportesView
    rv = ReportesView(PID, autoselect=False)
    _VIVAS.append(rv)
    lbl = rv._lbl_titulo
    lbl.resize(60, 20)
    lbl.setText("Memoria Descriptiva")
    assert QLabel.text(lbl).endswith("…")
    assert lbl.toolTip() == "Memoria Descriptiva"
    assert lbl.sizeHint().width() > 60


def test_parcial_se_ve_con_las_columnas_anchas_de_windows():
    # 1366×768 al 100 %: el árbol queda en ~705 px y en Windows las
    # columnas numéricas miden más; con DESC_MIN 240 PARCIAL se salía.
    from views.proyecto_view import _PresupuestoTree
    from PySide6.QtWidgets import QHeaderView, QTreeWidgetItem
    t = _PresupuestoTree()
    t.setHeaderLabels(["Ítem", "Descripción", "Und.", "Cantidad", "P.U.", "Parcial"])
    hdr = t.header()
    hdr.setStretchLastSection(False)
    for c in range(6):
        hdr.setSectionResizeMode(c, QHeaderView.Stretch if c == 1 else QHeaderView.Interactive)
    for c, w in {0: 72, 2: 55, 3: 106, 4: 104, 5: 120}.items():
        t.setColumnWidth(c, w)
    QTreeWidgetItem(t, ["01", "PARTIDA", "m2", "1", "2", "3"])
    t.resize(705, 300)
    t.show()
    _pump()
    _VIVAS.append(t)
    t.ajustar_modo_descripcion()
    _pump()
    assert t.horizontalScrollBar().maximum() == 0
