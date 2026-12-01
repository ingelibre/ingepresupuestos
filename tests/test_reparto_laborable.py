# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Valorizado por días laborables: opción del proyecto, apagada por defecto.

El CPM cuenta la duración en días laborables, pero el valorizado repartía el
monto entre los días calendario de la barra. Con `reparto_laborable` cada
día laborable recibe la misma parte y los domingos y feriados, nada.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from core.cronograma import distribuir_ventanas, ventanas_periodos   # noqa: E402

# 2026-06-01 es lunes: el día 7 es domingo.
PROY = {'fecha_inicio': '2026-06-01', 'salta_no_laborables': 1, 'feriados': ''}


def test_apagada_reparte_como_siempre():
    v = ventanas_periodos(PROY, 14, 7)
    assert v.no_laborables is None
    # 7 días laborables desde el lunes: la barra va del 1 al 8, pero el
    # reparto calendario solo mira 1..7.
    assert distribuir_ventanas('', 1, 7, 700, v) == pytest.approx([700, 0])


def test_encendida_salta_el_domingo():
    v = ventanas_periodos({**PROY, 'reparto_laborable': 1}, 14, 7)
    assert 7 in v.no_laborables
    # Lunes a sábado en la semana 1, el lunes siguiente en la 2.
    assert distribuir_ventanas('', 1, 7, 700, v) == pytest.approx([600, 100])


def test_el_total_no_cambia():
    v = ventanas_periodos({**PROY, 'reparto_laborable': 1,
                           'feriados': '2026-06-29'}, 90, 30)
    for ini, dur in ((1, 20), (5, 45), (28, 3)):
        assert sum(distribuir_ventanas('', ini, dur, 1234.5, v)) == pytest.approx(1234.5)


def test_feriado_no_recibe_monto():
    v = ventanas_periodos({**PROY, 'reparto_laborable': 1,
                           'feriados': '2026-06-02'}, 14, 7)
    # Día 2 feriado y día 7 domingo: 5 laborables en la semana 1, 2 en la 2.
    assert distribuir_ventanas('', 1, 7, 700, v) == pytest.approx([500, 200])


def test_con_segmentos():
    v = ventanas_periodos({**PROY, 'reparto_laborable': 1}, 21, 7)
    segs = '[{"inicio_dia": 1, "duracion": 3}, {"inicio_dia": 15, "duracion": 3}]'
    assert distribuir_ventanas(segs, 1, 6, 600, v) == pytest.approx([300, 0, 300])


def test_sin_saltar_no_laborables_es_el_calendario():
    v = ventanas_periodos({**PROY, 'reparto_laborable': 1,
                           'salta_no_laborables': 0}, 14, 7)
    assert distribuir_ventanas('', 1, 7, 700, v) == pytest.approx([700, 0])


def test_corte_fin_de_mes_tambien():
    v = ventanas_periodos({**PROY, 'reparto_laborable': 1, 'corte_mes': 'cal'},
                          60, 30)
    assert v.no_laborables is not None
    assert sum(distribuir_ventanas('', 20, 20, 100, v)) == pytest.approx(100)
