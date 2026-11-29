"""Issues #46 (Excel de la fórmula y «Editar símbolo») y #47 (donut)."""
import io
import os
import shutil
import sys
import tempfile

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, '..'))

from PySide6.QtGui import QFont, QFontMetrics                     # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QMenu      # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                         # noqa: E402

_fd, _tmpdb = tempfile.mkstemp(suffix='_formula_excel_test.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.exporter as ex                                        # noqa: E402

MONOMIOS = [('J', 'MANO DE OBRA', '47', .35), ('C', 'CEMENTO', '21', .25),
            ('A', 'ACERO', '03', .20), ('M', 'MAQUINARIA', '48', .12),
            ('GU', 'GASTOS GENERALES Y UTILIDAD', '39', .08)]

_c = d.get_db()
PID = _c.execute("SELECT id FROM proyectos ORDER BY id DESC").fetchone()['id']
_c.execute("DELETE FROM formula_monomios WHERE proyecto_id=?", (PID,))
for _i, (_s, _d2, _ix, _k) in enumerate(MONOMIOS):
    _c.execute("INSERT INTO formula_monomios (proyecto_id, simbolo, descripcion,"
               " indice_inei, coeficiente, orden) VALUES (?,?,?,?,?,?)",
               (PID, _s, _d2, _ix, _k, _i + 1))
_c.commit()
_c.close()


def test_el_excel_lista_todos_los_monomios():
    import openpyxl
    ws = openpyxl.load_workbook(
        io.BytesIO(ex.exportar_formula_polinomica(PID).getvalue())).active
    filas = [[c.value for c in r] for r in ws.iter_rows()]
    ini = next(i for i, r in enumerate(filas) if r[0] == 'Símbolo')
    assert [tuple(f[:4]) for f in filas[ini + 1:ini + 6]] == MONOMIOS
    assert filas[ini + 6][0] == 'TOTAL' and filas[ini + 6][3] == pytest.approx(1.0)


def test_editar_simbolo_con_clic_derecho():
    from views.formula_view import FormulaView
    v = FormulaView(PID, "X")
    v._monomios = [dict(simbolo=s, descripcion=x, indice_inei=i, coeficiente=k,
                        componentes=[]) for s, x, i, k in MONOMIOS]
    v.resize(1300, 900)
    v.show()
    v._render_tabla()
    _app.processEvents()
    from PySide6.QtCore import Qt
    assert v.tbl.contextMenuPolicy() == Qt.CustomContextMenu
    menu = v._crear_menu_monomio(2)
    assert [a.text() for a in menu.actions()] == ['Editar símbolo']
    menu.actions()[0].trigger()
    assert (v.tbl.currentRow(), v.tbl.currentColumn()) == (2, 1)
    editores = [e for e in v.tbl.findChildren(QLineEdit) if e.isVisible()]
    assert editores and editores[0].text() == 'A'
    v.tbl.item(2, 1).setText('AC')
    assert v._monomios[2]['simbolo'] == 'AC'
    v.hide()


def test_los_montos_del_donut_van_en_una_linea():
    from views.proyecto_view import _DonutChart
    datos = [("Mano de Obra", 544272.24, "#F39C12"), ("Materiales", 920353.48, "#27AE60"),
             ("Equipo", 96091.58, "#607D8B"), ("Sub-contratos", 8012.5, "#7A36B1")]
    ch = _DonutChart(datos, moneda="Soles")

    def en_dos(W, pt):
        f = QFont()
        f.setPointSizeF(pt)
        return any(dos for *_r, dos in ch._filas_leyenda(W, QFontMetrics(f), pt))

    # El ancho justo en que el cuerpo normal ya no alcanza.
    W = next(w for w in range(600, 100, -1) if en_dos(w, 8.0))
    f = ch._fuente_leyenda(W)
    assert f.pointSizeF() < 8 and not en_dos(W, f.pointSizeF())
    assert ch._fuente_leyenda(600).pointSizeF() == 8
    # Con una sola línea por entrada, el alto que pide es el de una línea.
    assert ch._alto_necesario(W) == ch._alto_necesario(600)


def test_con_dos_formulas_el_excel_es_de_la_elegida_y_no_pisa_la_otra(monkeypatch, tmp_path):
    """Leía los monomios de todo el proyecto (salían mezclados) y la vista
    guardaba la fórmula elegida encima de la primera antes de exportar."""
    import openpyxl
    from core import formula_polinomica as fp
    f1 = fp.formula_por_defecto(PID)
    f2 = fp.crear_formula(PID, 'Fórmula 02 — Instalaciones')
    otra = [dict(simbolo='E', descripcion='ELÉCTRICOS', indice_inei='32',
                 coeficiente=.6),
            dict(simbolo='T', descripcion='TUBERÍAS', indice_inei='72',
                 coeficiente=.4)]
    fp.guardar_monomios(PID, otra, f2)

    def filas(fid):
        ws = openpyxl.load_workbook(io.BytesIO(
            ex.exportar_formula_polinomica(PID, fid).getvalue())).active
        return [[c.value for c in r] for r in ws.iter_rows()]

    def simbolos(fs):
        ini = next(i for i, r in enumerate(fs) if r[0] == 'Símbolo')
        fin = next(i for i, r in enumerate(fs) if r[0] == 'TOTAL')
        return [r[0] for r in fs[ini + 1:fin]]

    assert simbolos(filas(f1)) == [m[0] for m in MONOMIOS]
    assert simbolos(filas(None)) == [m[0] for m in MONOMIOS]
    f = filas(f2)
    assert simbolos(f) == ['E', 'T']
    assert any(r[0] == 'Fórmula 02 — Instalaciones' for r in f)

    # La vista, con la fórmula 2 elegida, exporta la 2 y deja la 1 intacta.
    from views import formula_view as fv
    v = fv.FormulaView(PID, "X")
    v._formula_id = f2
    v._monomios = fp.cargar_monomios(PID, f2)
    destino = tmp_path / 'f.xlsx'
    monkeypatch.setattr(fv.QFileDialog, 'getSaveFileName',
                        staticmethod(lambda *a, **k: (str(destino), '')))
    monkeypatch.setattr(fv.QMessageBox, 'information',
                        staticmethod(lambda *a, **k: None))
    v._exportar_excel()
    assert [m['simbolo'] for m in fp.cargar_monomios(PID, f1)] == [
        m[0] for m in MONOMIOS]
    ws = openpyxl.load_workbook(destino).active
    assert simbolos([[c.value for c in r] for r in ws.iter_rows()]) == ['E', 'T']
    fp.eliminar_formula(f2)
