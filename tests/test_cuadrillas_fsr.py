# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Cuadrillas con factor de salario real de México (issue #76).

Criterio de aceptación: reproducir al centavo el ejemplo numérico que mandó
el usuario (FSR de tres categorías, una cuadrilla, un básico que la usa y un
precio unitario que usa el básico y la cuadrilla). Los números del ejemplo
van abajo como constantes; los parámetros son los de fábrica de
`core.fsr.ParametrosFSR` (2026), que son los de la hoja.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import core.database as d                                           # noqa: E402
from core import cuadrillas as CQ                                   # noqa: E402
from core import fsr as F                                           # noqa: E402
from core import subpartidas as SP                                  # noqa: E402
from core.partidas_ops import cuadrilla_y_cantidad                  # noqa: E402

RAIZ = os.path.join(os.path.dirname(__file__), '..')
SEED = os.path.join(RAIZ, 'presupuestos_seed.db')

# ── El ejemplo (valores de la hoja, sin redondear) ──────────────────────────
# Salario nominal → (Tp, Tl, SBC, cuota diaria, Ps, FSR, salario real)
EJEMPLO_FSR = {
    600: (383, 289, 629.5890410958904, 194.46719219178078, 0.308879569843342,
          1.7346051046712803, 1040.7630628027682),
    480: (383, 289, 503.67123287671234, 159.58575575342465, 0.31684508730417754,
          1.7451614824826989, 837.6775115916954),
    750: (383, 289, 786.986301369863, 238.06898773972605, 0.30250715587467364,
          1.7261600024221453, 1294.620001816609),
}
# Lo que el informe del usuario da con ocho y seis decimales.
FSR_OFICIAL, SR_OFICIAL = 1.73460510, 1040.763063
# Cuadrilla: (salario nominal, cantidad).
CUADRILLA = ((600, 1), (480, 1), (750, 0.1))
COSTO_CUADRILLA = 2007.9025745761244
# Básico, por m3, rendimiento 4 por jornada: (tipo, unidad, precio, cantidad).
BASICO_MAT = (('MAT', 'kg', 5.4, 350 * 1.1), ('MAT', 'm3', 550, 0.56 * 1.1),
              ('MAT', 'm3', 650, 0.84 * 1.1), ('MAT', 'm3', 45, 0.19 * 1.1))
BASICO_REND, BASICO_EQ = 4, 550           # revolvedora por jornada
HERRAMIENTA_PCT = 3                       # % de la mano de obra
COSTO_BASICO = 3682.3399129533527
# Precio unitario, por m3: 1 m3 de básico, cuadrilla y vibrador a 0.15 jor.
APU_REND, APU_EQ = 20 / 3, 350
COSTO_APU = 4045.060860725364


@pytest.fixture
def conn(tmp_path, monkeypatch):
    db = str(tmp_path / 'p.db')
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', db)
    d.init_db()
    antes = d.get_decimales_ppto()
    c = d.get_db()
    yield c
    c.close()
    d.set_decimales_ppto(antes)


def _recurso(c, desc, tipo, unidad, precio):
    return c.execute(
        "INSERT INTO recursos (codigo, descripcion, tipo, unidad, precio, indice_inei)"
        " VALUES (?,?,?,?,?,'39')", ('T' + desc, desc, tipo, unidad, precio)).lastrowid


def _linea(c, part, rid, rend, cant=None):
    """Como «Agregar recursos»: si el insumo es por jornada, la cantidad sale
    de la cuadrilla (1) entre el rendimiento."""
    r = c.execute("SELECT tipo, unidad, precio FROM recursos WHERE id=?", (rid,)).fetchone()
    cuad, q = cuadrilla_y_cantidad(r['tipo'], r['unidad'], cuad=1 if cant is None else 0,
                                   cant=cant or 0, rend=rend, jornada=8, es_global=False)
    c.execute("INSERT INTO acu_items (partida_id, recurso_id, cuadrilla, cantidad, precio)"
              " VALUES (?,?,?,?,?)", (part, rid, cuad, q, r['precio']))


def _pu(c, part):
    return c.execute("SELECT precio_unitario FROM partidas WHERE id=?", (part,)).fetchone()[0]


def _ejemplo(c):
    pid = c.execute("INSERT INTO proyectos (nombre, jornada_laboral, plazo, moneda)"
                    " VALUES ('ZZ cuadrillas', 8, 60, 'MXN')").lastrowid
    cats = {sn: CQ.crear_categoria(c, pid, f'ZZ CATEGORIA {sn}', sn) for sn, _q in CUADRILLA}
    cuad = CQ.crear_cuadrilla(c, pid, 'ZZ CUADRILLA', [(cats[sn], q) for sn, q in CUADRILLA])
    rec_cuad = c.execute("SELECT recurso_id FROM cuadrillas WHERE id=?", (cuad,)).fetchone()[0]
    her = _recurso(c, 'ZZHER', 'EQ', '%mo', 0)

    bas = SP.crear(c, pid, 'ZZ BASICO', 'm3', BASICO_REND)
    for i, (tipo, und, precio, q) in enumerate(BASICO_MAT):
        _linea(c, bas, _recurso(c, f'ZZMAT{i}', tipo, und, precio), BASICO_REND, q)
    _linea(c, bas, rec_cuad, BASICO_REND)
    _linea(c, bas, her, BASICO_REND, HERRAMIENTA_PCT)
    _linea(c, bas, _recurso(c, 'ZZREV', 'EQ', 'jor', BASICO_EQ), BASICO_REND)
    d._recalcular_pu(c, bas)

    apu = c.execute("INSERT INTO partidas (proyecto_id, item, descripcion, unidad, metrado,"
                    " nivel, es_titulo, rendimiento) VALUES (?, '01', 'ZZ APU', 'm3', 10,"
                    " 1, 0, ?)", (pid, APU_REND)).lastrowid
    SP.enlazar(c, apu, bas, 1)
    _linea(c, apu, rec_cuad, APU_REND)
    _linea(c, apu, her, APU_REND, HERRAMIENTA_PCT)
    _linea(c, apu, _recurso(c, 'ZZVIB', 'EQ', 'jor', APU_EQ), APU_REND)
    d._recalcular_pu(c, apu)
    c.commit()
    return {'pid': pid, 'cats': cats, 'cuad': cuad, 'rec_cuad': rec_cuad,
            'bas': bas, 'apu': apu}


# ── FSR ──────────────────────────────────────────────────────────────────────

def test_fsr_reproduce_la_hoja():
    for sn, (tp, tl, sbc, diaria, ps, fsr, sr) in EJEMPLO_FSR.items():
        r = F.calcular(sn)
        assert (r['tp'], r['tl']) == (tp, tl)
        assert r['sbc'] == pytest.approx(sbc, abs=1e-9)
        assert r['cuota_diaria'] == pytest.approx(diaria, abs=1e-9)
        assert r['ps'] == pytest.approx(ps, abs=1e-12)
        assert r['fsr'] == pytest.approx(fsr, abs=1e-12)
        assert r['salario_real'] == pytest.approx(sr, abs=1e-9)
        assert round(r['salario_real'], 2) == round(sr, 2)
    r = F.calcular(600)
    assert round(r['fsr'], 8) == FSR_OFICIAL
    assert round(r['salario_real'], 6) == SR_OFICIAL
    assert round(r['cuota_anual'], 5) == 70980.52515
    assert r['tasa_ceav'] == 0.07513


def test_costo_de_la_cuadrilla():
    costo = F.costo_cuadrilla([(q, F.calcular(sn)['salario_real']) for sn, q in CUADRILLA])
    assert costo == pytest.approx(COSTO_CUADRILLA, abs=1e-9)
    assert round(costo, 2) == 2007.90


def test_tasa_ceav_por_tramo():
    p = F.ParametrosFSR()
    assert F.tasa_ceav(p.salario_minimo, p) == 0.0315
    assert F.tasa_ceav(1.5 * p.uma, p) == 0.03676        # límite inclusivo
    assert F.tasa_ceav(1.5 * p.uma + 0.01, p) == 0.04851
    assert F.tasa_ceav(4 * p.uma + 0.01, p) == 0.07513


def test_validaciones_del_fsr():
    with pytest.raises(ValueError):
        F.calcular(0)
    with pytest.raises(ValueError):               # SBC menor que el mínimo
        F.calcular(200)
    with pytest.raises(ValueError):               # Tl = 0
        F.calcular(600, F.ParametrosFSR(descansos=300, festivos=53))
    p = F.ParametrosFSR(ceav=[[1.5, 0.03676]])    # sin tramo para 5.4 UMA
    with pytest.raises(ValueError):
        F.calcular(600, p)
    assert F.salario_real(600, fsr_manual=1.65) == (1.65, pytest.approx(990))


def test_parametros_de_dict_ignora_basura():
    p = F.ParametrosFSR.de_dict({'uma': 'x', 'riesgo_trabajo': 0.01, 'ceav': 'no'})
    assert p.uma == 117.31 and p.riesgo_trabajo == 0.01 and len(p.ceav) == 7


# ── En la BD: cuadrilla → básico → precio unitario ──────────────────────────

def test_tarjetas_al_centavo_con_precision_interna(conn):
    """Con los importes a 6 decimales (la memoria técnica pide «precisión
    interna y redondear al presentar»), el básico y el precio unitario dan
    exactamente lo de la hoja."""
    d.set_decimales_ppto(6)
    x = _ejemplo(conn)
    cat = conn.execute("SELECT * FROM mo_categorias WHERE id=?",
                       (x['cats'][600],)).fetchone()
    assert round(cat['fsr'], 8) == FSR_OFICIAL
    assert round(cat['salario_real'], 6) == SR_OFICIAL
    q = conn.execute("SELECT costo FROM cuadrillas WHERE id=?", (x['cuad'],)).fetchone()[0]
    assert q == pytest.approx(COSTO_CUADRILLA, abs=1e-9)
    # El recurso de la cuadrilla es MO por jornada: entra en la base del %MO.
    rec = conn.execute("SELECT tipo, unidad, precio FROM recursos WHERE id=?",
                       (x['rec_cuad'],)).fetchone()
    assert (rec['tipo'], rec['unidad']) == ('MO', 'jor')
    assert rec['precio'] == pytest.approx(COSTO_CUADRILLA)
    assert _pu(conn, x['bas']) == round(COSTO_BASICO, 6)
    assert _pu(conn, x['apu']) == round(COSTO_APU, 6)
    assert round(_pu(conn, x['bas']), 2) == 3682.34
    assert round(_pu(conn, x['apu']), 2) == 4045.06


def test_tarjetas_con_dos_decimales_por_linea(conn):
    """Con la regla de la app (cada importe redondeado a 2 decimales, como
    S10) el básico sale un centavo arriba y el precio unitario dos: el agua
    (9.405), la cuadrilla (501.9756) y la herramienta se redondean línea a
    línea. Queda anotado como pregunta para el usuario."""
    d.set_decimales_ppto(2)
    x = _ejemplo(conn)
    assert _pu(conn, x['bas']) == 3682.35
    assert _pu(conn, x['apu']) == 4045.08


def test_cambiar_un_salario_recalcula_cuadrilla_basico_y_apu(conn):
    d.set_decimales_ppto(6)
    x = _ejemplo(conn)
    afectadas = CQ.editar_categoria(conn, x['cats'][600], 'ZZ CATEGORIA 600', 650)
    assert {x['bas'], x['apu']} <= set(afectadas)
    sr = F.calcular(650)['salario_real']
    costo = sr + F.calcular(480)['salario_real'] + 0.1 * F.calcular(750)['salario_real']
    assert conn.execute("SELECT costo FROM cuadrillas WHERE id=?",
                        (x['cuad'],)).fetchone()[0] == pytest.approx(costo)
    precios = [r[0] for r in conn.execute(
        "SELECT precio FROM acu_items WHERE recurso_id=?", (x['rec_cuad'],))]
    assert precios == [pytest.approx(costo)] * 2
    assert _pu(conn, x['bas']) > round(COSTO_BASICO, 6)
    assert _pu(conn, x['apu']) > round(COSTO_APU, 6)


def test_cambiar_el_fsr_del_proyecto_recalcula(conn):
    d.set_decimales_ppto(6)
    x = _ejemplo(conn)
    p = CQ.parametros(conn, x['pid'])
    p.riesgo_trabajo = 0.005
    CQ.guardar_parametros(conn, x['pid'], p)
    assert CQ.parametros(conn, x['pid']).riesgo_trabajo == 0.005
    assert _pu(conn, x['apu']) < round(COSTO_APU, 6)
    with pytest.raises(ValueError):                         # Tl <= 0
        CQ.guardar_parametros(conn, x['pid'], F.ParametrosFSR(descansos=400))


def test_fsr_manual_y_error_no_pone_a_cero(conn):
    x = _ejemplo(conn)
    CQ.editar_categoria(conn, x['cats'][480], 'ZZ CATEGORIA 480', 480, fsr_manual=1.8)
    cat = conn.execute("SELECT * FROM mo_categorias WHERE id=?", (x['cats'][480],)).fetchone()
    assert cat['fsr'] == 1.8 and cat['salario_real'] == pytest.approx(864)
    # Un salario que no llega al mínimo: queda el motivo y el precio anterior.
    antes = conn.execute("SELECT costo FROM cuadrillas WHERE id=?", (x['cuad'],)).fetchone()[0]
    CQ.editar_categoria(conn, x['cats'][600], 'ZZ CATEGORIA 600', 100)
    cat = conn.execute("SELECT * FROM mo_categorias WHERE id=?", (x['cats'][600],)).fetchone()
    assert cat['error'] and cat['salario_real'] > 0
    assert conn.execute("SELECT costo FROM cuadrillas WHERE id=?",
                        (x['cuad'],)).fetchone()[0] == antes


def test_bajas_y_duplicados(conn):
    x = _ejemplo(conn)
    with pytest.raises(ValueError):                  # está en la cuadrilla
        CQ.eliminar_categoria(conn, x['cats'][750])
    with pytest.raises(ValueError):                  # la usan dos ACU
        CQ.eliminar_cuadrilla(conn, x['cuad'])
    with pytest.raises(ValueError):                  # descripción repetida
        CQ.crear_categoria(conn, x['pid'], 'zz cuadrilla', 500)
    with pytest.raises(ValueError):
        CQ.crear_cuadrilla(conn, x['pid'], 'ZZ OTRA', [(x['cats'][600], 0)])
    q = CQ.crear_cuadrilla(conn, x['pid'], 'ZZ SUELTA', [(x['cats'][600], 2)])
    rid = conn.execute("SELECT recurso_id FROM cuadrillas WHERE id=?", (q,)).fetchone()[0]
    CQ.eliminar_cuadrilla(conn, q)
    assert conn.execute("SELECT 1 FROM recursos WHERE id=?", (rid,)).fetchone() is None
    conn.execute("DELETE FROM proyectos WHERE id=?", (x['pid'],))
    assert conn.execute("SELECT COUNT(*) FROM mo_categorias WHERE proyecto_id=?",
                        (x['pid'],)).fetchone()[0] == 0


# ── Copias: duplicar, exportar e importar .db ───────────────────────────────

def _comprobar_copia(c, x, nuevo):
    """La copia tiene sus categorías y cuadrillas con recursos propios, las
    líneas de su ACU apuntan a ellos, y cambiarla no mueve el original."""
    cats = CQ.listar_categorias(c, nuevo)
    cuads = CQ.listar_cuadrillas(c, nuevo)
    costo_orig = c.execute("SELECT costo FROM cuadrillas WHERE id=?",
                           (x['cuad'],)).fetchone()[0]
    assert len(cats) == 3 and len(cuads) == 1
    assert len(CQ.miembros(c, cuads[0]['id'])) == 3
    assert cuads[0]['costo'] == costo_orig
    viejos = CQ.recursos_derivados(c, x['pid'])
    nuevos = CQ.recursos_derivados(c, nuevo)
    assert len(nuevos) == 4 and not (viejos & nuevos)
    usados = {r[0] for r in c.execute(
        "SELECT ai.recurso_id FROM acu_items ai JOIN partidas p ON p.id=ai.partida_id"
        " WHERE p.proyecto_id=?", (nuevo,))}
    assert cuads[0]['recurso_id'] in usados and not (usados & viejos)
    assert CQ.parametros(c, nuevo).riesgo_trabajo == 0.01
    apu_n = c.execute("SELECT id FROM partidas WHERE proyecto_id=? AND item='01'",
                      (nuevo,)).fetchone()[0]
    assert _pu(c, apu_n) == _pu(c, x['apu'])
    oficial = next(k for k in cats if k['salario_nominal'] == 600)
    CQ.editar_categoria(c, oficial['id'], oficial['descripcion'], 650)
    assert _pu(c, apu_n) > _pu(c, x['apu'])
    assert c.execute("SELECT costo FROM cuadrillas WHERE id=?",
                     (x['cuad'],)).fetchone()[0] == costo_orig


def _ejemplo_con_parametros(c):
    d.set_decimales_ppto(6)
    x = _ejemplo(c)
    p = CQ.parametros(c, x['pid'])
    p.riesgo_trabajo = 0.01
    CQ.guardar_parametros(c, x['pid'], p)
    c.commit()
    return x


def test_duplicar_proyecto_copia_cuadrillas(conn):
    from views.dashboard_view import _clonar_proyecto
    x = _ejemplo_con_parametros(conn)
    nuevo = _clonar_proyecto(conn, x['pid'], set())
    _comprobar_copia(conn, x, nuevo)


def test_exportar_db_lleva_cuadrillas(conn, tmp_path):
    import sqlite3
    from core.exporter import exportar_proyecto_db
    x = _ejemplo_con_parametros(conn)
    ruta = str(tmp_path / 'e.db')
    exportar_proyecto_db(x['pid'], ruta)
    e = sqlite3.connect(ruta)
    assert e.execute("SELECT COUNT(*) FROM mo_categorias").fetchone()[0] == 3
    assert e.execute("SELECT COUNT(*) FROM cuadrilla_miembros").fetchone()[0] == 3
    assert e.execute("SELECT COUNT(*) FROM fsr_parametros").fetchone()[0] == 1
    # Todos los recursos derivados viajan, aunque un ACU no los use.
    assert e.execute("SELECT COUNT(*) FROM recursos WHERE id IN (SELECT recurso_id"
                     " FROM mo_categorias UNION SELECT recurso_id FROM cuadrillas)"
                     ).fetchone()[0] == 4
    e.close()


def test_importar_db_copia_cuadrillas(conn, tmp_path):
    from core.exporter import exportar_proyecto_db
    from core.ingepresupuestos_db_importer import importar_proyecto_db_directo
    x = _ejemplo_con_parametros(conn)
    ruta = str(tmp_path / 'e.db')
    exportar_proyecto_db(x['pid'], ruta)
    nuevo = importar_proyecto_db_directo(ruta, x['pid'])
    _comprobar_copia(conn, x, nuevo)


# ── Argentina: cargas sociales en % (Sergio, 30-11-2026) ─────────────────────
# La planilla UOCRA (CCT 76/75) que mandó: 100 % + cargas = 235,64 %.
TOTAL_UOCRA = 235.64


def test_incidencias_uocra_dan_235_64():
    p = F.ParametrosFSR(metodo=F.METODO_INCIDENCIAS)
    assert 100 + F.total_incidencias(p) == pytest.approx(TOTAL_UOCRA)
    r = F.calcular(10000, p)
    assert r['fsr'] == pytest.approx(2.3564)
    assert r['salario_real'] == pytest.approx(23564)
    assert r['total_pct'] == pytest.approx(TOTAL_UOCRA)
    assert [round(x, 2) for _n, x, _v in r['cargas']] == [
        18.00, 16.14, 3.63, 11.41, 16.82, 40.17, 9.47, 20.00]
    assert F.salario_real(10000, p) == (pytest.approx(2.3564), pytest.approx(23564))


def test_incidencias_editables_y_validadas():
    p = F.ParametrosFSR.de_dict({'metodo': F.METODO_INCIDENCIAS,
                                 'incidencias': [['Cargas', 80], ['Seguro', 5.5]]})
    assert F.calcular(1000, p)['fsr'] == pytest.approx(1.855)
    with pytest.raises(ValueError):
        F.calcular(1000, F.ParametrosFSR.de_dict(
            {'metodo': F.METODO_INCIDENCIAS, 'incidencias': [['X', -5]]}))
    # Un método desconocido no cambia nada: queda el de México.
    assert F.ParametrosFSR.de_dict({'metodo': 'zz'}).metodo == F.METODO_MX
    # Lo de México sigue igual aunque el JSON traiga incidencias.
    q = F.ParametrosFSR.de_dict({'incidencias': [['X', 50]]})
    assert F.calcular(600, q)['fsr'] == pytest.approx(EJEMPLO_FSR[600][5])


def test_en_argentina_un_proyecto_nuevo_arranca_con_uocra(conn, monkeypatch):
    from core import paises
    monkeypatch.setattr(paises, 'pais_actual', lambda: 'AR')
    pid = conn.execute("INSERT INTO proyectos (nombre, jornada_laboral, plazo, moneda)"
                       " VALUES ('ZZ AR', 8, 60, 'Pesos Argentinos')").lastrowid
    assert CQ.parametros(conn, pid).metodo == F.METODO_INCIDENCIAS
    cat = CQ.crear_categoria(conn, pid, 'ZZ OFICIAL', 80000)
    fila = conn.execute("SELECT fsr, salario_real FROM mo_categorias WHERE id=?",
                        (cat,)).fetchone()
    assert fila['fsr'] == pytest.approx(2.3564)
    assert fila['salario_real'] == pytest.approx(80000 * 2.3564)
    # Ya con categorías, el método queda fijado: no vuelve a México.
    assert CQ.parametros(conn, pid).metodo == F.METODO_INCIDENCIAS
    # Cambiar un porcentaje recalcula la categoría.
    p = CQ.parametros(conn, pid)
    p.incidencias = [['Todo', 100]]
    CQ.guardar_parametros(conn, pid, p)
    assert conn.execute("SELECT salario_real FROM mo_categorias WHERE id=?",
                        (cat,)).fetchone()[0] == pytest.approx(160000)


def test_fuera_de_argentina_sigue_mexico(conn, monkeypatch):
    from core import paises
    monkeypatch.setattr(paises, 'pais_actual', lambda: 'MX')
    pid = conn.execute("INSERT INTO proyectos (nombre, jornada_laboral, plazo, moneda)"
                       " VALUES ('ZZ MX', 8, 60, 'MXN')").lastrowid
    assert CQ.parametros(conn, pid).metodo == F.METODO_MX


def test_dialogo_de_parametros_guarda_las_incidencias(conn, monkeypatch):
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from views import cuadrillas_tab as CT
    x = _ejemplo(conn)
    dlg = CT.ParametrosFSRDialog(x['pid'])
    assert dlg.cmb_metodo.currentData() == F.METODO_MX        # el que tenía
    dlg.cmb_metodo.setCurrentIndex(dlg.cmb_metodo.findData(F.METODO_INCIDENCIAS))
    dlg._uocra()
    assert '235.64' in dlg.lbl_total_inc.text() and '2.3564' in dlg.lbl_total_inc.text()
    p = dlg.parametros()
    assert p.metodo == F.METODO_INCIDENCIAS
    assert 100 + F.total_incidencias(p) == pytest.approx(TOTAL_UOCRA)
    assert p.riesgo_trabajo == F.ParametrosFSR().riesgo_trabajo   # México intacto
    # Y el texto del desglose lo cuenta.
    texto = CT.texto_desglose(F.calcular(1000, p), 'ZZ', 1000)
    assert '235.64 %' in texto and 'Viáticos' in texto
