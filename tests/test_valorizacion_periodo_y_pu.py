# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Valorizaciones: períodos que no se cruzan y PU congelado al cerrar.

Hasta la 3.2.8 se podían crear dos valorizaciones que compartían días (el
avance de esos días se contaba dos veces), y una valorización cerrada
cambiaba de monto si después se tocaba el PU de una partida.

BD temporal limpia; nunca la BD activa.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import core.database as d                                     # noqa: E402
import core.valorizacion as V                                 # noqa: E402


@pytest.fixture
def obra(tmp_path, monkeypatch):
    monkeypatch.setattr(d, 'DB_PATH', str(tmp_path / 'v.db'))
    d.init_db()
    conn = d.get_db()
    pid = conn.execute("INSERT INTO proyectos (nombre, estado)"
                       " VALUES ('OBRA','ejecutado')").lastrowid
    conn.execute("INSERT INTO partidas (proyecto_id, item, descripcion, unidad,"
                 " metrado, precio_unitario, nivel, es_titulo)"
                 " VALUES (?, '01', 'OBRAS', '', 0, 0, 1, 1)", (pid,))
    part = conn.execute(
        "INSERT INTO partidas (proyecto_id, item, descripcion, unidad, metrado,"
        " precio_unitario, nivel, es_titulo)"
        " VALUES (?, '01.01', 'EXCAVACIÓN', 'm3', 100, 50, 2, 0)", (pid,)).lastrowid
    conn.commit()
    conn.close()
    return pid, part


def _pu(part, pu):
    conn = d.get_db()
    conn.execute("UPDATE partidas SET precio_unitario=? WHERE id=?", (pu, part))
    conn.commit()
    conn.close()


def _excav(vid):
    filas, _ = V.get_valorizacion_detalle(vid)
    return next(f for f in filas if f['item'] == '01.01')


# ── Períodos ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('desde, hasta', [
    ('2026-03-15', '2026-04-15'),   # empieza dentro
    ('2026-02-15', '2026-03-01'),   # termina el primer día
    ('2026-03-31', '2026-04-30'),   # empieza el último día
    ('2026-02-01', '2026-05-01'),   # la envuelve
])
def test_no_se_crea_una_valorizacion_que_se_cruza(obra, desde, hasta):
    pid, _ = obra
    V.crear_valorizacion(pid, '2026-03-01', '2026-03-31')
    with pytest.raises(V.PeriodoInvalido, match='N°1'):
        V.crear_valorizacion(pid, desde, hasta)
    assert len(V.listar_valorizaciones(pid)) == 1


def test_periodos_contiguos_si(obra):
    pid, _ = obra
    V.crear_valorizacion(pid, '2026-03-01', '2026-03-31')
    V.crear_valorizacion(pid, '2026-04-01', '2026-04-30')
    assert len(V.listar_valorizaciones(pid)) == 2


def test_editar_el_periodo_tampoco_puede_cruzarse(obra):
    pid, _ = obra
    v1 = V.crear_valorizacion(pid, '2026-03-01', '2026-03-31')
    v2 = V.crear_valorizacion(pid, '2026-04-01', '2026-04-30')
    with pytest.raises(V.PeriodoInvalido):
        V.set_periodo(v2, '2026-03-20', '2026-04-30')
    assert V.get_valorizacion(v2)['periodo_desde'] == '2026-04-01'
    # Su propio período no cuenta como cruce.
    assert V.set_periodo(v1, '2026-03-02', '2026-03-31')


def test_fechas_al_reves(obra):
    pid, _ = obra
    with pytest.raises(V.PeriodoInvalido):
        V.crear_valorizacion(pid, '2026-03-31', '2026-03-01')


# ── PU congelado ────────────────────────────────────────────────────────────

def test_la_valorizacion_cerrada_no_cambia_si_cambia_el_pu(obra):
    pid, part = obra
    v1 = V.crear_valorizacion(pid, '2026-03-01', '2026-03-31')
    V.set_metrado_ejecutado(v1, part, 10)
    V.cerrar_valorizacion(v1)
    assert _excav(v1)['act_val'] == 500
    _pu(part, 80)
    f = _excav(v1)
    assert f['act_val'] == 500 and f['precio_unitario'] == 50
    # La siguiente arrastra lo cerrado como «anterior» con su PU…
    v2 = V.crear_valorizacion(pid, '2026-04-01', '2026-04-30')
    V.set_metrado_ejecutado(v2, part, 5)
    f = _excav(v2)
    assert f['ant_val'] == 500
    # …y valoriza lo suyo, abierto, con el PU vigente.
    assert f['act_val'] == 400 and f['acu_val'] == 900


def test_reabrir_vuelve_al_pu_vigente(obra):
    pid, part = obra
    v1 = V.crear_valorizacion(pid, '2026-03-01', '2026-03-31')
    V.set_metrado_ejecutado(v1, part, 10)
    V.cerrar_valorizacion(v1)
    _pu(part, 80)
    V.reabrir_valorizacion(v1)
    assert _excav(v1)['act_val'] == 800
    V.cerrar_valorizacion(v1)
    _pu(part, 10)
    assert _excav(v1)['act_val'] == 800


def test_las_cerradas_de_antes_se_congelan_al_actualizar(obra):
    pid, part = obra
    v1 = V.crear_valorizacion(pid, '2026-03-01', '2026-03-31')
    V.set_metrado_ejecutado(v1, part, 10)
    conn = d.get_db()
    # Como quedaba en la 3.2.8: cerrada sin PU guardado.
    conn.execute("UPDATE valorizaciones SET estado='cerrada' WHERE id=?", (v1,))
    conn.execute("DELETE FROM configuracion WHERE clave='val_pu_congelado'")
    conn.commit()
    conn.close()
    d.init_db()
    _pu(part, 80)
    assert _excav(v1)['act_val'] == 500
