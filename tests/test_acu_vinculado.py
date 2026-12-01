"""ACU vinculado (issue #45): partidas que comparten el mismo análisis.

Un usuario pidió «copiar con referencia», como la partida compartida de S10:
varias partidas con el mismo ACU que se actualizan juntas. La propagación
vive en `database._recalcular_pu` (ver `core/acu_vinculo.py`).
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

PID = 397  # PLAZA PRINCIPAL DE YANQUE (seed público)
CU = 20    # biblioteca: SOLADO DE CONCRETO SIMPLE 1:12 E=10 CM. — M2
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_acu_vinculado_test.db')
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

from core import acu_vinculo as av                          # noqa: E402
from core import partidas_ops as ops                        # noqa: E402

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
        return sorted((r[0], r[1], round(r[2] or 0, 6), round(r[3] or 0, 6),
                       round(r[4] or 0, 6)) for r in conn.execute(
            "SELECT recurso_id, sub_partida_id, cuadrilla, cantidad, precio"
            " FROM acu_items WHERE partida_id=?", (pid,)))
    finally:
        conn.close()


def _con(f, *a, **k):
    conn = d.get_db()
    try:
        r = f(conn, *a, **k)
        conn.commit()
        return r
    finally:
        conn.close()


def _sin_inconsistencias():
    conn = d.get_db()
    try:
        return d.partidas_pu_inconsistente(conn, PID) == []
    finally:
        conn.close()


# Encofrado de sardinel de jardinería (M2) manda; encofrado de sardinel y
# corte superficial (M2) se vinculan.
A, B, C = '04.02.02', '05.04.01', '03.01.01'


def _grupo():
    _bd_fresca()
    a, b, c = _id_de(A), _id_de(B), _id_de(C)
    res = _con(av.vincular, [a, b, c], a)
    assert sorted(res['vinculadas']) == sorted([b, c])
    return a, b, c


def _iguales(*ids):
    ref = _insumos(ids[0])
    pu, rend = _partida(ids[0])[4], _partida(ids[0])[3]
    return all(_insumos(i) == ref and _partida(i)[3:] == (rend, pu) for i in ids)


# ── Núcleo ───────────────────────────────────────────────────────────────────

def test_vincular_copia_el_acu_de_la_que_manda_y_nada_mas():
    _bd_fresca()
    a, b, c = _id_de(A), _id_de(B), _id_de(C)
    antes = {i: _partida(i) for i in (a, b, c)}
    ins_a = _insumos(a)
    _con(av.vincular, [a, b, c], a)
    assert _iguales(a, b, c) and _insumos(b) == ins_a
    for i in (b, c):
        assert _partida(i)[:3] == antes[i][:3]        # nombre, unidad, metrado
    assert _partida(a) == antes[a]                     # la que manda no cambia
    assert _sin_inconsistencias()
    conn = d.get_db()
    assert {x['id'] for x in av.companeras(conn, a)} == {b, c}
    conn.close()


def test_editar_un_insumo_se_propaga_al_grupo():
    a, b, c = _grupo()
    ai = _uno("SELECT ai.id FROM acu_items ai JOIN recursos r ON r.id=ai.recurso_id"
              " WHERE ai.partida_id=? AND r.tipo='MAT' LIMIT 1", b)[0]
    pu0 = _partida(a)[4]
    conn = d.get_db()
    conn.execute("UPDATE acu_items SET cantidad=cantidad*3 WHERE id=?", (ai,))
    d._recalcular_pu(conn, b)                          # edita desde B: B manda
    conn.commit()
    conn.close()
    assert _partida(a)[4] != pu0
    assert _iguales(a, b, c)
    assert _sin_inconsistencias()


def test_agregar_y_quitar_insumos_se_propaga():
    a, b, c = _grupo()
    n = len(_insumos(a))
    rec = _uno("SELECT id FROM recursos WHERE tipo='MAT' AND id NOT IN"
               " (SELECT recurso_id FROM acu_items WHERE partida_id=?) LIMIT 1", a)[0]
    conn = d.get_db()
    ops.insertar_insumo(conn, c, rec, cantidad=2.5)
    d._recalcular_pu(conn, c)
    conn.commit()
    conn.close()
    assert len(_insumos(a)) == len(_insumos(b)) == n + 1 and _iguales(a, b, c)
    conn = d.get_db()
    conn.execute("DELETE FROM acu_items WHERE partida_id=? AND recurso_id=?", (a, rec))
    d._recalcular_pu(conn, a)
    conn.commit()
    conn.close()
    assert len(_insumos(c)) == n and _iguales(a, b, c)
    assert _sin_inconsistencias()


def test_el_rendimiento_se_propaga_con_sus_cantidades():
    a, b, c = _grupo()
    _con(ops.aplicar_rendimiento, b, 7.0)
    assert _partida(a)[3] == _partida(c)[3] == 7.0
    assert _iguales(a, b, c)
    assert _sin_inconsistencias()


def test_metrado_y_descripcion_no_se_propagan():
    a, b, c = _grupo()
    met_b, desc_b = _partida(b)[2], _partida(b)[0]
    _con(ops.fijar_metrado, a, 1234.5)
    conn = d.get_db()
    conn.execute("UPDATE partidas SET descripcion='OTRA COSA' WHERE id=?", (a,))
    d._recalcular_pu(conn, a)
    conn.commit()
    conn.close()
    assert _partida(b)[:3:2] == (desc_b, met_b)
    assert _partida(a)[2] == 1234.5


def test_asignar_de_la_biblioteca_llega_al_grupo_una_sola_vez():
    a, b, c = _grupo()
    res = _con(ops.asignar_acu_biblioteca, [b], CU, reemplazar=True)
    assert res['asignadas'] == [b]
    assert _iguales(a, b, c)
    n = len(_insumos(a))
    # Agregar a dos del mismo grupo NO duplica: el grupo se asigna una vez.
    _con(ops.asignar_acu_biblioteca, [a, c], CU, reemplazar=False)
    n_cu = _uno("SELECT COUNT(*) FROM biblioteca_acu_items WHERE cu_id=?", CU)[0]
    assert len(_insumos(b)) == n + n_cu
    assert _iguales(a, b, c)
    assert _sin_inconsistencias()


def test_desvincular_deja_de_propagar():
    a, b, c = _grupo()
    assert _con(av.desvincular, [b]) == 1
    ins_b = _insumos(b)
    _con(ops.aplicar_rendimiento, a, 3.0)
    assert _insumos(b) == ins_b and _partida(b)[3] != 3.0
    assert _iguales(a, c)
    _con(av.desvincular, [c])                          # A queda sola: sin grupo
    assert _uno("SELECT acu_vinculo FROM partidas WHERE id=?", a)[0] is None


def test_vincular_avisa_unidad_distinta_y_salta_titulos():
    _bd_fresca()
    a, m3, tit = _id_de(A), _id_de('03.02.01'), _id_de('03')
    res = _con(av.vincular, [a, m3, tit], a)
    assert res['vinculadas'] == [m3]
    assert res['unidad_distinta'] == [m3]
    assert res['omitidas'] == 1
    with pytest.raises(ValueError):
        _con(av.vincular, [a, m3], tit)


def test_pegar_en_otro_proyecto_no_arrastra_el_vinculo():
    from utils import partidas_clipboard as pc
    a, b, c = _grupo()
    conn = d.get_db()
    otro = conn.execute("SELECT id FROM proyectos WHERE id<>? LIMIT 1",
                        (PID,)).fetchone()[0]
    pc.copiar(conn, [b], PID)
    nuevos = pc.pegar(conn, otro, None)
    pc.copiar(conn, [b], PID)
    aqui = pc.pegar(conn, PID, None)
    conn.commit()
    vinc = [conn.execute("SELECT acu_vinculo FROM partidas WHERE id=?",
                         (i,)).fetchone()[0] for i in nuevos + aqui]
    conn.close()
    assert nuevos and aqui and vinc == [None, None]


def test_el_mcp_propaga_al_editar_el_acu(tmp_path):
    from core import mcp_deshacer
    from core.mcp_operaciones import Operaciones
    from models.usuario import Usuario
    a, b, c = _grupo()
    conn = d.get_db()
    conn.execute("INSERT OR IGNORE INTO usuarios (id,nombre,username,email,"
                 "password_hash,rol) VALUES (1,'t','t','t@x','h','admin')")
    conn.commit()
    conn.close()
    mcp = Operaciones(Usuario(id=1, rol='admin'), mcp_deshacer.Pila(tmp_path / 'pila'))
    r = next(x for x in mcp.get_acu(c)["resources"]
             if x["type"] == "MAT" and not x["unit"].startswith('%'))
    mcp.edit_acu(c, changes=[{"resource_id": r["resource_id"], "quantity": 9}])
    assert _iguales(a, b, c)
    assert any(x[0] == r["resource_id"] and x[3] == 9 for x in _insumos(a))
    mcp.undo_last()
    assert not any(x[0] == r["resource_id"] and x[3] == 9 for x in _insumos(a))


# ── En la vista: menú, edición en el panel y Ctrl+Z ──────────────────────────

def _vista():
    from views.proyecto_view import ProyectoView
    from models.usuario import Usuario
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _VIVAS.append(v)
    QApplication.processEvents()                       # arranca el historial
    v._historial.al_dia()
    return v


def test_vincular_desde_el_menu_y_ctrl_z_lo_deshace(monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox
    import views.proyecto_view as pv
    _bd_fresca()
    v = _vista()
    a, b, c = _id_de(A), _id_de(B), _id_de(C)
    antes = {i: (_partida(i), _insumos(i)) for i in (a, b, c)}
    v.tree.clearSelection()
    v.tree.setCurrentItem(v._id_to_item[a])
    for i in (a, b, c):
        v._id_to_item[i].setSelected(True)
    textos = []

    class _Menu(QMenu):
        def exec(self, *x):
            textos.extend(t.text() for t in self.actions())

    monkeypatch.setattr(pv, 'QMenu', _Menu)
    v._menu_partida(v.tree.visualItemRect(v._id_to_item[a]).center())
    assert 'Vincular ACU…' in textos and 'Desvincular ACU' not in textos

    monkeypatch.setattr(QInputDialog, 'getItem',
                        lambda _p, _t, _l, items, cur, _e: (items[cur], True))
    monkeypatch.setattr(QMessageBox, 'question', lambda *x, **k: QMessageBox.Yes)
    v._vincular_acu([a, b, c])
    assert _iguales(a, b, c)
    v.cargar_acu(a)
    assert v._btn_acu_vinculo.isVisibleTo(v)
    assert v._btn_acu_vinculo.text() == 'Vinculado con 2 partidas'

    # Editar una cantidad en el panel del ACU de A llega a B y C…
    QApplication.processEvents()
    v._historial.al_dia()
    ins_grupo = _insumos(a)
    ai = _uno("SELECT ai.id FROM acu_items ai JOIN recursos r ON r.id=ai.recurso_id"
              " WHERE ai.partida_id=? AND r.tipo='MAT' AND substr(r.unidad,1,1)<>'%'"
              " LIMIT 1", a)[0]
    v._aplicar_cambio_acu(ai, 4, 99.0)
    assert _iguales(a, b, c) and _insumos(b) != ins_grupo
    tb = v._id_to_item[b].text(4)
    assert tb == v._id_to_item[a].text(4)              # el árbol ya lo muestra

    # …y un Ctrl+Z revierte el grupo entero.
    QApplication.processEvents()
    v._historial.al_dia()
    v._historial.deshacer()
    assert all(_insumos(i) == ins_grupo for i in (a, b, c))
    v._historial.deshacer()                            # deshace el vínculo
    for i in (a, b, c):
        assert (_partida(i), _insumos(i)) == antes[i]
    assert _uno("SELECT acu_vinculo FROM partidas WHERE id=?", b)[0] is None


def test_borradas_las_companeras_no_ofrece_desvincular(monkeypatch):
    """Al borrar las demás partidas del grupo, la que queda no comparte
    nada: el menú no debe ofrecer «Desvincular ACU» (lo hacía porque la
    partida conserva su clave de grupo)."""
    from PySide6.QtWidgets import QMenu
    import views.proyecto_view as pv
    a, b, c = _grupo()
    v = _vista()
    conn = d.get_db()
    conn.execute("DELETE FROM partidas WHERE id IN (?,?)", (b, c))
    conn.commit()
    conn.close()
    v.recargar_partidas()
    textos = []

    class _Menu(QMenu):
        def exec(self, *x):
            textos.extend(t.text() for t in self.actions())

    monkeypatch.setattr(pv, 'QMenu', _Menu)
    v.tree.clearSelection()
    v.tree.setCurrentItem(v._id_to_item[a])
    v._id_to_item[a].setSelected(True)
    v._menu_partida(v.tree.visualItemRect(v._id_to_item[a]).center())
    assert 'Desvincular ACU' not in textos


def test_duplicar_suelta_o_vinculada(monkeypatch):
    from views import partida_form_dialog as pfd
    _bd_fresca()
    v = _vista()
    a = _id_de(A)
    monkeypatch.setattr(pfd.PartidaFormDialog, 'exec', lambda self: 1)

    def _nueva(antes):
        ultima = _uno("SELECT MAX(id) FROM partidas WHERE proyecto_id=?", PID)[0]
        return ultima if ultima != antes else None

    tope = _uno("SELECT MAX(id) FROM partidas WHERE proyecto_id=?", PID)[0]
    v._duplicar_partida(a, vincular=True)
    copia = _nueva(tope)
    assert copia and _iguales(a, copia)
    conn = d.get_db()
    assert [x['id'] for x in av.companeras(conn, a)] == [copia]
    conn.close()
    # «Duplicar» a secas da una copia suelta aunque la original esté vinculada.
    v._duplicar_partida(a)
    suelta = _nueva(copia)
    assert suelta and _uno("SELECT acu_vinculo FROM partidas WHERE id=?",
                           suelta)[0] is None


def test_el_desperdicio_por_insumo_se_propaga_al_grupo():
    """#59 × #45: el % de desperdicio viaja con el insumo, o los PU del
    grupo diferirían."""
    from core import partidas_ops
    a, b, c = _grupo()
    ai = _uno("SELECT ai.id FROM acu_items ai JOIN recursos r ON r.id=ai.recurso_id"
              " WHERE ai.partida_id=? AND r.tipo='MAT' LIMIT 1", c)[0]
    pu0 = _partida(a)[4]
    _con(partidas_ops.fijar_desperdicio, ai, 12)
    assert _partida(a)[4] > pu0
    assert _iguales(a, b, c)
    for i in (a, b):
        assert _uno("SELECT COUNT(*) FROM acu_items WHERE partida_id=?"
                    " AND desperdicio=12", i)[0] == 1
    assert _sin_inconsistencias()
