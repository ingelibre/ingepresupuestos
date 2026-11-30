"""Issue #56: el total impreso y el «Son: …» tienen UN solo dueño.

El total salía por dos caminos: `database.totales_de_cd` (con su propio
respaldo para el proyecto que nunca abrió la pestaña «Pie») y
`core.pie.pie_efectivo` (las filas del pie impreso). El «Son:» leía el
primero y la fila PRESUPUESTO TOTAL el segundo; cuando no coincidían, el
monto en letras decía una cifra y la fila otra.

Aquí se cambia `pie_efectivo` por uno que agrega una línea de ajuste: si
todas las salidas leen del mismo dueño, la fila del total, el KPI y las
letras cambian juntas. Además, el desglose del total en pantalla (el
tooltip) tiene que mostrar las líneas que de verdad suma.
"""
import io
import os
import shutil
import sys
import tempfile
import zipfile

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, '..'))

from PySide6.QtWidgets import QApplication                        # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                         # noqa: E402

_fd, _tmpdb = tempfile.mkstemp(suffix='_un_dueno_test.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.exporter as ex                                        # noqa: E402
import core.paises as paises                                      # noqa: E402
import core.pdf_reports as pr                                     # noqa: E402
import core.pie as pie                                            # noqa: E402
from core.word_reports import generar_word                        # noqa: E402
from utils.formatting import fmt_doc, monto_en_letras             # noqa: E402

MONEDA = 'Pesos Uruguayos'
AJUSTE = 1.11


def _proyecto(configurado: bool, pais='UY'):
    """Una partida de 3000 con 10 % + 5 % e IVA 22 %. Sin pie configurado
    es el caso del usuario: nunca abrió la pestaña «Pie»."""
    paises.aplicar_pais(pais)
    conn = d.get_db()
    pid = conn.execute(
        "INSERT INTO proyectos (nombre, moneda, gf_pct, utilidad_pct, igv_pct)"
        " VALUES ('p',?,10,5,22)", (MONEDA,)).lastrowid
    conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,es_titulo,"
                 "nivel) VALUES (?,'01','T',1,1)", (pid,))
    conn.execute(
        "INSERT INTO partidas (proyecto_id,item,descripcion,unidad,metrado,"
        "precio_unitario,nivel,es_titulo) VALUES (?,'01.01','X','glb',1,3000,2,0)",
        (pid,))
    if configurado:
        proy = conn.execute("SELECT * FROM proyectos WHERE id=?", (pid,)).fetchone()
        conn.executemany(
            "INSERT INTO pie_rubros (proyecto_id,codigo,nombre,pct,activo,orden,"
            "tipo,mostrar_pct) VALUES (?,?,?,?,?,?,?,?)",
            [(pid,) + tuple(x) for x in pie.lineas_por_defecto(proy)])
    conn.commit()
    conn.close()
    return pid


@pytest.fixture(autouse=True)
def _pais_peru():
    yield
    paises.aplicar_pais('PE')


@pytest.fixture
def con_ajuste(monkeypatch):
    """`pie_efectivo` con una línea más al final del pie."""
    real = pie.pie_efectivo

    def efectivo(conn, proyecto_id, cd, *a, **k):
        lineas, total = real(conn, proyecto_id, cd, *a, **k)
        extra = {'tipo': 'rubro', 'nombre': 'Ajuste', 'codigo': 'AJ', 'pct': 0,
                 'valor': AJUSTE, 'mostrar_pct': 0, 'has_items': False,
                 'destacado': False, 'pct_real': 0}
        return list(lineas or []) + [extra], round(total + AJUSTE, 2)
    monkeypatch.setattr(pie, 'pie_efectivo', efectivo)


def _textos_xlsx(buf):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(buf.getvalue()))
    return [c.value for ws in wb for r in ws.iter_rows() for c in r
            if c.value is not None]


@pytest.mark.parametrize('configurado', [False, True])
def test_letras_y_fila_del_total_leen_el_mismo_numero(configurado, con_ajuste, tmp_path):
    pid = _proyecto(configurado)
    # El total del proyecto (KPI, letras) es el del pie impreso.
    total = d.calcular_totales(pid)[1]['total']
    assert total == 4209.0 + AJUSTE
    letras = monto_en_letras(total, MONEDA)
    cifra = fmt_doc(total, 2, moneda=MONEDA)

    filas = pr._build_pie_rows(pid, 3000.0)
    assert filas[-1][1] == total
    for tipo in ('presupuesto', 'resumen', 'presupuesto_cerrado'):
        h = pr._build_html_for(tipo, pid)[1]
        assert letras in h and cifra in h, tipo

    ruta = tmp_path / 'r.docx'
    generar_word('resumen', pid, str(ruta))
    xml = zipfile.ZipFile(ruta).read('word/document.xml').decode()
    assert letras in xml and cifra in xml

    for fn in (ex.exportar_presupuesto, ex.exportar_reporte_completo):
        vals = _textos_xlsx(fn(pid))
        assert any(isinstance(v, str) and letras in v for v in vals), fn.__name__
        assert any(isinstance(v, (int, float)) and abs(v - total) < 1e-6
                   for v in vals), fn.__name__


@pytest.mark.parametrize('configurado', [False, True])
def test_el_desglose_del_total_en_pantalla_suma_lo_que_muestra(configurado):
    """El tooltip del total de arriba listaba solo el costo directo cuando el
    pie nunca se había configurado, debajo de un total de 4 209."""
    import re

    from views.proyecto_view import ProyectoView
    from utils.formatting import fmt, parse_num

    class V:
        _moneda = MONEDA
    v = V()
    v.pid = _proyecto(configurado)
    totales = d.calcular_totales(v.pid)[1]
    tip = ProyectoView._tooltip_total(v, totales, totales['total'])
    montos = [parse_num(m, MONEDA, mostrado=True) for m in re.findall(
        r"<td align='right'>(?:&nbsp;)*(?:<b>)?([^<]+)", tip)]
    *lineas, total = montos
    assert total == totales['total'] == 4209.0
    assert 'Gastos Generales' in tip and 'Utilidad' in tip
    assert round(sum(lineas), 2) == total, tip
    assert fmt(total, MONEDA, 2) in tip
