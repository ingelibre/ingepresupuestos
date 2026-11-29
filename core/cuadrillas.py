# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Categorías de mano de obra con FSR y cuadrillas (issue #76).

Cadena: parámetros del proyecto → FSR y salario real de cada categoría →
costo de cada cuadrilla → ACU que las usan (y, por la cascada de
`_recalcular_pu`, las partidas que usan esos básicos).

Modelo, por proyecto (como las sub-partidas):
- `fsr_parametros`: los `core.fsr.ParametrosFSR` del proyecto, en JSON.
- `mo_categorias`: salario nominal diario y, si el usuario lo trae hecho,
  un FSR manual con su procedencia.
- `cuadrillas` y `cuadrilla_miembros`: categorías con su cantidad.

Cada categoría y cada cuadrilla ES un recurso de mano de obra (tipo MO,
unidad «jor») cuyo precio deriva del cálculo. No es una sub-partida: la
cuadrilla suele ir DENTRO de un básico (concreto hecho en obra) y las
sub-partidas tienen un solo nivel; y como recurso MO entra en la base de la
herramienta menor (%MO), que es lo que pide la metodología. Al ser «jor»,
la cantidad se deriva igual que cualquier MO por día: cuadrilla / rendimiento
(consumo = 1/R jornadas por unidad).

El precio es derivado: si alguien lo edita a mano en el ACU, el próximo
recálculo lo vuelve a poner.
"""
from __future__ import annotations

import json
import sqlite3

from core import fsr as F
from utils.i18n import tr

TABLAS_SQL = """
CREATE TABLE IF NOT EXISTS fsr_parametros (
    proyecto_id INTEGER PRIMARY KEY REFERENCES proyectos(id) ON DELETE CASCADE,
    datos TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS mo_categorias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
    recurso_id INTEGER,
    descripcion TEXT NOT NULL,
    salario_nominal REAL NOT NULL DEFAULT 0,
    fsr_manual REAL,
    procedencia TEXT DEFAULT '',
    fsr REAL,
    salario_real REAL,
    error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS cuadrillas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
    recurso_id INTEGER,
    descripcion TEXT NOT NULL,
    costo REAL
);
CREATE TABLE IF NOT EXISTS cuadrilla_miembros (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cuadrilla_id INTEGER NOT NULL REFERENCES cuadrillas(id) ON DELETE CASCADE,
    categoria_id INTEGER NOT NULL REFERENCES mo_categorias(id),
    cantidad REAL NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_mo_categorias_proy ON mo_categorias(proyecto_id);
CREATE INDEX IF NOT EXISTS idx_cuadrillas_proy ON cuadrillas(proyecto_id);
CREATE INDEX IF NOT EXISTS idx_cuadrilla_miembros ON cuadrilla_miembros(cuadrilla_id);
"""

UNIDAD = 'jor'
INDICE_MO = '47'


# ── Parámetros ───────────────────────────────────────────────────────────────

def parametros(conn, proyecto_id) -> F.ParametrosFSR:
    r = conn.execute("SELECT datos FROM fsr_parametros WHERE proyecto_id=?",
                     (proyecto_id,)).fetchone()
    try:
        datos = json.loads(r[0]) if r else {}
    except (TypeError, ValueError):
        datos = {}
    return F.ParametrosFSR.de_dict(datos)


def guardar_parametros(conn, proyecto_id, p: F.ParametrosFSR) -> list[int]:
    """Graba y recalcula. Devuelve las partidas cuyo PU se recalculó."""
    F.validar(p)
    conn.execute("INSERT OR REPLACE INTO fsr_parametros (proyecto_id, datos)"
                 " VALUES (?,?)", (proyecto_id, json.dumps(p.a_dict())))
    return recalcular(conn, proyecto_id)


# ── Recursos derivados ───────────────────────────────────────────────────────

def _recurso(conn, recurso_id, descripcion, precio) -> int:
    """El recurso MO/jor de una categoría o cuadrilla; lo crea si falta
    (p. ej. lo borraron del catálogo)."""
    if recurso_id and conn.execute("SELECT 1 FROM recursos WHERE id=?",
                                   (recurso_id,)).fetchone():
        conn.execute("UPDATE recursos SET descripcion=?, precio=? WHERE id=?",
                     (descripcion, precio or 0, recurso_id))
        return recurso_id
    from core.database import _siguiente_codigo_inei
    return conn.execute(
        "INSERT INTO recursos (codigo, descripcion, tipo, unidad, precio, indice_inei)"
        " VALUES (?,?,'MO',?,?,?)",
        (_siguiente_codigo_inei(conn, INDICE_MO), descripcion, UNIDAD,
         precio or 0, INDICE_MO)).lastrowid


def _llevar_precio(conn, proyecto_id, recurso_id, precio) -> set[int]:
    from core.database import unificar_precio_recurso
    if not conn.execute(
            "SELECT 1 FROM acu_items ai JOIN partidas p ON p.id=ai.partida_id"
            " WHERE ai.recurso_id=? AND p.proyecto_id=? LIMIT 1",
            (recurso_id, proyecto_id)).fetchone():
        return set()
    return set(unificar_precio_recurso(conn, proyecto_id, recurso_id, precio))


def recalcular(conn, proyecto_id) -> list[int]:
    """Salario real de cada categoría, costo de cada cuadrilla y los ACU que
    los usan. Sin commit. Una categoría que no se puede calcular guarda el
    motivo en `error` y su precio no se toca (no se pone a cero)."""
    p = parametros(conn, proyecto_id)
    afectadas: set[int] = set()
    sr_de: dict[int, float | None] = {}
    for c in conn.execute("SELECT * FROM mo_categorias WHERE proyecto_id=?",
                          (proyecto_id,)).fetchall():
        try:
            fsr, sr = F.salario_real(c['salario_nominal'], p, c['fsr_manual'])
            error = ''
        except ValueError as e:
            fsr, sr, error = None, None, str(e)
        sr_de[c['id']] = sr
        rid = _recurso(conn, c['recurso_id'], c['descripcion'],
                       sr if sr is not None else c['salario_real'])
        conn.execute("UPDATE mo_categorias SET recurso_id=?, fsr=?, salario_real=?,"
                     " error=? WHERE id=?",
                     (rid, fsr, sr if sr is not None else c['salario_real'], error,
                      c['id']))
        if sr is not None:
            afectadas |= _llevar_precio(conn, proyecto_id, rid, sr)
    for q in conn.execute("SELECT * FROM cuadrillas WHERE proyecto_id=?",
                          (proyecto_id,)).fetchall():
        miembros = conn.execute("SELECT categoria_id, cantidad FROM cuadrilla_miembros"
                                " WHERE cuadrilla_id=?", (q['id'],)).fetchall()
        if any(sr_de.get(m['categoria_id']) is None for m in miembros):
            costo = None     # alguna categoría sin salario real: no inventar
        else:
            costo = F.costo_cuadrilla(
                [(m['cantidad'], sr_de[m['categoria_id']]) for m in miembros])
        rid = _recurso(conn, q['recurso_id'], q['descripcion'],
                       costo if costo is not None else q['costo'])
        conn.execute("UPDATE cuadrillas SET recurso_id=?, costo=COALESCE(?, costo)"
                     " WHERE id=?", (rid, costo, q['id']))
        if costo is not None:
            afectadas |= _llevar_precio(conn, proyecto_id, rid, costo)
    return sorted(afectadas)


# ── Categorías ───────────────────────────────────────────────────────────────

def _desc_libre(conn, proyecto_id, descripcion, excluir=None):
    """La descripción no debe repetirse entre categorías y cuadrillas del
    proyecto: en el ACU se ven igual (son recursos MO en jornadas)."""
    d = (descripcion or '').strip()
    if not d:
        raise ValueError(tr("Escriba una descripción."))
    for tabla in ('mo_categorias', 'cuadrillas'):
        for r in conn.execute(
                f"SELECT id FROM {tabla} WHERE proyecto_id=?"
                " AND UPPER(TRIM(descripcion))=?", (proyecto_id, d.upper())):
            if excluir != (tabla, r[0]):
                raise ValueError(tr("Ya hay una categoría o cuadrilla con esa "
                                    "descripción en el proyecto."))
    return d


def _validar_categoria(salario_nominal, fsr_manual):
    if (salario_nominal or 0) < 0:
        raise ValueError(tr("El salario nominal no puede ser negativo."))
    if fsr_manual is not None and fsr_manual <= 0:
        raise ValueError(tr("El FSR manual debe ser mayor que cero."))


def listar_categorias(conn, proyecto_id) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM cuadrilla_miembros m"
        "              WHERE m.categoria_id=c.id) AS n_cuadrillas"
        "  FROM mo_categorias c WHERE c.proyecto_id=? ORDER BY c.descripcion, c.id",
        (proyecto_id,))]


def crear_categoria(conn, proyecto_id, descripcion, salario_nominal,
                    fsr_manual=None, procedencia='') -> int:
    d = _desc_libre(conn, proyecto_id, descripcion)
    _validar_categoria(salario_nominal, fsr_manual)
    cid = conn.execute(
        "INSERT INTO mo_categorias (proyecto_id, descripcion, salario_nominal,"
        " fsr_manual, procedencia) VALUES (?,?,?,?,?)",
        (proyecto_id, d, salario_nominal or 0, fsr_manual, procedencia or '')).lastrowid
    recalcular(conn, proyecto_id)
    return cid


def editar_categoria(conn, cat_id, descripcion, salario_nominal,
                     fsr_manual=None, procedencia='') -> list[int]:
    c = conn.execute("SELECT * FROM mo_categorias WHERE id=?", (cat_id,)).fetchone()
    if not c:
        raise ValueError(tr("La categoría ya no existe."))
    d = _desc_libre(conn, c['proyecto_id'], descripcion, excluir=('mo_categorias', cat_id))
    _validar_categoria(salario_nominal, fsr_manual)
    conn.execute("UPDATE mo_categorias SET descripcion=?, salario_nominal=?,"
                 " fsr_manual=?, procedencia=? WHERE id=?",
                 (d, salario_nominal or 0, fsr_manual, procedencia or '', cat_id))
    return recalcular(conn, c['proyecto_id'])


def _usos_recurso(conn, recurso_id) -> int:
    return conn.execute("SELECT COUNT(DISTINCT partida_id) FROM acu_items"
                        " WHERE recurso_id=?", (recurso_id,)).fetchone()[0]


def _borrar_recurso(conn, recurso_id):
    """El recurso derivado se va con su ficha; si otra tabla lo referencia
    (biblioteca, requerimientos…), se queda en el catálogo."""
    if not recurso_id:
        return
    conn.execute("SAVEPOINT borrar_recurso")
    try:
        conn.execute("DELETE FROM recursos WHERE id=?", (recurso_id,))
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK TO borrar_recurso")
    conn.execute("RELEASE borrar_recurso")


def eliminar_categoria(conn, cat_id):
    c = conn.execute("SELECT * FROM mo_categorias WHERE id=?", (cat_id,)).fetchone()
    if not c:
        return
    n = conn.execute("SELECT COUNT(*) FROM cuadrilla_miembros WHERE categoria_id=?",
                     (cat_id,)).fetchone()[0]
    if n:
        raise ValueError(tr("La categoría está en {n} cuadrillas: quítela de ellas "
                            "primero.").format(n=n))
    if c['recurso_id'] and _usos_recurso(conn, c['recurso_id']):
        raise ValueError(tr("La categoría se usa en {n} análisis: quítela de ellos "
                            "primero.").format(n=_usos_recurso(conn, c['recurso_id'])))
    conn.execute("DELETE FROM mo_categorias WHERE id=?", (cat_id,))
    _borrar_recurso(conn, c['recurso_id'])


def desglose(conn, cat_id) -> dict | None:
    """El cálculo completo de la categoría (`core.fsr.calcular`), o None si
    tiene FSR manual. ValueError si no se puede calcular."""
    c = conn.execute("SELECT * FROM mo_categorias WHERE id=?", (cat_id,)).fetchone()
    if not c or c['fsr_manual'] is not None:
        return None
    return F.calcular(c['salario_nominal'], parametros(conn, c['proyecto_id']))


# ── Cuadrillas ───────────────────────────────────────────────────────────────

def listar_cuadrillas(conn, proyecto_id) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT q.*, (SELECT COUNT(DISTINCT ai.partida_id) FROM acu_items ai"
        "              WHERE ai.recurso_id=q.recurso_id) AS n_usos"
        "  FROM cuadrillas q WHERE q.proyecto_id=? ORDER BY q.descripcion, q.id",
        (proyecto_id,))]


def miembros(conn, cuad_id) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT m.categoria_id, m.cantidad, c.descripcion, c.salario_real"
        "  FROM cuadrilla_miembros m JOIN mo_categorias c ON c.id=m.categoria_id"
        " WHERE m.cuadrilla_id=? ORDER BY m.id", (cuad_id,))]


def _poner_miembros(conn, proyecto_id, cuad_id, lista):
    """`lista` = [(categoria_id, cantidad)]; las de cantidad 0 no entran."""
    lista = [(int(c), float(q or 0)) for c, q in lista]
    if any(q < 0 for _c, q in lista):
        raise ValueError(tr("Las cantidades y los salarios de la cuadrilla no "
                            "pueden ser negativos."))
    lista = [(c, q) for c, q in lista if q > 0]
    if not lista:
        raise ValueError(tr("La cuadrilla necesita al menos una categoría con "
                            "cantidad mayor que cero."))
    propias = {r[0] for r in conn.execute(
        "SELECT id FROM mo_categorias WHERE proyecto_id=?", (proyecto_id,))}
    if any(c not in propias for c, _q in lista):
        raise ValueError(tr("Elija categorías de este proyecto."))
    conn.execute("DELETE FROM cuadrilla_miembros WHERE cuadrilla_id=?", (cuad_id,))
    conn.executemany("INSERT INTO cuadrilla_miembros (cuadrilla_id, categoria_id,"
                     " cantidad) VALUES (?,?,?)", [(cuad_id, c, q) for c, q in lista])


def crear_cuadrilla(conn, proyecto_id, descripcion, lista) -> int:
    d = _desc_libre(conn, proyecto_id, descripcion)
    qid = conn.execute("INSERT INTO cuadrillas (proyecto_id, descripcion)"
                       " VALUES (?,?)", (proyecto_id, d)).lastrowid
    _poner_miembros(conn, proyecto_id, qid, lista)
    recalcular(conn, proyecto_id)
    return qid


def editar_cuadrilla(conn, cuad_id, descripcion, lista) -> list[int]:
    q = conn.execute("SELECT * FROM cuadrillas WHERE id=?", (cuad_id,)).fetchone()
    if not q:
        raise ValueError(tr("La cuadrilla ya no existe."))
    d = _desc_libre(conn, q['proyecto_id'], descripcion, excluir=('cuadrillas', cuad_id))
    conn.execute("UPDATE cuadrillas SET descripcion=? WHERE id=?", (d, cuad_id))
    _poner_miembros(conn, q['proyecto_id'], cuad_id, lista)
    return recalcular(conn, q['proyecto_id'])


def eliminar_cuadrilla(conn, cuad_id):
    q = conn.execute("SELECT * FROM cuadrillas WHERE id=?", (cuad_id,)).fetchone()
    if not q:
        return
    if q['recurso_id'] and _usos_recurso(conn, q['recurso_id']):
        raise ValueError(tr("La cuadrilla se usa en {n} análisis: quítela de ellos "
                            "primero.").format(n=_usos_recurso(conn, q['recurso_id'])))
    conn.execute("DELETE FROM cuadrillas WHERE id=?", (cuad_id,))
    _borrar_recurso(conn, q['recurso_id'])
