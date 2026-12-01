# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Teclado y edición del árbol del presupuesto (3.2.6).

- #67 atajos tipo PowerCost/S10 con perfil elegible; Ctrl+Ins y Shift+Ins
  ya no chocan con Copiar/Pegar del sistema; Tab cambia de nivel sin
  romper la edición del metrado; F1 muestra el perfil.
- #68 pie: «+ Ítem» inserta debajo de la fila elegida, no al final.
- #69 cortar un título se lleva su subárbol y pegar renumera; «Renumerar
  ítems» en el menú.
- #75 el total de arriba dice qué es.

Copia temporal del seed, ProyectoView real en offscreen.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest                                               # noqa: E402
from PySide6.QtCore import Qt                               # noqa: E402
from PySide6.QtGui import QKeySequence                      # noqa: E402
from PySide6.QtTest import QTest                            # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox     # noqa: E402

import core.database as d                                   # noqa: E402

_app = QApplication.instance() or QApplication([])

PID = 397  # PLAZA PRINCIPAL DE YANQUE (seed público)
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_atajos_test.db')
os.close(_fd)


def _bd_fresca():
    shutil.copy(SEED, _tmpdb)
    d.DB_PATH = _tmpdb
    d.init_db()
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado='elaboracion' WHERE id=?", (PID,))
    conn.commit()
    conn.close()


_bd_fresca()

from core import atajos                                     # noqa: E402
from views.proyecto_view import ProyectoView                # noqa: E402
from models.usuario import Usuario                          # noqa: E402

_VIVAS = []


def _vista() -> ProyectoView:
    _bd_fresca()
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _VIVAS.append(v)
    return v


def _items() -> dict:
    conn = d.get_db()
    out = {r[0]: r[1] for r in conn.execute(
        "SELECT id, item FROM partidas WHERE proyecto_id=?", (PID,)).fetchall()}
    conn.close()
    return out


def _id_de(item: str) -> int:
    conn = d.get_db()
    row = conn.execute("SELECT id FROM partidas WHERE proyecto_id=? AND item=?"
                       " AND sub_presupuesto_id IS NULL", (PID, item)).fetchone()
    conn.close()
    assert row, item
    return row[0]


def _seleccionar(v, part_id):
    nodo = v._id_to_item[part_id]
    v.tree.clearSelection()
    v.tree.setCurrentItem(nodo)
    nodo.setSelected(True)


@pytest.fixture
def llamadas(monkeypatch):
    """Cambia las acciones del árbol por contadores ANTES de crear la vista
    (los atajos se conectan al método al crearse)."""
    hechas = []
    for nombre in ('_nueva_partida', '_nuevo_titulo', '_nuevo_titulo_mismo_nivel',
                   '_editar_partida_actual', '_mover_arriba', '_mover_abajo',
                   '_bajar_nivel', '_subir_nivel', '_copiar_partidas_seleccionadas',
                   '_pegar_partidas_clipboard'):
        monkeypatch.setattr(ProyectoView, nombre,
                            lambda self, _n=nombre: hechas.append(_n))
    return hechas


def _con_foco(v):
    for otra in _VIVAS:
        if otra is not v:
            otra.hide()
    v.show()
    v.activateWindow()
    v.tree.setFocus()
    QApplication.processEvents()
    _seleccionar(v, _id_de('01.02'))
    return v.tree


# ── #67 Atajos ───────────────────────────────────────────────────────────────

def test_ningun_atajo_del_arbol_esta_repetido_en_ningun_perfil():
    v = _vista()
    for perfil in atajos.PERFILES:
        atajos.set_perfil(perfil)
        v._aplicar_perfil_atajos()
        teclas = [k.toString(QKeySequence.PortableText)
                  for sc in v._atajos_arbol for k in sc.keys()]
        assert len(teclas) == len(set(teclas)), (perfil, teclas)
    atajos.set_perfil(atajos.PREDETERMINADO)


def test_ins_ctrl_ins_y_shift_ins_insertan_partida_titulo_y_subtitulo(llamadas):
    v = _vista()
    atajos.set_perfil('powercost')
    v._aplicar_perfil_atajos()
    t = _con_foco(v)
    QTest.keyClick(t, Qt.Key_Insert)
    QTest.keyClick(t, Qt.Key_Insert, Qt.ControlModifier)
    QTest.keyClick(t, Qt.Key_Insert, Qt.ShiftModifier)
    QTest.keyClick(t, Qt.Key_F2)
    QTest.keyClick(t, Qt.Key_Up, Qt.AltModifier)
    QTest.keyClick(t, Qt.Key_Down, Qt.AltModifier)
    # Copiar/Pegar siguen con Ctrl+C / Ctrl+V.
    QTest.keyClick(t, Qt.Key_C, Qt.ControlModifier)
    QTest.keyClick(t, Qt.Key_V, Qt.ControlModifier)
    assert llamadas == ['_nueva_partida', '_nuevo_titulo_mismo_nivel', '_nuevo_titulo',
                        '_editar_partida_actual', '_mover_arriba', '_mover_abajo',
                        '_copiar_partidas_seleccionadas', '_pegar_partidas_clipboard'], llamadas
    atajos.set_perfil(atajos.PREDETERMINADO)


def test_tab_y_shift_tab_cambian_de_nivel_pero_no_mientras_se_edita(llamadas):
    v = _vista()
    atajos.set_perfil('powercost')
    v._aplicar_perfil_atajos()
    t = _con_foco(v)
    QTest.keyClick(t, Qt.Key_Tab)
    QTest.keyClick(t, Qt.Key_Backtab, Qt.ShiftModifier)
    assert llamadas == ['_bajar_nivel', '_subir_nivel'], llamadas
    # Con una celda en edición (el metrado), Tab es del editor, no del nivel.
    t.setState(t.State.EditingState)
    QTest.keyClick(t, Qt.Key_Tab)
    t.setState(t.State.NoState)
    assert llamadas == ['_bajar_nivel', '_subir_nivel'], llamadas
    atajos.set_perfil(atajos.PREDETERMINADO)


def test_el_perfil_s10_cambia_las_teclas_sin_reabrir_el_proyecto(llamadas):
    v = _vista()
    t = _con_foco(v)
    atajos.set_perfil('s10')
    from PySide6.QtGui import QShowEvent
    v.showEvent(QShowEvent())     # al volver de Configuración
    QTest.keyClick(t, Qt.Key_T, Qt.ControlModifier)
    QTest.keyClick(t, Qt.Key_Right, Qt.ControlModifier)
    QTest.keyClick(t, Qt.Key_Insert, Qt.ControlModifier)   # en S10 es Copiar
    assert llamadas == ['_nuevo_titulo_mismo_nivel', '_bajar_nivel',
                        '_copiar_partidas_seleccionadas'], llamadas
    filas = dict(v._atajos_arbol_filas())
    assert filas['Ctrl+T'] == 'Insertar título al mismo nivel'
    assert v._nombre_perfil_atajos() == 'Clásico B'
    atajos.set_perfil(atajos.PREDETERMINADO)


def test_f1_muestra_el_perfil_activo(monkeypatch):
    from PySide6.QtWidgets import QDialog, QLabel
    v = _vista()
    atajos.set_perfil('powercost')
    v._aplicar_perfil_atajos()
    vistos = []
    monkeypatch.setattr(QDialog, 'exec', lambda dlg: vistos.append(
        [l.text() for l in dlg.findChildren(QLabel)]))
    v._mostrar_atajos()
    textos = vistos[0]
    assert any('Clásico A' in x and 'Perfil' in x for x in textos), textos
    assert 'Ctrl+Insert' in textos and 'Shift+Insert' in textos
    atajos.set_perfil(atajos.PREDETERMINADO)


def test_f1_de_verdad_abre_los_atajos(monkeypatch):
    """Pulsar F1 abre el diálogo. La acción «Atajos de teclado…» del menú
    «?» también registraba F1 y Qt, con dos dueños, no disparaba ninguno
    («Ambiguous shortcut overload: F1»)."""
    from PySide6.QtGui import QAction
    vistas = []
    monkeypatch.setattr(ProyectoView, '_mostrar_atajos',
                        lambda self: vistas.append(self))
    v = _vista()
    arbol = _con_foco(v)
    QTest.keyClick(arbol, Qt.Key_F1)
    assert vistas == [v]
    assert not [a for a in v.findChildren(QAction)
                if a.shortcut().toString() == 'F1']


def test_los_atajos_no_recortan_las_descripciones(monkeypatch):
    """Con PowerCost (F6–F11, seis filas más) el alto fijo de 540 cortaba
    las descripciones de dos líneas («Reporte: Resumen Ejecutivo»)."""
    from PySide6.QtWidgets import QDialog, QLabel
    v = _vista()
    atajos.set_perfil('powercost')
    v._aplicar_perfil_atajos()
    cortadas = []

    def _exec(dlg):
        dlg.show()
        QApplication.processEvents()
        for lbl in dlg.findChildren(QLabel):
            if lbl.wordWrap() and lbl.height() < lbl.heightForWidth(lbl.width()):
                cortadas.append(lbl.text())
        dlg.close()
    monkeypatch.setattr(QDialog, 'exec', _exec)
    v._mostrar_atajos()
    atajos.set_perfil(atajos.PREDETERMINADO)
    assert not cortadas, cortadas


def test_los_atajos_caben_en_la_pantalla(monkeypatch):
    """Con Ctrl+B y F6–F11 en todos los perfiles (3.2.8) el contenido mide
    unos 730 px y era el mínimo del diálogo: en 1366×768, o en 1080p al
    150 %, «Cerrar» quedaba fuera de la pantalla. Las columnas van en un
    scroll y el diálogo no pasa del alto disponible."""
    from PySide6.QtWidgets import QDialog, QDialogButtonBox
    v = _vista()
    atajos.set_perfil('powercost')
    v._aplicar_perfil_atajos()
    # Una laptop de 1366×768 con la barra de tareas (la pantalla offscreen
    # mide 800×800 y ahí cabía).
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QScreen
    monkeypatch.setattr(QScreen, 'availableGeometry', lambda self: QRect(0, 0, 1366, 728))
    pantalla = QRect(0, 0, 1366, 728)
    medidas = []

    def _exec(dlg):
        dlg.show()
        QApplication.processEvents()
        bb = dlg.findChild(QDialogButtonBox)
        medidas.append((dlg.height(), bb.geometry().bottom()))
        dlg.close()
    monkeypatch.setattr(QDialog, 'exec', _exec)
    v._mostrar_atajos()
    atajos.set_perfil(atajos.PREDETERMINADO)
    alto, fondo_botones = medidas[0]
    assert alto <= pantalla.height() - 60, (alto, pantalla.height())
    assert fondo_botones < alto


def test_cambiar_de_nivel_actualiza_el_rotulo_del_acu():
    """Tab / Shift+Tab renumeran la partida: el rótulo del ACU seguía con el
    código de antes.

    La partida va detrás de un TÍTULO (02.02 tras 02.01): Tab solo anida
    bajo un título, una partida no tiene hijos. Antes se probaba con 01.05,
    que acababa como 01.04.01 dentro de la PARTIDA 01.04 (prueba en
    Windows, 29 nov 2026)."""
    v = _vista()
    conn = d.get_db()
    conn.execute(
        "INSERT INTO partidas (proyecto_id,item,descripcion,unidad,metrado,"
        "precio_unitario,nivel,es_titulo,rendimiento) VALUES (?,?,?,?,1,10,2,0,1)",
        (PID, '02.02', 'PARTIDA SUELTA', 'm2'))
    conn.commit()
    conn.close()
    v.recargar_partidas()
    pid = _id_de('02.02')
    arbol = _con_foco(v)
    _seleccionar(v, pid)
    v._on_partida_seleccionada(v._id_to_item[pid], None)
    QTest.keyClick(arbol, Qt.Key_Tab)
    nuevo = {i: it for i, it in _items().items()}[pid]
    assert nuevo == '02.01.03'
    assert v.lbl_acu_titulo.text().startswith(nuevo + ' '), v.lbl_acu_titulo.text()
    _seleccionar(v, pid)
    QTest.keyClick(arbol, Qt.Key_Backtab, Qt.ShiftModifier)
    assert _items()[pid] == '02.02'
    assert v.lbl_acu_titulo.text().startswith('02.02 '), v.lbl_acu_titulo.text()


def test_configuracion_elige_el_perfil():
    from views.configuracion_view import ConfiguracionView
    atajos.set_perfil(atajos.PREDETERMINADO)
    c = ConfiguracionView()
    card = c._card_apariencia()  # noqa: F841 — la tarjeta sostiene el combo
    cmb = c.cmb_perfil_atajos
    assert [cmb.itemText(i) for i in range(cmb.count())] == ['IngePresupuestos', 'Clásico A', 'Clásico B']
    cmb.setCurrentIndex(cmb.findData('s10'))
    assert atajos.perfil_activo() == 's10'
    atajos.set_perfil(atajos.PREDETERMINADO)
    c.deleteLater()


def test_configuracion_muestra_los_atajos_del_perfil_elegido():
    """Configuración ▸ Atajos sigue al combo y sale de core/atajos.py (3.2.8)."""
    from PySide6.QtWidgets import QLabel
    from views.configuracion_view import ConfiguracionView
    atajos.set_perfil(atajos.PREDETERMINADO)
    c = ConfiguracionView()

    def _filas():
        teclas = [l.text() for l in c._atajos_cuerpo.findChildren(QLabel, 'atajo_tecla')]
        descs = [l.text() for l in c._atajos_cuerpo.findChildren(QLabel, 'atajo_desc')]
        return list(zip(teclas, descs))

    esperado = atajos.filas_generales() + atajos.filas_arbol(atajos.PREDETERMINADO)
    assert _filas() == esperado
    # Comunes a todos los perfiles: Ctrl+B y F6–F11.
    assert dict(_filas())['Ctrl+B'] == 'Buscar en el presupuesto'
    assert all(f'F{n}' in dict(_filas()) for n in range(6, 12))
    cmb = c.cmb_perfil_atajos
    cmb.setCurrentIndex(cmb.findData('s10'))
    QApplication.processEvents()
    filas = dict(_filas())
    assert filas['Ctrl+T'] == 'Insertar título al mismo nivel'
    assert 'Ctrl+Ins' not in filas and 'Ctrl+Insert' not in filas
    assert _filas() == atajos.filas_generales() + atajos.filas_arbol('s10')
    perfil = c._atajos_cuerpo.findChildren(QLabel, 'perfil_atajos')
    assert perfil and 'Clásico B' in perfil[0].text()
    cmb.setCurrentIndex(cmb.findData('powercost'))
    QApplication.processEvents()
    assert 'Ctrl+E / F2' in dict(_filas())
    atajos.set_perfil(atajos.PREDETERMINADO)
    c.deleteLater()


def test_f1_y_configuracion_usan_las_mismas_filas():
    v = _vista()
    atajos.set_perfil('s10')
    v._aplicar_perfil_atajos()
    assert v._atajos_arbol_filas() == atajos.filas_arbol('s10')
    atajos.set_perfil(atajos.PREDETERMINADO)
    v._aplicar_perfil_atajos()


def test_titulo_al_mismo_nivel_y_subtitulo():
    v = _vista()
    _seleccionar(v, _id_de('02.01'))           # subtítulo dentro de 02
    assert v._contexto_titulo_mismo_nivel() == ('02', True)
    assert v._contexto_seleccion() == ('02.01', True)    # subtítulo: dentro
    _seleccionar(v, _id_de('02'))
    assert v._contexto_titulo_mismo_nivel() == (None, False)   # raíz
    _seleccionar(v, _id_de('01.02'))
    assert v._contexto_titulo_mismo_nivel() == ('01.02', False)


# ── #69 Cortar y pegar ───────────────────────────────────────────────────────

def _aceptar_confirmaciones(monkeypatch):
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: None)
    monkeypatch.setattr(QMessageBox, 'clickedButton', lambda self: [
        b for b in self.buttons()
        if self.buttonRole(b) == QMessageBox.ButtonRole.AcceptRole][0])


def test_cortar_un_titulo_se_lleva_su_subarbol_y_pegar_renumera(monkeypatch):
    _aceptar_confirmaciones(monkeypatch)
    v = _vista()
    n_antes = len(_items())
    id_02 = _id_de('02')
    hijos = [_id_de(c) for c in ('02.01', '02.01.01', '02.01.02')]
    _seleccionar(v, id_02)                     # solo la fila del título
    v._cortar_partidas_seleccionadas()
    quedan = _items()
    assert id_02 not in quedan and not any(h in quedan for h in hijos), \
        "el subárbol entero se va con el título"
    assert len(quedan) == n_antes - 4
    # Lo que venía detrás sube un número: 03 → 02.
    conn = d.get_db()
    assert conn.execute("SELECT descripcion FROM partidas WHERE proyecto_id=?"
                        " AND item='02' AND sub_presupuesto_id IS NULL",
                        (PID,)).fetchone()[0] == 'MOVIMIENTO DE TIERRAS'
    conn.close()
    _seleccionar(v, _id_de('01.03'))
    v._pegar_partidas_clipboard()
    despues = _items()
    assert len(despues) == n_antes
    conn = d.get_db()
    filas = conn.execute(
        "SELECT item, descripcion FROM partidas WHERE proyecto_id=? AND"
        " sub_presupuesto_id IS NULL AND item LIKE '01%' ORDER BY item",
        (PID,)).fetchall()
    conn.close()
    codigos = [f[0] for f in filas]
    assert codigos[:9] == ['01', '01.01', '01.02', '01.03', '01.04', '01.04.01',
                           '01.04.01.01', '01.04.01.02', '01.05'], codigos
    assert filas[4][1] == 'TRABAJOS  PRELIMINARES'
    assert len(codigos) == len(set(codigos))


def test_renumerar_items_cierra_huecos():
    v = _vista()
    id_0103 = _id_de('01.03')
    conn = d.get_db()
    conn.execute("UPDATE partidas SET item='01.09' WHERE id=?", (_id_de('01.07'),))
    conn.commit()
    conn.close()
    v.recargar_partidas()
    v._renumerar_items()
    it = _items()
    assert it[id_0103] == '01.03'
    assert '01.09' not in it.values() and '01.07' in it.values()


def test_el_menu_del_arbol_ofrece_renumerar(monkeypatch):
    from PySide6.QtWidgets import QMenu
    import views.proyecto_view as pv
    v = _vista()
    textos = []

    class _Menu(QMenu):
        def exec(self, *a):
            textos.extend(x.text() for x in self.actions())

    monkeypatch.setattr(pv, 'QMenu', _Menu)
    v._menu_partida(v.tree.viewport().rect().center())
    assert 'Renumerar ítems' in textos, textos


# ── #68 Pie: insertar en la fila elegida ─────────────────────────────────────

def _gg_descripciones(rubro='GG'):
    conn = d.get_db()
    out = [r[0] for r in conn.execute(
        "SELECT descripcion FROM gastos_generales WHERE proyecto_id=? AND rubro=?"
        " AND tipo!='manual' ORDER BY orden, id", (PID, rubro)).fetchall()]
    conn.close()
    return out


def test_mas_item_del_pie_entra_debajo_de_la_fila_elegida():
    v = _vista()
    conn = d.get_db()
    conn.execute("DELETE FROM gastos_generales WHERE proyecto_id=? AND rubro='GG'", (PID,))
    for k, desc in enumerate(('A', 'B', 'C')):
        conn.execute("INSERT INTO gastos_generales (proyecto_id, rubro, tipo, descripcion,"
                     " unidad, cantidad, pct_participacion, precio, orden)"
                     " VALUES (?,?,?,?,?,?,?,?,?)", (PID, 'GG', 'item', desc, 'mes', 1,
                                                     100, 10, 50 + k))
    conn.commit()
    conn.close()
    v._pie_rubro_actual = 'GG'
    v.cargar_pie()
    tbl = v._gg_tablas['GG']
    fila_a = next(r for r in range(tbl.rowCount())
                  if tbl.item(r, 0) and tbl.item(r, 0).text() == 'A')
    tbl.setCurrentCell(fila_a, 0)
    tbl.selectRow(fila_a)
    v._gg_agregar_item('GG')
    assert _gg_descripciones() == ['A', '', 'B', 'C'], _gg_descripciones()
    # Sin selección: al final, como siempre.
    tbl = v._gg_tablas['GG']
    tbl.clearSelection()
    tbl.setCurrentCell(-1, -1)
    v._gg_agregar_item('GG')
    assert _gg_descripciones() == ['A', '', 'B', 'C', ''], _gg_descripciones()


# ── #75 Total de arriba ──────────────────────────────────────────────────────

def test_el_total_de_arriba_dice_que_es():
    v = _vista()
    v.actualizar_total()
    assert v._lbl_total_k.text() == 'TOTAL CON PIE'
    tip = v.lbl_total.toolTip()
    assert 'Costo directo' in tip and v.lbl_total.text() in tip, tip
    _, tot = d.calcular_totales(PID)
    from utils.formatting import fmt
    assert fmt(tot['cd'], v._moneda, d.get_decimales_ppto()) in tip
    # La última línea se llama como en el Resumen de costos del Pie.
    assert 'PRESUPUESTO TOTAL' in tip, tip


def teardown_module(_m):
    for v in _VIVAS:
        v.hide()
        v.deleteLater()
    QApplication.processEvents()


def test_perfil_powercost_con_las_teclas_reales_de_su_ejecutable():
    """Teclas leídas del EXE de PowerCost 4.00 (29-11-2026): Ctrl+E editar,
    Ctrl+B buscar y F6–F11 del menú Imprimir, cada una a un reporte real."""
    from core import atajos
    from core.pdf_reports import REPORT_TYPES
    t = atajos.teclas('powercost')
    assert 'Ctrl+E' in t['editar'] and t['buscar'] == ['Ctrl+B']
    codigos = {c for c, _n, _d in REPORT_TYPES}
    assert set(t['reportes']) == {'F6', 'F7', 'F8', 'F9', 'F10', 'F11'}
    assert set(t['reportes'].values()) <= codigos
    # Ni Imprimir (Ctrl+P) ni Guardar (Ctrl+S) se pisan, ni F1/F5 globales.
    usadas = atajos.teclas_usadas('powercost')
    assert not usadas & {'Ctrl+P', 'Ctrl+S', 'F1', 'F5'}


def test_ctrl_b_y_f6_a_f11_valen_en_todos_los_perfiles():
    """Marco, 30-11-2026: buscar y abrir reportes con las mismas teclas en
    los tres perfiles, sin pisar Imprimir, Guardar, F1 ni F5."""
    from core import atajos
    for clave in atajos.PERFILES:
        t = atajos.teclas(clave)
        assert t['buscar'] == ['Ctrl+B'], clave
        assert set(t['reportes']) == {'F6', 'F7', 'F8', 'F9', 'F10', 'F11'}, clave
        assert not atajos.teclas_usadas(clave) & {'Ctrl+P', 'Ctrl+S', 'F1', 'F5'}, clave
        # Ninguna tecla del perfil hace dos cosas a la vez.
        todas = [k for a in atajos.ACCIONES for k in t[a]] + list(t['reportes'])
        assert len(todas) == len(set(todas)), clave


# ── Alt+Inicio / Alt+Fin: «Subir todo / Bajar todo» de PowerCost ─────────────

def test_alt_inicio_y_alt_fin_llevan_al_tope_y_al_fondo_del_nivel(llamadas):
    for perfil in atajos.PERFILES:
        assert atajos.teclas(perfil)['mover_tope'] == ['Alt+Home'], perfil
        assert atajos.teclas(perfil)['mover_fondo'] == ['Alt+End'], perfil
    v = _vista()
    atajos.set_perfil('powercost')
    v._aplicar_perfil_atajos()
    hermanos = sorted(i for i in _items().values()
                      if i.startswith('01.') and i.count('.') == 1)
    assert len(hermanos) >= 3, hermanos
    id_medio = _id_de(hermanos[1])
    t = _con_foco(v)
    _seleccionar(v, id_medio)
    QTest.keyClick(t, Qt.Key_End, Qt.AltModifier)
    assert _items()[id_medio] == hermanos[-1]
    assert v.tree.currentItem() is v._id_to_item[id_medio]
    QTest.keyClick(t, Qt.Key_Home, Qt.AltModifier)
    assert _items()[id_medio] == '01.01'
    # Ya en el tope: no hace nada (ni renumera).
    QTest.keyClick(t, Qt.Key_Home, Qt.AltModifier)
    assert _items()[id_medio] == '01.01'
    filas = dict(v._atajos_arbol_filas())
    assert filas['Alt+Inicio / Alt+Fin'] == 'Mover al principio / al final de su nivel'
    atajos.set_perfil(atajos.PREDETERMINADO)


def test_alt_inicio_respeta_un_presupuesto_aprobado(monkeypatch):
    v = _vista()
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado='aprobado' WHERE id=?", (PID,))
    conn.commit()
    conn.close()
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: None)
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, 'warning', lambda *a, **k: None)
    antes = _items()
    _seleccionar(v, _id_de('01.02'))
    v._mover_al_fondo()
    assert _items() == antes


def test_las_teclas_del_arbol_no_pisan_los_atajos_de_la_ventana():
    """Ninguna tecla de ningún perfil coincide con un atajo global de la
    ventana del proyecto (F1, F5, Ctrl+Z, Ctrl+Inicio…): Qt no dispararía
    ninguno de los dos."""
    from PySide6.QtGui import QShortcut
    v = _vista()
    globales = {k.toString(QKeySequence.PortableText)
                for sc in v.findChildren(QShortcut)
                if sc.parent() is v for k in sc.keys()}
    assert 'Ctrl+Home' in globales and 'F1' in globales
    for perfil in atajos.PERFILES:
        assert not atajos.teclas_usadas(perfil) & globales, perfil


def test_los_perfiles_no_llevan_nombres_de_otros_programas():
    """Marco, 30-11-2026: en lo que ve el usuario no se nombran otros
    programas; las claves internas (powercost, s10) siguen para no perder
    el perfil ya elegido."""
    for clave, p in atajos.PERFILES.items():
        assert 'PowerCost' not in p['nombre'] and 'S10' not in p['nombre'], clave
    assert {'powercost', 's10'} <= set(atajos.PERFILES)

