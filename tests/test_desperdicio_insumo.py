# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""% de desperdicio por insumo en el ACU (issue #59, pedido desde España).

Se guarda la cantidad NETA y el % (`acu_items.desperdicio`); la efectiva,
neta × (1 + %/100), sale de UNA función (`database.cantidad_efectiva`, y su
espejo SQL en la vista `acu_hojas`). Aquí se comprueba que el PU, el listado
de insumos, el PDF y el Excel del ACU, los totales y la vista cuentan lo
mismo; que sin desperdicio nada cambia; que viaja al copiar, guardar en la
biblioteca, traer de ella y duplicar, y que Ctrl+Z lo deshace.

Usa una copia temporal del seed, nunca la BD activa.
"""
import io
import os
import re
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QMainWindow             # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                           # noqa: E402
from core import partidas_ops as ops                                # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_VIVAS = []

METRADO = 12.5
# (clave, descripción, tipo, unidad, precio, cuadrilla, cantidad, desperdicio)
LINEAS = (
    ('peon', 'ZZ PEON', 'MO', 'hh', 17.35, 2, 0.8, 0),
    ('cem', 'ZZ CEMENTO', 'MAT', 'bol', 23.17, 0, 9.73, 5),
    ('are', 'ZZ ARENA GRUESA', 'MAT', 'm3', 61.9, 0, 0.52, 10),
    ('agua', 'ZZ AGUA', 'MAT', 'm3', 5.0, 0, 0.186, 0),
    ('var', 'ZZ VARIOS', 'MAT', '%mt', 0, 0, 2, 0),
    ('mez', 'ZZ MEZCLADORA', 'EQ', 'hm', 18.33, 1, 0.4, 0),
    ('bom', 'ZZ BOMBEO', 'SC', 'm3', 30.0, 0, 1.0, 3),
)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    db = str(tmp_path / 'p.db')
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', db)
    d.init_db()
    c = d.get_db()
    yield c
    c.close()


def _proyecto(c):
    """{pid, part, ids: {clave: acu_id}, rec: {clave: recurso_id}}."""
    pid = c.execute("INSERT INTO proyectos (nombre, jornada_laboral, plazo)"
                    " VALUES ('ZZ desperdicio', 8, 60)").lastrowid
    part = c.execute(
        "INSERT INTO partidas (proyecto_id, item, descripcion, unidad, metrado, nivel,"
        " es_titulo, rendimiento) VALUES (?, '01', 'ZZ CONCRETO', 'm3', ?, 1, 0, 20)",
        (pid, METRADO)).lastrowid
    ids, rec = {}, {}
    for k, desc, tipo, und, precio, cuad, cant, desp in LINEAS:
        rec[k] = c.execute(
            "INSERT INTO recursos (codigo, descripcion, tipo, unidad, precio)"
            " VALUES (?,?,?,?,?)", ('Z' + k, desc, tipo, und, precio)).lastrowid
        ids[k] = c.execute(
            "INSERT INTO acu_items (partida_id, recurso_id, cuadrilla, cantidad, precio)"
            " VALUES (?,?,?,?,?)", (part, rec[k], cuad, cant, precio)).lastrowid
        if desp:
            ops.fijar_desperdicio(c, ids[k], desp)
    d._recalcular_pu(c, part)
    c.commit()
    return {'pid': pid, 'part': part, 'ids': ids, 'rec': rec}


def _pu_a_mano():
    """El PU contado aquí, sin las funciones de la app: neta × (1+d/100)."""
    dec = d.get_decimales_ppto()
    tot = {'MO': 0.0, 'MAT': 0.0, 'EQ': 0.0, 'SC': 0.0}
    for k, desc, tipo, und, precio, cuad, cant, desp in LINEAS:
        if und.startswith('%'):
            continue
        ef = round(cant * (1 + desp / 100), d.get_decimales_cant_acu(tipo))
        tot[tipo] += round(ef * precio, dec)
    var = round(2 / 100 * tot['MAT'], dec)        # %MT sobre materiales CON desperdicio
    return round(sum(tot.values()) + var, dec), tot


def _pu(c, part):
    return c.execute("SELECT precio_unitario FROM partidas WHERE id=?", (part,)).fetchone()[0]


# ── La cuenta ────────────────────────────────────────────────────────────────

def test_el_pu_usa_la_cantidad_con_desperdicio(conn):
    x = _proyecto(conn)
    esperado, tot = _pu_a_mano()
    assert _pu(conn, x['part']) == pytest.approx(esperado)
    items, tt = d.get_acu_items(conn, x['part'])
    assert sum(i['parcial'] for i in items) == pytest.approx(esperado)
    cem = next(i for i in items if i['id'] == x['ids']['cem'])
    assert cem['cantidad_neta'] == pytest.approx(9.73)
    assert cem['desperdicio'] == 5
    assert cem['cantidad'] == pytest.approx(10.2165)
    assert cem['parcial'] == pytest.approx(round(10.2165 * 23.17, 2))
    # El %MT toma de base los materiales YA con desperdicio.
    var = next(i for i in items if i['id'] == x['ids']['var'])
    assert var['precio'] == pytest.approx(tot['MAT'])
    # Y la regla vive en un solo sitio: _pu_desde_items cuenta lo mismo.
    assert d.partidas_pu_inconsistente(conn, x['pid']) == []


def test_insumos_totales_y_vista_cuadran(conn):
    x = _proyecto(conn)
    ins = {i['recurso_id']: i for i in d.get_insumos_proyecto(conn, x['pid'])}
    assert ins[x['rec']['cem']]['cantidad_total'] == pytest.approx(round(10.2165 * METRADO, 2))
    assert ins[x['rec']['are']]['cantidad_total'] == pytest.approx(round(0.572 * METRADO, 2))
    assert ins[x['rec']['agua']]['cantidad_total'] == pytest.approx(round(0.186 * METRADO, 2))
    _, tot = d.calcular_totales(x['pid'])
    assert sum(i['parcial_total'] for i in ins.values()) == pytest.approx(tot['cd'])
    assert tot['cd'] == pytest.approx(d.parcial_wysiwyg(METRADO, _pu(conn, x['part'])))
    # La vista acu_hojas (requerimientos, fórmula, parte diario…) también.
    hojas = {r['id']: r['cantidad'] for r in conn.execute(
        "SELECT id, cantidad FROM acu_hojas WHERE partida_id=?", (x['part'],))}
    assert hojas[x['ids']['cem']] == pytest.approx(9.73 * 1.05)
    assert hojas[x['ids']['bom']] == pytest.approx(1.03)
    assert hojas[x['ids']['agua']] == pytest.approx(0.186)


def test_pdf_y_excel_del_acu_imprimen_la_cantidad_efectiva(conn):
    import openpyxl
    import core.exporter as ex
    import core.pdf_reports as pr
    x = _proyecto(conn)
    html = pr._build_html_for('acus', x['pid'])[1]
    fila = next(f for f in re.findall(r'<tr.*?</tr>', html, flags=re.S)
                if 'ZZ CEMENTO' in f)
    celdas = [re.sub('<[^>]+>', '', td).strip()
              for td in re.findall(r'<td[^>]*>.*?</td>', fila, flags=re.S)]
    assert 'desp. 5 %' in celdas[1]
    assert celdas[4] == '10.2165'
    assert celdas[6] == f"{round(10.2165 * 23.17, 2):,.2f}"
    assert f"{_pu(conn, x['part']):,.2f}" in html

    wb = openpyxl.load_workbook(io.BytesIO(ex.exportar_acus(x['pid']).getvalue()))
    fila = next([c.value for c in r] for ws in wb.worksheets for r in ws.iter_rows()
                if any(isinstance(c.value, str) and 'ZZ CEMENTO' in c.value for c in r))
    assert 'desp. 5 %' in fila[1]
    assert fila[5] == pytest.approx(10.2165)
    assert fila[7] == pytest.approx(round(10.2165 * 23.17, 2))
    # El listado de insumos impreso, con la cantidad efectiva del proyecto.
    html_i = pr._build_html_for('insumos', x['pid'])[1]
    assert f"{round(10.2165 * METRADO, 2):,.2f}" in html_i


def test_solo_materiales_y_subcontratos_llevan_desperdicio(conn):
    x = _proyecto(conn)
    for k in ('peon', 'mez', 'var'):
        with pytest.raises(ValueError):
            ops.fijar_desperdicio(conn, x['ids'][k], 5)
        ops.fijar_desperdicio(conn, x['ids'][k], 0)      # cero siempre vale
    for v in (-1, 101):
        with pytest.raises(ValueError):
            ops.fijar_desperdicio(conn, x['ids']['cem'], v)
    assert d.admite_desperdicio('MAT', 'bol') and d.admite_desperdicio('SC', 'm3')
    assert not d.admite_desperdicio('MAT', 'bol', sub_partida_id=7)


# ── Sin desperdicio, nada cambia ─────────────────────────────────────────────

def test_sin_desperdicio_los_numeros_del_seed_son_los_de_antes(conn):
    """La cuenta de antes —sin la columna— y la de ahora dan lo mismo en
    todas las partidas del seed, y la vista acu_hojas devuelve las mismas
    cantidades que la consulta vieja."""
    assert conn.execute("SELECT COUNT(*) FROM acu_items"
                        " WHERE COALESCE(desperdicio, 0) != 0").fetchone()[0] == 0
    partes = [r[0] for r in conn.execute(
        "SELECT DISTINCT partida_id FROM acu_items ORDER BY partida_id")]
    assert len(partes) > 500
    for part in partes:
        viejo = conn.execute(
            "SELECT ai.cantidad, COALESCE(ai.precio, r.precio, 0) AS precio, r.unidad, r.tipo"
            " FROM acu_items ai JOIN recursos r ON r.id=ai.recurso_id"
            " WHERE ai.partida_id=?", (part,)).fetchall()
        assert d._pu_desde_items(viejo) == d._recalcular_pu(conn, part)
    vieja = conn.execute(
        "SELECT id, partida_id, cantidad FROM acu_items WHERE sub_partida_id IS NULL"
        " UNION ALL SELECT h.id, ai.partida_id, h.cantidad * ai.cantidad"
        " FROM acu_items ai JOIN acu_items h ON h.partida_id = ai.sub_partida_id"
        " WHERE ai.sub_partida_id IS NOT NULL ORDER BY 1, 2").fetchall()
    nueva = conn.execute("SELECT id, partida_id, cantidad FROM acu_hojas ORDER BY 1, 2").fetchall()
    assert [tuple(r) for r in vieja] == [tuple(r) for r in nueva]
    for (pid,) in conn.execute("SELECT id FROM proyectos").fetchall():
        _, tot = d.calcular_totales(pid)
        ins = d.get_insumos_proyecto(conn, pid)
        if ins:
            assert sum(i['parcial_total'] for i in ins) == pytest.approx(tot['cd'], abs=0.011)


# ── Copias ───────────────────────────────────────────────────────────────────

def _partida_vacia(c, pid, item):
    return c.execute(
        "INSERT INTO partidas (proyecto_id, item, descripcion, unidad, metrado, nivel,"
        " es_titulo, rendimiento) VALUES (?,?, 'ZZ COPIA', 'm3', 1, 1, 0, 20)",
        (pid, item)).lastrowid


def _desps(c, part):
    """[(recurso_id, desperdicio)] del ACU, ordenado: la composición a comparar."""
    return sorted(tuple(r) for r in c.execute(
        "SELECT recurso_id, COALESCE(desperdicio,0) FROM acu_items"
        " WHERE partida_id=?", (part,)))


def test_se_conserva_al_copiar_un_acu_y_al_pegar_partidas(conn):
    from utils import partidas_clipboard as clip
    x = _proyecto(conn)
    otra = _partida_vacia(conn, x['pid'], '02')
    acu = d.acu_de_pool(conn, 'proj', x['part'])
    d.copiar_items_acu(conn, otra, acu['items'], proyecto_id=x['pid'])
    d._recalcular_pu(conn, otra)
    assert _desps(conn, otra) == _desps(conn, x['part'])
    assert _pu(conn, otra) == _pu(conn, x['part'])

    clip.copiar(conn, [x['part']], x['pid'])
    nuevas = clip.pegar(conn, x['pid'], None)
    assert len(nuevas) == 1
    assert _desps(conn, nuevas[0]) == _desps(conn, x['part'])
    assert d._recalcular_pu(conn, nuevas[0]) == _pu(conn, x['part'])


def test_pegar_en_otro_proyecto_con_otro_precio_recalcula_el_pu(conn):
    """Pegar en un proyecto donde un insumo ya tiene otro precio: la línea
    adopta ese precio («un insumo = un precio por proyecto») y el PU debe
    seguir al ACU. Antes quedaba el PU del origen y la partida pegada salía
    en «PU inconsistente»."""
    from utils import partidas_clipboard as clip
    x = _proyecto(conn)
    otro = conn.execute("INSERT INTO proyectos (nombre, jornada_laboral, plazo)"
                        " VALUES ('ZZ destino', 8, 60)").lastrowid
    ya = _partida_vacia(conn, otro, '01')
    conn.execute("INSERT INTO acu_items (partida_id, recurso_id, cantidad, precio)"
                 " VALUES (?,?,1,40.0)", (ya, x['rec']['cem']))   # allí, a 40
    d._recalcular_pu(conn, ya)
    conn.commit()
    clip.copiar(conn, [x['part']], x['pid'])
    nueva = clip.pegar(conn, otro, None)[0]
    assert conn.execute("SELECT precio FROM acu_items WHERE partida_id=? AND"
                        " recurso_id=?", (nueva, x['rec']['cem'])).fetchone()[0] == 40.0
    assert d.partidas_pu_inconsistente(conn, otro) == []
    assert _pu(conn, nueva) > _pu(conn, x['part'])


def test_se_conserva_en_una_sub_partida_copiada(conn):
    from core import subpartidas as SP
    x = _proyecto(conn)
    sid = SP.crear_desde_partida(conn, x['pid'], x['part'])
    assert _desps(conn, sid) == _desps(conn, x['part'])
    assert _pu(conn, sid) == _pu(conn, x['part'])


# ── Vista: columna, edición, biblioteca, duplicar y Ctrl+Z ───────────────────

@pytest.fixture
def vista(conn):
    from models.usuario import Usuario
    from views.proyecto_view import ProyectoView
    x = _proyecto(conn)
    win = QMainWindow()
    v = ProyectoView(x['pid'], Usuario(id=1, nombre='t', rol='admin'))
    win.setCentralWidget(v)
    _VIVAS.append(win)
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _app.processEvents()
    v.x = x
    v.cargar_acu(x['part'])
    return v


def _fila(v, acu_id):
    return v._acu_row_ids.index(acu_id)


def test_la_columna_va_junto_a_cantidad_y_solo_se_edita_en_mat_y_sc(vista):
    from views.proyecto_view import _COL_DESP_ACU, _COL_INEI_ACU
    v, x = vista, vista.x
    hh = v.tbl_acu.horizontalHeader()
    assert v.tbl_acu.columnCount() == _COL_INEI_ACU + 1
    assert hh.visualIndex(_COL_DESP_ACU) == hh.visualIndex(4) + 1     # tras Cantidad
    assert v.tbl_acu.horizontalHeaderItem(_COL_DESP_ACU).text() == 'Desp. %'
    r = _fila(v, x['ids']['cem'])
    assert v.tbl_acu.item(r, 4).text() == '9.7300'                   # la neta, la tecleada
    assert v.tbl_acu.item(r, _COL_DESP_ACU).text() == '5'
    assert '10.2165' in v.tbl_acu.item(r, 4).toolTip()
    assert v._desp_editable_fila(r)
    assert v._desp_editable_fila(_fila(v, x['ids']['bom']))
    for k in ('peon', 'mez', 'var'):
        assert not v._desp_editable_fila(_fila(v, x['ids'][k]))
    assert not v._desp_editable_fila(0)                               # cabecera


def test_editar_el_desperdicio_recalcula_y_ctrl_z_lo_deshace(vista, conn):
    from core.historial import Historial
    from views.proyecto_view import _COL_DESP_ACU
    v, x = vista, vista.x
    h = Historial(x['pid'])
    antes = _pu(conn, x['part'])
    v._aplicar_cambio_acu(x['ids']['agua'], _COL_DESP_ACU, 20)
    despues = _pu(conn, x['part'])
    agua_ef = round(0.186 * 1.2, 4)
    assert despues == pytest.approx(antes + round(agua_ef * 5, 2) - round(0.186 * 5, 2)
                                    + round(2 / 100 * (round(agua_ef * 5, 2)
                                                       - round(0.186 * 5, 2)), 2), abs=0.011)
    assert v.tbl_acu.item(_fila(v, x['ids']['agua']), _COL_DESP_ACU).text() == '20'
    assert h.revisar()
    h.deshacer()
    assert _pu(conn, x['part']) == antes
    assert conn.execute("SELECT desperdicio FROM acu_items WHERE id=?",
                        (x['ids']['agua'],)).fetchone()[0] == 0


def test_el_desperdicio_se_edita_con_el_teclado(vista, conn):
    """Sin ratón: → desde Cantidad llega a «Desp. %» (va entre Cantidad y
    Precio), Enter abre la celda y Enter guarda. Antes la navegación del
    ACU no conocía la columna: → saltaba a Precio y Enter bajaba de fila.
    Enter también abre la cantidad de un subcontrato."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractItemView
    from views.proyecto_view import _COL_DESP_ACU
    v, x = vista, vista.x
    v.window().show()
    t = v.tbl_acu
    r = _fila(v, x['ids']['agua'])
    t.setFocus()
    t.setCurrentCell(r, 4)
    QTest.keyClick(t, Qt.Key_Right)
    assert (t.currentRow(), t.currentColumn()) == (r, _COL_DESP_ACU)
    QTest.keyClick(t, Qt.Key_Return)
    _app.processEvents()
    assert t.state() == QAbstractItemView.EditingState
    ed = _app.focusWidget()
    ed.selectAll()
    QTest.keyClicks(ed, '15')
    QTest.keyClick(ed, Qt.Key_Return)
    for _ in range(3):
        _app.processEvents()
    assert conn.execute("SELECT desperdicio FROM acu_items WHERE id=?",
                        (x['ids']['agua'],)).fetchone()[0] == 15
    v.cargar_acu(x['part'])
    t.setFocus()
    t.setCurrentCell(_fila(v, x['ids']['bom']), 4)
    QTest.keyClick(t, Qt.Key_Return)
    _app.processEvents()
    assert t.state() == QAbstractItemView.EditingState


def test_cambiar_el_tipo_del_insumo_desde_el_acu_recalcula_el_pu(vista, conn, monkeypatch):
    """«Editar» de una línea del ACU cambia el tipo o la unidad del insumo,
    que entran en la cuenta (la base del %MT). El PU de la partida debe
    seguir al ACU; antes el árbol se quedaba con el de antes."""
    import views.proyecto_view as PV
    v, x = vista, vista.x

    class _Dlg:
        def __init__(self, rec, parent):
            self.rec = rec

        def exec(self):
            return PV.QDialog.Accepted

        def datos(self):
            return {'descripcion': self.rec['descripcion'], 'unidad': 'm3',
                    'tipo': 'SC', 'indice_inei': '', 'proveedor': ''}

    monkeypatch.setattr(PV, '_EditarRecursoDialog', _Dlg)
    antes = _pu(conn, x['part'])
    v._editar_recurso_de_acu(x['ids']['agua'])         # MAT → SC: sale de la base del %MT
    assert _pu(conn, x['part']) != antes
    assert d.partidas_pu_inconsistente(conn, x['pid']) == []


def test_reemplazar_un_insumo_que_esta_dos_veces_en_el_acu(vista, conn, monkeypatch):
    """Insumos ▸ Reemplazar por…: si el insumo está dos veces en un ACU
    («Asignar ACU → Agregar», importaciones), se reemplazan las dos y quedan
    en una línea, con la misma cantidad efectiva. Antes solo cambiaba la
    primera y el insumo viejo seguía en el proyecto."""
    import views.proyecto_view as PV
    v, x = vista, vista.x
    conn.execute("INSERT INTO acu_items (partida_id, recurso_id, cuadrilla, cantidad, precio)"
                 " VALUES (?,?,0,1.0,23.17)", (x['part'], x['rec']['cem']))
    d._recalcular_pu(conn, x['part'])
    nuevo = conn.execute("INSERT INTO recursos (codigo, descripcion, tipo, unidad, precio)"
                         " VALUES ('Zcem2','ZZ CEMENTO 2','MAT','bol',23.17)").lastrowid
    conn.commit()
    pu = _pu(conn, x['part'])

    class _Dlg:
        selected_id = nuevo

        def __init__(self, *a, **k):
            pass

        def exec(self):
            return PV.QDialog.Accepted

    monkeypatch.setattr(PV, '_SeleccionarRecursoDialog', _Dlg)
    monkeypatch.setattr(PV.QMessageBox, 'information', lambda *a, **k: None)
    v._ins_reemplazar_recurso(x['rec']['cem'], 'ZZ CEMENTO')
    assert conn.execute("SELECT COUNT(*) FROM acu_items WHERE recurso_id=?",
                        (x['rec']['cem'],)).fetchone()[0] == 0
    filas = conn.execute("SELECT cantidad, desperdicio FROM acu_items WHERE recurso_id=?",
                         (nuevo,)).fetchall()
    assert len(filas) == 1 and filas[0][1] == 5
    assert filas[0][0] == pytest.approx(9.73 + 1.0 / 1.05)
    assert _pu(conn, x['part']) == pytest.approx(pu, abs=0.011)


def test_en_revision_el_acu_no_acepta_pegar_ni_quitar_insumos(vista, conn, monkeypatch):
    """Un proyecto «En revisión» es de solo lectura: Ctrl+V en el ACU y
    Supr (o «Eliminar» del menú) sobre un insumo no deben cambiarlo. Antes
    pegaban y borraban líneas sin preguntar por el estado."""
    import views.proyecto_view as PV
    v, x = vista, vista.x
    avisos = []
    monkeypatch.setattr(PV.QMessageBox, 'information', lambda *a, **k: avisos.append(a))
    v.tbl_acu.selectAll()
    v._copiar_acu_seleccionados()
    assert v._acu_clipboard
    conn.execute("UPDATE proyectos SET estado='revision' WHERE id=?", (x['pid'],))
    conn.commit()
    antes = conn.execute("SELECT COUNT(*) FROM acu_items WHERE partida_id=?",
                         (x['part'],)).fetchone()[0]
    v._pegar_acu()
    v._eliminar_acu_item(x['ids']['cem'])
    assert conn.execute("SELECT COUNT(*) FROM acu_items WHERE partida_id=?",
                        (x['part'],)).fetchone()[0] == antes
    assert len(avisos) == 2


def test_en_mano_de_obra_no_se_guarda(vista, conn, monkeypatch):
    import views.proyecto_view as PV
    avisos = []
    monkeypatch.setattr(PV.QMessageBox, 'warning', lambda *a, **k: avisos.append(a))
    v, x = vista, vista.x
    antes = _pu(conn, x['part'])
    v._aplicar_cambio_acu(x['ids']['peon'], PV._COL_DESP_ACU, 10)
    assert avisos and _pu(conn, x['part']) == antes


def test_biblioteca_ida_y_vuelta_y_duplicar(vista, conn, monkeypatch):
    import views.proyecto_view as PV
    import views.guardar_biblioteca_dialog as GB
    import views.partida_form_dialog as F
    monkeypatch.setattr(PV.QMessageBox, 'information', lambda *a, **k: None)
    v, x = vista, vista.x

    def _exec_nuevo(self):
        self.rb_nuevo.setChecked(True)
        self.inp_grupo.setText('ZZ PRUEBAS')
        self._aceptar()
        return PV.QDialog.Accepted
    monkeypatch.setattr(GB.GuardarBibliotecaDialog, 'exec', _exec_nuevo)
    v._guardar_en_biblioteca()
    cu = conn.execute("SELECT MAX(id) FROM biblioteca_cu").fetchone()[0]
    bib = sorted(tuple(r) for r in conn.execute(
        "SELECT recurso_id, desperdicio FROM biblioteca_acu_items WHERE cu_id=?", (cu,)))
    assert bib == _desps(conn, x['part'])
    assert conn.execute("SELECT costo_unitario FROM biblioteca_cu WHERE id=?",
                        (cu,)).fetchone()[0] == _pu(conn, x['part'])

    otra = _partida_vacia(conn, x['pid'], '02')
    ops.copiar_acu_biblioteca(conn, x['pid'], otra, cu)
    assert _desps(conn, otra) == _desps(conn, x['part'])
    assert _pu(conn, otra) == _pu(conn, x['part'])
    conn.commit()

    class _Dlg:
        def __init__(self, *a, **k): pass
        def exec(self): return 1
    monkeypatch.setattr(F, 'PartidaFormDialog', _Dlg)
    v._duplicar_partida(x['part'])
    nuevo = v._partida_actual_id
    assert nuevo not in (x['part'], otra)
    assert _desps(conn, nuevo) == _desps(conn, x['part'])
    assert d._recalcular_pu(conn, nuevo) == _pu(conn, x['part'])


def test_copiar_y_pegar_insumos_del_acu(vista, conn):
    v, x = vista, vista.x
    v.tbl_acu.selectAll()
    v._copiar_acu_seleccionados()
    otra = _partida_vacia(conn, x['pid'], '02')
    conn.commit()
    v.recargar_partidas()
    v.cargar_acu(otra)
    v._pegar_acu()
    assert _desps(conn, otra) == _desps(conn, x['part'])
    assert _pu(conn, otra) == _pu(conn, x['part'])


# ── MCP ──────────────────────────────────────────────────────────────────────

def test_mcp_lee_y_escribe_el_desperdicio(conn, tmp_path):
    from core import mcp_deshacer
    from core.mcp_operaciones import ErrorMCP, Operaciones
    from models.usuario import Usuario
    x = _proyecto(conn)
    conn.execute("INSERT OR IGNORE INTO usuarios (id,nombre,username,email,password_hash,"
                 "rol) VALUES (1,'t','t','t@x','h','admin')")
    conn.commit()
    o = Operaciones(Usuario(id=1, rol='admin'), mcp_deshacer.Pila(tmp_path / 'pila'))
    acu = o.get_acu(x['part'])
    cem = next(r for r in acu['resources'] if r['resource_id'] == x['rec']['cem'])
    assert (cem['quantity'], cem['waste_pct']) == (pytest.approx(9.73), 5)
    assert cem['quantity_with_waste'] == pytest.approx(10.2165)
    o.edit_acu(x['part'], changes=[{'resource_id': x['rec']['agua'], 'waste_pct': 10}])
    conn2 = d.get_db()
    assert conn2.execute("SELECT desperdicio FROM acu_items WHERE id=?",
                         (x['ids']['agua'],)).fetchone()[0] == 10
    conn2.close()
    with pytest.raises(ErrorMCP):
        o.edit_acu(x['part'], changes=[{'resource_id': x['rec']['peon'], 'waste_pct': 10}])
