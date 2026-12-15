# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Dónde se usa cada cosa del catálogo, y cómo dejar la base limpia (#70).

Un usuario que llega de otro programa carga los catálogos de ejemplo, borra
los proyectos de referencia y quiere quedarse solo con lo suyo. Se topaba con
tres paredes: un insumo «en uso» sin decir dónde, una unidad (`gbl`) que no
podía quitar porque él escribe P.A., y ninguna forma de barrer de una vez lo
que vino de ejemplo. Este módulo es la lógica de las tres salidas, sin Qt:

* ``usos_recurso`` / ``usos_unidad`` / ``usos_cu`` — la lista proyecto →
  partida (o CU de la biblioteca) de cada cosa.
* ``reemplazar_recurso`` / ``reemplazar_unidad`` — cambiar todas las
  referencias por otra en UNA transacción, en vez de solo negarse a borrar.
* ``resumen_base_limpia`` / ``aplicar_base_limpia`` — lo de ejemplo que no
  usa ningún proyecto, con copia de seguridad antes de borrar.

Igual que el gestor de unidades (`core.unidades`), los presupuestos cerrados
(revisión, aprobado, ejecutado) no se reescriben: ahí la referencia se queda
y se cuenta como «bloqueada».
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from core.database import _pu_desde_items, _recalcular_pu

# El insumo comodín de las sub-partidas (issue #23): no es del catálogo.
_SUBPARTIDA = 'SUBPARTIDA'


def _estados_bloqueados(nivel: str = 'presupuesto') -> tuple:
    from core.config import ESTADOS_BLOQUEADOS
    return tuple(ESTADOS_BLOQUEADOS[nivel])


def _editable(estado, nivel: str = 'presupuesto') -> bool:
    return (estado or 'elaboracion') not in _estados_bloqueados(nivel)


# ── ¿Dónde se usa? ───────────────────────────────────────────────────────────
def usos_recurso(conn, recurso_id: int) -> list[dict]:
    """Dónde aparece un insumo: ACU de proyectos, CU de la biblioteca y
    documentos de obra (estos guardan su propia copia: solo informan).

    Cada fila: ``{'donde': 'proyecto'|'biblioteca'|'documento', 'proyecto_id',
    'proyecto', 'editable', 'partida_id', 'item', 'descripcion', 'cu_id',
    'n'}`` — `n` es cuántas líneas lo llevan."""
    out = []
    for r in conn.execute(
            """SELECT p.proyecto_id, pr.nombre AS proyecto, pr.estado,
                      p.id AS partida_id, p.item, p.descripcion,
                      COALESCE(p.es_subanalisis, 0) AS sub, COUNT(*) AS n
               FROM acu_items ai
               JOIN partidas p ON p.id = ai.partida_id
               JOIN proyectos pr ON pr.id = p.proyecto_id
               WHERE ai.recurso_id = ?
               GROUP BY p.id
               ORDER BY pr.nombre, p.proyecto_id, p.item""", (recurso_id,)):
        out.append({'donde': 'proyecto', 'proyecto_id': r['proyecto_id'],
                    'proyecto': r['proyecto'], 'editable': _editable(r['estado']),
                    'partida_id': r['partida_id'], 'item': r['item'] or '',
                    'descripcion': r['descripcion'] or '', 'cu_id': None,
                    'subpartida': bool(r['sub']), 'n': r['n']})
    for r in conn.execute(
            """SELECT cu.id, cu.descripcion, cu.unidad, cu.grupo, COUNT(*) AS n
               FROM biblioteca_acu_items bi
               JOIN biblioteca_cu cu ON cu.id = bi.cu_id
               WHERE bi.recurso_id = ?
               GROUP BY cu.id ORDER BY cu.grupo, cu.descripcion""", (recurso_id,)):
        out.append({'donde': 'biblioteca', 'proyecto_id': None, 'proyecto': '',
                    'editable': True, 'partida_id': None, 'item': r['grupo'] or '',
                    'descripcion': r['descripcion'] or '', 'cu_id': r['id'],
                    'subpartida': False, 'n': r['n']})
    out += _usos_en_documentos(conn, recurso_id)
    return out


_DOCUMENTOS = (
    # (tabla, cómo llegar al proyecto, nombre del documento)
    ('almacen_ingreso', 'd.proyecto_id', 'almacen'),
    ('parte_diario_recurso',
     '(SELECT proyecto_id FROM parte_diario WHERE id = d.parte_id)', 'parte'),
    ('requerimiento_detalle',
     '(SELECT proyecto_id FROM requerimientos WHERE id = d.requerimiento_id)',
     'requerimiento'),
)


def _usos_en_documentos(conn, recurso_id: int) -> list[dict]:
    out = []
    for tabla, pid_sql, doc in _DOCUMENTOS:
        try:
            filas = conn.execute(
                f"""SELECT {pid_sql} AS pid, COUNT(*) AS n FROM {tabla} d
                    WHERE d.recurso_id = ? GROUP BY pid""", (recurso_id,)).fetchall()
        except sqlite3.OperationalError:
            continue                    # BD vieja sin Control de Obra
        for r in filas:
            nom = conn.execute("SELECT nombre FROM proyectos WHERE id=?",
                               (r['pid'],)).fetchone()
            out.append({'donde': 'documento', 'proyecto_id': r['pid'],
                        'proyecto': nom['nombre'] if nom else '', 'editable': False,
                        'partida_id': None, 'item': doc, 'descripcion': '',
                        'cu_id': None, 'subpartida': False, 'n': r['n']})
    return out


def en_uso_por_proyectos(conn, recurso_ids) -> dict:
    """{recurso_id: nº de líneas de ACU de proyecto} de los que están en uso."""
    ids = list(recurso_ids)
    if not ids:
        return {}
    ph = ','.join('?' * len(ids))
    return {r[0]: r[1] for r in conn.execute(
        f"SELECT recurso_id, COUNT(*) FROM acu_items WHERE recurso_id IN ({ph})"
        " GROUP BY recurso_id", ids)}


def usos_unidad(conn, unidad: str) -> list[dict]:
    """Dónde está escrita EXACTAMENTE esa unidad: insumos, CU de la
    biblioteca, partidas y gastos generales de los proyectos."""
    out = []
    for r in conn.execute(
            "SELECT id, codigo, descripcion FROM recursos WHERE unidad = ?"
            " AND COALESCE(codigo,'') <> ? ORDER BY codigo, descripcion",
            (unidad, _SUBPARTIDA)):
        out.append({'donde': 'insumo', 'proyecto_id': None, 'proyecto': '',
                    'editable': True, 'partida_id': None, 'item': r['codigo'] or '',
                    'descripcion': r['descripcion'] or '', 'cu_id': None,
                    'recurso_id': r['id'], 'subpartida': False, 'n': 1})
    for r in conn.execute(
            "SELECT id, grupo, descripcion FROM biblioteca_cu WHERE unidad = ?"
            " ORDER BY grupo, descripcion", (unidad,)):
        out.append({'donde': 'biblioteca', 'proyecto_id': None, 'proyecto': '',
                    'editable': True, 'partida_id': None, 'item': r['grupo'] or '',
                    'descripcion': r['descripcion'] or '', 'cu_id': r['id'],
                    'recurso_id': None, 'subpartida': False, 'n': 1})
    for r in conn.execute(
            """SELECT p.id, p.proyecto_id, pr.nombre, pr.estado, p.item, p.descripcion,
                      COALESCE(p.es_subanalisis, 0) AS sub  -- sub-partidas: incluidas
               FROM partidas p JOIN proyectos pr ON pr.id = p.proyecto_id
               WHERE p.unidad = ? ORDER BY pr.nombre, p.proyecto_id, p.item""",
            (unidad,)):
        out.append({'donde': 'proyecto', 'proyecto_id': r['proyecto_id'],
                    'proyecto': r['nombre'], 'editable': _editable(r['estado']),
                    'partida_id': r['id'], 'item': r['item'] or '',
                    'descripcion': r['descripcion'] or '', 'cu_id': None,
                    'recurso_id': None, 'subpartida': bool(r['sub']), 'n': 1})
    for r in conn.execute(
            """SELECT g.id, g.proyecto_id, pr.nombre, pr.estado, g.rubro, g.descripcion
               FROM gastos_generales g JOIN proyectos pr ON pr.id = g.proyecto_id
               WHERE g.unidad = ? ORDER BY pr.nombre, g.orden""", (unidad,)):
        out.append({'donde': 'pie', 'proyecto_id': r['proyecto_id'],
                    'proyecto': r['nombre'], 'editable': _editable(r['estado'], 'pie'),
                    'partida_id': None, 'item': r['rubro'] or '',
                    'descripcion': r['descripcion'] or '', 'cu_id': None,
                    'recurso_id': None, 'subpartida': False, 'n': 1})
    return out


def usos_cu(conn, cu_id: int) -> list[dict]:
    """Partidas de proyectos que salieron de este CU de la biblioteca.

    La partida no guarda de qué CU vino (se copia al insertarla), así que se
    reconoce por la misma descripción y la misma unidad, sin mirar mayúsculas
    ni tildes. Borrar el CU de la biblioteca no las toca: es solo para saber."""
    from utils.formatting import norm_busqueda
    from core.unidades import clave
    cu = conn.execute("SELECT descripcion, unidad FROM biblioteca_cu WHERE id=?",
                      (cu_id,)).fetchone()
    if not cu:
        return []
    desc = norm_busqueda(cu['descripcion'] or '').strip()
    und = clave(cu['unidad'])
    if not desc:
        return []
    conn.create_function("_norm", 1, norm_busqueda, deterministic=True)
    out = []
    for r in conn.execute(
            """SELECT p.id, p.proyecto_id, pr.nombre, pr.estado, p.item, p.descripcion,
                      p.unidad, COALESCE(p.es_subanalisis, 0) AS sub  -- sub-partidas: incluidas
               FROM partidas p JOIN proyectos pr ON pr.id = p.proyecto_id
               WHERE p.es_titulo = 0 AND TRIM(_norm(p.descripcion)) = ?
               ORDER BY pr.nombre, p.proyecto_id, p.item""", (desc,)):
        if clave(r['unidad']) != und:
            continue
        out.append({'donde': 'proyecto', 'proyecto_id': r['proyecto_id'],
                    'proyecto': r['nombre'], 'editable': _editable(r['estado']),
                    'partida_id': r['id'], 'item': r['item'] or '',
                    'descripcion': r['descripcion'] or '', 'cu_id': None,
                    'subpartida': bool(r['sub']), 'n': 1})
    return out


# ── Reemplazar por… ──────────────────────────────────────────────────────────
def _filtro_editables(alias_partida: str = 'p') -> str:
    est = ','.join(f"'{e}'" for e in _estados_bloqueados())
    return (f" AND {alias_partida}.proyecto_id IN (SELECT id FROM proyectos"
            f" WHERE COALESCE(estado,'elaboracion') NOT IN ({est}))")


def _recalcular_cu_biblioteca(conn, cu_ids) -> None:
    for cu_id in cu_ids:
        items = [dict(x) for x in conn.execute(
            """SELECT bi.id, bi.cantidad, bi.desperdicio, COALESCE(bi.precio, r.precio, 0) AS precio,
                      r.unidad, r.tipo
               FROM biblioteca_acu_items bi JOIN recursos r ON r.id = bi.recurso_id
               WHERE bi.cu_id = ?""", (cu_id,))]
        conn.execute("UPDATE biblioteca_cu SET costo_unitario=? WHERE id=?",
                     (_pu_desde_items(items) if items else 0, cu_id))


def _mover_lineas(conn, tabla: str, dueño: str, viejo: int, nuevo: int,
                  filtro: str = '') -> tuple[set, int]:
    """Pasa las líneas de `viejo` a `nuevo` en una tabla de ACU. Si el mismo
    ACU ya tenía `nuevo`, junta las dos líneas en una (suma cuadrilla y
    cantidad; el precio propio de la línea que ya estaba se conserva) para no
    dejar el insumo repetido. Devuelve (dueños tocados, líneas)."""
    from core.database import admite_desperdicio, factor_desperdicio
    filas = conn.execute(
        f"SELECT t.id, t.{dueño} AS dueño, t.cuadrilla, t.cantidad, t.desperdicio"
        f" FROM {tabla} t"
        + (" JOIN partidas p ON p.id = t.partida_id" if filtro else '')
        + f" WHERE t.recurso_id = ?{filtro}", (viejo,)).fetchall()
    rn = conn.execute("SELECT tipo, unidad FROM recursos WHERE id=?", (nuevo,)).fetchone()
    admite = bool(rn) and admite_desperdicio(rn['tipo'], rn['unidad'])
    tocados, n = set(), 0
    for f in filas:
        ya = conn.execute(
            f"SELECT id, desperdicio FROM {tabla} WHERE {dueño}=? AND recurso_id=?"
            f" ORDER BY id LIMIT 1", (f['dueño'], nuevo)).fetchone()
        if ya:
            # La cantidad que se suma va a la cuenta del desperdicio de la
            # línea que queda (issue #59): la cantidad efectiva no cambia.
            cant = ((f['cantidad'] or 0) * factor_desperdicio(f['desperdicio'])
                    / factor_desperdicio(ya['desperdicio']))
            conn.execute(
                f"UPDATE {tabla} SET cuadrilla = COALESCE(cuadrilla,0) + ?,"
                f" cantidad = COALESCE(cantidad,0) + ? WHERE id=?",
                (f['cuadrilla'] or 0, cant, ya['id']))
            conn.execute(f"DELETE FROM {tabla} WHERE id=?", (f['id'],))
        elif admite:
            conn.execute(f"UPDATE {tabla} SET recurso_id=? WHERE id=?", (nuevo, f['id']))
        else:
            conn.execute(f"UPDATE {tabla} SET recurso_id=?, desperdicio=0 WHERE id=?",
                         (nuevo, f['id']))
        tocados.add(f['dueño'])
        n += 1
    return tocados, n


def reemplazar_recurso(conn, viejo: int, nuevo: int, *, borrar: bool = True) -> dict:
    """Cambia el insumo `viejo` por `nuevo` en todos los ACU de proyectos
    editables y en todos los CU de la biblioteca, en UNA transacción. Recalcula
    el PU de cada partida tocada (y el de quien la use como sub-partida) y el
    costo de cada CU. Si después ya nadie usa `viejo` y `borrar`, lo elimina.

    Devuelve ``{'lineas', 'partidas', 'cu', 'bloqueadas', 'borrado'}``:
    `bloqueadas` son las líneas de presupuestos cerrados, que no se tocan."""
    if viejo == nuevo:
        raise ValueError('Es el mismo insumo')
    r_v = conn.execute("SELECT codigo FROM recursos WHERE id=?", (viejo,)).fetchone()
    r_n = conn.execute("SELECT codigo FROM recursos WHERE id=?", (nuevo,)).fetchone()
    if not r_v or not r_n:
        raise ValueError('El insumo no existe')
    if _SUBPARTIDA in ((r_v['codigo'] or ''), (r_n['codigo'] or '')):
        raise ValueError('Las sub-partidas no se reemplazan desde el catálogo')
    with conn:
        partidas, n_p = _mover_lineas(conn, 'acu_items', 'partida_id', viejo, nuevo,
                                      _filtro_editables('p'))
        cus, n_c = _mover_lineas(conn, 'biblioteca_acu_items', 'cu_id', viejo, nuevo)
        for pid in partidas:
            _recalcular_pu(conn, pid)
        _recalcular_cu_biblioteca(conn, cus)
        bloqueadas = conn.execute(
            "SELECT COUNT(*) FROM acu_items WHERE recurso_id=?", (viejo,)).fetchone()[0]
        borrado = False
        if borrar and not bloqueadas:
            conn.execute("DELETE FROM recursos WHERE id=?", (viejo,))
            borrado = True
    return {'lineas': n_p + n_c, 'partidas': len(partidas), 'cu': len(cus),
            'bloqueadas': bloqueadas, 'borrado': borrado}


def cambia_reglas(a: str, b: str) -> bool:
    """¿La app calcula distinto con una unidad que con la otra? (hh contra
    und, glb contra m²…). Cambiar una por otra así mueve cantidades y PU."""
    from core.unidades import _firma
    pct = ('%' in (a or '')) != ('%' in (b or ''))
    return pct or _firma(a) != _firma(b)


def reemplazar_unidad(conn, vieja: str, nueva: str, *, forzar: bool = False) -> dict:
    """Cambia la unidad `vieja` por `nueva` donde esté escrita EXACTAMENTE así
    (insumos, CU, partidas y gastos generales de proyectos editables), en UNA
    transacción. A diferencia de `unidades.unir`, acepta unidades distintas
    (gbl → P.A.); si la app las trata distinto (`cambia_reglas`) exige
    `forzar`, porque cambian cuadrillas, partidas globales o redondeos.

    Devuelve ``{'filas', 'bloqueadas'}``."""
    from core import unidades
    nueva = (nueva or '').strip()
    if not nueva or vieja == nueva:
        raise ValueError('Falta la unidad nueva')
    if cambia_reglas(vieja, nueva) and not forzar:
        raise ValueError(f'«{vieja}» y «{nueva}» no se calculan igual')
    n = 0
    with conn:
        for tabla in unidades._TABLAS:
            n += conn.execute(
                f"UPDATE {tabla} SET unidad=? WHERE unidad=?{unidades._filtro(tabla)}",
                (nueva, vieja)).rowcount
    bloqueadas = 0
    for tabla in ('partidas', 'gastos_generales'):
        bloqueadas += conn.execute(
            f"SELECT COUNT(*) FROM {tabla} WHERE unidad=?", (vieja,)).fetchone()[0]
    if n:
        unidades._olvidar_indices()
    # Si ya no queda nadie con la vieja, que tampoco la ofrezca la lista.
    if not bloqueadas:
        ocultar_unidad(conn, vieja)
    return {'filas': n, 'bloqueadas': bloqueadas}


# ── Unidades quitadas de la lista ────────────────────────────────────────────
_CLAVE_OCULTAS = 'unidades_ocultas'


def unidades_ocultas(conn) -> set:
    """Unidades que el usuario quitó de la lista desplegable (configuración)."""
    try:
        r = conn.execute("SELECT valor FROM configuracion WHERE clave=?",
                         (_CLAVE_OCULTAS,)).fetchone()
        return set(json.loads(r[0])) if r and r[0] else set()
    except (sqlite3.Error, ValueError, TypeError):
        return set()


def _guardar_ocultas(conn, ocultas: set) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO configuracion(clave, valor) VALUES (?,?)",
                     (_CLAVE_OCULTAS, json.dumps(sorted(ocultas), ensure_ascii=False)))


def ocultar_unidad(conn, unidad: str) -> None:
    """Quita la unidad de la lista. Si algo la usa, la lista la seguirá
    mostrando igual (una unidad en uso nunca desaparece)."""
    from core.unidades import clave
    oc = unidades_ocultas(conn)
    oc.add(clave(unidad))
    _guardar_ocultas(conn, oc)


def mostrar_unidad(conn, unidad: str) -> None:
    from core.unidades import clave
    oc = unidades_ocultas(conn)
    oc.discard(clave(unidad))
    _guardar_ocultas(conn, oc)


# ── Empezar con base limpia ──────────────────────────────────────────────────
def _ruta_seed() -> Path:
    from core.config import BASE_DIR
    return Path(BASE_DIR) / 'presupuestos_seed.db'


def _firmas_seed(seed: Path) -> tuple[set, set]:
    """Cómo se reconoce lo que vino de ejemplo: el mismo insumo (código,
    descripción, tipo, unidad) o el mismo CU (descripción, unidad, grupo) que
    trae la base de fábrica. Un precio cambiado no lo hace propio."""
    if not seed.exists():
        return set(), set()
    s = sqlite3.connect(f'file:{seed}?mode=ro', uri=True)
    try:
        rec = {tuple((x or '') for x in r) for r in s.execute(
            "SELECT codigo, descripcion, tipo, unidad FROM recursos")}
        cu = {tuple((x or '') for x in r) for r in s.execute(
            "SELECT descripcion, unidad, grupo FROM biblioteca_cu")}
    finally:
        s.close()
    return rec, cu


def resumen_base_limpia(conn, *, seed: Path | None = None, solo_ejemplo: bool = True,
                        incluir_cu: bool = True, ocultar_unidades: bool = False) -> dict:
    """Qué borraría «Empezar con base limpia», sin borrar nada.

    * CU de la biblioteca: los de ejemplo (todos, si `solo_ejemplo` es False).
      Una partida nunca depende del CU del que salió, así que todos se pueden.
    * Insumos: los de ejemplo que ningún proyecto usa, ni un documento de
      obra, ni un CU que se quede.
    * Unidades (si `ocultar_unidades`): las de la lista que nada usará.

    Devuelve ``{'cu': [ids], 'recursos': [ids], 'unidades': [str],
    'recursos_en_uso': n, 'cu_quedan': n, 'recursos_quedan': n}``."""
    from core import unidades as U
    f_rec, f_cu = _firmas_seed(seed or _ruta_seed())
    cus = []
    if incluir_cu:
        for r in conn.execute("SELECT id, descripcion, unidad, grupo FROM biblioteca_cu"):
            if not solo_ejemplo or (r['descripcion'] or '', r['unidad'] or '',
                                    r['grupo'] or '') in f_cu:
                cus.append(r['id'])
    borra_cu = set(cus)
    # (Ojo: `NOT IN (NULL)` no es verdad nunca; sin CU que borrar, todos quedan.)
    en_cu_que_queda = {r[0] for r in conn.execute(
        "SELECT DISTINCT recurso_id FROM biblioteca_acu_items"
        + (f" WHERE cu_id NOT IN ({','.join(map(str, borra_cu))})" if borra_cu else ''))}
    en_proyecto = {r[0] for r in conn.execute("SELECT DISTINCT recurso_id FROM acu_items")}
    en_docs = set()
    for tabla, _pid, _doc in _DOCUMENTOS:
        try:
            en_docs |= {r[0] for r in conn.execute(
                f"SELECT DISTINCT recurso_id FROM {tabla} WHERE recurso_id IS NOT NULL")}
        except sqlite3.OperationalError:
            pass
    recursos, en_uso = [], 0
    for r in conn.execute("SELECT id, codigo, descripcion, tipo, unidad FROM recursos"
                          " WHERE COALESCE(codigo,'') <> ?", (_SUBPARTIDA,)):
        if solo_ejemplo and (r['codigo'] or '', r['descripcion'] or '', r['tipo'] or '',
                             r['unidad'] or '') not in f_rec:
            continue
        if r['id'] in en_proyecto or r['id'] in en_docs:
            en_uso += 1
            continue
        if r['id'] in en_cu_que_queda:
            continue
        recursos.append(r['id'])
    unidades_fuera = []
    if ocultar_unidades:
        borra_r = set(recursos)
        quedan = set()
        for tabla, cond, ids in (('recursos', 'id', borra_r), ('biblioteca_cu', 'id', borra_cu)):
            for r in conn.execute(f"SELECT {cond}, unidad FROM {tabla}"):
                if r[0] not in ids:
                    quedan.add(U.clave(r[1]))
        for tabla in ('partidas', 'gastos_generales'):
            quedan |= {U.clave(r[0]) for r in conn.execute(f"SELECT DISTINCT unidad FROM {tabla}")}
        ocultas = unidades_ocultas(conn)
        unidades_fuera = [u for u in U.lista(conn)
                          if U.clave(u) not in quedan and U.clave(u) not in ocultas]
    n_cu = conn.execute("SELECT COUNT(*) FROM biblioteca_cu").fetchone()[0]
    n_rec = conn.execute("SELECT COUNT(*) FROM recursos WHERE COALESCE(codigo,'') <> ?",
                         (_SUBPARTIDA,)).fetchone()[0]
    return {'cu': cus, 'recursos': recursos, 'unidades': unidades_fuera,
            'recursos_en_uso': en_uso, 'cu_quedan': n_cu - len(cus),
            'recursos_quedan': n_rec - len(recursos)}


def aplicar_base_limpia(conn, resumen: dict, *, respaldo: bool = True) -> dict:
    """Borra lo que dice `resumen` (de `resumen_base_limpia`) en UNA
    transacción, después de una copia de seguridad de la BD. Sin copia no
    borra nada (lanza `RuntimeError`).

    Devuelve ``{'cu', 'recursos', 'unidades', 'respaldo': Path|None}``."""
    ruta = None
    if respaldo:
        from core.backup import crear_backup
        ruta = crear_backup('antes-base-limpia')
        if ruta is None:
            raise RuntimeError('No se pudo crear la copia de seguridad')
    cus, recs = list(resumen.get('cu') or []), list(resumen.get('recursos') or [])
    with conn:
        for i in range(0, len(cus), 500):
            lote = cus[i:i + 500]
            ph = ','.join('?' * len(lote))
            # Sin esperar al CASCADE: no toda conexión tiene foreign_keys=ON.
            conn.execute(f"DELETE FROM biblioteca_acu_items WHERE cu_id IN ({ph})", lote)
            conn.execute(f"DELETE FROM biblioteca_cu WHERE id IN ({ph})", lote)
        borrados = 0
        for i in range(0, len(recs), 500):
            lote = recs[i:i + 500]
            ph = ','.join('?' * len(lote))
            # Lo que se haya puesto a usar entre el resumen y el clic se queda.
            borrados += conn.execute(
                f"DELETE FROM recursos WHERE id IN ({ph})"
                " AND id NOT IN (SELECT recurso_id FROM acu_items)"
                " AND id NOT IN (SELECT recurso_id FROM biblioteca_acu_items)", lote).rowcount
    if resumen.get('unidades'):
        from core.unidades import clave
        oc = unidades_ocultas(conn) | {clave(u) for u in resumen['unidades']}
        _guardar_ocultas(conn, oc)
    if cus or borrados:
        from core import unidades
        unidades._olvidar_indices()
    return {'cu': len(cus), 'recursos': borrados,
            'unidades': len(resumen.get('unidades') or []), 'respaldo': ruta}
