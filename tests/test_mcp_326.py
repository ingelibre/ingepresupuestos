# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Herramientas MCP de lo que entró en la 3.2.6: dónde se usa, reemplazar un
insumo en el proyecto, multiplicar metrados, separadores, sub-partidas,
cuadrillas, reportes de un sub-presupuesto y el 47-1 en la fórmula.
Sobre una copia del seed; cada escritura se deshace con undo_last."""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from PySide6.QtWidgets import QApplication                 # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                  # noqa: E402
from core import mcp_deshacer, mcp_esquemas                # noqa: E402
from core.mcp_operaciones import ErrorMCP, Operaciones     # noqa: E402
from models.usuario import Usuario                         # noqa: E402

PID = 397
CEMENTO = 42                     # MAT «BOL», en 16 ACU del proyecto 397
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')


@pytest.fixture
def ops(tmp_path, monkeypatch):
    db = tmp_path / 'p.db'
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', str(db))
    d.init_db()
    sql("INSERT OR IGNORE INTO usuarios (id,nombre,username,email,password_hash,"
        "rol) VALUES (1,'t','t','t@x','h','admin')")
    sql("UPDATE proyectos SET estado='elaboracion' WHERE id=?", PID)
    return Operaciones(Usuario(id=1, rol='admin'),
                       mcp_deshacer.Pila(tmp_path / 'pila'))


def sql(q, *p):
    conn = d.get_db()
    r = conn.execute(q, p).fetchall()
    conn.commit()
    conn.close()
    return [tuple(x) for x in r]


def huella():
    conn = d.get_db()
    try:
        return mcp_deshacer.huella(mcp_deshacer.volcar(conn, PID))
    finally:
        conn.close()


def llamar(ops, nombre, **args):
    """Como la app: valida con el esquema y luego ejecuta."""
    mcp_esquemas.validar(nombre, args)
    ops.simular = bool(args.pop('dry_run', False))
    try:
        return getattr(ops, nombre)(**args)
    finally:
        ops.simular = False


def otro_cemento():
    return sql("INSERT INTO recursos (codigo, descripcion, tipo, unidad, precio)"
               " VALUES ('ZZ1','CEMENTO ZZ','MAT','BOL',99) RETURNING id")[0][0]


def con_planilla():
    return sql("SELECT p.id FROM partidas p WHERE proyecto_id=? AND es_titulo=0"
               " AND EXISTS (SELECT 1 FROM metrados_detalle m WHERE"
               " m.partida_id=p.id) AND NOT EXISTS (SELECT 1 FROM acero_detalle"
               " a WHERE a.partida_id=p.id) LIMIT 1", PID)[0][0]


# ── Esquemas ────────────────────────────────────────────────────────────────

NUEVAS = ("where_used", "replace_resource", "multiply_quantities",
          "set_separator", "list_subitems", "create_subitem", "purge_subitems",
          "get_crews")


def test_las_nuevas_se_publican_con_descripcion_y_anotaciones():
    pub = {t["name"]: t for t in mcp_esquemas.publicas()}
    for n in NUEVAS:
        assert len(pub[n]["description"]) > 40, n
    assert pub["where_used"]["annotations"]["readOnlyHint"]
    assert pub["get_crews"]["annotations"]["readOnlyHint"]
    assert pub["purge_subitems"]["annotations"]["destructiveHint"]
    assert not pub["replace_resource"]["annotations"]["readOnlyHint"]
    for n in ("replace_resource", "multiply_quantities", "set_separator",
              "create_subitem", "purge_subitems"):
        assert "dry_run" in pub[n]["inputSchema"]["properties"], n
    # Lo que se dejó fuera a propósito: catálogo global sin deshacer.
    assert not {"clean_base", "replace_unit"} & set(pub)


# ── ¿Dónde se usa? ──────────────────────────────────────────────────────────

def test_where_used_de_un_insumo(ops):
    r = llamar(ops, "where_used", resource_id=CEMENTO)
    del_proy = [u for u in r["uses"] if u["where"] == "project"
                and u["project_id"] == PID]
    assert len(del_proy) == 16
    assert all(u["editable"] and u["item_id"] for u in del_proy)
    assert r["counts"]["project"] >= 16


def test_where_used_no_nombra_proyectos_ajenos(ops):
    otro = sql("INSERT INTO usuarios (nombre,username,email,password_hash,rol)"
               " VALUES ('u','u','u@x','h','usuario') RETURNING id")[0][0]
    sql("UPDATE proyectos SET usuario_id=1")
    sql("UPDATE proyectos SET usuario_id=? WHERE id=?", otro, PID)
    yo = Operaciones(Usuario(id=1, rol='usuario'), ops.pila)
    r = llamar(yo, "where_used", resource_id=CEMENTO)
    assert not [u for u in r["uses"] if u.get("project_id") == PID]


def test_where_used_de_una_unidad_y_de_un_cu(ops):
    r = llamar(ops, "where_used", unit="BOL")
    assert any(u["where"] == "resource" and u["resource_id"] == CEMENTO
               for u in r["uses"])
    cu = ops.search_library("concreto")["results"][0]["library_id"]
    r = llamar(ops, "where_used", library_id=cu)
    assert "note" in r and isinstance(r["uses"], list)
    with pytest.raises(ErrorMCP, match="uno solo"):
        llamar(ops, "where_used", resource_id=CEMENTO, unit="BOL")


# ── Reemplazar un insumo en el proyecto ─────────────────────────────────────

def test_replace_resource_en_el_proyecto_y_se_deshace(ops):
    nuevo = otro_cemento()
    h0 = huella()
    otros = sql("SELECT COUNT(*) FROM acu_items a JOIN partidas p ON "
                "p.id=a.partida_id WHERE a.recurso_id=? AND p.proyecto_id<>?",
                CEMENTO, PID)[0][0]
    sim = llamar(ops, "replace_resource", project_id=PID, resource_id=CEMENTO,
                 new_resource_id=nuevo, dry_run=True)
    assert sim["dry_run"] and huella() == h0
    assert sim["total"]["after"] > sim["total"]["before"]   # 99 por bolsa
    r = llamar(ops, "replace_resource", project_id=PID, resource_id=CEMENTO,
               new_resource_id=nuevo)
    assert r["lines"] == 16 and r["price"] == 99
    assert sql("SELECT COUNT(*) FROM acu_items a JOIN partidas p ON "
               "p.id=a.partida_id WHERE a.recurso_id=? AND p.proyecto_id=?",
               CEMENTO, PID) == [(0,)]
    # Ni el catálogo ni otros proyectos.
    assert sql("SELECT COUNT(*) FROM acu_items a JOIN partidas p ON "
               "p.id=a.partida_id WHERE a.recurso_id=? AND p.proyecto_id<>?",
               CEMENTO, PID) == [(otros,)]
    assert sql("SELECT 1 FROM recursos WHERE id=?", CEMENTO) == [(1,)]
    # El PU sale del ACU nuevo.
    p = r["items_updated"][0]
    assert ops.validate(PID)["counts"]["unit_price_differs_from_acu"] == 0 or \
        p not in [x["item_id"] for x in
                  ops.validate(PID)["unit_price_differs_from_acu"]]
    ops.undo_last()
    assert huella() == h0


def test_replace_resource_solo_en_algunas_partidas_y_junta_lineas(ops):
    nuevo = otro_cemento()
    p1, p2 = [r[0] for r in sql(
        "SELECT DISTINCT a.partida_id FROM acu_items a JOIN partidas p ON "
        "p.id=a.partida_id WHERE a.recurso_id=? AND p.proyecto_id=? LIMIT 2",
        CEMENTO, PID)]
    sql("INSERT INTO acu_items (partida_id, recurso_id, cuadrilla, cantidad,"
        " precio) VALUES (?,?,0,1,99)", p1, nuevo)
    antes = sql("SELECT cantidad FROM acu_items WHERE partida_id=? AND "
                "recurso_id=?", p1, CEMENTO)[0][0]
    r = llamar(ops, "replace_resource", project_id=PID, resource_id=CEMENTO,
               new_resource_id=nuevo, item_ids=[p1])
    assert r["lines"] == 1
    assert sql("SELECT cantidad FROM acu_items WHERE partida_id=? AND "
               "recurso_id=?", p1, nuevo) == [(pytest.approx(antes + 1),)]
    assert sql("SELECT COUNT(*) FROM acu_items WHERE partida_id=? AND "
               "recurso_id=?", p2, CEMENTO) == [(1,)]


def test_replace_resource_se_niega_si_no_cuadra(ops):
    mo = sql("SELECT id FROM recursos WHERE tipo='MO' LIMIT 1")[0][0]
    with pytest.raises(ErrorMCP, match="tipos distintos"):
        llamar(ops, "replace_resource", project_id=PID, resource_id=CEMENTO,
               new_resource_id=mo)
    pct = sql("INSERT INTO recursos (descripcion, tipo, unidad, precio) VALUES"
              " ('ZZ %','MAT','%mt',0) RETURNING id")[0][0]
    with pytest.raises(ErrorMCP, match="no se calculan igual"):
        llamar(ops, "replace_resource", project_id=PID, resource_id=CEMENTO,
               new_resource_id=pct)
    sql("UPDATE proyectos SET estado='aprobado' WHERE id=?", PID)
    with pytest.raises(ErrorMCP, match="Aprobado"):
        llamar(ops, "replace_resource", project_id=PID, resource_id=CEMENTO,
               new_resource_id=otro_cemento())


# ── Multiplicar metrados y separadores ──────────────────────────────────────

def test_multiply_quantities_agrega_la_fila_factor(ops):
    p = con_planilla()
    m0 = sql("SELECT metrado FROM partidas WHERE id=?", p)[0][0]
    n0 = sql("SELECT COUNT(*) FROM metrados_detalle WHERE partida_id=?", p)[0][0]
    h0 = huella()
    r = llamar(ops, "multiply_quantities", project_id=PID, item_ids=[p],
               factor=2)
    assert r["changed"][0]["by"] == "planilla_row"
    assert r["changed"][0]["quantity"] == pytest.approx(2 * m0, rel=1e-3)
    assert sql("SELECT COUNT(*) FROM metrados_detalle WHERE partida_id=?",
               p) == [(n0 + 1,)]
    ops.undo_last()
    assert huella() == h0


def test_multiply_quantities_con_un_titulo_y_bim(ops):
    tit = sql("SELECT id FROM partidas_ppto WHERE proyecto_id=? AND es_titulo=1"
              " AND nivel=1 ORDER BY item LIMIT 1", PID)[0][0]
    r = llamar(ops, "multiply_quantities", project_id=PID, item_ids=[tit],
               factor=1.5, dry_run=True)
    hechas = r["would_return"]["changed"]
    assert len(hechas) > 1
    with pytest.raises(ErrorMCP, match="distinto de 1"):
        llamar(ops, "multiply_quantities", project_id=PID, item_ids=[tit],
               factor=1)
    # Una partida medida por el modelo se salta, con su motivo.
    p = con_planilla()
    fila = sql("SELECT id FROM metrados_detalle WHERE partida_id=? LIMIT 1", p)[0][0]
    sql("INSERT INTO bim_modelos (id, proyecto_id, nombre) VALUES (900, ?, 'M')",
        PID)
    sql("INSERT INTO bim_vinculos (modelo_id, partida_id, metrado_detalle_id,"
        " global_id) VALUES (900, ?, ?, 'G1')", p, fila)
    r = llamar(ops, "multiply_quantities", project_id=PID, item_ids=[p], factor=3)
    assert r["changed"] == [] and r["skipped"][0]["reason"].endswith("BIM")


def test_set_separator_y_list_items_lo_muestra(ops):
    p = con_planilla()
    h0 = huella()
    assert llamar(ops, "set_separator", project_id=PID, item_ids=[p],
                  style="double")["changed"] == 1
    it = [x for x in ops.list_items(PID, limit=500)["items"]
          if x["item_id"] == p][0]
    assert it["separator"] == "double"
    llamar(ops, "set_separator", project_id=PID, item_ids=[p], style="none")
    assert huella() == h0


# ── Sub-partidas ────────────────────────────────────────────────────────────

def test_sub_partida_completa_crear_usar_y_purgar(ops):
    h0 = huella()
    cu = ops.search_library("mortero")["results"][0]["library_id"]
    s = llamar(ops, "create_subitem", project_id=PID, library_id=cu)
    sid = s["subitem_id"]
    assert s["item"].startswith("SP-") and s["unit_price"] > 0
    lst = llamar(ops, "list_subitems", project_id=PID)
    assert [x["subitem_id"] for x in lst["subitems"]] == [sid]
    # No aparece en el árbol del presupuesto.
    assert sid not in [x["item_id"] for x in ops.list_items(PID, limit=500)["items"]]
    p = con_planilla()
    pu0 = sql("SELECT precio_unitario FROM partidas WHERE id=?", p)[0][0]
    llamar(ops, "set_acu", item_id=p, mode="append",
           resources=[{"subitem_id": sid, "quantity": 0.5}])
    pu1 = sql("SELECT precio_unitario FROM partidas WHERE id=?", p)[0][0]
    assert pu1 == pytest.approx(pu0 + 0.5 * s["unit_price"], abs=0.02)
    assert any(r["subitem_id"] == sid for r in ops.get_acu(p)["resources"])
    usada = llamar(ops, "list_subitems", project_id=PID)["subitems"][0]
    assert usada["uses"] == 1 and usada["used_by"][0]["item_id"] == p
    # Cambiar el ACU de la sub-partida llega a la partida que la usa.
    llamar(ops, "set_acu", item_id=sid, performance=0)
    with pytest.raises(ErrorMCP, match="ya está en el ACU"):
        llamar(ops, "set_acu", item_id=p, mode="append",
               resources=[{"subitem_id": sid, "quantity": 1}])
    with pytest.raises(ErrorMCP, match="quantity"):
        llamar(ops, "set_acu", item_id=p, mode="append",
               resources=[{"subitem_id": sid, "crew": 1}])
    # En uso: purgar la salta.
    r = llamar(ops, "purge_subitems", project_id=PID)
    assert r["deleted"] == []
    r = llamar(ops, "purge_subitems", project_id=PID, subitem_ids=[sid])
    assert r["skipped"][0]["reason"] == "la usa algún ACU"
    for _ in range(3):                  # set_acu ×2 y create_subitem
        ops.undo_last()
    assert huella() == h0


def test_purgar_las_sueltas_y_no_contiene_otra(ops):
    a = llamar(ops, "create_subitem", project_id=PID, description="MEZCLA A",
               unit="m3")["subitem_id"]
    b = llamar(ops, "create_subitem", project_id=PID,
               from_item_id=con_planilla())["subitem_id"]
    with pytest.raises(ErrorMCP, match="sub-partida"):
        llamar(ops, "set_acu", item_id=a, mode="append",
               resources=[{"subitem_id": b, "quantity": 1}])
    with pytest.raises(ErrorMCP, match="Ya hay"):
        llamar(ops, "create_subitem", project_id=PID, description="mezcla a",
               unit="m3")
    sim = llamar(ops, "purge_subitems", project_id=PID, dry_run=True)
    assert len(sim["would_return"]["deleted"]) == 2
    assert len(llamar(ops, "list_subitems", project_id=PID)["subitems"]) == 2
    r = llamar(ops, "purge_subitems", project_id=PID)
    assert {x["subitem_id"] for x in r["deleted"]} == {a, b}
    assert llamar(ops, "list_subitems", project_id=PID)["total"] == 0


# ── Cuadrillas (FSR) ────────────────────────────────────────────────────────

def test_get_crews_lee_categorias_y_cuadrillas(ops):
    from core import cuadrillas as cq
    conn = d.get_db()
    try:
        cat = cq.crear_categoria(conn, PID, "OFICIAL ALBAÑIL", 450.0)
        cq.crear_cuadrilla(conn, PID, "CUADRILLA 1 OF + 1 AY", [(cat, 1)])
        conn.commit()
    finally:
        conn.close()
    r = llamar(ops, "get_crews", project_id=PID)
    c = r["categories"][0]
    assert c["description"] == "OFICIAL ALBAÑIL" and c["real_wage"] > 450
    q = r["crews"][0]
    assert q["resource_id"] and q["members"][0]["category_id"] == cat
    assert q["cost_per_day"] == pytest.approx(c["real_wage"])
    assert "fsr_parameters" in r


# ── Reportes ────────────────────────────────────────────────────────────────

def test_export_report_de_un_sub_presupuesto(ops, tmp_path):
    sub = ops.project_info(PID)["sub_budgets"][-1]["sub_budget_id"]
    assert sub
    r = llamar(ops, "export_report", project_id=PID, report="presupuesto",
               path=str(tmp_path / "s.xlsx"), sub_budget_id=sub)
    assert r["bytes"] > 0 and r["sub_budget_id"] == sub
    r = llamar(ops, "export_report", project_id=PID, report="presupuesto",
               path=str(tmp_path / "p.pdf"), sub_budget_id=0, cover=False)
    assert r["bytes"] > 0
    with pytest.raises(ErrorMCP, match="un solo sub-presupuesto"):
        llamar(ops, "export_report", project_id=PID, report="cronograma",
               path=str(tmp_path / "c.pdf"), sub_budget_id=sub)
    with pytest.raises(ErrorMCP, match="no tiene el sub-presupuesto"):
        llamar(ops, "export_report", project_id=PID, report="presupuesto",
               path=str(tmp_path / "x.pdf"), sub_budget_id=10 ** 6)


def test_export_report_presupuesto_por_formula(ops, tmp_path):
    sql("UPDATE proyectos SET modalidad='Contrata' WHERE id=?", PID)
    ops.set_formula(PID)
    r = llamar(ops, "export_report", project_id=PID,
               report="presupuesto_formula", path=str(tmp_path / "f.pdf"),
               cover=False)
    assert r["bytes"] > 1000
    with pytest.raises(ErrorMCP, match="en Excel hay"):
        llamar(ops, "export_report", project_id=PID,
               report="presupuesto_formula", path=str(tmp_path / "f.xlsx"))


# ── Índice 47-1 ─────────────────────────────────────────────────────────────

def test_la_formula_acepta_el_47_1_y_codigos_sin_cero(ops):
    sql("UPDATE proyectos SET modalidad='Contrata' WHERE id=?", PID)
    mo = sql("SELECT DISTINCT r.id FROM acu_items a JOIN partidas p ON "
             "p.id=a.partida_id JOIN recursos r ON r.id=a.recurso_id WHERE "
             "p.proyecto_id=? AND r.tipo='MO' AND r.indice_inei='47' LIMIT 1",
             PID)[0][0]
    sql("UPDATE recursos SET indice_inei='47-1' WHERE id=?", mo)
    inc = ops.get_formula(PID)["incidences"]
    codigos = [i["code"] for i in inc if i["code"] != "GU"]
    assert "47-1" in codigos and "47" in codigos
    # Cada índice en su monomio; «47 - 1» y un «7» sin cero se reconocen.
    escritos = [("47 - 1" if c == "47-1" else
                 c.lstrip("0") if c.startswith("0") else c) for c in codigos]
    grupos = [{"index_codes": escritos[i:i + 12]}
              for i in range(0, len(escritos), 12)]
    if len(grupos) > 7:
        pytest.skip("demasiados índices para este seed")
    r = ops.set_formula(PID, monomials=grupos, preview=True)
    assert r["monomials"]
