"""Issue #49: en los cronogramas por período, las cifras de columnas vecinas
salían pegadas cuando los montos son grandes (pesos colombianos).

El usuario de Colombia (total ≈ 1 151 millones) veía en el Cronograma
Valorizado «129,053.961.800,89»: el metrado del período (129,05) y su
valorización (3.961.800,89) sin ningún hueco, y lo mismo entre Precio y
Total («110.000,0044.000.000,00»). Esas tablas no tenían separación entre
celdas: QTextDocument solo aplica el `padding` de celda escrito en px, y el
«padding:5pt 6pt» que traían no hacía nada. Con montos chicos sobraba sitio
y no se notaba; con montos grandes cada columna queda al ancho justo de su
cifra y la de al lado empieza donde acaba la anterior.

Se arma el caso con el proyecto del seed que trae cronograma, con los
precios multiplicados hasta el orden de magnitud del usuario, y se mira la
geometría real del PDF: ninguna «palabra» puede llevar dos cifras.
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

_fd, _tmpdb = tempfile.mkstemp(suffix='_crono_montos_test.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.pdf_reports as pr                                     # noqa: E402

MONEDA = 'Pesos Colombianos'     # miles con «.», decimales con «,»

# Dos cifras en una sola palabra: dos comas decimales («0,20620.000,00») o
# un grupo de miles detrás de los decimales («129,053.961.800,89»).
_PEGADAS = re.compile(r',\d+[\d.]*,|,\d{2,4}\d{0,3}\.\d{3}')


def _pid_con_cronograma():
    conn = d.get_db()
    pid = conn.execute(
        "SELECT p.proyecto_id FROM cronograma_partidas c "
        "JOIN partidas p ON p.id = c.partida_id WHERE c.duracion > 0 "
        "GROUP BY p.proyecto_id ORDER BY COUNT(*) DESC LIMIT 1").fetchone()[0]
    conn.close()
    return pid


@pytest.fixture(scope='module')
def grande():
    """El proyecto con cronograma, llevado a unos 1 200 millones de pesos."""
    pid = _pid_con_cronograma()
    total = d.calcular_totales(pid)[1]['total']
    k = round(1.2e9 / total)
    conn = d.get_db()
    conn.execute("UPDATE partidas SET precio_unitario=precio_unitario*? "
                 "WHERE proyecto_id=?", (k, pid))
    conn.execute("UPDATE acu_items SET precio=precio*? WHERE partida_id IN "
                 "(SELECT id FROM partidas WHERE proyecto_id=?)", (k, pid))
    conn.execute("UPDATE proyectos SET moneda=? WHERE id=?", (MONEDA, pid))
    conn.commit()
    conn.close()
    assert d.calcular_totales(pid)[1]['total'] > 5e8
    return pid


@pytest.fixture
def formato():
    antes = pr.formato_propio()
    yield lambda **kv: pr.set_formato({**antes, **kv})
    pr.set_formato(antes)


def _cifras_pegadas(ruta) -> list:
    """Palabras del PDF (letras a menos de 0,5 pt) que llevan dos cifras."""
    import pdfplumber
    malas = []
    with pdfplumber.open(ruta) as pdf:
        for i, pag in enumerate(pdf.pages):
            for w in pag.extract_words(x_tolerance=0.5):
                if _PEGADAS.search(w['text']):
                    malas.append((i + 1, w['text']))
    return malas


@pytest.mark.parametrize('tipo', ['cronograma_valorizado',
                                  'cronograma_adquisiciones'])
@pytest.mark.parametrize('fuente, escala', [('', '100'), ('estrecha', '75')])
def test_cronograma_sin_cifras_pegadas(grande, formato, tipo, fuente, escala,
                                       tmp_path):
    formato(rep_fuente=fuente, rep_escala_texto=escala)
    ruta = tmp_path / f'{tipo}.pdf'
    pr.generar_pdf_archivo(tipo, grande, str(ruta))
    texto = ' '.join(w for _, w in _cifras_pegadas(ruta)[:6])
    assert not _cifras_pegadas(ruta), f'{tipo}: cifras pegadas: {texto}'


def test_el_hueco_va_en_px():
    """El hueco entre montos tiene que estar en px: en pt QTextDocument lo
    ignora (era lo que pasaba con el «padding:5pt 6pt» de estas tablas)."""
    from PySide6.QtGui import QTextDocument, QTextTable
    doc = QTextDocument()
    doc.setHtml(f'<table cellspacing="0" cellpadding="0"><tr>'
                f'<td style="{pr._HUECO_MONTO}">1</td></tr></table>')
    tabla = next(f for f in doc.rootFrame().childFrames()
                 if isinstance(f, QTextTable))
    assert tabla.cellAt(0, 0).format().toTableCellFormat().leftPadding() > 0


# ── Períodos por hoja medidos con las cifras reales (3.2.8) ─────────────────

def _tamanos_digitos(ruta) -> list:
    import pdfplumber
    with pdfplumber.open(ruta) as pdf:
        return [c['size'] for pag in pdf.pages for c in pag.chars
                if c['text'].isdigit()]


def _hojas_horizontales(pid, orient) -> tuple:
    pr._BUILD_HTML_PAPER.update(paper='A4', orient=orient, periodos_por_pagina=0)
    try:
        _t, html, _p = pr._build_html_for('cronograma_valorizado', pid)
    finally:
        pr._BUILD_HTML_PAPER['orient'] = 'portrait'
    n = int(re.search(r'Períodos: <b>(\d+)', html).group(1))
    h = int(re.search(r'horizontales: <b>(\d+)', html).group(1))
    return n, h


def test_a4_vertical_con_montos_enormes_no_achica_las_cifras(grande, formato, tmp_path):
    """Antes se forzaban 3 períodos por hoja con anchos supuestos (84 pt por
    período): con ~1 200 millones la tabla no cabía y `_ajustar_montos`
    bajaba las cifras a 5 pt. Ahora entran los períodos que caben."""
    formato(rep_fuente='', rep_escala_texto='100')
    ruta = tmp_path / 'valorizado.pdf'
    pr.generar_pdf_archivo('cronograma_valorizado', grande, str(ruta))
    tam = _tamanos_digitos(ruta)
    # 8.5 pt en las celdas; 7 pt el texto chico de las cabeceras.
    assert min(tam) >= 6.5, min(tam)
    assert not _cifras_pegadas(ruta)
    n, hojas = _hojas_horizontales(grande, 'portrait')
    assert hojas > -(-n // 3), (n, hojas)      # menos de 3 períodos por hoja


def test_montos_normales_conservan_sus_periodos_por_hoja():
    """El proyecto del seed tal cual (otra copia de la base): las mismas
    hojas horizontales que con la cuenta fija de siempre (3 por hoja en A4
    vertical, 4 en apaisado), o sea el mismo número de páginas."""
    copia = tempfile.mkstemp(suffix='_crono_normal.db')
    os.close(copia[0])
    shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), copia[1])
    antes = d.DB_PATH
    d.DB_PATH = copia[1]
    try:
        d.init_db()
        pid = _pid_con_cronograma()
        n, h = _hojas_horizontales(pid, 'portrait')
        assert h == -(-n // 3), (n, h)
        n, h = _hojas_horizontales(pid, 'landscape')
        assert h == -(-n // 4), (n, h)
    finally:
        d.DB_PATH = antes
        os.remove(copia[1])


def test_anchos_estimados_no_suponen_cabeceras_en_pt():
    """La cuenta de anchos no cuenta el `width:NNpt` de las cabeceras: Qt
    lo ignora igual que el padding en pt (si un día lo respetara, hay que
    volver a medir)."""
    from PySide6.QtGui import QTextDocument, QTextTable
    doc = QTextDocument()
    doc.setDocumentMargin(0)
    doc.setHtml('<table cellspacing="0" cellpadding="0"><tr>'
                '<th style="width:42pt">1</th><td>x</td></tr></table>')
    doc.documentLayout().documentSize()
    tabla = next(f for f in doc.rootFrame().childFrames()
                 if isinstance(f, QTextTable))
    x = doc.documentLayout().blockBoundingRect(
        tabla.cellAt(0, 1).firstCursorPosition().block()).x()
    assert x < 20, x


# ── Valorización de Control de Obra (3.2.8) ──────────────────────────────────

def test_valorizacion_sin_cifras_pegadas(grande, tmp_path):
    """El «padding:4pt 3pt 4pt 8pt» de sus celdas (en pt) tampoco hacía nada:
    el metrado contractual y el P.U. salían juntos («1,0016.440,00») aun con
    montos normales en pesos; con montos grandes, en casi todas las filas."""
    import core.valorizacion as val
    vid = val.crear_valorizacion(grande, '2026-01-01', '2026-01-31')
    conn = d.get_db()
    partidas = conn.execute(
        "SELECT id, metrado FROM partidas_ppto WHERE proyecto_id=? "
        "AND COALESCE(es_titulo, 0)=0", (grande,)).fetchall()
    conn.close()
    for p in partidas:
        val.set_metrado_ejecutado(vid, p['id'], (p['metrado'] or 1) * 0.37)
    ruta = tmp_path / 'valorizacion.pdf'
    pr.generar_valorizacion_pdf(vid, str(ruta))
    malas = _cifras_pegadas(ruta)
    assert not malas, malas[:6]


def test_valorizacion_cifras_separadas_de_la_barra_de_grupo(grande, tmp_path):
    """Tras la barra que separa Base | Anterior | Actual | Acumulado | Saldo,
    el metrado más ancho de la columna quedaba a 1,9 pt de ella («|216.00»):
    la celda que sigue a la barra no llevaba `_HUECO_MONTO`."""
    import pdfplumber
    import core.valorizacion as val
    vid = val.crear_valorizacion(grande, '2026-04-01', '2026-04-30')
    conn = d.get_db()
    partidas = conn.execute(
        "SELECT id, metrado FROM partidas_ppto WHERE proyecto_id=? "
        "AND COALESCE(es_titulo, 0)=0", (grande,)).fetchall()
    conn.close()
    for p in partidas:
        val.set_metrado_ejecutado(vid, p['id'], (p['metrado'] or 1) * 0.37)
    ruta = tmp_path / 'valorizacion_barras.pdf'
    pr.generar_valorizacion_pdf(vid, str(ruta))
    pegadas = []
    with pdfplumber.open(ruta) as pdf:
        pag = pdf.pages[0]
        barras = [r for r in pag.rects if r['width'] < 3 and r['height'] > 5]
        assert barras
        for w in pag.extract_words(x_tolerance=0.5):
            if not re.match(r'^[\d.,%-]+$', w['text']):
                continue
            for b in barras:
                if (b['top'] - 1 <= w['top'] and w['bottom'] <= b['bottom'] + 1
                        and -0.1 < w['x0'] - b['x1'] < 3):
                    pegadas.append((w['text'], round(w['x0'] - b['x1'], 2)))
    assert not pegadas, pegadas[:6]
