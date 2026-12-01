# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""El pie de presupuesto respeta el candado del estado.

Hasta la 3.2.8 solo el detalle de gastos generales preguntaba: en un
proyecto en revisión se podían cambiar los %, los nombres, el monto fijo,
el nombre del total, activar o borrar líneas y pasar un rubro a monto
manual. Ahora el pie se ve igual pero bloqueado, y los handlers repiten
el guard.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import (QApplication, QCheckBox, QLineEdit,   # noqa: E402
                               QMessageBox, QPushButton, QTableWidget,
                               QAbstractItemView)

_app = QApplication.instance() or QApplication([])

import core.database as d                                     # noqa: E402
from models.usuario import Usuario                            # noqa: E402

PID = 397
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')


@pytest.fixture(autouse=True)
def bd(tmp_path, monkeypatch):
    db = tmp_path / 'p.db'
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', str(db))
    d.init_db()
    avisos = []
    monkeypatch.setattr(QMessageBox, 'information',
                        staticmethod(lambda *a, **k: avisos.append(a[1:3])))
    yield avisos


def _foto():
    conn = d.get_db()
    try:
        return (
            [tuple(r) for r in conn.execute(
                "SELECT codigo, nombre, pct, activo, orden, tipo, destacado"
                " FROM pie_rubros WHERE proyecto_id=? ORDER BY orden", (PID,))],
            [tuple(r) for r in conn.execute(
                "SELECT rubro, tipo, descripcion, cantidad, precio, orden"
                " FROM gastos_generales WHERE proyecto_id=? ORDER BY id", (PID,))],
            conn.execute("SELECT total_nombre FROM proyectos WHERE id=?",
                         (PID,)).fetchone()[0],
        )
    finally:
        conn.close()


def _vista_en_pie(estado):
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado=? WHERE id=?", (estado, PID))
    conn.commit(); conn.close()
    from views.proyecto_view import ProyectoView
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._root_stack.setCurrentIndex(1)
    v.cargar_pie()
    _app.processEvents()
    return v, v._root_stack.widget(1)


def _visibles(pagina, tipo):
    return [w for w in pagina.findChildren(tipo) if not w.isHidden()]


@pytest.mark.parametrize('estado', ['revision', 'aprobado', 'ejecutado'])
def test_el_pie_se_ve_bloqueado(estado):
    v, pag = _vista_en_pie(estado)
    assert not v._ed_pie
    eds = _visibles(pag, QLineEdit)
    assert eds and all(e.isReadOnly() for e in eds)
    assert all(not c.isEnabled() for c in pag.findChildren(QCheckBox))
    textos = {b.text() for b in _visibles(pag, QPushButton) if b.isEnabled()}
    for prohibido in ("+ Ítem", "+ Grupo", "×", "% CD", "Separador", "Monto fijo",
                      "Con detalle", "Monto manual"):
        assert prohibido not in textos, prohibido
    for t in pag.findChildren(QTableWidget):
        assert t.editTriggers() == QAbstractItemView.NoEditTriggers
        assert t.dragDropMode() == QAbstractItemView.NoDragDrop


def test_escribir_en_el_pie_bloqueado_no_cambia_la_base():
    v, pag = _vista_en_pie('revision')
    antes = _foto()
    for e in _visibles(pag, QLineEdit):
        e.setText("99")
        e.editingFinished.emit()
    for c in pag.findChildren(QCheckBox):
        c.setChecked(not c.isChecked())
    for b in pag.findChildren(QPushButton):
        if b.text() in ("Con detalle", "Monto manual", "☆", "★"):
            b.clicked.emit()
    _app.processEvents()
    assert _foto() == antes


def test_en_elaboracion_el_pie_sigue_editable():
    v, pag = _vista_en_pie('elaboracion')
    assert v._ed_pie
    eds = _visibles(pag, QLineEdit)
    assert eds and not any(e.isReadOnly() for e in eds)
    textos = {b.text() for b in _visibles(pag, QPushButton)}
    assert "+ Ítem" in textos and "Separador" in textos
    antes = _foto()
    v.inp_total_nombre.setText("COSTO DE INVERSIÓN")
    v.inp_total_nombre.editingFinished.emit()
    assert _foto()[2] == "COSTO DE INVERSIÓN" != antes[2]


# ── Ronda visual 3.2.10: botones que parecían activos en solo lectura ──────

@pytest.mark.parametrize('estado, activo', [('revision', False),
                                            ('elaboracion', True)])
def test_ajustar_a_un_importe_se_apaga_en_solo_lectura(estado, activo):
    v, _pag = _vista_en_pie(estado)
    assert v._btn_ajuste_pie.isEnabled() is activo


@pytest.mark.parametrize('estado, activo', [('ejecutado', False),
                                            ('elaboracion', True)])
def test_ia_y_guardar_de_specs_y_memoria_se_apagan(estado, activo):
    v, _pag = _vista_en_pie(estado)
    v._aplicar_modo_solo_lectura()
    botones = list(v._spec_acciones) + list(getattr(v, '_mem_acciones', []))
    assert len(v._spec_acciones) == 3
    assert all(b.isEnabled() is activo for b in botones)
