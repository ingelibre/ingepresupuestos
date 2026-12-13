# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Control de Obra · Fase 1 — Valorización de avance.

Lógica de negocio de las valorizaciones de obra. Se apoya en el presupuesto
existente (partidas: metrado contractual + PU) y SOLO lee de él; nunca lo
modifica. El único dato que se captura por período/partida es el
``metrado_periodo`` (metrado ejecutado en ese período); todo lo demás —valor,
anterior, acumulado, %, saldo— se deriva aquí.

Modelo (núcleo común AD/Contrata):
    valor   = parcial_wysiwyg(metrado, PU)         (mismo criterio que el ppto)
    anterior = Σ valor de los períodos con número < el actual
    actual   = valor del período actual
    acumulado = anterior + actual
    %        = acumulado_valor / base_valor · 100
    saldo    = base − acumulado

Ver `[[project_modulo_ejecucion_obra]]`.
"""

from core.database import get_db, parcial_wysiwyg, _r2
from core import obra_crud

# Orden de las filas: por sub-presupuesto (el Principal primero, luego en el
# orden de sus pestañas) y dentro de cada uno por ítem. Cada sub-presupuesto
# numera desde «01»: ordenar solo por ítem intercalaba sus filas (01, 01, 01,
# 01.01, 01.01…) y la grilla ponía una cabecera de sub entre cada una.
ORDEN_POR_SUB = (
    "(p.sub_presupuesto_id IS NOT NULL), "
    "(SELECT s.orden FROM sub_presupuestos s WHERE s.id = p.sub_presupuesto_id), "
    "p.sub_presupuesto_id, p.item")


# ── Cabecera: crear / listar / cerrar / eliminar ─────────────────────────────

class PeriodoInvalido(ValueError):
    """El período se cruza con el de otra valorización o está al revés."""


def periodo_que_choca(proyecto_id: int, periodo_desde: str, periodo_hasta: str,
                      excluir_id: int | None = None, conn=None) -> dict | None:
    """La valorización del proyecto cuyo período se cruza con el dado, o None.

    Dos períodos que comparten un día cuentan ese avance dos veces. Solo se
    comparan los que tienen las dos fechas (``yyyy-MM-dd``)."""
    if not periodo_desde or not periodo_hasta:
        return None
    propia = conn is None
    if propia:
        conn = get_db()
    try:
        r = conn.execute(
            "SELECT id, numero, periodo_desde, periodo_hasta FROM valorizaciones"
            " WHERE proyecto_id=? AND id IS NOT ? AND periodo_desde<>''"
            " AND periodo_hasta<>'' AND periodo_desde<=? AND periodo_hasta>=?"
            " ORDER BY numero LIMIT 1",
            (proyecto_id, excluir_id, periodo_hasta, periodo_desde)).fetchone()
        return dict(r) if r else None
    finally:
        if propia:
            conn.close()


def _validar_periodo(proyecto_id, desde, hasta, excluir_id=None, conn=None):
    from utils.i18n import tr
    if desde and hasta and desde > hasta:
        raise PeriodoInvalido(tr("La fecha de inicio es posterior a la de fin."))
    otra = periodo_que_choca(proyecto_id, desde, hasta, excluir_id, conn)
    if otra:
        raise PeriodoInvalido(tr(
            "El período se cruza con la Valorización N°{numero} "
            "({desde} a {hasta}): el avance de esos días se contaría dos veces."
        ).format(numero=otra['numero'], desde=otra['periodo_desde'],
                 hasta=otra['periodo_hasta']))


def crear_valorizacion(proyecto_id: int, periodo_desde: str = '',
                       periodo_hasta: str = '') -> int:
    """Crea una valorización nueva con número correlativo. Devuelve su id.

    Lanza `PeriodoInvalido` si el período se cruza con el de otra."""
    conn = get_db()
    try:
        _validar_periodo(proyecto_id, periodo_desde, periodo_hasta, conn=conn)
        n = obra_crud.siguiente_numero(conn, 'valorizaciones', proyecto_id)
        cur = conn.execute(
            "INSERT INTO valorizaciones (proyecto_id, numero, periodo_desde, "
            "periodo_hasta) VALUES (?,?,?,?)",
            (proyecto_id, n, periodo_desde or '', periodo_hasta or '')
        )
        conn.commit()
        new_id = cur.lastrowid
    finally:
        conn.close()
    # Arrastrar partes diarios ya registrados que caigan en este período
    # (modelo mixto: el cuaderno alimenta la valorización del mes).
    from core import parte_diario
    parte_diario.sincronizar_valorizacion(new_id)
    return new_id


def listar_valorizaciones(proyecto_id: int) -> list[dict]:
    """Lista las valorizaciones del proyecto ordenadas por número."""
    return obra_crud.listar('valorizaciones', proyecto_id)


def get_valorizacion(val_id: int) -> dict | None:
    return obra_crud.obtener('valorizaciones', val_id)


def _fijar_pu_cerrado(val_id: int, congelar: bool):
    """Guarda (o suelta) el PU de cada partida en el detalle de la
    valorización: cerrada se valoriza con el PU del día del cierre."""
    conn = get_db()
    try:
        if congelar:
            conn.execute(
                "UPDATE valorizacion_detalle SET pu_cerrado = (SELECT"
                " p.precio_unitario FROM partidas p"
                " WHERE p.id = valorizacion_detalle.partida_id)"
                " WHERE valorizacion_id=?", (val_id,))
        else:
            conn.execute("UPDATE valorizacion_detalle SET pu_cerrado=NULL"
                         " WHERE valorizacion_id=?", (val_id,))
        conn.commit()
    finally:
        conn.close()


def cerrar_valorizacion(val_id: int):
    """Congela la valorización: no se edita su metrado y su valor queda con el
    PU que tenía cada partida al cerrar, aunque después cambie el presupuesto."""
    obra_crud.set_estado('valorizaciones', val_id, abierto=False)
    _fijar_pu_cerrado(val_id, True)


def reabrir_valorizacion(val_id: int):
    """Reabre la valorización y recoge lo que el cuaderno registró en su
    período mientras estuvo cerrada (cerrada no se sincroniza). Vuelve a
    valorizarse con el PU vigente hasta que se cierre otra vez."""
    obra_crud.set_estado('valorizaciones', val_id, abierto=True)
    _fijar_pu_cerrado(val_id, False)
    from core import parte_diario
    parte_diario.sincronizar_valorizacion(val_id)


def set_periodo(val_id: int, periodo_desde: str, periodo_hasta: str) -> bool:
    """Cambia el período (fechas) de una valorización ABIERTA y re-sincroniza el
    metrado que le empujan los partes del cuaderno (el período define qué partes
    caen dentro). Devuelve False si está cerrada y lanza `PeriodoInvalido`
    si el período nuevo se cruza con el de otra valorización."""
    import core.parte_diario as parte_diario
    conn = get_db()
    try:
        v = conn.execute("SELECT proyecto_id, estado FROM valorizaciones WHERE id=?",
                         (val_id,)).fetchone()
        if not v or v['estado'] == 'cerrada':
            return False
        _validar_periodo(v['proyecto_id'], periodo_desde, periodo_hasta,
                         excluir_id=val_id, conn=conn)
        conn.execute("UPDATE valorizaciones SET periodo_desde=?, periodo_hasta=? "
                     "WHERE id=?", (periodo_desde or '', periodo_hasta or '', val_id))
        conn.commit()
    finally:
        conn.close()
    parte_diario.sincronizar_valorizacion(val_id)
    return True


def eliminar_valorizacion(val_id: int) -> bool:
    """Elimina una valorización. Solo se permite borrar la ÚLTIMA (mayor
    número) y si está abierta, para no romper la correlatividad / el acumulado.
    Devuelve True si se borró."""
    conn = get_db()
    try:
        v = conn.execute("SELECT proyecto_id, numero, estado FROM valorizaciones "
                         "WHERE id=?", (val_id,)).fetchone()
        if not v or v['estado'] == 'cerrada':
            return False
        ultimo = conn.execute(
            "SELECT MAX(numero) AS n FROM valorizaciones WHERE proyecto_id=?",
            (v['proyecto_id'],)
        ).fetchone()['n']
        if v['numero'] != ultimo:
            return False
        conn.execute("DELETE FROM valorizaciones WHERE id=?", (val_id,))
        conn.commit()
        return True
    finally:
        conn.close()


# ── Detalle: registrar metrado ejecutado ─────────────────────────────────────

def set_metrado_ejecutado(val_id: int, partida_id: int, metrado) -> bool:
    """Registra (o actualiza) el metrado ejecutado de una partida en esta
    valorización. No permite editar si la valorización está cerrada."""
    conn = get_db()
    try:
        v = conn.execute("SELECT estado FROM valorizaciones WHERE id=?",
                         (val_id,)).fetchone()
        if not v or v['estado'] == 'cerrada':
            return False
        # Edición manual del metrado mensual (origen='manual'). Cuando una
        # partida tiene parte diario, la grilla bloquea su celda y esto no se
        # llama; aquí se garantiza el marcado por si acaso.
        conn.execute(
            "INSERT INTO valorizacion_detalle (valorizacion_id, partida_id, "
            "metrado_periodo, origen) VALUES (?,?,?, 'manual') "
            "ON CONFLICT(valorizacion_id, partida_id) "
            "DO UPDATE SET metrado_periodo=excluded.metrado_periodo, origen='manual'",
            (val_id, partida_id, float(metrado or 0))
        )
        conn.commit()
        return True
    finally:
        conn.close()


# ── Cálculo derivado: base / anterior / actual / acumulado / saldo ───────────

def get_valorizacion_detalle(val_id: int, *, incluir_reajuste=True) -> tuple[list[dict], dict]:
    """Devuelve ``(filas, resumen)`` de la valorización.

    Cada fila (en orden de ítem) incluye los datos de la partida + los bloques
    base/anterior/actual/acumulado/saldo (metrado y valor) + %. Las filas de
    título traen el subtotal agregado de sus partidas hijas (por prefijo de
    ítem). El resumen trae los totales globales y el % de avance físico.
    """
    conn = get_db()
    try:
        val = conn.execute("SELECT * FROM valorizaciones WHERE id=?",
                           (val_id,)).fetchone()
        if not val:
            return [], {}
        pid = val['proyecto_id']
        numero = val['numero']
        partidas = conn.execute(
            "SELECT * FROM partidas_ppto p WHERE proyecto_id=? ORDER BY "
            + ORDEN_POR_SUB, (pid,)
        ).fetchall()
        # Metrados ejecutados del proyecto hasta este período, con su número de
        # valorización (para separar «anterior» de «actual»).
        ejec = conn.execute(
            "SELECT vd.partida_id, v.numero AS num, vd.metrado_periodo AS m, "
            "vd.pu_cerrado AS pu "
            "FROM valorizacion_detalle vd "
            "JOIN valorizaciones v ON v.id = vd.valorizacion_id "
            "WHERE v.proyecto_id=? AND v.numero <= ?", (pid, numero)
        ).fetchall()
        # Origen del metrado de ESTA valorización por partida ('manual'|'diario')
        # para que la grilla bloquee las celdas alimentadas por el parte diario.
        orig = conn.execute(
            "SELECT partida_id, origen FROM valorizacion_detalle "
            "WHERE valorizacion_id=?", (val_id,)
        ).fetchall()
    finally:
        conn.close()
    origen_map = {r['partida_id']: (r['origen'] or 'manual') for r in orig}

    # partida_id -> {numero: metrado_periodo}; y el PU con que se cerró cada
    # período (None = abierto, se valoriza con el PU vigente).
    por_partida: dict[int, dict[int, float]] = {}
    pu_cerrado: dict[tuple, float] = {}
    for r in ejec:
        por_partida.setdefault(r['partida_id'], {})[r['num']] = r['m'] or 0
        if r['pu'] is not None:
            pu_cerrado[(r['partida_id'], r['num'])] = r['pu']

    # 1) Calcular las partidas reales (no títulos).
    calc: dict[int, dict] = {}
    for p in partidas:
        if p['es_titulo']:
            continue
        pu = p['precio_unitario'] or 0
        base_metr = p['metrado'] or 0
        base_val = parcial_wysiwyg(base_metr, pu)
        periodos = por_partida.get(p['id'], {})

        def _pu(n, _id=p['id'], _pu=pu):
            return pu_cerrado.get((_id, n), _pu)
        ant_metr = sum(m for n, m in periodos.items() if n < numero)
        ant_val = _r2(sum(parcial_wysiwyg(m, _pu(n))
                          for n, m in periodos.items() if n < numero))
        act_metr = periodos.get(numero, 0)
        act_val = parcial_wysiwyg(act_metr, _pu(numero))
        acu_metr = ant_metr + act_metr
        acu_val = _r2(ant_val + act_val)
        calc[p['id']] = {
            'base_metr': base_metr, 'base_val': base_val,
            'ant_metr': ant_metr, 'ant_val': ant_val,
            'act_metr': act_metr, 'act_val': act_val,
            'acu_metr': acu_metr, 'acu_val': acu_val,
            'sal_metr': base_metr - acu_metr,
            'sal_val': _r2(base_val - acu_val),
            'pct': (acu_val / base_val * 100) if base_val else 0.0,
        }

    # 2) Agregar títulos (subtotal de las partidas cuyo ítem cuelga del título).
    # Solo las del MISMO sub-presupuesto: cada uno numera desde «01» y el
    # título «01» del Principal sumaba también los «01.xx» de los demás.
    hojas = [(p['sub_presupuesto_id'], p['item'] or '', calc[p['id']])
             for p in partidas if not p['es_titulo']]
    _CAMPOS = ('base_val', 'ant_val', 'act_val', 'acu_val')

    def _subtotales(titulo) -> dict:
        prefijo = titulo['item'] or ''
        hijo = prefijo + '.'
        sub = titulo['sub_presupuesto_id']
        tot = dict.fromkeys(_CAMPOS, 0.0)
        for s_id, it, c in hojas:
            if s_id == sub and (it == prefijo or it.startswith(hijo)):
                for k in _CAMPOS:
                    tot[k] += c[k]
        return tot

    filas: list[dict] = []
    for p in partidas:
        fila = {
            'id': p['id'], 'item': p['item'], 'descripcion': p['descripcion'],
            'unidad': p['unidad'], 'nivel': p['nivel'],
            'es_titulo': p['es_titulo'],
            # El PU con que se valoriza este período (el congelado si cerró).
            'precio_unitario': pu_cerrado.get((p['id'], numero),
                                              p['precio_unitario'] or 0),
            'origen': origen_map.get(p['id'], 'manual'),
            # Para que la grilla pueda separar por sub-presupuesto (proyectos
            # importados de PowerCost con varios). None = Principal.
            'sub_presupuesto_id': p['sub_presupuesto_id'],
        }
        if p['es_titulo']:
            st = _subtotales(p)
            base_val = st['base_val']
            acu_val = st['acu_val']
            fila.update({
                'base_metr': None, 'base_val': base_val,
                'ant_metr': None, 'ant_val': st['ant_val'],
                'act_metr': None, 'act_val': st['act_val'],
                'acu_metr': None, 'acu_val': acu_val,
                'sal_metr': None, 'sal_val': _r2(base_val - acu_val),
                'pct': (acu_val / base_val * 100) if base_val else 0.0,
            })
        else:
            fila.update(calc[p['id']])
        filas.append(fila)

    # 3) Resumen global.
    base_tot = sum(c['base_val'] for c in calc.values())
    acu_tot = _r2(sum(c['acu_val'] for c in calc.values()))
    resumen = {
        'numero': numero,
        'periodo_desde': val['periodo_desde'], 'periodo_hasta': val['periodo_hasta'],
        'estado': val['estado'],
        'base_val': _r2(base_tot),
        'ant_val': _r2(sum(c['ant_val'] for c in calc.values())),
        'act_val': _r2(sum(c['act_val'] for c in calc.values())),
        'acu_val': acu_tot,
        'sal_val': _r2(base_tot - acu_tot),
        'pct_fisico': (acu_tot / base_tot * 100) if base_tot else 0.0,
    }
    # Lo valorizado en el período, repartido por subpresupuesto: con varias
    # fórmulas polinómicas cada una reajusta la parte que cubre.
    por_sub: dict = {}
    for f in filas:
        if f['es_titulo']:
            continue
        por_sub[f['sub_presupuesto_id']] = (
            por_sub.get(f['sub_presupuesto_id'], 0.0) + (f['act_val'] or 0))
    if incluir_reajuste:
        resumen['reajuste'] = _reajuste_del_periodo(
            pid, val['periodo_hasta'], resumen['act_val'], por_sub)
    return filas, resumen


def _reajuste_del_periodo(proyecto_id: int, periodo_hasta: str,
                          monto: float, por_sub: dict | None = None) -> dict:
    """Reajuste por fórmula polinómica de lo valorizado en el período.

    El coeficiente K se toma del mes en que se paga la valorización, que es lo
    que dice la norma. En obras por ADMINISTRACIÓN DIRECTA no aplica —la
    fórmula polinómica es de las obras por contrata— y `aplica_formula` lo
    resuelve por la modalidad del proyecto.
    """
    from core.formula_polinomica import reajuste_de_valorizacion
    anio = mes = None
    try:
        partes = str(periodo_hasta or '').replace('/', '-').split('-')
        if len(partes) >= 2 and len(partes[0]) == 4:
            anio, mes = int(partes[0]), int(partes[1])
        elif len(partes) >= 3:
            anio, mes = int(partes[2]), int(partes[1])
    except (TypeError, ValueError):
        pass
    if not anio or not mes:
        return {'aplica': False, 'k': None, 'monto': monto, 'reajuste': 0.0,
                'motivo': "La valorización no tiene definido el período."}
    try:
        return reajuste_de_valorizacion(proyecto_id, anio, mes, monto,
                                        por_sub)
    except Exception as e:
        return {'aplica': False, 'k': None, 'monto': monto, 'reajuste': 0.0,
                'motivo': f"No se pudo calcular el reajuste: {e}"}
