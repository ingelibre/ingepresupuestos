"""Planilla de metrados, especificaciones y fórmula: lo que se perdía en silencio.

Hallazgos de la caza de bugs de la 3.2.8 (30-11-2026). Cada prueba arma un
proyecto desde cero sobre una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest                                               # noqa: E402
from PySide6.QtWidgets import QApplication                  # noqa: E402

import core.database as d                                   # noqa: E402

_app = QApplication.instance() or QApplication([])

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_planilla_docs_test.db')
os.close(_fd)
shutil.copy(SEED, _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

from core import partidas_ops as ops                        # noqa: E402

_VIVAS = []


def teardown_module(_m):
    for w in _VIVAS:
        w.hide()
        w.deleteLater()
    QApplication.processEvents()
    d.set_decimales_metrado(2)


def _sql(q, *a):
    conn = d.get_db()
    try:
        r = conn.execute(q, a).fetchall()
        conn.commit()
        return [tuple(x) for x in r]
    finally:
        conn.close()


def _proyecto(nombre='ZZ planilla', moneda='Soles'):
    """Proyecto nuevo: título 01 y dos partidas con un ACU de dos insumos."""
    c = d.get_db()
    pid = c.execute(
        "INSERT INTO proyectos (nombre, jornada_laboral, plazo, gf_pct,"
        " utilidad_pct, igv_pct, moneda, estado)"
        " VALUES (?,8,60,10,5,18,?,'elaboracion')", (nombre, moneda)).lastrowid
    ops.insertar_titulo(c, pid, '01', 'ESTRUCTURAS', None)
    peon = c.execute("INSERT INTO recursos (codigo, descripcion, tipo, unidad, precio)"
                     " VALUES ('ZZP1','ZZ PEON','MO','hh',17.5)").lastrowid
    cem = c.execute("INSERT INTO recursos (codigo, descripcion, tipo, unidad, precio)"
                    " VALUES ('ZZP2','ZZ CEMENTO','MAT','bol',23.0)").lastrowid
    ids = []
    for item, desc in (('01.01', 'ZZ ZAPATAS'), ('01.02', 'ZZ MUROS')):
        p = ops.insertar_partida(c, pid, item, desc, 'm3', None)
        c.execute("UPDATE partidas SET rendimiento=20 WHERE id=?", (p,))
        ops.insertar_insumo(c, p, peon, cuadrilla=2)
        ops.insertar_insumo(c, p, cem, cantidad=9.7)
        d._recalcular_pu(c, p)
        ids.append(p)
    c.commit()
    c.close()
    return pid, ids


def _vista(pid):
    from views.proyecto_view import ProyectoView
    from models.usuario import Usuario
    v = ProyectoView(pid, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _VIVAS.append(v)
    QApplication.processEvents()
    return v


def _metrado(p):
    return _sql("SELECT metrado FROM partidas WHERE id=?", p)[0][0]


# ── Planilla de metrados ─────────────────────────────────────────────────────

def test_hoja_de_metrados_no_redondea_ni_pierde_ceros_al_editar():
    """En la Hoja, editar la descripción relee la fila entera: las medidas
    se mostraban redondeadas a los decimales de metrado (0.125 → «0.13») y
    el 0 como vacío, y así se guardaban. Renombrar dos filas llevaba el
    metrado de 0.45 a 2.43."""
    pid, (p, _) = _proyecto()
    c = d.get_db()
    ops.guardar_planilla(c, p, [
        dict(descripcion='Z-1', n_elementos=4, largo=0.125, ancho=1.5, alto=0.6),
        dict(descripcion='Z-2', n_elementos=2, largo=1.0, ancho=0, alto=1.0)])
    c.commit()
    c.close()
    assert _metrado(p) == pytest.approx(0.45)
    v = _vista(pid)
    v._ir_metrados()
    QApplication.processEvents()
    mv = v._metrados_view
    mv.cargar()
    filas = mv._dim_rows_of(p)
    for r in filas:
        mv.tbl.item(r, 1).setText(mv.tbl.item(r, 1).text() + ' renombrada')
    assert _metrado(p) == pytest.approx(0.45)
    assert _sql("SELECT largo, ancho, parcial FROM metrados_detalle WHERE"
                " partida_id=? ORDER BY orden", p) == [(0.125, 1.5, 0.45),
                                                       (1.0, 0.0, 0.0)]


def test_panel_de_metrados_conserva_la_medida_cero():
    """El panel mostraba un 0 guardado como celda vacía; al editar otra fila
    se reescribía la planilla y esa fila pasaba a valer el producto de las
    demás medidas (3 en vez de 0)."""
    pid, (p, otra) = _proyecto()
    c = d.get_db()
    ops.guardar_planilla(c, p, [
        dict(descripcion='A', n_elementos=2, largo=1.5),
        dict(descripcion='Anulada', n_elementos=3, largo=0)])
    c.commit()
    c.close()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    v._cargar_metrados_auto(p)
    assert v.tbl_met.item(1, 4).text() == '0.0'
    v.tbl_met.item(0, 4).setText('2')
    assert _sql("SELECT largo, parcial FROM metrados_detalle WHERE partida_id=?"
                " ORDER BY orden", p) == [(2.0, 4.0), (0.0, 0.0)]
    assert _metrado(p) == pytest.approx(4.0)


@pytest.mark.parametrize('dec_metrado', [0, 3])
def test_parcial_del_arbol_tras_la_planilla_es_un_monto(dec_metrado):
    """Al guardar la planilla, el parcial del árbol se pintaba con los
    decimales de METRADO y con el símbolo de la moneda («S/ 801.0» con 0
    decimales de metrado); al recargar salía «801.30»."""
    d.set_decimales_metrado(dec_metrado)
    try:
        pid, (p, _) = _proyecto()
        v = _vista(pid)
        v.tree.setCurrentItem(v._id_to_item[p])
        v._cargar_metrados_auto(p)
        v.tbl_met.item(0, 0).setText('A')
        v.tbl_met.item(0, 4).setText('3.333')
        tras_planilla = v._id_to_item[p].text(5)
        v.recargar_partidas()
        assert tras_planilla == v._id_to_item[p].text(5)
    finally:
        d.set_decimales_metrado(2)


@pytest.mark.parametrize('como', ['eliminar', 'cortar'])
def test_quitar_todas_las_filas_del_panel_vacia_la_planilla(como):
    """Quitar TODAS las filas del panel (Supr o Ctrl+X) no llegaba a la BD:
    el guardado silencioso no escribe una tabla vacía, así que el metrado
    seguía igual y las filas volvían al elegir otra vez la partida."""
    pid, (p, _) = _proyecto()
    c = d.get_db()
    ops.guardar_planilla(c, p, [dict(descripcion='A', n_elementos=2, largo=3),
                                dict(descripcion='B', largo=4)])
    c.commit()
    c.close()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    v._cargar_metrados_auto(p)
    v._historial.al_dia()
    v.tbl_met.selectAll()
    (v._met_eliminar_seleccionadas if como == 'eliminar' else v._met_cortar)()
    assert _metrado(p) == 0
    assert _sql("SELECT COUNT(*) FROM metrados_detalle WHERE partida_id=?", p) == [(0,)]
    assert v._id_to_item[p].text(3) == '0.00'
    v._cargar_metrados_auto(p)
    assert not v._met_tiene_datos()
    v._historial.deshacer()
    assert _metrado(p) == pytest.approx(10.0)


@pytest.mark.parametrize('como', ['eliminar', 'cortar', 'boton'])
def test_quitar_todas_las_filas_de_acero_vacia_la_planilla(como):
    """Lo mismo en la planilla de acero: Supr, Ctrl+X o el × de la última
    fila dejaban las filas y el metrado en la BD."""
    pid, (_, _) = _proyecto()
    p = _sql("SELECT id FROM partidas WHERE proyecto_id=? AND unidad='kg'", pid)
    if not p:
        p = _sql("SELECT id FROM partidas WHERE proyecto_id=? AND es_titulo=0"
                 " ORDER BY id DESC LIMIT 1", pid)
    p = p[0][0]
    c = d.get_db()
    c.execute("INSERT INTO acero_detalle (partida_id, orden, descripcion, diametro,"
              " n_estructuras, n_veces, longitud, kg_ml, parcial)"
              " VALUES (?,1,'fila','1/2\"',2,10,5.8,0.994,115.304)", (p,))
    c.execute("UPDATE partidas SET metrado=115.3 WHERE id=?", (p,))
    c.commit()
    c.close()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    v._cargar_metrados_auto(p)
    assert v._met_modo == 'acero'
    if como == 'boton':
        v.tbl_acero.cellWidget(0, 10).click()
    else:
        v.tbl_acero.selectAll()
        (v._acero_eliminar_seleccionadas if como == 'eliminar'
         else v._acero_cortar)()
    assert _metrado(p) == 0
    assert _sql("SELECT COUNT(*) FROM acero_detalle WHERE partida_id=?", p) == [(0,)]


# ── Especificaciones técnicas ────────────────────────────────────────────────

def test_con_un_titulo_elegido_el_editor_de_specs_no_muestra_la_partida_anterior():
    """Al pasar de una partida a un título el ACU quedaba en blanco (#6), pero
    el editor de especificaciones seguía mostrando —y dejando editar— la de
    la partida anterior; lo escrito ahí no se guardaba en ninguna parte."""
    from PySide6.QtTest import QTest
    pid, (p, otra) = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    v.txt_spec.setPlainText('Spec de la zapata')
    v._guardar_spec()
    v.tree.setCurrentItem(v._id_to_item[p].parent())
    QApplication.processEvents()
    assert v.txt_spec.toPlainText() == ''
    assert 'ZAPATAS' not in v.lbl_spec_titulo.text()
    v.tree.setCurrentItem(v._id_to_item[p])
    assert v.txt_spec.toPlainText() == 'Spec de la zapata'


def test_la_ia_no_escribe_especificaciones_en_un_proyecto_aprobado(monkeypatch):
    """«✨ IA» y «Todo» escriben en la BD: en «Aprobado» (specs de solo
    lectura) lo hacían igual."""
    from PySide6.QtWidgets import QMessageBox
    import views.proyecto_view as pv
    pid, (p, _) = _proyecto()
    _sql("UPDATE proyectos SET estado='aprobado' WHERE id=?", pid)
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    avisos, abiertos = [], []
    monkeypatch.setattr(QMessageBox, 'information',
                        staticmethod(lambda *a, **k: avisos.append(a[1])))
    monkeypatch.setattr(pv._DialogIASpec, 'exec', lambda s: abiertos.append(s) or 0)
    monkeypatch.setattr(pv._DialogIATodo, 'exec', lambda s: abiertos.append(s) or 0)
    v._ia_generar_spec()
    v._ia_generar_todo()
    assert abiertos == [] and len(avisos) == 2


def test_generar_todas_las_specs_sin_clave_se_detiene_y_lo_dice(monkeypatch):
    """Sin clave de IA, «Todo» probaba partida por partida con 0,4 s de
    pausa y terminaba en verde: «Completado. 0 especificaciones guardadas»."""
    import views.proyecto_view as pv
    pid, ids = _proyecto()
    d.set_config('api_key', '')
    d.set_config('ia_proveedor', '')
    w = pv._WorkerEspecsTodo(pid, omitir_existentes=False)
    progreso, fin = [], []
    w.progreso.connect(lambda *a: progreso.append(a))
    w.terminado.connect(lambda *a: fin.append(a))
    w.run()
    assert len(progreso) == 1
    assert fin and fin[0][0] == 0 and 'clave' in fin[0][1].lower()


def _html_del_editor(cuerpo: str) -> str:
    """El HTML tal como lo guarda el editor de especificaciones."""
    from PySide6.QtWidgets import QTextEdit
    te = QTextEdit()
    te.setHtml(cuerpo)
    return te.toHtml()


def test_word_de_especificaciones_numera_las_listas_y_conserva_las_tablas(tmp_path):
    """El Word convertía la «1. Lista» del editor en viñetas y deshacía las
    tablas (pegadas de Word o de una web) en un párrafo por celda; el PDF
    sí las mostraba."""
    from docx import Document
    from core import word_reports as wr
    pid, (p, otra) = _proyecto()
    _sql("UPDATE partidas SET especificaciones=? WHERE id=?", _html_del_editor(
        '<p>Pasos:</p><ol><li>Trazo</li><li>Vaciado</li></ol>'
        '<table border="1"><tr><td>Concreto</td><td>210 kg/cm²</td></tr>'
        '<tr><td><b>Acero</b></td><td>4200</td></tr></table><p>Fin</p>'), p)
    _sql("UPDATE partidas SET especificaciones=? WHERE id=?", _html_del_editor(
        '<ol><li>Encofrado</li></ol><ul><li>Viñeta</li></ul>'), otra)
    out = str(tmp_path / 'specs.docx')
    wr.generar_word('especificaciones', pid, out)
    doc = Document(out)
    textos = [x.text for x in doc.paragraphs if x.text.strip()]
    assert '1.\tTrazo' in textos and '2.\tVaciado' in textos
    assert '1.\tEncofrado' in textos            # cada lista empieza en 1
    vin = next(x for x in doc.paragraphs if x.text == 'Viñeta')
    assert vin.style.name == 'List Bullet'
    assert [[c.text for c in f.cells] for f in doc.tables[0].rows] == [
        ['Concreto', '210 kg/cm²'], ['Acero', '4200']]
    assert 'Concreto' not in textos and 'Fin' in textos


# ── Fórmula polinómica ───────────────────────────────────────────────────────

def test_formulas_cubren_el_principal_sin_contar_dos_veces_un_sub():
    """En «Fórmulas…» solo se podían marcar los subpresupuestos, no el
    principal. Una fórmula para el principal tenía que quedar «toda la obra»
    y contaba otra vez el sub de la otra fórmula: en el 397 el reporte daba
    un costo directo total de 600 349,43 para una obra de 446 508,32, y el
    reajuste de EQUIPAMIENTO salía dos veces."""
    from PySide6.QtCore import Qt
    from core import formula_polinomica as fp
    from views.formula_view import FormulasDialog
    pid = 397
    _sql("UPDATE proyectos SET modalidad='Contrata', estado='elaboracion'"
         " WHERE id=?", pid)
    f1 = fp.formula_por_defecto(pid)
    f2 = fp.crear_formula(pid, 'Equipamiento')
    dlg = FormulasDialog(pid)
    _VIVAS.append(dlg)

    def marcar(fila_formula, nombre):
        dlg.lst.setCurrentRow(fila_formula)
        it = next(dlg.lst_subs.item(i) for i in range(dlg.lst_subs.count())
                  if dlg.lst_subs.item(i).text() == nombre)
        it.setCheckState(Qt.Checked)

    dlg.lst.setCurrentRow(0)
    partes = [dlg.lst_subs.item(i).text() for i in range(dlg.lst_subs.count())]
    assert partes[1:] == ['EQUIPAMIENTO'] and len(partes) == 2
    marcar(0, partes[0])
    marcar(1, 'EQUIPAMIENTO')
    cubre = {f['id']: [s['id'] for s in f['subpresupuestos']]
             for f in fp.listar_formulas(pid)}
    assert cubre[f1] == [None] and cubre[f2] == [6]
    cd = d.calcular_totales(pid)[1]['cd']
    cds = [fp.incidencias_por_iu(pid, formula_id=f)['cd'] for f in (f1, f2)]
    assert sum(cds) == pytest.approx(cd, abs=0.05)
