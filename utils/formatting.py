# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Formateo de números y monedas (equivale a fmt()/parseFmt() del JS + _parse_num() de Flask)."""
import functools as _functools
import inspect as _inspect
import re as _re
import unicodedata as _ud
from contextlib import contextmanager as _contextmanager
from contextvars import ContextVar as _ContextVar
from core.config import moneda_cfg


def norm_busqueda(s: str) -> str:
    return ''.join(
        c for c in _ud.normalize('NFKD', s.lower())
        if not _ud.combining(c)
    )


def fmt_num(valor: float, moneda: str = 'Soles', decimales: int = 2) -> str:
    cfg = moneda_cfg(moneda)
    sep_miles = cfg['sep_miles']
    sep_dec   = cfg['sep_dec']
    try:
        entero = int(round(abs(valor) * (10 ** decimales)))
        dec_part = str(entero % (10 ** decimales)).zfill(decimales)
        miles_part = entero // (10 ** decimales)
        miles_str = f"{miles_part:,}".replace(',', sep_miles)
        signo = '-' if valor < 0 else ''
        return f"{signo}{miles_str}{sep_dec}{dec_part}"
    except (TypeError, ValueError):
        return f"0{sep_dec}{'0' * decimales}"


def moneda_defecto() -> str:
    """Moneda de Configuración (`moneda_defecto`). La usan los catálogos
    globales —Insumos, Biblioteca de ACU—, que no pertenecen a ningún
    proyecto y por eso no tienen moneda propia (issue #1)."""
    try:
        from core.database import get_config
        return get_config('moneda_defecto', 'Soles') or 'Soles'
    except Exception:
        return 'Soles'


def fmt(valor: float, moneda: str = 'Soles', decimales: int = 2) -> str:
    cfg = moneda_cfg(moneda)
    sep_miles = cfg['sep_miles']
    sep_dec   = cfg['sep_dec']
    simbolo   = cfg['simbolo']

    try:
        entero = int(round(abs(valor) * (10 ** decimales)))
        dec_part = str(entero % (10 ** decimales)).zfill(decimales)
        miles_part = entero // (10 ** decimales)
        miles_str = f"{miles_part:,}".replace(',', sep_miles)
        signo = '-' if valor < 0 else ''
        return f"{signo}{simbolo} {miles_str}{sep_dec}{dec_part}"
    except (TypeError, ValueError):
        return f"{simbolo} 0{sep_dec}{'0' * decimales}"


# Agrupación de miles perfecta con coma: 1,000 · 12,500 · 1,234,567
_RE_MILES_COMA = _re.compile(r'^\d{1,3}(?:,\d{3})+$')
_RE_MILES_PUNTO = _re.compile(r'^\d{1,3}(\.\d{3})+$')


def parse_num(val, moneda: 'str | None' = None, *,
              mostrado: bool = False) -> float:
    """Convierte a float un número escrito por el usuario o formateado por la app.

    Acepta '21.36' y '21,36' como decimales, entiende el separador de miles
    ('1,234.56' y '1.234,56') e ignora símbolos de moneda, %, espacios y
    cualquier otro adorno ('S/ 1,234.56' → 1234.56). Devuelve 0.0 si no hay
    número.

    El separador de miles importa: las tablas de la app formatean con
    f"{v:,.2f}", así que todo valor de 4 cifras o más vuelve del widget con
    coma. Tratar esa coma como decimal partía el número (1,000.00 → error) y
    la cantidad se perdía en el cálculo.

    Con `moneda` de coma decimal, la coma es SIEMPRE decimal («12,345» son
    doce y fracción, no doce mil).  Un punto solo sigue siendo decimal —es el
    del teclado numérico— salvo en un texto `mostrado` por la app, donde
    «1.234» es agrupación de miles.
    """
    if val is None or val == '':
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    # Descartar todo lo que no sea dígito, separador o signo
    s = _re.sub(r'[^\d,.\-]', '', str(val).strip())
    neg = s.startswith('-')
    s   = s.replace('-', '')
    if not s:
        return 0.0
    if moneda and separadores(moneda)[1] == ',':
        if ',' in s and s.rfind('.') > s.rfind(','):
            s = s.replace(',', '')      # «1,234.56» pegado de fuera
        elif ',' in s:
            s = s.replace('.', '').replace(',', '.')
        elif s.count('.') > 1 or (mostrado and _RE_MILES_PUNTO.match(s)):
            s = s.replace('.', '')
        try:
            return -float(s) if neg else float(s)
        except ValueError:
            return 0.0
    if ',' in s and '.' in s:
        # Con ambos separadores, el ÚLTIMO en aparecer es el decimal
        if s.rfind(',') > s.rfind('.'):
            s = s.replace('.', '').replace(',', '.')
        else:
            s = s.replace(',', '')
    elif ',' in s:
        # Una sola clase de separador: agrupación de miles exacta → miles;
        # cualquier otra cosa ('21,36') → coma decimal
        s = s.replace(',', '') if _RE_MILES_COMA.match(s) else s.replace(',', '.')
    elif s.count('.') > 1:
        s = s.replace('.', '')   # 1.234.567 → miles (un solo punto es decimal)
    try:
        return -float(s) if neg else float(s)
    except ValueError:
        return 0.0


def parse_num_opt(val, moneda: 'str | None' = None, *,
                  mostrado: bool = False) -> 'float | None':
    """Como parse_num, pero devuelve None cuando el texto no contiene número.

    Para celdas de planilla donde «vacío» y «cero» significan cosas distintas
    (una dimensión ausente no multiplica; un 0 anularía el parcial)."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or not _re.search(r'\d', s):
        return None
    return parse_num(s, moneda, mostrado=mostrado)


# ── Fórmulas en celdas de planilla ──────────────────────────────────────────
# «2+3», «=2*1.5», «(3.20-0.25)*2», «2x3». Hasta la 3.2.8 parse_num quitaba los
# signos y «2+3» se guardaba como 23. Analizador propio (NUNCA eval), solo
# + - * / x × y paréntesis: sin potencias, así no hay cuenta que cuelgue.
_RE_FORMULA = _re.compile(r'^\s*=|\d\s*[-+*/x×]\s*[\d(.,]|\)\s*[-+*/x×]|^\s*\(')
_RE_TOK_FORMULA = _re.compile(r'\s*(?:([\d.,]+)|([-+*/x×()]))')


def es_formula(txt) -> bool:
    """True si el texto de una celda numérica es una cuenta, no un número."""
    return bool(txt) and len(str(txt)) <= 200 and bool(_RE_FORMULA.search(str(txt)))


def evaluar_formula(txt, moneda: 'str | None' = None) -> 'float | None':
    """Resultado de una cuenta escrita en una celda, o None si no se entiende.

    Cada número se lee con `parse_num` (coma o punto decimal según la
    moneda); un «=» inicial se ignora, como en Excel."""
    s = str(txt or '').strip()
    if s.startswith('='):
        s = s[1:]
    toks, pos = [], 0
    while pos < len(s):
        m = _RE_TOK_FORMULA.match(s, pos)
        if not m or m.end() == pos:
            if s[pos:].strip() == '':
                break
            return None
        num, op = m.groups()
        if num is not None:
            if not _re.search(r'\d', num):
                return None
            toks.append(('n', parse_num(num, moneda)))
        else:
            toks.append(('op', {'x': '*', '×': '*'}.get(op, op)))
        pos = m.end()
    i = 0

    def ver():
        return toks[i] if i < len(toks) else ('fin', None)

    def tomar():
        nonlocal i
        i += 1
        return toks[i - 1] if i - 1 < len(toks) else ('fin', None)

    def suma():
        v = producto()
        while ver() in (('op', '+'), ('op', '-')):
            v = v + producto() if tomar()[1] == '+' else v - producto()
        return v

    def producto():
        v = unario()
        while ver() in (('op', '*'), ('op', '/')):
            op = tomar()[1]
            w = unario()
            v = v * w if op == '*' else v / w
        return v

    def unario():
        if ver() == ('op', '-'):
            tomar()
            return -unario()
        if ver() == ('op', '+'):
            tomar()
            return unario()
        t = tomar()
        if t[0] == 'n':
            return t[1]
        if t == ('op', '('):
            v = suma()
            if tomar() != ('op', ')'):
                raise ValueError
            return v
        raise ValueError

    try:
        v = suma()
        if i != len(toks):
            return None
        return float(v)
    except (ValueError, ZeroDivisionError, RecursionError):
        return None


def texto_numero_crudo(v: float, moneda: 'str | None' = None) -> str:
    """Un número sin miles ni redondeo, con el decimal de la moneda: lo que
    queda en la celda tras resolver una fórmula."""
    t = f"{v:.10f}".rstrip('0').rstrip('.')
    if t in ('-0', ''):
        t = '0'
    return t.replace('.', separadores(moneda)[1])


def resolver_formula_celda(item, moneda: 'str | None' = None) -> bool:
    """Si la celda (un QTableWidgetItem) trae una cuenta, la reemplaza por su
    resultado —o la vacía si no se entiende, para no guardar «2+» como 2— y
    devuelve True: el setText vuelve a disparar itemChanged y ese segundo
    paso es el que recalcula y guarda."""
    txt = item.text() if item is not None else ''
    if not es_formula(txt):
        return False
    v = evaluar_formula(txt, moneda)
    item.setText(texto_numero_crudo(v, moneda) if v is not None else '')
    return True


def texto_para_editar(txt: str, moneda: 'str | None' = None) -> str:
    """El número de una celda, sin separador de miles, para abrir su editor."""
    miles, dec = separadores(moneda or '')
    if dec == '.':
        return (txt or '').replace(miles, '').strip()
    if dec in (txt or '') or len((txt or '').split(miles)) > 2:
        return txt.replace(miles, '').strip()
    return (txt or '').strip()       # «1.5» crudo: el punto es decimal


def texto_rendimiento(rendimiento, unidad='', *, decimales=2,
                      sufijo='/día') -> str:
    """Rendimiento de una partida listo para imprimir; cadena VACÍA si no tiene.

    «Sin rendimiento» no es lo mismo que 1.00: un subcontrato, un servicio o
    una partida global no dependen del rendimiento, y estampar «1.00 glb/día»
    inventa un dato que el usuario nunca puso (pedido de David Ramos, 5 sep
    2026). El cero es el centinela de «sin rendimiento» — es el que ya usaba
    `_tuxia_recalcular_mo` para negarse a recalcular.

    Único formateador del dato: lo comparten el ACU en PDF y las tres hojas de
    Excel que lo imprimen, que antes ponían «—» o «0.0000 /DÍA» cada una por
    su cuenta.
    """
    try:
        r = float(rendimiento or 0)
    except (TypeError, ValueError):
        return ''
    if r <= 0:
        return ''
    cifra = fmt_doc(r, decimales)
    u = (unidad or '').strip()
    return f"{cifra} {u}{sufijo}" if u else f"{cifra}{sufijo}"


def pad_codigo(codigo: str) -> str:
    """Normaliza código de recurso a 7 dígitos (right-pad ceros)."""
    return str(codigo).ljust(7, '0')[:7]


def superindice_unidad(txt: str) -> 'str | None':
    """«m2» → «m²», «m3» → «m³». None si el texto no es un caso a convertir.

    Sólo actúa sobre unidades enteras (letras y barras seguidas de 2 o 3):
    «m2», «cm3», «m/2». Nada de convertir el «2» de «p2x4» o de un texto
    que ya venía con el superíndice puesto.

    Devuelve None —y no el texto original— para que quien llama distinga
    «no hay nada que hacer» de «acá tenés el reemplazo» sin comparar cadenas.
    """
    m = _re.match(r'^([a-zA-Z/]+)([23])$', txt or '')
    if not m:
        return None
    return m.group(1) + ('²' if m.group(2) == '2' else '³')


def fecha_dmy(iso) -> str:
    """Fecha ISO «2026-08-29» → «29/08/2026». Lo que no sea ISO, tal cual.

    Las fechas de la BD viajan en ISO y todos los reportes las muestran en
    dd/mm/aaaa. Una sola definición: PDF y Word tenían la suya y bastaba con
    tocar una para que un reporte saliera con otra fecha que el otro.
    """
    p = str(iso or '').split('-')
    return f"{p[2]}/{p[1]}/{p[0]}" if len(p) == 3 else str(iso or '')


def fecha_local(marca) -> str:
    """Marca de la BD «2026-12-01 04:11:47» → fecha LOCAL «2026-11-30».

    `creado_en` y `modificado_en` salen de CURRENT_TIMESTAMP de SQLite, que
    está en UTC: cortadas a 10 caracteres, en Perú (UTC-5) todo lo guardado
    después de las 19:00 aparecía con la fecha de mañana. Lo que no sea una
    marca con hora (o no se entienda) se devuelve cortado como antes."""
    from datetime import datetime, timezone
    s = str(marca or '')
    try:
        dt = datetime.strptime(s[:19], '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return s[:10]
    return dt.replace(tzinfo=timezone.utc).astimezone().strftime('%Y-%m-%d')


def num_importado(val, default: float = 0.0) -> float:
    """Valor numérico leído de un archivo importado → float.

    Un mismo campo puede llegar de tres formas según de dónde venga el
    archivo, y las tres tienen que dar lo mismo:

    * **número nativo** — SQLite (Delphin) y las celdas numéricas de Excel
      devuelven int/float ya resueltos;
    * **texto** — mdb-export (PowerCost) y las celdas de TEXTO de Excel
      devuelven cadenas, que pueden traer separador de miles («1,234.56»).
      El viejo ``float(v)`` las partía en dos puntos → excepción → 0.0 en
      silencio, que es exactamente el bug que reportó un usuario en la UI
      (ver `parse_num`);
    * **ausente** — ``None`` o cadena vacía.

    ``default`` es lo que se devuelve cuando no hay número, y NO es un
    detalle: varios campos lo usan para su valor de negocio —jornada 8 h,
    rendimiento 1, participación 1—. Poner 0 ahí anularía el ACU entero, así
    que un texto sin número tampoco cae a 0: cae al default, como siempre.
    """
    if val is None or val == '':
        return default
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    n = parse_num_opt(val)
    return default if n is None else n


# Tramos del código de ítem que caben cómodos en la columna Ítem (del árbol
# y del PDF del presupuesto) sin ensancharla: «01.02.02.03.06». Con títulos
# a 9 niveles el código llega a 26 caracteres y la columna crecía hasta él,
# dejando un hueco enorme entre el ítem y la descripción de las filas
# superficiales (Marco, 9 sep 2026).
ITEM_TRAMOS_POR_LINEA = 5


def partir_item(item, sep: str = "\n", max_tramos: int = ITEM_TRAMOS_POR_LINEA) -> str:
    """Parte un código de ítem largo en líneas de `max_tramos` tramos:
    «01.02.02.03.06.01.01.01.01» → «01.02.02.03.06.» + sep + «01.01.01.01».
    El punto se queda al final de la línea para que se lea que sigue. Un
    ítem de hasta `max_tramos` tramos vuelve intacto."""
    txt = str(item or "")
    tramos = txt.split(".")
    if len(tramos) <= max_tramos:
        return txt
    lineas = [".".join(tramos[i:i + max_tramos])
              for i in range(0, len(tramos), max_tramos)]
    return (("." + sep).join(lineas[:-1]) + "." + sep + lineas[-1]) if len(lineas) > 1 else txt


# ── Números de los reportes: los separadores de la moneda del proyecto ───────
#
# Los reportes formatean cientos de números sueltos —cantidades, rendimientos,
# porcentajes— lejos de donde se conoce el proyecto. La moneda se fija una vez
# al generar el documento (`con_moneda_del_proyecto`) y `fmt_doc` la lee.

_moneda_doc: '_ContextVar[str]' = _ContextVar('moneda_del_documento', default='')


#: Proyecto del documento en curso: su tema de reportes (`core.temas`).
_proyecto_doc: '_ContextVar[int | None]' = _ContextVar('proyecto_del_documento',
                                                       default=None)


@_contextmanager
def proyecto_documento(pid):
    ficha = _proyecto_doc.set(pid)
    try:
        yield
    finally:
        _proyecto_doc.reset(ficha)


def proyecto_en_curso() -> 'int | None':
    return _proyecto_doc.get()


@_contextmanager
def moneda_documento(moneda: str):
    ficha = _moneda_doc.set(moneda or '')
    try:
        yield
    finally:
        _moneda_doc.reset(ficha)


def separadores(moneda: 'str | None' = None) -> tuple:
    """(miles, decimal) de `moneda` o, sin ella, la del documento en curso."""
    m = moneda if moneda is not None else _moneda_doc.get()
    if not m:
        return ',', '.'
    cfg = moneda_cfg(m)
    return cfg['sep_miles'], cfg['sep_dec']


def con_separadores(texto: str, moneda: 'str | None' = None) -> str:
    """«1,234.56» (formato de Python) → con los separadores de la moneda."""
    miles, dec = separadores(moneda)
    if (miles, dec) == (',', '.'):
        return texto
    return texto.translate({ord(','): miles, ord('.'): dec})


def fmt_doc(v, dec: int = 2, *, moneda: 'str | None' = None,
            miles: bool = True) -> str:
    """Número sin símbolo con los separadores de la moneda. En Soles es
    exactamente `f'{v:,.{dec}f}'` (o sin miles, para los porcentajes)."""
    n = float(v or 0)
    return con_separadores(f'{n:,.{dec}f}' if miles else f'{n:.{dec}f}', moneda)


def fmt_pct(v, dec: int = 1, *, moneda: 'str | None' = None) -> str:
    return fmt_doc(v, dec, moneda=moneda, miles=False) + '%'


def con_moneda_del_proyecto(fn):
    """Decorador de los generadores de reportes: fija la moneda del documento
    a partir de su argumento `proy`, `pid`/`proyecto_id`, `val_id` o `req_id`."""
    firma = _inspect.signature(fn)

    @_functools.wraps(fn)
    def envoltura(*a, **k):
        pid = None
        try:
            args = firma.bind_partial(*a, **k).arguments
            pid = _pid_de_args(args)
            moneda = _moneda_de_args(args)
        except Exception:
            moneda = None            # sin proyecto a la vista: lo que haya
        with proyecto_documento(pid if pid is not None else _proyecto_doc.get()):
            if moneda is None:
                return fn(*a, **k)
            with moneda_documento(moneda):
                return fn(*a, **k)
    return envoltura


def _pid_de_args(args: dict) -> 'int | None':
    proy = args.get('proy')
    if proy is not None and 'id' in proy.keys():
        return proy['id']
    for nombre in ('pid', 'proyecto_id'):
        if args.get(nombre) is not None:
            return args[nombre]
    for nombre, tabla in (('val_id', 'valorizaciones'), ('req_id', 'requerimientos')):
        if args.get(nombre) is not None:
            from core.database import get_db
            conn = get_db()
            try:
                f = conn.execute(f"SELECT proyecto_id FROM {tabla} WHERE id=?",
                                 (args[nombre],)).fetchone()
            finally:
                conn.close()
            return f[0] if f else None
    return None


def _moneda_de_args(args: dict) -> 'str | None':
    proy = args.get('proy')
    if proy is not None:
        return (proy['moneda'] if 'moneda' in proy.keys() else None) or None
    for nombre, sql in (
            ('pid', "SELECT moneda FROM proyectos WHERE id=?"),
            ('proyecto_id', "SELECT moneda FROM proyectos WHERE id=?"),
            ('val_id', "SELECT p.moneda FROM proyectos p JOIN valorizaciones v"
                       " ON v.proyecto_id=p.id WHERE v.id=?"),
            ('req_id', "SELECT p.moneda FROM proyectos p JOIN requerimientos r"
                       " ON r.proyecto_id=p.id WHERE r.id=?")):
        if args.get(nombre) is not None:
            from core.database import get_db
            conn = get_db()
            try:
                f = conn.execute(sql, (args[nombre],)).fetchone()
            finally:
                conn.close()
            return (f['moneda'] or 'Soles') if f else None
    return None


def siguiente_codigo(prefijo: str, existentes) -> str:
    """Primer código libre bajo `prefijo` ('' = raíz): «01» → «01.05».

    Los números se comparan como números: si el grupo pasó de 99 hijas y usa
    tres dígitos («01.001»), «01.01» NO está libre. El ancho sigue al del
    grupo, dos dígitos como mínimo."""
    ini = f'{prefijo}.' if prefijo else ''
    usados, ancho = set(), 2
    for it in existentes:
        cola = (it or '')[len(ini):]
        if (it or '').startswith(ini) and cola.isdecimal():
            usados.add(int(cola))
            ancho = max(ancho, len(cola))
    n = 1
    while n in usados:
        n += 1
    return f'{ini}{n:0{ancho}d}'


# ── Montos en letras («Son: … CON 00/100 SOLES») ─────────────────────────────

_UNIDADES = (
    '', 'uno', 'dos', 'tres', 'cuatro', 'cinco', 'seis', 'siete', 'ocho',
    'nueve', 'diez', 'once', 'doce', 'trece', 'catorce', 'quince',
    'dieciséis', 'diecisiete', 'dieciocho', 'diecinueve', 'veinte',
    'veintiuno', 'veintidós', 'veintitrés', 'veinticuatro', 'veinticinco',
    'veintiséis', 'veintisiete', 'veintiocho', 'veintinueve')
_DECENAS = ('', '', '', 'treinta', 'cuarenta', 'cincuenta', 'sesenta',
            'setenta', 'ochenta', 'noventa')
_CENTENAS = ('', 'ciento', 'doscientos', 'trescientos', 'cuatrocientos',
             'quinientos', 'seiscientos', 'setecientos', 'ochocientos',
             'novecientos')


def _hasta_999(n: int) -> str:
    if n == 100:
        return 'cien'
    c, r = divmod(n, 100)
    if r < 30:
        resto = _UNIDADES[r]
    else:
        d, u = divmod(r, 10)
        resto = _DECENAS[d] + (f' y {_UNIDADES[u]}' if u else '')
    return f'{_CENTENAS[c]} {resto}'.strip()


def _apocope(txt: str) -> str:
    """Delante de «mil», «millones»…: «veintiuno» → «veintiún», «uno» → «un»."""
    if txt.endswith('veintiuno'):
        return txt[:-len('veintiuno')] + 'veintiún'
    return txt[:-1] if txt.endswith('uno') else txt


def entero_a_letras(n: int) -> str:
    """Entero en letras, sin tope de tamaño. Escala larga, la del español:
    mil millones = 10⁹, un billón = 10¹²."""
    if n == 0:
        return 'cero'
    if n < 0:
        return 'menos ' + entero_a_letras(-n)
    out = []
    for escala, singular, plural in ((10 ** 12, 'un billón', 'billones'),
                                     (10 ** 6, 'un millón', 'millones'),
                                     (1000, 'mil', 'mil')):
        grupo, n = divmod(n, escala)
        if grupo == 1:
            out.append(singular)
        elif grupo:
            out.append(f'{_apocope(entero_a_letras(grupo))} {plural}')
    if n:
        out.append(_hasta_999(n))
    return ' '.join(out)


def moneda_plural(moneda: str) -> str:
    """Nombre de la moneda para la línea «Son: … CON 00/100 <MONEDA>»."""
    return {
        'Dólares': 'DÓLARES AMERICANOS',
    }.get(moneda or 'Soles', str(moneda or 'Soles').upper())


def monto_en_letras(monto: float, moneda: str = 'Soles') -> str:
    """'CIENTO OCHENTA Y UN MIL TRESCIENTOS CON 28/100 SOLES'.

    Única para todos los reportes. Parte del texto a dos decimales, el mismo
    que se imprime en cifras: letras y números no pueden discrepar."""
    try:
        texto = f'{float(monto or 0):.2f}'
    except (TypeError, ValueError):
        texto = '0.00'
    neg = texto.startswith('-') and float(texto) != 0
    entero, centavos = texto.lstrip('-').split('.')
    letras = entero_a_letras(int(entero)).upper()
    return (f"{'MENOS ' if neg else ''}{letras} CON {centavos}/100 "
            f"{moneda_plural(moneda)}")
