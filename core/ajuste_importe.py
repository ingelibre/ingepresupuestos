# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""«Ajustar a un importe» (issue #40): llevar el PRESUPUESTO TOTAL del pie a
un importe dado. Sin Qt; `proponer` no escribe nada y `aplicar` no hace
commit (la transacción es del que llama: un solo paso de Ctrl+Z).

Tres modos:

  'todas'      escala por igual el ACU de todas las partidas del proyecto;
  'seleccion'  solo el de las partidas `ids` (la selección del árbol);
  'utilidad'   cambia el % de la utilidad del pie y no toca ningún ACU.

**Qué se escala en el ACU.** El PU de una partida SIEMPRE sale de su ACU
(`database._recalcular_pu`), así que escalar el PU es escalar el ACU. Se
escalan las CANTIDADES de los insumos de las partidas afectadas, nunca los
precios: «un insumo = un precio por proyecto», y cambiar el precio del
cemento movería también las partidas que no se eligieron. Por renglón:

  - MO y equipo por hora/día con cuadrilla (cantidad DERIVADA de la
    cuadrilla): se escala la CUADRILLA y la cantidad se vuelve a derivar con
    la fórmula de siempre. El rendimiento no se toca, así que el Gantt no
    cambia de duración; y si mañana se edita el rendimiento, la cantidad
    re-derivada conserva el ajuste (escalar solo la cantidad lo perdería).
  - Los demás insumos, las sub-partidas usadas como insumo y todo renglón de
    una partida global: cantidad × factor. La sub-partida en sí no se toca
    (puede usarse en partidas no elegidas); solo cuánto de ella lleva ésta.
  - Los porcentajes (%MO, %MT, %EQ): no se tocan, ya escalan con su base.

Las cantidades se redondean a los decimales de su tipo (lo que se ve es lo
que se calcula) y los PU y parciales a los de montos, así que no siempre se
llega al céntimo: se busca el factor que deja el total más cerca y la
diferencia que queda (el «residuo») se informa antes de aplicar.

**El total** es el de `pie.pie_efectivo` vía `database.totales_de_cd`; el pie
se trata como una función del costo directo (porcentajes, subtotales, IVA
sobre la utilidad y montos fijos incluidos), sin suponer su forma.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from core.database import (_pu_desde_items, _recalcular_pu, _rn,
                           calcular_totales, cantidad_acu,
                           get_decimales_cant_acu, get_decimales_ppto,
                           parcial_wysiwyg, partida_global, recurso_por_dia,
                           recurso_por_hora, totales_de_cd)
from core.partidas_ops import cuadrilla_y_cantidad, jornada_de
from utils.i18n import N_

MODOS = ('todas', 'seleccion', 'utilidad')
_ITERACIONES = 12
_BISECCIONES = 30
_DEC_PCT = 2                 # el pie muestra y regraba el % con 2 decimales

# Motivos por los que un ajuste no se puede hacer (la vista los traduce).
NO_EDITABLE = N_("El proyecto no está en elaboración: no se puede modificar.")
SIN_PARTIDAS = N_("No hay partidas con análisis de costo unitario que ajustar.")
SIN_SELECCION = N_("Selecciona títulos o partidas en el árbol antes de abrir"
                   " «Ajustar a un importe».")
SIN_UTILIDAD = N_("El pie de este proyecto no tiene una línea de utilidad activa.")
UTILIDAD_FIJA = N_("La utilidad del pie es un monto fijo o detallado, no un"
                   " porcentaje: no se puede ajustar por su %.")
INALCANZABLE = N_("El importe no se alcanza: las partidas afectadas tendrían"
                  " que quedar en cero o en negativo.")
UTILIDAD_NEGATIVA = N_("El importe no se alcanza: la utilidad quedaría negativa"
                       " ({pct} %).")
YA_ESTA = N_("El presupuesto ya tiene ese importe.")


@dataclass
class Propuesta:
    modo: str
    objetivo: float
    total_actual: float
    total_nuevo: float = 0.0
    factor: float = 1.0
    n_partidas: int = 0              # partidas cuyo ACU cambia
    sin_acu: int = 0                 # partidas elegidas sin ACU (no se tocan)
    pct_antes: float | None = None   # modo utilidad
    pct_nuevo: float | None = None
    motivo: str = ''                 # vacío = se puede aplicar
    motivo_datos: dict = field(default_factory=dict)
    # Lo que `aplicar` escribe.
    _cambios: list = field(default_factory=list, repr=False)   # (ai.id, cuad, cant)
    _partidas: list = field(default_factory=list, repr=False)
    _utilidad: tuple | None = field(default=None, repr=False)  # (tabla, id, pct)
    pid: int = 0

    @property
    def posible(self) -> bool:
        return not self.motivo

    @property
    def residuo(self) -> float:
        """Total que quedaría menos el objetivo (0 = exacto)."""
        return _rn(self.total_nuevo - self.objetivo, get_decimales_ppto())


def _editable(conn, pid) -> bool:
    r = conn.execute("SELECT estado FROM proyectos WHERE id=?", (pid,)).fetchone()
    from core.config import puede_editar
    return r is not None and puede_editar(r['estado'], 'presupuesto') \
        and puede_editar(r['estado'], 'pie')


def _total(conn, pid, cd) -> float:
    return totales_de_cd(conn, pid, cd)['total']


def _pendiente(conn, pid, cd) -> float:
    """d(total)/d(CD): el pie es lineal por tramos en el CD; un paso grande
    hace despreciable el redondeo de cada línea."""
    paso = max(abs(cd), 1000.0) * 10
    return (_total(conn, pid, cd + paso) - _total(conn, pid, cd)) / paso


# ── Modos 1 y 2: escalar ACU ─────────────────────────────────────────────────

def _renglon(it, f, rend, jornada, es_global):
    """(cuadrilla, cantidad) del renglón con el factor `f`."""
    cuad, cant = it['cuadrilla'] or 0, it['cantidad'] or 0
    unidad, tipo = it['unidad'] or '', it['tipo']
    if unidad.startswith('%'):
        return cuad, cant
    derivada = (not es_global and cuad > 0
                and (recurso_por_hora(tipo, unidad) or recurso_por_dia(tipo, unidad)))
    if not derivada:
        return cuad, _rn(cant * f, get_decimales_cant_acu(tipo))
    cuad2 = round(cuad * f, 6)
    # Si la cantidad guardada era la derivada, se sigue derivando; si alguien
    # la fijó a mano (importaciones), se escala ella sola.
    if rend and rend > 0:
        _, actual = cuadrilla_y_cantidad(tipo, unidad, cuad=cuad, cant=None,
                                         rend=rend, jornada=jornada, es_global=False)
        if cantidad_acu(actual, tipo) == cantidad_acu(cant, tipo):
            _, cant2 = cuadrilla_y_cantidad(tipo, unidad, cuad=cuad2, cant=None,
                                            rend=rend, jornada=jornada,
                                            es_global=False)
            return cuad2, cant2
    return cuad2, _rn(cant * f, get_decimales_cant_acu(tipo))


class _Escala:
    """Las partidas afectadas con su ACU en memoria: simula un factor sin
    escribir nada."""

    def __init__(self, conn, pid, ids):
        self.jornada = jornada_de(conn, pid)
        marcas = ','.join('?' * len(ids))
        self.partidas = [dict(r) for r in conn.execute(
            f"SELECT id, metrado, unidad, rendimiento, precio_unitario"
            f" FROM partidas_ppto WHERE proyecto_id=? AND es_titulo=0"
            f" AND id IN ({marcas})", (pid, *ids))] if ids else []
        items: dict[int, list] = {}
        for r in conn.execute(
                """SELECT ai.id, ai.partida_id, ai.cuadrilla, ai.cantidad,
                          COALESCE(ai.desperdicio, 0) AS desperdicio,
                          COALESCE(ai.precio, r.precio, 0) AS precio,
                          r.unidad, r.tipo
                   FROM acu_items ai
                     JOIN recursos r ON r.id = ai.recurso_id
                     JOIN partidas p ON p.id = ai.partida_id
                   WHERE p.proyecto_id=? ORDER BY ai.id""", (pid,)):
            items.setdefault(r['partida_id'], []).append(dict(r))
        self.items = {p['id']: items[p['id']] for p in self.partidas
                      if p['id'] in items}
        self.sin_acu = sum(1 for p in self.partidas if p['id'] not in self.items)
        self.partidas = [p for p in self.partidas if p['id'] in self.items]
        # Lo que hoy aportan al CD (con el PU guardado, como calcular_totales).
        self.parcial_hoy = sum(parcial_wysiwyg(p['metrado'], p['precio_unitario'])
                               for p in self.partidas)

    def simular(self, f):
        """(aporte al CD, cambios [(ai.id, cuad, cant)], partidas que cambian)."""
        aporte, cambios, tocadas = 0.0, [], []
        for p in self.partidas:
            glob = partida_global(p['unidad'])
            nuevos = []
            cambia = False
            for it in self.items[p['id']]:
                cuad, cant = _renglon(it, f, p['rendimiento'], self.jornada, glob)
                if cuad != (it['cuadrilla'] or 0) or cant != (it['cantidad'] or 0):
                    cambios.append((it['id'], cuad, cant))
                    cambia = True
                nuevos.append(dict(it, cantidad=cant))
            if cambia:
                tocadas.append(p['id'])
            aporte += parcial_wysiwyg(p['metrado'], _pu_desde_items(nuevos))
        return aporte, cambios, tocadas


def _proponer_escala(conn, pid, prop: Propuesta, ids, cd0) -> Propuesta:
    esc = _Escala(conn, pid, ids)
    prop.sin_acu = esc.sin_acu
    fijo = cd0 - esc.parcial_hoy
    base, _, _ = esc.simular(1.0)          # el aporte con el PU que da su ACU
    pend = _pendiente(conn, pid, cd0)
    if not esc.partidas or base <= 0 or pend <= 0:
        prop.motivo = SIN_PARTIDAS
        return prop
    dec = get_decimales_ppto()
    tol = 0.5 * 10 ** -dec
    mejor = None
    bajo = alto = None          # factores con total < objetivo y > objetivo

    def probar(f):
        nonlocal mejor, bajo, alto
        aporte, cambios, tocadas = esc.simular(f)
        total = _total(conn, pid, fijo + aporte)
        r = prop.objetivo - total
        if mejor is None or (abs(r), abs(f - 1)) < (abs(mejor[1]), abs(mejor[0] - 1)):
            mejor = (f, r, total, cambios, tocadas)
        if r > 0 and (bajo is None or f > bajo):
            bajo = f
        elif r < 0 and (alto is None or f < alto):
            alto = f
        return r

    # Secante: el total es casi lineal en el factor.
    f = 1 + (prop.objetivo - prop.total_actual) / (pend * base)
    vistos = set()
    for _ in range(_ITERACIONES):
        if f <= 0 or round(f, 12) in vistos:
            break
        vistos.add(round(f, 12))
        r = probar(f)
        if abs(r) < tol:
            break
        f = f + r / (pend * base)
    # Los redondeos lo vuelven una escalera: bisección entre el último factor
    # que se queda corto y el primero que se pasa, hasta el escalón.
    if mejor is not None and abs(mejor[1]) >= tol and bajo is not None \
            and alto is not None:
        for _ in range(_BISECCIONES):
            if alto - bajo <= 1e-12 * alto:
                break
            if abs(probar((bajo + alto) / 2)) < tol:
                break
    if mejor is None:
        prop.motivo = INALCANZABLE
        return prop
    f, _, total, cambios, tocadas = mejor
    prop.factor, prop.total_nuevo = f, total
    prop._cambios, prop._partidas = cambios, tocadas
    prop.n_partidas = len(tocadas)
    return prop


# ── Modo 3: el % de utilidad del pie ─────────────────────────────────────────

def linea_utilidad(conn, pid):
    """Dónde vive el % de utilidad: (tabla, id, pct) o (None, motivo, None).
    `tabla` es 'pie_rubros' (pie configurado) o 'proyectos' (el pie simple
    de un proyecto que nunca abrió su pestaña «Pie»)."""
    if conn.execute("SELECT 1 FROM pie_rubros WHERE proyecto_id=? LIMIT 1",
                    (pid,)).fetchone() is None:
        r = conn.execute("SELECT utilidad_pct FROM proyectos WHERE id=?",
                         (pid,)).fetchone()
        return 'proyectos', pid, (r['utilidad_pct'] or 0) if r else 0
    r = conn.execute(
        "SELECT id, tipo, pct FROM pie_rubros WHERE proyecto_id=? AND codigo='UTIL'"
        " AND activo=1 ORDER BY orden LIMIT 1", (pid,)).fetchone()
    if r is None:
        return None, SIN_UTILIDAD, None
    if r['tipo'] == 'rubro' and conn.execute(
            "SELECT 1 FROM gastos_generales WHERE proyecto_id=? AND rubro='UTIL'"
            " AND tipo IN ('manual','item') LIMIT 1", (pid,)).fetchone():
        return None, UTILIDAD_FIJA, None
    if r['tipo'] == 'subtotal':
        return None, SIN_UTILIDAD, None
    return 'pie_rubros', r['id'], r['pct'] or 0


def _fijar_pct(conn, tabla, ident, pct):
    if tabla == 'proyectos':
        conn.execute("UPDATE proyectos SET utilidad_pct=? WHERE id=?", (pct, ident))
    else:
        conn.execute("UPDATE pie_rubros SET pct=? WHERE id=?", (pct, ident))


def _total_con_pct(conn, pid, cd, tabla, ident, pct) -> float:
    conn.execute("SAVEPOINT ajuste_util")
    try:
        _fijar_pct(conn, tabla, ident, pct)
        return _total(conn, pid, cd)
    finally:
        conn.execute("ROLLBACK TO ajuste_util")
        conn.execute("RELEASE ajuste_util")


def _proponer_utilidad(conn, pid, prop: Propuesta, cd0) -> Propuesta:
    tabla, ident, pct0 = linea_utilidad(conn, pid)
    if tabla is None:
        prop.motivo = ident
        return prop
    prop.pct_antes = pct0
    pend = _total_con_pct(conn, pid, cd0, tabla, ident, pct0 + 1) - prop.total_actual
    if pend <= 0:
        prop.motivo = SIN_PARTIDAS
        return prop
    ideal = pct0 + (prop.objetivo - prop.total_actual) / pend
    centro = round(ideal, _DEC_PCT)
    paso = 10 ** -_DEC_PCT
    mejor = None
    for k in (0, -1, 1, -2, 2):
        pct = round(centro + k * paso, _DEC_PCT)
        total = _total_con_pct(conn, pid, cd0, tabla, ident, pct)
        r = abs(prop.objetivo - total)
        if mejor is None or r < mejor[0]:
            mejor = (r, pct, total)
    _, pct, total = mejor
    if pct < 0:
        prop.motivo = UTILIDAD_NEGATIVA
        prop.motivo_datos = {'pct': f"{pct:g}"}
        return prop
    prop.pct_nuevo, prop.total_nuevo = pct, total
    prop.factor = (pct / pct0) if pct0 else 1.0
    prop._utilidad = (tabla, ident, pct)
    return prop


# ── API ──────────────────────────────────────────────────────────────────────

def proponer(conn, pid: int, objetivo: float, modo: str,
             ids=None) -> Propuesta:
    """Vista previa del ajuste; no escribe nada. `ids` = partidas elegidas
    (modo 'seleccion'). Si no se puede, `motivo` dice por qué."""
    if modo not in MODOS:
        raise ValueError(modo)
    _, tot = calcular_totales(pid, conn)
    dec = get_decimales_ppto()
    prop = Propuesta(modo=modo, objetivo=_rn(objetivo, dec),
                     total_actual=tot['total'], total_nuevo=tot['total'], pid=pid)
    if not _editable(conn, pid):
        prop.motivo = NO_EDITABLE
        return prop
    if abs(prop.objetivo - prop.total_actual) < 0.5 * 10 ** -dec:
        prop.motivo = YA_ESTA
        return prop
    if modo == 'utilidad':
        return _proponer_utilidad(conn, pid, prop, tot['cd'])
    if modo == 'todas':
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM partidas_ppto WHERE proyecto_id=? AND es_titulo=0",
            (pid,))]
    else:
        ids = [int(i) for i in dict.fromkeys(ids or ()) if i]
        if not ids:
            prop.motivo = SIN_SELECCION
            return prop
        # Una partida con ACU vinculado (#45) arrastra a su grupo: al
        # recalcularla, `_recalcular_pu` le copia el ACU escalado a las demás.
        # Se cuentan desde la vista previa, o el total no llegaría al objetivo.
        from core import acu_vinculo
        ids = list(dict.fromkeys(
            ids + [c['id'] for i in ids for c in acu_vinculo.companeras(conn, i)]))
    return _proponer_escala(conn, pid, prop, ids, tot['cd'])


def aplicar(conn, prop: Propuesta) -> float:
    """Escribe la propuesta (sin commit). Devuelve el total resultante."""
    if not prop.posible:
        raise ValueError(prop.motivo)
    if not _editable(conn, prop.pid):
        raise PermissionError(NO_EDITABLE)
    if prop._utilidad is not None:
        _fijar_pct(conn, *prop._utilidad)
    else:
        conn.executemany("UPDATE acu_items SET cuadrilla=?, cantidad=? WHERE id=?",
                         [(cuad, cant, i) for i, cuad, cant in prop._cambios])
        for part_id in prop._partidas:
            _recalcular_pu(conn, part_id)
    return calcular_totales(prop.pid, conn)[1]['total']
