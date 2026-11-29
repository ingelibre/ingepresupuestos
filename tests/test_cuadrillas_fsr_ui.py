# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Cuadrillas con FSR (issue #76): la pestaña del selector y sus diálogos.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest                                                       # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog                 # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                           # noqa: E402
from core import cuadrillas as CQ                                   # noqa: E402
from test_cuadrillas_fsr import COSTO_CUADRILLA, conn               # noqa: E402,F401
from views import cuadrillas_tab as T                               # noqa: E402


def _proyecto(c):
    pid = c.execute("INSERT INTO proyectos (nombre, jornada_laboral, plazo, moneda)"
                    " VALUES ('ZZ ui', 8, 60, 'MXN')").lastrowid
    part = c.execute("INSERT INTO partidas (proyecto_id, item, descripcion, unidad,"
                     " metrado, nivel, es_titulo, rendimiento)"
                     " VALUES (?, '01', 'ZZ APU', 'm3', 10, 1, 0, 4)", (pid,)).lastrowid
    c.commit()
    return pid, part


def test_alta_por_dialogos_y_agregar_al_acu(conn, monkeypatch):     # noqa: F811
    pid, part = _proyecto(conn)
    ids = {}
    for sn in (600, 480, 750):
        dlg = T.CategoriaDialog(pid)
        dlg.inp_desc.setText(f'ZZ CAT {sn}')
        dlg.inp_sn.setText(str(sn))
        assert '1.7' in dlg.lbl_calc.text()          # vista previa del FSR
        dlg._guardar()
        assert dlg.result() == QDialog.Accepted
        ids[sn] = dlg.cat_id
    dlg = T.CuadrillaDialog(pid)
    dlg.inp_desc.setText('ZZ CUADRILLA')
    for r, c in enumerate(dlg._cats):
        sn = next(k for k, v in ids.items() if v == c['id'])
        dlg.tbl.item(r, 2).setText({600: '1', 480: '1', 750: '0.1'}[sn])
    assert '2,007.90' in dlg.lbl_total.text()
    dlg._guardar()
    assert dlg.result() == QDialog.Accepted
    conn.commit()
    assert conn.execute("SELECT costo FROM cuadrillas WHERE id=?",
                        (dlg.cuad_id,)).fetchone()[0] == pytest.approx(COSTO_CUADRILLA)

    tab = T.CuadrillasTab(part, pid)
    assert tab.tbl.rowCount() == 4
    fila = [f[:2] for f in tab._filas].index(('cuad', dlg.cuad_id))
    tab.tbl.selectRow(fila)
    assert tab.agregar() == ''
    c2 = d.get_db()
    it = c2.execute("SELECT cuadrilla, cantidad, precio FROM acu_items WHERE partida_id=?",
                    (part,)).fetchone()
    assert (it['cuadrilla'], it['cantidad']) == (1, 0.25)
    assert it['precio'] == pytest.approx(COSTO_CUADRILLA)
    assert c2.execute("SELECT precio_unitario FROM partidas WHERE id=?",
                      (part,)).fetchone()[0] == pytest.approx(501.98)
    c2.close()

    # Desglose: el texto trae la fórmula y el FSR del oficial.
    assert '1.73460510' in T.texto_desglose(CQ.desglose(conn, ids[600]), 'x', 600)


def test_parametros_se_leen_y_validan(conn):                        # noqa: F811
    pid, _part = _proyecto(conn)
    dlg = T.ParametrosFSRDialog(pid)
    p = dlg.parametros()
    assert p.riesgo_trabajo == pytest.approx(0.0758875)
    assert p.ceav[-1] == [25, pytest.approx(0.07513)]
    dlg._inp['riesgo_trabajo'][0].setText('0.5')
    dlg._guardar()
    assert dlg.result() == QDialog.Accepted
    c2 = d.get_db()
    assert CQ.parametros(c2, pid).riesgo_trabajo == pytest.approx(0.005)
    c2.close()
    dlg = T.ParametrosFSRDialog(pid)
    dlg._inp['descansos'][0].setText('400')
    dlg._guardar()
    assert dlg.lbl_error.text() and dlg.result() != QDialog.Accepted
