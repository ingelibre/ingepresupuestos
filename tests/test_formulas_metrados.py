# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Cuentas en las celdas de la planilla de metrados: «2+3» vale 5.

Hasta la 3.2.8 `parse_num` quitaba los signos y «2+3» se guardaba como 23,
en el panel de Metrados y en la Hoja de Metrados. Copia temporal del seed,
nunca la BD activa.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest                                               # noqa: E402
from PySide6.QtWidgets import QApplication                  # noqa: E402

import core.database as d                                   # noqa: E402
from utils.formatting import es_formula, evaluar_formula    # noqa: E402

_app = QApplication.instance() or QApplication([])

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_formulas_metrados.db')
os.close(_fd)
shutil.copy(SEED, _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

from core import partidas_ops as ops                        # noqa: E402

_VIVAS = []


def teardown_module(_m):
    for w in _VIVAS:
        w.hide()
        w.deleteLater()
    QApplication.processEvents()


def _sql(q, *a):
    conn = d.get_db()
    try:
        return [tuple(x) for x in conn.execute(q, a).fetchall()]
    finally:
        conn.close()


def _proyecto(moneda='Soles'):
    c = d.get_db()
    pid = c.execute(
        "INSERT INTO proyectos (nombre, jornada_laboral, plazo, gf_pct,"
        " utilidad_pct, igv_pct, moneda, estado)"
        " VALUES ('ZZ fórmulas',8,60,10,5,18,?,'elaboracion')", (moneda,)).lastrowid
    ops.insertar_titulo(c, pid, '01', 'ESTRUCTURAS', None)
    p = ops.insertar_partida(c, pid, '01.01', 'ZZ ZAPATAS', 'm3', None)
    ops.guardar_planilla(c, p, [dict(descripcion='Z-1', n_elementos=1, largo=1.0)])
    c.commit()
    c.close()
    return pid, p


def _vista(pid):
    from views.proyecto_view import ProyectoView
    from models.usuario import Usuario
    v = ProyectoView(pid, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _VIVAS.append(v)
    QApplication.processEvents()
    return v


@pytest.mark.parametrize('texto, valor', [
    ('2+3', 5), ('=2*1.5', 3), ('(3.20-0.25)*2', 5.9), ('2x3', 6),
    ('4/2', 2), ('-1+3', 2), ('2 + 3 * 2', 8),
])
def test_evaluar_formula(texto, valor):
    assert es_formula(texto)
    assert evaluar_formula(texto) == pytest.approx(valor)


@pytest.mark.parametrize('texto', ['12', '-5', '1,234.56', '0.125', '', 'abc'])
def test_un_numero_no_es_formula(texto):
    assert not es_formula(texto)


def test_coma_decimal_segun_la_moneda():
    # En euros la coma es el decimal: «2,5*2» = 5.
    assert evaluar_formula('2,5*2', 'Euros') == pytest.approx(5)


@pytest.mark.parametrize('texto', ['3/0', '(2+3', '2+*3'])
def test_una_cuenta_rota_no_da_numero(texto):
    assert evaluar_formula(texto) is None


def test_panel_de_metrados_resuelve_la_cuenta():
    pid, p = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    v._cargar_metrados_auto(p)
    v.tbl_met.item(0, 4).setText('2+3')          # Largo
    assert v.tbl_met.item(0, 4).text() == '5'
    assert _sql("SELECT largo, parcial FROM metrados_detalle WHERE partida_id=?",
                p) == [(5.0, 5.0)]
    assert _sql("SELECT metrado FROM partidas WHERE id=?", p)[0][0] == 5.0


def test_panel_una_cuenta_rota_vacia_la_celda():
    pid, p = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    v._cargar_metrados_auto(p)
    v.tbl_met.item(0, 4).setText('3/0')
    assert v.tbl_met.item(0, 4).text() == ''
    assert _sql("SELECT largo FROM metrados_detalle WHERE partida_id=?",
                p) == [(None,)]


def test_hoja_de_metrados_resuelve_la_cuenta():
    pid, p = _proyecto()
    v = _vista(pid)
    v._ir_metrados()
    QApplication.processEvents()
    mv = v._metrados_view
    mv.cargar()
    r = mv._dim_rows_of(p)[0]
    mv.tbl.item(r, 6).setText('(1.5+0.5)*2')     # Largo
    assert float(mv.tbl.item(r, 6).text()) == 4
    assert _sql("SELECT largo, parcial FROM metrados_detalle WHERE partida_id=?",
                p) == [(4.0, 4.0)]
