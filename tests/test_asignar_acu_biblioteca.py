"""«Asignar ACU de la biblioteca» a partidas que ya existen.

Pedido de Sergio (30-11-2026): importó de Excel, o armó primero títulos,
partidas y metrados, y quiere ponerle a «Carpeta de cemento en sector cocina»
el ACU de «Carpeta de concreto» de su biblioteca SIN cambiarle el nombre.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest                                               # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox     # noqa: E402

import core.database as d                                   # noqa: E402

_app = QApplication.instance() or QApplication([])

PID = 397  # PLAZA PRINCIPAL DE YANQUE (seed público)
CU = 20    # SOLADO DE CONCRETO SIMPLE 1:12 E=10 CM. — M2, rend. 40, 9 insumos
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_asignar_acu_test.db')
os.close(_fd)


def _bd_fresca():
    shutil.copy(SEED, _tmpdb)
    d.DB_PATH = _tmpdb
    d.init_db()
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado='elaboracion' WHERE id=?", (PID,))
    conn.commit()
    conn.close()


_bd_fresca()

from views.proyecto_view import ProyectoView                # noqa: E402
from views import agregar_partida_dialog as apd             # noqa: E402
from views import aviso_precios_dialog as apre              # noqa: E402
from models.usuario import Usuario                          # noqa: E402

_VIVAS = []


def teardown_module(_m):
    for w in _VIVAS:
        w.hide()
        w.deleteLater()
    QApplication.processEvents()


def _uno(sql, *args):
    conn = d.get_db()
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def _id_de(item: str) -> int:
    return _uno("SELECT id FROM partidas WHERE proyecto_id=? AND item=?"
                " AND sub_presupuesto_id IS NULL", PID, item)[0]


def _partida(pid):
    return tuple(_uno("SELECT descripcion, unidad, metrado, rendimiento,"
                      " precio_unitario FROM partidas WHERE id=?", pid))


def _insumos(pid):
    conn = d.get_db()
    try:
        return sorted((r[0], round(r[1] or 0, 6), round(r[2] or 0, 6)) for r in conn.execute(
            "SELECT recurso_id, cuadrilla, cantidad FROM acu_items WHERE partida_id=?",
            (pid,)))
    finally:
        conn.close()


def _pu_de_referencia():
    """PU que da el mismo ACU entrando como partida NUEVA desde la biblioteca."""
    from core.partidas_ops import insertar_desde_biblioteca
    conn = d.get_db()
    try:
        nuevo = insertar_desde_biblioteca(conn, PID, CU, '99.99', None, False)
        r = conn.execute("SELECT precio_unitario, rendimiento FROM partidas"
                         " WHERE id=?", (nuevo,)).fetchone()
        ins = sorted((x[0], round(x[1] or 0, 6), round(x[2] or 0, 6)) for x in conn.execute(
            "SELECT recurso_id, cuadrilla, cantidad FROM acu_items WHERE partida_id=?",
            (nuevo,)))
        return r[0], r[1], ins
    finally:
        conn.rollback()
        conn.close()


# ── Núcleo ───────────────────────────────────────────────────────────────────

def test_reemplazar_conserva_nombre_unidad_y_metrado():
    from core.partidas_ops import asignar_acu_biblioteca
    _bd_fresca()
    pid = _id_de('03.01.01')
    desc, uni, met, _rend, _pu = _partida(pid)
    pu_ref, rend_ref, ins_ref = _pu_de_referencia()
    conn = d.get_db()
    res = asignar_acu_biblioteca(conn, [pid], CU, reemplazar=True)
    conn.commit()
    conn.close()
    assert res == {'asignadas': [pid], 'titulos': 0}
    d2, u2, m2, rend2, pu2 = _partida(pid)
    assert (d2, u2, m2) == (desc, uni, met)          # lo de la partida, intacto
    assert rend2 == rend_ref                          # el rendimiento del ACU
    assert _insumos(pid) == ins_ref                   # exactamente sus insumos
    assert abs(pu2 - pu_ref) < 1e-9                   # mismo PU que una nueva


def test_agregar_suma_insumos_y_conserva_el_rendimiento():
    from core.partidas_ops import asignar_acu_biblioteca
    from core.database import _rn
    _bd_fresca()
    pid = _id_de('03.01.01')
    antes = _insumos(pid)
    rend = _partida(pid)[3]
    conn = d.get_db()
    asignar_acu_biblioteca(conn, [pid], CU, reemplazar=False)
    conn.commit()
    jornada = conn.execute("SELECT jornada_laboral FROM proyectos WHERE id=?",
                           (PID,)).fetchone()[0] or 8
    filas = conn.execute(
        "SELECT ai.cuadrilla, ai.cantidad, r.tipo, r.unidad FROM acu_items ai"
        " JOIN recursos r ON r.id=ai.recurso_id WHERE ai.partida_id=?",
        (pid,)).fetchall()
    conn.close()
    n_cu = _uno("SELECT COUNT(*) FROM biblioteca_acu_items WHERE cu_id=?", CU)[0]
    assert len(filas) == len(antes) + n_cu
    assert _partida(pid)[3] == rend                   # rendimiento de la partida
    # La mano de obra copiada se recalculó con ESE rendimiento (50, no 40).
    mo = [f for f in filas if f['tipo'] == 'MO' and (f['cuadrilla'] or 0) > 0]
    assert mo
    for f in mo:
        esperado = f['cuadrilla'] / rend * jornada
        assert abs(f['cantidad'] - esperado) < 1e-3, (f['cantidad'], esperado)


def test_salta_titulos_y_falla_con_un_acu_inexistente():
    from core.partidas_ops import asignar_acu_biblioteca
    _bd_fresca()
    conn = d.get_db()
    try:
        res = asignar_acu_biblioteca(conn, [_id_de('03'), _id_de('03.01.01')], CU)
        assert res == {'asignadas': [_id_de('03.01.01')], 'titulos': 1}
        assert conn.execute("SELECT COUNT(*) FROM acu_items WHERE partida_id=?",
                            (_id_de('03'),)).fetchone()[0] == 0
        with pytest.raises(ValueError):
            asignar_acu_biblioteca(conn, [_id_de('01.01')], 10 ** 9)
    finally:
        conn.rollback()
        conn.close()


# ── Diálogo ──────────────────────────────────────────────────────────────────

def _dialogo(ids, buscar='SOLADO DE CONCRETO SIMPLE 1:12'):
    dlg = apd.AsignarAcuDialog(PID, ids)
    _VIVAS.append(dlg)
    dlg.inp_bib.setText(buscar)
    dlg._buscar_biblioteca()
    return dlg


def _fila(dlg, cu_id):
    return next(f for f in dlg._cu_rows if f.cu_id == cu_id)


def test_el_dialogo_elige_un_solo_acu_y_no_muestra_pestanas():
    _bd_fresca()
    dlg = _dialogo([_id_de('03.01.01')], buscar='CONCRETO')
    assert dlg._tabs.isHidden()
    assert dlg.windowTitle() == 'Asignar ACU de la biblioteca'
    assert dlg.btn_agregar_bib.text() == 'Asignar'
    a, b = dlg._cu_rows[0], dlg._cu_rows[1]
    a.set_checked(True)
    b.set_checked(True)
    assert not a.is_checked() and b.is_checked()
    assert dlg._seleccionados == {b.cu_id}
    a.clicked.emit(a.cu_id)                          # un clic en la fila la elige
    assert a.is_checked() and not b.is_checked()


def test_con_insumos_pregunta_y_reemplazar_deja_solo_los_del_acu(monkeypatch):
    _bd_fresca()
    pid = _id_de('03.01.01')
    _pu, _rend, ins_ref = _pu_de_referencia()
    preguntas = []

    def _exec(caja):
        preguntas.append(caja.text())
        reemp = next(b for b in caja.buttons() if b.text() == 'Reemplazar')
        monkeypatch.setattr(caja, 'clickedButton', lambda: reemp)

    monkeypatch.setattr(QMessageBox, 'exec', _exec)
    monkeypatch.setattr(apre, 'preguntar_precios', lambda *a: apre.CON_PRECIOS)
    dlg = _dialogo([pid])
    _fila(dlg, CU).set_checked(True)
    dlg._agregar_desde_biblioteca()
    assert preguntas == ['La partida ya tiene insumos.']
    assert dlg.resultado['asignadas'] == [pid]
    assert _insumos(pid) == ins_ref


def test_unidad_distinta_avisa_y_se_puede_cancelar(monkeypatch):
    _bd_fresca()
    pid = _id_de('03.02.01')                           # M3, el ACU es M2
    antes = _insumos(pid)
    avisos = []
    monkeypatch.setattr(QMessageBox, 'question',
                        lambda *a, **k: avisos.append(a[2]) or QMessageBox.No)
    dlg = _dialogo([pid])
    _fila(dlg, CU).set_checked(True)
    dlg._agregar_desde_biblioteca()
    assert avisos and 'M2' in avisos[0] and 'M3' in avisos[0]
    assert dlg.resultado is None and _insumos(pid) == antes


# ── En la vista: menú, varias partidas y Ctrl+Z ──────────────────────────────

def _vista():
    _bd_fresca()
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _VIVAS.append(v)
    return v


def _seleccionar(v, *ids):
    v.tree.clearSelection()
    v.tree.setCurrentItem(v._id_to_item[ids[0]])
    for i in ids:
        v._id_to_item[i].setSelected(True)


def test_el_menu_del_arbol_lo_ofrece(monkeypatch):
    from PySide6.QtWidgets import QMenu
    import views.proyecto_view as pv
    v = _vista()
    textos = []

    class _Menu(QMenu):
        def exec(self, *a):
            textos.extend(x.text() for x in self.actions())

    monkeypatch.setattr(pv, 'QMenu', _Menu)
    _seleccionar(v, _id_de('03.01.01'))
    rect = v.tree.visualItemRect(v._id_to_item[_id_de('03.01.01')])
    v._menu_partida(rect.center())
    assert 'Asignar ACU de la biblioteca…' in textos


def test_varias_partidas_de_una_vez_y_ctrl_z_lo_deshace(monkeypatch):
    v = _vista()
    QApplication.processEvents()                       # arranca el historial
    v._historial.al_dia()
    ids = [_id_de('03.01.01'), _id_de('01.01')]
    antes = {i: (_partida(i), _insumos(i)) for i in ids}
    _, tot0 = d.calcular_totales(PID)

    def _exec(dlg):
        dlg.inp_bib.setText('SOLADO DE CONCRETO SIMPLE 1:12')
        dlg._buscar_biblioteca()
        _fila(dlg, CU).set_checked(True)
        dlg._agregar_desde_biblioteca()
        return 1

    def _caja(caja):
        reemp = next(b for b in caja.buttons() if b.text() == 'Reemplazar')
        monkeypatch.setattr(caja, 'clickedButton', lambda: reemp)

    monkeypatch.setattr(apd.AsignarAcuDialog, 'exec', _exec)
    monkeypatch.setattr(QMessageBox, 'exec', _caja)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(apre, 'preguntar_precios', lambda *a: apre.CON_PRECIOS)
    _seleccionar(v, *ids)
    v._asignar_acu_biblioteca()
    ins_ref = _pu_de_referencia()[2]
    for i in ids:
        assert _partida(i)[:3] == antes[i][0][:3]     # nombre, unidad, metrado
        assert _insumos(i) == ins_ref
    _, tot1 = d.calcular_totales(PID)
    assert tot1['cd'] != tot0['cd']
    QApplication.processEvents()
    v._historial.al_dia()
    v._historial.deshacer()
    for i in ids:
        assert (_partida(i), _insumos(i)) == antes[i]
