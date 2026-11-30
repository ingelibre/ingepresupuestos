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
