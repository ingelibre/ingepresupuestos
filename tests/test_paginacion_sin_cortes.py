"""Issue #72: ningún ACU partido entre dos hojas y ningún título solo al pie.

Proyecto sintético con fases, subfases y partidas con ACU de largo variable;
se genera el PDF real con los tres tamaños de texto y se lee el texto de cada
hoja.
"""
import os
import random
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

_fd, _tmpdb = tempfile.mkstemp(suffix='_paginacion_test.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.pdf_reports as pr                                     # noqa: E402


@pytest.fixture(scope='module')
def pid():
    rnd = random.Random(72)
    conn = d.get_db()
    pid = conn.execute("INSERT INTO proyectos (nombre, moneda) VALUES "
                       "('Paginación', 'Soles')").lastrowid
    recursos = [r['id'] for r in conn.execute(
        "SELECT id FROM recursos WHERE tipo IN ('MO','MAT','EQ') LIMIT 60")]
    n = 0
    for f in range(1, 9):
        conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,"
                     "es_titulo,nivel) VALUES (?,?,?,1,1)",
                     (pid, f'{f:02d}', f'FASE {f}'))
        for s in range(1, rnd.randint(2, 4)):
            conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,"
                         "es_titulo,nivel) VALUES (?,?,?,1,2)",
                         (pid, f'{f:02d}.{s:02d}', f'SUBFASE {f}.{s}'))
            for k in range(1, rnd.randint(2, 7)):
                n += 1
                part = conn.execute(
                    "INSERT INTO partidas (proyecto_id,item,descripcion,unidad,"
                    "metrado,precio_unitario,es_titulo,nivel,rendimiento) "
                    "VALUES (?,?,?,'m3',?,?,0,3,10)",
                    (pid, f'{f:02d}.{s:02d}.{k:02d}', f'PARTIDA {n}',
                     rnd.randint(1, 500), rnd.randint(10, 900))).lastrowid
                for r in rnd.sample(recursos, rnd.randint(2, 14)):
                    conn.execute("INSERT INTO acu_items (partida_id,recurso_id,"
                                 "cuadrilla,cantidad,precio) VALUES (?,?,1,?,?)",
                                 (part, r, rnd.random() * 3, rnd.randint(1, 90)))
    conn.commit()
    conn.close()
    return pid


@pytest.fixture
def escala():
    antes = pr.formato_propio()
    yield lambda e: pr.set_formato({**antes, 'rep_escala_texto': e})
    pr.set_formato(antes)


def _hojas(ruta):
    from pypdf import PdfReader
    return [(p.extract_text() or '').replace('\t', ' ')
            for p in PdfReader(ruta).pages]


@pytest.mark.parametrize('e', ['100', '90', '75'])
def test_ningun_acu_partido(pid, escala, e, tmp_path):
    escala(e)
    ruta = tmp_path / 'acus.pdf'
    pr.generar_pdf_archivo('acus', pid, str(ruta))
    hojas = _hojas(ruta)
    assert sum(h.count('COSTO UNITARIO TOTAL') for h in hojas) > 30
    for i, h in enumerate(hojas, 1):
        assert h.count('Unidad:') == h.count('COSTO UNITARIO TOTAL'), (e, i)
        # La cabecera de recursos no se repite encima del título de la partida.
        assert h.count('Cuadrilla') == h.count('Unidad:'), (e, i)


@pytest.mark.parametrize('e', ['100', '90', '75'])
def test_ningun_titulo_solo_al_pie(pid, escala, e, tmp_path):
    escala(e)
    ruta = tmp_path / 'ppto.pdf'
    pr.generar_pdf_archivo('presupuesto', pid, str(ruta))
    hojas = _hojas(ruta)
    assert len(hojas) > 1
    for i, h in enumerate(hojas[1:-1], 2):      # la 1 es la portada
        filas = [ln for ln in h.splitlines()
                 if 'FASE' in ln or 'PARTIDA ' in ln]
        assert filas and 'PARTIDA ' in filas[-1], (e, i, filas[-3:])


@pytest.mark.parametrize('e', ['100', '90', '75'])
@pytest.mark.parametrize('tipo', ['presupuesto', 'presupuesto_cerrado',
                                  'presupuesto_formula'])
def test_el_titulo_empujado_se_lleva_su_monto(pid, escala, e, tipo, tmp_path):
    """Al empujar un título a la hoja siguiente, su monto va con él. El salto
    va en la celda Ítem+Descripción y Qt solo movía esa celda: el monto
    quedaba solo al pie de la hoja anterior («33,264.79» sin título)."""
    import re
    escala(e)
    ruta = tmp_path / 'ppto.pdf'
    pr.generar_pdf_archivo(tipo, pid, str(ruta))
    from pypdf import PdfReader
    hojas = [p.extract_text(extraction_mode='layout') or ''
             for p in PdfReader(ruta).pages]
    for i, h in enumerate(hojas[1:], 2):            # la 1 es la portada
        sueltos = [ln for ln in h.splitlines()
                   if re.fullmatch(r'\s*(S/\s*)?[\d,]+\.\d\d\s*', ln)]
        assert not sueltos, (tipo, e, i, sueltos)


@pytest.mark.parametrize('fuente', ['', 'estrecha'])
@pytest.mark.parametrize('e', ['100', '90', '75'])
@pytest.mark.parametrize('tipo', ['presupuesto', 'presupuesto_cerrado',
                                  'presupuesto_formula'])
def test_cada_fila_de_titulo_en_una_sola_hoja(pid, e, tipo, fuente,
                                              monkeypatch, tmp_path):
    """Lo mismo que la de arriba, pero según la maquetación y no el texto del
    PDF: toda celda con texto de una fila de título empieza en la hoja de su
    primera celda. Qt 6.12 dejó de bajar la celda alineada abajo cuando su
    fila cruza de hoja (el monto quedaba solo al pie de la hoja anterior, en
    Windows a 75 %): con la maquetación se ve en cualquier plataforma."""
    from PySide6.QtGui import QTextCursor
    antes = pr.formato_propio()
    docs = []
    maquetar = pr._PdfRenderer._maquetar

    def capturar(self, *a, **k):
        doc = maquetar(self, *a, **k)
        docs.append((doc, self._pagina_logica()[1]))
        return doc
    monkeypatch.setattr(pr._PdfRenderer, '_maquetar', capturar)
    try:
        pr.set_formato({**antes, 'rep_escala_texto': e, 'rep_fuente': fuente})
        pr.generar_pdf_archivo(tipo, pid, str(tmp_path / 'ppto.pdf'))
    finally:
        pr.set_formato(antes)
    assert docs
    revisadas = 0
    for doc, lh in docs:
        lay = doc.documentLayout()
        hoja = lambda b: int(lay.blockBoundingRect(b).top() // lh)  # noqa: E731
        vistas = set()
        b = doc.begin()
        while b.isValid():
            if pr._MARCA_TITULO in pr._anclas_del_bloque(b):
                t = pr._tabla_de_raiz(doc, QTextCursor(b))
                r = pr._fila_de(t, b.position()) if t is not None else None
                if t is not None and (t.firstPosition(), r) not in vistas:
                    vistas.add((t.firstPosition(), r))
                    cels = list(pr._celdas_de_fila(t, r))
                    primera = hoja(doc.findBlock(cels[0].firstPosition()))
                    for cel in cels:
                        tb = pr._primer_texto(doc, cel)
                        if tb is not None:
                            assert hoja(tb) == primera, (
                                tipo, e, fuente, r, tb.text(), primera)
                    revisadas += 1
            b = b.next()
    assert revisadas > 20


def test_lo_que_no_cabe_en_una_hoja_se_deja_partir():
    """Un bloque más alto que la hoja no se empuja (dejaría una hoja casi en
    blanco); uno pequeño que cruzaría el corte, sí."""
    def tabla(n, pre):
        return ('<table class="acu-wrap" width="100%">'
                + ''.join(f'<tr><td>{pre}{i}</td></tr>' for i in range(n))
                + '</table>')
    doc = QTextDocument()
    doc.setHtml(pr._marcar_cortes('<p>a</p>' * 9 + tabla(5, 'c') + tabla(60, 'g')))
    doc.setPageSize(QSizeF(400, 300))
    doc.setDocumentMargin(0)
    assert pr._evitar_cortes(doc, 300) == 1
    lay = doc.documentLayout()
    chica, grande = doc.rootFrame().childFrames()
    assert lay.frameBoundingRect(chica).top() >= 300 - 1
    assert lay.frameBoundingRect(chica).bottom() < 600
    # La grande arranca justo detrás de la chica, en la misma hoja.
    assert lay.frameBoundingRect(grande).top() < 600
