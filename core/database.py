# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
import sqlite3
import os
from decimal import Decimal, ROUND_HALF_UP
from werkzeug.security import generate_password_hash, check_password_hash

def _r2(val):
    """Redondeo comercial a 2 decimales (round half up)."""
    return float(Decimal(f'{float(val or 0):.10f}').quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

def _rn(val, n: int = 2):
    """Redondeo comercial a n decimales (round half up)."""
    q = Decimal(10) ** -n
    return float(Decimal(f'{float(val or 0):.10f}').quantize(q, rounding=ROUND_HALF_UP))

# Decimales globales (se cargan desde configuracion al iniciar).
# Tres ámbitos separados, mismo criterio que S10 «Datos Adicionales»:
#   _DECIMALES_PPTO     → montos: PU, parciales, totales      (def 2)
#   _DECIMALES_METRADO  → metrados (partida y planilla)       (def 2)
#   _DECIMALES_CANT_ACU → cantidad de insumo en el ACU, POR TIPO (def 4)
_DECIMALES_PPTO: int = 2
_DECIMALES_METRADO: int = 2
_DECIMALES_CANT_ACU: dict[str, int] = {'MO': 4, 'MAT': 4, 'EQ': 4, 'SC': 4}


def parcial_wysiwyg(metrado, pu, n: int | None = None) -> float:
    """Parcial = metrado × PU usando el metrado *como se ve en pantalla*.

    Redondea el metrado a los decimales de metrado ANTES de multiplicar,
    para que metrado_visible × PU = parcial mostrado coincida exactamente
    con la multiplicación manual del usuario. Igual criterio que Delphin
    Express / S10. `n` = decimales del monto resultante.
    """
    if n is None:
        n = _DECIMALES_PPTO
    m = _rn(metrado or 0, _DECIMALES_METRADO)
    return _rn(m * (pu or 0), n)

def get_decimales_ppto() -> int:
    return _DECIMALES_PPTO

def set_decimales_ppto(n: int):
    global _DECIMALES_PPTO
    _DECIMALES_PPTO = max(0, min(6, int(n)))

def get_decimales_metrado() -> int:
    return _DECIMALES_METRADO

def set_decimales_metrado(n: int):
    global _DECIMALES_METRADO
    _DECIMALES_METRADO = max(0, min(6, int(n)))

def _tipo_cant(tipo) -> str:
    """Tipo al que pertenece el ajuste de decimales; lo desconocido es MAT,
    igual que en `totales_tipo`."""
    return tipo if tipo in _DECIMALES_CANT_ACU else 'MAT'

def get_decimales_cant_acu(tipo: str | None = None) -> int:
    """Decimales de la cantidad del ACU para `tipo` (MO/MAT/EQ/SC). Cada tipo
    tiene su propio ajuste en Configuración (issue #2: S10 redondea la MO y
    el equipo derivados de la cuadrilla a 2 decimales y los materiales a 4)."""
    return _DECIMALES_CANT_ACU[_tipo_cant(tipo)]

def set_decimales_cant_acu(n: int, tipo: str | None = None):
    """Con `tipo` fija ese; sin él, los cuatro."""
    n = max(0, min(6, int(n)))
    for t in ((_tipo_cant(tipo),) if tipo else tuple(_DECIMALES_CANT_ACU)):
        _DECIMALES_CANT_ACU[t] = n

def cantidad_acu(cantidad, tipo) -> float:
    """La cantidad del ACU COMO SE VE: redondeada a los decimales de su tipo.
    Es la que se multiplica por el precio (lo que ves es lo que se calcula);
    antes se multiplicaba la cantidad guardada con todos sus decimales y la
    configuración no cambiaba el costo (issue #2)."""
    return _rn(cantidad or 0, get_decimales_cant_acu(tipo))


# ── Desperdicio por insumo (issue #59) ───────────────────────────────────────
# `acu_items.desperdicio` (y `biblioteca_acu_items.desperdicio`) es un % sobre
# la cantidad. Se GUARDA la cantidad neta, la que el usuario teclea; la que se
# compra y se cobra es la efectiva = neta × (1 + d/100), y sale SOLO de aquí:
# `cantidad_efectiva` para Python (`_pu_desde_items`, `get_acu_items` y todo lo
# que cuelga de ellos: insumos, reportes, MCP) y `SQL_CANT_EFECTIVA` para la
# vista `acu_hojas` (requerimientos, fórmula polinómica, parte diario…).
# Con d = 0 la cuenta es la de siempre (× 1.0 exacto).
# Solo admiten desperdicio las líneas cuya cantidad se teclea y se compra:
# materiales y subcontratos. La mano de obra y el equipo salen de la cuadrilla
# (o son horas/días: no hay merma), un % es overhead y una sub-partida lleva
# el desperdicio dentro de su propio análisis. Lo vigila `admite_desperdicio`
# en cada escritura; el cálculo no vuelve a mirar el tipo.

def factor_desperdicio(desperdicio) -> float:
    return 1 + (desperdicio or 0) / 100


def cantidad_efectiva(cantidad, desperdicio, tipo) -> float:
    """Cantidad del ACU con su desperdicio, redondeada como se ve."""
    return cantidad_acu((cantidad or 0) * factor_desperdicio(desperdicio), tipo)


SQL_CANT_EFECTIVA = "{a}cantidad * (1 + COALESCE({a}desperdicio, 0) / 100.0)"


def nota_desperdicio(desperdicio) -> str:
    """«desp. 5 %» para los reportes del ACU; '' sin desperdicio. La cantidad
    impresa ya es la efectiva: la nota dice de dónde sale."""
    d = float(desperdicio or 0)
    return f"desp. {d:g} %" if d else ''


def admite_desperdicio(tipo, unidad, sub_partida_id=None) -> bool:
    """¿Puede llevar % de desperdicio esta línea del ACU? MAT y SC con
    cantidad propia; no MO ni EQ, ni un %, ni una sub-partida."""
    return (tipo not in ('MO', 'EQ')
            and not (unidad or '').strip().startswith('%')
            and not sub_partida_id)


def _desp_item(it) -> float:
    """`desperdicio` de una fila (dict o sqlite3.Row); 0 si no viene."""
    try:
        return it['desperdicio'] or 0
    except (KeyError, IndexError):
        return 0


def _tipo_item(it) -> str | None:
    """`tipo` de una fila de ACU, sea dict o sqlite3.Row (que no tiene .get)."""
    try:
        return it['tipo']
    except (KeyError, IndexError):
        return None


# ── Derivación de cantidad desde la cuadrilla (reglas canónicas peruanas) ──
# Únicas funciones de verdad para decidir si la cantidad de un insumo se deriva
# de la cuadrilla. Hasta 2026-08-29 vivían TRES veces —acá, en
# views/proyecto_view.py y en views/recurso_selector_dialog.py— con un comentario
# que pedía «mantener en sync» a mano. Ahora las vistas las importan de acá con
# su nombre local (`_recurso_por_hora`, `_es_por_hora`, …). No volver a copiarlas:
# es la regla que decide la cantidad de MO de TODO el presupuesto.

def recurso_por_hora(tipo, unidad) -> bool:
    """True si la cantidad se deriva de la cuadrilla: MO y equipo por hora
    (hh/hm/he). Fórmula: cant = cuadrilla / rendimiento × jornada.

    `he` (hora-equipo) faltaba en el vocabulario y NO es teórica: son 12
    equipos de la biblioteca del seed, que quedaban con la cantidad directa
    mientras el mismo equipo en `hm` la derivaba (reporte de David Ramos,
    5 sep 2026). Se le quita el punto final por la misma razón que a
    `recurso_por_dia`: «hh.» y «hh» son la misma unidad.

    La unidad manda por sí sola, sin mirar el tipo — igual que ya pasaba con
    `hh`/`hm`: un insumo medido en horas es mano de obra o equipo, esté como
    esté clasificado.
    """
    u = (unidad or '').strip().rstrip('.').lower()
    return (tipo == 'MO'
            or u in ('hh', 'hm', 'he', 'h-h', 'h-m', 'h-e', 'jph', 'jh')
            or 'hora' in u)


def cuadrilla_reporte(tipo, unidad, cuadrilla):
    """Cuadrilla que se IMPRIME en un reporte de ACU, o None si la celda va
    en blanco.

    Solo la llevan los insumos cuya cantidad se deriva de ella (MO y equipo
    por hora o por día, ver `recurso_por_hora` / `recurso_por_dia`) y solo si
    vale algo: un material, un subcontrato o una subpartida no tienen
    cuadrilla, y las herramientas manuales en %MO tampoco. Antes el PDF y el
    Excel escribían «0.0000» en todas esas filas, que se leía como un dato
    (reporte de David Ramos, 9 sep 2026). La pantalla pintaba la celda en
    gris pero CON el «0.000» encima; desde el 15 sep 2026 (segundo reporte
    de David) `proyecto_view._texto_cuadrilla` la deja vacía cuando no se
    edita.
    """
    try:
        v = float(cuadrilla or 0)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    if not (recurso_por_dia(tipo, unidad) or recurso_por_hora(tipo, unidad)):
        return None
    return v


def recurso_por_dia(tipo, unidad) -> bool:
    """True si la cantidad se deriva de la cuadrilla SIN jornada: MO/EQ con
    unidad día/jor (el rendimiento ya es por día): cant = cuadrilla / rend."""
    u = (unidad or '').strip().rstrip('.').lower()
    return (tipo in ('MO', 'EQ')
            and u in ('día', 'dia', 'días', 'dias', 'jor', 'jornada'))


def partida_global(unidad) -> bool:
    """True si la PARTIDA es global (glb/est/serv): cantidad directa, sin
    cuadrilla/rendimiento (comportamiento PowerCost). «P.A.» (partida alzada)
    es la global de España: quien la usa en vez de gbl debe poder cambiarla
    sin que el cálculo cambie (issue #70)."""
    u = (unidad or '').strip().rstrip('.').lower()
    return u in ('glb', 'gbl', 'est', 'serv', 'p.a', 'pa')


# Palabras clave de acero en la descripción de una partida.
_ACERO_KEYS = ('ACERO', 'FIERRO', 'REFUERZO', 'CORRUGAD', 'VARILLA')


def es_partida_acero(descripcion, unidad) -> bool:
    """True si una partida (aún SIN planilla) es claramente de acero: unidad kg
    y descripción con ACERO/FIERRO/REFUERZO/CORRUGAD/VARILLA. Sirve para que una
    partida nueva de acero abra/aparezca directo en la planilla de acero (no en
    metrados normales). Único lugar de esta heurística — usado por la vista de
    proyecto y la Hoja de Metrados."""
    u = (unidad or '').strip().lower()
    if u not in ('kg', 'kg.', 'kgf', 'kg/m', 'kg/ml'):
        return False
    d = (descripcion or '').upper()
    return any(k in d for k in _ACERO_KEYS)


def partida_usa_acero(tiene_acero, tiene_met, flag, descripcion, unidad) -> bool:
    """¿Una partida usa la planilla de ACERO? Prioridad (único lugar de esta
    decisión):
      1. Tiene datos de acero        → sí
      2. Tiene datos de metrado normal → no
      3. flag explícito (`metrado_tipo`: 'acero'/'met', p.ej. clic derecho
         «Usar planilla de acero») → según el flag
      4. Heurística (kg + descripción de acero) → sí
      5. En cualquier otro caso → no (metrados normal)"""
    if tiene_acero:
        return True
    if tiene_met:
        return False
    if flag == 'acero':
        return True
    if flag == 'met':
        return False
    return es_partida_acero(descripcion, unidad)


# Orden de los insumos de UN ACU (alias `ai` = acu_items, `r` = recursos):
# por grupo MO → MAT → EQ → SC y, dentro del grupo, primero el orden manual
# (issue #12: ↑/↓ en el panel ACU) y después el de siempre (jerarquía de la
# MO, luego descripción). Un ACU que nadie reordenó tiene `orden` NULL en
# todas sus líneas y sale exactamente como antes. Lo usan get_acu_items y
# los dos reportes con SQL propio de exporter.
ORDEN_ACU_SQL = """CASE r.tipo WHEN 'MO' THEN 1 WHEN 'MAT' THEN 2
                                WHEN 'EQ' THEN 3 ELSE 4 END,
                    ai.orden IS NULL, ai.orden,
                    CASE WHEN r.tipo='MO' THEN mo_rank(r.descripcion) ELSE 0 END,
                    r.descripcion, ai.id"""


def _grupo_acu(tipo) -> int:
    """El grupo de ORDEN_ACU_SQL, en Python."""
    return {'MO': 1, 'MAT': 2, 'EQ': 3}.get(tipo, 4)


def mover_insumo_acu(conn, part_id: int, acu_item_id: int, paso: int) -> bool:
    """Sube (paso=-1) o baja (+1) un insumo DENTRO de su grupo del ACU y deja
    fijado el orden de todo el grupo. False si ya está en el borde o no
    existe (issue #12)."""
    filas = conn.execute(
        "SELECT ai.id, r.tipo FROM acu_items ai JOIN recursos r ON r.id = ai.recurso_id"
        " WHERE ai.partida_id = ? ORDER BY " + ORDEN_ACU_SQL, (part_id,)).fetchall()
    grupo_de = {f['id']: _grupo_acu(f['tipo']) for f in filas}
    if acu_item_id not in grupo_de:
        return False
    ids = [f['id'] for f in filas if grupo_de[f['id']] == grupo_de[acu_item_id]]
    i = ids.index(acu_item_id)
    j = i + (1 if paso > 0 else -1)
    if not 0 <= j < len(ids):
        return False
    ids[i], ids[j] = ids[j], ids[i]
    conn.executemany("UPDATE acu_items SET orden = ? WHERE id = ?",
                     [(n, x) for n, x in enumerate(ids)])
    from core.acu_vinculo import sincronizar       # el orden también se comparte
    sincronizar(conn, part_id)
    return True


def _orden_mo(desc) -> int:
    """Rango jerárquico de una mano de obra según el régimen de construcción
    civil (Perú): Capataz < Operario < Oficial < Peón < (otros: topógrafo,
    operador, controlador…). Devuelve 0..4. Insensible a may/min y acentos.

    Se usa para ordenar la MO por jerarquía (no alfabético) tanto en el panel
    ACU como en los reportes finales. Disponible en SQL como `mo_rank(desc)`.
    """
    d = (desc or '').lower()
    for a, b in (('á', 'a'), ('é', 'e'), ('í', 'i'),
                 ('ó', 'o'), ('ú', 'u'), ('ü', 'u')):
        d = d.replace(a, b)
    if 'capataz' in d:
        return 0
    if 'operario' in d:
        return 1
    if 'oficial' in d:
        return 2
    if 'peon' in d:
        return 3
    return 4


from core.config import DB_PATH  # path resuelto cross-platform por config

#: La interfaz lo pone para enterarse de cada guardado (Deshacer). Se llama
#: desde el hilo que guardó; solo si hubo cambios.
al_guardar = None


class _Conexion(sqlite3.Connection):
    _vistos = 0

    def _avisar(self):
        if self.total_changes != self._vistos:
            self._vistos = self.total_changes
            if al_guardar is not None:
                al_guardar()

    def commit(self):
        super().commit()
        self._avisar()

    def __exit__(self, *a):
        r = super().__exit__(*a)
        if a[0] is None:
            self._avisar()
        return r


def get_db():
    conn = sqlite3.connect(str(DB_PATH), factory=_Conexion)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Función escalar para ordenar mano de obra por jerarquía en SQL.
    conn.create_function("mo_rank", 1, _orden_mo, deterministic=True)
    return conn

# ── Sub-partidas (issue #23): vistas SQL ─────────────────────────────────────
# `partidas_ppto` = las partidas DEL PRESUPUESTO (sin las sub-partidas). Todo
#   listado por proyecto lee de acá; `partidas` a secas queda para buscar por
#   id y para escribir. Un solo filtro en vez de 60 `AND es_subanalisis=0`
#   (lo vigila tests/test_subpartidas.py).
# `acu_hojas` = los ACU con las sub-partidas ya abiertas en sus insumos, para
#   las consultas que multiplican `acu_items` por el metrado sin pasar por
#   `get_acu_hojas`. `factor` = cantidad de la sub-partida en el padre (1 en
#   una línea propia); `origen_id` = partida cuyo rendimiento manda.
_VISTAS_SUBPARTIDAS = (
    ('partidas_ppto',
     "SELECT * FROM partidas WHERE COALESCE(es_subanalisis, 0) = 0"),
    # `cantidad` es la EFECTIVA, con el desperdicio del insumo (issue #59).
    ('acu_hojas',
     """WITH RECURSIVE expansion(id, partida_id, recurso_id, cuadrilla,
                              cantidad, precio, orden, factor, origen_id,
                              linea_sub, sub_partida_id, camino) AS (
         SELECT ai.id, ai.partida_id, ai.recurso_id, ai.cuadrilla,
                ai.cantidad * (1 + COALESCE(ai.desperdicio,0)/100.0),
                ai.precio, ai.orden, 1.0, ai.partida_id, 0,
                ai.sub_partida_id, ',' || ai.partida_id || ','
         FROM acu_items ai
         UNION ALL
         SELECT h.id, e.partida_id, h.recurso_id, h.cuadrilla,
                h.cantidad * (1 + COALESCE(h.desperdicio,0)/100.0) * e.cantidad,
                h.precio, h.orden, e.cantidad, h.partida_id,
                CASE WHEN e.linea_sub=0 THEN e.id ELSE e.linea_sub END,
                h.sub_partida_id, e.camino || h.partida_id || ','
         FROM expansion e JOIN acu_items h ON h.partida_id=e.sub_partida_id
         WHERE INSTR(e.camino, ',' || h.partida_id || ',')=0
       )
       SELECT id, partida_id, recurso_id, cuadrilla, cantidad, precio,
              orden, factor, origen_id, linea_sub
       FROM expansion WHERE sub_partida_id IS NULL"""),
)


def crear_vistas_subpartidas(conn):
    for nombre, sql in _VISTAS_SUBPARTIDAS:
        conn.execute(f"DROP VIEW IF EXISTS {nombre}")
        conn.execute(f"CREATE VIEW {nombre} AS {sql}")


def init_db():
    conn = get_db()
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS proyectos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            cliente TEXT DEFAULT '',
            ubicacion TEXT DEFAULT '',
            sub_presupuesto TEXT DEFAULT '',
            costo_al TEXT DEFAULT '',
            plazo INTEGER DEFAULT 60,
            gf_pct REAL DEFAULT 10.0,
            utilidad_pct REAL DEFAULT 5.0,
            igv_pct REAL DEFAULT 18.0,
            grupo_analisis TEXT DEFAULT '',
            jornada_laboral REAL DEFAULT 8.0,
            moneda TEXT DEFAULT 'Soles',
            modalidad TEXT DEFAULT 'Contrata',
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS partidas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            item TEXT NOT NULL,
            descripcion TEXT NOT NULL,
            unidad TEXT DEFAULT '',
            metrado REAL DEFAULT 0,
            precio_unitario REAL DEFAULT 0,
            nivel INTEGER DEFAULT 1,
            es_titulo INTEGER DEFAULT 0,
            especificaciones TEXT DEFAULT '',
            rendimiento REAL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS recursos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            codigo TEXT DEFAULT '',
            descripcion TEXT NOT NULL,
            tipo TEXT NOT NULL,
            unidad TEXT DEFAULT '',
            precio REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS acu_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            partida_id INTEGER NOT NULL REFERENCES partidas(id) ON DELETE CASCADE,
            recurso_id INTEGER NOT NULL REFERENCES recursos(id),
            cuadrilla REAL DEFAULT 0,
            cantidad REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS configuracion (
            clave TEXT PRIMARY KEY,
            valor TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS sub_presupuestos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            nombre TEXT NOT NULL,
            orden INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS biblioteca_cu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            descripcion TEXT NOT NULL,
            unidad TEXT DEFAULT '',
            rendimiento REAL DEFAULT 1.0,
            costo_unitario REAL DEFAULT 0,
            grupo TEXT DEFAULT '',
            especificaciones TEXT DEFAULT '',
            usos INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS biblioteca_acu_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cu_id INTEGER NOT NULL REFERENCES biblioteca_cu(id) ON DELETE CASCADE,
            recurso_id INTEGER NOT NULL REFERENCES recursos(id) ON DELETE CASCADE,
            cuadrilla REAL DEFAULT 0,
            cantidad REAL DEFAULT 0,
            precio REAL
        );
        CREATE TABLE IF NOT EXISTS pie_presupuesto (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            rol TEXT NOT NULL,
            nombre TEXT DEFAULT '',
            cargo TEXT DEFAULT '',
            cip TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS metrados_detalle (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            partida_id INTEGER NOT NULL REFERENCES partidas(id) ON DELETE CASCADE,
            orden INTEGER DEFAULT 0,
            descripcion TEXT DEFAULT '',
            n_estructuras REAL,
            n_elementos REAL,
            largo REAL,
            ancho REAL,
            alto REAL,
            parcial REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS cronograma_partidas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            partida_id INTEGER NOT NULL REFERENCES partidas(id) ON DELETE CASCADE UNIQUE,
            duracion INTEGER DEFAULT 1,
            inicio_dia INTEGER DEFAULT 1,
            predecesoras TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS spec_imagenes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            partida_id INTEGER NOT NULL REFERENCES partidas(id) ON DELETE CASCADE,
            orden INTEGER DEFAULT 0,
            filename TEXT NOT NULL,
            caption TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS gastos_generales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            rubro TEXT DEFAULT 'GG',
            tipo TEXT DEFAULT 'item',
            descripcion TEXT DEFAULT '',
            unidad TEXT DEFAULT 'MES',
            n_personas REAL DEFAULT 1,
            tiempo REAL DEFAULT 1,
            pct_participacion REAL DEFAULT 100,
            precio REAL DEFAULT 0,
            orden INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS pie_rubros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            codigo TEXT NOT NULL,
            nombre TEXT NOT NULL,
            pct REAL DEFAULT 0,
            activo INTEGER DEFAULT 1,
            orden INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            username TEXT,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            rol TEXT DEFAULT 'usuario',
            activo INTEGER DEFAULT 1,
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        -- Art. 4 del D.S. 011-79-VC: «cada obra podrá tener hasta un máximo de
        -- cuatro (4) fórmulas polinómicas. En caso que en un contrato existan
        -- obras de diversa naturaleza, sólo podrá emplearse hasta ocho (8)», y
        -- el presupuesto se subdivide en tantas partes como fórmulas. Cada
        -- fórmula cubre uno o más subpresupuestos.
        CREATE TABLE IF NOT EXISTS formulas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            numero INTEGER NOT NULL DEFAULT 1,
            nombre TEXT DEFAULT '',
            UNIQUE(proyecto_id, numero)
        );
        CREATE TABLE IF NOT EXISTS formula_subpresupuestos (
            formula_id INTEGER NOT NULL REFERENCES formulas(id) ON DELETE CASCADE,
            sub_presupuesto_id INTEGER,
            PRIMARY KEY (formula_id, sub_presupuesto_id)
        );
        CREATE TABLE IF NOT EXISTS formula_monomios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            formula_id INTEGER DEFAULT NULL,
            orden INTEGER DEFAULT 0,
            simbolo TEXT DEFAULT 'A',
            descripcion TEXT DEFAULT '',
            indice_inei TEXT DEFAULT '',
            coeficiente REAL DEFAULT 0
        );
        -- Composición de cada monomio: qué índices unificados lo forman y con
        -- cuánto monto. Se enlaza por `orden` porque `guardar_monomios` borra y
        -- reinserta los monomios enteros, así que sus ids no son estables.
        CREATE TABLE IF NOT EXISTS formula_monomio_iu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            formula_id INTEGER DEFAULT NULL,
            orden INTEGER NOT NULL DEFAULT 0,
            indice_inei TEXT NOT NULL,
            monto REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS acero_detalle (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            partida_id INTEGER NOT NULL REFERENCES partidas(id) ON DELETE CASCADE,
            orden INTEGER DEFAULT 0,
            descripcion TEXT DEFAULT '',
            diametro TEXT DEFAULT '',
            n_veces REAL,
            n_elementos REAL,
            longitud REAL,
            kg_ml REAL,
            parcial REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS tuxia_memos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER REFERENCES proyectos(id) ON DELETE CASCADE,
            texto TEXT NOT NULL,
            fecha TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS tuxia_memoria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER REFERENCES proyectos(id) ON DELETE CASCADE,
            texto TEXT NOT NULL DEFAULT '',
            fecha_modif TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS dashboard_tot_cache (
            proyecto_id INTEGER PRIMARY KEY REFERENCES proyectos(id) ON DELETE CASCADE,
            modificado_en TEXT,
            total REAL
        );
        CREATE TABLE IF NOT EXISTS portafolios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL UNIQUE,
            color TEXT DEFAULT '#667885',
            descripcion TEXT DEFAULT '',
            orden INTEGER DEFAULT 0,
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        -- Los índices unificados viven en DOS series que no se pueden mezclar:
        -- la base Julio 1992 = 100 (6 áreas) y la base Diciembre 2025 = 100
        -- (13 áreas), que fijó la RJ 016-2026-INEI. El mismo código significa
        -- cosas distintas en cada una —el 21 era «Cemento Portland Tipo I» y
        -- ahora es «Cemento Portland e hidráulico», que absorbió el 22 y el
        -- 23—, así que la serie forma parte de la clave.
        CREATE TABLE IF NOT EXISTS indices_inei (
            codigo TEXT NOT NULL,
            serie TEXT NOT NULL DEFAULT '1992',
            nombre TEXT NOT NULL,
            activo INTEGER DEFAULT 1,
            PRIMARY KEY (codigo, serie)
        );
        CREATE TABLE IF NOT EXISTS indices_inei_areas (
            codigo TEXT NOT NULL,
            serie TEXT NOT NULL DEFAULT '1992',
            nombre TEXT NOT NULL,
            orden INTEGER DEFAULT 0,
            PRIMARY KEY (codigo, serie)
        );
        CREATE TABLE IF NOT EXISTS indices_inei_valores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            codigo TEXT NOT NULL,
            serie TEXT NOT NULL DEFAULT '1992',
            anio INTEGER NOT NULL,
            mes INTEGER NOT NULL,
            area TEXT DEFAULT '01',
            valor REAL NOT NULL,
            UNIQUE(codigo, serie, anio, mes, area)
        );
        CREATE TABLE IF NOT EXISTS formula_periodos (
            proyecto_id INTEGER PRIMARY KEY REFERENCES proyectos(id) ON DELETE CASCADE,
            oferta_anio INTEGER,
            oferta_mes INTEGER,
            reajuste_anio INTEGER,
            reajuste_mes INTEGER,
            area_inei TEXT DEFAULT '01'
        );
        CREATE TABLE IF NOT EXISTS pie_plantillas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL UNIQUE,
            items_json TEXT NOT NULL DEFAULT '[]',
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        -- Control de Obra · Fase 1: valorizaciones de avance. La cabecera es el
        -- período; el detalle guarda SOLO el metrado ejecutado por partida
        -- (todo lo demás —valor, anterior, acumulado, %, saldo— se deriva).
        CREATE TABLE IF NOT EXISTS valorizaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            numero INTEGER NOT NULL,
            periodo_desde TEXT DEFAULT '',
            periodo_hasta TEXT DEFAULT '',
            estado TEXT DEFAULT 'abierta',
            notas TEXT DEFAULT '',
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS valorizacion_detalle (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            valorizacion_id INTEGER NOT NULL REFERENCES valorizaciones(id) ON DELETE CASCADE,
            partida_id INTEGER NOT NULL REFERENCES partidas(id) ON DELETE CASCADE,
            metrado_periodo REAL DEFAULT 0,
            UNIQUE(valorizacion_id, partida_id)
        );
        -- Control de Obra · Fase A: parte diario / cuaderno de obra. El metrado
        -- ejecutado por día se acumula (push) hacia el metrado_periodo de la
        -- valorización cuyo período contiene la fecha. Modelo MIXTO: si una
        -- partida no tiene partes, su metrado del mes se sigue tecleando a mano.
        CREATE TABLE IF NOT EXISTS parte_diario (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            fecha TEXT NOT NULL,
            observaciones TEXT DEFAULT '',
            estado TEXT DEFAULT 'abierto',
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(proyecto_id, fecha)
        );
        CREATE TABLE IF NOT EXISTS parte_diario_metrado (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            parte_id INTEGER NOT NULL REFERENCES parte_diario(id) ON DELETE CASCADE,
            partida_id INTEGER NOT NULL REFERENCES partidas(id) ON DELETE CASCADE,
            metrado_dia REAL DEFAULT 0,
            UNIQUE(parte_id, partida_id)
        );
        -- Planilla de metrados POR DÍA (misma estructura que metrados_detalle):
        -- el metrado del día de una partida = Σ parcial de sus filas aquí.
        CREATE TABLE IF NOT EXISTS parte_diario_metrado_detalle (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            parte_id INTEGER NOT NULL REFERENCES parte_diario(id) ON DELETE CASCADE,
            partida_id INTEGER NOT NULL REFERENCES partidas(id) ON DELETE CASCADE,
            orden INTEGER DEFAULT 0,
            descripcion TEXT DEFAULT '',
            n_estructuras REAL,
            n_elementos REAL,
            area REAL,
            largo REAL,
            ancho REAL,
            alto REAL,
            parcial REAL DEFAULT 0
        );
        -- Recursos del día (Fase B): clase 'mo' = mano de obra (personas) ·
        -- 'insumo' = materiales/equipo usados. recurso_id opcional (puede ser una
        -- entrada manual); se guarda snapshot de descripcion/unidad.
        CREATE TABLE IF NOT EXISTS parte_diario_recurso (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            parte_id INTEGER NOT NULL REFERENCES parte_diario(id) ON DELETE CASCADE,
            clase TEXT NOT NULL,
            recurso_id INTEGER,
            descripcion TEXT DEFAULT '',
            unidad TEXT DEFAULT '',
            cantidad REAL DEFAULT 0,
            orden INTEGER DEFAULT 0
        );
        -- Control de Obra · Requerimientos (sobre todo AD): documentos numerados
        -- (Req N°1, N°2…) con los insumos solicitados. Lo requerido (acumulado)
        -- se compara contra lo presupuestado (ACU × metrados). recurso_id opcional
        -- (extras no presupuestados). tipo: 'mat'|'eq'|'sc'.
        CREATE TABLE IF NOT EXISTS requerimientos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            numero INTEGER NOT NULL,
            fecha TEXT DEFAULT '',
            notas TEXT DEFAULT '',
            estado TEXT DEFAULT 'abierto',
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS requerimiento_detalle (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            requerimiento_id INTEGER NOT NULL REFERENCES requerimientos(id) ON DELETE CASCADE,
            tipo TEXT NOT NULL,
            recurso_id INTEGER,
            descripcion TEXT DEFAULT '',
            unidad TEXT DEFAULT '',
            cantidad REAL DEFAULT 0,
            orden INTEGER DEFAULT 0
        );
        -- Control de Obra · Almacén: ingresos (entradas) de materiales al almacén
        -- de obra, por fecha. El material puede llegar en varias entregas/días.
        -- Kárdex: Entradas (esta tabla) − Salidas (parte_diario_recurso) = Stock.
        CREATE TABLE IF NOT EXISTS almacen_ingreso (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            recurso_id INTEGER,
            descripcion TEXT DEFAULT '',
            unidad TEXT DEFAULT '',
            fecha TEXT DEFAULT '',
            cantidad REAL DEFAULT 0,
            observacion TEXT DEFAULT '',
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        -- Control de Obra · Curva S — overrides manuales por período: % meta
        -- reprogramado (pct), % programado editado (pct_prog) y etiqueta del
        -- período (label). period_days distingue base: 7 semana · 30 mes rodante
        -- · 31 fin de mes calendario. Cualquier columna NULL = usar el derivado.
        CREATE TABLE IF NOT EXISTS curva_reprogramada (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proyecto_id INTEGER NOT NULL REFERENCES proyectos(id) ON DELETE CASCADE,
            period_days INTEGER NOT NULL,
            periodo_idx INTEGER NOT NULL,
            pct REAL,
            pct_prog REAL,
            pct_real REAL,
            label TEXT,
            UNIQUE(proyecto_id, period_days, periodo_idx)
        );
    ''')
    from core.bim_modelo import TABLAS_SQL as _bim_sql
    conn.executescript(_bim_sql)
    from core.titulos import TABLA_SQL as _titulos_sql
    conn.executescript(_titulos_sql)
    # Categorías con FSR y cuadrillas de México (issue #76): tablas nuevas,
    # CREATE IF NOT EXISTS, así que la migración es idempotente.
    from core.cuadrillas import TABLAS_SQL as _cuadrillas_sql
    conn.executescript(_cuadrillas_sql)
    conn.commit()
    # Migración: agregar columnas nuevas si no existen (SQLite no soporta IF NOT EXISTS en ALTER)
    for col, ddl in [
        ('grupo_analisis',  "ALTER TABLE proyectos ADD COLUMN grupo_analisis TEXT DEFAULT ''"),
        ('jornada_laboral', "ALTER TABLE proyectos ADD COLUMN jornada_laboral REAL DEFAULT 8.0"),
        ('moneda',          "ALTER TABLE proyectos ADD COLUMN moneda TEXT DEFAULT 'Soles'"),
        ('modalidad',       "ALTER TABLE proyectos ADD COLUMN modalidad TEXT DEFAULT 'Contrata'"),
        ('grupo',           "ALTER TABLE partidas ADD COLUMN grupo TEXT DEFAULT ''"),
        ('es_hito',         "ALTER TABLE cronograma_partidas ADD COLUMN es_hito INTEGER DEFAULT 0"),
        ('segmentos',       "ALTER TABLE cronograma_partidas ADD COLUMN segmentos TEXT DEFAULT ''"),
        ('rubro',    "ALTER TABLE gastos_generales ADD COLUMN rubro TEXT DEFAULT 'GG'"),
        ('tipo_rub',    "ALTER TABLE pie_rubros ADD COLUMN tipo TEXT DEFAULT 'rubro'"),
        ('usuario_id',  "ALTER TABLE proyectos ADD COLUMN usuario_id INTEGER REFERENCES usuarios(id)"),
        ('username',    "ALTER TABLE usuarios ADD COLUMN username TEXT"),
        ('favorito',    "ALTER TABLE proyectos ADD COLUMN favorito INTEGER DEFAULT 0"),
        ('indice_inei', "ALTER TABLE recursos ADD COLUMN indice_inei TEXT DEFAULT ''"),
        ('estado',      "ALTER TABLE proyectos ADD COLUMN estado TEXT DEFAULT 'elaboracion'"),
        ('mostrar_pct', "ALTER TABLE pie_rubros ADD COLUMN mostrar_pct INTEGER DEFAULT 1"),
        ('area_met',    "ALTER TABLE metrados_detalle ADD COLUMN area REAL"),
        ('n_estr_acero',"ALTER TABLE acero_detalle ADD COLUMN n_estructuras REAL"),
        ('precio_acu',        "ALTER TABLE acu_items ADD COLUMN precio REAL"),
        # Orden manual dentro de su grupo MO/MAT/EQ/SC (issue #12). NULL = el
        # de siempre (jerarquía de MO, luego descripción).
        ('acu_orden',         "ALTER TABLE acu_items ADD COLUMN orden INTEGER"),
        # Sub-partidas (issue #23): una partida que no está en el presupuesto y
        # entra como línea SC en el ACU de otras. Ver `core/subpartidas.py`.
        ('es_subanalisis', "ALTER TABLE partidas ADD COLUMN es_subanalisis INTEGER DEFAULT 0"),
        ('sub_partida_id', "ALTER TABLE acu_items ADD COLUMN sub_partida_id INTEGER REFERENCES partidas(id)"),
        ('sub_presupuesto_id', "ALTER TABLE partidas ADD COLUMN sub_presupuesto_id INTEGER REFERENCES sub_presupuestos(id) ON DELETE SET NULL"),
        ('portafolio_id', "ALTER TABLE proyectos ADD COLUMN portafolio_id INTEGER REFERENCES portafolios(id) ON DELETE SET NULL"),
        ('fecha_inicio',  "ALTER TABLE proyectos ADD COLUMN fecha_inicio TEXT DEFAULT ''"),
        ('feriados',      "ALTER TABLE proyectos ADD COLUMN feriados TEXT DEFAULT ''"),
        ('salta_no_lab',  "ALTER TABLE proyectos ADD COLUMN salta_no_laborables INTEGER DEFAULT 1"),
        ('cron_color',    "ALTER TABLE cronograma_partidas ADD COLUMN color TEXT DEFAULT ''"),
        ('notas',         "ALTER TABLE proyectos ADD COLUMN notas TEXT DEFAULT ''"),
        ('modificado_en', "ALTER TABLE proyectos ADD COLUMN modificado_en TIMESTAMP"),
        ('cantidad_gg',   "ALTER TABLE gastos_generales ADD COLUMN cantidad REAL"),
        ('memoria_desc',  "ALTER TABLE proyectos ADD COLUMN memoria_descriptiva TEXT DEFAULT ''"),
        ('latitud',       "ALTER TABLE proyectos ADD COLUMN latitud REAL"),
        ('longitud',      "ALTER TABLE proyectos ADD COLUMN longitud REAL"),
        ('altitud',       "ALTER TABLE proyectos ADD COLUMN altitud REAL"),
        ('bib_precio',    "ALTER TABLE biblioteca_acu_items ADD COLUMN precio REAL"),
        # % de desperdicio por insumo (issue #59): ver `cantidad_efectiva`.
        ('desperdicio',     "ALTER TABLE acu_items ADD COLUMN desperdicio REAL DEFAULT 0"),
        ('bib_desperdicio', "ALTER TABLE biblioteca_acu_items ADD COLUMN desperdicio REAL DEFAULT 0"),
        ('metrado_tipo',  "ALTER TABLE partidas ADD COLUMN metrado_tipo TEXT"),
        ('vd_origen',     "ALTER TABLE valorizacion_detalle ADD COLUMN origen TEXT DEFAULT 'manual'"),
        ('req_categoria', "ALTER TABLE requerimientos ADD COLUMN categoria TEXT DEFAULT ''"),
        ('req_tipo',      "ALTER TABLE requerimientos ADD COLUMN tipo TEXT DEFAULT ''"),
        ('req_tdr',       "ALTER TABLE requerimientos ADD COLUMN tdr TEXT DEFAULT ''"),
        ('req_tdr_datos', "ALTER TABLE requerimientos ADD COLUMN tdr_datos TEXT DEFAULT ''"),
        # Fichas técnicas adjuntas al requerimiento: JSON [{nombre, ruta}, …].
        ('req_adjuntos',  "ALTER TABLE requerimientos ADD COLUMN adjuntos TEXT DEFAULT ''"),
        # Fichas técnicas de la especificación de la partida (mismo formato).
        ('part_spec_adj', "ALTER TABLE partidas ADD COLUMN spec_adjuntos TEXT DEFAULT ''"),
        ('rec_categoria', "ALTER TABLE recursos ADD COLUMN categoria TEXT DEFAULT ''"),
        ('curva_prog_ov', "ALTER TABLE curva_reprogramada ADD COLUMN pct_prog REAL"),
        ('curva_real_ov', "ALTER TABLE curva_reprogramada ADD COLUMN pct_real REAL"),
        ('curva_label_ov', "ALTER TABLE curva_reprogramada ADD COLUMN label TEXT"),
        # Color «post-it» de la card del dashboard (hex). Vacío = hereda el
        # color de su portafolio; ver utils.theme.color_postit.
        ('proy_color',    "ALTER TABLE proyectos ADD COLUMN color TEXT DEFAULT ''"),
        # Pie: separador destacado como total y nombre del total final (issue #34).
        ('pie_destacado', "ALTER TABLE pie_rubros ADD COLUMN destacado INTEGER DEFAULT 0"),
        ('total_nombre',  "ALTER TABLE proyectos ADD COLUMN total_nombre TEXT DEFAULT ''"),
        # Gantt: títulos contraídos en pantalla, ids separados por comas (#33).
        ('gantt_plegado', "ALTER TABLE proyectos ADD COLUMN gantt_plegado TEXT DEFAULT ''"),
        # Tema de los reportes: '' = el de todos los proyectos, '-' = de fábrica.
        ('tema_reporte', "ALTER TABLE proyectos ADD COLUMN tema_reporte TEXT DEFAULT ''"),
        # Ajustes de los complementos en el proyecto: JSON {id: {clave: valor}}.
        ('compl_ajustes', "ALTER TABLE proyectos ADD COLUMN complementos_ajustes TEXT DEFAULT ''"),
        # Hash del código de recuperación de la cuenta (issue #32).
        ('usr_recuperacion', "ALTER TABLE usuarios ADD COLUMN recuperacion_hash TEXT DEFAULT ''"),
        # Corte de los meses en los cronogramas: '' = 30 días desde el inicio,
        # 'cal' = fin de mes calendario (issue #52).
        ('corte_mes',     "ALTER TABLE proyectos ADD COLUMN corte_mes TEXT DEFAULT ''"),
        # Art. 4: varias fórmulas polinómicas por obra.
        ('fm_formula_id',  "ALTER TABLE formula_monomios ADD COLUMN formula_id INTEGER"),
        ('fmiu_formula_id',"ALTER TABLE formula_monomio_iu ADD COLUMN formula_id INTEGER"),
        # `formula_periodos` NO lleva formula_id: la fecha del presupuesto base,
        # la del reajuste y el área geográfica son de la OBRA, y todas sus
        # fórmulas comparten las mismas.
        # Separador de PowerCost: línea debajo de la fila en el árbol y en el
        # PDF del presupuesto. '' = ninguna; 'simple' | 'gruesa' | 'doble'.
        # Es un atributo de la fila, NO una fila nueva: así no toca la
        # numeración, los totales, las exportaciones ni los importadores.
        ('part_separador', "ALTER TABLE partidas ADD COLUMN separador TEXT DEFAULT ''"),
        # ACU vinculado (issue #45): mismo valor en el mismo proyecto = las
        # partidas comparten insumos y rendimiento. Ver `core/acu_vinculo.py`.
        ('acu_vinculo', "ALTER TABLE partidas ADD COLUMN acu_vinculo INTEGER"),
        # Quién administra la obra, que no siempre es el cliente (issue #63).
        # Texto libre; el Dashboard filtra por él.
        ('proy_administrador', "ALTER TABLE proyectos ADD COLUMN administrador TEXT DEFAULT ''"),
        # Proveedor del insumo, para separar las compras (issue #60).
        ('rec_proveedor', "ALTER TABLE recursos ADD COLUMN proveedor TEXT DEFAULT ''"),
        # PU de la partida al cerrar la valorización: lo cerrado no cambia
        # aunque después se reajuste el presupuesto. NULL = abierta.
        ('vd_pu_cerrado', "ALTER TABLE valorizacion_detalle ADD COLUMN pu_cerrado REAL"),
        # Repartir el valorizado por días laborables (1) o calendario (0).
        ('reparto_laborable', "ALTER TABLE proyectos ADD COLUMN reparto_laborable INTEGER DEFAULT 0"),
    ]:
        try:
            conn.execute(ddl)
            conn.commit()
        except Exception:
            pass  # columna ya existe
    # ── Series de índices unificados (RJ 016-2026-INEI) ──────────────────
    # Las tres tablas de índices nacieron sin columna `serie` porque solo
    # existía la base Julio 1992. Con la base Diciembre 2025 el mismo código
    # significa otra cosa, así que la serie entra en la clave primaria — y eso
    # obliga a reconstruir las tablas, no basta un ALTER. Lo que había es de la
    # serie 1992 por definición: es la única que existía cuando se guardó.
    try:
        cols = [c[1] for c in conn.execute("PRAGMA table_info(indices_inei)")]
        if cols and 'serie' not in cols:
            conn.executescript("""
                ALTER TABLE indices_inei        RENAME TO _inei_old;
                ALTER TABLE indices_inei_areas  RENAME TO _inei_areas_old;
                ALTER TABLE indices_inei_valores RENAME TO _inei_val_old;

                CREATE TABLE indices_inei (
                    codigo TEXT NOT NULL,
                    serie TEXT NOT NULL DEFAULT '1992',
                    nombre TEXT NOT NULL,
                    activo INTEGER DEFAULT 1,
                    PRIMARY KEY (codigo, serie)
                );
                CREATE TABLE indices_inei_areas (
                    codigo TEXT NOT NULL,
                    serie TEXT NOT NULL DEFAULT '1992',
                    nombre TEXT NOT NULL,
                    orden INTEGER DEFAULT 0,
                    PRIMARY KEY (codigo, serie)
                );
                CREATE TABLE indices_inei_valores (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    codigo TEXT NOT NULL,
                    serie TEXT NOT NULL DEFAULT '1992',
                    anio INTEGER NOT NULL,
                    mes INTEGER NOT NULL,
                    area TEXT DEFAULT '01',
                    valor REAL NOT NULL,
                    UNIQUE(codigo, serie, anio, mes, area)
                );

                INSERT INTO indices_inei (codigo, serie, nombre, activo)
                    SELECT codigo, '1992', nombre, activo FROM _inei_old;
                INSERT INTO indices_inei_areas (codigo, serie, nombre, orden)
                    SELECT codigo, '1992', nombre, orden FROM _inei_areas_old;
                INSERT INTO indices_inei_valores (codigo, serie, anio, mes, area, valor)
                    SELECT codigo, '1992', anio, mes, area, valor FROM _inei_val_old;

                DROP TABLE _inei_old;
                DROP TABLE _inei_areas_old;
                DROP TABLE _inei_val_old;
            """)
            conn.commit()
    except Exception:
        pass

    # ── Unificación de los datos de empresa (una sola vez) ───────────────
    # «Configuración → Datos de empresa» guardaba `empresa_*` y los reportes
    # leen `rep_*`: dos verdades, y borrar el logo en una no lo quitaba de la
    # otra. Se copia lo configurado a `rep_*` (sin pisar lo que ya hubiera) y
    # se BORRAN las viejas — dejarlas como fallback resucitaría el logo al
    # quitarlo.
    try:
        ya = conn.execute(
            "SELECT 1 FROM configuracion WHERE clave='empresa_unificada'"
        ).fetchone()
        if not ya:
            from core.pdf_reports import LEGACY_EMPRESA
            for nuevo, viejo in LEGACY_EMPRESA.items():
                r_old = conn.execute(
                    "SELECT valor FROM configuracion WHERE clave=?", (viejo,)
                ).fetchone()
                val = (r_old['valor'] or '').strip() if r_old else ''
                if val:
                    r_new = conn.execute(
                        "SELECT valor FROM configuracion WHERE clave=?", (nuevo,)
                    ).fetchone()
                    if not (r_new and (r_new['valor'] or '').strip()):
                        conn.execute(
                            "INSERT OR REPLACE INTO configuracion (clave, valor)"
                            " VALUES (?, ?)", (nuevo, val))
                conn.execute("DELETE FROM configuracion WHERE clave=?", (viejo,))
            conn.execute(
                "INSERT OR REPLACE INTO configuracion (clave, valor)"
                " VALUES ('empresa_unificada', '1')")
            conn.commit()
    except Exception:
        pass

    # Biblioteca: refrescar el costo unitario de los CU cuyo overhead cambió de
    # base al reconocerse `%mt` y `%eq` (antes caían en MO). Sin esto la lista
    # muestra un número y al insertar el CU en un proyecto sale otro. Solo toca
    # los CU que llevan una de esas dos unidades — el resto no se recalcula, que
    # podría pisar un costo tecleado a mano. One-shot con bandera.
    try:
        ya = conn.execute(
            "SELECT 1 FROM configuracion WHERE clave='overhead_mt_eq'"
        ).fetchone()
        if not ya:
            afectados = [r['id'] for r in conn.execute(
                """SELECT DISTINCT cu.id FROM biblioteca_cu cu
                   JOIN biblioteca_acu_items ai ON ai.cu_id = cu.id
                   JOIN recursos r ON r.id = ai.recurso_id
                   WHERE LOWER(COALESCE(r.unidad,'')) LIKE '%mt%'
                      OR LOWER(COALESCE(r.unidad,'')) LIKE '%eq%'""")]
            for cu_id in afectados:
                items = [dict(x) for x in conn.execute(
                    """SELECT ai.cantidad, ai.desperdicio,
                              COALESCE(ai.precio, r.precio, 0) AS precio,
                              r.unidad, r.tipo
                       FROM biblioteca_acu_items ai
                       JOIN recursos r ON r.id = ai.recurso_id
                       WHERE ai.cu_id=?""", (cu_id,))]
                if items:
                    conn.execute("UPDATE biblioteca_cu SET costo_unitario=? WHERE id=?",
                                 (_pu_desde_items(items), cu_id))
            conn.execute("INSERT OR REPLACE INTO configuracion (clave, valor)"
                         " VALUES ('overhead_mt_eq', '1')")
            conn.commit()
    except Exception:
        pass

    try:
        conn.execute("UPDATE proyectos SET modificado_en = creado_en WHERE modificado_en IS NULL")
        conn.commit()
    except Exception:
        pass
    # parte_diario_recurso: recrear si quedó el esquema viejo (Fase A, sin
    # 'descripcion'). La tabla aún no se usaba, así que el DROP no pierde datos.
    try:
        _cols = [r[1] for r in conn.execute(
            "PRAGMA table_info(parte_diario_recurso)").fetchall()]
        if _cols and 'descripcion' not in _cols:
            conn.execute("DROP TABLE parte_diario_recurso")
            conn.execute("""
                CREATE TABLE parte_diario_recurso (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    parte_id INTEGER NOT NULL REFERENCES parte_diario(id) ON DELETE CASCADE,
                    clase TEXT NOT NULL,
                    recurso_id INTEGER,
                    descripcion TEXT DEFAULT '',
                    unidad TEXT DEFAULT '',
                    cantidad REAL DEFAULT 0,
                    orden INTEGER DEFAULT 0
                )""")
            conn.commit()
    except Exception:
        pass
    # gemini-2.0-flash quedó sin cuota gratuita (429 limit:0). Migrar el viejo
    # default al modelo que sí tiene free tier. Solo afecta a quien tenía guardado
    # exactamente ese valor (el default anterior); no toca otras elecciones.
    try:
        conn.execute(
            "UPDATE configuracion SET valor='gemini-2.5-flash' "
            "WHERE clave='gemini_modelo' AND valor='gemini-2.0-flash'"
        )
        conn.commit()
    except Exception:
        pass
    # Poblar gastos_generales.cantidad desde el modelo viejo (n_personas × tiempo)
    # para filas existentes. No destructivo: n_personas/tiempo se conservan.
    try:
        conn.execute(
            "UPDATE gastos_generales SET cantidad = COALESCE(n_personas,0)*COALESCE(tiempo,1) "
            "WHERE cantidad IS NULL AND tipo='item' "
            "AND (n_personas IS NOT NULL OR tiempo IS NOT NULL)"
        )
        conn.commit()
    except Exception:
        pass

    # Poblar acu_items.precio desde recursos para filas existentes (migración única)
    try:
        conn.execute(
            """UPDATE acu_items SET precio = (SELECT r.precio FROM recursos r WHERE r.id = acu_items.recurso_id)
               WHERE precio IS NULL"""
        )
        conn.commit()
    except Exception:
        pass

    # Insertar configuración de decimales si no existe.
    # decimales_metrado hereda el valor que el usuario ya tenía en
    # decimales_presupuesto (antes una sola clave controlaba ambos).
    try:
        conn.execute("INSERT OR IGNORE INTO configuracion (clave, valor) VALUES ('decimales_presupuesto', '2')")
        conn.execute(
            """INSERT OR IGNORE INTO configuracion (clave, valor)
               SELECT 'decimales_metrado', valor FROM configuracion WHERE clave='decimales_presupuesto'"""
        )
        conn.execute("INSERT OR IGNORE INTO configuracion (clave, valor) VALUES ('decimales_cantidad_acu', '4')")
        # Un ajuste por tipo (issue #2): heredan el valor único de antes.
        for _t in ('mo', 'mat', 'eq', 'sc'):
            conn.execute(
                """INSERT OR IGNORE INTO configuracion (clave, valor)
                   SELECT ?, valor FROM configuracion WHERE clave='decimales_cantidad_acu'""",
                (f'decimales_cantidad_{_t}',))
        conn.commit()
    except Exception:
        pass

    # Cargar decimales en las variables globales
    for clave, setter in (('decimales_presupuesto', set_decimales_ppto),
                          ('decimales_metrado', set_decimales_metrado),
                          ('decimales_cantidad_mo',  lambda n: set_decimales_cant_acu(n, 'MO')),
                          ('decimales_cantidad_mat', lambda n: set_decimales_cant_acu(n, 'MAT')),
                          ('decimales_cantidad_eq',  lambda n: set_decimales_cant_acu(n, 'EQ')),
                          ('decimales_cantidad_sc',  lambda n: set_decimales_cant_acu(n, 'SC'))):
        try:
            row = conn.execute("SELECT valor FROM configuracion WHERE clave=?", (clave,)).fetchone()
            if row:
                setter(int(row['valor']))
        except Exception:
            pass

    crear_vistas_subpartidas(conn)

    # ── Trigger: actualizar modificado_en automáticamente ────────────────
    for trg in [
        """CREATE TRIGGER IF NOT EXISTS trg_proy_upd AFTER UPDATE ON proyectos WHEN NEW.modificado_en IS OLD.modificado_en OR NEW.modificado_en IS NULL
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP WHERE id=NEW.id; END""",
        """CREATE TRIGGER IF NOT EXISTS trg_part_ins AFTER INSERT ON partidas
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP WHERE id=NEW.proyecto_id; END""",
        """CREATE TRIGGER IF NOT EXISTS trg_part_upd AFTER UPDATE ON partidas
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP WHERE id=NEW.proyecto_id; END""",
        """CREATE TRIGGER IF NOT EXISTS trg_part_del AFTER DELETE ON partidas
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP WHERE id=OLD.proyecto_id; END""",
        """CREATE TRIGGER IF NOT EXISTS trg_acu_ins AFTER INSERT ON acu_items
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP
             WHERE id=(SELECT proyecto_id FROM partidas WHERE id=NEW.partida_id); END""",
        """CREATE TRIGGER IF NOT EXISTS trg_acu_upd AFTER UPDATE ON acu_items
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP
             WHERE id=(SELECT proyecto_id FROM partidas WHERE id=NEW.partida_id); END""",
        """CREATE TRIGGER IF NOT EXISTS trg_acu_del AFTER DELETE ON acu_items
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP
             WHERE id=(SELECT proyecto_id FROM partidas WHERE id=OLD.partida_id); END""",
        """CREATE TRIGGER IF NOT EXISTS trg_gg_ins AFTER INSERT ON gastos_generales
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP WHERE id=NEW.proyecto_id; END""",
        """CREATE TRIGGER IF NOT EXISTS trg_gg_upd AFTER UPDATE ON gastos_generales
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP WHERE id=NEW.proyecto_id; END""",
        """CREATE TRIGGER IF NOT EXISTS trg_gg_del AFTER DELETE ON gastos_generales
           BEGIN UPDATE proyectos SET modificado_en=CURRENT_TIMESTAMP WHERE id=OLD.proyecto_id; END""",
    ]:
        try:
            conn.execute(trg)
        except Exception:
            pass
    conn.commit()

    # ── Índices de rendimiento ────────────────────────────────────────────
    # Sin estos, cada consulta filtrada hace full table scan. Críticos cuando
    # la BD crece a 100+ proyectos / decenas de miles de partidas. Usamos
    # IF NOT EXISTS para que sea idempotente.
    _INDICES = [
        # ── FK más usadas (recálculo de totales, apertura de proyecto) ──
        "CREATE INDEX IF NOT EXISTS idx_partidas_proyecto    ON partidas(proyecto_id)",
        "CREATE INDEX IF NOT EXISTS idx_partidas_sub         ON partidas(sub_presupuesto_id)",
        "CREATE INDEX IF NOT EXISTS idx_acu_items_partida    ON acu_items(partida_id)",
        "CREATE INDEX IF NOT EXISTS idx_acu_items_recurso    ON acu_items(recurso_id)",
        "CREATE INDEX IF NOT EXISTS idx_acu_items_sub        ON acu_items(sub_partida_id)"
        " WHERE sub_partida_id IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS idx_metrados_partida     ON metrados_detalle(partida_id)",
        "CREATE INDEX IF NOT EXISTS idx_acero_partida        ON acero_detalle(partida_id)",
        "CREATE INDEX IF NOT EXISTS idx_pie_proyecto         ON pie_rubros(proyecto_id)",
        "CREATE INDEX IF NOT EXISTS idx_gg_proyecto          ON gastos_generales(proyecto_id)",
        "CREATE INDEX IF NOT EXISTS idx_cron_partida         ON cronograma_partidas(partida_id)",
        "CREATE INDEX IF NOT EXISTS idx_subppto_proyecto     ON sub_presupuestos(proyecto_id)",
        "CREATE INDEX IF NOT EXISTS idx_formula_proyecto     ON formula_monomios(proyecto_id)",
        "CREATE INDEX IF NOT EXISTS idx_formperiodo_proy     ON formula_periodos(proyecto_id)",
        "CREATE INDEX IF NOT EXISTS idx_specimg_partida      ON spec_imagenes(partida_id)",
        # ── Catálogos / búsquedas ─────────────────────────────────────────
        "CREATE INDEX IF NOT EXISTS idx_recursos_codigo      ON recursos(codigo)",
        "CREATE INDEX IF NOT EXISTS idx_recursos_inei        ON recursos(indice_inei)",
        "CREATE INDEX IF NOT EXISTS idx_biblioteca_grupo     ON biblioteca_cu(grupo)",
        "CREATE INDEX IF NOT EXISTS idx_biblioteca_acu_cu    ON biblioteca_acu_items(cu_id)",
        "CREATE INDEX IF NOT EXISTS idx_inei_codigo          ON indices_inei_valores(codigo, serie, anio, mes, area)",
        "CREATE INDEX IF NOT EXISTS idx_formula_mono_iu     ON formula_monomio_iu(proyecto_id, orden)",
        # ── Dashboard (filtros por portafolio + ordenamiento) ─────────────
        "CREATE INDEX IF NOT EXISTS idx_proyectos_portafolio ON proyectos(portafolio_id)",
        "CREATE INDEX IF NOT EXISTS idx_proyectos_usuario    ON proyectos(usuario_id)",
        "CREATE INDEX IF NOT EXISTS idx_memos_proyecto       ON tuxia_memos(proyecto_id)",
        "CREATE INDEX IF NOT EXISTS idx_memoria_proyecto     ON tuxia_memoria(proyecto_id)",
    ]
    for sql in _INDICES:
        try:
            conn.execute(sql)
        except Exception:
            pass   # tabla aún no existe (migración futura) o columna ausente
    conn.commit()

    # ANALYZE recolecta estadísticas para que el query planner elija el
    # mejor camino (índice vs scan). Barato y se ejecuta una sola vez al
    # arrancar después de crear los índices.
    try:
        conn.execute("ANALYZE")
        conn.commit()
    except Exception:
        pass

    # ── Migración única: predecesoras a numeración estilo MS Project ──────
    # El "#" y las predecesoras numeran como el Id de MS Project: #1 = resumen
    # del proyecto, #2 = hito «Inicio de Obra», luego cada subpresupuesto como
    # cabecera con sus títulos/partidas, y al final «Termino de Obra».
    # Reescribimos las cadenas guardadas para que sigan apuntando a la partida
    # correcta, partiendo del esquema en que estén. Backup previo. Flag: 'msp_v3'.
    _FLAG_FINAL = 'msp_v3'
    try:
        row = conn.execute(
            "SELECT valor FROM configuracion WHERE clave='cron_pred_numbering'"
        ).fetchone()
        estado = row['valor'] if row else None
    except Exception:
        estado = _FLAG_FINAL  # tabla aún no lista; no arriesgar
    if estado != _FLAG_FINAL:
        try:
            from core.cronograma import migrar_predecesoras_msproject
            desde = estado if estado in ('allrows', 'msproject', 'msp_v2') else 'leaf'
            # Respaldo antes de tocar datos del usuario.
            try:
                from core.backup import crear_backup
                crear_backup('pre_migracion_predecesoras')
            except Exception:
                pass
            proy_ids = [r['id'] for r in conn.execute("SELECT id FROM proyectos")]
            for pid in proy_ids:
                # Orden AGRUPADO por subpresupuesto (Principal/NULL primero,
                # luego cada subpresupuesto por `orden`), dentro por item.
                partidas = [dict(r) for r in conn.execute(
                    """SELECT p.* FROM partidas_ppto p
                       LEFT JOIN sub_presupuestos s ON s.id = p.sub_presupuesto_id
                       WHERE p.proyecto_id=?
                       ORDER BY (CASE WHEN p.sub_presupuesto_id IS NULL THEN 0 ELSE 1 END),
                                COALESCE(s.orden, 0), p.sub_presupuesto_id, p.item""",
                    (pid,)
                )]
                if not partidas:
                    continue
                cmap = {r['partida_id']: dict(r) for r in conn.execute(
                    """SELECT cp.* FROM cronograma_partidas cp
                       JOIN partidas p ON p.id = cp.partida_id
                       WHERE p.proyecto_id=?""", (pid,)
                )}
                cambios = migrar_predecesoras_msproject(partidas, cmap, desde)
                for part_id, nuevo in cambios.items():
                    conn.execute(
                        "UPDATE cronograma_partidas SET predecesoras=? WHERE partida_id=?",
                        (nuevo, part_id)
                    )
            conn.execute(
                "INSERT OR REPLACE INTO configuracion (clave, valor) VALUES ('cron_pred_numbering','msp_v3')"
            )
            conn.commit()
        except Exception:
            pass

    # Datos huérfanos de proyectos borrados hasta la 3.2.8: el menú de la
    # tarjeta en Inicio borraba con una conexión sin `PRAGMA foreign_keys`
    # y el ON DELETE CASCADE no corría. One-shot con bandera.
    try:
        if not conn.execute("SELECT 1 FROM configuracion"
                            " WHERE clave='huerfanos_limpios'").fetchone():
            limpiar_huerfanos(conn)
            conn.execute("INSERT OR REPLACE INTO configuracion (clave, valor)"
                         " VALUES ('huerfanos_limpios', '1')")
            conn.commit()
    except Exception:
        conn.rollback()

    # Las valorizaciones que ya estaban cerradas antes de congelar el PU se
    # congelan una vez con el PU de hoy: desde ahora no se mueven.
    try:
        if not conn.execute("SELECT 1 FROM configuracion"
                            " WHERE clave='val_pu_congelado'").fetchone():
            conn.execute(
                "UPDATE valorizacion_detalle SET pu_cerrado = (SELECT"
                " p.precio_unitario FROM partidas p"
                " WHERE p.id = valorizacion_detalle.partida_id)"
                " WHERE pu_cerrado IS NULL AND valorizacion_id IN"
                " (SELECT id FROM valorizaciones WHERE estado='cerrada')")
            conn.execute("INSERT OR REPLACE INTO configuracion (clave, valor)"
                         " VALUES ('val_pu_congelado', '1')")
            conn.commit()
    except Exception:
        conn.rollback()

    conn.close()


def limpiar_huerfanos(conn) -> dict:
    """Borra las filas cuyo padre ya no existe, siguiendo las claves
    foráneas declaradas: lo que el ON DELETE CASCADE habría borrado se
    borra, y lo que habría quedado en NULL (SET NULL) pasa a NULL. Las
    claves sin acción (insumo del catálogo, usuario, categoría de MO) no
    se tocan: ahí un hueco no significa que la fila sobre.

    Repite hasta que no queda nada, porque borrar una partida huérfana
    deja huérfanos a sus insumos de ACU. Devuelve {tabla: filas}. No hace
    commit: la transacción es del que llama."""
    acciones = {}
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        for f in conn.execute(f"PRAGMA foreign_key_list('{t}')"):
            # (id, seq, tabla padre, columna, ..., on_update, on_delete, ...)
            acciones[(t, f[0])] = (f[3], (f[6] or '').upper())
    total: dict[str, int] = {}
    for _vuelta in range(20):
        borrar, anular = {}, {}
        for tabla, rowid, _padre, fkid in conn.execute(
                "PRAGMA foreign_key_check").fetchall():
            if rowid is None:
                continue
            col, accion = acciones.get((tabla, fkid), (None, ''))
            if accion == 'CASCADE':
                borrar.setdefault(tabla, set()).add(rowid)
            elif accion == 'SET NULL' and col:
                anular.setdefault((tabla, col), set()).add(rowid)
        if not borrar and not anular:
            break
        for (tabla, col), ids in anular.items():
            for rid in ids:
                conn.execute(f'UPDATE "{tabla}" SET "{col}"=NULL WHERE rowid=?',
                             (rid,))
        for tabla, ids in borrar.items():
            for rid in ids:
                conn.execute(f'DELETE FROM "{tabla}" WHERE rowid=?', (rid,))
            total[tabla] = total.get(tabla, 0) + len(ids)
    return total

# ─── HELPERS DE USUARIOS ──────────────────────────────────────────────────────
# VESTIGIAL. El dueño de usuarios/sesión es `utils/auth.py`; lo de acá quedó
# de antes y hoy no lo llama nadie (`crear_usuario`, `verificar_usuario` y
# `get_usuario_invitado` no tienen una sola referencia en el proyecto).
# Se quitó `hay_usuarios` porque además contestaba DISTINTO que la de auth
# —excluía al invitado del conteo— y bastaba importar la de acá por error
# para que la pantalla de setup apareciera cuando no debía.

def crear_usuario(nombre, email, password, rol='usuario', username=None):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO usuarios (nombre, username, email, password_hash, rol) VALUES (?,?,?,?,?)",
            (nombre, username, email, generate_password_hash(password), rol)
        )
        conn.commit()
        return True, None
    except sqlite3.IntegrityError:
        return False, 'El correo ya está registrado.'
    finally:
        conn.close()

def verificar_usuario(login, password):
    """Acepta nombre de usuario (username), nombre o correo electrónico."""
    conn = get_db()
    u = conn.execute(
        "SELECT * FROM usuarios WHERE (email=? OR username=? OR nombre=?) AND activo=1",
        (login, login, login)
    ).fetchone()
    conn.close()
    if u and check_password_hash(u['password_hash'], password):
        return u
    return None

def get_usuario_invitado():
    """Devuelve (o crea) el usuario invitado del sistema."""
    conn = get_db()
    u = conn.execute("SELECT * FROM usuarios WHERE rol='invitado'").fetchone()
    if not u:
        conn.execute(
            "INSERT INTO usuarios (nombre, email, password_hash, rol, activo) VALUES (?,?,?,?,1)",
            ('Invitado', 'invitado@sistema.local', generate_password_hash('invitado'), 'invitado')
        )
        conn.commit()
        u = conn.execute("SELECT * FROM usuarios WHERE rol='invitado'").fetchone()
    conn.close()
    return u

def get_config(clave, default=''):
    conn = get_db()
    row = conn.execute("SELECT valor FROM configuracion WHERE clave=?", (clave,)).fetchone()
    conn.close()
    return row['valor'] if row else default

def set_config(clave, valor):
    conn = get_db()
    conn.execute("INSERT OR REPLACE INTO configuracion(clave,valor) VALUES(?,?)", (clave, valor))
    conn.commit()
    conn.close()

def igualar_codigos_hermanos(conn, proyecto_id) -> int:
    """Pone el mismo ancho a los códigos hermanos de los grupos que pasan de
    99 («01.99» y «01.100» → «01.099» y «01.100»): todo el programa ordena por
    el texto del código. Los grupos normales no se tocan. No hace commit.
    Devuelve cuántas filas cambió."""
    filas = conn.execute(
        "SELECT id, item, sub_presupuesto_id AS sub FROM partidas_ppto "
        "WHERE proyecto_id=?", (proyecto_id,)).fetchall()
    anchos: dict = {}        # (sub, códigos del padre como números) → anchos
    def _num(t):
        return int(t) if t.isdecimal() else t
    for f in filas:
        tramos = (f['item'] or '').split('.')
        if tramos[-1].isdecimal():
            anchos.setdefault((f['sub'], tuple(map(_num, tramos[:-1]))),
                              set()).add(len(tramos[-1]))
    largos = {k: max(v) for k, v in anchos.items() if len(v) > 1 and max(v) > 2}
    if not largos:
        return 0
    cambios = 0
    for f in filas:
        tramos = (f['item'] or '').split('.')
        nums = tuple(map(_num, tramos))
        nuevo = '.'.join(
            t.zfill(largos[(f['sub'], nums[:i])])
            if t.isdecimal() and (f['sub'], nums[:i]) in largos else t
            for i, t in enumerate(tramos))
        if nuevo != f['item']:
            conn.execute("UPDATE partidas SET item=? WHERE id=?", (nuevo, f['id']))
            cambios += 1
    return cambios


def calcular_totales(proyecto_id, conn=None):
    """`conn`: conexión con cambios sin confirmar (simulaciones)."""
    propia = conn is None
    if propia:
        conn = get_db()
    # Orden AGRUPADO por sub-presupuesto (Principal primero, luego cada sub
    # por `orden`), dentro por ítem: el de la pestaña y el árbol. Cada sub
    # numera desde 01, así que con `ORDER BY item` a secas los reportes que
    # recorren esta lista (Presupuesto, ACU, Metrados, cronogramas…)
    # intercalaban las partidas de todos los subs bajo la primera cabecera.
    partidas = conn.execute(
        """SELECT p.* FROM partidas_ppto p
           LEFT JOIN sub_presupuestos s ON s.id = p.sub_presupuesto_id
           WHERE p.proyecto_id=?
           ORDER BY (CASE WHEN p.sub_presupuesto_id IS NULL THEN 0 ELSE 1 END),
                    COALESCE(s.orden, 0), p.sub_presupuesto_id, p.item""",
        (proyecto_id,)
    ).fetchall()
    proyecto = conn.execute("SELECT * FROM proyectos WHERE id=?", (proyecto_id,)).fetchone()

    # Calcular parciales WYSIWYG: metrado se redondea a los decimales del
    # presupuesto ANTES de multiplicar, para que coincida con la multiplicación
    # manual de lo que ve el usuario (criterio Delphin/S10).
    # La clave es (sub-presupuesto, ítem): cada sub numera desde 01, así que
    # el ítem solo no es único en el proyecto. Con la clave por ítem los
    # parciales repetidos se pisaban y el CD salía recortado (LLAMKASUN del
    # seed: 186 390,13 en vez de 234 202,19), y el subtotal de un título
    # sumaba partidas de otros subs.
    parciales = {}
    for p in partidas:
        if not p['es_titulo']:
            parciales[(p['sub_presupuesto_id'], p['item'])] = \
                parcial_wysiwyg(p['metrado'], p['precio_unitario'])

    # Calcular subtotales de secciones
    def subtotal_de(sub, prefijo):
        total = 0
        for (s_id, item), val in parciales.items():
            if s_id == sub and (item.startswith(prefijo + '.') or item == prefijo):
                total += val
        return total

    items_con_total = []
    for p in partidas:
        clave = (p['sub_presupuesto_id'], p['item'])
        if p['es_titulo']:
            total = subtotal_de(*clave)
        else:
            total = parciales.get(clave, 0)
        items_con_total.append({'partida': dict(p), 'total': total})

    cd = sum(parciales.values())
    totales = totales_de_cd(conn, proyecto_id, cd, proyecto)
    if propia:
        conn.close()
    return items_con_total, totales


def totales_de_cd(conn, proyecto_id, cd, proyecto=None) -> dict:
    """`{cd, gf, utilidad, subtotal, igv, total}` aplicando el pie del
    proyecto a un costo directo `cd`. Es la regla de `calcular_totales`; los
    reportes de un solo sub-presupuesto (issue #77) la aplican al CD de ese
    sub, igual que la tarjeta «Resumen de costos» de la pestaña Resumen."""
    if proyecto is None:
        proyecto = conn.execute("SELECT * FROM proyectos WHERE id=?",
                                (proyecto_id,)).fetchone()
    # El total es el del pie IMPRESO, `core.pie.pie_efectivo` (issue #56):
    # el configurado o, si el proyecto nunca abrió su pestaña «Pie», el
    # simple con sus porcentajes. Antes este cálculo tenía su propio
    # respaldo y el «Son: …» (que lee de aquí) y la fila del total (que lee
    # de `pie_efectivo`) eran dos caminos. Si existe CUALQUIER línea (aunque
    # todas estén inactivas) manda el pie: «todo desactivado» no cae al
    # cálculo simple.
    from core.pie import es_impuesto, pie_efectivo
    lineas, total_obra = pie_efectivo(conn, proyecto_id, cd, proyecto)
    lineas = lineas or []
    gf = sum(l['valor'] for l in lineas if l['codigo'] == 'GG')
    utilidad = sum(l['valor'] for l in lineas if l['codigo'] == 'UTIL')
    igv = sum(l['valor'] for l in lineas
              if l['tipo'] != 'subtotal' and es_impuesto(l) and l['codigo'] == 'IGV')
    subs = [l['valor'] for l in lineas if l['tipo'] == 'subtotal']
    subtotal = subs[-1] if subs else cd + gf + utilidad

    return {
        'cd': cd, 'gf': gf, 'utilidad': utilidad,
        'subtotal': subtotal, 'igv': igv, 'total': total_obra
    }


# ── Unidades «porcentaje» (overhead dentro del ACU) ──────────────────────────
# El estándar peruano usa cinco, iguales en S10 y en PowerCost (documentadas en
# ingeconverter/docs/s10_schema_notes.md · CodUnidad entre paréntesis):
#
#     %mo (006) del subtotal de mano de obra     ← herramientas manuales
#     %mt (007) del subtotal de materiales       ← «VARIOS (% MATERIALES)»
#     %eq (003) del subtotal de equipos
#     %pu (008) del precio unitario              ← recursivo, no resuelto
#     %cd (002) del costo directo                ← nivel presupuesto, no ACU
#
# La app resuelve las TRES primeras, que son subtotales que ya tiene a mano.
# `%pu` y `%cd` necesitan una base que no vive dentro del ACU, así que
# conservan la base MO histórica hasta que se decida su semántica (decisión
# del autor, 2026-08-29). `%mat` es la grafía propia de la app y se acepta
# como sinónimo de `%mt`; ningún archivo de S10 ni de PowerCost la usa.
#
# ANTES sólo se reconocían `%mo` y `%mat`, y TODO lo demás caía en base MO.
# Como el mundo real escribe `%mt`, un «% de materiales» se calculaba sobre la
# mano de obra: en la biblioteca del seed eso desviaba hasta 986 soles en un
# solo CU (TANQUE HIDRONEUMATICO: 10 160,16 en vez de 11 145,99).
_BASES_OVERHEAD = (
    ('%mo',  'MO'),     # primero: '%mo' no aparece dentro de '%mat' ni '%mt'
    ('%mat', 'MAT'),
    ('%mt',  'MAT'),
    ('%eq',  'EQ'),
)


def base_overhead(unidad) -> str:
    """Sobre qué subtotal del ACU se aplica un insumo con unidad «porcentaje».

    Devuelve 'MO', 'MAT', 'EQ' o 'CI' (suma de componentes no porcentuales). Lo que no reconoce cae en 'MO', que es la
    conducta histórica: cambiarla movería números de proyectos existentes.
    """
    u = (unidad or '').lower()
    if u.strip() == '%ci':
        return 'CI'
    if u.strip() == '%ci_bruto':
        return 'CI_BRUTO'
    if u.strip() in ('%prev','%ci_prev'):
        return 'PREV'
    for marca, base in _BASES_OVERHEAD:
        if marca in u:
            return base
    return 'MO'


def importe_base_overhead(unidad, subtotales, base_directa=None, base_bruta=None) -> float:
    """%ci se aplica a los componentes no porcentuales del propio ACU.

    No modifica la semántica histórica de %cd ni %pu. El subtotal directo
    se captura antes de incorporar porcentajes, evitando autoinclusión.
    """
    base = base_overhead(unidad)
    if base == 'CI_BRUTO' and base_bruta is not None:
        return base_bruta
    if base in ('CI','CI_BRUTO'):
        return sum(subtotales.values()) if base_directa is None else base_directa
    return subtotales.get(base, 0.0)


def es_herramienta_pct(tipo, unidad) -> bool:
    """¿Es la línea de herramientas manuales, un % de la mano de obra?
    (issue #42). La unidad manda; un % clasificado como mano de obra (leyes
    sociales) no es herramienta."""
    u = (unidad or '').strip()
    return u.startswith('%') and tipo != 'MO' and base_overhead(u) == 'MO'


def porcentajes_encadenados(items, base_bruta):
    """Calcula los porcentajes BC3 sobre las líneas anteriores de origen.
    El id conserva la secuencia de inserción; una lista sin ids conserva
    su orden (importación). Los subtotales tradicionales no cambian.
    Recibe los parciales normales calculados, devuelve las bases/parciales
    en las mismas filas. La tabla puede mostrarse agrupada sin cambiar el PU.
    """
    base_tipo = {'MO': 0.0, 'MAT': 0.0, 'EQ': 0.0, 'SC': 0.0}
    for it in items:
        if not (it['unidad'] or '').startswith('%'):
            tipo = it['tipo'] if it['tipo'] in base_tipo else 'MAT'
            base_tipo[tipo] += it['parcial']
    base_directa = sum(base_tipo.values())
    secuencia = sorted(items, key=lambda it: it['id']) if all(it.get('id') is not None for it in items) else items
    acumulado = 0.0
    for it in secuencia:
        if (it['unidad'] or '').startswith('%'):
            base = (acumulado if base_overhead(it['unidad']) == 'PREV' else
                    importe_base_overhead(it['unidad'],base_tipo,base_directa,base_bruta))
            it['parcial'] = _rn((it['cantidad'] or 0) / 100 * base, _DECIMALES_PPTO)
            it['precio'] = base
        acumulado += it['parcial']
    return _rn(acumulado,_DECIMALES_PPTO)


def _pu_desde_items(items) -> float:
    """Suma el costo unitario a partir de filas (cantidad, precio, unidad, tipo
    y, si viene, desperdicio) del ACU. Mismas reglas que la app: parciales
    redondeados a decimales de montos, con la cantidad efectiva (issue #59);
    overhead %MO/%MAT al final sobre el subtotal de su tipo, ya con
    desperdicio."""
    items = [dict(i) for i in items]
    if any(base_overhead(i['unidad'])=='PREV' for i in items):
        base_bruta = 0.0
        for it in items:
            if (it['unidad'] or '').startswith('%'):
                it['parcial'] = 0.0
            else:
                bruto = cantidad_efectiva(it['cantidad'], _desp_item(it), _tipo_item(it)) * (it['precio'] or 0)
                base_bruta += bruto
                it['parcial'] = _rn(bruto,_DECIMALES_PPTO)
        return porcentajes_encadenados(items,base_bruta)
    totales_tipo = {'MO': 0.0, 'MAT': 0.0, 'EQ': 0.0, 'SC': 0.0}
    pct_pending = []
    base_bruta = 0.0
    for it in items:
        if (it['unidad'] or '').startswith('%'):
            pct_pending.append(it)
        else:
            bruto = cantidad_efectiva(it['cantidad'], _desp_item(it), _tipo_item(it)) * (it['precio'] or 0)
            base_bruta += bruto
            parcial = _rn(bruto, _DECIMALES_PPTO)
            tipo = it['tipo'] if it['tipo'] in totales_tipo else 'MAT'
            totales_tipo[tipo] += parcial
    cu = sum(totales_tipo.values())
    base_directa = cu
    for it in pct_pending:
        base = importe_base_overhead(it['unidad'], totales_tipo, base_directa, base_bruta)
        cu += _rn((it['cantidad'] or 0) / 100 * base, _DECIMALES_PPTO)
    return _rn(cu, _DECIMALES_PPTO)


def _recalcular_pu(conn, part_id: int, _vistos: frozenset = frozenset()) -> float:
    """Recalcula precio_unitario de una partida sumando todos los parciales del ACU.
    Actualiza partidas.precio_unitario en la misma conexión (sin commit).
    Retorna el nuevo precio unitario.

    Si la partida es una sub-partida (issue #23), su nuevo costo se lleva a
    las líneas que la usan y se recalculan esas partidas: la cascada vive acá
    para que los llamadores no tengan que saber que existe. `_vistos` corta
    un ciclo que se hubiera colado por un archivo ajeno."""
    items = conn.execute(
        """SELECT ai.id, ai.cantidad, ai.desperdicio, COALESCE(ai.precio, r.precio, 0) as precio,
                  r.unidad, r.tipo
           FROM acu_items ai JOIN recursos r ON r.id=ai.recurso_id WHERE ai.partida_id=?""",
        (part_id,)
    ).fetchall()
    cu = _pu_desde_items(items)
    conn.execute("UPDATE partidas SET precio_unitario=? WHERE id=?", (cu, part_id))
    # ACU vinculado (issue #45): la partida que se recalcula manda sobre las
    # de su grupo. Este es el paso común de toda edición del ACU, así que
    # ningún sitio que guarda tiene que saber que existen los grupos.
    from core.acu_vinculo import sincronizar
    sincronizar(conn, part_id, cu)
    vistos = _vistos | {part_id}
    padres = [r[0] for r in conn.execute(
        "SELECT DISTINCT partida_id FROM acu_items WHERE sub_partida_id=?", (part_id,))]
    if padres:
        conn.execute("UPDATE acu_items SET precio=? WHERE sub_partida_id=?", (cu, part_id))
        for padre in padres:
            if padre not in vistos:
                _recalcular_pu(conn, padre, vistos)
    return cu


def partidas_pu_inconsistente(conn, pid: int) -> list[dict]:
    """Detecta partidas cuyo PU guardado NO coincide con la suma de su ACU.

    Causa típica: importaciones antiguas con sub-análisis sin resolver
    (insumos «---» a precio 0) o ediciones con versiones viejas del cálculo.
    El PU guardado puede ser el correcto (fiel al software origen) — la
    decisión de recalcular es del usuario.

    Una sola query agregada (proyectos de 3.000+ items); retorna
    ``[{'partida_id', 'item', 'descripcion', 'pu_guardado', 'pu_acu'}, ...]``
    ordenado por ítem."""
    rows = conn.execute(
        """SELECT ai.id, ai.partida_id, ai.cantidad, ai.desperdicio,
                  COALESCE(ai.precio, r.precio, 0) AS precio, r.unidad, r.tipo,
                  p.item, p.descripcion, p.precio_unitario,
                  p.es_subanalisis, ai.sub_partida_id
           FROM acu_items ai
             JOIN partidas p ON p.id = ai.partida_id
             JOIN recursos r ON r.id = ai.recurso_id
           WHERE p.proyecto_id = ? AND p.es_titulo = 0
           ORDER BY COALESCE(p.es_subanalisis, 0) DESC, ai.partida_id""",
        (pid,)
    ).fetchall()
    grupos: dict[int, list] = {}
    meta: dict[int, dict] = {}
    for x in rows:
        grupos.setdefault(x['partida_id'], []).append(x)
        meta[x['partida_id']] = x
    out = []
    cu_sub: dict[int, float] = {}
    def calcular(part_id, camino=frozenset()):
        if part_id in cu_sub:
            return cu_sub[part_id]
        items = grupos[part_id]
        nuevos = []
        for x in items:
            sid = x['sub_partida_id']
            if sid in grupos and sid not in camino and sid != part_id:
                nuevos.append(dict(x, precio=calcular(sid, camino | {part_id})))
            else:
                nuevos.append(x)
        cu = _pu_desde_items(nuevos)
        cu_sub[part_id] = cu
        return cu
    for part_id in grupos:
        cu = calcular(part_id)
        guardado = meta[part_id]['precio_unitario'] or 0
        # Tolerancia 0.02: PowerCost/Delphin/S10 suman parciales sin redondear
        # cada uno — ±1-2 céntimos de PU es criterio de redondeo entre
        # softwares, no un desglose incompleto. Margen 0.0205 (no 0.02+1e-9):
        # una dif de exactamente 2 céntimos da 0.020000000000000018 en float
        # y con el epsilon fino se marcaban 147 partidas borde (LLAMKASUN).
        if abs(cu - guardado) > 0.0205:
            out.append({'partida_id': part_id,
                        'item': meta[part_id]['item'] or '',
                        'descripcion': meta[part_id]['descripcion'] or '',
                        'pu_guardado': float(guardado), 'pu_acu': cu})
    out.sort(key=lambda d: [int(s) if s.isdigit() else 0 for s in d['item'].split('.')])
    return out


def motivo_revision(pu, tiene_acu: bool) -> str | None:
    """Por qué conviene revisar el precio de una partida (issue #53):
    'precio_1' (relleno 1.00 del banco), 'sin_precio', 'sin_acu' o None."""
    p = round(float(pu or 0), 2)
    if p == 1.0:
        return 'precio_1'
    if p == 0:
        return 'sin_precio'
    return None if tiene_acu else 'sin_acu'


def partidas_por_revisar(conn, pid: int) -> list[dict]:
    """Partidas (no títulos) del proyecto con precio 1.00, sin precio o sin ACU."""
    rows = conn.execute(
        """SELECT p.id, p.item, p.descripcion, p.precio_unitario,
                  EXISTS(SELECT 1 FROM acu_items a WHERE a.partida_id=p.id) AS acu
           FROM partidas_ppto p WHERE p.proyecto_id=? AND COALESCE(p.es_titulo,0)=0
           ORDER BY COALESCE(p.sub_presupuesto_id,0), p.item""", (pid,)).fetchall()
    out = []
    for r in rows:
        m = motivo_revision(r['precio_unitario'], bool(r['acu']))
        if m:
            out.append({'partida_id': r['id'], 'item': r['item'] or '',
                        'descripcion': r['descripcion'] or '', 'motivo': m})
    return out


def _siguiente_codigo_inei(conn, indice: str) -> str:
    """Retorna el siguiente código de 7 dígitos para un índice INEI dado (IU(2)+seq(5))."""
    indice = str(indice).zfill(2)[:2]
    row = conn.execute(
        "SELECT MAX(CAST(SUBSTR(codigo,3) AS INTEGER)) as mx FROM recursos WHERE SUBSTR(codigo,1,2)=?",
        (indice,)
    ).fetchone()
    seq = (row['mx'] or 0) + 1
    return f"{indice}{seq:05d}"


def guardar_filas_metrado(conn, partida_id: int, filas: list) -> list[int]:
    """Deja la planilla de la partida exactamente con `filas`:
    ``(id | None, orden, descripcion, n_estructuras, n_elementos, area, largo,
    ancho, alto, parcial)``. Las que traen su id se ACTUALIZAN en el sitio en
    vez de borrarse y reinsertarse: un vínculo BIM apunta a la fila por su id.
    Devuelve los ids, en orden."""
    vivos = {r[0] for r in conn.execute(
        "SELECT id FROM metrados_detalle WHERE partida_id=?", (partida_id,))}
    ids = []
    for fid, *v in filas:
        if fid in vivos:
            vivos.discard(fid)
            conn.execute(
                "UPDATE metrados_detalle SET orden=?, descripcion=?, n_estructuras=?, "
                "n_elementos=?, area=?, largo=?, ancho=?, alto=?, parcial=? WHERE id=?",
                (*v, fid))
            ids.append(fid)
        else:
            ids.append(conn.execute(
                "INSERT INTO metrados_detalle (partida_id, orden, descripcion, n_estructuras,"
                " n_elementos, area, largo, ancho, alto, parcial) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (partida_id, *v)).lastrowid)
    conn.executemany("DELETE FROM metrados_detalle WHERE id=?", [(i,) for i in vivos])
    return ids


def get_acu_items(conn, part_id: int) -> list[dict]:
    """Devuelve los ACU items de una partida con parciales calculados (incluyendo overhead %).

    `totales_tipo` trae las CUATRO claves MO/MAT/EQ/SC. Hasta la 3.0.10 no
    existía la de SC: un subcontrato se sumaba como material, el chip «SC»
    de la pantalla marcaba siempre 0 y el PDF del ACU lo llamaba
    «Materiales» (reporte de David Ramos, 15 sep 2026). EQ y SC también
    compartían rango de orden y se intercalaban por descripción, con lo que
    el banner de sección se repetía. Un tipo desconocido sigue cayendo en
    MAT (o en EQ si es un %).
    """
    items = conn.execute(
        """SELECT ai.id, ai.recurso_id, ai.cuadrilla, ai.cantidad,
                  COALESCE(ai.desperdicio, 0) AS desperdicio,
                  COALESCE(sp.item, r.codigo) AS codigo,
                  COALESCE(sp.descripcion, r.descripcion) AS descripcion, r.tipo,
                  COALESCE(sp.unidad, r.unidad) AS unidad, r.indice_inei,
                  COALESCE(ai.precio, r.precio, 0) as precio,
                  r.precio as precio_catalogo, ai.sub_partida_id
           FROM acu_items ai
           JOIN recursos r ON r.id = ai.recurso_id
           LEFT JOIN partidas sp ON sp.id = ai.sub_partida_id
           WHERE ai.partida_id = ?
           ORDER BY """ + ORDEN_ACU_SQL,
        (part_id,)
    ).fetchall()

    result = [dict(i) for i in items]
    totales_tipo = {'MO': 0.0, 'MAT': 0.0, 'EQ': 0.0, 'SC': 0.0}
    pct_pending = []
    base_bruta = 0.0

    for it in result:
        # `cantidad_neta` = la tecleada (la que se edita); `cantidad` = la
        # efectiva, con desperdicio: la que multiplica, se compra y se
        # imprime (issue #59). Sin desperdicio son la misma.
        it['cantidad_neta'] = it['cantidad']
        if (it['unidad'] or '').startswith('%'):
            it['parcial'] = 0.0
            pct_pending.append(it)
        else:
            it['cantidad_neta'] = cantidad_acu(it['cantidad'], it['tipo'])
            it['cantidad'] = cantidad_efectiva(it['cantidad'], it['desperdicio'],
                                               it['tipo'])
            bruto = it['cantidad'] * (it['precio'] or 0)
            base_bruta += bruto
            parcial = _rn(bruto, _DECIMALES_PPTO)
            it['parcial'] = parcial
            tipo = it['tipo'] if it['tipo'] in totales_tipo else 'MAT'
            totales_tipo[tipo] += parcial

    if any(base_overhead(i['unidad'])=='PREV' for i in pct_pending):
        porcentajes_encadenados(result,base_bruta)
        for it in pct_pending:
            tipo = it['tipo'] if it['tipo'] in totales_tipo else 'EQ'
            totales_tipo[tipo] += it['parcial']
        return result,totales_tipo
    base_directa = sum(totales_tipo.values())
    # Mantener CI fuera de las bases de los demás porcentajes.
    pct_pending.sort(key=lambda it: base_overhead(it['unidad']) in ('CI','CI_BRUTO'))
    for it in pct_pending:
        base = importe_base_overhead(it['unidad'], totales_tipo, base_directa, base_bruta)
        it['parcial'] = _rn((it['cantidad'] or 0) / 100 * base, _DECIMALES_PPTO)
        it['precio'] = _rn(base, _DECIMALES_PPTO)
        tipo = it['tipo'] if it['tipo'] in totales_tipo else 'EQ'
        totales_tipo[tipo] += it['parcial']

    return result, totales_tipo


def get_acu_hojas(conn, part_id: int, _cache: dict | None = None, _camino=frozenset()) -> list[dict]:
    """El ACU con las sub-partidas abiertas en sus insumos (issue #23): lo que
    de verdad se compra y se contrata. Sin sub-partidas es exactamente
    `get_acu_items`.

    La cantidad de cada hoja es la suya por la de la sub-partida; el parcial
    de la línea se reparte entre las hojas a prorrata de SUS parciales, así
    que la suma no cambia y el costo directo sigue cuadrando. Una sub-partida
    sin análisis útil queda como línea, para no perder su monto."""
    items, _ = get_acu_items(conn, part_id)
    if not any(it['sub_partida_id'] for it in items):
        return items
    _cache = {} if _cache is None else _cache
    out = []
    for it in items:
        sid = it['sub_partida_id']
        if not sid or sid == part_id or sid in _camino:
            out.append(it)
            continue
        if sid not in _cache:
            _cache[sid] = get_acu_hojas(conn, sid, _cache, _camino | {part_id})
        hojas = _cache[sid]
        suma = sum(h['parcial'] or 0 for h in hojas)
        if suma <= 0:
            out.append(it)
            continue
        for h in hojas:
            h = dict(h)
            h['parcial'] = it['parcial'] * ((h['parcial'] or 0) / suma)
            h['cantidad'] = (h['cantidad'] or 0) * (it['cantidad'] or 0)
            h['de_subpartida'] = sid
            out.append(h)
    return out


def _clave_insumo(it):
    """Las líneas de sub-partida comparten recurso: cada una va por su cuenta."""
    sid = it.get('sub_partida_id')
    return ('sub', sid) if sid else it['recurso_id']


def get_insumos_para_partidas(conn, partida_ids: list[int],
                              detallar_partidas: bool = False) -> list[dict]:
    """Devuelve insumos agrupados por recurso para una lista de partidas hoja.
    INCLUYE items con unidad `%MO`/`%MAT`.

    **Distribución proporcional**: por cada partida, distribuye su
    `parcial_wysiwyg(metrado, PU)` (= contribución al CD) entre los recursos
    según `parcial_unitario_i / sum(parcial_unitario)`. Esto garantiza que
    `sum(parcial_total de Insumos) == CD del Presupuesto` exactamente,
    sin diferencias por redondeos intermedios.

    Con `detallar_partidas`, cada insumo trae además `por_partida` —{id: {monto,
    cantidad}}— que es el MISMO reparto abierto por partida. Sirve para
    rastrear de dónde sale cada monto (la fórmula polinómica lo usa para llegar
    del índice unificado hasta la partida) sin volver a escribir la regla del
    reparto, que es la que garantiza que todo cuadre con el costo directo.
    """
    insumos: dict[int, dict] = {}
    cache_sub: dict = {}
    for pid_p in partida_ids:
        meta = conn.execute(
            "SELECT metrado, precio_unitario FROM partidas WHERE id=?",
            (pid_p,)
        ).fetchone()
        if not meta:
            continue
        metrado = float(meta['metrado'] or 0)
        pu      = float(meta['precio_unitario'] or 0)
        items = get_acu_hojas(conn, pid_p, cache_sub)
        # Total de la partida para el CD (mismo cálculo que `calcular_totales`).
        partida_total = parcial_wysiwyg(metrado, pu) if (metrado and pu) else 0.0
        # Suma de parciales unitarios desde get_acu_items (incluye % calculados).
        sum_p = sum((it.get('parcial') or 0) for it in items)

        for it in items:
            rid = _clave_insumo(it)
            if rid not in insumos:
                insumos[rid] = {
                    'recurso_id': it['recurso_id'],
                    'codigo':      it.get('codigo')      or '',
                    'descripcion': it.get('descripcion') or '',
                    'tipo':        it.get('tipo')        or 'MAT',
                    'unidad':      it.get('unidad')      or '',
                    'indice_inei': it.get('indice_inei') or '',
                    'precio':      float(it.get('precio') or 0),
                    'cantidad_total': 0.0,
                    'parcial_total':  0.0,
                }
            ins = insumos[rid]
            cant = (it.get('cantidad') or 0) * metrado
            ins['cantidad_total'] += cant
            # Distribución proporcional del partida_total entre recursos.
            # Si sum_p = 0 (partida sin acu_items útiles) → contribución 0.
            aporte = 0.0
            if sum_p > 0:
                ratio = (it.get('parcial') or 0) / sum_p
                aporte = partida_total * ratio
                ins['parcial_total'] += aporte
            if detallar_partidas:
                det = ins.setdefault('por_partida', {})
                d = det.setdefault(pid_p, {'partida_id': pid_p,
                                           'monto': 0.0, 'cantidad': 0.0})
                d['monto'] += aporte
                d['cantidad'] += cant
            # Para items `%` el precio varía por partida. Conservar el máx.
            precio = float(it.get('precio') or 0)
            if precio > ins['precio']:
                ins['precio'] = precio

    # Total objetivo (= sum de partida_totals = CD del Presupuesto) usando
    # los mismos valores raw antes del redondeo final.
    target_total = sum(ins['parcial_total'] for ins in insumos.values())

    # Redondeo final único (los valores intermedios fueron raw).
    for ins in insumos.values():
        ins['parcial_total']  = _r2(ins['parcial_total'])
        ins['cantidad_total'] = _r2(ins['cantidad_total'])
        for d in (ins.get('por_partida') or {}).values():
            d['monto'] = _r2(d['monto'])
            d['cantidad'] = _r2(d['cantidad'])

    # Ajuste de cuadre: el redondeo individual de cada `parcial_total` deja
    # una diferencia residual (~0.01-0.05 S/). Aplicar el delta al insumo
    # con mayor parcial para que `sum(insumos) == _r2(target_total) == CD`
    # exactamente — es la práctica estándar en reportes financieros.
    if insumos:
        suma_redondeada = sum(ins['parcial_total'] for ins in insumos.values())
        delta = _r2(target_total - suma_redondeada)
        if delta != 0:
            mayor = max(insumos.values(), key=lambda r: r['parcial_total'])
            mayor['parcial_total'] = _r2(mayor['parcial_total'] + delta)

    # Ordenar por tipo MO → MAT → EQ → SC (MO por jerarquía: capataz >
    # operario > oficial > peón) y luego por descripción. Es el mismo orden
    # del ACU y de los reportes de insumos (PDF y Excel); hasta el 16 sep
    # 2026 solo conocía MO y EQ, y en la pestaña Insumos los subcontratos
    # salían mezclados con los materiales (David Ramos).
    tipo_orden = {'MO': 1, 'MAT': 2, 'EQ': 3, 'SC': 4}
    return sorted(
        insumos.values(),
        key=lambda r: (tipo_orden.get(r['tipo'], 5),
                       _orden_mo(r['descripcion']) if r['tipo'] == 'MO' else 0,
                       (r['descripcion'] or '').lower()),
    )


def get_insumos_proyecto(conn, pid: int) -> list[dict]:
    """Devuelve insumos totales del proyecto agrupados por recurso.
    INCLUYE overhead `%MO`/`%MAT` (ver `get_insumos_para_partidas`)."""
    rows = conn.execute(
        "SELECT id FROM partidas_ppto WHERE proyecto_id=? AND es_titulo=0",
        (pid,)
    ).fetchall()
    return get_insumos_para_partidas(conn, [r['id'] for r in rows])


# ── Pool unificado para el RAG de «Sugerir partidas» ─────────────────────────
# El RAG (fuzzy + semántico) y el enganche de ACU al importar NO miran solo
# biblioteca_cu: también los ACUs de los proyectos PROPIOS del usuario (partidas
# con acu_items). Así el trabajo acumulado de cada usuario alimenta las
# sugerencias y enlaza sus propios costos sin tener que «Guardar en biblioteca».

_POOL_RAG_CACHE = None   # (firma, lista) — caché en proceso del pool deduplicado


def pool_partidas_rag(conn) -> list[dict]:
    """Candidatos del RAG = biblioteca_cu + partidas propias CON ACU,
    DEDUPLICADO por (descripción normalizada, unidad). El dedup es clave para que
    NO se degrade con cientos de proyectos: las partidas se repiten muchísimo
    entre obras, así el pool queda acotado a la terminología única.
    Cada item: {descripcion, unidad, origen 'bib'|'proj', ref_id, _norm}.
    En empates gana 'proj' (los costos reales del usuario) y luego el más reciente
    (mayor ref_id). Cacheado en proceso por firma → se reusa en las ~50 llamadas
    del enganche al importar y entre consultas."""
    global _POOL_RAG_CACHE
    firma = firma_pool_rag(conn)
    if _POOL_RAG_CACHE and _POOL_RAG_CACHE[0] == firma:
        return _POOL_RAG_CACHE[1]
    from core.ai_specs import _normalizar_desc
    best = {}   # (norm, unidad) -> item

    def _considerar(desc, unidad, origen, ref_id):
        nrm = _normalizar_desc(desc)
        if not nrm:
            return
        key = (nrm, unidad)
        prev = best.get(key)
        gana = (prev is None
                or ((origen == 'proj') and prev['origen'] == 'bib')
                or (origen == prev['origen'] and ref_id > prev['ref_id']))
        if gana:
            best[key] = {'descripcion': desc, 'unidad': unidad,
                         'origen': origen, 'ref_id': ref_id, '_norm': nrm}

    for r in conn.execute(
        "SELECT id, descripcion, unidad FROM biblioteca_cu "
        "WHERE descripcion IS NOT NULL AND descripcion != ''"
    ):
        _considerar(r['descripcion'], r['unidad'] or '', 'bib', r['id'])
    for r in conn.execute(
        "SELECT p.id, p.descripcion, p.unidad FROM partidas_ppto p "
        "WHERE p.es_titulo = 0 AND p.descripcion IS NOT NULL AND p.descripcion != '' "
        "AND EXISTS (SELECT 1 FROM acu_items a WHERE a.partida_id = p.id)"
    ):
        _considerar(r['descripcion'], r['unidad'] or '', 'proj', r['id'])
    out = list(best.values())
    _POOL_RAG_CACHE = (firma, out)
    return out


def firma_pool_rag(conn) -> str:
    """Firma para invalidar el índice semántico cuando cambia el pool — sea la
    biblioteca o los proyectos del usuario (nº filas + max id de cada fuente)."""
    bn, bx = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(id),0) FROM biblioteca_cu").fetchone()
    pn, px = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(id),0) FROM partidas_ppto WHERE es_titulo=0"
    ).fetchone()
    return f"{bn}:{bx}:{pn}:{px}"


def acu_de_pool(conn, origen: str, ref_id: int) -> dict | None:
    """ACU de un candidato del pool, sea de biblioteca o de un proyecto propio.
    Retorna {rendimiento, costo_unitario, items:[{recurso_id,cuadrilla,cantidad,
    precio}]} — composición compatible para copiar a acu_items al importar."""
    if origen == 'bib':
        cu = conn.execute(
            "SELECT rendimiento, costo_unitario FROM biblioteca_cu WHERE id=?",
            (ref_id,)).fetchone()
        if not cu:
            return None
        items = conn.execute(
            "SELECT recurso_id, cuadrilla, cantidad, precio, desperdicio "
            "FROM biblioteca_acu_items WHERE cu_id=? ORDER BY id", (ref_id,)).fetchall()
        return {'rendimiento': cu['rendimiento'],
                'costo_unitario': cu['costo_unitario'],
                'items': [dict(i) for i in items]}
    p = conn.execute(
        "SELECT rendimiento, precio_unitario FROM partidas WHERE id=?",
        (ref_id,)).fetchone()
    if not p:
        return None
    items = conn.execute(
        "SELECT recurso_id, cuadrilla, cantidad, precio, sub_partida_id, desperdicio "
        "FROM acu_items WHERE partida_id=? ORDER BY id", (ref_id,)).fetchall()
    return {'rendimiento': p['rendimiento'],
            'costo_unitario': p['precio_unitario'],
            'items': [dict(i) for i in items]}


def copiar_items_acu(conn, partida_id: int, items, *, proyecto_id: int,
                     solo_estructura: bool = False) -> int:
    """Copia a `acu_items` la composición de un ACU ajeno (biblioteca o
    proyecto propio) y devuelve cuántas líneas grabó.

    Un insumo que el proyecto ya usa entra con SU precio en el proyecto
    (`precio_recurso_en_proyecto`, la regla «un insumo = un precio por
    proyecto»). Uno nuevo entra con el precio del origen, o vacío para que
    caiga al del catálogo (`COALESCE(ai.precio, r.precio)`).

    `solo_estructura=True` es el «importar sin precios» del issue #11: los
    ACU de la biblioteca traen precios de referencia del Perú en soles, y en
    un proyecto en otra moneda sirven los rendimientos y las cantidades pero
    no los precios. Un insumo nuevo entra entonces con 0. Los de unidad «%»
    no se tocan: su precio lo deriva el ACU."""
    n = 0
    for it in items:
        it = dict(it)
        rid = it.get('recurso_id')
        if rid is None:
            continue
        if it.get('sub_partida_id'):
            from core.subpartidas import enlazar_copia
            if enlazar_copia(conn, partida_id, it['sub_partida_id'],
                             it.get('cantidad') or 0, proyecto_id,
                             solo_estructura=solo_estructura, recurso_id=rid,
                             orden=it.get('orden')):
                n += 1
            continue
        precio = precio_recurso_en_proyecto(conn, proyecto_id, rid)
        if precio is None:
            precio = it.get('precio') or None
            if solo_estructura:
                r = conn.execute(
                    "SELECT unidad FROM recursos WHERE id=?", (rid,)).fetchone()
                if not (r and str(r['unidad'] or '').strip().startswith('%')):
                    precio = 0.0
        conn.execute(
            "INSERT INTO acu_items (partida_id, recurso_id, cuadrilla, cantidad, precio,"
            " desperdicio) VALUES (?,?,?,?,?,?)",
            (partida_id, rid, it.get('cuadrilla') or 0, it.get('cantidad') or 0,
             precio, it.get('desperdicio') or 0))
        n += 1
    return n


def precios_inconsistentes(conn, pid: int) -> dict[int, dict]:
    """Detecta recursos cuyo precio efectivo `COALESCE(ai.precio, r.precio)` varía
    entre las líneas de ACU del proyecto. Excluye overhead (`%MO`/`%MAT`), cuyo
    "precio" es derivado y por diseño varía por partida.

    Retorna ``{recurso_id: {...}}`` SOLO para recursos con >1 variante::

        {'descripcion', 'unidad', 'precio_catalogo',
         'variantes': [(precio, n_lineas), ...],   # orden desc por n_lineas
         'sugerido': float}                          # modal; empate -> catálogo
    """
    rows = conn.execute(
        """SELECT ai.recurso_id rid, r.descripcion d, r.unidad u, r.precio cat,
                  ROUND(COALESCE(ai.precio, r.precio, 0), 2) eff
           FROM acu_items ai
             JOIN partidas p ON p.id = ai.partida_id
             JOIN recursos r ON r.id = ai.recurso_id
           WHERE p.proyecto_id = ? AND ai.sub_partida_id IS NULL
             AND SUBSTR(COALESCE(r.unidad, ''), 1, 1) != '%'""",
        (pid,)
    ).fetchall()
    agg: dict[int, dict] = {}
    for x in rows:
        info = agg.setdefault(x['rid'], {
            'descripcion': x['d'] or '', 'unidad': x['u'] or '',
            'precio_catalogo': float(x['cat'] or 0), '_cnt': {}})
        eff = x['eff'] or 0.0
        info['_cnt'][eff] = info['_cnt'].get(eff, 0) + 1
    out: dict[int, dict] = {}
    for rid, info in agg.items():
        cnt = info.pop('_cnt')
        if len(cnt) <= 1:
            continue
        maxn = max(cnt.values())
        top = sorted(p for p, n in cnt.items() if n == maxn)
        info['sugerido'] = top[0] if len(top) == 1 else _r2(info['precio_catalogo'])
        info['variantes'] = sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))
        out[rid] = info
    return out


def unificar_precio_recurso(conn, pid: int, recurso_id: int, precio: float) -> list[int]:
    """Fija ``acu_items.precio = precio`` en TODAS las líneas de ACU del recurso
    dentro del proyecto y recalcula el PU de las partidas afectadas (sin commit;
    el llamador hace ``conn.commit()``). Retorna los ``partida_id`` afectados.

    Mismo mecanismo que la edición de precio en el panel ACU / tab Insumos
    (project-wide), por lo que garantiza un precio único por insumo en el proyecto.
    """
    conn.execute(
        """UPDATE acu_items SET precio=?
           WHERE recurso_id=? AND sub_partida_id IS NULL
             AND partida_id IN (SELECT id FROM partidas WHERE proyecto_id=?)""",
        (precio, recurso_id, pid)
    )
    afectadas = [r[0] for r in conn.execute(
        """SELECT DISTINCT ai.partida_id FROM acu_items ai
           JOIN partidas p ON p.id = ai.partida_id
           WHERE ai.recurso_id=? AND p.proyecto_id=?""",
        (recurso_id, pid)
    ).fetchall()]
    for pa in afectadas:
        _recalcular_pu(conn, pa)
    return afectadas


def precios_desactualizados(conn, pid: int) -> list[dict]:
    """Insumos del proyecto cuyo precio difiere del que hoy tiene el catálogo.

    El precio de `acu_items` es una FOTO por proyecto a propósito: editar el
    catálogo no toca presupuestos ya armados (regla «un insumo = un precio por
    proyecto»). Esta es la puerta explícita para traer el catálogo al
    proyecto cuando el usuario lo pide — «si se modifica un recurso que se
    actualice en todos», David Ramos, 5 sep 2026 — con vista previa.

    Devuelve una lista ordenada por descripción, un dict por recurso::

        {'recurso_id', 'descripcion', 'unidad', 'tipo',
         'precio_proyecto',   # el más usado en el proyecto (modal)
         'precio_catalogo',
         'n_lineas', 'n_partidas'}

    Se excluyen el overhead (`%…`, precio derivado) y los recursos cuyo
    precio de catálogo es 0 o nulo: «sin precio» en el catálogo no es una
    orden de poner a cero el proyecto.
    """
    rows = conn.execute(
        """SELECT ai.recurso_id rid, r.descripcion d, r.unidad u, r.tipo t,
                  r.precio cat, ai.partida_id pa,
                  ROUND(COALESCE(ai.precio, r.precio, 0), 2) eff
           FROM acu_items ai
             JOIN partidas p ON p.id = ai.partida_id
             JOIN recursos r ON r.id = ai.recurso_id
           WHERE p.proyecto_id = ? AND ai.sub_partida_id IS NULL
             AND SUBSTR(COALESCE(r.unidad, ''), 1, 1) != '%'
             AND COALESCE(r.precio, 0) > 0""",
        (pid,)
    ).fetchall()
    agg: dict[int, dict] = {}
    for x in rows:
        info = agg.setdefault(x['rid'], {
            'recurso_id': x['rid'], 'descripcion': x['d'] or '',
            'unidad': x['u'] or '', 'tipo': x['t'] or '',
            'precio_catalogo': _r2(x['cat']), '_cnt': {}, '_partidas': set()})
        eff = x['eff'] or 0.0
        info['_cnt'][eff] = info['_cnt'].get(eff, 0) + 1
        info['_partidas'].add(x['pa'])
    out = []
    for info in agg.values():
        cnt = info.pop('_cnt')
        partidas = info.pop('_partidas')
        # Modal; en empate, el más cercano al catálogo.
        modal = max(cnt.items(),
                    key=lambda kv: (kv[1], -abs(kv[0] - info['precio_catalogo'])))[0]
        if abs(modal - info['precio_catalogo']) < 0.005:
            continue
        info['precio_proyecto'] = modal
        info['n_lineas'] = sum(cnt.values())
        info['n_partidas'] = len(partidas)
        out.append(info)
    out.sort(key=lambda i: (i['tipo'], i['descripcion'].upper()))
    return out


def actualizar_precios_desde_catalogo(conn, pid: int, recurso_ids) -> list[int]:
    """Trae al proyecto el precio de catálogo de los recursos dados, en TODAS
    sus líneas de ACU, y recalcula el PU de las partidas afectadas (sin
    commit). Devuelve los `partida_id` afectados, sin repetir.

    Es `unificar_precio_recurso` con el catálogo como origen: el mismo
    mecanismo que la edición de precio en el panel ACU, así que sigue
    valiendo «un insumo = un precio por proyecto».
    """
    afectadas: set[int] = set()
    for rid in recurso_ids:
        row = conn.execute("SELECT precio FROM recursos WHERE id=?", (rid,)).fetchone()
        if row is None or not row['precio'] or float(row['precio']) <= 0:
            continue
        afectadas.update(
            unificar_precio_recurso(conn, pid, int(rid), float(row['precio'])))
    return sorted(afectadas)


def precio_recurso_en_proyecto(conn, pid: int, recurso_id: int):
    """Precio vigente de un recurso DENTRO de un proyecto: el más usado
    (modal) entre sus líneas de ACU, o ``None`` si el recurso aún no se usa
    en el proyecto.

    Regla «un insumo = un precio por proyecto»: toda inserción de un recurso
    ya presente (agregar del catálogo, pegar ACU, pegar partidas) debe entrar
    con este precio y NO con el del catálogo/origen, para no crear el mismo
    insumo con precios diferentes.

    Excluye overhead (`%MO`/`%MAT`): su "precio" es derivado y varía por
    partida por diseño (mismo criterio que `precios_inconsistentes`)."""
    row = conn.execute(
        """SELECT COALESCE(ai.precio, r.precio, 0) eff, COUNT(*) n
           FROM acu_items ai
             JOIN partidas p ON p.id = ai.partida_id
             JOIN recursos r ON r.id = ai.recurso_id
           WHERE p.proyecto_id = ? AND ai.recurso_id = ?
             AND ai.sub_partida_id IS NULL
             AND SUBSTR(COALESCE(r.unidad, ''), 1, 1) != '%'
           GROUP BY eff ORDER BY n DESC, eff DESC LIMIT 1""",
        (pid, recurso_id)
    ).fetchone()
    return float(row['eff']) if row else None


# ─── PLANTILLAS DEL PIE (guardadas por el usuario, reutilizables) ──────────────

def guardar_plantilla_pie(nombre: str, items: list) -> None:
    """Guarda (o reemplaza por nombre) una plantilla de detalle del pie.
    `items` = lista de dicts {tipo,descripcion,unidad,cantidad,pct_participacion,
    precio}. Se persiste como JSON en la tabla `pie_plantillas` (global, sirve
    para cualquier proyecto)."""
    import json
    js = json.dumps(items, ensure_ascii=False)
    conn = get_db()
    try:
        cur = conn.execute(
            "UPDATE pie_plantillas SET items_json=?, creado_en=CURRENT_TIMESTAMP"
            " WHERE nombre=?", (js, nombre)
        )
        if cur.rowcount == 0:
            conn.execute(
                "INSERT INTO pie_plantillas (nombre, items_json) VALUES (?,?)",
                (nombre, js)
            )
        conn.commit()
    finally:
        conn.close()


def listar_plantillas_pie_guardadas() -> list[tuple[int, str]]:
    """Lista (id, nombre) de las plantillas del pie guardadas por el usuario."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, nombre FROM pie_plantillas ORDER BY LOWER(nombre)"
        ).fetchall()
        return [(r['id'], r['nombre']) for r in rows]
    finally:
        conn.close()


def obtener_plantilla_pie_guardada(plantilla_id: int) -> list:
    """Devuelve la lista de ítems de una plantilla guardada (o [] si no existe)."""
    import json
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT items_json FROM pie_plantillas WHERE id=?", (plantilla_id,)
        ).fetchone()
        if not row:
            return []
        try:
            return json.loads(row['items_json'])
        except (ValueError, TypeError):
            # Fila corrupta: degradar a vacío en vez de romper el diálogo de
            # plantillas para siempre (el resto de json.loads del código ya
            # sigue este criterio).
            return []
    finally:
        conn.close()


def eliminar_plantilla_pie_guardada(plantilla_id: int) -> None:
    conn = get_db()
    try:
        conn.execute("DELETE FROM pie_plantillas WHERE id=?", (plantilla_id,))
        conn.commit()
    finally:
        conn.close()


# ─── PORTAFOLIOS ──────────────────────────────────────────────────────────────

def listar_portafolios(conn=None) -> list[dict]:
    """Lista de portafolios con conteo de proyectos asociados.
    Si ``conn`` es None, abre/cierra la conexión internamente."""
    own = conn is None
    if own:
        conn = get_db()
    rows = conn.execute(
        """SELECT p.id, p.nombre, p.color, p.descripcion, p.orden,
                  COALESCE((SELECT COUNT(*) FROM proyectos
                            WHERE portafolio_id=p.id), 0) AS n_proyectos
           FROM portafolios p ORDER BY p.orden, LOWER(p.nombre)"""
    ).fetchall()
    if own:
        conn.close()
    return [dict(r) for r in rows]


def crear_portafolio(nombre: str, color: str = '#667885',
                     descripcion: str = '') -> int:
    """Crea un portafolio nuevo. Retorna su id. Lanza si nombre duplicado."""
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO portafolios (nombre, color, descripcion) VALUES (?,?,?)",
            (nombre.strip(), color, descripcion.strip())
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def actualizar_portafolio(portafolio_id: int, nombre: str | None = None,
                          color: str | None = None,
                          descripcion: str | None = None) -> None:
    """Actualiza campos no-None de un portafolio existente."""
    if nombre is None and color is None and descripcion is None:
        return
    sets, args = [], []
    if nombre is not None:
        sets.append("nombre=?"); args.append(nombre.strip())
    if color is not None:
        sets.append("color=?"); args.append(color)
    if descripcion is not None:
        sets.append("descripcion=?"); args.append(descripcion.strip())
    args.append(portafolio_id)
    conn = get_db()
    try:
        conn.execute(f"UPDATE portafolios SET {', '.join(sets)} WHERE id=?", args)
        conn.commit()
    finally:
        conn.close()


def eliminar_portafolio(portafolio_id: int) -> None:
    """Elimina el portafolio. Los proyectos quedan con portafolio_id=NULL
    (ON DELETE SET NULL en la FK)."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM portafolios WHERE id=?", (portafolio_id,))
        conn.commit()
    finally:
        conn.close()


def mover_proyecto_portafolio(proyecto_id: int,
                              portafolio_id: int | None) -> None:
    """Asigna ``portafolio_id`` (o NULL para sin clasificar) al proyecto."""
    conn = get_db()
    try:
        conn.execute(
            "UPDATE proyectos SET portafolio_id=? WHERE id=?",
            (portafolio_id, proyecto_id)
        )
        conn.commit()
    finally:
        conn.close()


def set_color_proyecto(proyecto_id: int, hex_color: str) -> None:
    """Fija el color «post-it» del proyecto ('' = heredar el del portafolio).

    Nota: `trg_proy_upd` bumpea `modificado_en` en CUALQUIER update, así que
    cambiar el color invalida el caché de totales de esa card (se recalcula en
    segundo plano) y la sube en el orden «Más recientes». No hay forma de
    evitarlo sin tocar el trigger — el WHEN dispara también cuando se reescribe
    el mismo valor."""
    conn = get_db()
    try:
        conn.execute("UPDATE proyectos SET color=? WHERE id=?",
                     ((hex_color or '').strip(), proyecto_id))
        conn.commit()
    finally:
        conn.close()


# ── Proveedor de los insumos (issue #60) ─────────────────────────────────────
# Vive en `recursos.proveedor` (texto libre). Los listados de insumos no lo
# traen en su SQL a propósito: se anota después con UNA consulta, así quien no
# usa proveedores no paga nada y `get_insumos_*` no cambia de forma.

def proveedores_de_recursos(conn, recurso_ids) -> dict[int, str]:
    """{recurso_id: proveedor} solo de los que tienen uno."""
    ids = sorted({int(i) for i in recurso_ids if i is not None})
    out: dict[int, str] = {}
    for k in range(0, len(ids), 500):
        trozo = ids[k:k + 500]
        for r in conn.execute(
                "SELECT id, proveedor FROM recursos WHERE id IN (%s) "
                "AND TRIM(COALESCE(proveedor,'')) != ''" % ','.join('?' * len(trozo)),
                trozo):
            out[r[0]] = r[1].strip()
    return out


def anotar_proveedores(conn, insumos: list[dict]) -> bool:
    """Pone `proveedor` ('' si no tiene) en cada insumo de un listado de
    `get_insumos_*`. Devuelve True si alguno tiene proveedor: los reportes
    solo cambian entonces."""
    prov = proveedores_de_recursos(conn, (i.get('recurso_id') for i in insumos))
    for i in insumos:
        i['proveedor'] = prov.get(i.get('recurso_id'), '')
    return bool(prov)


def proveedores_existentes(conn) -> list[str]:
    """Los proveedores escritos en el catálogo, sin repetir (para autocompletar
    y para el filtro)."""
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT TRIM(proveedor) AS p FROM recursos "
        "WHERE TRIM(COALESCE(proveedor,'')) != '' ORDER BY p COLLATE NOCASE")]

