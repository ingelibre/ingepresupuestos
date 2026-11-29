"""Issue #73: la obra y el sub-presupuesto en el encabezado de cada hoja.

Con un solo sub-presupuesto sale su nombre (el campo del proyecto) en todas
las hojas; con varios, el de la parte del reporte que ocupa la hoja.
"""
import os
import shutil
import sys
import tempfile

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, '..'))

from PySide6.QtCore import QSizeF                                 # noqa: E402
from PySide6.QtGui import QTextDocument                           # noqa: E402
from PySide6.QtWidgets import QApplication                        # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                         # noqa: E402

_fd, _tmpdb = tempfile.mkstemp(suffix='_encabezado_test.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.pdf_reports as pr                                     # noqa: E402


def _proyecto(subs: int) -> int:
    conn = d.get_db()
    pid = conn.execute(
        "INSERT INTO proyectos (nombre, sub_presupuesto, moneda) VALUES "
        "('OBRA DE PRUEBA DEL ENCABEZADO', 'ESTRUCTURAS', 'Soles')").lastrowid
    rec = conn.execute("SELECT id FROM recursos WHERE tipo='MAT' LIMIT 1").fetchone()[0]
    sub_ids = [None] + [conn.execute(
        "INSERT INTO sub_presupuestos (proyecto_id,nombre,orden) VALUES (?,?,?)",
        (pid, f'SUBPRESUPUESTO {k}', k)).lastrowid for k in range(1, subs)]
    for k, sid in enumerate(sub_ids, 1):
        conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,"
                     "es_titulo,nivel,sub_presupuesto_id) VALUES (?,?,?,1,1,?)",
                     (pid, f'{k:02d}', f'TITULO {k}', sid))
        for n in range(1, 70):
            part = conn.execute(
                "INSERT INTO partidas (proyecto_id,item,descripcion,unidad,"
                "metrado,precio_unitario,es_titulo,nivel,sub_presupuesto_id) "
                "VALUES (?,?,?,'m',10,5,0,2,?)",
                (pid, f'{k:02d}.{n:02d}', f'PARTIDA {k}.{n}', sid)).lastrowid
            conn.execute("INSERT INTO acu_items (partida_id,recurso_id,cuadrilla,"
                         "cantidad,precio) VALUES (?,?,1,1,5)", (part, rec))
    conn.commit()
    conn.close()
    return pid


def _hojas(ruta):
    from pypdf import PdfReader
    return [(p.extract_text() or '').replace('\t', ' ') for p in PdfReader(ruta).pages]


def test_un_solo_sub_presupuesto_sale_en_todas_las_hojas(tmp_path):
    pid = _proyecto(1)
    ruta = tmp_path / 'p.pdf'
    pr.generar_pdf_archivo('presupuesto', pid, str(ruta), with_cover=False)
    hojas = _hojas(ruta)
    assert len(hojas) > 1
    for h in hojas:
        assert 'ESTRUCTURAS' in h and 'OBRA DE PRUEBA' in h


@pytest.mark.parametrize('tipo', ['presupuesto', 'acus'])
def test_con_varios_cada_hoja_dice_el_suyo(tipo, tmp_path):
    pid = _proyecto(3)
    ruta = tmp_path / f'{tipo}.pdf'
    pr.generar_pdf_archivo(tipo, pid, str(ruta), with_cover=False)
    nombres = ['ESTRUCTURAS', 'SUBPRESUPUESTO 1', 'SUBPRESUPUESTO 2']
    vistos = []
    for h in _hojas(ruta):
        cabeza = h.split('\n')[:8]        # encabezado: antes que el cuerpo
        en_cabeza = [n for n in nombres if any(n in ln for ln in cabeza)]
        assert len(en_cabeza) == 1, cabeza
        vistos.append(en_cabeza[0])
    # Aparecen los tres, en orden y sin volver atrás.
    assert sorted(set(vistos), key=nombres.index) == nombres
    assert vistos == sorted(vistos, key=nombres.index)


def test_subs_por_pagina():
    html = ('<p>a</p>' * 5 + f'<p>{pr._ancla_sub("A")}A</p>'
            + '<p>x</p>' * 40 + f'<p>{pr._ancla_sub("B & C")}B</p>' + '<p>y</p>' * 60)
    doc = QTextDocument()
    doc.setHtml(html)
    doc.setPageSize(QSizeF(300, 400))
    doc.setDocumentMargin(0)
    n = doc.pageCount()
    m = pr._subs_por_pagina(doc, 400, n)
    assert m[0] == 'A'                  # antes de la primera marca: la primera
    assert m[n - 1] == 'B & C'
    assert pr._subs_por_pagina(QTextDocument(), 400, 1) == {}
