# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""ACU vinculado (issue #45): varias partidas que comparten el mismo análisis.

Es la «partida compartida» de S10 en su versión barata: cada partida sigue
teniendo SUS filas en `acu_items` (los reportes, el MCP, Insumos y todo lo
que lee un ACU no cambian), y las del grupo se mantienen iguales.

Modelo: `partidas.acu_vinculo` (entero). Mismo valor DENTRO DEL MISMO
PROYECTO = mismo grupo; NULL = suelta. La clave es por proyecto (todas las
consultas filtran por `proyecto_id`), así que duplicar un proyecto conserva
sus grupos y pegar partidas en otro no los arrastra: el portapapeles copia
las columnas por nombre y esta no está entre ellas.

Qué comparten: los insumos (todas las columnas de `acu_items` menos `id` y
`partida_id`: recurso, cuadrilla, cantidad, precio, orden, sub-partida…) y
el rendimiento — y por tanto el PU. Qué NO: ítem, descripción, unidad,
metrado, especificaciones. La unidad debería coincidir; `vincular` avisa si
no, pero no lo impide.

Dónde se propaga: en `database._recalcular_pu`, que es el paso común de
TODA edición del ACU (UI, MCP, biblioteca, Tuxia, cuadrillas, sub-partidas).
Hay ~200 sitios que guardan; ninguno tiene que saber que esto existe. La
partida que se recalcula manda: sus insumos y su rendimiento se copian a las
demás del grupo, emparejando por (recurso, sub-partida) para conservar los
ids de las filas que ya estaban. Si ya son iguales, no se escribe nada (el
botón Recalcular pasa por todas las partidas).

Deshacer: el historial vuelca el proyecto entero tras cada guardado, así
que la propagación cae en el mismo paso que la edición — un Ctrl+Z revierte
el grupo completo.
"""
from __future__ import annotations

import sqlite3

COLUMNA = 'acu_vinculo'


def _cols_items(conn) -> list[str]:
    return [r[1] for r in conn.execute("PRAGMA table_info(acu_items)")
            if r[1] not in ('id', 'partida_id')]


def _clave(fila, cols) -> tuple:
    return (fila[cols.index('recurso_id')],
            fila[cols.index('sub_partida_id')] if 'sub_partida_id' in cols else None)


def grupo_de(conn, partida_id: int) -> tuple[int, int] | None:
    """(proyecto_id, clave) del grupo de la partida, o None si va suelta."""
    try:
        r = conn.execute(
            "SELECT proyecto_id, acu_vinculo FROM partidas WHERE id=?",
            (partida_id,)).fetchone()
    except sqlite3.OperationalError:          # BD sin migrar (copia ajena)
        return None
    if r is None or r[1] is None:
        return None
    return r[0], r[1]


def companeras(conn, partida_id: int) -> list[dict]:
    """Las OTRAS partidas del grupo (id, item, descripcion, unidad), en orden
    de ítem. Vacío si la partida va suelta o quedó sola en su grupo."""
    g = grupo_de(conn, partida_id)
    if g is None:
        return []
    return [dict(r) for r in conn.execute(
        "SELECT id, item, descripcion, unidad, sub_presupuesto_id FROM partidas_ppto"
        " WHERE proyecto_id=? AND acu_vinculo=? AND id<>? AND es_titulo=0"
        " ORDER BY COALESCE(sub_presupuesto_id,0), item",
        (g[0], g[1], partida_id))]


def sincronizar(conn, origen_id: int, pu: float | None = None) -> list[int]:
    """Copia el ACU de `origen_id` (insumos + rendimiento + PU) a las demás
    partidas de su grupo. Devuelve los ids que cambió. No hace commit.

    La llama `_recalcular_pu`; no hace falta llamarla a mano."""
    otras = [c['id'] for c in companeras(conn, origen_id)]
    if not otras:
        return []
    cols = _cols_items(conn)
    sel = ', '.join(cols)
    fuente = conn.execute(
        f"SELECT {sel} FROM acu_items WHERE partida_id=? ORDER BY id",
        (origen_id,)).fetchall()
    fuente = [tuple(f) for f in fuente]
    o = conn.execute("SELECT rendimiento, precio_unitario FROM partidas WHERE id=?",
                     (origen_id,)).fetchone()
    rend = o[0]
    if pu is None:
        pu = o[1]
    asignar = ', '.join(f"{c}=?" for c in cols)
    cambiadas = []
    for pid in otras:
        destino: dict[tuple, list] = {}
        for f in conn.execute(
                f"SELECT id, {sel} FROM acu_items WHERE partida_id=? ORDER BY id",
                (pid,)).fetchall():
            fila = tuple(f)[1:]
            destino.setdefault(_clave(fila, cols), []).append((f[0], fila))
        n = 0
        for fila in fuente:
            libres = destino.get(_clave(fila, cols))
            if libres:
                ai_id, actual = libres.pop(0)
                if actual != fila:
                    conn.execute(f"UPDATE acu_items SET {asignar} WHERE id=?",
                                 (*fila, ai_id))
                    n += 1
            else:
                conn.execute(
                    f"INSERT INTO acu_items (partida_id, {sel})"
                    f" VALUES (?, {', '.join('?' * len(cols))})", (pid, *fila))
                n += 1
        sobran = [ai_id for filas in destino.values() for ai_id, _ in filas]
        for ai_id in sobran:
            conn.execute("DELETE FROM acu_items WHERE id=?", (ai_id,))
        n += len(sobran)
        n += conn.execute(
            "UPDATE partidas SET rendimiento=?, precio_unitario=? WHERE id=?"
            " AND (rendimiento IS NOT ? OR precio_unitario IS NOT ?)",
            (rend, pu, pid, rend, pu)).rowcount
        if n:
            cambiadas.append(pid)
    return cambiadas


def _nueva_clave(conn, proyecto_id: int) -> int:
    # sub-partidas: incluidas (la clave no se repite en todo el proyecto).
    return conn.execute(
        "SELECT COALESCE(MAX(acu_vinculo), 0) + 1 FROM partidas WHERE proyecto_id=?",
        (proyecto_id,)).fetchone()[0]


def _limpiar_solitarias(conn, proyecto_id: int) -> None:
    """Un grupo de una sola partida no es un grupo."""
    conn.execute(
        "UPDATE partidas SET acu_vinculo=NULL WHERE proyecto_id=?"
        " AND acu_vinculo IS NOT NULL AND acu_vinculo IN ("
        "   SELECT acu_vinculo FROM partidas_ppto WHERE proyecto_id=?"
        "   AND acu_vinculo IS NOT NULL AND es_titulo=0"
        "   GROUP BY acu_vinculo HAVING COUNT(*) < 2)",
        (proyecto_id, proyecto_id))


def vincular(conn, partida_ids, maestra_id: int) -> dict:
    """Une `partida_ids` al grupo de `maestra_id` (lo crea si va suelta) y
    les copia su ACU. Las que estaban en otro grupo salen de él.

    Se saltan títulos, sub-partidas y partidas de otro proyecto. Devuelve
    {'vinculadas': [ids sin la maestra], 'unidad_distinta': [ids],
    'omitidas': n}. No hace commit."""
    from core.database import _recalcular_pu
    m = conn.execute(
        "SELECT proyecto_id, unidad, es_titulo, COALESCE(es_subanalisis,0) AS sub,"
        " acu_vinculo FROM partidas WHERE id=?", (maestra_id,)).fetchone()
    if m is None or m['es_titulo'] or m['sub']:
        raise ValueError("la partida que manda debe ser una partida del presupuesto")
    proy = m['proyecto_id']
    clave = m['acu_vinculo']
    if clave is None:
        clave = _nueva_clave(conn, proy)
    und = (m['unidad'] or '').strip().lower()
    vinculadas, distintas, omitidas = [], [], 0
    for pid in dict.fromkeys(partida_ids or ()):
        if pid == maestra_id:
            continue
        p = conn.execute(
            "SELECT proyecto_id, unidad, es_titulo, COALESCE(es_subanalisis,0) AS sub"
            " FROM partidas WHERE id=?", (pid,)).fetchone()
        if p is None or p['es_titulo'] or p['sub'] or p['proyecto_id'] != proy:
            omitidas += 1
            continue
        conn.execute("UPDATE partidas SET acu_vinculo=? WHERE id=?", (clave, pid))
        vinculadas.append(pid)
        if (p['unidad'] or '').strip().lower() != und:
            distintas.append(pid)
    if vinculadas:
        conn.execute("UPDATE partidas SET acu_vinculo=? WHERE id=?",
                     (clave, maestra_id))
        _recalcular_pu(conn, maestra_id)       # propaga al grupo
    _limpiar_solitarias(conn, proy)
    return {'vinculadas': vinculadas, 'unidad_distinta': distintas,
            'omitidas': omitidas}


def desvincular(conn, partida_ids) -> int:
    """Saca las partidas de su grupo; conservan el ACU que tenían y desde
    ahora se editan solas. Devuelve cuántas salieron. No hace commit."""
    n, proyectos = 0, set()
    for pid in dict.fromkeys(partida_ids or ()):
        g = grupo_de(conn, pid)
        if g is None:
            continue
        conn.execute("UPDATE partidas SET acu_vinculo=NULL WHERE id=?", (pid,))
        proyectos.add(g[0])
        n += 1
    for proy in proyectos:
        _limpiar_solitarias(conn, proy)
    return n
