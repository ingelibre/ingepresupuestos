# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Las partidas de los reportes salen agrupadas por sub-presupuesto.

Cada sub numera desde 01, y `calcular_totales` las devolvía `ORDER BY item`:
el Presupuesto (y ACU, Metrados, cronogramas, Excel…) ponían las cabeceras
de todos los subs arriba y después las partidas de todos mezcladas
(«01.01 del Principal, 01.01 de ACTIVIDAD 1, 01.01 de ACTIVIDAD 2…»).
LLAMKASUN (396) del seed tiene tres subs que numeran desde 01.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import core.database as d                                           # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
PID = 396


def setup_module():
    fd, ruta = tempfile.mkstemp(suffix='_orden_subs.db')
    os.close(fd)
    shutil.copy(SEED, ruta)
    d.DB_PATH = ruta
    d.init_db()


def test_calcular_totales_agrupa_por_sub_en_orden_de_pestana():
    items, _ = d.calcular_totales(PID)
    subs = [e['partida']['sub_presupuesto_id'] for e in items]
    bloques = [s for i, s in enumerate(subs) if i == 0 or s != subs[i - 1]]
    conn = d.get_db()
    orden = [r[0] for r in conn.execute(
        "SELECT id FROM sub_presupuestos WHERE proyecto_id=? ORDER BY orden, id",
        (PID,))]
    conn.close()
    assert bloques == [None] + orden, bloques[:10]
    # Dentro de cada sub, por ítem
    for s in bloques:
        its = [e['partida']['item'] for e in items
               if e['partida']['sub_presupuesto_id'] == s]
        assert its == sorted(its)


def test_el_pdf_del_presupuesto_no_mezcla_los_subs(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from pypdf import PdfReader
    from core import pdf_reports as pr
    ruta = str(tmp_path / 'p.pdf')
    pr.generar_pdf_archivo('presupuesto', PID, ruta, with_cover=False)
    texto = ' '.join(p.extract_text() for p in PdfReader(ruta).pages)
    texto = ' '.join(texto.split())
    # La cabecera de ACTIVIDAD 1 va DESPUÉS de la última partida del
    # Principal (54.03), no pegada a la del Principal al principio.
    a1 = texto.find('CTIVIDAD 1')          # la 1.ª letra va en otro trazo
    assert a1 > texto.find('54.03') > 0, (a1, texto.find('54.03'))


def test_el_excel_de_acu_y_metrados_no_mezcla_los_subs():
    """Las hojas de ACU y de metrados del Excel tenían su propio
    `ORDER BY item`: los «01.01» de los tres subs salían seguidos."""
    import io
    import re
    import openpyxl
    from core import exporter as x

    def codigos(datos):
        datos = datos.getvalue() if hasattr(datos, 'getvalue') else datos
        wb = openpyxl.load_workbook(io.BytesIO(datos))
        out = []
        for ws in wb.worksheets:
            for fila in ws.iter_rows(values_only=True):
                for v in fila:
                    m = re.match(r'^(\d\d(?:\.\d\d)+)\s+[A-ZÁÉÍÓÚÑ]', str(v or ''))
                    if m:
                        out.append(m.group(1))
                        break
        return out

    for nombre in ('acus', 'metrados'):
        r = getattr(x, 'exportar_' + nombre)(PID)
        cods = codigos(r[0] if isinstance(r, tuple) else r)
        assert cods, nombre
        # Agrupado por sub = el código vuelve a empezar como mucho 2 veces
        # (al pasar a ACTIVIDAD 1 y a ACTIVIDAD 2) por hoja.
        vueltas = sum(1 for a, b in zip(cods, cods[1:]) if b <= a)
        assert vueltas <= 4, (nombre, vueltas)
