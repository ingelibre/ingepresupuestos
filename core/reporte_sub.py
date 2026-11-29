"""Reportes de UN sub-presupuesto (issue #77).

El Centro de Reportes puede pedir un reporte con solo las partidas de un
sub-presupuesto. Este módulo es el único que sabe qué significa eso, para que
el PDF, el Excel y el Word filtren igual:

- **Clave del sub** (`sub`): ``None`` = todo el proyecto (lo de siempre),
  ``0`` = el Principal (sus partidas tienen ``sub_presupuesto_id IS NULL``),
  un entero positivo = el id de la tabla ``sub_presupuestos``. El 0 existe
  porque ``None`` ya significa «sin filtro».
- **Totales**: el costo directo es la suma de los parciales del sub, y el pie
  es el del proyecto aplicado a ese CD (`database.totales_de_cd`), la misma
  regla que la tarjeta «Resumen de costos — Sub-presupuesto n/N» de la
  pestaña Resumen. No hay otra regla de pie.
- **Encabezado**: `proy_del_sub` devuelve una copia del proyecto con el
  nombre del sub en ``sub_presupuesto`` (portada, tablas de datos, Excel) y en
  ``_sub_filtro`` (el encabezado del PDF lo imprime en todas las hojas), y el
  total del sub en ``_total_filtro`` (monto de la portada).
"""

PRINCIPAL = 0

# Reportes del Centro que salen con un solo sub-presupuesto, por salida.
# El resto (memoria, pie desagregado, fórmula, cronogramas, completo) es del
# proyecto entero: el selector se desactiva con ellos.
TIPOS_PDF = frozenset({
    'presupuesto', 'presupuesto_cerrado', 'acus', 'insumos', 'insumos_sub',
    'metrados', 'especificaciones', 'resumen',
})
TIPOS_EXCEL = frozenset({'presupuesto', 'acus', 'insumos', 'insumos_sub',
                         'metrados'})
TIPOS_WORD = frozenset({'resumen', 'especificaciones'})


def clave(sub_presupuesto_id) -> int:
    """Clave del sub de una partida (`sub_presupuesto_id` → 0 si es NULL)."""
    return int(sub_presupuesto_id or 0)


def param_sql(sub):
    """Valor para ``sub_presupuesto_id IS ?``."""
    return None if not sub else int(sub)


def es_del_sub(partida, sub) -> bool:
    return clave(partida['sub_presupuesto_id']) == clave(sub)


def nombre(pid: int, sub) -> str:
    """Nombre del sub-presupuesto, como lo muestran las pestañas."""
    from core.pdf_reports import subpresupuestos_de
    for s in subpresupuestos_de(pid):
        if clave(s['id']) == clave(sub):
            return s['nombre']
    if not sub:
        from core.database import get_db
        conn = get_db()
        try:
            r = conn.execute("SELECT sub_presupuesto FROM proyectos WHERE id=?",
                             (pid,)).fetchone()
        finally:
            conn.close()
        return ((r['sub_presupuesto'] if r else '') or 'Principal')
    return ''


def filtrar_items(items: list, sub) -> list:
    """Las entradas de `calcular_totales` que son del sub (títulos incluidos;
    sus subtotales ya son por sub, porque la clave es (sub, ítem))."""
    return [e for e in items if es_del_sub(e['partida'], sub)]


def ids_hoja(items: list) -> list[int]:
    return [e['partida']['id'] for e in items if not e['partida'].get('es_titulo')]


def totales(pid: int, items_sub: list) -> dict:
    """Totales del sub: su CD con el pie del proyecto."""
    from core.database import get_db, totales_de_cd
    cd = sum((e.get('total') or 0) for e in items_sub
             if not e['partida'].get('es_titulo'))
    conn = get_db()
    try:
        return totales_de_cd(conn, pid, cd)
    finally:
        conn.close()


def proy_del_sub(proy, pid: int, sub, total=None) -> dict:
    """Copia del proyecto que se presenta como ese sub-presupuesto."""
    p = dict(proy)
    nom = nombre(pid, sub)
    p['sub_presupuesto'] = nom
    p['_sub_filtro'] = nom
    p['_total_filtro'] = total
    return p


def aplicar(pid: int, proy, items: list, sub):
    """`(items, totales, proy)` del reporte de un sub."""
    items_sub = filtrar_items(items, sub)
    tot = totales(pid, items_sub)
    return items_sub, tot, proy_del_sub(proy, pid, sub, tot['total'])


def ids_partidas(pid: int, sub) -> list[int]:
    """Ids de las partidas hoja del sub (para filtros por SQL)."""
    from core.database import get_db
    conn = get_db()
    try:
        return [r['id'] for r in conn.execute(
            "SELECT id FROM partidas_ppto WHERE proyecto_id=? AND es_titulo=0 "
            "AND sub_presupuesto_id IS ? ORDER BY item", (pid, param_sql(sub)))]
    finally:
        conn.close()
