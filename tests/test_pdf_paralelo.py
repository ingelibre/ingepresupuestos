"""PDF de reporte repartido en procesos (core/pdf_paralelo.py).

Que corte solo donde se puede, que el PDF repartido sea el mismo que el de un
solo proceso (hojas y texto hoja por hoja), y que si un hijo falla el reporte
salga igual, en un solo proceso.
"""
import os
import shutil
import sys
import tempfile

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, '..'))

from PySide6.QtWidgets import QApplication                        # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                         # noqa: E402

_fd, _tmpdb = tempfile.mkstemp(suffix='_pdf_paralelo.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

from core import pdf_paralelo as pp                               # noqa: E402
from core import pdf_reports as pr                                # noqa: E402

SALTO = '<div class="pagebreak"></div>'
PID = 397


def teardown_module(_m):
    try:
        os.unlink(_tmpdb)
    except OSError:
        pass


def test_corta_solo_en_saltos_de_primer_nivel():
    html = ('<table><tr><td>a</td></tr></table>' + SALTO + '<p>b</p>'
            + '<div>' + SALTO + '<p>c</p></div>')
    cs = pp.cortes(html)
    assert [p for p, _pref, _suf in cs] == [html.index(SALTO)]
    _pos, prefijo, sufijo = cs[0]
    assert prefijo.endswith(pp.PREFIJO_TABLA)
    assert sufijo.startswith(SALTO) and '<p>b</p>' in sufijo


def test_no_corta_detras_de_un_titulo():
    assert pp.cortes('<h2>Título</h2>' + SALTO + '<p>b</p>') == []


def test_no_corta_html_desbalanceado():
    assert pp.cortes('<div><p>a</p>' + SALTO + '<p>b</p>') == []


def test_lleva_los_estilos_al_tramo_siguiente():
    html = '<style>p{color:red}</style><p>a</p>' + SALTO + '<p>b</p>'
    (_pos, prefijo, _suf), = pp.cortes(html)
    assert prefijo.startswith('<style>p{color:red}</style>')


def _texto(ruta):
    from pypdf import PdfReader
    return [p.extract_text() for p in PdfReader(ruta).pages]


def _pdf(tmp_path, nombre, monkeypatch, *, activo=True, comando=None):
    monkeypatch.setattr(pp, 'ACTIVO', activo)
    if comando is not None:
        monkeypatch.setattr(pp, 'comando', comando)
    usado = []
    orig = pp.renderizar
    monkeypatch.setattr(pp, 'renderizar',
                        lambda *a, **k: usado.append(orig(*a, **k)) or usado[-1])
    ruta = str(tmp_path / nombre)
    pr.generar_pdf_archivo('cronograma_valorizado', PID, ruta)
    return ruta, usado


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason='un solo núcleo')
def test_repartido_da_el_mismo_pdf(tmp_path, monkeypatch):
    uno, _ = _pdf(tmp_path, 'uno.pdf', monkeypatch, activo=False)
    varios, usado = _pdf(tmp_path, 'varios.pdf', monkeypatch)
    assert usado == [True]                  # de verdad se repartió
    a, b = _texto(uno), _texto(varios)
    assert len(a) == len(b) > 1
    assert a == b


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason='un solo núcleo')
def test_si_un_hijo_falla_sale_en_un_proceso(tmp_path, monkeypatch):
    uno, _ = _pdf(tmp_path, 'uno.pdf', monkeypatch, activo=False)
    roto, usado = _pdf(tmp_path, 'roto.pdf', monkeypatch,
                       comando=lambda: [sys.executable, '-c',
                                        'import sys; sys.exit(3)'])
    assert usado == [False]
    assert _texto(uno) == _texto(roto)
