# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Issue #70: dónde se usa cada cosa, reemplazar por… y base limpia."""
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import core.config as cfg                                           # noqa: E402
import core.database as d                                           # noqa: E402
from core import catalogo_usos as cu                                # noqa: E402
from core import unidades                                           # noqa: E402

SEED = Path(__file__).resolve().parent.parent / 'presupuestos_seed.db'


@pytest.fixture(autouse=True)
def _bd(tmp_path, monkeypatch):
    ruta = tmp_path / 'u.db'
    shutil.copy(SEED, ruta)
    viejo = d.DB_PATH, cfg.DB_PATH
    d.DB_PATH = cfg.DB_PATH = str(ruta)
    import core.backup as bk
    monkeypatch.setattr(bk, 'DB_PATH', ruta)
    monkeypatch.setattr(bk, 'BACKUPS_DIR', tmp_path / 'backups')
    d.init_db()
    yield tmp_path
    d.DB_PATH, cfg.DB_PATH = viejo


def _proyecto(conn, estado='elaboracion'):
    """Un proyecto con dos partidas: la 01 lleva los insumos A y B, la 02 solo A."""
    pid = conn.execute("INSERT INTO proyectos (nombre, estado) VALUES ('P', ?)",
                       (estado,)).lastrowid
    a = conn.execute("INSERT INTO recursos (codigo,descripcion,tipo,unidad,precio)"
                     " VALUES ('X1','CEMENTO A','MAT','bls',10)").lastrowid
    b = conn.execute("INSERT INTO recursos (codigo,descripcion,tipo,unidad,precio)"
                     " VALUES ('X2','CEMENTO B','MAT','bls',20)").lastrowid
    p1 = conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,unidad,nivel)"
                      " VALUES (?,'01','MURO','m2',1)", (pid,)).lastrowid
    p2 = conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,unidad,nivel)"
                      " VALUES (?,'02','LOSA','gbl',1)", (pid,)).lastrowid
    conn.execute("INSERT INTO acu_items (partida_id,recurso_id,cantidad) VALUES (?,?,2)", (p1, a))
    conn.execute("INSERT INTO acu_items (partida_id,recurso_id,cantidad) VALUES (?,?,1)", (p1, b))
    conn.execute("INSERT INTO acu_items (partida_id,recurso_id,cantidad) VALUES (?,?,3)", (p2, a))
    conn.commit()
    return pid, a, b, p1, p2


def test_donde_se_usa_un_insumo():
    conn = d.get_db()
    pid, a, b, p1, p2 = _proyecto(conn)
    usos = cu.usos_recurso(conn, a)
    assert [(u['donde'], u['partida_id'], u['item']) for u in usos] == [
        ('proyecto', p1, '01'), ('proyecto', p2, '02')]
    assert all(u['proyecto_id'] == pid and u['editable'] for u in usos)
    # Un insumo de la biblioteca de ejemplo aparece en sus CU.
    rid, cu_id = conn.execute("SELECT recurso_id, cu_id FROM biblioteca_acu_items"
                              " LIMIT 1").fetchone()
    assert any(u['donde'] == 'biblioteca' and u['cu_id'] == cu_id
               for u in cu.usos_recurso(conn, rid))
    conn.close()


def test_donde_se_usa_una_unidad_y_un_cu():
    conn = d.get_db()
    pid, a, b, p1, p2 = _proyecto(conn)
    usos = cu.usos_unidad(conn, 'gbl')
    assert any(u['donde'] == 'proyecto' and u['partida_id'] == p2 for u in usos)
    assert any(u['donde'] == 'biblioteca' for u in usos)      # el seed trae 2 CU en gbl
    c = conn.execute("INSERT INTO biblioteca_cu (descripcion, unidad) VALUES ('Muro','M2')").lastrowid
    conn.commit()
    assert [u['partida_id'] for u in cu.usos_cu(conn, c)] == [p1]   # sin mayúsculas ni m2/M2
    conn.close()


def test_reemplazar_insumo_recalcula_y_borra_el_viejo():
    conn = d.get_db()
    pid, a, b, p1, p2 = _proyecto(conn)
    r = cu.reemplazar_recurso(conn, a, b)
    assert r == {'lineas': 2, 'partidas': 2, 'cu': 0, 'bloqueadas': 0, 'borrado': True}
    # En la 01 ya estaba B: las dos líneas se juntan (1 + 2), no queda repetido.
    assert [tuple(x) for x in conn.execute("SELECT recurso_id, cantidad FROM acu_items WHERE partida_id=?",
                        (p1,)).fetchall()] == [(b, 3)]
    assert conn.execute("SELECT precio_unitario FROM partidas WHERE id=?", (p1,)).fetchone()[0] == 60
    assert conn.execute("SELECT precio_unitario FROM partidas WHERE id=?", (p2,)).fetchone()[0] == 60
    assert conn.execute("SELECT 1 FROM recursos WHERE id=?", (a,)).fetchone() is None
    conn.close()


def test_reemplazar_insumo_respeta_cerrados_y_biblioteca():
    conn = d.get_db()
    pid, a, b, p1, p2 = _proyecto(conn, estado='aprobado')
    rid, cu_id = conn.execute("SELECT recurso_id, cu_id FROM biblioteca_acu_items"
                              " LIMIT 1").fetchone()
    conn.execute("INSERT INTO biblioteca_acu_items (cu_id, recurso_id, cantidad) VALUES (?,?,1)",
                 (cu_id, a))
    conn.commit()
    r = cu.reemplazar_recurso(conn, a, b)
    assert r['bloqueadas'] == 2 and not r['borrado'] and r['cu'] == 1
    assert conn.execute("SELECT COUNT(*) FROM acu_items WHERE recurso_id=?", (a,)).fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM biblioteca_acu_items WHERE recurso_id=?",
                        (a,)).fetchone()[0] == 0
    conn.close()


def _sin_unidad(x):
    if hasattr(x, 'keys'):
        return {k: _sin_unidad(x[k]) for k in x.keys() if k != 'unidad'}
    if isinstance(x, (list, tuple)):
        return [_sin_unidad(i) for i in x]
    return x


def test_reemplazar_unidad_gbl_por_pa_sin_cambiar_calculos():
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado='elaboracion'")
    conn.commit()
    antes = {p: _sin_unidad(d.calcular_totales(p)) for (p,) in conn.execute("SELECT id FROM proyectos")}
    assert d.partida_global('P.A.') and not cu.cambia_reglas('gbl', 'P.A.')
    r = cu.reemplazar_unidad(conn, 'gbl', 'P.A.')
    assert r['filas'] > 0 and r['bloqueadas'] == 0
    assert cu.usos_unidad(conn, 'gbl') == []
    assert 'gbl' not in unidades.lista(conn)                  # ni en la lista
    assert antes == {p: _sin_unidad(d.calcular_totales(p))
                     for (p,) in conn.execute("SELECT id FROM proyectos")}
    conn.close()


def test_reemplazar_unidad_que_cambia_el_calculo_pide_forzar():
    conn = d.get_db()
    assert cu.cambia_reglas('hh', 'und') and cu.cambia_reglas('glb', 'm2')
    n = conn.execute("SELECT COUNT(*) FROM recursos WHERE unidad='hh'").fetchone()[0]
    with pytest.raises(ValueError):
        cu.reemplazar_unidad(conn, 'hh', 'und')
    assert conn.execute("SELECT COUNT(*) FROM recursos WHERE unidad='hh'").fetchone()[0] == n
    assert cu.reemplazar_unidad(conn, 'hh', 'HH-x', forzar=True)['filas'] >= n
    conn.close()


def test_ocultar_unidad_de_la_lista_salvo_en_uso():
    conn = d.get_db()
    assert 'pie³' in unidades.lista(conn)
    cu.ocultar_unidad(conn, 'pie³')
    assert 'pie³' not in unidades.lista(conn)
    cu.ocultar_unidad(conn, 'hh')                              # en uso: se sigue viendo
    assert 'hh' in unidades.lista(conn)
    cu.mostrar_unidad(conn, 'pie³')
    assert 'pie³' in unidades.lista(conn)
    conn.close()


def test_base_limpia_resumen_respaldo_y_lo_propio_se_queda(_bd):
    conn = d.get_db()
    pid, a, b, p1, p2 = _proyecto(conn)                       # A y B son del usuario
    usado = conn.execute("SELECT recurso_id FROM acu_items a JOIN partidas p"
                         " ON p.id=a.partida_id WHERE p.proyecto_id=396 LIMIT 1").fetchone()[0]
    propio_libre = conn.execute("INSERT INTO recursos (codigo,descripcion,tipo,unidad)"
                                " VALUES ('Z','MIO','MAT','und')").lastrowid
    conn.commit()
    n_cu = conn.execute("SELECT COUNT(*) FROM biblioteca_cu").fetchone()[0]
    res = cu.resumen_base_limpia(conn, seed=SEED, ocultar_unidades=True)
    assert len(res['cu']) == n_cu and res['cu_quedan'] == 0
    assert usado not in res['recursos'] and res['recursos_en_uso'] > 0
    assert propio_libre not in res['recursos'] and a not in res['recursos']
    assert len(res['recursos']) > 4000
    assert 'hh' not in res['unidades']                         # la usan los proyectos

    out = cu.aplicar_base_limpia(conn, res)
    assert out['respaldo'] and out['respaldo'].exists()
    assert out['recursos'] == len(res['recursos']) and out['cu'] == n_cu
    assert conn.execute("SELECT COUNT(*) FROM biblioteca_cu").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM biblioteca_acu_items").fetchone()[0] == 0
    for rid in (a, b, propio_libre, usado):
        assert conn.execute("SELECT 1 FROM recursos WHERE id=?", (rid,)).fetchone()
    # La copia tiene todo lo de antes.
    import sqlite3
    bk = sqlite3.connect(out['respaldo'])
    assert bk.execute("SELECT COUNT(*) FROM biblioteca_cu").fetchone()[0] == n_cu
    bk.close()
    for u in res['unidades']:
        assert u not in unidades.lista(conn)
    conn.close()


def test_base_limpia_sin_respaldo_no_borra(monkeypatch):
    import core.backup as bk
    monkeypatch.setattr(bk, 'crear_backup', lambda label='manual': None)
    conn = d.get_db()
    res = cu.resumen_base_limpia(conn, seed=SEED)
    n = conn.execute("SELECT COUNT(*) FROM recursos").fetchone()[0]
    with pytest.raises(RuntimeError):
        cu.aplicar_base_limpia(conn, res)
    assert conn.execute("SELECT COUNT(*) FROM recursos").fetchone()[0] == n
    conn.close()


def test_base_limpia_sin_borrar_la_biblioteca_conserva_sus_insumos():
    conn = d.get_db()
    res = cu.resumen_base_limpia(conn, seed=SEED, incluir_cu=False)
    assert res['cu'] == []
    en_cu = {r[0] for r in conn.execute("SELECT DISTINCT recurso_id FROM biblioteca_acu_items")}
    assert res['recursos'] and not (set(res['recursos']) & en_cu)
    conn.close()
