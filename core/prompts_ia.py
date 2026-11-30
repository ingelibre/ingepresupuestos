# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Lo que se le pide a una IA al redactar documentos del expediente: un solo
dueño para la IA de la app (`core.ai_specs`) y los pedidos del MCP
(`core.mcp_prompts`).

Solo biblioteca estándar: lo importa `core.mcp_stdio`, que corre sin Qt ni
SQLite.
"""
from __future__ import annotations

import re

# ── Especificaciones técnicas ─────────────────────────────────────────────

#: Secciones de una especificación, en orden. La 2 y la 3 se comparan con el
#: ACU en `set_specs` (ver `insumos_nombrados`).
SECCIONES_SPEC = ("DESCRIPCIÓN", "MATERIALES", "EQUIPOS Y HERRAMIENTAS",
                  "MÉTODO DE EJECUCIÓN", "CONTROL DE CALIDAD",
                  "MÉTODO DE MEDICIÓN", "FORMA DE PAGO")


def formato_especificacion() -> str:
    """Estructura y reglas de redacción de UNA especificación (formato
    peruano de expediente técnico)."""
    secciones = "\n".join(f"{n}. {s}" for n, s in enumerate(SECCIONES_SPEC, 1))
    return f"""Redacta las especificaciones técnicas con estas secciones, en este orden:
{secciones}

- MATERIALES y EQUIPOS Y HERRAMIENTAS: solo los insumos del análisis de costos unitarios de la partida, con sus características; no agregues otros. Si la partida no tiene análisis, dilo en vez de inventarlos.
- MÉTODO DE EJECUCIÓN: la secuencia de trabajo, de la preparación al acabado.
- CONTROL DE CALIDAD: ensayos, tolerancias y criterios de aceptación propios de la partida.
- MÉTODO DE MEDICIÓN: según la unidad de medida de la partida (m3, m2, ml, kg, und, glb…), cómo se mide lo ejecutado.
- FORMA DE PAGO: se paga por esa misma unidad al precio unitario del contrato, que compensa materiales, mano de obra, equipos, herramientas e imprevistos.
- Cita normas (RNE, NTP, ASTM) solo cuando apliquen de verdad a la partida y estés seguro del número.
- Si el contexto de la obra indica condiciones especiales (gran altitud, clima frío o lluvioso, suelo agresivo o de baja capacidad, zona sísmica alta, difícil acceso, falta de servicios…), refléjalas en materiales, método de ejecución y control de calidad (curado y protección contra heladas, aditivos, tiempos de transporte…).
- NO incluyas ningún título ni encabezado al inicio del texto: comienza directamente con "1. DESCRIPCIÓN".
- Texto formal y técnico, ajustado a la normativa peruana. Máximo 600 palabras.
- Sin markdown: texto plano, cada sección con su número y su título en MAYÚSCULAS en una línea propia; los insumos en líneas que empiezan con «- »."""


# Palabras que no identifican un insumo: «herramientas manuales» es el %MO
# de casi todos los ACU, el agua rara vez se analiza, y las normas no son
# insumos. Mejor callar que avisar en falso.
_GENERICAS = frozenset("""
herramienta herramientas manual manuales menor menores equipo equipos
material materiales insumo insumos varios otros otro diversos accesorios
elemento elementos utiles util agua personal mano obra seguridad epp
implementos implemento proteccion norma normas ntp astm rne aci iso
pala palas pico picos carretilla carretillas buggy buggies barreta barretas
comba combas martillo martillos nivel niveles wincha winchas plancha planchas
frotacho frotachos regla reglas cordel cordeles badilejo badilejos serrucho
serruchos cincel cinceles escalera escaleras balde baldes lampa lampas
rastrillo rastrillos manguera mangueras andamio andamios tizador tiza
tamano capacidad resistencia densidad dimension dimensiones color espesor
calidad peso forma acabado durabilidad caracteristicas especificaciones
""".split())

# Una partida global (un servicio, un «kit», un subcontrato) detalla en el
# texto lo que el ACU no abre: ahí no se compara.
_UNIDADES_GLOBALES = frozenset("glb gbl global est serv sg lote kit".split())

# Sin significado propio para decidir de qué insumo se habla.
_VACIAS = frozenset("""
de del la las el los y o para con sin por en a al un una unos unas tipo
segun cada todo todos toda todas se debe deben debera deberan sera seran
uso usar utilizar utilizara utilizaran empleo emplear empleara ser es son
como sus su que cual
""".split())

# Familias: nombrar una cuenta como nombrar cualquiera de las otras.
_FAMILIAS = (
    {"agregado", "agregados", "piedra", "arena", "hormigon", "grava",
     "confitillo", "afirmado", "chancada", "ripio", "over", "arido",
     "aridos", "zarandeada"},
    {"concreto", "mortero", "mezcla", "cemento", "lechada", "premezclado"},
    {"acero", "fierro", "varilla", "varillas", "barra", "barras",
     "corrugado", "corrugada"},
    {"madera", "tabla", "tablas", "tablon", "triplay", "encofrado",
     "encofrados", "listones", "liston"},
    {"gasolina", "petroleo", "diesel", "combustible"},
    {"ladrillo", "ladrillos", "bloque", "bloques", "bloqueta", "bloquetas"},
    {"compactadora", "compactador", "plancha", "vibroapisonador",
     "apisonador", "rodillo"},
    {"pintura", "esmalte", "latex", "barniz", "imprimante"},
    {"tuberia", "tubo", "tubos", "tuberias"},
)


def _raiz(t: str) -> str:
    """Plural y género fuera: «alambres» = «alambre», «tablones» = «tablón»."""
    if len(t) > 4 and t.endswith("s"):
        t = t[:-1]
    return t[:-1] if len(t) > 4 and t[-1] in "aeo" else t


def _palabras(texto: str, norm) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", norm(texto)) if len(w) >= 3]


_CABECERA = re.compile(r"^\s*(\d{1,2})\s*[.)]\s*([^\W\d_].*?)\s*:?\s*$")
_VINETA = re.compile(r"^\s*(?:[-•*·–]|[a-z]\)|\d{1,2}\.\d{1,2}\.?)\s+(.+)$")


def _secciones_insumos(texto: str, norm) -> list[str]:
    """Líneas de viñeta dentro de MATERIALES y EQUIPOS (y HERRAMIENTAS)."""
    out, dentro = [], False
    for linea in texto.splitlines():
        m = _CABECERA.match(linea)
        if m and len(m.group(2)) <= 70 and m.group(2).upper() == m.group(2):
            cab = norm(m.group(2))
            dentro = cab.startswith(("materiales", "equipo", "herramienta"))
            continue
        if dentro:
            v = _VINETA.match(linea)
            if v:
                out.append(v.group(1))
    return out


def _nombre_de(vineta: str) -> str | None:
    """«Cemento Portland: debe cumplir…» → «Cemento Portland». Lo que pase
    de seis palabras es una frase, no un nombre: se ignora."""
    nombre = re.split(r"\s*[:(]|\s[–-]\s|,", vineta, maxsplit=1)[0]
    nombre = nombre.strip().rstrip(".;").strip()
    palabras = nombre.lower().split()
    if not nombre or len(palabras) > 6 or _VERBOS & set(palabras):
        return None
    return nombre


_VERBOS = frozenset("""es son será serán sera seran debe deben deberá deberán
debera deberan tendrá tendra tiene tienen llevará llevara""".split())


def _se_parece(a: str, conocidas: set) -> bool:
    """Misma raíz, o un prefijo común largo («sillería» ≈ «sillar»)."""
    if a in conocidas:
        return True
    for b in conocidas:
        n = 0
        for x, y in zip(a, b):
            if x != y:
                break
            n += 1
        if n >= 4 and n >= 0.6 * min(len(a), len(b)):
            return True
    return False


def acu_global(insumos: list[tuple[str, str, str]]) -> bool:
    """(descripción, tipo, unidad) de un ACU que no detalla sus insumos: un
    subcontrato, un insumo por global o uno solo que es la partida entera
    («SEGURIDAD Y SEÑALIZACIÓN EN OBRA»). Su texto no se compara."""
    if len(insumos) == 1:
        return True
    for _d, tipo, und in insumos:
        u = (und or "").strip().lower().rstrip(".")
        if tipo == "SC" or u in _UNIDADES_GLOBALES:
            return True
    return False


def insumos_nombrados(texto: str, insumos: list[str], norm) -> list[str]:
    """Los insumos que el texto nombra en MATERIALES o EQUIPOS y que no están
    entre `insumos` (las descripciones del ACU, con sub-partidas abiertas).

    Compara la primera palabra con significado del nombre (el sustantivo:
    «Vibrador de concreto» → vibrador), sin tildes ni mayúsculas, con plural
    y familias tolerados. Lo genérico (herramientas manuales, agua, normas)
    no avisa nunca."""
    del_acu = {_raiz(w) for d in insumos for w in _palabras(d, norm)}
    for fam in _FAMILIAS:
        if del_acu & {_raiz(w) for w in fam}:
            del_acu |= {_raiz(w) for w in fam}
    faltan = []
    for v in _secciones_insumos(texto, norm):
        nombre = _nombre_de(v)
        if not nombre:
            continue
        cabeza = next((w for w in _palabras(nombre, norm)
                       if w not in _VACIAS), None)
        if cabeza is None or cabeza in _GENERICAS:
            continue
        if not _se_parece(_raiz(cabeza), del_acu) and nombre not in faltan:
            faltan.append(nombre)
    return faltan


# ── Memoria descriptiva ───────────────────────────────────────────────────

def formato_memoria() -> str:
    """Las 10 secciones y las reglas de la memoria descriptiva (expediente
    técnico peruano)."""
    return """Estructura OBLIGATORIA (desarrolla las 10 secciones, numeradas):
1. NOMBRE DEL PROYECTO (nombre en mayúsculas, CUI si aplica, tipo de intervención)
2. ANTECEDENTES (contexto del problema, infraestructura existente, justificación de la necesidad/urgencia, marco normativo si es emergencia)
3. JUSTIFICACIÓN (3.1 Social, 3.2 Técnica con normas NTP/ASTM, 3.3 Económica con relación beneficio/costo)
4. LOCALIZACIÓN DEL PROYECTO (departamento, provincia, distrito, localidad; altitud y zona; coordenadas UTM referenciales si se conocen)
5. VÍAS DE COMUNICACIÓN (rutas desde la capital regional, distancias, tiempos, estado de las vías)
6. OBJETIVOS GENERALES Y ESPECÍFICOS (6.1 objetivo general; 6.2 entre 8 y 12 objetivos específicos numerados y medibles)
7. METAS DEL PROYECTO (7.1 metas físicas con cantidades y unidades a partir de los componentes; 7.2 metas sociales)
8. PRESUPUESTO DEL PROYECTO (reproduce el RESUMEN DE COSTOS entregado tal cual —con todos sus rubros y el PRESUPUESTO TOTAL— y escribe el monto total EN LETRAS tal como aparece en la línea «SON: …»; agrega el costo por beneficiario si hay datos)
9. PLAZO DE EJECUCIÓN (plazo total en días calendario, fases, justificación del plazo)
10. MODALIDAD DE EJECUCIÓN PRESUPUESTARIA (modalidad, marco legal aplicable, justificación, financiamiento)

CONSIDERACIONES:
- Lenguaje técnico-profesional, formal, tercera persona impersonal.
- Cita normas técnicas peruanas (NTP, RNE) y ASTM cuando corresponda. Adapta el marco normativo al TIPO DE INTERVENCIÓN indicado: para «Proyecto de inversión» o «IOARR» menciona el DL N° 1252 (Invierte.pe), el CUI y la Ley N° 30225; para «Ficha de emergencia» menciona la Ley N° 29664 (SINAGERD) y el DS de emergencia (sin CUI); para «Mantenimiento» trátalo como ACTIVIDAD de mantenimiento (sin CUI, sin Invierte.pe).
- Si los ANTECEDENTES indican condiciones especiales (altitud, clima, suelo, acceso, sismo), refléjalas en la justificación técnica y el plazo.
- Datos específicos y cuantificados; evita generalidades.
- SALIDA EN TEXTO PLANO (sin markdown, sin #, sin asteriscos). Títulos de sección en MAYÚSCULAS y numerados. NO incluyas un título «MEMORIA DESCRIPTIVA» al inicio (el reporte ya lo agrega): comienza directamente con «1. NOMBRE DEL PROYECTO»."""


_MONTO = re.compile(r"(?<![\d.,])\d{1,3}(?:[.,\u00a0\u202f ]\d{3})+(?:[.,]\d{1,2})?"
                    r"(?![\d])|(?<![\d.,])\d{4,}(?:[.,]\d{1,2})?(?![\d])")


def _a_numero(txt: str) -> float | None:
    """«1,234,567.89», «1.234.567,89» o «1 234 567,89» → 1234567.89."""
    t = re.sub(r"[\u00a0\u202f ]", "", txt)
    m = re.search(r"[.,](\d{1,2})$", t)
    ent, dec = (t[:m.start()], m.group(1)) if m else (t, "0")
    ent = re.sub(r"[.,]", "", ent)
    try:
        return float(f"{ent}.{dec}")
    except ValueError:
        return None


def totales_citados(texto: str, norm) -> list[float]:
    """Montos que el texto da como TOTAL del presupuesto: en una línea que
    dice «presupuesto total», «monto total», «costo total» o «valor
    referencial». Los demás números (metas, rubros) no se miran."""
    out = []
    for linea in texto.splitlines():
        n = norm(linea)
        if not re.search(r"(presupuesto|monto|costo|valor) (total|referencial)"
                         r"|total (del presupuesto|de la obra|general)", n):
            continue
        for m in _MONTO.finditer(linea):
            v = _a_numero(m.group(0))
            if v is not None and v >= 1000 and not 1900 <= v <= 2100:
                out.append(v)
    return out


# ── Cronograma de obra ────────────────────────────────────────────────────

def reglas_secuencia_obra() -> str:
    """La secuencia constructiva típica de una obra peruana, para decidir las
    predecesoras (la usan «Auto-programar con IA» y el pedido del MCP)."""
    return """- ORDEN INTERNO EN ESTRUCTURAS (no invertir): acero corrugado/refuerzo → encofrado → concreto armado/vaciado. Primero se ARMA el acero, luego se ENCOFRA, después se VACÍA el concreto.
- ORDEN CONSTRUCTIVO GLOBAL:
   obras provisionales y trabajos preliminares (trazo, replanteo, demolición)
   → movimiento de tierras (excavación, relleno, eliminación)
   → concreto simple (solado, falsa zapata, cimiento corrido)
   → concreto armado por elementos: cimentación (zapatas, vigas de cimentación) → columnas y placas → vigas y losas
   → arquitectura: albañilería (muros, tabiques) → revoques y tarrajeos → pisos (contrapiso, acabado) → carpintería, vidrios y cerrajería (en paralelo) → pintura
   → instalaciones sanitarias y eléctricas, EN PARALELO con la estructura y la arquitectura que las alojan
   → varios y limpieza final
- PARTIDAS NO CRÍTICAS (corren en paralelo DESDE EL DÍA 1, no dependen de nada y NO son predecesoras de nadie): obras provisionales (cartel de obra, caseta de guardianía, almacén, comedor, baños químicos, agua y energía para la obra); fletes, movilización y desmovilización de equipos; seguridad y salud en obra (SST), señalización, EPP; limpieza permanente durante la obra. Son administrativas o logísticas: NO forman parte de la ruta crítica.
- La ruta crítica pasa por las partidas estructurales y de mayor incidencia: movimiento de tierras → cimentación → estructuras → albañilería → acabados.
- Partidas similares del mismo nivel (varios tipos de zapatas, varios muros) pueden tener la misma predecesora y ejecutarse en paralelo."""
