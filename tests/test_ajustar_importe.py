# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""«Ajustar a un importe» (issue #40): llevar el PRESUPUESTO TOTAL del pie a
un importe dado, escalando el ACU (todas las partidas o la selección) o el %
de utilidad del pie. Copia temporal del seed; nunca la BD activa."""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest                                               # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox     # noqa: E402

import core.database as d                                   # noqa: E402
from core import ajuste_importe as aj                       # noqa: E402

_app = QApplication.instance() or QApplication([])

PID = 397  # PLAZA PRINCIPAL DE YANQUE (seed público, Perú; GG con detalle = monto fijo)
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_ajuste_importe_test.db')
os.close(_fd)


def _bd(estado='elaboracion', pie='pe'):
    """pie: 'seed' (utilidad e IGV apagados), 'pe' (GG detallado + utilidad
    5 % + IGV 18 % sobre el subtotal), 'simple' (sin pie configurado: el de
    los % del proyecto) o 'aiu' (Colombia: IVA solo sobre la utilidad)."""
    shutil.copy(SEED, _tmpdb)
    d.DB_PATH = _tmpdb
    d.init_db()
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado=? WHERE id=?", (estado, PID))
    if pie == 'pe':
        conn.execute("UPDATE pie_rubros SET activo=1 WHERE proyecto_id=?"
                     " AND codigo IN ('UTIL','IGV')", (PID,))
    elif pie == 'simple':
        conn.execute("DELETE FROM pie_rubros WHERE proyecto_id=?", (PID,))
        conn.execute("UPDATE proyectos SET gf_pct=10, utilidad_pct=5, igv_pct=18"
                     " WHERE id=?", (PID,))
    elif pie == 'aiu':
        from core.paises import PIE_AIU
        conn.execute("DELETE FROM pie_rubros WHERE proyecto_id=?", (PID,))
        for orden, l in enumerate(PIE_AIU):
            pct = 19.0 if l['pct'] == 'impuesto' else l['pct']
            conn.execute(
                "INSERT INTO pie_rubros (proyecto_id, codigo, nombre, pct, activo,"
                " orden, tipo, mostrar_pct) VALUES (?,?,?,?,1,?,?,?)",
                (PID, l['codigo'], l['nombre'], pct, orden, l['tipo'],
                 int(l['mostrar_pct'])))
    conn.commit()
    conn.close()


def _total():
    return d.calcular_totales(PID)[1]['total']


def _acu():
    """{ai.id: (cuadrilla, cantidad)} y {partida: PU} del proyecto."""
    conn = d.get_db()
    try:
        items = {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT ai.id, ai.cuadrilla, ai.cantidad FROM acu_items ai"
            " JOIN partidas p ON p.id=ai.partida_id WHERE p.proyecto_id=?", (PID,))}
        pus = {r[0]: r[1] for r in conn.execute(
            "SELECT id, precio_unitario FROM partidas WHERE proyecto_id=?", (PID,))}
        return items, pus
    finally:
        conn.close()


def _ids_bajo(prefijo):
    conn = d.get_db()
    try:
        return [r[0] for r in conn.execute(
            "SELECT id FROM partidas_ppto WHERE proyecto_id=? AND es_titulo=0"
            " AND sub_presupuesto_id IS NULL AND item LIKE ?", (PID, prefijo + '.%'))]
    finally:
        conn.close()


def _proponer_y_aplicar(objetivo, modo, ids=None):
    conn = d.get_db()
    try:
        p = aj.proponer(conn, PID, objetivo, modo, ids)
        assert p.posible, p.motivo
        total = aj.aplicar(conn, p)
        conn.commit()
    finally:
        conn.close()
    return p, total


def _sin_inconsistencias():
    conn = d.get_db()
    try:
        return d.partidas_pu_inconsistente(conn, PID)
    finally:
        conn.close()


def _cerca(p):
    """El total que quedó es EL de la vista previa, y el residuo declarado es
    chico (redondeos de cantidades y PU, no un error de método)."""
    assert _total() == p.total_nuevo
    assert p.residuo == d._rn(p.total_nuevo - p.objetivo, d.get_decimales_ppto())
    assert abs(p.residuo) <= p.objetivo * 1e-4, p


# ── Modo 1: todas las partidas ───────────────────────────────────────────────

@pytest.mark.parametrize('pie', ['pe', 'simple', 'aiu'])
@pytest.mark.parametrize('k', [1.0731, 0.88])
def test_todas_las_partidas_llegan_al_objetivo(pie, k):
    _bd(pie=pie)
    t0 = _total()
    items0, pus0 = _acu()
    objetivo = round(t0 * k + 0.37, 2)
    p, total = _proponer_y_aplicar(objetivo, 'todas')
    assert total == p.total_nuevo
    _cerca(p)
    assert (p.factor > 1) == (k > 1)
    assert p.n_partidas > 50
    # El PU sigue saliendo del ACU y cambió; los precios de insumo, no.
    assert _sin_inconsistencias() == []
    items1, pus1 = _acu()
    assert sum(1 for i in pus0 if pus1[i] != pus0[i]) >= p.n_partidas
    assert set(items1) == set(items0)


def test_el_pie_con_monto_fijo_pide_un_factor_mayor():
    """El GG detallado de este proyecto no crece con el CD: para subir el
    total un 7 % el CD tiene que subir más de un 7 %."""
    _bd(pie='pe')
    t0 = _total()
    conn = d.get_db()
    p = aj.proponer(conn, PID, t0 * 1.07, 'todas')
    conn.close()
    assert p.posible and p.factor > 1.075


def test_la_cuadrilla_se_escala_y_el_rendimiento_no():
    _bd()
    conn = d.get_db()
    mo = conn.execute(
        """SELECT ai.id, ai.partida_id, ai.cuadrilla, ai.cantidad, r.tipo,
                  r.unidad, p.rendimiento
           FROM acu_items ai JOIN recursos r ON r.id=ai.recurso_id
             JOIN partidas p ON p.id=ai.partida_id
           WHERE p.proyecto_id=? AND r.tipo='MO' AND ai.cuadrilla>0
             AND p.rendimiento>0 LIMIT 1""", (PID,)).fetchone()
    conn.close()
    assert mo is not None
    p, _ = _proponer_y_aplicar(_total() * 1.2, 'todas')
    conn = d.get_db()
    ahora = conn.execute("SELECT cuadrilla, cantidad FROM acu_items WHERE id=?",
                         (mo['id'],)).fetchone()
    rend = conn.execute("SELECT rendimiento FROM partidas WHERE id=?",
                        (mo['partida_id'],)).fetchone()[0]
    jornada = conn.execute("SELECT jornada_laboral FROM proyectos WHERE id=?",
                           (PID,)).fetchone()[0] or 8
    conn.close()
    assert rend == mo['rendimiento']
    assert abs(ahora['cuadrilla'] - mo['cuadrilla'] * p.factor) < 1e-5
    # La cantidad es la que da la fórmula con la cuadrilla nueva: editar el
    # rendimiento mañana no pierde el ajuste.
    from core.partidas_ops import cuadrilla_y_cantidad
    _, esperada = cuadrilla_y_cantidad(mo['tipo'], mo['unidad'], cuad=ahora['cuadrilla'],
                                       cant=None, rend=rend, jornada=jornada,
                                       es_global=False)
    assert ahora['cantidad'] == esperada


# ── Modo 2: la selección ─────────────────────────────────────────────────────

def test_la_seleccion_no_toca_lo_de_fuera():
    _bd()
    ids = _ids_bajo('03')
    assert ids
    items0, pus0 = _acu()
    conn = d.get_db()
    de_sel = {r[0] for r in conn.execute(
        f"SELECT id FROM acu_items WHERE partida_id IN ({','.join('?' * len(ids))})", ids)}
    conn.close()
    objetivo = round(_total() + 12345.67, 2)
    p, _ = _proponer_y_aplicar(objetivo, 'seleccion', ids)
    _cerca(p)
    assert 0 < p.n_partidas <= len(ids)
    items1, pus1 = _acu()
    for i in items0:
        if i not in de_sel:
            assert items1[i] == items0[i], i
    fuera = [i for i in pus0 if i not in ids]
    assert all(pus1[i] == pus0[i] for i in fuera)
    assert any(pus1[i] != pus0[i] for i in ids)
    assert _sin_inconsistencias() == []


def test_sin_seleccion_no_hay_modo_dos():
    _bd()
    conn = d.get_db()
    p = aj.proponer(conn, PID, _total() * 1.1, 'seleccion', [])
    conn.close()
    assert p.motivo == aj.SIN_SELECCION


def test_bajar_mas_de_lo_que_suma_la_seleccion_no_se_puede():
    _bd()
    conn = d.get_db()
    p = aj.proponer(conn, PID, 10.0, 'todas')
    conn.close()
    assert p.motivo == aj.INALCANZABLE


# ── Modo 3: el % de utilidad ─────────────────────────────────────────────────

@pytest.mark.parametrize('pie', ['pe', 'simple', 'aiu'])
def test_la_utilidad_llega_al_objetivo_sin_tocar_el_acu(pie):
    _bd(pie=pie)
    items0, pus0 = _acu()
    cd = d.calcular_totales(PID)[1]['cd']
    objetivo = round(_total() * 1.03, 2)
    p, _ = _proponer_y_aplicar(objetivo, 'utilidad')
    assert p.pct_nuevo > p.pct_antes
    assert round(p.pct_nuevo, 2) == p.pct_nuevo
    assert _total() == p.total_nuevo
    # Con el % a dos decimales el paso es el 0,01 % del CD (más el impuesto).
    assert abs(p.residuo) <= cd * 0.0001 * 1.2 / 2 + 0.02
    assert _acu() == (items0, pus0)
    conn = d.get_db()
    tabla, ident, pct = aj.linea_utilidad(conn, PID)
    conn.close()
    assert pct == p.pct_nuevo


def test_sin_linea_de_utilidad_el_modo_se_deshabilita():
    _bd(pie='seed')                        # el seed trae la utilidad apagada
    conn = d.get_db()
    assert aj.linea_utilidad(conn, PID)[:2] == (None, aj.SIN_UTILIDAD)
    p = aj.proponer(conn, PID, 700000, 'utilidad')
    assert p.motivo == aj.SIN_UTILIDAD
    # Una utilidad de monto manual tampoco se ajusta por su %.
    conn.execute("UPDATE pie_rubros SET activo=1, tipo='rubro' WHERE proyecto_id=?"
                 " AND codigo='UTIL'", (PID,))
    conn.execute("INSERT INTO gastos_generales (proyecto_id, rubro, tipo, precio)"
                 " VALUES (?, 'UTIL', 'manual', 1000)", (PID,))
    assert aj.linea_utilidad(conn, PID)[:2] == (None, aj.UTILIDAD_FIJA)
    conn.rollback()
    conn.close()


def test_la_utilidad_no_queda_negativa():
    _bd(pie='pe')
    conn = d.get_db()
    p = aj.proponer(conn, PID, _total() * 0.8, 'utilidad')
    conn.close()
    assert p.motivo == aj.UTILIDAD_NEGATIVA and p.motivo_datos


# ── Estado y deshacer ────────────────────────────────────────────────────────

@pytest.mark.parametrize('modo', ['todas', 'utilidad'])
def test_un_proyecto_aprobado_no_se_toca(modo):
    _bd(estado='aprobado')
    conn = d.get_db()
    p = aj.proponer(conn, PID, 800000, modo)
    assert p.motivo == aj.NO_EDITABLE
    with pytest.raises(ValueError):
        aj.aplicar(conn, p)
    conn.close()


def _vista(estado='elaboracion'):
    _bd(estado=estado)
    from models.usuario import Usuario
    from views.proyecto_view import ProyectoView
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _vista.vivas.append(v)
    return v


_vista.vivas = []


def test_un_ctrl_z_lo_deshace_entero(monkeypatch):
    from views.ajuste_importe_dialog import AjusteImporteDialog
    v = _vista()
    QApplication.processEvents()                 # arranca el historial
    v._historial.al_dia()
    items0, pus0 = _acu()
    t0 = _total()
    nodo = v._id_to_item[_ids_bajo('03')[0]].parent()
    v.tree.clearSelection()
    v.tree.setCurrentItem(nodo)
    nodo.setSelected(True)
    vistos = {}

    def _exec(dlg):
        vistos['ids'] = list(dlg.ids)
        assert dlg.radios['seleccion'].isChecked()
        dlg.inp.setText(f"{t0 + 5000:.2f}")
        dlg._recalcular()
        dlg._aplicar()
        return dlg.result()

    monkeypatch.setattr(AjusteImporteDialog, 'exec', _exec)
    v._ajustar_importe()
    assert vistos['ids'] and set(vistos['ids']) <= set(_ids_bajo('03'))
    assert abs(_total() - (t0 + 5000)) < 5
    assert _acu() != (items0, pus0)
    QApplication.processEvents()
    v._historial.al_dia()
    v._historial.deshacer()
    assert _acu() == (items0, pus0)
    assert _total() == t0


def test_la_vista_no_abre_el_dialogo_en_un_aprobado(monkeypatch):
    from views.ajuste_importe_dialog import AjusteImporteDialog
    v = _vista('aprobado')
    avisos, abiertos = [], []
    for nombre in ('information', 'warning'):
        monkeypatch.setattr(QMessageBox, nombre,
                            lambda *a, **k: avisos.append(a[2] if len(a) > 2 else ''))
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: avisos.append(self.text()))
    monkeypatch.setattr(AjusteImporteDialog, 'exec',
                        lambda self: abiertos.append(1) or 0)
    antes = _acu()
    v._ajustar_importe()
    assert avisos and not abiertos
    assert _acu() == antes


def test_el_dialogo_explica_por_que_no_hay_modo_utilidad():
    from views.ajuste_importe_dialog import AjusteImporteDialog
    _bd(pie='seed')
    dlg = AjusteImporteDialog(PID, [], 'Soles', modo='utilidad')
    assert not dlg.radios['utilidad'].isEnabled()
    assert not dlg.radios['seleccion'].isEnabled()
    assert dlg.radios['todas'].isChecked()
    assert dlg.radios['utilidad'].toolTip()
    dlg.inp.setText(f"{_total() * 1.05:.2f}")
    dlg._recalcular()
    assert dlg.btn_aplicar.isEnabled()
    assert 'Factor' in dlg.lbl_prev.text()
    dlg.deleteLater()


def test_una_partida_vinculada_arrastra_a_su_grupo():
    """ACU vinculado (#45): ajustar solo una partida del grupo cambia también
    a sus compañeras (las sincroniza `_recalcular_pu`). La vista previa debe
    contarlas o el total no llega al objetivo."""
    from core import acu_vinculo
    _bd()
    sel, fuera = _ids_bajo('03')[0], _ids_bajo('01')[0]
    conn = d.get_db()
    acu_vinculo.vincular(conn, [sel, fuera], sel)
    conn.commit()
    conn.close()
    objetivo = round(_total() + 5000, 2)
    p, _ = _proponer_y_aplicar(objetivo, 'seleccion', [sel])
    _cerca(p)
    assert p.n_partidas == 2
    _, pus = _acu()
    assert pus[sel] == pus[fuera]
    assert _sin_inconsistencias() == []


def test_con_desperdicio_la_vista_previa_es_lo_que_queda():
    """Desperdicio por insumo (#59): la simulación usa la cantidad efectiva,
    igual que `_recalcular_pu`; si no, el total aplicado no sería el previsto."""
    from core import partidas_ops
    _bd()
    ids = _ids_bajo('03')
    conn = d.get_db()
    n = 0
    for r in conn.execute(
            "SELECT ai.id, ai.partida_id FROM acu_items ai JOIN recursos r"
            " ON r.id=ai.recurso_id WHERE r.tipo='MAT' AND ai.partida_id IN"
            f" ({','.join('?' * len(ids))})", ids).fetchall():
        partidas_ops.fijar_desperdicio(conn, r[0], 7.5)
        n += 1
    conn.commit()
    conn.close()
    assert n
    objetivo = round(_total() * 1.04, 2)
    p, _ = _proponer_y_aplicar(objetivo, 'todas')
    _cerca(p)
    assert _sin_inconsistencias() == []
