# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""CPM y distribución por períodos del cronograma (sin Qt ni BD).

Corre con:  venv/bin/python3 -m pytest -q tests/test_cronograma_cpm.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from core.cronograma import (cpm, distribuir_periodos, numerar_filas,  # noqa: E402
                             parse_predecesoras)
from core.curva_s import _distribuir_ventanas                          # noqa: E402

# #1 proyecto · #2 inicio · #3 cabecera del sub · #4 título · #5 A · #6 B
PARTIDAS = [
    {'id': 10, 'item': '01', 'es_titulo': 1, 'sub_presupuesto_id': None},
    {'id': 11, 'item': '01.01', 'es_titulo': 0, 'sub_presupuesto_id': None},
    {'id': 12, 'item': '01.02', 'es_titulo': 0, 'sub_presupuesto_id': None},
]


def _inv():
    return {v: k for k, v in numerar_filas(PARTIDAS).items()}


def test_el_desfase_acepta_la_d_de_dias_como_dice_el_manual():
    """El manual (cronograma/gantt.md) pone de ejemplo «5FC+3d». Se
    descartaba en silencio: la dependencia no existía y el aviso decía que
    la fila 5 no existe."""
    for txt in ('5FC+3d', '5FC+3 días', '5FC+3dias', '5+3d', '5FC + 3 d'):
        r = parse_predecesoras(txt, _inv(), {})
        assert r == [{'pid': 11, 'tipo': 'FS', 'lag': 3.0, 'pct': 0,
                      'tgt_pct': 0}], (txt, r)
    assert parse_predecesoras('5CC-2d', _inv(), {})[0]['lag'] == -2.0
    # Lo de siempre no cambia
    assert parse_predecesoras('5FC+50%', _inv(), {})[0]['pct'] == 50.0
    assert parse_predecesoras('5FC+3', _inv(), {})[0]['lag'] == 3.0

    cm = {11: {'duracion': 5}, 12: {'duracion': 3, 'predecesoras': '5FC+3d'}}
    t = cpm(cm, PARTIDAS, 0, set())
    assert (t[12]['ES'], t[12]['EF']) == (9, 11)


def test_los_segmentos_se_corren_con_la_tarea_al_distribuir():
    """Una tarea dividida que una predecesora empuja: el Gantt corre los
    segmentos al ES del CPM; el valorizado y la Curva S dejaban el dinero en
    los días en que se dividió."""
    segs = json.dumps([{'inicio_dia': 1, 'duracion': 2},
                       {'inicio_dia': 5, 'duracion': 3}])
    cm = {11: {'duracion': 7},
          12: {'duracion': 7, 'inicio_dia': 1, 'segmentos': segs,
               'predecesoras': '5'}}
    es = cpm(cm, PARTIDAS, 0, set())[12]['ES']
    assert es == 8
    # Semana 1 = días 1-7, semana 2 = 8-14, semana 3 = 15-21. Segmentos
    # corridos: días 8-9 y 12-14 → todo en la semana 2.
    vent = [(1, 7), (8, 14), (15, 21)]
    assert _distribuir_ventanas(segs, es, 7, 700.0, vent) == [0.0, 700.0, 0.0]
    assert distribuir_periodos(segs, es, 7, 700.0, 3, 7) == [0.0, 700.0, 0.0]
    # Sin empujar (ES = inicio del primer segmento) queda donde estaba.
    assert _distribuir_ventanas(segs, 1, 7, 500.0, vent) == [500.0, 0.0, 0.0]


def test_un_titulo_como_predecesora_solo_abarca_su_sub_presupuesto():
    """Cada sub numera desde 01: el título «01» del Principal tomaba como
    hijas también las «01.xx» de los otros subs, y su sucesora esperaba a
    que terminaran."""
    partidas = [
        {'id': 1, 'item': '01', 'es_titulo': 1, 'sub_presupuesto_id': None},
        {'id': 2, 'item': '01.01', 'es_titulo': 0, 'sub_presupuesto_id': None},
        {'id': 3, 'item': '02', 'es_titulo': 0, 'sub_presupuesto_id': None},
        {'id': 4, 'item': '01', 'es_titulo': 1, 'sub_presupuesto_id': 7},
        {'id': 5, 'item': '01.01', 'es_titulo': 0, 'sub_presupuesto_id': 7},
    ]
    rn = numerar_filas(partidas)          # título 01 del Principal = #4
    cm = {2: {'duracion': 3}, 5: {'duracion': 20},
          3: {'duracion': 2, 'predecesoras': str(rn[1])}}
    t = cpm(cm, partidas, 0, set())
    assert t[3]['ES'] == 4, t[3]


def test_un_ciclo_de_predecesoras_no_dispara_las_fechas():
    """A→B→A (o una numeración corrida que lo forma) no convergía: el CPM
    empujaba las fechas en cada vuelta y terminaba con miles de días. Los
    vínculos del ciclo se ignoran; los demás siguen valiendo."""
    partidas = [
        {'id': 1, 'item': '01', 'es_titulo': 0, 'sub_presupuesto_id': None},
        {'id': 2, 'item': '02', 'es_titulo': 0, 'sub_presupuesto_id': None},
        {'id': 3, 'item': '03', 'es_titulo': 0, 'sub_presupuesto_id': None},
        {'id': 4, 'item': '04', 'es_titulo': 0, 'sub_presupuesto_id': None},
    ]
    rn = numerar_filas(partidas)
    cm = {1: {'duracion': 5, 'predecesoras': str(rn[2])},
          2: {'duracion': 5, 'predecesoras': str(rn[1])},
          3: {'duracion': 2, 'predecesoras': str(rn[3])},       # de sí misma
          4: {'duracion': 3, 'predecesoras': str(rn[2])}}       # fuera del ciclo
    t = cpm(cm, partidas, 0, set())
    assert max(x['EF'] for x in t.values()) <= 10, {k: v['EF'] for k, v in t.items()}
    assert t[4]['ES'] == t[2]['EF'] + 1
    assert (t[3]['ES'], t[3]['EF']) == (1, 2)
