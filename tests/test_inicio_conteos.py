# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Inicio: los conteos de la barra de portafolios siguen a los proyectos.

Crear, copiar, borrar o importar un proyecto solo llamaba a
`cargar_proyectos`; la barra («Todos · N», «Sin clasificar · N») se quedaba
con el número de antes hasta tocar un portafolio.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QPushButton       # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                     # noqa: E402
from models.usuario import Usuario                            # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')


@pytest.fixture(autouse=True)
def bd(tmp_path, monkeypatch):
    db = tmp_path / 'p.db'
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', str(db))
    d.init_db()
    yield db


def sql(q, *p):
    conn = d.get_db()
    r = [dict(x) for x in conn.execute(q, p).fetchall()]
    conn.commit()
    conn.close()
    return r


def _tags(dv) -> list[str]:
    hl = dv._portafolios_hl
    return [' '.join(hl.itemAt(i).widget().text().split())
            for i in range(hl.count())
            if isinstance(hl.itemAt(i).widget(), QPushButton)]


def _vista():
    from views.dashboard_view import DashboardView
    return DashboardView(Usuario(id=1, nombre="t", rol="admin"))


def test_todos_cuenta_el_proyecto_recien_creado():
    dv = _vista()
    n = sql("SELECT COUNT(*) n FROM proyectos")[0]['n']
    assert f"Todos · {n}" in _tags(dv)
    sql("INSERT INTO proyectos (nombre, estado) VALUES ('nuevo','elaboracion')")
    dv.cargar_proyectos()
    assert f"Todos · {n + 1}" in _tags(dv)
    assert "Sin clasificar · 1" in _tags(dv)


def test_todos_descuenta_el_proyecto_borrado():
    dv = _vista()
    n = sql("SELECT COUNT(*) n FROM proyectos")[0]['n']
    pid = sql("SELECT id FROM proyectos ORDER BY id LIMIT 1")[0]['id']
    sql("DELETE FROM proyectos WHERE id=?", pid)
    dv.cargar_proyectos()
    assert f"Todos · {n - 1}" in _tags(dv)


def test_buscar_no_reconstruye_la_barra():
    dv = _vista()
    antes = dv._portafolios_hl.itemAt(0).widget()
    dv.inp_buscar.setText("plaza")
    assert dv._portafolios_hl.itemAt(0).widget() is antes
