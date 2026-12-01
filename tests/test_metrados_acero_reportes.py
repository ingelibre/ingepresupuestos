"""Hoja de metrados de ACERO en el PDF y el Excel: la columna N° estr.

Caza de bugs de la 3.2.8: la planilla de acero en pantalla tiene N°Estr.
(n_estructuras), pero el PDF y el Excel no la imprimían, así que el parcial
no cuadraba con las columnas (397: 2 × 10 × 5,8 × 0,994 = 115,304).
Copia temporal del seed; nunca la BD activa.
"""
import os
import re
from html import unescape
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication                  # noqa: E402

import core.database as d                                   # noqa: E402

_app = QApplication.instance() or QApplication([])

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_acero_reportes_test.db')
os.close(_fd)
shutil.copy(SEED, _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

PID = 397


def test_pdf_de_metrados_muestra_n_estructuras_en_el_acero():
    from core import pdf_reports as pr
    _t, html, _p = pr._build_html_for('metrados', PID)
    # La tabla de acero tiene la cabecera y 8 columnas.
    i = html.index('<th width="21%">Descripción</th>')
    tabla = html[html.rfind('<thead>', 0, i):]
    tabla = tabla[:tabla.index('</table>')]
    assert '>N° estr.</th>' in tabla
    assert len(re.findall(r'<th\b', tabla)) == 8
    # La fila 2 × 10 × 5,8 × 0,994 = 115,304 muestra el 2.
    fila = next(f for f in re.findall(r'<tr class="[^"]*">.*?</tr>', html, re.S)
                if '115.3040' in f or '115,3040' in f)
    celdas = [unescape(re.sub(r'<[^>]+>', '', c)) for c in re.findall(r'<td[^>]*>.*?</td>', fila)]
    assert celdas[1:5] == ['1/2"', '2', '10', '']    # N° elem. sin dato
    # Sin dato → vacío (como la celda en pantalla), no «0».
    fila_sin = next(f for f in re.findall(r'<tr class="[^"]*">.*?</tr>', html, re.S)
                    if '46.5600' in f or '46,5600' in f)
    celdas = [unescape(re.sub(r'<[^>]+>', '', c)) for c in re.findall(r'<td[^>]*>.*?</td>', fila_sin)]
    assert celdas[2] == ''


def test_excel_de_metrados_cuadra_el_acero():
    import openpyxl
    from core import exporter
    wb = openpyxl.load_workbook(exporter.exportar_metrados(PID))
    ws = wb['Acero']
    cab = next(r for r in ws.iter_rows(values_only=True) if r[0] == 'Descripción')
    assert list(cab) == ['Descripción', 'Ø', 'N° estr.', 'Veces', 'N° elem.',
                         'Longitud', 'kg/m', 'Parcial']
    filas = [r for r in ws.iter_rows(values_only=True)
             if isinstance(r[7], (int, float)) and r[5] is not None and r[0] != 'Total acero (kg)']
    assert filas
    for r in filas:
        prod = 1.0
        for v in r[2:7]:
            if v is not None:
                prod *= v
        assert abs(prod - r[7]) < 1e-3, r
    assert any(r[2] == 2 and abs(r[7] - 115.304) < 1e-6 for r in filas)
