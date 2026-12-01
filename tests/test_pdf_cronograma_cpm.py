# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Los cronogramas en HTML de `pdf_reports` usan las fechas del CPM.

El «Cronograma — Diagrama Gantt» y la «Curva S» de `pdf_reports` (Exportar →
PDF, el MCP, el Completo de un solo HTML) leían el `inicio_dia` guardado:
todas las tareas empezaban el día 1 aunque tuvieran predecesoras, y la
Curva S cortaba en el plazo. El valorizado sí corría el CPM, pero sobre la
lista del reporte, cuya numeración no es la del Gantt.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication                          # noqa: E402

import core.database as d                                           # noqa: E402

_app = QApplication.instance() or QApplication([])
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')


def _proyecto():
    fd, ruta = tempfile.mkstemp(suffix='_pdf_crono.db')
    os.close(fd)
    shutil.copy(SEED, ruta)
    d.DB_PATH = ruta
    d.init_db()
    conn = d.get_db()
    pid = conn.execute("INSERT INTO proyectos (nombre, plazo, fecha_inicio, "
                       "salta_no_laborables) VALUES ('Crono', 10, '2026-06-01', 0)"
                       ).lastrowid
    sub = conn.execute("INSERT INTO sub_presupuestos (proyecto_id, nombre, orden) "
                       "VALUES (?, 'Otro', 1)", (pid,)).lastrowid
    ids = {}
    for item, sid, tit in [('01', None, 1), ('01.01', None, 0), ('01.02', None, 0),
                           ('01', sub, 1), ('01.01', sub, 0)]:
        ids[(item, sid)] = conn.execute(
            "INSERT INTO partidas (proyecto_id, sub_presupuesto_id, item, descripcion,"
            " unidad, metrado, precio_unitario, nivel, es_titulo) "
            "VALUES (?,?,?,?,'m2',10,10,?,?)",
            (pid, sid, item, f'P{item}{sid or ""}', item.count('.') + 1, tit)).lastrowid
    # #1 proy #2 inicio #3 sub #4 01 #5 A #6 B #7 sub #8 01 #9 C
    for part, dur, pred in [(ids[('01.01', None)], 5, ''),
                            (ids[('01.02', None)], 4, '5'),
                            (ids[('01.01', sub)], 10, '6')]:
        conn.execute("INSERT INTO cronograma_partidas (partida_id, duracion, "
                     "inicio_dia, predecesoras) VALUES (?,?,1,?)", (part, dur, pred))
    conn.commit()
    conn.close()
    return pid


def test_gantt_y_curva_s_del_pdf_siguen_al_cpm():
    from core import pdf_reports as pr
    pid = _proyecto()
    proy = pr._proyecto_info(pid)
    items, _ = d.calcular_totales(pid)
    html = pr._html_cronograma(pid, proy, items)
    # B empieza el 6 y termina el 9; C (tras B) del 10 al 19
    assert '<td class="r">6</td><td class="r">9</td>' in html
    assert '<td class="r">10</td><td class="r">19</td>' in html
    # La Curva S llega al 100 % aunque C termine después del plazo (10 días)
    curva = pr._html_cronograma_curva_s(pid, proy, items, escala='semana')
    assert '<td class="c">S3</td>' in curva
    assert curva.rstrip().endswith('100.00%</td></tr></tbody></table>')
