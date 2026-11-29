"""Issue #77: reportes de un solo sub-presupuesto.

Proyecto de prueba con dos sub-presupuestos (Principal + ESTRUCTURAS) sobre
una copia de `presupuestos_seed.db`. Con un sub elegido, el reporte lleva solo
sus partidas, su nombre en el encabezado, y su costo directo con el pie del
proyecto (la regla de la tarjeta «Resumen de costos» de un sub).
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

_fd, _tmpdb = tempfile.mkstemp(suffix='_reporte_un_sub.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.pdf_reports as pr                                     # noqa: E402
from core import reporte_sub as RS                                # noqa: E402

# Principal: 3 partidas de 10 × 7.00 = 210.00 · ESTRUCTURAS: 4 de 3 × 11.50 = 138.00
_DATOS = {
    'PRINCIPAL': dict(n=3, metrado=10, pu=7.0),
    'ESTRUCTURAS': dict(n=4, metrado=3, pu=11.5),
}


def _crear() -> tuple[int, int, dict]:
    conn = d.get_db()
    pid = conn.execute(
        "INSERT INTO proyectos (nombre, sub_presupuesto, moneda, gf_pct, "
        "utilidad_pct, igv_pct) VALUES ('OBRA DE PRUEBA SUB', "
        "'OBRAS PROVISIONALES', 'Soles', 10, 5, 18)").lastrowid
    sid = conn.execute(
        "INSERT INTO sub_presupuestos (proyecto_id,nombre,orden) VALUES (?,?,1)",
        (pid, 'ESTRUCTURAS')).lastrowid
    recs = []
    for nom in ('RECURSO ALFA DE PRUEBA', 'RECURSO BETA DE PRUEBA'):
        rid = conn.execute("INSERT INTO recursos (descripcion,tipo,unidad,precio) "
                           "VALUES (?, 'MAT', 'und', 1)", (nom,)).lastrowid
        recs.append({'id': rid, 'descripcion': nom})
    for (clave, cfg), sub_id, rec in zip(_DATOS.items(), (None, sid), recs):
        cfg['recurso'] = rec['descripcion']
        conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,es_titulo,"
                     "nivel,sub_presupuesto_id) VALUES (?,?,?,1,1,?)",
                     (pid, '01', f'TITULO {clave}', sub_id))
        for n in range(1, cfg['n'] + 1):
            part = conn.execute(
                "INSERT INTO partidas (proyecto_id,item,descripcion,unidad,metrado,"
                "precio_unitario,es_titulo,nivel,sub_presupuesto_id,especificaciones) "
                "VALUES (?,?,?,'m',?,?,0,2,?,?)",
                (pid, f'01.{n:02d}', f'PARTIDA {clave} {n}', cfg['metrado'],
                 cfg['pu'], sub_id, f'ESPEC {clave} {n}')).lastrowid
            conn.execute("INSERT INTO acu_items (partida_id,recurso_id,cuadrilla,"
                         "cantidad,precio) VALUES (?,?,0,1,?)",
                         (part, rec['id'], cfg['pu']))
            conn.execute("INSERT INTO metrados_detalle (partida_id,orden,descripcion,"
                         "n_elementos,largo,parcial) VALUES (?,0,?,1,?,?)",
                         (part, f'TRAMO {clave} {n}', cfg['metrado'], cfg['metrado']))
    conn.commit()
    conn.close()
    return pid, sid, _DATOS


@pytest.fixture(scope='module')
def proyecto():
    return _crear()


def _total_esperado(pid, cd):
    """El total de un sub tal como lo calcula la app: su CD con el pie del
    proyecto (`core.pie.pie_efectivo`, la tarjeta «Resumen de costos»)."""
    from core.pie import pie_efectivo
    conn = d.get_db()
    try:
        return pie_efectivo(conn, pid, cd)[1]
    finally:
        conn.close()


def _texto_pdf(ruta):
    from pypdf import PdfReader
    return [(p.extract_text() or '').replace('\t', ' ') for p in PdfReader(ruta).pages]


def test_totales_del_sub_son_su_cd_con_el_pie(proyecto):
    pid, sid, _ = proyecto
    items, tot_proy = d.calcular_totales(pid)
    assert tot_proy['cd'] == pytest.approx(348.0)
    t_sub = RS.totales(pid, RS.filtrar_items(items, sid))
    t_pri = RS.totales(pid, RS.filtrar_items(items, RS.PRINCIPAL))
    assert t_sub['cd'] == pytest.approx(138.0)
    assert t_pri['cd'] == pytest.approx(210.0)
    # 138 + 10 % + 5 % = 158.70; + 18 % = 28.57 → 187.27
    assert t_sub['total'] == pytest.approx(187.27)
    assert t_sub['total'] == pytest.approx(_total_esperado(pid, 138.0))
    assert t_pri['total'] == pytest.approx(_total_esperado(pid, 210.0))
    assert RS.nombre(pid, sid) == 'ESTRUCTURAS'
    assert RS.nombre(pid, RS.PRINCIPAL) == 'OBRAS PROVISIONALES'


@pytest.mark.parametrize('clave', ['ESTRUCTURAS', 'PRINCIPAL'])
def test_html_presupuesto_solo_con_sus_partidas_y_su_total(proyecto, clave):
    pid, sid, datos = proyecto
    sub = sid if clave == 'ESTRUCTURAS' else RS.PRINCIPAL
    otro = 'PRINCIPAL' if clave == 'ESTRUCTURAS' else 'ESTRUCTURAS'
    _t, body, proy = pr._build_html_for('presupuesto', pid, sub=sub)
    for n in range(1, datos[clave]['n'] + 1):
        assert f'PARTIDA {clave} {n}' in body
    assert f'PARTIDA {otro}' not in body
    cd = datos[clave]['n'] * datos[clave]['metrado'] * datos[clave]['pu']
    total = _total_esperado(pid, cd)
    assert pr._fmt(total, 2) in body
    _, tot_proy = d.calcular_totales(pid)
    assert pr._fmt(tot_proy['total'], 2) not in body
    assert proy['_sub_filtro'] == RS.nombre(pid, sub)


def test_sin_sub_el_reporte_no_cambia(proyecto):
    pid, _sid, _ = proyecto
    assert pr._build_html_for('presupuesto', pid) == \
        pr._build_html_for('presupuesto', pid, sub=None)


def test_pdf_presupuesto_filtrado(proyecto, tmp_path):
    pid, sid, _ = proyecto
    ruta = tmp_path / 'p.pdf'
    pr.generar_pdf_archivo('presupuesto', pid, str(ruta), with_cover=True, sub=sid)
    hojas = _texto_pdf(ruta)
    todo = '\n'.join(hojas)
    assert 'PARTIDA ESTRUCTURAS 4' in todo
    assert 'PARTIDA PRINCIPAL' not in todo
    assert pr._fmt(187.27, 2) in todo
    # Portada: el monto es el del sub. Cuerpo: su nombre en el encabezado.
    assert pr._fmt(187.27, 2) in hojas[0]
    for h in hojas[1:]:
        assert 'ESTRUCTURAS' in '\n'.join(h.split('\n')[:8])


@pytest.mark.parametrize('tipo', ['presupuesto_cerrado', 'acus', 'metrados',
                                  'especificaciones', 'insumos', 'insumos_sub',
                                  'resumen'])
def test_los_demas_reportes_filtran(proyecto, tipo, tmp_path):
    pid, sid, datos = proyecto
    ruta = tmp_path / f'{tipo}.pdf'
    pr.generar_pdf_archivo(tipo, pid, str(ruta), with_cover=False, sub=sid)
    hojas = _texto_pdf(ruta)
    todo = '\n'.join(hojas)
    for h in hojas:
        assert 'ESTRUCTURAS' in '\n'.join(h.split('\n')[:8]), tipo
    assert 'PRINCIPAL' not in todo.replace('OBRAS PROVISIONALES', '')
    if tipo.startswith('insumos'):
        assert datos['ESTRUCTURAS']['recurso'] in todo
        assert datos['PRINCIPAL']['recurso'] not in todo
    elif tipo == 'especificaciones':
        assert 'ESPEC ESTRUCTURAS 1' in todo
    elif tipo == 'metrados':
        assert 'TRAMO ESTRUCTURAS 1' in todo
    else:
        assert 'PARTIDA ESTRUCTURAS 1' in todo or tipo == 'resumen'
    if tipo == 'resumen':
        assert pr._fmt(187.27, 2) in todo


def test_excel_presupuesto_filtrado(proyecto):
    import openpyxl
    from core import exporter
    pid, sid, _ = proyecto
    wb = openpyxl.load_workbook(exporter.exportar_presupuesto(pid, sub=sid))
    celdas = [c.value for ws in wb for row in ws.iter_rows() for c in row
              if c.value is not None]
    texto = '\n'.join(str(v) for v in celdas)
    assert 'PARTIDA ESTRUCTURAS 4' in texto
    assert 'PARTIDA PRINCIPAL' not in texto
    assert 'OBRA DE PRUEBA SUB — ESTRUCTURAS' in texto      # encabezado
    assert any(isinstance(v, (int, float)) and v == pytest.approx(187.27)
               for v in celdas)


@pytest.mark.parametrize('fn', ['exportar_acus', 'exportar_metrados', 'exportar_insumos'])
def test_excel_otros_filtrados(proyecto, fn):
    import openpyxl
    from core import exporter
    pid, sid, datos = proyecto
    wb = openpyxl.load_workbook(getattr(exporter, fn)(pid, sub=sid))
    texto = '\n'.join(str(c.value) for ws in wb for row in ws.iter_rows()
                      for c in row if c.value is not None)
    assert 'OBRA DE PRUEBA SUB — ESTRUCTURAS' in texto
    assert 'PARTIDA PRINCIPAL' not in texto and 'TRAMO PRINCIPAL' not in texto
    if fn == 'exportar_insumos':
        assert datos['PRINCIPAL']['recurso'] not in texto
        assert datos['ESTRUCTURAS']['recurso'] in texto


def test_word_resumen_filtrado(proyecto, tmp_path):
    from docx import Document
    from core import word_reports
    pid, sid, _ = proyecto
    ruta = tmp_path / 'r.docx'
    word_reports.generar_word('resumen', pid, str(ruta), sub=sid)
    doc = Document(str(ruta))
    partes = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for row in t.rows:
            partes += [c.text for c in row.cells]
    for s in doc.sections:
        for t in s.header.tables:
            for row in t.rows:
                partes += [c.text for c in row.cells]
    texto = '\n'.join(partes)
    assert pr._fmt(187.27, 2) in texto
    assert 'PARTIDA PRINCIPAL' not in texto
    assert 'ESTRUCTURAS' in texto
    with pytest.raises(NotImplementedError):
        word_reports.generar_word('memoria_descriptiva', pid, str(ruta), sub=sid)


def test_selector_en_el_centro_de_reportes(proyecto):
    from views.reportes_view import ReportesView
    pid, sid, _ = proyecto
    v = ReportesView(pid, autoselect=False)
    try:
        assert not v._cmb_sub.isHidden()
        assert [v._cmb_sub.itemData(i) for i in range(v._cmb_sub.count())] == \
            [None, RS.PRINCIPAL, sid]
        def ver(codigo):
            v._tipo_actual = codigo
            v._actualizar_visibilidad_export(codigo)

        ver('presupuesto')
        v._cmb_sub.blockSignals(True)
        v._cmb_sub.setCurrentIndex(2)
        v._cmb_sub.blockSignals(False)
        ver('presupuesto')
        assert v._sub_elegido() == sid
        assert v._btn_xlsx.isEnabled() and v._cmb_sub.isEnabled()
        assert 'ESTRUCTURAS' in v._nombre_archivo('pdf')
        ver('memoria_descriptiva')               # reporte del proyecto entero
        assert v._sub_elegido() is None
        assert not v._cmb_sub.isEnabled() and not v._lbl_sub_nota.isHidden()
        ver('completo')
        assert v._sub_elegido() is None and not v._cmb_sub.isEnabled()
        ver('resumen')
        assert v._btn_word.isEnabled() and v._lbl_sub_nota.isHidden()
        ver('presupuesto_cerrado')               # Excel no sabe filtrarlo
        assert not v._btn_xlsx.isEnabled()
        assert v._btn_xlsx.toolTip()
        ver('metrados')
        assert v._sub_elegido() == sid and v._btn_xlsx.isEnabled()
        v._cmb_sub.blockSignals(True)
        v._cmb_sub.setCurrentIndex(0)            # Todos
        v._cmb_sub.blockSignals(False)
        ver('presupuesto_cerrado')
        assert v._sub_elegido() is None
    finally:
        v.deleteLater()

    # Proyecto de un solo sub-presupuesto: sin selector.
    conn = d.get_db()
    pid1 = conn.execute("INSERT INTO proyectos (nombre) VALUES ('UNO')").lastrowid
    conn.commit()
    conn.close()
    v1 = ReportesView(pid1, autoselect=False)
    try:
        assert v1._cmb_sub.isHidden()
        assert v1._sub_elegido() is None
    finally:
        v1.deleteLater()


def test_elegir_otro_reporte_mientras_se_genera(proyecto, monkeypatch):
    """Clicar otro reporte (u otro sub) mientras se genera la vista previa
    ya no se pierde: al terminar el trabajo en curso se descarta y se genera
    lo pedido. Antes quedaba la Memoria bajo el rótulo «Presupuesto»."""
    import views.reportes_view as rvm
    pid, sid, _ = proyecto
    lanzados = []

    class _Falso:
        def __init__(self, tipo, pid, parent=None, sub=None):
            self.tipo, self.sub = tipo, sub
            self.finished_ok = _Senal()
            self.failed = _Senal()

        def start(self):
            lanzados.append(self)

        def isRunning(self):
            return False

    class _Senal:
        def __init__(self):
            self.slots = []

        def connect(self, f):
            self.slots.append(f)

        def emit(self, *a):
            for f in self.slots:
                f(*a)

    monkeypatch.setattr(rvm, '_PdfWorker', _Falso)
    monkeypatch.setattr(rvm.ReportesView, '_set_busy_cursor', lambda self, on: None)
    v = rvm.ReportesView(pid, autoselect=False)
    try:
        v._pdf_doc.load = lambda path: None
        v._on_card_clicked('memoria_descriptiva')
        v._on_card_clicked('presupuesto')            # mientras corre la Memoria
        v._cmb_sub.setCurrentIndex(2)                # y otro sub
        assert [w.tipo for w in lanzados] == ['memoria_descriptiva']
        lanzados[0].finished_ok.emit('/nonexistent/memoria.pdf')
        for _ in range(5):
            QApplication.processEvents()
        assert [(w.tipo, w.sub) for w in lanzados][1:] == [('presupuesto', sid)]
        # El mismo pedido repetido mientras corre no relanza nada.
        v.cargar()
        lanzados[1].finished_ok.emit('/nonexistent/presupuesto.pdf')
        for _ in range(5):
            QApplication.processEvents()
        assert len(lanzados) == 2
    finally:
        v.deleteLater()
