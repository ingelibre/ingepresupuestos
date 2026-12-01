# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Las herramientas MCP: nombre, descripción y esquema (solo stdlib).

Un solo sitio: el proceso `--mcp` los publica en `tools/list` y la app los
vuelve a comprobar con `validar()` antes de ejecutar nada. Los esquemas son
estrictos: un argumento que no está aquí se rechaza, no se ignora.
"""
from __future__ import annotations

import math
import re


def _obj(props: dict, req: tuple = ()) -> dict:
    return {"type": "object", "properties": props, "required": list(req),
            "additionalProperties": False}


_ID = {"type": "integer", "minimum": 1}
_PID = dict(_ID, description="Id del proyecto (list_projects).")
_PART = dict(_ID, description="Id de la partida (list_items).")
_NUM = {"type": "number"}
_POS = {"type": "number", "minimum": 0}
_TXT = {"type": "string", "maxLength": 500}
_BOOL = {"type": "boolean"}
_LIMITE = {"type": "integer", "minimum": 1, "maximum": 500}
_DESDE = {"type": "integer", "minimum": 0}
_MODELO = dict(_ID, description="Id del modelo BIM (bim_models).")
_GLOBALES = {"type": "array", "minItems": 1, "maxItems": 5000,
             "items": {"type": "string", "minLength": 1, "maxLength": 64},
             "description": "GlobalId IFC."}
_REF_ACU = {"resource_id": _ID, "subitem_id": _ID}
_SITIO = {
    "parent_item_id": {"type": "integer", "minimum": 0,
                       "description": "Título destino (queda al final); 0 = raíz."},
    "after_item_id": dict(_ID, description="Queda justo después de esta."),
}
_KIND = {"type": "string",
         "enum": ["rubro", "pct_cd", "pct_sub", "pct_util", "subtotal"],
         "description": "rubro = monto, detalle o % del costo directo; pct_cd = % "
                        "del costo directo; pct_sub = % del último subtotal; "
                        "pct_util = % de la utilidad; subtotal = separador."}
_FUENTE = {
    "source": {"type": "string", "enum": ["ingetrazo", "ifc"],
               "description": "De dónde sale el modelo nuevo: el IngeTrazo "
                              "abierto o un archivo IFC."},
    "path": {"type": "string", "maxLength": 4096,
             "description": "Ruta absoluta del .ifc (solo con source=ifc)."},
    "document_id": {"type": "string", "maxLength": 200,
                    "description": "Documento de IngeTrazo, si hay varios "
                                   "abiertos."},
}

REPORTES = ("presupuesto", "resumen", "gastos_generales", "insumos",
            "insumos_sub", "acus", "metrados", "especificaciones",
            "memoria_descriptiva", "presupuesto_cerrado", "cronograma",
            "cronograma_valorizado", "cronograma_adquisiciones",
            "cronograma_curva_s", "formula_polinomica", "presupuesto_formula",
            "completo")
REPORTES_XLSX = ("presupuesto", "insumos", "insumos_sub", "acus", "metrados",
                 "gastos_generales", "formula_polinomica", "completo")
REPORTES_DOCX = ("resumen", "especificaciones", "memoria_descriptiva")

HERRAMIENTAS: list[dict] = [
    # ── Lectura ──────────────────────────────────────────────────────────
    {"name": "list_projects", "lee": True,
     "description": "Proyectos que el usuario de la app puede ver: id, "
                    "nombre, cliente, estado, moneda. Empieza por aquí.",
     "inputSchema": _obj({"query": _TXT, "limit": _LIMITE})},
    {"name": "project_info", "lee": True,
     "description": "Datos de un proyecto, sus sub-presupuestos y qué se "
                    "puede editar en su estado actual.",
     "inputSchema": _obj({"project_id": _PID}, ("project_id",))},
    {"name": "list_items", "lee": True,
     "description": "Títulos y partidas en orden: id, ítem, descripción, "
                    "unidad, metrado, precio unitario y parcial. `gantt_row` "
                    "es su número de fila en el cronograma.",
     "inputSchema": _obj({"project_id": _PID, "query": _TXT,
                          "sub_budget_id": dict(_DESDE, description=
                              "0 = principal; sin él, todos."),
                          "offset": _DESDE, "limit": _LIMITE},
                         ("project_id",))},
    {"name": "get_acu", "lee": True,
     "description": "Análisis de costo unitario de una partida: rendimiento, "
                    "insumos con cuadrilla, cantidad, precio y parcial. "
                    "`quantity` es la neta; con `waste_pct` (desperdicio) el "
                    "parcial usa `quantity_with_waste`.",
     "inputSchema": _obj({"item_id": _PART}, ("item_id",))},
    {"name": "search_library", "lee": True,
     "description": "Busca en la biblioteca de costos unitarios (partidas "
                    "tipo con su ACU). Los `library_id` sirven para add_items "
                    "y set_acu.",
     "inputSchema": _obj({"query": dict(_TXT, minLength=2), "group": _TXT,
                          "limit": _LIMITE}, ("query",))},
    {"name": "search_resources", "lee": True,
     "description": "Busca insumos del catálogo: mano de obra (MO), "
                    "materiales (MAT), equipos (EQ), subcontratos (SC).",
     "inputSchema": _obj({"query": dict(_TXT, minLength=2),
                          "type": {"type": "string",
                                   "enum": ["MO", "MAT", "EQ", "SC"]},
                          "limit": _LIMITE}, ("query",))},
    {"name": "totals", "lee": True,
     "description": "Costo directo, pie completo y total del presupuesto, y "
                    "el total de cada título.",
     "inputSchema": _obj({"project_id": _PID}, ("project_id",))},
    {"name": "get_metrados", "lee": True,
     "description": "Planilla de metrados de una partida (normal o de acero) "
                    "y qué filas vienen de un modelo BIM.",
     "inputSchema": _obj({"item_id": _PART}, ("item_id",))},
    {"name": "get_footer", "lee": True,
     "description": "Líneas del pie del presupuesto (gastos generales, utilidad, "
                    "impuesto…), activas o no, con su código.",
     "inputSchema": _obj({"project_id": _PID}, ("project_id",))},
    {"name": "validate", "lee": True,
     "description": "Revisa un proyecto sin cambiarlo: partidas sin metrado, "
                    "sin ACU o sin precio, ítems repetidos, PU que no cuadra "
                    "con su ACU, un insumo con varios precios.",
     "inputSchema": _obj({"project_id": _PID}, ("project_id",))},
    # ── Escritura ────────────────────────────────────────────────────────
    {"name": "create_project", "lee": False,
     "description": "Crea un proyecto vacío y lo abre. Lo que no se indique "
                    "toma los valores por defecto del usuario (moneda, "
                    "jornada, impuesto del país).",
     "inputSchema": _obj({
         "name": dict(_TXT, minLength=1), "client": _TXT, "location": _TXT,
         "sub_budget": _TXT, "cost_date": dict(_TXT, description="dd/mm/aaaa"),
         "term_days": {"type": "integer", "minimum": 1, "maximum": 10000},
         "currency": _TXT,
         "workday_hours": {"type": "integer", "minimum": 1, "maximum": 24},
     }, ("name",))},
    {"name": "add_items", "lee": False,
     "description": "Agrega títulos y partidas, en orden. Cada elemento lleva "
                    "`library_id` (entra con su ACU), o `title: true` con "
                    "`description`, o `description` + `unit` (partida sin "
                    "ACU). `item` fija el código («01.02»); sin él se toma el "
                    "siguiente libre bajo `parent_item`. En un proyecto que "
                    "no está en soles hay que elegir `library_prices`.",
     "inputSchema": _obj({
         "project_id": _PID,
         "sub_budget_id": dict(_DESDE, description="0 o nada = principal."),
         "library_prices": {"type": "string",
                            "enum": ["library", "structure_only"],
                            "description": "Los precios de la biblioteca son "
                                           "del Perú, en soles."},
         "items": {"type": "array", "minItems": 1, "maxItems": 300,
                   "items": _obj({
                       "library_id": _ID, "title": _BOOL,
                       "description": dict(_TXT, minLength=1),
                       "unit": {"type": "string", "maxLength": 20},
                       "item": {"type": "string", "maxLength": 60,
                                "pattern": r"^\d{2,3}(\.\d{2,3})*$"},
                       "parent_item": {"type": "string", "maxLength": 60,
                                       "pattern": r"^\d{2,3}(\.\d{2,3})*$"},
                       "quantity": _POS})},
     }, ("project_id", "items"))},
    {"name": "set_metrado", "lee": False,
     "description": "Pone el metrado de una partida: con `rows` escribe la "
                    "planilla (parcial = producto de las dimensiones "
                    "presentes) o con `quantity` un número directo. Si ya hay "
                    "planilla hace falta `replace: true`. No toca filas que "
                    "vienen de un modelo BIM.",
     "inputSchema": _obj({
         "item_id": _PART, "quantity": _POS, "replace": _BOOL,
         "rows": {"type": "array", "minItems": 1, "maxItems": 2000,
                  "items": _obj({
                      "description": _TXT, "structures": _NUM,
                      "elements": _NUM, "area": _NUM, "length": _NUM,
                      "width": _NUM, "height": _NUM})},
     }, ("item_id",))},
    {"name": "set_acu", "lee": False,
     "description": "Cambia el ACU de una partida (o de una sub-partida): "
                    "rendimiento, insumos del catálogo (`resource_id`), "
                    "sub-partidas (`subitem_id`), o copia el de `library_id`. "
                    "Con cuadrilla la cantidad se deriva. Si ya hay insumos, "
                    "`mode` dice si se agregan o se reemplazan.",
     "inputSchema": _obj({
         "item_id": _PART,
         "performance": dict(_POS, description="Producción por día; 0 = no "
                                               "aplica."),
         "library_id": _ID,
         "library_prices": {"type": "string",
                            "enum": ["library", "structure_only"]},
         "mode": {"type": "string", "enum": ["append", "replace"]},
         "resources": {"type": "array", "minItems": 1, "maxItems": 200,
                       "items": _obj({
                           "resource_id": _ID,
                           "subitem_id": dict(_ID, description=
                               "Sub-partida del proyecto (list_subitems), con "
                               "quantity; en vez de resource_id."),
                           "crew": _POS, "quantity": _POS})},
     }, ("item_id",))},
    {"name": "edit_items", "lee": False,
     "description": "Cambia la descripción o la unidad de títulos y partidas.",
     "inputSchema": _obj({
         "project_id": _PID,
         "changes": {"type": "array", "minItems": 1, "maxItems": 500,
                     "items": _obj({"item_id": _PART,
                                    "description": dict(_TXT, minLength=1),
                                    "unit": {"type": "string", "maxLength": 20}},
                                   ("item_id",))}},
         ("project_id", "changes"))},
    {"name": "move_item", "lee": False,
     "description": "Mueve un título (con lo que cuelga) o una partida dentro de "
                    "su sub-presupuesto. Da parent_item_id o after_item_id. "
                    "Renumera los ítems.",
     "inputSchema": _obj(dict(_SITIO, project_id=_PID, item_id=_PART),
                         ("project_id", "item_id"))},
    {"name": "copy_item", "lee": False,
     "description": "Duplica un título (con lo que cuelga) o una partida, con su "
                    "ACU y metrados, en el mismo sub-presupuesto. Da "
                    "parent_item_id o after_item_id. Renumera los ítems.",
     "inputSchema": _obj(dict(_SITIO, project_id=_PID, item_id=_PART),
                         ("project_id", "item_id"))},
    {"name": "delete_items", "lee": False, "destruye": True,
     "description": "Borra títulos o partidas y renumera. Pregunta antes al "
                    "usuario. Un título con contenido exige with_children. Se "
                    "niega si ya hay avance de obra registrado.",
     "inputSchema": _obj({
         "project_id": _PID, "with_children": _BOOL,
         "item_ids": {"type": "array", "minItems": 1, "maxItems": 500,
                      "items": _ID}}, ("project_id", "item_ids"))},
    {"name": "edit_acu", "lee": False,
     "description": "Cambia la cuadrilla, la cantidad o el % de desperdicio "
                    "(`waste_pct`, solo materiales y subcontratos) de insumos "
                    "que YA están en el ACU (`changes`), o los quita "
                    "(`remove`). Para agregar, set_acu.",
     "inputSchema": _obj({
         "item_id": _PART,
         "changes": {"type": "array", "minItems": 1, "maxItems": 200,
                     "items": _obj(dict(_REF_ACU, crew=_POS, quantity=_POS,
                                        waste_pct={"type": "number",
                                                   "minimum": 0,
                                                   "maximum": 100}))},
         "remove": {"type": "array", "minItems": 1, "maxItems": 200,
                    "items": _obj(_REF_ACU)}}, ("item_id",))},
    {"name": "update_project", "lee": False,
     "description": "Cambia los datos generales del proyecto. No cambia moneda, "
                    "jornada ni estado.",
     "inputSchema": _obj({
         "project_id": _PID, "name": dict(_TXT, minLength=1), "client": _TXT,
         "site_manager": dict(_TXT, description="Administrador de la obra, si no "
                                                "es el cliente."),
         "location": _TXT, "sub_budget": _TXT,
         "cost_date": dict(_TXT, description="dd/mm/aaaa"),
         "term_days": {"type": "integer", "minimum": 1, "maximum": 10000},
         "total_name": dict(_TXT, description="Nombre impreso del total final.")},
         ("project_id",))},
    {"name": "set_footer", "lee": False,
     "description": "Reemplaza las líneas del pie, en orden. Parte de get_footer y "
                    "conserva los `code`; una línea nueva va sin code.",
     "inputSchema": _obj({
         "project_id": _PID,
         "lines": {"type": "array", "minItems": 1, "maxItems": 60,
                   "items": _obj({
                       "code": {"type": "string", "minLength": 1, "maxLength": 40},
                       "name": dict(_TXT, minLength=1), "kind": _KIND,
                       "pct": _POS, "amount": _POS, "active": _BOOL,
                       "show_pct": _BOOL}, ("name", "kind"))}},
         ("project_id", "lines"))},
    {"name": "set_price", "lee": False,
     "description": "Fija el precio de un insumo EN EL PROYECTO (en todas sus "
                    "partidas: un insumo, un precio por proyecto). No cambia "
                    "el catálogo.",
     "inputSchema": _obj({"project_id": _PID, "resource_id": _ID,
                          "price": _POS},
                         ("project_id", "resource_id", "price"))},
    {"name": "set_schedule", "lee": False,
     "description": "Duración (días), inicio y predecesoras de partidas en el "
                    "cronograma; las predecesoras van por item_id (no por "
                    "número de fila) y todo el cronograma cabe en una llamada. "
                    "`durations_from_quantities` calcula las duraciones como "
                    "⌈metrado / rendimiento⌉. Un ciclo nuevo se rechaza; "
                    "responde `warnings` si el fin pasa del plazo, si quedan "
                    "partidas sin duración o si ya había ciclos.",
     "inputSchema": _obj({
         "project_id": _PID, "durations_from_quantities": _BOOL,
         "tasks": {"type": "array", "minItems": 1, "maxItems": 2000,
                   "items": _obj({
                       "item_id": _PART,
                       "duration": {"type": "integer", "minimum": 0,
                                    "maximum": 10000},
                       "start_day": {"type": "integer", "minimum": 1,
                                     "maximum": 100000},
                       "milestone": _BOOL,
                       "predecessors": {
                           "type": "array", "maxItems": 50,
                           "items": _obj({
                               "item_id": _PART,
                               "type": {"type": "string",
                                        "enum": ["FC", "CC", "FF", "CF"]},
                               "lag": {"type": "integer", "minimum": -1000,
                                       "maximum": 1000}}, ("item_id",))}},
                       ("item_id",))},
     }, ("project_id",))},
    {"name": "undo_last", "lee": False,
     "description": "Deshace la última escritura hecha por la IA. Si el "
                    "usuario editó ese proyecto después, se niega: "
                    "en ese caso solo él puede deshacer, desde la app.",
     "inputSchema": _obj({})},
    # ── Salida ───────────────────────────────────────────────────────────
    # ── Especificaciones, memoria, gastos, fórmula, obra ─────────────────
    {"name": "get_specs", "lee": True,
     "description": "Especificaciones técnicas. Sin item_ids: qué partidas "
                    "tienen y cuáles no (paginado: offset/limit, next_offset). "
                    "Con item_ids: además su texto. title_item_id: solo las "
                    "partidas que cuelgan de ese título. with_acu (por defecto "
                    "sí con item_ids, only_missing o title_item_id): unidad, "
                    "metrado, rendimiento y los insumos de su ACU por tipo "
                    "(MO/MAT/EQ/SC, sin precios, con los de sus sub-partidas): "
                    "todo lo necesario para redactar un título en una sola "
                    "llamada. Con ACU, como mucho 40 por página.",
     "inputSchema": _obj({"project_id": _PID,
                          "item_ids": {"type": "array", "minItems": 1,
                                       "maxItems": 30, "items": _PART},
                          "title_item_id": dict(_ID, description=(
                              "Título (list_items): sus partidas, a cualquier "
                              "profundidad.")),
                          "with_acu": _BOOL,
                          "only_missing": _BOOL, "offset": _DESDE, "limit": _LIMITE}, ("project_id",))},
    {"name": "set_specs", "lee": False, "destruye": True,
     "description": "Escribe especificaciones técnicas en texto plano (sin "
                    "markdown; cada sección con su título en mayúsculas en una "
                    "línea: «1. DESCRIPCIÓN»; toda línea solo en mayúsculas "
                    "sale en negrita; los insumos en líneas «- …»). Lee antes "
                    "get_specs con with_acu: materiales y equipos deben ser los "
                    "de la partida. Hasta 30 por llamada. No pisa un texto "
                    "existente sin `replace: true`. Guarda igual, pero devuelve "
                    "`warnings` por partida si no tiene ACU o si MATERIALES o "
                    "EQUIPOS nombran insumos que su ACU no tiene.",
     "inputSchema": _obj({"project_id": _PID, "specs": {
         "type": "array", "minItems": 1, "maxItems": 30, "items": _obj({
             "item_id": _PART,
             "text": {"type": "string", "minLength": 1, "maxLength": 20000}},
             ("item_id", "text"))},
         "replace": _BOOL, "discard_images": _BOOL}, ("project_id", "specs"))},
    {"name": "get_memoria", "lee": True,
     "description": "Memoria descriptiva del proyecto, en texto, y (salvo "
                    "with_context: false) todo lo necesario para redactarla en "
                    "una llamada: datos generales, ubicación, modalidad, plazo, "
                    "notas, sub-presupuestos, títulos de nivel 1 y 2 con sus "
                    "montos, el pie impreso (CD, gastos, utilidad, impuesto, "
                    "total y total en letras) y las 25 partidas de mayor monto.",
     "inputSchema": _obj({"project_id": _PID, "with_context": _BOOL},
                         ("project_id",))},
    {"name": "set_memoria", "lee": False, "destruye": True,
     "description": "Escribe la memoria descriptiva (texto plano, secciones "
                    "«1. …» en mayúsculas). No la pisa sin `replace: true`. "
                    "Guarda igual, pero devuelve `warnings` si una línea de "
                    "«presupuesto total», «monto total»… cita un monto que no "
                    "es ninguno del presupuesto.",
     "inputSchema": _obj({"project_id": _PID,
                          "text": {"type": "string", "minLength": 1,
                                   "maxLength": 100000},
                          "replace": _BOOL, "discard_images": _BOOL},
                         ("project_id", "text"))},
    {"name": "get_overhead", "lee": True,
     "description": "Detalle de un rubro del pie (por defecto GG, los gastos "
                    "generales): personal, oficina, seguros…",
     "inputSchema": _obj({"project_id": _PID, "code": _TXT}, ("project_id",))},
    {"name": "set_overhead", "lee": False, "destruye": True,
     "description": "Escribe el detalle completo de un rubro del pie. Cada fila: "
                    "`group: true` con description, o un gasto con quantity y "
                    "price (participation_pct 100 si no se da). Monto = "
                    "cantidad × participación × precio.",
     "inputSchema": _obj({"project_id": _PID, "code": _TXT, "rows": {
         "type": "array", "minItems": 1, "maxItems": 200, "items": _obj({
             "group": _BOOL, "description": dict(_TXT, minLength=1), "unit": _TXT,
             "quantity": _POS, "price": _POS,
             "participation_pct": {"type": "number", "minimum": 0,
                                   "maximum": 100}}, ("description",))},
         "replace": _BOOL}, ("project_id", "rows"))},
    {"name": "get_formula", "lee": True,
     "description": "Fórmula polinómica: monomios guardados, períodos, K, y la "
                    "incidencia de cada índice unificado en la obra.",
     "inputSchema": _obj({"project_id": _PID, "formula_id": _ID},
                         ("project_id",))},
    {"name": "set_formula", "lee": False, "destruye": True,
     "description": "Arma y guarda la fórmula polinómica. Sin `monomials`, "
                    "agrupa sola siguiendo el D.S. 011-79-VC (revisa "
                    "`warnings`). Con `monomials`, "
                    "reparte TODOS los índices de get_formula (menos GU, que se "
                    "agrega solo). Los coeficientes los calcula la app y suman "
                    "1.000. `preview: true` no guarda (no hay "
                    "dry_run). Con solo `periods` y sin `replace` cambia los "
                    "períodos y respeta los monomios; `replace: true` sin "
                    "`monomials` los rehace. Áreas INEI: get_formula. No se "
                    "aplica en administración directa.",
     "inputSchema": _obj({"project_id": _PID, "formula_id": _ID, "monomials": {
         "type": "array", "minItems": 1, "maxItems": 8, "items": _obj({
             "symbol": {"type": "string", "minLength": 1, "maxLength": 4},
             "description": _TXT,
             "index_codes": {"type": "array", "minItems": 1, "maxItems": 80,
                             "items": {"type": "string", "minLength": 1,
                                       "maxLength": 4}}}, ("index_codes",))},
         "periods": _obj({
             "base_year": {"type": "integer", "minimum": 1990, "maximum": 2100},
             "base_month": {"type": "integer", "minimum": 1, "maximum": 12},
             "adjust_year": {"type": "integer", "minimum": 1990, "maximum": 2100},
             "adjust_month": {"type": "integer", "minimum": 1, "maximum": 12},
             "area": {"type": "string", "pattern": "[0-9]{2}"}}),
         "replace": _BOOL, "preview": _BOOL}, ("project_id",))},
    {"name": "get_schedule", "lee": True,
     "description": "Cronograma: de cada partida, su título, unidad, metrado, "
                    "rendimiento y duración calculada (⌈metrado / "
                    "rendimiento⌉), la duración programada, predecesoras (por "
                    "gantt_row y por item_id), inicio y fin (día calendario de "
                    "obra) y ruta crítica; y el plazo del proyecto. La duración "
                    "va en días laborables.",
     "inputSchema": _obj({"project_id": _PID, "offset": _DESDE,
                          "limit": _LIMITE}, ("project_id",))},
    {"name": "s_curve", "lee": True,
     "description": "Curva S: avance programado, reprogramado y real por período.",
     "inputSchema": _obj({"project_id": _PID, "period": {
         "type": "string", "enum": ["month", "week", "calendar_month"]}},
         ("project_id",))},
    {"name": "list_valuations", "lee": True,
     "description": "Valorizaciones de obra con sus montos y avance.",
     "inputSchema": _obj({"project_id": _PID}, ("project_id",))},
    {"name": "get_valuation", "lee": True,
     "description": "Una valorización: metrado contratado, anterior, actual y "
                    "acumulado por partida, y su reajuste.",
     "inputSchema": _obj({"valuation_id": _ID, "only_executed": _BOOL,
                          "offset": _DESDE, "limit": _LIMITE},
                         ("valuation_id",))},
    {"name": "list_requirements", "lee": True,
     "description": "Requerimientos de obra (Control de Obra) del proyecto: "
                    "número, fecha, categoría, tipo (mat/eq/sc), estado "
                    "(abierto/cerrado), líneas y si tiene TDR; y las categorías "
                    "válidas para crear uno.",
     "inputSchema": _obj({"project_id": _PID}, ("project_id",))},
    {"name": "get_requirement", "lee": True,
     "description": "Detalle de un requerimiento: sus líneas con P.U. del "
                    "proyecto, parcial, lo presupuestado, lo pedido en otros "
                    "requerimientos y el saldo; total y total en letras, el "
                    "TDR guardado y, si pide acero, el desglose en varillas de "
                    "9 m por diámetro. Es lo que hace falta para redactar su TDR.",
     "inputSchema": _obj({"requirement_id": _ID}, ("requirement_id",))},
    {"name": "create_requirement", "lee": False,
     "description": "Crea el siguiente requerimiento (numeración correlativa) "
                    "de una categoría de list_requirements; el tipo (mat/eq/sc) "
                    "sale de ella. Solo con el proyecto «En ejecución». Las "
                    "líneas: insumos de los ACU del proyecto (resource_id, del "
                    "mismo tipo; la mano de obra no va por requerimiento) o "
                    "extras sin resource_id con description y unit. "
                    "`from_balance: true` las precarga como la app: lo "
                    "presupuestado de esa categoría menos lo ya pedido en otros "
                    "requerimientos; `lines` se suman o corrigen esa carga. "
                    "Las unidades por pieza (bolsa, galón, varilla…) se "
                    "redondean hacia arriba.",
     "inputSchema": _obj({
         "project_id": _PID,
         "category": dict(_TXT, minLength=1),
         "date": {"type": "string", "maxLength": 10, "description": "aaaa-mm-dd"},
         "from_balance": _BOOL,
         "notes": {"type": "string", "maxLength": 4000},
         "lines": {"type": "array", "minItems": 1, "maxItems": 500,
                   "items": _obj({"resource_id": _ID,
                                  "description": _TXT, "unit": _TXT,
                                  "quantity": _POS},
                                 ("quantity",))}},
         ("project_id", "category"))},
    {"name": "set_requirement_tdr", "lee": False, "destruye": True,
     "description": "Guarda el cuerpo del documento del requerimiento (TDR o "
                    "especificaciones técnicas), en texto plano. Si la primera "
                    "línea es «ASUNTO: …», va al encabezado. Solo abierto y con "
                    "el proyecto «En ejecución»; no pisa un TDR sin "
                    "`replace: true`.",
     "inputSchema": _obj({"requirement_id": _ID,
                          "text": {"type": "string", "minLength": 1,
                                   "maxLength": 60000},
                          "replace": _BOOL}, ("requirement_id", "text"))},
    {"name": "create_valuation", "lee": False,
     "description": "Crea la siguiente valorización. Solo con el proyecto «En "
                    "ejecución». Fechas aaaa-mm-dd.",
     "inputSchema": _obj({
         "project_id": _PID,
         "from_date": {"type": "string", "maxLength": 10, "description": "aaaa-mm-dd"},
         "to_date": {"type": "string", "maxLength": 10, "description": "aaaa-mm-dd"}},
         ("project_id", "from_date", "to_date"))},
    {"name": "set_valuation_progress", "lee": False, "destruye": True,
     "description": "Metrado ejecutado en el período por partida (el del "
                    "período, no el acumulado). Avisa si pasa del contratado.",
     "inputSchema": _obj({"valuation_id": _ID, "items": {
         "type": "array", "minItems": 1, "maxItems": 500, "items": _obj({
             "item_id": _PART, "quantity": _POS}, ("item_id", "quantity"))}},
         ("valuation_id", "items"))},
    {"name": "export_report", "lee": True,
     "description": "Genera un reporte en PDF, Excel o Word en la ruta absoluta "
                    "dada. No pisa un archivo existente sin "
                    "`overwrite: true`. `presupuesto_formula` (solo PDF) "
                    "separa las partidas por fórmula polinómica. Con "
                    "`sub_budget_id` sale solo ese sub-presupuesto "
                    "(presupuesto, presupuesto_cerrado, acus, insumos, "
                    "insumos_sub, metrados, especificaciones, resumen).",
     "inputSchema": _obj({
         "project_id": _PID,
         "report": {"type": "string", "enum": list(REPORTES)},
         "path": {"type": "string", "minLength": 1, "maxLength": 4096,
                  "description": "Ruta absoluta terminada en .pdf, .xlsx o .docx."},
         "overwrite": _BOOL, "cover": _BOOL,
         "sub_budget_id": dict(_DESDE, description=
             "0 = principal (project_info); sin él, todo el proyecto.")},
         ("project_id", "report", "path"))},
    {"name": "screenshot", "lee": True,
     "description": "Imagen de lo que se ve en la app (o de la pestaña de un "
                    "proyecto abierto). Las pantallas de configuración y de "
                    "claves no se capturan.",
     "inputSchema": _obj({"project_id": _PID})},
    # ── Catálogo, sub-partidas, cuadrillas, metrados (3.2.6) ─────────────
    {"name": "where_used", "lee": True,
     "description": "¿Dónde se usa? Un insumo (`resource_id`): ACU de "
                    "proyectos, CU de la biblioteca y documentos de obra. Un "
                    "CU de la biblioteca (`library_id`): partidas que salieron "
                    "de él. Una unidad (`unit`, escrita exactamente): insumos, "
                    "CU, partidas y gastos generales. Antes de replace_resource.",
     "inputSchema": _obj({"resource_id": _ID, "library_id": _ID,
                          "unit": {"type": "string", "minLength": 1,
                                   "maxLength": 20},
                          "limit": _LIMITE})},
    {"name": "replace_resource", "lee": False,
     "description": "Cambia un insumo por otro del catálogo en los ACU de UN "
                    "proyecto (o solo en `item_ids`), con cuadrilla y "
                    "cantidad. Mismo tipo y unidades que se calculan igual. "
                    "Si la partida ya tenía el nuevo, se juntan en una línea. "
                    "El nuevo toma su precio en el proyecto o el del catálogo. "
                    "No cambia el catálogo ni otros proyectos.",
     "inputSchema": _obj({"project_id": _PID,
                          "resource_id": dict(_ID, description="El que sale."),
                          "new_resource_id": dict(_ID, description="El que entra "
                                                  "(search_resources)."),
                          "item_ids": dict({"type": "array", "minItems": 1, "maxItems": 2000, "items": _ID}, description=
                              "Solo en estas partidas o sub-partidas.")},
                         ("project_id", "resource_id", "new_resource_id"))},
    {"name": "multiply_quantities", "lee": False,
     "description": "Multiplica el metrado de partidas por un factor (un título "
                    "trae todas las suyas). Con planilla se agrega una fila "
                    "«Factor ×f» y las filas que había no se tocan. Se saltan "
                    "las de acero y las medidas por un modelo BIM.",
     "inputSchema": _obj({"project_id": _PID, "item_ids": {"type": "array", "minItems": 1, "maxItems": 2000, "items": _ID},
                          "factor": {"type": "number", "minimum": 0,
                                     "maximum": 1000000}},
                         ("project_id", "item_ids", "factor"))},
    {"name": "set_separator", "lee": False,
     "description": "Línea debajo de filas del presupuesto (árbol y PDF): "
                    "single, thick, double; none la quita. Solo dibujo: no "
                    "cambia ítems ni montos.",
     "inputSchema": _obj({"project_id": _PID, "item_ids": {"type": "array", "minItems": 1, "maxItems": 2000, "items": _ID},
                          "style": {"type": "string", "enum":
                                    ["single", "thick", "double", "none"]}},
                         ("project_id", "item_ids", "style"))},
    {"name": "list_subitems", "lee": True,
     "description": "Sub-partidas del proyecto (análisis auxiliares que entran "
                    "en otros ACU como un insumo): PU y qué partidas las usan.",
     "inputSchema": _obj({"project_id": _PID, "only_unused": _BOOL},
                         ("project_id",))},
    {"name": "create_subitem", "lee": False,
     "description": "Crea una sub-partida: vacía (`description`, `unit`, "
                    "`performance`), copiando un CU de la biblioteca "
                    "(`library_id`) o el ACU de una partida (`from_item_id`). "
                    "Luego set_acu para su ACU y set_acu resources: "
                    "[{subitem_id, quantity}] para usarla. Una sub-partida no "
                    "contiene otra.",
     "inputSchema": _obj({
         "project_id": _PID, "description": dict(_TXT, minLength=1),
         "unit": {"type": "string", "maxLength": 20},
         "performance": _POS, "library_id": _ID, "from_item_id": _PART,
         "library_prices": {"type": "string",
                            "enum": ["library", "structure_only"]}},
         ("project_id",))},
    {"name": "purge_subitems", "lee": False, "destruye": True,
     "description": "Borra sub-partidas que ningún ACU usa (sin `subitem_ids`, "
                    "todas las sueltas). Una en uso nunca se borra: sale en "
                    "`skipped`.",
     "inputSchema": _obj({"project_id": _PID, "subitem_ids": {
         "type": "array", "minItems": 1, "maxItems": 500, "items": _ID}},
         ("project_id",))},
    {"name": "get_crews", "lee": True,
     "description": "Categorías de mano de obra con su factor de salario real "
                    "(FSR) y cuadrillas del proyecto, con su costo por jornada "
                    "y su resource_id para set_acu. Solo lectura.",
     "inputSchema": _obj({"project_id": _PID}, ("project_id",))},
    # ── Puente BIM ───────────────────────────────────────────────────────
    {"name": "bim_models", "lee": True,
     "description": "Modelos BIM registrados en el proyecto.",
     "inputSchema": _obj({"project_id": _PID}, ("project_id",))},
    {"name": "bim_diff", "lee": True,
     "description": "Compara un modelo registrado con el actual (IngeTrazo "
                    "abierto o IFC) sin escribir nada. Sin `model_id` propone "
                    "las partidas del modelo nuevo con sus GlobalId.",
     "inputSchema": _obj(dict(_FUENTE, project_id=_PID, model_id=_MODELO),
                         ("project_id", "source"))},
    {"name": "bim_apply", "lee": False,
     "description": "Con `model_id` aplica los cambios del modelo a las "
                    "partidas vinculadas (`item_ids` las limita). Sin "
                    "`model_id` registra el modelo en el proyecto. Los "
                    "metrados escritos a mano no se tocan.",
     "inputSchema": _obj(dict(_FUENTE, project_id=_PID, model_id=_MODELO,
                              item_ids={"type": "array", "minItems": 1,
                                        "maxItems": 2000, "items": _ID}),
                         ("project_id", "source"))},
    {"name": "link_elements", "lee": False,
     "description": "Vincula elementos del modelo a una partida: cada uno es "
                    "una fila de su planilla. `measure` elige la cantidad "
                    "(NetSideArea…); sin ella, el metrado del elemento. "
                    "`unlink: true` los desvincula. Los que no se pudieron "
                    "vincular salen en `skipped` con el motivo. Un metrado "
                    "escrito a mano solo se reemplaza con replace_manual.",
     "inputSchema": _obj({"item_id": _PART, "model_id": _MODELO,
                          "global_ids": _GLOBALES, "measure": _TXT,
                          "factor": {"type": "number"}, "unlink": _BOOL,
                          "replace_manual": _BOOL},
                         ("item_id", "model_id", "global_ids"))},
    {"name": "show_in_model", "lee": True,
     "description": "Selecciona en el IngeTrazo abierto los elementos de una "
                    "partida o los GlobalId dados.",
     "inputSchema": _obj({"item_id": _PART, "global_ids": _GLOBALES,
                          "document_id": _FUENTE["document_id"]})},
]

#: Escrituras que admiten `dry_run` (las demás no corren en una transacción
#: de esta app, o no tienen qué medir).
SIMULABLES = ("add_items", "set_metrado", "set_acu", "set_price", "set_schedule",
              "edit_items", "move_item", "copy_item", "delete_items", "edit_acu",
              "update_project", "set_footer", "set_specs", "set_memoria",
              "set_overhead", "set_valuation_progress", "replace_resource",
              "multiply_quantities", "set_separator", "create_subitem",
              "purge_subitems", "create_requirement", "set_requirement_tdr")
for _h in HERRAMIENTAS:
    if _h["name"] in SIMULABLES:
        _h["inputSchema"]["properties"]["dry_run"] = {
            "type": "boolean",
            "description": "true = no guarda nada: devuelve qué pasaría y el "
                           "total antes y después."}

POR_NOMBRE = {h["name"]: h for h in HERRAMIENTAS}

#: Las que necesitan hablar con IngeTrazo: se piden fuera del hilo de Qt.
CON_INGETRAZO = ("bim_diff", "bim_apply", "show_in_model")


def publicas() -> list[dict]:
    """Las herramientas como las pide MCP, con `instance_id` opcional."""
    out = []
    for h in HERRAMIENTAS:
        esquema = dict(h["inputSchema"])
        esquema["properties"] = dict(
            esquema["properties"],
            instance_id={"type": "string", "maxLength": 64,
                         "description": "Solo si hay varias ventanas de "
                                        "IngePresupuestos abiertas."})
        out.append({"name": h["name"], "description": h["description"],
                    "inputSchema": esquema,
                    "annotations": {"readOnlyHint": h["lee"],
                                    "destructiveHint": bool(h.get("destruye")),
                                    "openWorldHint": False}})
    return out


class ErrorDeArgumentos(ValueError):
    pass


def validar(nombre: str, args) -> dict:
    h = POR_NOMBRE.get(nombre)
    if h is None:
        raise ErrorDeArgumentos(f"herramienta desconocida: {nombre!r}")
    _validar(args, h["inputSchema"], "argumentos")
    return args


#: Lo que no cabe en un Excel ni en un Word (XML): con uno guardado, todos los
#: reportes de ese formato del proyecto fallaban. Saltos y tabuladores sí.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")

_TIPOS = {"object": dict, "array": list, "string": str, "boolean": bool}


def _validar(v, esquema: dict, donde: str) -> None:
    tipo = esquema.get("type")
    if tipo in _TIPOS and not isinstance(v, _TIPOS[tipo]):
        raise ErrorDeArgumentos(f"{donde}: se esperaba {tipo}")
    if tipo == "integer" and type(v) is not int:
        raise ErrorDeArgumentos(f"{donde}: se esperaba un entero")
    if tipo == "number":
        if type(v) not in (int, float) or not math.isfinite(v):
            raise ErrorDeArgumentos(f"{donde}: se esperaba un número finito")
        if abs(v) > 1e15:
            raise ErrorDeArgumentos(f"{donde}: número fuera de rango")
    if tipo == "integer" and abs(v) > 2 ** 62:
        raise ErrorDeArgumentos(f"{donde}: número fuera de rango")
    if "enum" in esquema and v not in esquema["enum"]:
        raise ErrorDeArgumentos(
            f"{donde}: debe ser uno de {', '.join(map(str, esquema['enum']))}")
    if "minimum" in esquema and v < esquema["minimum"]:
        raise ErrorDeArgumentos(f"{donde}: el mínimo es {esquema['minimum']}")
    if "maximum" in esquema and v > esquema["maximum"]:
        raise ErrorDeArgumentos(f"{donde}: el máximo es {esquema['maximum']}")
    if tipo == "string":
        if len(v) < esquema.get("minLength", 0) or (
                esquema.get("minLength") and not v.strip()):
            raise ErrorDeArgumentos(f"{donde}: texto vacío o muy corto")
        if len(v) > esquema.get("maxLength", 10 ** 6):
            raise ErrorDeArgumentos(f"{donde}: texto demasiado largo")
        if _CONTROL.search(v):
            raise ErrorDeArgumentos(f"{donde}: lleva caracteres de control o "
                                    "no válidos")
        if "pattern" in esquema:
            if not re.fullmatch(esquema["pattern"], v):
                raise ErrorDeArgumentos(f"{donde}: formato no válido")
    if tipo == "array":
        if len(v) < esquema.get("minItems", 0):
            raise ErrorDeArgumentos(f"{donde}: lista vacía")
        if len(v) > esquema.get("maxItems", 10 ** 6):
            raise ErrorDeArgumentos(
                f"{donde}: máximo {esquema['maxItems']} elementos")
        for i, x in enumerate(v):
            _validar(x, esquema["items"], f"{donde}[{i}]")
    if tipo == "object":
        props = esquema["properties"]
        for k in v:
            if k not in props:
                raise ErrorDeArgumentos(f"{donde}: «{k}» no existe; admite "
                                        + (", ".join(props) or "nada"))
        for k in esquema["required"]:
            if k not in v:
                raise ErrorDeArgumentos(f"{donde}: falta «{k}»")
        for k, x in v.items():
            _validar(x, props[k], f"{donde}.{k}" if donde != "argumentos" else k)
