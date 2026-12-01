"""Las celdas combinadas del Excel no pueden costar en cuadrático.

`Worksheet.merge_cells` de openpyxl, antes de añadir un rango, pregunta si ya
cabe en alguno combinado recorriendo TODOS los de la hoja. El Excel de ACU del
presupuesto de 900 partidas del seed (unas 10 000 combinaciones) gastaba en eso
55 millones de comparaciones: 19 s, y el reporte completo 35 s. El exporter
usa `_Libro`, cuyas hojas solo miran los rangos de la misma fila.

Se mide en comparaciones, no en segundos: no depende de la máquina.
"""
import io
import os
import shutil
import sys
import tempfile

AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, '..'))

import openpyxl                                                   # noqa: E402
from openpyxl.worksheet.cell_range import CellRange               # noqa: E402

import core.database as d                                         # noqa: E402

_fd, _tmpdb = tempfile.mkstemp(suffix='_fusiones_test.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.exporter as ex                                        # noqa: E402

PID = 397   # Plaza Yanque: unos cientos de ACU


def _contar_comparaciones(monkeypatch):
    """Cuenta las llamadas a `CellRange.issubset` (lo que hace `rango in hoja`)."""
    n = [0]
    original = CellRange.issubset

    def contada(self, other):
        n[0] += 1
        return original(self, other)
    monkeypatch.setattr(CellRange, 'issubset', contada)
    monkeypatch.setattr(CellRange, '__le__', contada)
    return n


def test_excel_de_acu_compara_cada_fusion_solo_con_su_fila(monkeypatch):
    n = _contar_comparaciones(monkeypatch)
    buf = ex.exportar_acus(PID)
    fusiones = len(openpyxl.load_workbook(io.BytesIO(buf.getvalue()))
                   .active.merged_cells.ranges)
    assert fusiones > 300
    # Con la búsqueda de openpyxl serían ~fusiones²/2 (cientos de miles).
    assert n[0] <= 3 * fusiones, (n[0], fusiones)


def test_reporte_completo_usa_las_fusiones_rapidas(monkeypatch):
    n = _contar_comparaciones(monkeypatch)
    wb = openpyxl.load_workbook(io.BytesIO(
        ex.exportar_reporte_completo(PID).getvalue()))
    fusiones = sum(len(ws.merged_cells.ranges) for ws in wb.worksheets)
    assert n[0] <= 3 * fusiones, (n[0], fusiones)


def test_misma_regla_que_openpyxl():
    """Un rango que ya cabe en otro no se añade; el resto, sí; deshacer va."""
    for ws in (openpyxl.Workbook().active, ex._Libro().active):
        ws.merge_cells('A1:D3')
        ws.merge_cells('B2:C2')            # cabe en A1:D3: se ignora
        ws.merge_cells('A1:D3')            # repetido: se ignora
        ws.merge_cells('E2:F2')
        ws.merge_cells(start_row=5, start_column=1, end_row=5, end_column=8)
        assert sorted(map(str, ws.merged_cells.ranges)) == \
            ['A1:D3', 'A5:H5', 'E2:F2']
        assert 'B3:C3' in ws.merged_cells and 'D4' not in ws.merged_cells
        ws.unmerge_cells('A1:D3')
        assert 'B2' not in ws.merged_cells
        ws.merge_cells('B2:C2')            # ya no hay quien la contenga
        assert sorted(map(str, ws.merged_cells.ranges)) == \
            ['A5:H5', 'B2:C2', 'E2:F2']


def test_todas_las_hojas_del_libro_son_rapidas():
    wb = ex._Libro()
    wb.create_sheet('Otra')
    assert all(isinstance(ws.merged_cells, ex._RangosFusionados)
               for ws in wb.worksheets)


def test_completo_lee_la_casilla_de_herramientas_una_vez(monkeypatch):
    """Leer «herramientas: solo el monto» arma el formato con su tema; el
    completo lo hacía una vez por partida (~1 s en 900 partidas)."""
    n = [0]

    def contada():
        n[0] += 1
        return True
    monkeypatch.setattr(ex, '_herramientas_solo_monto', contada)
    ex.exportar_reporte_completo(PID)
    assert n[0] <= 2, n[0]
