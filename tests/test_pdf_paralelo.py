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
    # Palabras con su posición, no extract_text() de pypdf: pypdf decide si
    # hay espacio entre dos números contiguos según el subconjunto de la
    # fuente, y el PDF repartido une un subconjunto por tramo (15 fuentes en
    # vez de 3) aunque las páginas sean idénticas al píxel (minipc, 29-11).
    import pdfplumber
    with pdfplumber.open(ruta) as pdf:
        return [[(w['text'], round(w['x0'], 1), round(w['top'], 1))
                 for w in p.extract_words()] for p in pdf.pages]


def _pdf(tmp_path, nombre, monkeypatch, *, activo=True, comando=None):
    monkeypatch.setattr(pp, 'ACTIVO', activo)
    # Se reparte aunque no compense: en Windows (ARRANQUE 2,5 s) el
    # Valorizado del seed (~3 s) nunca pasaría de compensa().
    monkeypatch.setattr(pp, 'compensa', lambda partes: True)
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


# ── El hijo con otro entorno tipográfico no se usa ───────────────────────────

_INTER = [os.path.join(AQUI, '..', 'resources', 'fonts', n)
          for n in ('Inter.ttf', 'Inter-Bold.ttf')]


@pytest.fixture
def inter_de_la_app():
    """Inter registrada por la app (como main.py), y quitada al terminar.
    Solo tiene sentido si el sistema no la tiene ya instalada."""
    from PySide6.QtGui import QFontDatabase
    if 'Inter' in QFontDatabase.families():
        pytest.skip('Inter ya está instalada en el sistema')
    antes = list(pp.FUENTES_APP)
    ids = [pp.registrar_fuente(r) for r in _INTER]
    yield
    for i in ids:
        QFontDatabase.removeApplicationFont(i)
    pp.FUENTES_APP[:] = antes


def _huella_sin_lista(monkeypatch):
    # La lista de fuentes registradas sola ya delataría la diferencia: sin
    # ella, que la vean las medidas.
    monkeypatch.setattr(pp, '_familias_app', lambda: [])
    return pp.huella('Inter', pr._base_css(pr.get_formato()))


def test_la_huella_mide_los_numeros_con_la_fuente_efectiva(monkeypatch):
    from PySide6.QtGui import QFontDatabase
    if 'Inter' in QFontDatabase.families():
        pytest.skip('Inter ya está instalada en el sistema')
    sin = _huella_sin_lista(monkeypatch)
    ids = [QFontDatabase.addApplicationFont(r) for r in _INTER]
    try:
        con = _huella_sin_lista(monkeypatch)
    finally:
        for i in ids:
            QFontDatabase.removeApplicationFont(i)
    assert sin != con
    assert _huella_sin_lista(monkeypatch) == sin        # quitada, como antes


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason='un solo núcleo')
def test_un_hijo_sin_inter_no_se_usa(tmp_path, monkeypatch, inter_de_la_app):
    uno, _ = _pdf(tmp_path, 'uno.pdf', monkeypatch, activo=False)
    orig = pp._entorno
    monkeypatch.setattr(pp, '_entorno', lambda: {**orig(), 'fuentes': []})
    otro, usado = _pdf(tmp_path, 'otro.pdf', monkeypatch)
    assert usado == [False]                 # la huella lo vio: un proceso
    assert _texto(uno) == _texto(otro)


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason='un solo núcleo')
def test_con_inter_de_la_app_el_hijo_la_registra(tmp_path, monkeypatch,
                                                 inter_de_la_app):
    uno, _ = _pdf(tmp_path, 'uno.pdf', monkeypatch, activo=False)
    varios, usado = _pdf(tmp_path, 'varios.pdf', monkeypatch)
    assert usado == [True]
    assert _texto(uno) == _texto(varios)


# ── Cuándo compensa ──────────────────────────────────────────────────────────

def test_solo_reparte_si_compensa_el_arranque(monkeypatch):
    _t, body, _p = pr._build_html_for('cronograma_valorizado', PID)
    partes = pp.tramos(body)
    assert len(partes) > 1
    monkeypatch.setattr(pp, 'ARRANQUE', 0.5)        # Linux
    assert pp.compensa(partes)
    monkeypatch.setattr(pp, 'ARRANQUE', 2.5)        # Windows: 3 s no compensa
    assert not pp.compensa(partes)
    assert not pp.compensa([('', '<p>a</p>', ''), ('', '<p>b</p>', '')])


@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason='un solo núcleo')
@pytest.mark.skipif(sys.prefix == sys.base_prefix, reason='no es un venv')
def test_hijo_con_el_interprete_base(tmp_path, monkeypatch):
    """Como en Windows: el hijo sin el lanzador del venv, con el intérprete
    base y los site-packages del venv."""
    monkeypatch.setattr(pp, '_BASE_EXE', True)
    base = pp._interprete_base()
    if base is None:
        pytest.skip('sin intérprete base distinto')
    assert pp.comando()[0] == base
    uno, _ = _pdf(tmp_path, 'uno.pdf', monkeypatch, activo=False)
    varios, usado = _pdf(tmp_path, 'varios.pdf', monkeypatch)
    assert usado == [True]
    assert _texto(uno) == _texto(varios)


def test_el_completo_de_la_app_no_reparte(tmp_path, monkeypatch):
    """Dentro de un reporte compuesto (el Completo del Centro de Reportes)
    no se arrancan procesos: la segunda pasada reutiliza lo maquetado."""
    llamado = []
    monkeypatch.setattr(pp, 'renderizar', lambda *a, **k: llamado.append(1))
    monkeypatch.setattr(pp, 'precalentar', lambda: llamado.append(2))
    with pr.reporte_compuesto() as comp:
        comp['contar'] = True
        pr.generar_pdf_archivo('cronograma_valorizado', PID, str(tmp_path / 'a.pdf'))
        assert len(comp['docs']) == 1
        comp['contar'] = False
        pr.generar_pdf_archivo('cronograma_valorizado', PID, str(tmp_path / 'b.pdf'))
        assert len(comp['docs']) == 1                  # la misma maquetación
    assert llamado == []
    from pypdf import PdfReader
    assert len(PdfReader(str(tmp_path / 'a.pdf')).pages) == len(
        PdfReader(str(tmp_path / 'b.pdf')).pages)
    pr.generar_pdf_archivo('cronograma_valorizado', PID, str(tmp_path / 'c.pdf'))
    assert _texto(str(tmp_path / 'b.pdf')) == _texto(str(tmp_path / 'c.pdf'))
