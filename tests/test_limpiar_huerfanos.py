# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Los datos que dejaron los proyectos borrados hasta la 3.2.8 se limpian.

El menú de la tarjeta en Inicio borraba el proyecto con una conexión sin
`PRAGMA foreign_keys`: partidas, ACU, pie, valorizaciones… quedaban en la
base sin dueño. `init_db` los quita una vez y no toca a los demás.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import core.database as d                                     # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
BORRADO, VIVO = 396, 397


@pytest.fixture
def db(tmp_path, monkeypatch):
    ruta = tmp_path / 'p.db'
    shutil.copy(SEED, ruta)
    monkeypatch.setattr(d, 'DB_PATH', str(ruta))
    d.init_db()
    return str(ruta)


def _borrar_como_la_tarjeta(ruta, pid):
    """Como lo hacía Inicio hasta la 3.2.8: sin foreign_keys."""
    c = sqlite3.connect(ruta)
    c.execute("DELETE FROM proyectos WHERE id=?", (pid,))
    c.commit()
    c.close()


def _huerfanos(ruta):
    c = sqlite3.connect(ruta)
    try:
        return c.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        c.close()


def _foto_vivo():
    _, tot = d.calcular_totales(VIVO)
    conn = d.get_db()
    n = {t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE proyecto_id=?",
                         (VIVO,)).fetchone()[0]
         for t in ('partidas', 'pie_rubros', 'gastos_generales')}
    n['acu'] = conn.execute(
        "SELECT COUNT(*) FROM acu_items a JOIN partidas p ON p.id=a.partida_id"
        " WHERE p.proyecto_id=?", (VIVO,)).fetchone()[0]
    conn.close()
    return round(tot['total'], 2), n


def test_el_borrado_viejo_deja_huerfanos_y_la_limpieza_los_quita(db):
    antes = _foto_vivo()
    _borrar_como_la_tarjeta(db, BORRADO)
    assert _huerfanos(db), "el escenario debe reproducir el bug"
    conn = d.get_db()
    quitados = d.limpiar_huerfanos(conn)
    conn.commit()
    conn.close()
    # Los insumos de ACU caen en cascada al borrar sus partidas.
    assert quitados.get('partidas', 0) > 900
    assert _huerfanos(db) == []
    assert _foto_vivo() == antes


def test_init_db_limpia_una_sola_vez(db):
    _borrar_como_la_tarjeta(db, BORRADO)
    conn = d.get_db()
    conn.execute("DELETE FROM configuracion WHERE clave='huerfanos_limpios'")
    conn.commit()
    conn.close()
    d.init_db()
    assert _huerfanos(db) == []
    # Con la bandera puesta no vuelve a recorrer la base.
    llamadas = []
    orig = d.limpiar_huerfanos
    d.limpiar_huerfanos = lambda c: llamadas.append(1) or orig(c)
    try:
        d.init_db()
    finally:
        d.limpiar_huerfanos = orig
    assert llamadas == []


def test_una_base_sana_no_cambia(db):
    antes = _foto_vivo()
    conn = d.get_db()
    assert d.limpiar_huerfanos(conn) == {}
    conn.close()
    assert _foto_vivo() == antes
