# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Funciones de PowerCost 4.00 que faltaban (3.2.6, leídas de sus menús).

- Esquema del árbol: contraer hasta el nivel N, expandir todo, expandir
  solo el título seleccionado. Solo la vista.
- Ordenar la vista por parcial, alfabético o metrado; «Orden original».
- Filtro de insumos por tipo con Ctrl+1…Ctrl+4.
- Multiplicar el metrado por un factor.
- Purgar sub-partidas que nadie usa.
- Separadores en el presupuesto.

Copia temporal del seed, ProyectoView real en offscreen.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest                                               # noqa: E402,F401
from PySide6.QtCore import Qt                               # noqa: E402
from PySide6.QtTest import QTest                            # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox     # noqa: E402

import core.database as d                                   # noqa: E402

_app = QApplication.instance() or QApplication([])

PID = 397  # PLAZA PRINCIPAL DE YANQUE (seed público)
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_powercost_test.db')
os.close(_fd)


def _bd_fresca(estado='elaboracion'):
    shutil.copy(SEED, _tmpdb)
    d.DB_PATH = _tmpdb
    d.init_db()
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado=? WHERE id=?", (estado, PID))
    conn.commit()
    conn.close()


_bd_fresca()

from views.proyecto_view import ProyectoView                # noqa: E402
from models.usuario import Usuario                          # noqa: E402

_VIVAS = []


def _vista(estado='elaboracion') -> ProyectoView:
    _bd_fresca(estado)
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _VIVAS.append(v)
    return v


def _filas(sql, *args):
    conn = d.get_db()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _items() -> dict:
    return {r[0]: r[1] for r in _filas(
        "SELECT id, item FROM partidas WHERE proyecto_id=?", PID)}


def _id_de(item: str) -> int:
    rows = _filas("SELECT id FROM partidas WHERE proyecto_id=? AND item=?"
                  " AND sub_presupuesto_id IS NULL", PID, item)
    assert rows, item
    return rows[0][0]


def _seleccionar(v, part_id):
    nodo = v._id_to_item[part_id]
    v.tree.clearSelection()
    v.tree.setCurrentItem(nodo)
    nodo.setSelected(True)


def _textos_menu(v, monkeypatch, pos=None):
    """Textos del menú del árbol, con submenús como «Sub ▸ acción»."""
    from PySide6.QtWidgets import QMenu
    import views.proyecto_view as pv
    textos = []

    def _junta(m, pref=''):
        for a in m.actions():
            if a.menu():
                _junta(a.menu(), pref + a.text() + ' ▸ ')
            elif a.text():
                textos.append(pref + a.text())

    class _Menu(QMenu):
        def exec(self, *a):
            _junta(self)

    monkeypatch.setattr(pv, 'QMenu', _Menu)
    v._menu_partida(pos if pos is not None else v.tree.viewport().rect().center())
    return textos


def teardown_module(_m):
    for v in _VIVAS:
        v.hide()
        v.deleteLater()
    QApplication.processEvents()


# ── 1. Esquema del árbol ─────────────────────────────────────────────────────

def test_expandir_solo_el_titulo_seleccionado(monkeypatch):
    v = _vista()
    antes = _items()
    n = v._id_to_item
    _seleccionar(v, _id_de('03.02.01'))          # una partida: vale su título
    v.expandir_solo_seleccion()
    assert n[_id_de('03.02')].isExpanded()
    assert n[_id_de('03')].isExpanded()          # el camino hasta él
    assert not n[_id_de('03.01')].isExpanded()   # el hermano, cerrado
    assert not n[_id_de('01')].isExpanded() and not n[_id_de('05')].isExpanded()
    assert not n[_id_de('03.02.01')].isHidden()
    # Sobrevive a una recarga (editar, recalcular) y no toca la numeración.
    v.recargar_partidas()
    n = v._id_to_item
    assert n[_id_de('03.02')].isExpanded() and not n[_id_de('01')].isExpanded()
    assert _items() == antes
    # «Expandir todo» lo deshace.
    v.mostrar_hasta_nivel(None)
    assert all(it.isExpanded() for it in v._id_to_item.values()
               if it.data(0, Qt.UserRole + 1) and it.childCount())


def test_el_menu_del_arbol_tiene_el_esquema(monkeypatch):
    v = _vista()
    _seleccionar(v, _id_de('02'))
    textos = _textos_menu(v, monkeypatch)
    for t in ('Esquema ▸ Contraer hasta el nivel 1',
              'Esquema ▸ Contraer hasta el nivel 2',
              'Esquema ▸ Expandir todo',
              'Esquema ▸ Expandir solo el título seleccionado'):
        assert t in textos, textos
    antes = _items()
    v.mostrar_hasta_nivel(1)
    assert not v._id_to_item[_id_de('02')].isExpanded()
    assert _items() == antes


# ── 3. Ordenar la vista ──────────────────────────────────────────────────────

def _hijos(v, item):
    nodo = v._id_to_item[_id_de(item)]
    return [nodo.child(i).text(0) for i in range(nodo.childCount())]


def test_ordenar_la_vista_no_toca_lo_guardado():
    v = _vista()
    antes = _items()
    orig_01 = _hijos(v, '01')
    v.ordenar_vista('parcial')
    nodo = v._id_to_item[_id_de('01')]
    parciales = [float(nodo.child(i).data(5, Qt.UserRole) or 0)
                 for i in range(nodo.childCount())]
    assert parciales == sorted(parciales, reverse=True)
    assert _hijos(v, '01') != orig_01            # el seed no viene así
    assert _items() == antes                     # ni un código cambió
    # Los títulos raíz, por su total.
    raiz = v.tree.invisibleRootItem()
    from views.proyecto_view import _parcial_nodo
    tot = [_parcial_nodo(raiz.child(i)) for i in range(raiz.childCount())]
    assert tot == sorted(tot, reverse=True)
    assert v._btn_orden_vista.isVisibleTo(v)

    v.ordenar_vista('alfabetico')
    descs = [nodo.child(i).text(1) for i in range(nodo.childCount())]
    assert descs[0].startswith('CARTEL') and descs[-1].startswith('SEGURIDAD'), descs

    v.ordenar_vista('metrado')
    v.recargar_partidas()                        # sobrevive a una recarga
    nodo = v._id_to_item[_id_de('09.03')]
    met = [nodo.child(i).data(3, Qt.UserRole + 1) for i in range(nodo.childCount())]
    assert met == sorted(met, reverse=True), met

    v.ordenar_vista(None)
    assert _hijos(v, '01') == orig_01
    assert not v._btn_orden_vista.isVisibleTo(v)
    assert _items() == antes


def test_mover_con_la_vista_ordenada_vuelve_al_orden_original():
    v = _vista()
    v.ordenar_vista('alfabetico')
    id_0103 = _id_de('01.03')
    _seleccionar(v, id_0103)
    v._mover_arriba()
    assert v.tree.orden_vista is None
    it = _items()
    assert it[id_0103] == '01.02'                # respecto al orden guardado
    assert sorted(i for i in it.values() if i.startswith('01.')) == \
        [f'01.{k:02d}' for k in range(1, 8)]


def test_renumerar_nunca_guarda_el_orden_de_la_vista():
    v = _vista()
    antes = _items()
    v.ordenar_vista('parcial')
    v.tree._renumerar()                          # la red de seguridad
    assert _items() == antes
    assert v.tree.orden_vista is None


def test_el_menu_ofrece_ordenar_la_vista(monkeypatch):
    v = _vista()
    textos = _textos_menu(v, monkeypatch)
    for t in ('Orden original', 'Por parcial (mayor primero)', 'Alfabético',
              'Por metrado (mayor primero)'):
        assert 'Ordenar vista ▸ ' + t in textos, textos


# ── 5. Insumos: Ctrl+1…Ctrl+5 filtran por grupo ──────────────────────────────

def _tipos_en_tabla(v):
    return {v.tbl_ins.item(r, 0).text() for r in range(v.tbl_ins.rowCount())}


def test_ctrl_numero_filtra_los_insumos_por_grupo():
    from PySide6.QtGui import QKeySequence, QShortcut
    v = _vista()
    for otra in _VIVAS:
        if otra is not v:
            otra.hide()
    v.show()
    QApplication.processEvents()     # el panel de pestañas entra diferido
    v.tabs.setCurrentIndex(1)
    v.cargar_insumos(None)
    total = v.tbl_ins.rowCount()
    assert {'MO', 'MAT', 'EQ'} <= _tipos_en_tabla(v)
    sub_antes = {t: lv.text() for t, lv in v._ins_tipo_labels.items()}
    v.tbl_ins.setFocus()
    QApplication.processEvents()
    for tecla, tipo in ((Qt.Key_1, 'MO'), (Qt.Key_2, 'MAT'), (Qt.Key_3, 'EQ')):
        QTest.keyClick(v.tbl_ins, tecla, Qt.ControlModifier)
        assert v._ins_tipo_filtro == tipo
        assert 0 < v.tbl_ins.rowCount() < total
        assert _tipos_en_tabla(v) == {tipo}
        # Los subtotales del pie no cambian con el filtro.
        assert {t: lv.text() for t, lv in v._ins_tipo_labels.items()} == sub_antes
    assert 'EQUIPOS' in v.lbl_ins_titulo.text()
    QTest.keyClick(v.tbl_ins, Qt.Key_4, Qt.ControlModifier)
    assert v._ins_tipo_filtro is None and v.tbl_ins.rowCount() == total
    # Ninguna de las teclas está dos veces en la ventana.
    todas = [k.toString(QKeySequence.PortableText)
             for sc in v.findChildren(QShortcut) for k in sc.keys()]
    for k in ('Ctrl+1', 'Ctrl+2', 'Ctrl+3', 'Ctrl+4', 'Ctrl+5'):
        assert todas.count(k) == 1, (k, todas)
