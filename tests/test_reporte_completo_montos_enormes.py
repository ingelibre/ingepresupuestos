"""Issue #49: el «Reporte completo» con montos de 10^10 a 10^12 (pesos).

El usuario de Colombia veía un IndexError al exportar el reporte completo: el
monto en letras no pasaba de 999 999 999. Aquí se arma un caso sintético
(precios del seed multiplicados) que llega al billón, se genera el completo
de verdad —el mismo camino que el botón del Centro de Reportes— y se exige
que cada cifra salga entera, en una sola pieza, con la letra normal y con la
estrecha (Roboto Condensed) a «Compacto máximo».
"""
import os
import re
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

_fd, _tmpdb = tempfile.mkstemp(suffix='_enormes_test.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.pdf_reports as pr                                     # noqa: E402
from utils.formatting import fmt_doc, monto_en_letras             # noqa: E402

MONEDA = 'Pesos Colombianos'


def _pid_mas_chico():
    conn = d.get_db()
    pid = conn.execute(
        "SELECT proyecto_id FROM partidas GROUP BY proyecto_id "
        "ORDER BY COUNT(*) LIMIT 1").fetchone()[0]
    conn.close()
    return pid


@pytest.fixture(scope='module')
def enorme():
    """Un proyecto del seed cuyo total ronda el billón (10^12)."""
    pid = _pid_mas_chico()
    total = d.calcular_totales(pid)[1]['total']
    k = round(8e11 / total)
    conn = d.get_db()
    conn.execute("UPDATE partidas SET precio_unitario=precio_unitario*? "
                 "WHERE proyecto_id=?", (k, pid))
    conn.execute("UPDATE acu_items SET precio=precio*? WHERE partida_id IN "
                 "(SELECT id FROM partidas WHERE proyecto_id=?)", (k, pid))
    conn.execute("UPDATE proyectos SET moneda=? WHERE id=?", (MONEDA, pid))
    conn.commit()
    conn.close()
    items, tot = d.calcular_totales(pid)
    assert 1e11 < tot['total'] < 1e13
    assert max(e['total'] for e in items) > 1e10
    return pid


@pytest.fixture
def formato():
    antes = pr.formato_propio()
    yield lambda **kv: pr.set_formato({**antes, **kv})
    pr.set_formato(antes)


def _texto_pdf(ruta) -> str:
    from pypdf import PdfReader
    return '\n'.join(p.extract_text() or '' for p in PdfReader(ruta).pages).replace('\t', ' ')


def _fuentes_pdf(ruta) -> set:
    from pypdf import PdfReader
    out = set()
    for p in PdfReader(ruta).pages:
        for f in (p.get('/Resources') or {}).get('/Font', {}).values():
            out.add(str(f.get_object().get('/BaseFont')))
    return out


def test_la_fuente_estrecha_se_elige_y_se_empaqueta(formato):
    assert pr._familia({'rep_fuente': ''}) == 'Inter'
    assert pr._familia({'rep_fuente': 'estrecha'}) == pr.FUENTE_ESTRECHA
    assert pr.FUENTE_ESTRECHA in pr._base_css({'rep_fuente': 'estrecha'})
    # El tema pone su tipografía, pero la elección del usuario manda.
    con_tema = {'rep_fuente': 'estrecha', '_tema': {'_familia': 'DejaVu Sans'}}
    assert pr._familia(con_tema) == pr.FUENTE_ESTRECHA
    raiz = os.path.join(AQUI, '..', 'resources', 'fonts')
    for f in ('RobotoCondensed-Regular.ttf', 'RobotoCondensed-Bold.ttf',
              'OFL-RobotoCondensed.txt'):
        assert os.path.exists(os.path.join(raiz, f)), f
    spec = open(os.path.join(AQUI, '..', 'ingepresupuestos.spec'),
                encoding='utf-8').read()
    assert "'resources/fonts/*.ttf'" in spec and "'resources/fonts/*.txt'" in spec
    avisos = open(os.path.join(AQUI, '..', 'THIRD-PARTY-NOTICES.txt'),
                  encoding='utf-8').read()
    assert 'Roboto Condensed' in avisos


@pytest.mark.parametrize('fuente, escala', [('', '100'), ('estrecha', '75')])
def test_secciones_con_montos_enormes(enorme, formato, fuente, escala, tmp_path):
    formato(rep_fuente=fuente, rep_escala_texto=escala)
    items, tot = d.calcular_totales(enorme)
    total = fmt_doc(tot['total'], 2, moneda=MONEDA)
    for tipo in ('presupuesto', 'resumen', 'presupuesto_cerrado', 'acus',
                 'insumos', 'gastos_generales'):
        ruta = tmp_path / f'{tipo}.pdf'
        pr.generar_pdf_archivo(tipo, enorme, str(ruta))
        texto = _texto_pdf(ruta)
        # Ninguna cifra partida en dos renglones («1.151.768.» + «681,69»).
        assert not re.search(r'\d[.,]\s*\n\s*\d{3}[.,]', texto), tipo
        if tipo in ('presupuesto', 'resumen'):
            assert total in texto, tipo
            assert monto_en_letras(tot['total'], MONEDA)[:30] in texto, tipo
        if fuente:
            assert any('RobotoCondensed' in f for f in _fuentes_pdf(ruta)), tipo
    # La partida más cara, entera en el presupuesto.
    mayor = max(items, key=lambda e: e['total'])
    assert fmt_doc(mayor['total'], 2, moneda=MONEDA) in _texto_pdf(
        tmp_path / 'presupuesto.pdf')


def test_el_reporte_completo_del_centro_de_reportes(enorme, formato):
    """El camino del botón «Reporte completo» (merge de todas las secciones)."""
    formato(rep_fuente='estrecha', rep_escala_texto='75')
    from views.reportes_view import ReportesView
    v = ReportesView(enorme, 'x', autoselect=False)
    ruta = v._render_completo_merged_pdf()
    assert ruta and os.path.getsize(ruta) > 10_000
    tot = d.calcular_totales(enorme)[1]['total']
    assert fmt_doc(tot, 2, moneda=MONEDA) in _texto_pdf(ruta)
    os.remove(ruta)
