"""Issue #72, velocidad: la protección contra cortes de la 3.2.6 maquetaba
el documento entero por cada salto (57 s el Reporte Completo del seed, 4.8 s
los ACU). El camino rápido debe dar EXACTAMENTE lo mismo que decidir las
reglas de una en una, y con pocas maquetaciones.

Se compara con el modo literal (`_CORTES_LITERAL`) hoja por hoja, en el
proyecto del seed y en el sintético de `test_paginacion_sin_cortes`.
"""
import os
import re
import sys

import pytest

AQUI = os.path.dirname(__file__)
sys.path.insert(0, AQUI)

from test_paginacion_sin_cortes import d, pid, pr                 # noqa: E402,F401


def _hojas(ruta):
    from pypdf import PdfReader
    fecha = re.compile(r'\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}:\d{2}(:\d{2})?')
    return [fecha.sub('', p.extract_text() or '')
            for p in PdfReader(ruta).pages]


def _seed():
    return 397          # la plaza de Yanque del seed (la del benchmark)


@pytest.fixture
def escala():
    antes = pr.formato_propio()
    yield lambda e: pr.set_formato({**antes, 'rep_escala_texto': e})
    pr.set_formato(antes)


@pytest.fixture
def modo(monkeypatch):
    def poner(literal, verificar=False):
        monkeypatch.setattr(pr, '_CORTES_LITERAL', literal)
        monkeypatch.setattr(pr, '_VERIFICAR_MEDIDAS', verificar)
    return poner


@pytest.mark.parametrize('tipo,e', [('acus', '100'), ('metrados', '100'),
                                    ('metrados', '75'), ('presupuesto', '75')])
def test_igual_que_de_una_en_una_sintetico(pid, escala, modo, tipo, e, tmp_path):
    escala(e)
    modo(True)
    pr.generar_pdf_archivo(tipo, pid, str(tmp_path / 'lit.pdf'))
    # Además, cada medida de tabla contra Qt (y vuelta a perezoso tras cada
    # una: lo que se lea después debe pedirle a Qt que lo maquete).
    modo(False, verificar=True)
    pr.generar_pdf_archivo(tipo, pid, str(tmp_path / 'rap.pdf'))
    assert _hojas(tmp_path / 'rap.pdf') == _hojas(tmp_path / 'lit.pdf')


@pytest.mark.parametrize('tipo', ['acus', 'metrados'])
def test_igual_que_de_una_en_una_seed(escala, modo, tipo, tmp_path):
    escala('100')
    p = _seed()
    modo(True)
    pr.generar_pdf_archivo(tipo, p, str(tmp_path / 'lit.pdf'))
    modo(False)
    pr.generar_pdf_archivo(tipo, p, str(tmp_path / 'rap.pdf'))
    assert _hojas(tmp_path / 'rap.pdf') == _hojas(tmp_path / 'lit.pdf')


def test_pocas_maquetaciones(escala, modo, tmp_path):
    """Lo que costaba era un cambio (= una maquetación) por salto. Ahora: el
    plan en un cambio y unas pocas correcciones, sin volver a medir con
    `frameBoundingRect` (eso maqueta todo)."""
    escala('100')
    modo(False)
    pr.generar_pdf_archivo('acus', _seed(), str(tmp_path / 'acus.pdf'))
    st = dict(pr._ULTIMOS_CORTES)
    assert st['perezoso'], st
    assert st['saltos'] >= 15, st
    assert st['cambios'] <= st['saltos'] // 2, st
    assert st['exactas'] <= 2, st
