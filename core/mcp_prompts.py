# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Pedidos listos (prompts de MCP): el cliente los ofrece en su menú «/»."""
from __future__ import annotations

from core.prompts_ia import (formato_especificacion, formato_memoria,
                             instrucciones_tdr, reglas_secuencia_obra)

_REGLAS = (" Los números los calcula IngePresupuestos: no los inventes. Antes de "
           "escribir, usa dry_run: true (preview: true en set_formula), enséñame qué cambia y el total antes y "
           "después, y espera mi visto bueno.")

PROMPTS = {
    "presupuestar_modelo": (
        "Presupuestar el modelo BIM",
        "Arma el presupuesto a partir del modelo abierto en IngeTrazo o de un IFC.",
        (("proyecto", "Proyecto donde va (por nombre)", True),
         ("ifc", "Ruta del .ifc; sin ella, el IngeTrazo abierto", False)),
        "Presupuesta el modelo BIM en el proyecto «{proyecto}». Origen: {ifc}. "
        "Mira qué propone bim_diff sin model_id, agrupa los elementos en "
        "partidas, busca cada una en search_library y dime cuáles no tienen "
        "equivalente. Cuando lo apruebe: bim_apply para registrar el modelo, "
        "add_items y link_elements. Lista los elementos que queden sin medir o "
        "sin vincular, y avisa que los precios de la biblioteca son "
        "referenciales del Perú."),
    "revisar_presupuesto": (
        "Revisar el presupuesto",
        "Busca errores y omisiones sin cambiar nada.",
        (("proyecto", "Proyecto (por nombre)", True),),
        "Revisa el proyecto «{proyecto}» SIN cambiar nada. Usa validate, "
        "list_items, totals, get_footer y get_acu de las partidas de mayor "
        "monto. Ordena lo que encuentres por cuánto afecta al total: metrados o "
        "precios en cero, rendimientos raros, partidas repetidas o que suelen "
        "acompañar a otras y faltan, pie incompleto. Separa lo seguro de lo que "
        "es solo una sospecha."),
    "que_cambio_modelo": (
        "¿Qué cambió en el modelo?",
        "Compara el modelo registrado con el actual y su efecto en el costo.",
        (("proyecto", "Proyecto (por nombre)", True),
         ("ifc", "Ruta del .ifc nuevo; sin ella, el IngeTrazo abierto", False)),
        "En el proyecto «{proyecto}», compara el modelo registrado (bim_models) "
        "con el actual usando bim_diff con su model_id. Origen: {ifc}. Dime qué "
        "elementos se agregaron, cambiaron o faltan, y qué partidas se mueven. "
        "No apliques nada hasta que te lo diga; entonces usa bim_apply solo con "
        "las partidas que apruebe."),
    "presupuesto_desde_descripcion": (
        "Presupuesto desde una descripción",
        "Propone partidas para una obra descrita en palabras.",
        (("obra", "Qué se va a construir, con sus medidas", True),),
        "Arma un presupuesto para: {obra}. Propón títulos y partidas, busca cada "
        "una en search_library y muéstrame la lista. Las medidas que no te di, "
        "pregúntalas: no las supongas. Cuando lo apruebe: create_project, "
        "add_items, set_metrado y set_footer."),
    "redactar_especificaciones": (
        "Especificaciones técnicas",
        "Redacta las especificaciones de las partidas que no las tienen, con "
        "el formato peruano de la app y los insumos de cada ACU.",
        (("proyecto", "Proyecto (por nombre)", True),
         ("titulo", "Título o capítulo (por nombre o ítem); sin él, todo el "
                    "proyecto", False)),
        "En el proyecto «{proyecto}» (alcance: {titulo}), redacta las "
        "especificaciones técnicas de las partidas que no las tienen. Usa "
        "project_info y get_memoria para el contexto de la obra, y list_items "
        "para hallar el título. Luego UNA llamada a get_specs con "
        "title_item_id (o item_ids) y only_missing: true trae, de cada "
        "partida, su unidad, metrado, rendimiento y los insumos de su ACU por "
        "tipo, incluidos los de sus sub-partidas; si responde next_offset, "
        "pide la página siguiente. Los materiales y equipos del texto deben "
        "ser los de ese ACU. Enséñame tres primero; tras mi visto bueno, "
        "guárdalas con set_specs en lotes de hasta 30 y corrige las que "
        "vuelvan con warnings. No toques las que ya tienen texto. Marca las "
        "normas que yo deba verificar.\n\n"),
    "memoria_descriptiva": (
        "Memoria descriptiva",
        "Redacta la memoria descriptiva con el formato de la app y los montos "
        "del presupuesto.",
        (("proyecto", "Proyecto (por nombre)", True),),
        "Redacta la memoria descriptiva del proyecto «{proyecto}». Una sola "
        "llamada a get_memoria trae el texto actual y el contexto: datos "
        "generales, ubicación, plazo, modalidad, sub-presupuestos, títulos con "
        "sus montos, el pie y las partidas principales. Todo monto que cites "
        "debe salir de ese contexto, tal cual (el total en letras también); "
        "las metas físicas, de las partidas y sus metrados. Lo que no esté, "
        "«(por confirmar)»: no lo inventes. Enséñame el texto; guárdalo con "
        "set_memoria cuando lo apruebe (replace: true solo si ya había uno) y "
        "corrige lo que vuelva en warnings.\n\n"),
    "cronograma_obra": (
        "Cronograma de obra",
        "Arma el cronograma (Gantt): duraciones y predecesoras con la "
        "secuencia constructiva típica, dentro del plazo.",
        (("proyecto", "Proyecto (por nombre)", True),),
        "Arma el cronograma de obra del proyecto «{proyecto}». Una llamada a "
        "get_schedule (pide más páginas con offset si total es mayor) trae "
        "cada partida con su título, metrado, rendimiento, la duración "
        "calculada ⌈metrado / rendimiento⌉ (computed_duration), lo ya "
        "programado y el plazo del proyecto (term_days). Usa la duración "
        "calculada salvo que no la haya o no tenga sentido (explícame cuáles "
        "cambias). Decide las predecesoras con esta secuencia y dámelas por "
        "item_id, nunca por número de fila. El fin NO debe pasar del plazo: "
        "si no cabe, superpón tareas con predecesoras CC y desfase antes que "
        "acortar duraciones, y dime qué partidas quedan en la ruta crítica. "
        "Escribe todo en UNA llamada a set_schedule con dry_run: true, "
        "enséñame programmed_days y los warnings (fuera de plazo, sin "
        "duración, ciclos), y guárdalo solo cuando lo apruebe.\n\n"
        "SECUENCIA CONSTRUCTIVA:\n"),
    "requerimiento_tdr": (
        "Requerimiento y TDR",
        "Arma un requerimiento de obra con los insumos del proyecto y redacta "
        "su TDR o especificaciones técnicas.",
        (("proyecto", "Proyecto (por nombre)", True),
         ("pedido", "Qué se pide: una categoría, insumos o «lo pendiente de "
                    "cemento»…; sin él, revisa uno ya creado", False)),
        "En el proyecto «{proyecto}» (Control de Obra; debe estar «En "
        "ejecución»), pedido: {pedido}. Mira list_requirements (categorías y "
        "lo ya pedido). Si hay que crear uno, propón categoría y líneas: "
        "insumos de los ACU del proyecto (resource_id, de search_resources o "
        "get_acu) o from_balance: true para lo pendiente de la categoría; "
        "pruébalo con create_requirement y dry_run: true, enséñamelo y créalo "
        "cuando lo apruebe. Luego get_requirement trae las líneas con precio, "
        "el total en letras y el desglose del acero: redacta el documento con "
        "estas reglas y guárdalo con set_requirement_tdr (replace: true solo "
        "si ya había uno y lo apruebo). Usa exactamente los insumos, "
        "cantidades y precios que trae; no inventes datos de la entidad.\n\n"),
    "armar_formula": (
        "Armar la fórmula polinómica",
        "Propone los monomios con sus índices y coeficientes.",
        (("proyecto", "Proyecto (por nombre)", True),),
        "Arma la fórmula polinómica del proyecto «{proyecto}». Mira get_formula, "
        "usa set_formula con preview: true y explícame cada monomio, sus "
        "advertencias y los insumos sin índice. Guárdala solo cuando lo apruebe."),
}


#: Texto base compartido con la IA de la app (`core.prompts_ia`): se añade
#: al final del pedido, sin copiarlo aquí.
_BASE = {"redactar_especificaciones": formato_especificacion,
         "memoria_descriptiva": formato_memoria,
         "cronograma_obra": reglas_secuencia_obra,
         "requerimiento_tdr": instrucciones_tdr}

#: Valor de un argumento opcional que no se dio.
_POR_DEFECTO = {"titulo": "todo el proyecto",
                "pedido": "ninguno nuevo (revisa los que hay)"}


def publicos() -> list[dict]:
    return [{"name": n, "title": t, "description": d,
             "arguments": [{"name": a, "description": x, "required": r}
                           for a, x, r in args]}
            for n, (t, d, args, _txt) in PROMPTS.items()]


def obtener(nombre, argumentos) -> dict:
    if nombre not in PROMPTS:
        raise ValueError(f"pedido desconocido: {nombre!r}")
    _t, desc, args, txt = PROMPTS[nombre]
    dados = argumentos if isinstance(argumentos, dict) else {}
    valores = {}
    for a, _x, req in args:
        v = str(dados.get(a) or '').strip()[:2000]
        if req and not v:
            raise ValueError(f"falta «{a}»")
        valores[a] = v or _POR_DEFECTO.get(
            a, "el IngeTrazo abierto (source=ingetrazo)")
    base = _BASE[nombre]() if nombre in _BASE else ""
    return {"description": desc, "messages": [{"role": "user", "content": {
        "type": "text", "text": txt.format(**valores) + base + (
            "" if nombre in ("revisar_presupuesto", "redactar_especificaciones",
                             "memoria_descriptiva", "cronograma_obra",
                             "requerimiento_tdr")
            else _REGLAS)}}]}
