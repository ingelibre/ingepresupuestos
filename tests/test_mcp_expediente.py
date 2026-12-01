# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""MCP: redactar el expediente con el contexto en una sola llamada —
especificaciones con su ACU, memoria, cronograma y requerimientos — y los
pedidos que comparten el texto base con la IA de la app.
Sobre una copia del seed (proyecto 397, Yanque)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_mcp_326 import PID, huella, llamar, ops, sql     # noqa: E402,F401

import core.database as d                                  # noqa: E402
from core import ai_specs, mcp_prompts, mcp_stdio, prompts_ia  # noqa: E402
from core.mcp_operaciones import ErrorMCP                  # noqa: E402
from utils.formatting import norm_busqueda                 # noqa: E402

CONCRETO_SIMPLE = 24290        # título 04, con 04.01 y 04.02 debajo
CIMIENTO = 24292               # 04.01.01 CONCRETO 1:10 +30% P.G.


def _ids(titulo):
    return [x[0] for x in sql(
        "SELECT id FROM partidas_ppto WHERE proyecto_id=? AND es_titulo=0 AND"
        " item LIKE (SELECT item FROM partidas WHERE id=?) || '.%' ORDER BY item",
        PID, titulo)]


# ── get_specs con el ACU ────────────────────────────────────────────────────

def test_specs_de_un_titulo_en_una_llamada(ops):
    hijas = _ids(CONCRETO_SIMPLE)
    sql("UPDATE partidas SET especificaciones=NULL WHERE id IN (%s)"
        % ",".join("?" * len(hijas)), *hijas)
    r = llamar(ops, "get_specs", project_id=PID, title_item_id=CONCRETO_SIMPLE,
               only_missing=True)
    assert r["title"]["item"] == "04" and r["total"] == len(hijas)
    assert [x["item_id"] for x in r["items"]] == hijas and "next_offset" not in r
    c = next(x for x in r["items"] if x["item_id"] == CIMIENTO)
    assert c["unit"] == "M3" and c["quantity"] > 0 and c["performance"] > 0
    mat = {m["description"] for m in c["acu"]["MAT"]}
    assert "CEMENTO PORTLAND TIPO IP (42.5KG)" in mat and "HORMIGON" in mat
    assert {m["description"] for m in c["acu"]["MO"]} == {"OPERARIO", "OFICIAL", "PEON"}
    assert "price" not in c["acu"]["MAT"][0] and "unit" in c["acu"]["MAT"][0]
    # Sin with_acu no hay ACU; with_acu: false lo apaga.
    assert "acu" not in llamar(ops, "get_specs", project_id=PID)["items"][0]
    r = llamar(ops, "get_specs", project_id=PID, title_item_id=CONCRETO_SIMPLE,
               with_acu=False)
    assert "acu" not in r["items"][0]
    # Un ítem que no es título, o una partida de fuera del título: error.
    with pytest.raises(ErrorMCP, match="no es un título"):
        llamar(ops, "get_specs", project_id=PID, title_item_id=CIMIENTO)
    with pytest.raises(ErrorMCP, match="bajo ese título"):
        llamar(ops, "get_specs", project_id=PID, title_item_id=CONCRETO_SIMPLE,
               item_ids=[24279])


def test_specs_con_sub_partida_abren_sus_insumos(ops):
    cu = ops.search_library("mortero")["results"][0]["library_id"]
    sid = llamar(ops, "create_subitem", project_id=PID, library_id=cu)["subitem_id"]
    llamar(ops, "set_acu", item_id=CIMIENTO, mode="append",
           resources=[{"subitem_id": sid, "quantity": 0.5}])
    conn = d.get_db()
    de_sub = {h["descripcion"] for h in d.get_acu_items(conn, sid)[0]}
    conn.close()
    r = llamar(ops, "get_specs", project_id=PID, item_ids=[CIMIENTO])
    c = r["items"][0]
    assert "text" in c and c["acu"]["subitems"][0]["subitem_id"] == sid
    todos = [x for t in ("MO", "MAT", "EQ", "SC") for x in c["acu"].get(t, [])]
    assert de_sub <= {x["description"] for x in todos}
    assert any(x.get("subitem_id") == sid for x in todos)
    # La línea de la sub-partida no sale como insumo: se abrió.
    assert not any(x["description"] == c["acu"]["subitems"][0]["description"]
                   for x in todos)


def test_specs_paginadas_con_acu(ops):
    r = llamar(ops, "get_specs", project_id=PID, only_missing=False,
               with_acu=True, limit=500)
    assert len(r["items"]) == 40 and r["next_offset"] == 40      # tope con ACU
    r2 = llamar(ops, "get_specs", project_id=PID, with_acu=True, offset=40,
                limit=10)
    assert r2["offset"] == 40 and len(r2["items"]) == 10
    assert r2["items"][0]["item_id"] not in {x["item_id"] for x in r["items"]}
    sin = llamar(ops, "get_specs", project_id=PID, limit=500)
    assert len(sin["items"]) == sin["total"] and "next_offset" not in sin


# ── set_specs avisa (sin bloquear) ──────────────────────────────────────────

BUENA = """1. DESCRIPCIÓN
Cimiento corrido de concreto ciclópeo.

2. MATERIALES
- Cemento Portland tipo IP: NTP 334.090.
- Hormigón: limpio, sin materia orgánica.
- Piedras grandes de 8": sanas.
- Agua: potable.

3. EQUIPOS Y HERRAMIENTAS
- Mezcladora de concreto de 9-11 p3.
- Herramientas manuales (palas, carretillas, buggies).

4. MÉTODO DE EJECUCIÓN
Se vacía por capas alternando piedra y concreto. Se usará un vibrador si hace falta.
"""

MALA = BUENA.replace("- Agua: potable.", "- Aditivo plastificante: Sika.") \
    .replace("- Herramientas manuales", "- Vibrador de concreto.\n- Herramientas manuales")


def test_set_specs_avisa_insumos_fuera_del_acu(ops):
    r = llamar(ops, "set_specs", project_id=PID, replace=True,
               specs=[{"item_id": CIMIENTO, "text": BUENA}])
    assert r["updated"] == [CIMIENTO] and "warnings" not in r
    r = llamar(ops, "set_specs", project_id=PID, replace=True,
               specs=[{"item_id": CIMIENTO, "text": MALA}])
    assert r["updated"] == [CIMIENTO]                       # guardó igual
    w = r["warnings"][0]
    assert w["item_id"] == CIMIENTO
    assert w["not_in_acu"] == ["Aditivo plastificante", "Vibrador de concreto"]


def test_set_specs_avisa_sin_acu(ops):
    sin_acu = sql("SELECT id FROM partidas_ppto p WHERE proyecto_id=? AND "
                  "es_titulo=0 AND NOT EXISTS (SELECT 1 FROM acu_items a WHERE "
                  "a.partida_id=p.id) LIMIT 1", PID)
    pid = sin_acu[0][0] if sin_acu else None
    if pid is None:
        sql("DELETE FROM acu_items WHERE partida_id=24279")
        pid = 24279
    r = llamar(ops, "set_specs", project_id=PID, replace=True, dry_run=True,
               specs=[{"item_id": pid, "text": BUENA}])
    assert r["would_return"]["warnings"][0]["no_acu"] is True


def test_insumos_nombrados_tolerante():
    acu = ["CEMENTO PORTLAND TIPO IP (42.5KG)", "HERRAMIENTAS MANUALES",
           "HORMIGON", "PIEDRA GRANDE DE 8\"", "MEZCLADORA DE CONCRETO 9-11P3",
           "ACERO CORRUGADO FY=4200", "ALAMBRE NEGRO N 16"]
    f = lambda t: prompts_ia.insumos_nombrados(t, acu, norm_busqueda)  # noqa: E731
    texto = ("2. MATERIALES\n- CEMENTO portland\n- Agregado grueso: piedra "
             "chancada\n- Fierro corrugado de 1/2\"\n- Alambres negros\n"
             "- El concreto deberá cumplir con la resistencia pedida en planos y "
             "con la norma\n- NTP 339.034\n3. EQUIPOS\n- Herramientas menores\n"
             "- Carretilla\n4. MÉTODO DE EJECUCIÓN\n- Grúa torre\n")
    assert f(texto) == []                  # tildes, plurales, familias, genéricas
    assert f("2. MATERIALES\n- Clavos de 3\"\n- Ladrillo King Kong") == \
        ["Clavos de 3\"", "Ladrillo King Kong"]
    assert f("Sin secciones.\n- Clavos") == []


# ── El pedido de especificaciones ───────────────────────────────────────────

def test_pedido_especificaciones_comparte_el_texto_de_la_app(ops, monkeypatch):
    g = mcp_stdio.atender({"id": 1, "method": "prompts/get", "params": {
        "name": "redactar_especificaciones",
        "arguments": {"proyecto": "Yanque", "titulo": "04 CONCRETO SIMPLE"}}})
    t = g["result"]["messages"][0]["content"]["text"]
    base = prompts_ia.formato_especificacion()
    assert base in t and "04 CONCRETO SIMPLE" in t
    for paso in ("get_specs", "title_item_id", "set_specs", "warnings"):
        assert paso in t
    for n, s in enumerate(prompts_ia.SECCIONES_SPEC, 1):
        assert f"{n}. {s}" in base
    sin = mcp_prompts.obtener("redactar_especificaciones", {"proyecto": "X"})
    assert "todo el proyecto" in sin["messages"][0]["content"]["text"]
    # La IA de la app manda el MISMO texto base.
    vistos = []
    monkeypatch.setattr(ai_specs, "get_config",
                        lambda k, d='': {'api_key': 'k'}.get(k, d))
    monkeypatch.setattr(ai_specs, "_llamar_ia",
                        lambda p, k, max_tokens=0: (vistos.append(p), (None, "no"))[1])
    ai_specs.generar_spec_partida(CIMIENTO)
    assert base in vistos[0] and "HORMIGON" in vistos[0]


def test_los_textos_del_seed_casi_no_avisan(ops):
    """Las 76 especificaciones del seed (escritas por una IA): solo avisan las
    que de verdad nombran algo que su ACU no tiene. Las partidas globales
    (kit de seguridad, servicios) y las listas de propiedades no avisan."""
    from core.textos_spec import a_texto
    conn = d.get_db()
    try:
        cache, con = {}, {}
        for p in conn.execute("SELECT * FROM partidas_ppto WHERE proyecto_id=? "
                              "AND es_titulo=0", (PID,)):
            w = ops._aviso_spec(conn, dict(p), a_texto(p['especificaciones'])[0],
                                cache)
            if w:
                con[p['item']] = w.get('not_in_acu')
    finally:
        conn.close()
    assert con == {"03.02.01": ["Rodillo"], "10.03.01": ["Aditivos"],
                   "15.04.01": ["Aditivos"],
                   "14.01.02": ['Clavos con cabeza 2 1/2"',
                                "Aceite para motor SAE-30 y Gasolina"]}


# ── Memoria descriptiva ─────────────────────────────────────────────────────

def test_memoria_con_su_contexto_en_una_llamada(ops):
    r = llamar(ops, "get_memoria", project_id=PID)
    cx = r["context"]
    tot = ops.totals(PID)
    assert cx["total"] == pytest.approx(tot["total"], abs=0.01)
    assert cx["direct_cost"] == pytest.approx(tot["direct_cost"], abs=0.01)
    assert [x["value"] for x in cx["footer"]] == pytest.approx(
        [x["value"] for x in tot["footer"]], abs=0.01)
    assert cx["total_in_words"] and cx["project"]["term_days"] == 90
    assert cx["project"]["district"] and cx["sub_budgets"][0]["total"] > 0
    niveles = {x["level"] for x in cx["titles"]}
    assert niveles == {1, 2}
    assert sum(x["total"] for x in cx["titles"] if x["level"] == 1) == \
        pytest.approx(cx["direct_cost"], abs=1)
    m = cx["main_items"]
    assert len(m) == 25 and m[0]["total"] >= m[-1]["total"] > 0
    assert m[0]["share_pct"] > 0 and m[0]["unit"]
    assert "context" not in llamar(ops, "get_memoria", project_id=PID,
                                   with_context=False)


def test_set_memoria_avisa_un_total_que_no_cuadra(ops):
    cx = ops.get_memoria(PID)["context"]
    bien = f"{cx['total']:,.2f}"
    mal = f"{cx['total'] + 1234:,.2f}"
    ok = (f"8. PRESUPUESTO DEL PROYECTO\nEl presupuesto total asciende a "
          f"S/ {bien} al mes de octubre de 2026; costo directo {cx['direct_cost']:,.2f}.\n"
          "Meta: 1,250.00 m2 de plaza.")
    r = llamar(ops, "set_memoria", project_id=PID, replace=True, dry_run=True,
               text=ok)
    assert "warnings" not in r["would_return"]
    # Con el formato colombiano también se lee.
    co = bien.replace(",", " ").replace(".", ",")
    r = llamar(ops, "set_memoria", project_id=PID, replace=True, dry_run=True,
               text=f"El monto total de la obra es $ {co}.")
    assert "warnings" not in r["would_return"]
    r = llamar(ops, "set_memoria", project_id=PID, replace=True,
               text=ok.replace(bien, mal))
    assert r["warnings"][0]["cited"] == pytest.approx(cx["total"] + 1234, abs=0.01)
    assert ops.get_memoria(PID, with_context=False)["text"].startswith("8.")


def test_pedido_memoria_comparte_el_texto_de_la_app(ops, monkeypatch):
    t = mcp_prompts.obtener("memoria_descriptiva", {"proyecto": "Yanque"})
    t = t["messages"][0]["content"]["text"]
    base = prompts_ia.formato_memoria()
    assert base in t and "get_memoria" in t and "set_memoria" in t
    assert "10. MODALIDAD DE EJECUCIÓN PRESUPUESTARIA" in base
    vistos = []
    monkeypatch.setattr(ai_specs, "get_config",
                        lambda k, d='': {'api_key': 'k'}.get(k, d))
    monkeypatch.setattr(ai_specs, "_llamar_ia",
                        lambda p, k, max_tokens=0: (vistos.append(p), (None, "no"))[1])
    ai_specs.generar_memoria_descriptiva(PID)
    assert base in vistos[0] and "CHICHAS" in vistos[0].upper()


# ── Cronograma ──────────────────────────────────────────────────────────────

LIMPIEZA = 24279               # 02.01.01 LIMPIEZA DE TERRENO MANUAL, 720 m2 / 50


def test_get_schedule_trae_lo_necesario_para_decidir(ops):
    r = llamar(ops, "get_schedule", project_id=PID, limit=500)
    assert r["term_days"] == 90 and r["workday_hours"]
    t = next(x for x in r["tasks"] if x["item_id"] == LIMPIEZA)
    assert t["computed_duration"] == 15 and t["quantity"] == 720
    assert t["performance"] == 50 and t["unit"] == "M2"
    assert t["title"]["item"] == "02.01"
    assert next(x for x in r["tasks"] if x["item"] == "01.01")["title"]["item"] == "01"


def test_set_schedule_por_item_id_con_avisos(ops):
    h0 = huella()
    cim = CIMIENTO
    r = llamar(ops, "set_schedule", project_id=PID, durations_from_quantities=True,
               tasks=[{"item_id": cim, "predecessors": [{"item_id": LIMPIEZA}]}])
    t = {x["item_id"]: x for x in r["tasks"]}
    assert t[cim]["start"] > t[LIMPIEZA]["finish"]
    g = {x["item_id"]: x for x in ops.get_schedule(PID, limit=500)["tasks"]}
    assert g[cim]["predecessor_ids"] == [{"item_id": LIMPIEZA, "type": "FC", "lag": 0}]
    assert r["programmed_days"] > 0 and r["term_days"] == 90
    # Más allá del plazo: avisa, pero guarda.
    r = llamar(ops, "set_schedule", project_id=PID,
               tasks=[{"item_id": cim, "duration": 200}])
    w = {x["kind"]: x for x in r["warnings"]}
    assert w["over_term"]["programmed_days"] > 90 and "04.01.01" in w["over_term"]["items"]
    # Un ciclo nuevo no se guarda.
    with pytest.raises(ErrorMCP, match="ciclo"):
        llamar(ops, "set_schedule", project_id=PID, tasks=[
            {"item_id": LIMPIEZA, "predecessors": [{"item_id": cim}]}])
    ops.undo_last()
    ops.undo_last()
    assert huella() == h0


def test_set_schedule_avisa_partidas_sin_duracion(ops):
    sql("DELETE FROM cronograma_partidas WHERE partida_id IN (SELECT id FROM "
        "partidas WHERE proyecto_id=?)", PID)
    r = llamar(ops, "set_schedule", project_id=PID, dry_run=True,
               tasks=[{"item_id": LIMPIEZA, "duration": 3}])
    w = {x["kind"]: x for x in r["would_return"]["warnings"]}
    total = ops.get_schedule(PID)["total"]
    assert w["no_duration"]["count"] == total - 1


def test_pedido_cronograma_comparte_la_secuencia_de_la_app(monkeypatch):
    t = mcp_prompts.obtener("cronograma_obra", {"proyecto": "Yanque"})
    t = t["messages"][0]["content"]["text"]
    base = prompts_ia.reglas_secuencia_obra()
    assert base in t and "item_id" in t and "term_days" in t and "dry_run" in t
    assert "obras provisionales" in base and "concreto armado por elementos" in base
    from core import cronograma
    d.set_config('api_key', 'x')
    vistos = []
    monkeypatch.setattr(ai_specs, "_llamar_ia",
                        lambda p, k, max_tokens=0: (vistos.append(p), (None, "no"))[1])
    cronograma.auto_programar_ia(
        [{"id": 1, "item": "01", "descripcion": "X", "es_titulo": 0,
          "nivel": 1, "sub_presupuesto_id": None}], {})
    assert base in vistos[0]


# ── Requerimientos (Control de Obra) ────────────────────────────────────────

OBRA = 396                     # «En ejecución» en el seed


def _insumo(categoria, tipo='MAT'):
    from core import requerimientos as REQ
    return next(x for x in REQ._insumos_presupuesto_filas(OBRA)
                if x['categoria'] == categoria and x['tipo'] == tipo)


def test_requerimiento_crear_leer_y_deshacer(ops):
    h0 = sql("SELECT COUNT(*) FROM requerimientos")
    assert llamar(ops, "list_requirements", project_id=OBRA)["requirements"] == []
    acero = _insumo("ACERO Y SOLDADURA")
    sim = llamar(ops, "create_requirement", project_id=OBRA, dry_run=True,
                 category="acero y soldadura",
                 lines=[{"resource_id": acero["recurso_id"], "quantity": 10.2}])
    assert sim["saved"] is False and sql("SELECT COUNT(*) FROM requerimientos") == h0
    r = llamar(ops, "create_requirement", project_id=OBRA,
               category="ACERO Y SOLDADURA", date="2026-11-29",
               lines=[{"resource_id": acero["recurso_id"], "quantity": 10.2},
                      {"description": "Discos de corte", "unit": "und",
                       "quantity": 4}])
    assert r["number"] == 1 and r["type"] == "mat" and r["state"] == "abierto"
    r2 = llamar(ops, "create_requirement", project_id=OBRA,
                category="ACERO Y SOLDADURA", from_balance=True)
    assert r2["number"] == 2 and r2["lines"] > 0
    # El saldo descuenta lo ya pedido en el N°1.
    fila = next(x for x in r2["lines_detail"]
                if x["resource_id"] == acero["recurso_id"])
    assert fila["quantity"] == pytest.approx(acero["cantidad"] - 10.2, abs=1)
    lst = llamar(ops, "list_requirements", project_id=OBRA)
    assert [x["number"] for x in lst["requirements"]] == [1, 2] and lst["can_write"]
    g = llamar(ops, "get_requirement", requirement_id=r["requirement_id"])
    assert [x["description"] for x in g["lines"]][1] == "Discos de corte"
    a = g["lines"][0]
    assert a["budgeted"] == pytest.approx(acero["cantidad"]) and a["unit_price"] > 0
    assert g["total"] > 0 and g["total_in_words"] and g["project"]["name"]
    ops.undo_last()
    ops.undo_last()
    assert sql("SELECT COUNT(*) FROM requerimientos") == h0


def test_requerimiento_reglas(ops):
    eq = _insumo("EQUIPOS", "EQ")
    with pytest.raises(ErrorMCP, match="categoría desconocida"):
        llamar(ops, "create_requirement", project_id=OBRA, category="CEMENTOS X",
               from_balance=True)
    with pytest.raises(ErrorMCP, match="es EQ"):
        llamar(ops, "create_requirement", project_id=OBRA,
               category="ACERO Y SOLDADURA",
               lines=[{"resource_id": eq["recurso_id"], "quantity": 1}])
    mo = sql("SELECT r.id FROM acu_items a JOIN partidas p ON p.id=a.partida_id "
             "JOIN recursos r ON r.id=a.recurso_id WHERE p.proyecto_id=? AND "
             "r.tipo='MO' LIMIT 1", OBRA)[0][0]
    with pytest.raises(ErrorMCP, match="mano de obra"):
        llamar(ops, "create_requirement", project_id=OBRA, category="EQUIPOS",
               lines=[{"resource_id": mo, "quantity": 1}])
    with pytest.raises(ErrorMCP, match="no está en los ACU"):
        llamar(ops, "create_requirement", project_id=OBRA, category="EQUIPOS",
               lines=[{"resource_id": 999999, "quantity": 1}])
    # Bolsas, galones…: enteros hacia arriba.
    r = llamar(ops, "create_requirement", project_id=OBRA, category="EQUIPOS",
               lines=[{"resource_id": eq["recurso_id"], "quantity": 2.5}])
    assert r["type"] == "eq"
    # Fuera de «En ejecución» no se escribe; un cerrado no recibe TDR.
    with pytest.raises(ErrorMCP, match="En ejecución"):
        llamar(ops, "create_requirement", project_id=PID, category="EQUIPOS",
               from_balance=True)
    sql("UPDATE requerimientos SET estado='cerrado' WHERE id=?", r["requirement_id"])
    with pytest.raises(ErrorMCP, match="cerrado"):
        llamar(ops, "set_requirement_tdr", requirement_id=r["requirement_id"],
               text="x")


def test_tdr_del_requerimiento_y_su_pedido(ops, monkeypatch):
    acero = _insumo("ACERO Y SOLDADURA")
    rid = llamar(ops, "create_requirement", project_id=OBRA,
                 category="ACERO Y SOLDADURA",
                 lines=[{"resource_id": acero["recurso_id"], "quantity": 50}]
                 )["requirement_id"]
    r = llamar(ops, "set_requirement_tdr", requirement_id=rid,
               text="ASUNTO: ADQUISICIÓN DE ACERO\n\n1. DENOMINACIÓN\nAcero.")
    assert r["subject"] == "ADQUISICIÓN DE ACERO"
    g = ops.get_requirement(rid)
    assert g["tdr"].startswith("1. DENOMINACIÓN") and g["has_tdr"]
    import json
    datos = json.loads(sql("SELECT tdr_datos FROM requerimientos WHERE id=?", rid)[0][0])
    assert datos["asunto"] == "ADQUISICIÓN DE ACERO" and datos["numero"] == "1"
    with pytest.raises(ErrorMCP, match="replace"):
        llamar(ops, "set_requirement_tdr", requirement_id=rid, text="otro")
    # El pedido y «Generar con IA» de la app comparten las instrucciones.
    t = mcp_prompts.obtener("requerimiento_tdr", {"proyecto": "Llamkasun"})
    t = t["messages"][0]["content"]["text"]
    base = prompts_ia.instrucciones_tdr()
    assert base in t and "create_requirement" in t and "set_requirement_tdr" in t
    from core import ai_requerimientos
    vistos = []
    monkeypatch.setattr(ai_requerimientos, "get_config",
                        lambda k, d='': {'api_key': 'k'}.get(k, d))
    monkeypatch.setattr(ai_requerimientos, "_llamar_ia",
                        lambda p, k, max_tokens=0: (vistos.append(p), (None, "no"))[1])
    ai_requerimientos.generar_tdr_ia(rid, {})
    assert vistos[0].startswith(base)
