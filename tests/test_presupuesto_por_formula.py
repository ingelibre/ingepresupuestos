"""Issue #71: el presupuesto separado por fórmula polinómica.

Dos fórmulas, cada una con su sub-presupuesto: cada bloque lleva solo sus
partidas y su subtotal, y los subtotales suman el costo directo.
"""
import os
import shutil
import sys
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, '..'))

from PySide6.QtWidgets import QApplication                        # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                         # noqa: E402

_fd, _tmpdb = tempfile.mkstemp(suffix='_por_formula_test.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.formula_polinomica as fp                              # noqa: E402
import core.pdf_reports as pr                                     # noqa: E402
from utils.formatting import fmt_doc                              # noqa: E402


def _proyecto(subs=2):
    conn = d.get_db()
    pid = conn.execute("INSERT INTO proyectos (nombre, sub_presupuesto, moneda) "
                       "VALUES ('Obra','ESTRUCTURAS','Soles')").lastrowid
    ids = [None] + [conn.execute(
        "INSERT INTO sub_presupuestos (proyecto_id,nombre,orden) VALUES (?,?,?)",
        (pid, f'SUB {k}', k)).lastrowid for k in range(1, subs)]
    for k, sid in enumerate(ids, 1):
        conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,es_titulo,"
                     "nivel,sub_presupuesto_id) VALUES (?,?,?,1,1,?)",
                     (pid, f'{k:02d}', f'TITULO {k}', sid))
        for n in range(1, 4):
            conn.execute(
                "INSERT INTO partidas (proyecto_id,item,descripcion,unidad,metrado,"
                "precio_unitario,es_titulo,nivel,sub_presupuesto_id) "
                "VALUES (?,?,?,'m',?,10,0,2,?)",
                (pid, f'{k:02d}.{n:02d}', f'PARTIDA S{k} N{n}', 10 * k, sid))
    conn.commit()
    conn.close()
    return pid, ids


def test_cada_formula_con_sus_partidas_y_subtotal():
    pid, subs = _proyecto()
    f1 = fp.formula_por_defecto(pid)
    fp.renombrar_formula(f1, 'Edificaciones')
    fp.asignar_subpresupuestos(f1, [subs[0]])
    f2 = fp.crear_formula(pid, 'Obras exteriores')
    fp.asignar_subpresupuestos(f2, [subs[1]])

    titulo, html, _ = pr._build_html_for('presupuesto_formula', pid)
    assert titulo == 'Presupuesto por Fórmula Polinómica'
    i1, i2 = html.index('Edificaciones'), html.index('Obras exteriores')
    b1, b2 = html[i1:i2], html[i2:]
    assert 'PARTIDA S1 N1' in b1 and 'PARTIDA S2 N1' not in b1
    assert 'PARTIDA S2 N3' in b2 and 'PARTIDA S1 N1' not in b2.split('Costo directo total')[0]
    cd = d.calcular_totales(pid)[1]['cd']
    assert cd == 900                       # 3×100 + 3×200
    assert f'Costo directo — Edificaciones' in b1 and fmt_doc(300) in b1
    assert fmt_doc(600) in b2 and fmt_doc(cd) in html
    assert '33.33%' in html and '66.67%' in html
    assert 'sin fórmula' not in html


def test_sin_formulas_es_un_solo_bloque_y_lo_no_cubierto_aparte(tmp_path):
    pid, subs = _proyecto()
    _t, html, _ = pr._build_html_for('presupuesto_formula', pid)
    assert 'Toda la obra' in html and 'PARTIDA S2 N3' in html
    # Una fórmula que cubre solo un sub-presupuesto: el resto, aparte.
    f1 = fp.formula_por_defecto(pid)
    fp.asignar_subpresupuestos(f1, [subs[1]])
    _t, html, _ = pr._build_html_for('presupuesto_formula', pid)
    assert 'Partidas sin fórmula polinómica' in html
    # Y el PDF se genera.
    ruta = tmp_path / 'f.pdf'
    pr.generar_pdf_archivo('presupuesto_formula', pid, str(ruta))
    assert ruta.stat().st_size > 5000


def test_esta_en_el_centro_de_reportes():
    assert 'presupuesto_formula' in [c for c, _t, _d in pr.REPORT_TYPES]
    import json
    for idioma in ('en', 'pt_BR'):
        tr = json.load(open(os.path.join(AQUI, '..', 'resources', 'i18n',
                                         f'{idioma}.json'), encoding='utf-8'))
        _c, titulo, desc = next(t for t in pr.REPORT_TYPES
                                if t[0] == 'presupuesto_formula')
        assert titulo in tr and desc in tr
