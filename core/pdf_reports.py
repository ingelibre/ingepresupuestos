# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Generación nativa de reportes PDF con QTextDocument + QPdfWriter.

Diseño profesional Elementary OS:
- Portada con marca y datos del proyecto
- Encabezado con banda naranja en cada página
- Tablas con filas alternadas y bordes finos
- Pie con paginación, nombre del proyecto y fecha
- Tipografía limpia (system sans-serif)

Tipos de reporte:
- presupuesto       — listado de partidas + totales
- acus              — análisis de costos unitarios por partida
- insumos           — insumos consolidados del proyecto
- resumen_ejecutivo — 1 página: KPIs + distribución MO/MAT/EQ + top 5
- completo          — todos los anteriores en un solo PDF
"""
from __future__ import annotations

import re
import io
import json
import os
from contextvars import ContextVar
from datetime import datetime
from html import escape
from typing import Optional

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QRectF, QSizeF, Qt
from PySide6.QtGui import (
    QFont, QFontMetricsF,
    QBrush, QColor, QFont, QFontMetrics, QPageLayout, QPageSize, QPainter,
    QPdfWriter, QPen, QTextCharFormat, QTextCursor, QTextDocument,
)

from core.database import (
    calcular_totales, cuadrilla_reporte, es_herramienta_pct, get_acu_items, get_config, get_db,
    get_decimales_ppto, get_decimales_metrado, get_decimales_cant_acu, get_insumos_proyecto,
    get_insumos_para_partidas, nota_desperdicio, set_config, _orden_mo, _rn,
)
from core.paises import etiqueta_tributaria
from core import reporte_sub as _RS
from utils.formatting import (con_moneda_del_proyecto, con_separadores,
                             fecha_dmy as _dmy, fmt as _fmt_money, fmt_doc,
                             fmt_pct, ITEM_TRAMOS_POR_LINEA,
                             moneda_plural, monto_en_letras, texto_rendimiento)

# ── Configuración de formato (editable por el usuario) ───────────────────────
# Las claves se leen desde la tabla `configuracion`; los defaults aquí abajo se
# usan si no hay valor guardado.
FORMATO_CLAVES = {
    'rep_empresa_nombre':   'ingePresupuestos',
    'rep_empresa_subtitulo':'Sistema de Presupuestos de Obra Pública',
    'rep_empresa_ruc':      '',         # aparecen en la portada, bajo la firma
    'rep_empresa_direccion':'',
    'rep_empresa_telefono': '',
    'rep_color_marca':      '#F37329',
    'rep_color_marca_dk':   '#C0621A',
    'rep_logo_b64':         '',         # PNG en base64 (sin prefijo data:)
    'rep_logo_escala':      '100',      # % del tamaño base del logo (50–200)
    'rep_escala_texto':     '100',      # % del texto del cuerpo del PDF — pasos fijos ESCALAS_TEXTO
    # Tipografía del cuerpo del PDF: '' = la de siempre (Inter o la del tema),
    # 'estrecha' = Roboto Condensed, empaquetada en resources/fonts. Para
    # montos de miles de millones (pesos colombianos, issue #49): las cifras
    # entran en su columna sin estrecharlas una por una.
    'rep_fuente':           '',
    'rep_pie_izquierdo':    '',         # texto opcional adicional en pie
    'rep_pie_central':      '',         # si vacío, usa fecha
    'rep_pie_derecho':      '',         # si vacío, usa "Página X de N"
    # Dejar el texto en blanco significa «usa el valor por defecto», así que no
    # había forma de decir «acá NO va nada»: David Ramos escribió un punto en el
    # pie central para vaciarlo (5 sep 2026). Estas tres banderas son ese «nada»
    # explícito — '1' oculta el hueco entero.
    'rep_pie_izq_oculto':   '0',
    'rep_pie_cen_oculto':   '0',
    'rep_pie_der_oculto':   '0',
    # Encabezado de cada página (logo, razón social, título del reporte). Al
    # ocultarlo el cuerpo sube y recupera esa franja — entran más filas por
    # hoja, que es lo que el usuario busca al quitarlo.
    'rep_encabezado_oculto': '0',
    # El pie entero (línea + tres textos). Marco, 8 sep 2026: «debería haber
    # una opción para desactivar todo el pie así como con el encabezado».
    'rep_pie_oculto': '0',
    # Solo la línea que separa el pie del cuerpo. '1' = los textos del pie
    # siguen, la línea no: David Ramos (16 sep 2026) la quería fuera para
    # que sellos y firmas no la crucen cuando el margen no alcanza.
    'rep_pie_linea_oculta': '0',
    # Leyenda del Gantt (Tarea / Crítica / Hito / Dependencia / Hoy / Fin
    # plazo) bajo el pie del PDF del Gantt. '1' = no imprimirla.
    'rep_gantt_leyenda_oculta': '0',
    # Reporte de presupuesto (apagadas = como siempre): qué partes del precio
    # unitario salen en columna propia —códigos de tipo separados por coma,
    # «MO,MAT,EQ,SC» (issue #54)— y si la especificación técnica se imprime
    # debajo de cada partida (issue #41).
    'rep_ppto_desglose': '',
    'rep_ppto_especificacion': '0',
    # Herramientas manuales (% de la mano de obra): '1' = imprimir solo su
    # monto, sin unidad, porcentaje ni precio, en ACU, insumos y
    # adquisiciones (issue #42). Ningún cálculo cambia.
    'rep_herr_solo_monto': '0',
    # Márgenes del papel en milímetros. Los valores por defecto son los que
    # el PDF tuvo siempre (0.6″ laterales, 0.7″ abajo, 0.6″ arriba sin
    # encabezado): con ellos sale idéntico. El superior mueve juntos el
    # encabezado y el cuerpo; el inferior, el pie y el final del cuerpo.
    # Pedido de David Ramos (7 sep 2026): «una opción para configurar los
    # márgenes».
    'rep_margen_sup':       '15',
    'rep_margen_inf':       '18',
    'rep_margen_izq':       '15',
    'rep_margen_der':       '15',
    # Colores de los títulos en los reportes: esquema activo y esquemas
    # guardados por el usuario (JSON). Ver ESQUEMAS_FABRICA.
    'rep_esquema_titulos':  'clasico',
    'rep_esquemas_titulos': '',
    # Franjas de imagen de la empresa (issue #14): su membrete arriba y su
    # tira de logos abajo, PNG/JPG en base64. Cada una REEMPLAZA a su banda
    # de texto (decisión de Marco, 21-10-2026); en el pie, el número de
    # página sigue saliendo encima de la franja. Vacías = como siempre.
    'rep_cabecera_img_b64': '',
    'rep_pie_img_b64':      '',
}

# ── Colores de los títulos de los reportes ───────────────────────────────────
# Un ESQUEMA es un juego de NUEVE colores (`N_NIVELES`), uno por nivel de
# título; hasta el 9 sep 2026 eran cinco, y un esquema propio guardado con
# cinco se completa con los de Clásico del 6 al 9. Los de
# fábrica viven acá; los del usuario, en `rep_esquemas_titulos` (JSON). El
# activo se elige en `rep_esquema_titulos`. «Clásico» son los colores de
# siempre —los mismos de `theme.NIVEL_FG`—, así que una instalación sin
# estas claves imprime igual que antes. Solo afecta a los reportes (PDF,
# Excel); en pantalla el árbol y el Gantt siguen con los del tema. Pedido de
# David Ramos (5 sep 2026): «alguna configuración para el color de los
# títulos, que se pueda guardar».
# `sub` es el color de la cabecera de sub-presupuesto (proyectos con varios):
# en Clásico es el slate-800 que el PDF usó siempre. Hasta el 8 sep 2026 el
# Excel del Presupuesto lo pintaba de naranja oscuro por su cuenta (Marco:
# «en el PDF aparece negro y en Excel de otro color»).
from utils.theme import NIVEL_FG as _NIVEL_FG_TEMA, NIVEL_MAX as N_NIVELES  # noqa: E402

ESQUEMAS_FABRICA = {
    'clasico':   {'nombre': 'Clásico', 'sub': '#1F2A38',
                  'colores': [_NIVEL_FG_TEMA[n] for n in range(1, N_NIVELES + 1)]},
    'sobrio':    {'nombre': 'Sobrio (grises)', 'sub': '#1F2A38',
                  'colores': ['#1F2A38', '#2E3C52', '#485A6C', '#64748B', '#64748B',
                              '#64748B', '#64748B', '#64748B', '#64748B']},
    'azul':      {'nombre': 'Azul corporativo', 'sub': '#082A66',
                  'colores': ['#0B3D91', '#0D52BF', '#1E6FD9', '#3B82C4', '#5B7FA6',
                              '#5B7FA6', '#5B7FA6', '#5B7FA6', '#5B7FA6']},
    'verde':     {'nombre': 'Verde', 'sub': '#0F3D14',
                  'colores': ['#1B5E20', '#2E7D32', '#388E3C', '#4E8A5A', '#6B8F71',
                              '#6B8F71', '#6B8F71', '#6B8F71', '#6B8F71']},
    'monocromo': {'nombre': 'Monocromo (negro)', 'sub': '#000000',
                  'colores': ['#000000'] * N_NIVELES},
}
ESQUEMA_DEFECTO = 'clasico'
_HEX = re.compile(r'^#[0-9A-Fa-f]{6}$')


def esquemas_titulos(formato: dict | None = None) -> dict:
    """Todos los esquemas: los de fábrica y después los del usuario, cada
    uno ``{'nombre', 'colores': [N_NIVELES hex], 'fabrica': bool}``. Un
    esquema de usuario mal formado se ignora; un color inválido —o uno que
    falta, como del 6 al 9 en los guardados antes del 9 sep 2026— cae al de
    Clásico."""
    fmt = formato if formato is not None else get_formato()
    out = {k: {'nombre': v['nombre'], 'colores': list(v['colores']), 'sub': v['sub'],
               'fabrica': True}
           for k, v in ESQUEMAS_FABRICA.items()}
    crudo = fmt.get('rep_esquemas_titulos') or ''
    try:
        propios = json.loads(crudo) if crudo else {}
    except (TypeError, ValueError):
        propios = {}
    base = ESQUEMAS_FABRICA[ESQUEMA_DEFECTO]['colores']
    if isinstance(propios, dict):
        for k, v in propios.items():
            if not isinstance(v, dict) or k in out:
                continue
            cols = v.get('colores') or []
            if not isinstance(cols, list):
                continue
            cols = [c if isinstance(c, str) and _HEX.match(c) else base[i]
                    for i, c in enumerate((cols + base[len(cols):])[:N_NIVELES])]
            sub = v.get('sub')
            if not (isinstance(sub, str) and _HEX.match(sub)):
                sub = ESQUEMAS_FABRICA[ESQUEMA_DEFECTO]['sub']
            out[str(k)] = {'nombre': str(v.get('nombre') or k), 'colores': cols,
                           'sub': sub, 'fabrica': False}
    return out


def colores_titulos(formato: dict | None = None) -> dict[int, str]:
    """Color por nivel de título del esquema activo: claves 1–N_NIVELES son
    los niveles y la clave 0 es la cabecera de sub-presupuesto. Si el esquema
    activo no existe —se borró, o el nombre está mal— cae a Clásico."""
    fmt = formato if formato is not None else get_formato()
    todos = esquemas_titulos(fmt)
    clave = str(fmt.get('rep_esquema_titulos') or ESQUEMA_DEFECTO)
    esq = todos.get(clave, todos[ESQUEMA_DEFECTO])
    out = {i + 1: esq['colores'][i] for i in range(N_NIVELES)}
    out[0] = esq['sub']
    return out


# Márgenes: tope y piso en mm. Por debajo de 5 las impresoras no imprimen;
# por encima de 40 en A4 retrato el cuerpo se queda sin ancho útil.
MARGEN_MIN_MM = 5
MARGEN_MAX_MM = 40
MARGENES_CLAVES = ('rep_margen_sup', 'rep_margen_inf',
                   'rep_margen_izq', 'rep_margen_der')


# Claves antiguas de «Configuración → Datos de empresa». Esa tarjeta guardaba
# su propio juego `empresa_*` y solo copiaba DOS campos a `rep_*` al pulsar
# Guardar, así que había dos verdades y el usuario no sabía cuál mandaba. Los
# valores se migran UNA vez en `database.init_db` y las claves viejas se
# borran; NO leerlas como fallback aquí — si no, «quitar el logo» lo
# resucitaría desde la clave antigua en el siguiente arranque.
LEGACY_EMPRESA = {
    'rep_empresa_nombre':    'empresa_nombre',
    'rep_empresa_ruc':       'empresa_ruc',
    'rep_empresa_direccion': 'empresa_direccion',
    'rep_empresa_telefono':  'empresa_telefono',
    'rep_logo_b64':          'empresa_logo_b64',
}


def formato_propio() -> dict:
    """Lo que guardó el usuario, SIN tema. Es lo que se edita y se vuelve a
    guardar; para dibujar un documento, `get_formato`."""
    # Una sola consulta: clave por clave eran ~33 conexiones a la BD, y cada
    # reporte pide el formato varias veces (benchmark del 29-11-2026). Misma
    # regla que `get_config(k, default) or default`.
    claves = list(FORMATO_CLAVES)
    conn = get_db()
    try:
        guardado = dict(conn.execute(
            f"SELECT clave, valor FROM configuracion WHERE clave IN "
            f"({','.join('?' * len(claves))})", claves).fetchall())
    finally:
        conn.close()
    return {k: guardado.get(k) or default for k, default in FORMATO_CLAVES.items()}


def get_formato(pid: int | None = None) -> dict:
    """El formato con que sale un documento: lo del usuario y, encima, el tema
    del proyecto (`core.temas`). Sin `pid`, el del documento en curso."""
    out = formato_propio()
    from core import temas
    from utils.formatting import proyecto_en_curso
    pid = pid if pid is not None else proyecto_en_curso()
    tema = temas.activo(pid)
    if tema is None:
        return out
    try:
        return temas.aplicar(out, tema, _proyecto_info(pid) if pid else {})
    except Exception:  # noqa: BLE001 — con el tema roto, el de fábrica
        import traceback
        traceback.print_exc()
        return out


#: Tipografía estrecha de los reportes (OFL 1.1, ver THIRD-PARTY-NOTICES).
FUENTE_ESTRECHA = 'Roboto Condensed'
_ARCHIVOS_ESTRECHA = ('RobotoCondensed-Regular.ttf', 'RobotoCondensed-Bold.ttf')


def registrar_fuente_estrecha() -> bool:
    """Carga Roboto Condensed en Qt (una vez). False si no hay
    QGuiApplication o faltan los archivos: entonces el PDF sigue en Inter."""
    from PySide6.QtGui import QFontDatabase, QGuiApplication
    if QGuiApplication.instance() is None:
        return False
    if FUENTE_ESTRECHA in QFontDatabase.families():
        return True
    from core.config import BASE_DIR
    for nombre in _ARCHIVOS_ESTRECHA:
        ruta = os.path.join(str(BASE_DIR), 'resources', 'fonts', nombre)
        if os.path.exists(ruta):
            # Por `registrar_fuente`: los procesos de los PDF grandes
            # (core/pdf_paralelo) cargan las mismas.
            from core.pdf_paralelo import registrar_fuente
            registrar_fuente(ruta)
    return FUENTE_ESTRECHA in QFontDatabase.families()


def fuente_estrecha(formato: dict | None = None) -> bool:
    fmt = formato if formato is not None else get_formato()
    return (fmt.get('rep_fuente') or '') == 'estrecha'


#: Rasgos OpenType que se apagan en todo lo que se escribe en un PDF.
#: Inter cambia por `calt`/`case` el «(», «)» y «-» junto a cifras o
#: mayúsculas por glifos alternativos («parenleft.case»…) que su cmap asigna
#: a uso privado (U+E081, U+E082, U+E088), y `calt` también hace «->» → «→».
#: El escritor PDF de Qt saca el texto copiable (ToUnicode) del cmap al
#: revés: el PDF se ve bien pero al copiar o buscar «(10 %)» o «P-014» salen
#: caracteres privados. Pasa en Windows y en Linux por igual.
_RASGOS_APAGADOS = ('calt', 'case')


def sin_alternativas(f: QFont) -> QFont:
    """`f` con los rasgos de `_RASGOS_APAGADOS` en 0 (la misma, cambiada)."""
    for tag in _RASGOS_APAGADOS:
        f.setFeature(QFont.Tag(tag), 0)
    return f


def documento_pdf() -> QTextDocument:
    """Un QTextDocument para un PDF: su fuente por defecto sin alternativas
    (los formatos que fijan familia o peso desde el CSS la heredan; Qt no
    entiende `font-feature-settings`). Antes de `setHtml`."""
    doc = QTextDocument()
    doc.setDefaultFont(sin_alternativas(doc.defaultFont()))
    return doc


def _familia(formato: dict | None = None) -> str:
    if formato is None:
        formato = get_formato()
    # La elección del usuario manda sobre la del tema.
    if fuente_estrecha(formato) and registrar_fuente_estrecha():
        return FUENTE_ESTRECHA
    return (formato.get('_tema') or {}).get('_familia') or 'Inter'


def empresa_info() -> dict:
    """Datos de la empresa ya resueltos: ``{nombre, subtitulo, ruc, direccion,
    telefono, logo_b64}``. Punto único para quien necesite la razón social
    fuera de los reportes (TDR, Control de Obra…)."""
    f = formato_propio()
    return {
        'nombre':    f.get('rep_empresa_nombre') or '',
        'subtitulo': f.get('rep_empresa_subtitulo') or '',
        'ruc':       f.get('rep_empresa_ruc') or '',
        'direccion': f.get('rep_empresa_direccion') or '',
        'telefono':  f.get('rep_empresa_telefono') or '',
        'logo_b64':  f.get('rep_logo_b64') or '',
    }


def set_formato(formato: dict):
    """Persiste la configuración de formato."""
    for k in FORMATO_CLAVES:
        if k in formato:
            set_config(k, formato[k] or '')


def gantt_flags_desde_formato(formato: dict | None = None) -> dict:
    """Qué imprime el PDF del Gantt según el formato de reportes: el
    encabezado y el pie obedecen a las mismas casillas que el resto de
    reportes («Encabezado y pie»); el número de página es la ranura derecha
    del pie; la leyenda tiene su propia casilla. Hasta el 9 sep 2026 el
    Gantt las ignoraba: el Centro de reportes y Ctrl+P le pasaban siempre
    True (Marco: «desactivé el encabezado y el pie y en el Gantt siguen»)."""
    f = formato if formato is not None else get_formato()
    pie = not _oculto(f, 'rep_pie_oculto')
    return {
        'incluir_header': not _oculto(f, 'rep_encabezado_oculto'),
        'incluir_footer': pie,
        'incluir_page':   pie and not _oculto(f, 'rep_pie_der_oculto'),
        'incluir_legend': not _oculto(f, 'rep_gantt_leyenda_oculta'),
    }


def encabezado_oculto(formato: dict | None = None) -> bool:
    """¿El usuario apagó «Imprimir el encabezado en cada página»? Lo miran
    el PDF, el Gantt y los editables (Excel/ODS/Word/ODT), que hasta el 9 sep
    2026 lo ignoraban (Marco: «exporto un editable y sigue el encabezado»)."""
    return _oculto(formato if formato is not None else get_formato(), 'rep_encabezado_oculto')


def pie_oculto(formato: dict | None = None) -> bool:
    """¿El usuario apagó «Imprimir el pie en cada página»? (ver `encabezado_oculto`)."""
    return _oculto(formato if formato is not None else get_formato(), 'rep_pie_oculto')


def pie_linea_oculta(formato: dict | None = None) -> bool:
    """¿El usuario apagó la línea sobre el pie? Los textos del pie siguen.
    La miran el PDF principal, el Gantt y la Curva S."""
    return _oculto(formato if formato is not None else get_formato(), 'rep_pie_linea_oculta')


def _oculto(formato: dict, clave: str) -> bool:
    """¿La bandera de «no imprimir este hueco» está puesta?

    Las claves de formato son cadenas: cualquier cosa distinta de '1' es no.
    """
    return str((formato or {}).get(clave) or '0') == '1'


def logo_escala(formato: dict | None = None) -> float:
    """Factor manual del tamaño del logo (1.0 = tamaño base de la banda).

    Clave `rep_logo_escala`, en %. Se acota a 50–200: por encima de eso el
    logo invadiría las columnas central/derecha del encabezado."""
    fmt = formato if formato is not None else get_formato()
    try:
        pct = float(str(fmt.get('rep_logo_escala') or 100).replace(',', '.'))
    except (TypeError, ValueError):
        pct = 100.0
    return max(50.0, min(200.0, pct)) / 100.0


# Pasos permitidos del tamaño del texto del cuerpo del PDF. Son pasos FIJOS y
# no un slider a propósito: un conjunto finito se verifica entero (los 13
# tipos de reporte en cada paso) y un continuo no. Reducir es la dirección
# segura: las tablas van al 100 % del ancho y llenan el cuerpo igual, solo
# entran más filas por página. Agrandar puede sacar una tabla ancha por el
# margen derecho, por eso no hay pasos por encima de 100 —si algún día se
# agregan, verificar Presupuesto, Insumos y Metrados en A4 retrato—. Pedido
# de David Ramos (2 sep 2026): «que quepa en menos páginas».
ESCALAS_TEXTO = (100, 90, 80, 75)


def texto_escala(formato: dict | None = None) -> float:
    """Factor del tamaño del texto del cuerpo del PDF (1.0 = como siempre).

    Clave `rep_escala_texto`, en %. Cualquier valor que no sea uno de
    ESCALAS_TEXTO cae al paso más cercano; lo vacío o ilegible es 100."""
    fmt = formato if formato is not None else get_formato()
    try:
        pct = float(str(fmt.get('rep_escala_texto') or 100).replace(',', '.'))
    except (TypeError, ValueError):
        pct = 100.0
    return min(ESCALAS_TEXTO, key=lambda e: abs(e - pct)) / 100.0


def margenes_mm(formato: dict | None = None) -> dict:
    """Los cuatro márgenes en mm, acotados a MARGEN_MIN_MM–MARGEN_MAX_MM.

    Devuelve ``{'sup', 'inf', 'izq', 'der'}``. Lo vacío o ilegible cae al
    valor por defecto de FORMATO_CLAVES, así que un formato viejo sin estas
    claves imprime exactamente como antes."""
    fmt = formato if formato is not None else get_formato()
    out = {}
    for lado in ('sup', 'inf', 'izq', 'der'):
        clave = f'rep_margen_{lado}'
        try:
            mm = float(str(fmt.get(clave) or '').replace(',', '.'))
        except (TypeError, ValueError):
            mm = float(FORMATO_CLAVES[clave])
        out[lado] = max(float(MARGEN_MIN_MM), min(float(MARGEN_MAX_MM), mm))
    return out


def escala_papel(page_w_px: float, dpi: float) -> float:
    """Factor de escala del encabezado según el ancho de papel (A4 apaisado = 1).

    El header del Gantt está cotado en milímetros FÍSICOS, así que la hoja
    crece con el formato pero el logo y los textos no: en A1 quedan ~2.8×
    más chicos en proporción (reportado por usuarios al exportar en A1/A3).
    Se amortigua con exponente 0.7 en vez de escalar linealmente — lineal
    daría 4× en A0 y un encabezado desproporcionado. Nunca reduce: en
    retrato o papeles menores que A4 se deja tal cual."""
    if page_w_px <= 0 or dpi <= 0:
        return 1.0
    w_a4_landscape = 297.0 * dpi / 25.4
    return max(1.0, (page_w_px / w_a4_landscape) ** 0.7)


def _rect_logo(img, box_w: float, box_h: float) -> tuple[float, float]:
    """Tamaño (w, h) del logo para que entre en `box_w × box_h` SIN deformarse.

    El código anterior recortaba el ancho a la caja pero dejaba el alto sin
    recalcular, y `drawImage` estiraba el rect: los logos apaisados (wordmarks
    de 4:1 o más) salían achatados."""
    iw = max(1, img.width())
    ih = max(1, img.height())
    h = box_h
    w = iw * h / ih
    if w > box_w:
        w = box_w
        h = ih * w / iw
    return w, h


def cargar_logo(formato: dict):
    """QImage del logo configurado, o None. Centraliza el decode base64."""
    return _cargar_imagen(formato, 'rep_logo_b64')


# Alto máximo de las franjas de imagen (issue #14), en mm de papel A4. La
# franja ocupa el ancho útil de la página y su alto sale de la proporción de
# la imagen; si pasa de este tope se achica entera (sin deformarse) y queda
# centrada. 30 mm arriba es un membrete holgado; 20 mm abajo, una tira.
FRANJA_CABECERA_MAX_MM = 30.0
FRANJA_PIE_MAX_MM = 20.0


def franja_cabecera(formato: dict | None = None):
    """QImage de la franja que reemplaza al encabezado, o None (sin franja, o
    con el encabezado apagado: apagar manda sobre todo)."""
    f = formato if formato is not None else get_formato()
    if _oculto(f, 'rep_encabezado_oculto'):
        return None
    return _cargar_imagen(f, 'rep_cabecera_img_b64')


def franja_pie(formato: dict | None = None):
    """QImage de la franja del pie, o None (ver `franja_cabecera`)."""
    f = formato if formato is not None else get_formato()
    if _oculto(f, 'rep_pie_oculto'):
        return None
    return _cargar_imagen(f, 'rep_pie_img_b64')


def rect_franja(img, x: float, ancho: float, alto_max: float) -> tuple[float, float, float]:
    """(x, w, h) de una franja que llena `ancho` sin deformarse y sin pasar de
    `alto_max`; si el tope la achica, queda centrada en el ancho."""
    w, h = _rect_logo(img, ancho, alto_max)
    return x + (ancho - w) / 2.0, w, h


def _cargar_imagen(formato: dict, clave: str):
    """QImage de una imagen base64 del formato, o None si falta o no se lee."""
    b64 = (formato.get(clave) or '').strip()
    if not b64:
        return None
    try:
        from PySide6.QtCore import QByteArray
        from PySide6.QtGui import QImage
        img = QImage()
        if img.loadFromData(QByteArray.fromBase64(b64.encode('ascii'))):
            return img
    except Exception:
        pass
    return None


# ── Paleta Elementary OS ──────────────────────────────────────────────────────
ORANGE       = "#F37329"
ORANGE_DARK  = "#C0621A"
ORANGE_SOFT  = "#FEF5EB"
SLATE_900    = "#1F2A38"
SLATE_700    = "#2E3C52"
SLATE_500    = "#485A6C"
SLATE_300    = "#94A3B8"
SLATE_100    = "#E2E8F0"
SILVER_50    = "#FAFBFC"
SILVER_100   = "#F8F9FA"
WHITE        = "#FFFFFF"

MO_COLOR  = "#F39C12"   # ámbar
MAT_COLOR = "#27AE60"   # verde
EQ_COLOR  = "#607D8B"   # gris
SC_COLOR  = "#7A36B1"   # morado (Sub-contratos / Servicios)

# ── Helpers ──────────────────────────────────────────────────────────────────

def _fmt(v, dec=2) -> str:
    """Número con los separadores de la moneda del documento, sin símbolo."""
    try:
        n = float(v or 0)
    except (TypeError, ValueError):
        return fmt_doc(0)
    return fmt_doc(n, dec)


def _fmt_conteo(v) -> str:
    """Conteo de la planilla de acero (N° estr., veces, N° elem.): vacío si no hay dato (como
    la celda en pantalla; el 0 sí se ve) y sin decimales de relleno, con los
    que hagan falta (hasta 4) para que el parcial cuadre."""
    if v is None or v == '':
        return ''
    try:
        n = float(v)
    except (TypeError, ValueError):
        return ''
    dec = next((d for d in range(5) if abs(round(n, d) - n) < 1e-9), 4)
    return fmt_doc(n, dec)


def _fmt_cuadrilla(it: dict) -> str:
    """Cuadrilla de una fila de ACU: número a 4 decimales o vacío si esa fila
    no lleva cuadrilla (ver `core.database.cuadrilla_reporte`)."""
    v = cuadrilla_reporte(it.get('tipo'), it.get('unidad'), it.get('cuadrilla'))
    return "" if v is None else fmt_doc(v, 4)


def _proyecto_info(pid: int) -> dict:
    conn = get_db()
    row = conn.execute("SELECT * FROM proyectos WHERE id=?", (pid,)).fetchone()
    conn.close()
    return dict(row) if row else {}


def _moneda_simbolo(moneda: str) -> str:
    from core.config import moneda_cfg
    return moneda_cfg(moneda)['simbolo']


# Nombres históricos: los importan word_reports, odt_reports y ai_specs.
_monto_en_letras = monto_en_letras
_moneda_plural = moneda_plural


def _hoy_formateado() -> str:
    return datetime.now().strftime('%d/%m/%Y')


def _clean_costo_al(val) -> str:
    """Devuelve el `costo_al` sin la parte de hora.
    Acepta: 'Enero 2026', '2026-05-12', '2026-05-12 00:00:00', '12/05/26 00:00:00'.
    Strip trailing time HH:MM(:SS) si está presente."""
    import re
    s = str(val or '').strip()
    if not s:
        return '—'
    # Quitar trailing " HH:MM" o " HH:MM:SS"
    s = re.sub(r'\s+\d{1,2}:\d{2}(?::\d{2})?\s*$', '', s)
    return s or '—'


# ══════════════════════════════════════════════════════════════════════════════
# Plantilla HTML — estilos comunes
# ══════════════════════════════════════════════════════════════════════════════

def subpresupuestos_de(pid: int) -> list[dict]:
    """Sub-presupuestos del proyecto en orden de pestaña, incluido el
    Principal (las partidas con ``sub_presupuesto_id IS NULL``).

    Devuelve ``[{'id': None|int, 'nombre': str}, …]``, o **lista vacía**
    cuando el proyecto tiene un único sub-presupuesto: así los reportes
    saben que NO deben dibujar separadores (proyecto normal de toda la
    vida) con un simple ``if grupos:``.
    """
    from core.database import get_db
    conn = get_db()
    try:
        extra = conn.execute(
            "SELECT id, nombre FROM sub_presupuestos WHERE proyecto_id=? "
            "ORDER BY orden, id", (pid,)
        ).fetchall()
        if not extra:
            return []
        proy = conn.execute(
            "SELECT sub_presupuesto FROM proyectos WHERE id=?", (pid,)
        ).fetchone()
    finally:
        conn.close()
    principal = (proy['sub_presupuesto'] if proy else '') or 'Principal'
    return [{'id': None, 'nombre': principal}] + \
           [{'id': r['id'], 'nombre': r['nombre']} for r in extra]


def agrupar_items_por_sub(pid: int, items: list) -> list[tuple[str, list]]:
    """Parte la lista de `calcular_totales` en bloques por sub-presupuesto.

    Devuelve ``[(nombre_sub, [items…]), …]`` en orden de pestaña, o
    **lista vacía** si el proyecto tiene un solo sub-presupuesto (el
    llamador entonces renderiza plano, como siempre).

    Las partidas del Principal son las que traen ``sub_presupuesto_id``
    NULL. Un sub sin partidas no genera bloque (no se dibujan cabeceras
    huérfanas).
    """
    grupos_def = subpresupuestos_de(pid)
    if not grupos_def:
        return []
    por_id: dict = {g['id']: [] for g in grupos_def}
    for entry in items:
        sid = entry['partida'].get('sub_presupuesto_id')
        # Un sub_presupuesto_id que no esté en el mapa (borrado a medias)
        # cae al Principal en vez de perderse.
        por_id.setdefault(sid if sid in por_id else None, []).append(entry)
    return [(g['nombre'], por_id[g['id']])
            for g in grupos_def if por_id.get(g['id'])]


def _brand_colors(formato: dict | None = None) -> tuple[str, str, str]:
    """Lee el toggle 'Reportes sobrios' y devuelve (color, dark, soft).

    Wrapper local sobre `utils.theme.accent_reportes()` para no
    importar utils desde core (mantiene dependencia core→utils sin
    inverso). Cada llamador debe invocar esto al inicio del render
    en vez de usar las constantes ORANGE/ORANGE_DARK/ORANGE_SOFT del
    módulo (que quedan solo como fallback en caso de error).
    """
    try:
        from utils.theme import accent_reportes
        base = accent_reportes()
    except Exception:
        base = (ORANGE, ORANGE_DARK, ORANGE_SOFT)
    if formato is not None:
        tema = formato.get('_tema') or {}
    else:
        from core import temas
        from utils.formatting import proyecto_en_curso
        t = temas.activo(proyecto_en_curso())
        tema = t.datos if t else {}
    col = tema.get('colores') or {}
    if not col:
        return base
    o = col.get('acento') or base[0]
    return (o, col.get('acento_oscuro') or (o if col.get('acento') else base[1]),
            col.get('suave') or base[2])


def _linea_tema(formato: dict) -> str:
    """El borde de las celdas que pide el tema («1px solid #…»), o ''."""
    from core.temas import BORDES
    tema = formato.get('_tema') or {}
    borde = (tema.get('colores') or {}).get('borde')
    px = BORDES[tema.get('bordes', 'finos' if borde else 'ninguno')]
    return f"{px}px solid {borde or SLATE_300}" if px else ''


def _css_tema(formato: dict) -> str:
    """Lo que el tema cambia de la hoja de estilos. Solo números y colores ya
    validados por el esquema: un tema no trae CSS."""
    tema = formato.get('_tema')
    if not tema:
        return ''
    out = []
    col = tema.get('colores') or {}
    linea = _linea_tema(formato)
    if linea:
        # Las filas de título traen bordes propios: se igualan al resto.
        sel = ['table.data td', 'table.data th', 'table.data td.r'] + [
            f'table.data tr.titulo{n} td' for n in range(1, N_NIVELES + 1)]
        out += [f"  {x} {{ border: {linea}; padding: 2px 5px; }}\n" for x in sel]
        out.append("  table.data tr.spacer td { border: none; padding: 0; }\n")
    if col.get('cebra'):
        out.append(f"  table.data tr.alt td {{ background: {col['cebra']}; }}\n")
    return ''.join(out)


def _firmas_html(formato: dict) -> str:
    firmas = (formato.get('_tema') or {}).get('firmas') or []
    if not firmas:
        return ''
    ancho = int(100 / len(firmas))
    celdas = ''.join(
        f'<td width="{ancho}%" align="center" style="border:none;padding:0 12pt">'
        f'<p style="margin-top:46pt;color:{SLATE_700}">____________________________</p>'
        f'<p style="font-weight:700">{escape(f["nombre"])}</p>'
        f'<p style="font-size:8pt;color:{SLATE_500}">{escape(f["cargo"])}</p></td>'
        for f in firmas)
    return (f'<table border="0" cellspacing="0" cellpadding="0" width="100%">'
            f'<tr>{celdas}</tr></table>')


def _base_css(formato: dict | None = None) -> str:
    """CSS común a todos los HTML de reportes. Función (no constante)
    para que respete el toggle 'Reportes sobrios' en tiempo real sin
    requerir reiniciar la app. Los colores de título salen del esquema
    activo (`colores_titulos`)."""
    if formato is None:
        formato = get_formato()
    o, od, os_ = _brand_colors(formato)
    _t = colores_titulos(formato)
    # Del 6 al 9 se ven como el 5 (cursiva, 8.5 pt); solo cambia el color.
    _css_niveles_extra = "".join(
        f"  table.data tr.titulo{n} td {{\n"
        f"    background: white; color: {_t[n]};\n"
        f"    font-weight: 700; font-size: 8.5pt; font-style: italic;\n"
        f"    padding-top: 6pt; padding-bottom: 4pt;\n"
        f"  }}\n"
        for n in range(6, N_NIVELES + 1))
    return f"""
<style>
  body {{
    font-family: '{_familia(formato)}', 'DejaVu Sans', 'Segoe UI', Arial, sans-serif;
    color: {SLATE_900};
    font-size: 9pt;
  }}
  h1, h2, h3 {{ margin: 0; padding: 0; }}
  h1 {{ font-size: 22pt; color: {SLATE_900}; font-weight: 700; }}
  h2 {{
    font-size: 13pt; color: {od}; font-weight: 700;
    margin-top: 14pt; margin-bottom: 6pt;
    border-bottom: 2pt solid {o};
    padding-bottom: 2pt;
  }}
  h3 {{
    font-size: 11pt; color: {SLATE_700}; font-weight: 700;
    margin-top: 10pt; margin-bottom: 4pt;
  }}
  p   {{ margin: 0 0 4pt 0; }}
  table {{
    border-collapse: collapse; width: 100%;
    font-size: 8.5pt;
  }}
  /* Cabecera de tabla — sin fondo, solo borde inferior grueso color marca */
  table.data th {{
    background: white; color: {SLATE_900};
    padding: 5pt 6pt; text-align: left;
    font-weight: 700; font-size: 8pt;
    border-top: 0.5pt solid {SLATE_300};
    border-bottom: 1.5pt solid {o};
    border-left: 0.4pt solid {SLATE_100};
    border-right: 0.4pt solid {SLATE_100};
  }}
  table.data td {{
    padding: 4pt 6pt; border: 0.4pt solid {SLATE_100};
    vertical-align: top;
  }}
  /* Alternancia muy suave (gris casi imperceptible — tinta mínima) */
  table.data tr.alt td {{ background: #FBFBFC; }}
  /* Spacer entre secciones — sin borde, solo aire */
  table.data tr.spacer td {{
    background: white; border: none; padding: 0;
  }}
  /* Columnas numéricas: más padding horizontal para que los montos de
     columnas contiguas (Metrado/Precio/Parcial) no queden pegados cuando
     ambos son números anchos. */
  table.data td.r {{
    text-align: right; font-variant-numeric: tabular-nums;
    padding-left: 12pt; padding-right: 16pt;
  }}
  table.data td.c {{ text-align: center; }}
  /* ACU con aire (issue #31): letra y filas algo mayores, rótulo por tipo */
  table.data.acu {{ font-size: 9pt; }}
  table.data.acu td {{ padding: 5pt 6pt; }}
  table.data.acu tr.acu-grupo td {{
    background: white; border: none;
    border-bottom: 0.6pt solid {SLATE_300};
    padding: 7pt 6pt 3pt 6pt;
    font-size: 7.5pt; font-weight: 700; letter-spacing: 0.6pt;
  }}
  /* Títulos jerárquicos — sin fondo oscuro, solo bordes y peso de texto */
  /* Colores de fuente por nivel = espejo del programa (NIVEL_ESTILO en
     proyecto_view.py): N1 rojo, N2 arándano, N3 morado, N4 rosa. */
  table.data tr.titulo1 td {{
    background: white; color: {_t[1]};
    font-weight: 700; font-size: 9.5pt;
    padding-top: 10pt; padding-bottom: 5pt;
    border-top: 1.5pt solid {SLATE_700};
    border-bottom: 0.8pt solid {SLATE_700};
    text-transform: uppercase; letter-spacing: 0.5pt;
    text-decoration: underline;
  }}
  table.data tr.titulo2 td {{
    background: white; color: {_t[2]};
    font-weight: 700; font-size: 9pt;
    padding-top: 8pt; padding-bottom: 4pt;
    border-top: 0.5pt solid {SLATE_300};
  }}
  table.data tr.titulo3 td {{
    background: white; color: {_t[3]};
    font-weight: 700; font-size: 8.8pt;
    padding-top: 7pt; padding-bottom: 4pt;
  }}
  table.data tr.titulo4 td {{
    background: white; color: {_t[4]};
    font-weight: 700; font-size: 8.6pt;
    padding-top: 6pt; padding-bottom: 4pt;
  }}
  table.data tr.titulo5 td {{
    background: white; color: {_t[5]};
    font-weight: 700; font-size: 8.5pt; font-style: italic;
    padding-top: 6pt; padding-bottom: 4pt;
  }}
{_css_niveles_extra}  table.totales td {{
    padding: 5pt 8pt; font-size: 9.5pt;
    border-top: 0.5pt solid {SLATE_300};
  }}
  table.totales td.lbl {{ font-weight: 600; text-align: right; color: {SLATE_700}; }}
  table.totales td.val {{ text-align: right; font-variant-numeric: tabular-nums; }}
  /* Total general — sin fondo de marca, solo bordes dobles y texto bold */
  table.totales tr.gran td {{
    background: white; color: {od};
    font-weight: 700; font-size: 12pt;
    border-top: 2pt solid {o};
    border-bottom: 2pt solid {o};
  }}
  table.totales tr.sub td {{
    background: white; color: {SLATE_900};
    font-weight: 700;
    border-top: 0.6pt solid {SLATE_500};
    border-bottom: 0.6pt solid {SLATE_300};
  }}
  /* Pills MO/MAT/EQ — outline en lugar de relleno (colores semánticos
     que NO siguen el modo sobrio — son datos, no decoración) */
  .pill {{
    display: inline-block; padding: 0pt 5pt; border-radius: 6pt;
    font-size: 7.5pt; font-weight: 700; background: white;
  }}
  .pill-mo  {{ color: {MO_COLOR};  border: 0.8pt solid {MO_COLOR}; }}
  .pill-mat {{ color: {MAT_COLOR}; border: 0.8pt solid {MAT_COLOR}; }}
  .pill-eq  {{ color: {EQ_COLOR};  border: 0.8pt solid {EQ_COLOR}; }}
  .pill-sc  {{ color: {SC_COLOR};  border: 0.8pt solid {SC_COLOR}; }}
  .meta {{
    color: {SLATE_500}; font-size: 9pt;
  }}
  .meta b {{ color: {SLATE_900}; }}
  table.meta-info td {{ padding: 2pt 6pt 2pt 0; vertical-align: top; }}
  table.meta-info td.k {{
    color: {SLATE_500}; font-style: italic;
    width: 110pt; white-space: nowrap;
  }}
  table.meta-info td.v {{ color: {SLATE_900}; font-weight: 600; }}
  .kpi-grid td {{
    padding: 8pt; border: 0.6pt solid {SLATE_100};
    vertical-align: top;
  }}
  .kpi-label {{
    color: {SLATE_500}; font-size: 8pt;
    text-transform: uppercase; letter-spacing: 0.5pt;
    margin-bottom: 2pt;
  }}
  .kpi-value {{
    color: {SLATE_900}; font-size: 14pt; font-weight: 700;
  }}
  .kpi-sub {{ color: {SLATE_500}; font-size: 8pt; margin-top: 2pt; }}
  .acu-card {{
    border-left: 3pt solid {o}; padding-left: 8pt;
    margin: 10pt 0 6pt 0;
  }}
  .acu-titulo {{ font-size: 10pt; font-weight: 700; color: {SLATE_900}; }}
  .acu-meta {{ font-size: 8.5pt; color: {SLATE_500}; }}
  /* Wrap completo de ACU — bordes en gris (el color queda solo en el texto) */
  table.acu-wrap {{ margin: 18pt 0 28pt 0; width: 100%; }}
  table.acu-wrap td.acu-head {{
    border-left:   1pt solid {SLATE_700};
    border-right:  1pt solid {SLATE_700};
    border-top:    1pt solid {SLATE_700};
    padding: 8pt 10pt;
    background: {os_};
  }}
  table.acu-wrap td.acu-body {{
    border-left:   1pt solid {SLATE_700};
    border-right:  1pt solid {SLATE_700};
    border-bottom: 1pt solid {SLATE_700};
    padding: 0 10pt 10pt 10pt;
  }}
  hr.thin {{
    border: none; border-top: 0.4pt solid {SLATE_100};
    margin: 6pt 0;
  }}
  .pagebreak {{ page-break-before: always; }}
{_css_tema(formato)}</style>
"""


# NOTA: `_BASE_CSS` ya no existe como constante. Los call sites llaman
# directamente a `_base_css()` para que el CSS se re-genere en cada
# render y respete el toggle 'Reportes sobrios' en runtime.


# ══════════════════════════════════════════════════════════════════════════════
# Generadores HTML por tipo de reporte
# ══════════════════════════════════════════════════════════════════════════════

@con_moneda_del_proyecto
def _html_meta_proyecto(proy: dict) -> str:
    """Tabla de información del proyecto (cliente, ubicación, fechas, moneda)."""
    rows = [
        ("Proyecto",       proy.get('nombre') or '—'),
        ("Sub-presupuesto", proy.get('sub_presupuesto') or '—'),
        ("Cliente",        proy.get('cliente') or '—'),
        ("Ubicación",      proy.get('ubicacion') or '—'),
        ("Costo al",       proy.get('costo_al') or '—'),
        ("Plazo",          f"{proy.get('plazo') or 0} días calendario"),
        ("Modalidad",      proy.get('modalidad') or 'Contrata'),
        ("Moneda",         f"{proy.get('moneda') or 'Soles'} ({_moneda_simbolo(proy.get('moneda') or 'Soles')})"),
    ]
    body = "".join(
        f'<tr><td class="k">{escape(k)}</td><td class="v">{escape(str(v))}</td></tr>'
        for k, v in rows
    )
    return f'<table class="meta-info">{body}</table>'


# ── Ítem + Descripción en UNA celda (Presupuesto y Cronograma valorizado) ──
# Una columna Ítem de tabla mide lo que mide el código más largo, y en las
# filas de códigos cortos sobra un hueco entre el ítem y la descripción
# (capturas de Marco, 9 sep 2026). En vez de dos columnas, cada fila lleva una
# tabla anidada [código | descripción]: el código ocupa un ancho fijo —el de
# los códigos de hasta cinco tramos, medido con la fuente de su fila— y solo
# en una fila con código más largo esa celda se ensancha y empuja SU
# descripción, descontando el exceso de la sangría de jerarquía: es el mismo
# desborde del árbol del programa. Los anchos van en px del documento
# (los de `QFontMetricsF`, 1 pt = 4/3 px) como atributo HTML `width`, que es lo que QTextDocument
# respeta como fijo (un porcentaje por debajo del contenido parte el código
# en cada punto; un `colspan` sobre dos columnas ensancha Ítem para TODAS
# las filas — las dos cosas se probaron).
_FM_ITEM_CACHE: dict = {}
#: La tipografía con que se miden los códigos (la fija `_w_item_fijo`).
_familia_en_curso: ContextVar = ContextVar('tipografia_del_reporte', default='')


def _fm_item(pt: float, bold: bool) -> QFontMetricsF:
    fam = _familia_en_curso.get() or 'Inter'
    k = (pt, bold) if fam == 'Inter' else (pt, bold, fam)
    if k not in _FM_ITEM_CACHE:
        f = sin_alternativas(QFont(fam)); f.setPointSizeF(pt); f.setBold(bold)
        _FM_ITEM_CACHE[k] = QFontMetricsF(f)
    return _FM_ITEM_CACHE[k]


def _ancho_codigo_px(item: str, pt: float, bold: bool, upper: bool = False) -> int:
    """`QFontMetricsF.horizontalAdvance` ya devuelve píxeles a 96 dpi (1 pt =
    4/3 px), que son las mismas unidades del `width` del documento —el
    espaciador de sangría de 16 px por nivel mide ~12 pt en el papel—. Se
    suma el padding de la celda (6 pt por lado = 16 px) y un pelo."""
    txt = (item or '')
    if upper:
        txt = txt.upper()
    return int(_fm_item(pt, bold).horizontalAdvance(txt) + 16 + 3)


def _w_item_fijo(filas) -> int:
    """`filas`: (item, pt, bold, upper). El ancho fijo = el mayor de los
    códigos de hasta cinco tramos (mínimo 40 px)."""
    _familia_en_curso.set(_familia())
    return max([_ancho_codigo_px(i, pt, b, u) for i, pt, b, u in filas
                if len((i or '').split('.')) <= ITEM_TRAMOS_POR_LINEA] or [40])


def _ind_px_html(px: int, inner_html: str) -> str:
    """Sangría colgante de `px` por una tabla-espaciador anidada (QTextDocument
    ignora padding/margin de celda; un prefijo de &nbsp; solo sangra la
    primera línea)."""
    if px <= 0:
        return inner_html
    return (
        '<table border="0" cellspacing="0" cellpadding="0" width="100%"><tr>'
        f'<td width="{px}" style="border:none;padding:0;background:transparent"></td>'
        '<td style="border:none;padding:0;background:transparent">'
        f'{inner_html}</td></tr></table>'
    )


def _celda_item_desc(item: str, desc_html: str, depth: int, *, pt: float, bold: bool,
                     w_fijo: int, ind_por_nivel: int, upper: bool = False,
                     subrayar: bool = False) -> str:
    w = max(w_fijo, _ancho_codigo_px(item, pt, bold, upper))
    item_html = escape(item or '')
    if subrayar:
        item_html = f'<u>{item_html}</u>'
    ind_px = max(0, depth * ind_por_nivel - (w - w_fijo))
    return (
        '<table border="0" cellspacing="0" cellpadding="0" width="100%"><tr>'
        f'<td width="{w}" style="border:none;padding:0;background:transparent;'
        f'vertical-align:top">{item_html}</td>'
        '<td style="border:none;padding:0;background:transparent">'
        f'{_ind_px_html(ind_px, desc_html)}</td></tr></table>'
    )


def _cabecera_item_desc(w_fijo: int, css_celda: str = '') -> str:
    return (
        '<table border="0" cellspacing="0" cellpadding="0" width="100%"><tr>'
        f'<td width="{w_fijo}" style="border:none;padding:0;background:transparent;{css_celda}">Ítem</td>'
        f'<td style="border:none;padding:0;background:transparent;{css_celda}">Descripción</td>'
        '</tr></table>'
    )


DESGLOSE_PU = (('MO', 'M. obra'), ('MAT', 'Material'), ('EQ', 'Equipo'),
               ('SC', 'Subc.'))


def desglose_ppto(formato: dict | None = None) -> list[str]:
    """Tipos de recurso con columna propia en el reporte de presupuesto."""
    f = formato if formato is not None else get_formato()
    pedidos = {t.strip() for t in (f.get('rep_ppto_desglose') or '').split(',')}
    return [t for t, _r in DESGLOSE_PU if t in pedidos]


def especificacion_en_ppto(formato: dict | None = None) -> bool:
    f = formato if formato is not None else get_formato()
    return str(f.get('rep_ppto_especificacion') or '0') == '1'


def herramientas_solo_monto(formato: dict | None = None) -> bool:
    f = formato if formato is not None else get_formato()
    return str(f.get('rep_herr_solo_monto') or '0') == '1'


def desglose_pu_partidas(items: list) -> dict:
    """{id de partida: {'MO': …, 'MAT': …, 'EQ': …, 'SC': …}}: cuánto del
    precio unitario es de cada tipo, del ACU. Una partida sin ACU no figura.
    El céntimo de redondeo va al tipo mayor, para que las columnas sumen el
    precio impreso; si el PU no viene del ACU se dejan los montos del ACU."""
    dec = get_decimales_ppto()
    out = {}
    conn = get_db()
    for e in items:
        p = e['partida']
        if p.get('es_titulo'):
            continue
        acu, por_tipo = get_acu_items(conn, p['id'])
        if not acu:
            continue
        val = {t: round(v, dec) for t, v in por_tipo.items()}
        dif = round((p.get('precio_unitario') or 0) - sum(val.values()), dec)
        if dif and abs(dif) < 0.0205:
            mayor = max(val, key=val.get)
            val[mayor] = round(val[mayor] + dif, dec)
        out[p['id']] = val
    conn.close()
    return out


def especificacion_en_parrafos(spec: str) -> list[str]:
    """El texto de una especificación (HTML del editor o texto plano), un
    elemento por párrafo y sin imágenes."""
    import re
    from html import unescape
    spec = spec or ''
    if '<' in spec and '>' in spec:
        spec = re.sub(r'(?is)<(style|script|head)\b.*?</\1>', '', spec)
        spec = re.sub(r'\s+', ' ', spec)
        spec = re.sub(r'(?i)<br\s*/?>|</(p|div|li|tr|h[1-6])>', '\n', spec)
        spec = re.sub(r'(?i)</t[dh]>', '  ', spec)
        spec = re.sub(r'(?i)<li[^>]*>', '•  ', spec)
        spec = unescape(re.sub(r'<[^>]+>', '', spec))
    return [t for t in (linea.strip() for linea in spec.split('\n')) if t]


# Separador de PowerCost bajo una fila del presupuesto (`partidas.separador`).
# QTextDocument no pinta el `border-bottom` de una celda suelta y una fila
# vacía no baja de ~4 px aunque su letra mida 0.5 pt (probado), así que:
# simple = un <hr> (1 px), gruesa = fila vacía con fondo (~4 px), doble =
# tabla anidada de tres filas mínimas (tinta, blanco, tinta).
def _filas_separador(tipo, n_col: int) -> list:
    td = f'<td colspan="{n_col}" style="padding:0;border:none;background:white;'
    if tipo == 'simple':
        return [f'<tr>{td}color:{SLATE_700}"><hr/></td></tr>']
    if tipo == 'gruesa':
        return [f'<tr><td colspan="{n_col}" style="background:{SLATE_700};'
                'font-size:0.5pt;line-height:0.5pt;padding:0;border:none"></td></tr>']
    if tipo == 'doble':
        barra = ('<tr><td style="background:{c};font-size:1px;line-height:1px;'
                 'padding:0;border:none"></td></tr>')
        return [f'<tr>{td}font-size:1px;line-height:1px">'
                '<table width="100%" cellspacing="0" cellpadding="0" border="0">'
                + barra.format(c=SLATE_700) + barra.format(c='white')
                + barra.format(c=SLATE_700) + '</table></td></tr>']
    return []


@con_moneda_del_proyecto
def _html_presupuesto(pid: int, proy: dict, items: list, totales: dict, *,
                     incluir_meta=True, todo_costo=False,
                     extracto=False, rotulo_subtotal: str = '') -> str:
    sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
    dec = get_decimales_ppto()
    _o_hp, _od_hp, _os_hp = _brand_colors()

    # «Precio cerrado»: mayora cada PU/parcial por el factor que disuelve
    # GG + utilidad, y reemplaza el pie por su versión reducida (Sub Total +
    # IGV + Total), ocultando el desglose de costos. factor=1 en modo normal.
    factor = 1.0
    pie_override = None
    if todo_costo:
        factor, pie_override = _todo_costo_factor_pie(
            pid, totales.get('cd', 0) or 0)

    # Columnas del PU por tipo (issue #54) y especificación bajo la partida
    # (issue #41). El «Presupuesto para Cliente» nunca abre sus costos.
    _formato = get_formato()
    from core import temas
    cols = temas.columnas(_formato, 'presupuesto')
    _campos = [c['campo'] for c in cols]
    cols_pu = ([] if todo_costo or 'desglose' not in _campos
               else desglose_ppto(_formato))
    pu_tipo = desglose_pu_partidas(items) if cols_pu else {}
    con_spec = especificacion_en_ppto(_formato)
    _orden = [c for c in cols if c['campo'] != 'desglose']
    n_col = len(_orden) + len(cols_pu)
    # Cuántas celdas hay antes y después de la del parcial.
    _antes = (sum(len(cols_pu) if c == 'desglose' else 1
                  for c in _campos[:_campos.index('parcial')])
              if 'parcial' in _campos else n_col)
    _despues = max(0, n_col - _antes - 1)

    def _fila_ancha(celda: str, total: str) -> str:
        """Un texto que ocupa hasta el parcial, y el parcial."""
        return celda + (total if 'parcial' in _campos else '') + (
            f'<td colspan="{_despues}"></td>' if _despues else '')

    parts = []
    if incluir_meta:
        _nom = ((get_formato().get('_tema') or {}).get('nombres') or {}).get(
            'presupuesto_cerrado' if todo_costo else 'presupuesto')
        parts.append(f'<h2>{escape(_nom or "Presupuesto")}</h2>')

    # Tabla de partidas
    rows = []
    # Mapa nivel → altura del spacer en pt (más respiro para niveles altos,
    # estilo PowerCost: las divisiones mayores tienen gap visible antes)
    _spacer_h = {1: 7, 2: 6, 3: 5, 4: 4, 5: 4}
    # Contador propio de filas-partida (ignora títulos) para zebra CONTINUO.
    # QTextDocument ignora `tr.alt td { background }` del CSS, por eso
    # aplicamos `style="background:..."` INLINE en cada `<td>` de partidas.
    _borde = _linea_tema(_formato)
    _cebra = ((_formato.get('_tema') or {}).get('colores') or {}).get(
        'cebra') or '#FBFCFD'
    partida_idx = 0
    # Profundidad para los tabs de la columna Descripción: relativa al ítem más
    # superficial (replica la sangría del árbol on-screen, que usa el
    # anidamiento real por puntos del ítem). El campo `nivel` está topeado en 4,
    # así que NO sirve para indentar partidas profundas → se usa el código.
    _dots = [(it['partida'].get('item') or '').count('.') for it in items]
    _min_dots = min(_dots) if _dots else 0
    # Sangría colgante por nivel en la Descripción. QTextDocument ignora
    # `padding-left`/`margin-left` de la celda (ver gotcha) y un prefijo de
    # `&nbsp;` solo sangra la 1ª línea (las partidas largas envuelven feo). La
    # técnica fiable es una TABLA-ESPACIADOR anidada: una col de ancho fijo +
    # la col del texto → todas las líneas envueltas quedan indentadas.
    _IND_PX = 16   # ancho del espaciador por nivel de profundidad

    # Ítem + Descripción en una celda (ver `_celda_item_desc`). Fuente por
    # tipo de fila = la del CSS: titulo1 9.5 pt bold mayúsculas, titulo2 9 pt
    # bold, titulo3+ 8.8/8.6/8.5 bold, partidas 9 pt (body).
    def _fuente_fila(p) -> tuple:
        if not p.get('es_titulo'):
            return (9.0, False, False)
        n = p.get('nivel') or 1
        if n <= 1:
            return (9.5, True, True)
        return ({2: 9.0, 3: 8.8, 4: 8.6}.get(n, 8.5), True, False)

    _W_ITEM = _w_item_fijo([(it['partida'].get('item') or '',) + _fuente_fila(it['partida'])
                            for it in items])

    def _item_desc(p, desc_html: str, depth: int, subrayar: bool = False) -> str:
        pt, bold, upper = _fuente_fila(p)
        return _celda_item_desc(p.get('item') or '', desc_html, depth, pt=pt, bold=bold,
                                w_fijo=_W_ITEM, ind_por_nivel=_IND_PX, upper=upper,
                                subrayar=subrayar)

    def _ind(depth, html_inner):
        return _ind_px_html(depth * _IND_PX, html_inner)

    # Cabecera de sub-presupuesto: cuando el proyecto tiene varios, se
    # intercala una banda con su nombre y su costo directo justo antes de
    # la primera partida de cada bloque, para no leer 27 títulos corridos
    # sin saber a cuál pertenece cada uno. Con un solo sub → dict vacío y
    # el reporte sale exactamente igual que siempre.
    _sub_de_partida: dict = {}
    _col_sub = colores_titulos()[0]       # cabecera de sub-presupuesto, del esquema
    _grupos_sub = agrupar_items_por_sub(pid, items)
    if _grupos_sub:
        for _nom_sub, _its in _grupos_sub:
            if _its:
                _sub_de_partida[id(_its[0])] = (
                    _nom_sub, sum((e['total'] or 0) for e in _its
                                  if not e['partida'].get('es_titulo'))
                )

    for i, entry in enumerate(items):
        p = entry['partida']
        total = entry['total']
        nivel = p.get('nivel', 1)
        es_titulo = p.get('es_titulo', 0)
        _depth = max(0, (p.get('item') or '').count('.') - _min_dots)

        _cab = _sub_de_partida.get(id(entry))
        if _cab:
            _nom_sub, _cd_sub = _cab
            # Sin fondo sólido: mismo criterio que los títulos de partida
            # (texto subrayado). Una banda oscura pesaba demasiado en la
            # página y competía con la jerarquía de los títulos.
            rows.append('<tr>' + _fila_ancha(
                f'<td colspan="{_antes}" style="background:white;color:%s;'
                'font-size:10pt;font-weight:bold;padding:14pt 6pt 5pt;'
                'text-transform:uppercase;letter-spacing:0.5pt;'
                'text-decoration:underline;border:none;">%s%s</td>'
                % (_col_sub, _ancla_sub(_nom_sub), escape(_nom_sub)),
                '<td align="right" style="background:white;color:%s;'
                'font-size:10pt;font-weight:bold;padding:14pt 6pt 5pt;'
                'text-decoration:underline;border:none;">%s %s</td>'
                % (_col_sub, sym, _fmt(_cd_sub * factor, dec))) + '</tr>'
            )

        if es_titulo:
            cls = f"titulo{min(max(nivel or 1, 1), N_NIVELES)}"
            row_bg_inline = ""
        else:
            zebra = (partida_idx % 2 == 1)
            partida_idx += 1
            cls = ""
            row_bg_inline = f'background:{_cebra};' if zebra else ''
            if row_bg_inline and _borde:      # un `style` propio pierde el del CSS
                row_bg_inline += f'border:{_borde};padding:2px 5px;'

        if es_titulo:
            desc = escape(p.get("descripcion") or "")
            if nivel == 1:
                desc = f'<u>{desc}</u>'
            # Fila espaciadora antes del título — solo si el anterior NO es
            # nuestro padre directo. Si soy "01.01" justo después de "01"
            # (su primer hijo), no quiero gap; pero si soy un hermano o
            # vengo después de una partida, sí.
            necesita_spacer = False
            if i > 0:
                prev = items[i - 1]['partida']
                prev_titulo = bool(prev.get('es_titulo'))
                prev_nivel = prev.get('nivel', 1)
                # No spacer solo cuando el anterior es título de nivel menor
                # (mi padre directo). En cualquier otro caso → spacer.
                if not (prev_titulo and prev_nivel < nivel):
                    necesita_spacer = True
            if necesita_spacer:
                h = _spacer_h.get(nivel, 7)
                rows.append(
                    f'<tr class="spacer"><td colspan="{n_col}" '
                    f'style="border:none;background:white;'
                    f'font-size:{h}pt;line-height:{h}pt">&nbsp;</td></tr>'
                )
            rows.append(
                f'<tr class="{cls}">' + _fila_ancha(
                    f'<td colspan="{_antes}">{_item_desc(p, desc, _depth, subrayar=(nivel == 1))}</td>',
                    f'<td class="r">{_fmt(total * factor, dec)}</td>')
                + '</tr>'
            )
        else:
            # bg inline en cada td — QTextDocument ignora `tr.alt td { bg }`.
            sty = f' style="{row_bg_inline}"' if row_bg_inline else ''
            val_pu = pu_tipo.get(p.get('id'))
            celdas_pu = ''.join(
                f'<td align="right" style="{row_bg_inline}font-size:8pt;'
                f'padding-left:2pt;padding-right:5pt">'
                f'{_fmt(val_pu[t], dec) if val_pu and val_pu[t] else ""}</td>'
                for t in cols_pu)
            celda = {
                'descripcion': f'<td{sty}>{_item_desc(p, escape(p.get("descripcion") or ""), _depth)}</td>',
                'unidad': f'<td class="c"{sty}>{escape(p.get("unidad") or "")}</td>',
                'cantidad': f'<td class="r"{sty}>{_fmt(p.get("metrado"), get_decimales_metrado())}</td>',
                'desglose': celdas_pu,
                'precio': f'<td class="r"{sty}>{_fmt((p.get("precio_unitario") or 0) * factor, dec)}</td>',
                'parcial': f'<td class="r"{sty}>{_fmt(total * factor, dec)}</td>',
            }
            rows.append(f'<tr class="{cls}">'
                        + ''.join(celda[c] for c in _campos) + '</tr>')
        if con_spec:
            # Una fila por párrafo: así una especificación larga se reparte
            # entre páginas en vez de saltar entera a la siguiente.
            for parrafo in especificacion_en_parrafos(p.get('especificaciones')):
                rows.append(
                    f'<tr><td colspan="{n_col}" style="background:white;'
                    f'color:{SLATE_700};font-size:8pt;padding:1pt 6pt">'
                    + _ind(_depth + 1, f'<span style="font-size:8pt">{escape(parrafo)}</span>')
                    + '</td></tr>')
        rows.extend(_filas_separador(p.get('separador'), n_col))

    rotulo_pu = dict(DESGLOSE_PU)
    th_pu = ''.join(
        f'<th style="width:46pt;text-align:right;padding-left:2pt;'
        f'padding-right:5pt;background:{_os_hp}">{rotulo_pu[t]}</th>'
        for t in cols_pu)
    _rot = {c['campo']: escape(c['titulo']) for c in cols}
    _w = {c['campo']: c['ancho'] for c in cols if c['ancho']}
    _th_desc = (_cabecera_item_desc(_W_ITEM) if _rot['descripcion'] == 'Descripción'
                else _cabecera_item_desc(_W_ITEM).replace('>Descripción<',
                                                          f'>{_rot["descripcion"]}<'))

    def _th(campo, ancho, alinear):
        if campo not in _rot:
            return ''
        return (f'<th style="width:{_w.get(campo, ancho):g}pt;text-align:{alinear};'
                f'background:{_os_hp}">{_rot[campo]}</th>')
    ths = {
        'descripcion': f'<th style="background:{_os_hp}">{_th_desc}</th>',
        'unidad': _th('unidad', 40, 'center'),
        'cantidad': _th('cantidad', 60 if cols_pu else 70, 'right'),
        'desglose': th_pu,
        'precio': _th('precio', 68 if cols_pu else 88, 'right'),
        'parcial': _th('parcial', 76 if cols_pu else 94, 'right'),
    }
    parts.append(
        # width="100%" inline OBLIGATORIO — sin esto, QTextDocument calcula el
        # ancho de la tabla en base al contenido y las descripciones largas
        # de partidas terminan clipeadas al borde derecho de la página.
        # Header con bg accent_soft (espejo del card header de ACU). Marco
        # quiere que la fila Ítem · Descripción · ... esté con el gris suave
        # para que actúe como divisor visual antes de los datos.
        '<table class="data" width="100%">'
        '<thead><tr>'
        + ''.join(ths[c] for c in _campos) +
        '</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody>'
        '</table>'
    )

    # Pie de presupuesto — refleja exactamente el pie configurado en la
    # pestaña «Pie» del proyecto (lee `pie_rubros` activos + `gastos_generales`).
    # En modo «precio cerrado» se usa el pie reducido (Sub Total + IGV + Total).
    if extracto:
        # Extracto de una selección de partidas: NO se emite el pie del
        # proyecto. GG, utilidad e IGV son porcentajes sobre el costo directo
        # COMPLETO; aplicarlos a una selección parcial daría un «total» que no
        # corresponde a nada. Se cierra con el subtotal de lo seleccionado.
        pie_rows = [(rotulo_subtotal or "Subtotal de las partidas seleccionadas",
                     totales.get('cd', 0) or 0, 'total')]
    elif pie_override is not None:
        pie_rows = pie_override
    else:
        pie_rows = _build_pie_rows(pid, totales.get('cd', 0) or 0)
    tot_html = []
    for label, val, cls in pie_rows:
        tot_html.append(
            f'<tr class="{cls}">'
            f'<td class="lbl">{escape(label)}</td>'
            f'<td class="val" style="width:120pt">{sym} {_fmt(val, dec)}</td>'
            f'</tr>'
        )
    # Separación clara entre la tabla de partidas y el pie
    parts.append('<p style="margin-top:28pt">&nbsp;</p>')
    parts.append(
        '<table class="totales" align="right" width="55%">'
        f'{"".join(tot_html)}</table>'
    )
    if extracto and rotulo_subtotal:
        return "\n".join(parts)
    if extracto:
        # Aviso explícito: que nadie confunda el extracto con el presupuesto.
        parts.append('<p style="margin-top:14pt">&nbsp;</p>')
        parts.append(
            f'<p style="margin-top:0;font-style:italic;color:{SLATE_700};'
            f' font-size:9pt">Extracto: incluye únicamente las partidas '
            f'seleccionadas. No es el presupuesto del proyecto y no lleva '
            f'gastos generales, utilidad ni IGV.</p>'
        )
        return "\n".join(parts)

    # Monto total en letras — debajo del pie, alineado a la derecha. Sale de
    # la fila del total que se acaba de imprimir (issue #56).
    total_letras = _monto_en_letras(pie_rows[-1][1], proy.get('moneda') or 'Soles')
    parts.append('<p style="margin-top:18pt">&nbsp;</p>')
    parts.append(
        f'<p align="right" style="margin-top:0;font-style:italic;'
        f' color:{SLATE_700};font-size:9.5pt">'
        f'Son: {escape(total_letras)}.</p>'
    )
    firmas = _firmas_html(_formato)
    if firmas:
        parts.append(firmas)
    return "\n".join(parts)


@con_moneda_del_proyecto
def _html_presupuesto_por_formula(pid: int, proy: dict, items: list) -> str:
    """El presupuesto separado por fórmula polinómica (issue #71): cada
    fórmula con sus partidas —las de los sub-presupuestos que cubre— y su
    subtotal de costo directo, y al final un cuadro con lo que pesa cada una.
    Lo piden los expedientes técnicos en Perú (PowerCost lo tiene)."""
    from core import formula_polinomica as fp
    sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
    dec = get_decimales_ppto()
    col = colores_titulos()[0]
    formulas = fp.listar_formulas(pid, crear=False) or [
        {'numero': 1, 'nombre': 'Fórmula 01', 'subpresupuestos': []}]
    hojas = [e for e in items if not e['partida'].get('es_titulo')]
    # Nombre de cada sub-presupuesto como lo imprime el resto de reportes
    # (el Principal con el campo del proyecto).
    nom_sub = {g['id']: g['nombre'] for g in subpresupuestos_de(pid)}
    conn = get_db()
    try:
        bloques = []
        cubiertas: set = set()
        for f in formulas:
            subs = [s['id'] for s in f['subpresupuestos']]
            ids = set(fp._partidas_de_formula(conn, pid, subs))
            cubiertas |= ids
            nombre = (f.get('nombre') or '').strip() or f"Fórmula {f['numero']:02d}"
            alcance = (', '.join(nom_sub.get(s['id']) or s['nombre']
                                 for s in f['subpresupuestos'])
                       if subs else 'Toda la obra')
            bloques.append((nombre, alcance, ids, set(subs) if subs else None))
    finally:
        conn.close()
    sueltas = {e['partida']['id'] for e in hojas} - cubiertas
    if sueltas:
        bloques.append(('Partidas sin fórmula polinómica',
                        'Sub-presupuestos que ninguna fórmula cubre', sueltas,
                        None))

    parts = ['<h2>Presupuesto por Fórmula Polinómica</h2>']
    resumen = []
    for k, (nombre, alcance, ids, subs) in enumerate(bloques):
        # Primero las filas de sus sub-presupuestos: los códigos se repiten
        # entre sub-presupuestos y el filtro por posición se llevaría un
        # título homónimo de otro.
        propias = items if subs is None else [
            e for e in items if e['partida'].get('sub_presupuesto_id') in subs]
        sel = filtrar_items_por_pids(propias, ids) if ids else []
        cd = sum((e.get('total') or 0) for e in sel
                 if not e['partida'].get('es_titulo'))
        resumen.append((nombre, cd))
        parts.append(
            f'<p style="margin:{18 if k else 6}pt 0 2pt 0;font-size:11pt;'
            f'font-weight:700;color:{col};text-decoration:underline">'
            f'{escape(nombre)}</p>'
            f'<p style="margin:0 0 6pt 0;font-size:8.5pt;color:{SLATE_500}">'
            f'{escape(alcance)}</p>')
        if not sel:
            parts.append(f'<p style="color:{SLATE_300};font-style:italic;'
                         'font-size:8.5pt">Sin partidas.</p>')
            continue
        parts.append(_html_presupuesto(
            pid, proy, sel, {'cd': cd}, incluir_meta=False, extracto=True,
            rotulo_subtotal=f'Costo directo — {nombre}'))

    total = sum(v for _n, v in resumen)
    filas = ''.join(
        f'<tr><td>{escape(n)}</td><td class="r">{sym} {_fmt(v, dec)}</td>'
        f'<td class="r">{fmt_pct(100 * v / total if total else 0, 2)}</td></tr>'
        for n, v in resumen)
    parts.append(
        '<p style="margin-top:22pt">&nbsp;</p>'
        '<table class="totales" align="right" width="70%">'
        f'<tr class="sub"><td class="lbl">Fórmula</td>'
        f'<td class="val">Costo directo</td><td class="val">Incidencia</td></tr>'
        + filas.replace('<td>', '<td class="lbl">').replace(
            '<td class="r">', '<td class="val">')
        + f'<tr class="total"><td class="lbl">Costo directo total</td>'
        f'<td class="val">{sym} {_fmt(total, dec)}</td>'
        f'<td class="val">{fmt_pct(100 if total else 0, 2)}</td></tr>'
        '</table>')
    return "\n".join(parts)


_ACU_TIPO_LABEL = {'MO': 'Mano de obra', 'MAT': 'Materiales',
                   'EQ': 'Equipos', 'SC': 'Sub-contratos'}
_ACU_TIPO_COLOR = {'MO': MO_COLOR, 'MAT': MAT_COLOR,
                   'EQ': EQ_COLOR, 'SC': SC_COLOR}


@con_moneda_del_proyecto
def _html_acus(pid: int, proy: dict, items: list) -> str:
    o, od, _os = _brand_colors()
    sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
    dec = get_decimales_ppto()
    conn = get_db()

    parts = ['<h2>Análisis de Costos Unitarios</h2>']
    solo_monto = herramientas_solo_monto()

    # Los análisis de las sub-partidas usadas van al final (issue #23).
    from core.subpartidas import usadas_en
    subs = [{'partida': dict(f)} for f in usadas_en(
        conn, [e['partida']['id'] for e in items])]

    # Sub-presupuesto de cada partida, para el encabezado de la hoja (#73).
    _sub_de = {id(e): nom for nom, its in agrupar_items_por_sub(pid, items)
               for e in its}
    _sub_marcado = None

    cnt = 0
    en_subs = False
    for entry in [*items, *subs]:
        p = entry['partida']
        if p.get('es_titulo'):
            continue
        _ancla = ''
        _nom_sub = _sub_de.get(id(entry))
        if _nom_sub and _nom_sub != _sub_marcado:
            _sub_marcado = _nom_sub
            _ancla = _ancla_sub(_nom_sub)
        if p.get('es_subanalisis') and not en_subs:
            en_subs = True
            parts.append('<h2>Análisis de sub-partidas</h2>')
        cnt += 1
        acu_items, totales_tipo = get_acu_items(conn, p['id'])
        cu = sum(totales_tipo.values())

        # Encabezado de la partida — dentro del wrap (usar <p> con margins
        # explícitos para evitar colapso de altura en QTextDocument)
        # Sin rendimiento el segmento entero DESAPARECE de la meta — no se
        # imprime «— /día», que es un hueco con unidades (pedido de David
        # Ramos, 5 sep 2026: subcontratos y partidas globales no dependen del
        # rendimiento).
        rend_txt = texto_rendimiento(p.get('rendimiento'), p.get('unidad'))
        meta_rend = (f'Rendimiento: <b>{escape(rend_txt)}</b> &nbsp;·&nbsp; '
                     if rend_txt else '')
        head_html = (
            f'<p style="margin:0 0 4pt 0;font-size:10pt;font-weight:700;color:{SLATE_900}">'
            f'{_ancla}{escape(p.get("item") or "")} &nbsp; {escape(p.get("descripcion") or "")}</p>'
            f'<p style="margin:0;font-size:8.5pt;color:{SLATE_500}">'
            f'Unidad: <b>{escape(p.get("unidad") or "—")}</b> &nbsp;·&nbsp; '
            f'{meta_rend}'
            f'Costo Unit.: <b>{sym} {_fmt(cu, dec)}</b>'
            f'</p>'
        )

        if not acu_items:
            parts.append(
                f'<table class="acu-wrap" cellspacing="0" cellpadding="0" width="100%">'
                f'<tr><td class="acu-head">{head_html}</td></tr>'
                f'<tr><td class="acu-body">'
                f'<p style="color:{SLATE_300};font-style:italic;font-size:8.5pt;margin:6pt 0">'
                'Sin recursos definidos.</p>'
                f'</td></tr></table>'
                '<p style="margin:0;font-size:16pt">&nbsp;</p>'
            )
            continue

        # Un bloque por tipo con su rótulo y aire entre bloques: antes iban
        # todos los recursos en una sola lista, distinguidos solo por la
        # etiqueta de color, y el ACU se leía «muy comprimido» (pedido de un
        # usuario de Chile, issue #31). Los subtotales siguen juntos al final.
        grupos = {}
        for it in acu_items:
            grupos.setdefault(it.get('tipo') or 'MAT', []).append(it)
        orden = [k for k in ('MO', 'MAT', 'EQ', 'SC') if k in grupos]
        orden += [k for k in grupos if k not in orden]
        rows = []
        for g, tipo in enumerate(orden):
            if g:
                rows.append('<tr class="spacer"><td colspan="7" '
                            'style="font-size:5pt">&nbsp;</td></tr>')
            color = _ACU_TIPO_COLOR.get(tipo, SLATE_700)
            rows.append(
                f'<tr class="acu-grupo"><td colspan="7" style="color:{color}">'
                f'{escape(_ACU_TIPO_LABEL.get(tipo, tipo).upper())}</td></tr>')
            for j, it in enumerate(grupos[tipo]):
                pill_cls = {'MO': 'pill-mo', 'MAT': 'pill-mat',
                            'EQ': 'pill-eq', 'SC': 'pill-sc'}.get(tipo, 'pill-mat')
                cls = "alt" if (j % 2) else ""
                oculta = solo_monto and es_herramienta_pct(tipo, it.get('unidad'))
                nota = nota_desperdicio(it.get('desperdicio'))
                nota = (f' <span style="color:{SLATE_500}">({nota})</span>'
                        if nota else '')
                rows.append(
                    f'<tr class="{cls}">'
                    f'<td><span class="pill {pill_cls}">{escape(tipo)}</span></td>'
                    f'<td>{escape(it.get("descripcion") or "")}{nota}</td>'
                    f'<td class="c">{"" if oculta else escape(it.get("unidad") or "")}</td>'
                    f'<td class="r">{"" if oculta else _fmt_cuadrilla(it)}</td>'
                    f'<td class="r">{"" if oculta else _fmt(it.get("cantidad"), get_decimales_cant_acu(tipo))}</td>'
                    f'<td class="r">{"" if oculta else _fmt(it.get("precio"), dec)}</td>'
                    f'<td class="r">{_fmt(it.get("parcial"), dec)}</td>'
                    f'</tr>'
                )
        rows.append('<tr class="spacer"><td colspan="7" '
                    'style="font-size:6pt">&nbsp;</td></tr>')
        # Subtotales por tipo
        sub_rows = []
        for k, label in _ACU_TIPO_LABEL.items():
            v = totales_tipo.get(k, 0)
            if v:
                sub_rows.append(
                    f'<tr style="background:white;border-top:1pt solid {o}">'
                    f'<td colspan="6" class="r" style="font-weight:600;color:{SLATE_700}">'
                    f'{escape(label)}</td>'
                    f'<td class="r" style="font-weight:600">{_fmt(v, dec)}</td>'
                    f'</tr>'
                )
        sub_rows.append(
            f'<tr style="background:white;color:{od}">'
            f'<td colspan="6" class="r" style="font-weight:700;'
            f' border-top:1.5pt solid {o};border-bottom:1.5pt solid {o}">'
            f'COSTO UNITARIO TOTAL</td>'
            f'<td class="r" style="font-weight:700;'
            f' border-top:1.5pt solid {o};border-bottom:1.5pt solid {o}">'
            f'{_fmt(cu, dec)}</td>'
            f'</tr>'
        )

        # Anchos como atributo HTML width="N%" en cada <th> — QTextDocument
        # respeta el atributo HTML pero IGNORA style="table-layout:fixed" y
        # mezcla auto-layout cuando ve `style="width:Xpt"`. Con porcentajes
        # sumando 100% sobre `<table width="100%">`, el engine reparte
        # exactamente las mismas proporciones en cada partida → todas las
        # tablas ACU quedan alineadas verticalmente entre partidas.
        data_table = (
            '<table class="data acu" width="100%">'
            '<thead><tr>'
            '<th width="7%">Tipo</th>'
            '<th width="38%">Recurso</th>'
            '<th width="7%" align="center">Und</th>'
            '<th width="10%" align="right">Cuadrilla</th>'
            '<th width="12%" align="right">Cantidad</th>'
            '<th width="12%" align="right">Precio</th>'
            '<th width="14%" align="right">Parcial</th>'
            '</tr></thead>'
            f'<tbody>{"".join(rows)}{"".join(sub_rows)}</tbody>'
            '</table>'
        )

        parts.append(
            f'<table class="acu-wrap" cellspacing="0" cellpadding="0" width="100%">'
            f'<tr><td class="acu-head">{head_html}</td></tr>'
            f'<tr><td class="acu-body">{data_table}</td></tr>'
            f'</table>'
            '<p style="margin:0;font-size:16pt">&nbsp;</p>'
        )

    if cnt == 0:
        parts.append('<p style="color:#888;font-style:italic">No hay partidas con ACU.</p>')

    conn.close()
    return "\n".join(parts)


@con_moneda_del_proyecto
def _html_metrados(pid: int, proy: dict, items: list, solo_acero: bool = False) -> str:
    """Hoja de metrados — detalle por partida con metrados_detalle / acero_detalle.

    `solo_acero`: la Planilla de Acero (lo que imprime la pestaña Acero de la
    Hoja de Metrados): solo las partidas con detalle de acero."""
    o, od, _os = _brand_colors()
    conn = get_db()
    parts = ['<h2>Planilla de Acero</h2>' if solo_acero else '<h2>Hoja de Metrados</h2>']

    # Con varios sub-presupuestos, cada bloque abre con su nombre para no
    # leer decenas de planillas seguidas sin saber a cuál pertenecen.
    # El nombre se resuelve por ENTRADA (no marcando la primera) y se emite
    # de forma perezosa: muchas partidas se saltan por no tener planilla, así
    # que la cabecera debe salir junto a la primera que REALMENTE se imprime.
    _sub_de: dict = {}
    for _nom_sub, _its in agrupar_items_por_sub(pid, items):
        for _e in _its:
            _sub_de[id(_e)] = _nom_sub
    _sub_emitido = None

    cnt = 0
    for entry in items:
        p = entry['partida']
        if p.get('es_titulo'):
            continue
        # Detalle estándar
        detalles = conn.execute(
            "SELECT * FROM metrados_detalle WHERE partida_id=? ORDER BY orden, id",
            (p['id'],)
        ).fetchall()
        # Detalle de acero (exclusión mutua)
        aceros = conn.execute(
            "SELECT * FROM acero_detalle WHERE partida_id=? ORDER BY orden, id",
            (p['id'],)
        ).fetchall()

        # Mostrar la partida si tiene planilla, acero, O metrado directo (manual)
        if not detalles and not aceros and not (p.get('metrado') or 0):
            continue
        if solo_acero and not aceros:
            continue
        cnt += 1

        _nom_sub_cab = _sub_de.get(id(entry))
        if _nom_sub_cab and _nom_sub_cab != _sub_emitido:
            _sub_emitido = _nom_sub_cab
            parts.append(
                f'<p style="margin:14pt 0 6pt 0;font-size:10.5pt;'
                f' font-weight:700;color:{colores_titulos()[0]};text-decoration:underline">'
                f'{_ancla_sub(_nom_sub_cab)}{escape(_nom_sub_cab)}</p>'
            )

        # Usar <p> con márgenes explícitos en lugar de <div>s — QTextDocument
        # respeta mejor la altura de párrafos y evita que el header colapse
        head_html = (
            f'<p style="margin:0 0 4pt 0;font-size:10pt;font-weight:700;color:{SLATE_900}">'
            f'{escape(p.get("item") or "")} &nbsp; {escape(p.get("descripcion") or "")}</p>'
            f'<p style="margin:0;font-size:8.5pt;color:{SLATE_500}">'
            f'Unidad: <b>{escape(p.get("unidad") or "—")}</b> &nbsp;·&nbsp; '
            f'Metrado total: <b>{_fmt(p.get("metrado"), get_decimales_metrado())}</b>'
            f'</p>'
        )

        if aceros:
            # Tabla de acero
            rows = []
            total_kg = 0.0
            for j, a in enumerate(aceros):
                a = dict(a)
                cls = "alt" if (j % 2) else ""
                parcial = a.get('parcial') or 0
                total_kg += parcial
                rows.append(
                    f'<tr class="{cls}">'
                    f'<td>{escape(a.get("descripcion") or "")}</td>'
                    f'<td class="c">{escape(a.get("diametro") or "")}</td>'
                    f'<td class="r">{_fmt_conteo(a.get("n_estructuras"))}</td>'
                    # Factor sin dato = celda vacía, como en la planilla:
                    # un «0» impreso hacía que el parcial no cuadrara.
                    f'<td class="r">{_fmt_conteo(a.get("n_veces"))}</td>'
                    f'<td class="r">{_fmt_conteo(a.get("n_elementos"))}</td>'
                    f'<td class="r">{"" if a.get("longitud") is None else _fmt(a.get("longitud"), 4)}</td>'
                    f'<td class="r">{"" if a.get("kg_ml") is None else _fmt(a.get("kg_ml"), 4)}</td>'
                    f'<td class="r">{_fmt(parcial, 4)}</td>'
                    f'</tr>'
                )
            rows.append(
                f'<tr style="background:white;border-top:1pt solid {SLATE_700}">'
                f'<td colspan="7" class="r" style="font-weight:700;color:{od}">Total acero (kg)</td>'
                f'<td class="r" style="font-weight:700;color:{od}">{_fmt(total_kg, 4)}</td>'
                f'</tr>'
            )
            # Anchos como atributo HTML width="N%" — único patrón que
            # QTextDocument respeta para mantener columnas alineadas
            # verticalmente cuando hay varias tablas seguidas (una por
            # partida). Ver `[[feedback_qtextdoc_table_width]]`.
            data_table = (
                '<table class="data" width="100%">'
                '<thead><tr>'
                # N° estr. (n_estructuras) faltaba y el parcial no cuadraba
                # con las columnas impresas (caza de bugs 3.2.8).
                '<th width="21%">Descripción</th>'
                '<th width="9%" align="center">Ø</th>'
                '<th width="10%" align="right">N° estr.</th>'
                '<th width="10%" align="right">Veces</th>'
                '<th width="10%" align="right">N° elem.</th>'
                '<th width="13%" align="right">Longitud</th>'
                '<th width="12%" align="right">kg/m</th>'
                '<th width="15%" align="right">Parcial</th>'
                '</tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table>'
            )
        else:
            rows = []
            total = 0.0
            # Fallback: metrado ingresado manualmente sin planilla → fila
            # sintética con el valor en "N° elem" (mismo criterio que la vista
            # de proyecto: el árbol guarda el metrado en partidas.metrado)
            if not detalles and (p.get('metrado') or 0):
                detalles = [{
                    'descripcion': 'Metrado directo',
                    'n_estructuras': None,
                    'n_elementos': p.get('metrado') or 0,
                    'area': None, 'largo': None, 'ancho': None, 'alto': None,
                    'parcial': p.get('metrado') or 0,
                }]
            for j, d in enumerate(detalles):
                d = dict(d)
                cls = "alt" if (j % 2) else ""
                parcial = d.get('parcial') or 0
                total += parcial
                rows.append(
                    f'<tr class="{cls}">'
                    f'<td>{escape(d.get("descripcion") or "")}</td>'
                    f'<td class="r">{_fmt(d.get("n_estructuras"), 2) if d.get("n_estructuras") else ""}</td>'
                    f'<td class="r">{_fmt(d.get("n_elementos"), 2) if d.get("n_elementos") else ""}</td>'
                    f'<td class="r">{_fmt(d.get("area"), 4) if d.get("area") else ""}</td>'
                    f'<td class="r">{_fmt(d.get("largo"), 4) if d.get("largo") else ""}</td>'
                    f'<td class="r">{_fmt(d.get("ancho"), 4) if d.get("ancho") else ""}</td>'
                    f'<td class="r">{_fmt(d.get("alto"), 4) if d.get("alto") else ""}</td>'
                    f'<td class="r">{_fmt(parcial, 2)}</td>'
                    f'</tr>'
                )
            rows.append(
                f'<tr style="background:white;border-top:1pt solid {SLATE_700}">'
                f'<td colspan="7" class="r" style="font-weight:700;color:{od}">'
                f'Total &nbsp;({escape(p.get("unidad") or "")})</td>'
                f'<td class="r" style="font-weight:700;color:{od}">{_fmt(total, 2)}</td>'
                f'</tr>'
            )
            # Idem: porcentajes vía atributo HTML para alineación entre
            # partidas. 6 columnas numéricas a 11% + Descripción 22% +
            # Parcial 12% = 100%.
            data_table = (
                '<table class="data" width="100%">'
                '<thead><tr>'
                '<th width="22%">Descripción</th>'
                '<th width="11%" align="right">N° estr.</th>'
                '<th width="11%" align="right">N° elem.</th>'
                '<th width="11%" align="right">Área</th>'
                '<th width="11%" align="right">Largo</th>'
                '<th width="11%" align="right">Ancho</th>'
                '<th width="11%" align="right">Alto</th>'
                '<th width="12%" align="right">Parcial</th>'
                '</tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table>'
            )

        parts.append(
            f'<table class="acu-wrap" cellspacing="0" cellpadding="0" width="100%">'
            f'<tr><td class="acu-head">{head_html}</td></tr>'
            f'<tr><td class="acu-body">{data_table}</td></tr>'
            f'</table>'
            '<p style="margin:0;font-size:16pt">&nbsp;</p>'
        )

    if cnt == 0:
        parts.append('<p style="color:#888;font-style:italic">'
                     + ('No hay partidas con planilla de acero.' if solo_acero
                        else 'No hay partidas con detalle de metrados.') + '</p>')

    conn.close()
    return "\n".join(parts)


def _procesar_cuerpo_html_spec(spec: str) -> str:
    """Procesa el cuerpo HTML (specs/memoria): justifica párrafos, convierte
    los guiones de viñeta en «•» y limita el tamaño de las imágenes. Si no es
    HTML, lo envuelve en un párrafo justificado. Mismo criterio que las
    especificaciones técnicas."""
    import re
    if '<' in spec and '>' in spec:
        body = spec

        def _strip_text_align(s):
            return re.sub(r'\btext-align\s*:\s*[a-z]+\s*;?\s*', '', s, flags=re.IGNORECASE)

        def _add_justify(match):
            tag = match.group(1)
            attrs = match.group(2) or ''
            m_align = re.search(r'\balign\s*=\s*"([^"]+)"', attrs, re.IGNORECASE)
            # `align="left"` es la izquierda que eligió el usuario en el
            # editor (`proyecto_view._html_del_editor`): se respeta. El
            # `text-align:left` de estilo (títulos de `a_html`) se justifica
            # como siempre.
            ya_alineado = m_align and m_align.group(1).lower() in ('center', 'right', 'left')
            if 'style="' in attrs.lower():
                def _fix_style(sm):
                    s = _strip_text_align(sm.group(1))
                    if ya_alineado:
                        return f'style="{s};line-height:1.5"'
                    return f'style="{s};text-align:justify;line-height:1.5"'
                attrs = re.sub(r'style="([^"]*)"', _fix_style, attrs, count=1, flags=re.IGNORECASE)
            else:
                extra = 'line-height:1.5' if ya_alineado else 'text-align:justify;line-height:1.5'
                attrs = f' style="{extra}"' + attrs
            if not ya_alineado and not re.search(r'\balign\s*=', attrs, re.IGNORECASE):
                attrs = ' align="justify"' + attrs
            return f'<{tag}{attrs}>'

        body = re.sub(r'<(p|div)((?:\s[^>]*)?)\s*>', _add_justify, body, flags=re.IGNORECASE)
        body = re.sub(r'(<(?:p|div|li)[^>]*>)\s*[-–]\s+', r'\1•  ', body, flags=re.IGNORECASE)

        def _limit_img(mm):
            tag = mm.group(0)
            tag = re.sub(r' width="([0-9]+)"',
                         lambda x: f' width="{min(int(x.group(1)), 380)}"',
                         tag, flags=re.IGNORECASE)
            tag = re.sub(r' height="([0-9]+)"',
                         lambda x: f' height="{min(int(x.group(1)), 280)}"',
                         tag, flags=re.IGNORECASE)
            if not re.search(r'\swidth=', tag, re.IGNORECASE):
                tag = tag.replace('<img', '<img width="380"', 1)
            return tag
        body = re.sub(r'<img[^>]+>', _limit_img, body, flags=re.IGNORECASE)
        return body
    return (f'<p align="justify" style="text-align:justify;line-height:1.5">'
            f'{escape(spec).replace(chr(10), "<br/>")}</p>')


def strip_titulo_memoria(memo: str) -> str:
    """Quita un título «MEMORIA DESCRIPTIVA» al inicio del contenido.

    La IA redacta la memoria comenzando con ese encabezado, pero el reporte
    ya pone su propio título (portada/encabezado en PDF, header + título en
    Word) → saldría dos veces. Esto lo elimina tanto en contenido HTML como
    en texto plano, sin tocar el resto.
    """
    import re
    if not memo:
        return memo
    s = memo.lstrip()
    norm = lambda t: re.sub(r'\s+', ' ', re.sub(
        r'[^a-záéíóúñ ]', '', re.sub(r'<[^>]+>', '', t), flags=re.I)
    ).strip().lower()
    # HTML: primer bloque <p>/<h1-6>/<div> cuyo texto sea «memoria descriptiva»
    m = re.match(r'\s*<(p|h[1-6]|div)\b[^>]*>(.*?)</\1>', s,
                 flags=re.I | re.S)
    if m and norm(m.group(2)) == 'memoria descriptiva':
        return s[m.end():].lstrip()
    # Texto plano: primera línea no vacía
    lineas = s.split('\n')
    for i, ln in enumerate(lineas):
        if not ln.strip():
            continue
        if norm(ln) == 'memoria descriptiva':
            return '\n'.join(lineas[i + 1:]).lstrip()
        break
    return memo


@con_moneda_del_proyecto
def _html_memoria_descriptiva(pid: int, proy: dict) -> str:
    """Memoria descriptiva del proyecto — un documento HTML procesado con el
    mismo estilo (viñetas/justificado) que las especificaciones técnicas."""
    memo = (proy.get('memoria_descriptiva') or '').strip()
    if not memo:
        from core.database import get_db
        conn = get_db()
        row = conn.execute(
            "SELECT memoria_descriptiva FROM proyectos WHERE id=?", (pid,)
        ).fetchone()
        conn.close()
        memo = ((row['memoria_descriptiva'] if row else '') or '').strip()
    # Título del documento — centrado y grande, espejo del de Word/ODT (la
    # portada lo lleva aparte; este encabeza el cuerpo del reporte).
    _o, od, _os = _brand_colors()
    titulo = (f'<p align="center" style="color:{od};font-size:18pt;'
              f'font-weight:bold;margin-bottom:14pt">MEMORIA DESCRIPTIVA</p>')
    if not memo:
        return (titulo + '<p style="color:#888;font-style:italic">'
                'Este proyecto aún no tiene memoria descriptiva. '
                'Genérala en la pestaña «Memoria» del proyecto.</p>')
    return titulo + _procesar_cuerpo_html_spec(strip_titulo_memoria(memo))


def _chunk_especificacion_partida(p: dict, spec: str) -> str:
    """Construye el HTML de UNA partida (encabezado + cuerpo procesado).
    Lo usa tanto el renderizado tradicional como el chunked (paginación atómica)."""
    import re
    o, od, _os = _brand_colors()
    is_titulo = bool(p.get('es_titulo'))
    nivel = p.get('nivel') or 1
    if is_titulo and nivel == 1:
        color, weight, sz, border = SLATE_900, '700', '12pt', f'2pt solid {SLATE_700}'
    elif is_titulo:
        color, weight, sz, border = SLATE_700, '700', '11pt', f'1pt solid {SLATE_500}'
    else:
        color, weight, sz, border = od, '700', '11pt', f'1.5pt solid {o}'

    head_html = (
        f'<div style="background:white;color:{color};padding:6pt 0;'
        f'border-bottom:{border};font-size:{sz};font-weight:{weight}">'
        f'{escape(p.get("item") or "")} &nbsp; '
        f'{escape(p.get("descripcion") or "")}'
        f'</div>'
        f'<p style="margin:0;font-size:10pt">&nbsp;</p>'
    )

    if '<' in spec and '>' in spec:
        body = spec

        def _strip_text_align(s):
            return re.sub(r'\btext-align\s*:\s*[a-z]+\s*;?\s*', '', s, flags=re.IGNORECASE)

        def _add_justify(match):
            tag = match.group(1)
            attrs = match.group(2) or ''
            m_align = re.search(r'\balign\s*=\s*"([^"]+)"', attrs, re.IGNORECASE)
            # `align="left"` es la izquierda que eligió el usuario en el
            # editor (`proyecto_view._html_del_editor`): se respeta. El
            # `text-align:left` de estilo (títulos de `a_html`) se justifica
            # como siempre.
            ya_alineado = m_align and m_align.group(1).lower() in ('center', 'right', 'left')
            if 'style="' in attrs.lower():
                def _fix_style(sm):
                    s = _strip_text_align(sm.group(1))
                    if ya_alineado:
                        return f'style="{s};line-height:1.5"'
                    return f'style="{s};text-align:justify;line-height:1.5"'
                attrs = re.sub(r'style="([^"]*)"', _fix_style, attrs, count=1, flags=re.IGNORECASE)
            else:
                extra = 'line-height:1.5' if ya_alineado else 'text-align:justify;line-height:1.5'
                attrs = f' style="{extra}"' + attrs
            if not ya_alineado and not re.search(r'\balign\s*=', attrs, re.IGNORECASE):
                attrs = ' align="justify"' + attrs
            return f'<{tag}{attrs}>'

        body = re.sub(r'<(p|div)((?:\s[^>]*)?)\s*>', _add_justify, body, flags=re.IGNORECASE)
        body = re.sub(r'(<(?:p|div|li)[^>]*>)\s*[-–]\s+', r'\1•  ', body, flags=re.IGNORECASE)

        def _limit_img(mm):
            tag = mm.group(0)
            tag = re.sub(r' width="([0-9]+)"',
                         lambda x: f' width="{min(int(x.group(1)), 380)}"',
                         tag, flags=re.IGNORECASE)
            tag = re.sub(r' height="([0-9]+)"',
                         lambda x: f' height="{min(int(x.group(1)), 280)}"',
                         tag, flags=re.IGNORECASE)
            if not re.search(r'\swidth=', tag, re.IGNORECASE):
                tag = tag.replace('<img', '<img width="380"', 1)
            return tag
        body = re.sub(r'<img[^>]+>', _limit_img, body, flags=re.IGNORECASE)
        cuerpo = body
    else:
        cuerpo = (
            f'<p align="justify" style="text-align:justify;line-height:1.5">'
            f'{escape(spec).replace(chr(10), "<br/>")}</p>'
        )

    return head_html + cuerpo


def chunks_especificaciones(pid: int, proy: dict, items: list) -> list[str]:
    """Devuelve una lista de fragmentos HTML, uno por partida con
    especificación. Cada fragmento es atómico — el renderer chunked lo
    coloca completo en una página, sin partirlo (evita los gaps de
    QTextDocument cuando una imagen no cabe en el espacio restante)."""
    chunks = []
    for entry in items:
        p = dict(entry['partida'])
        spec = (p.get('especificaciones') or '').strip()
        if not spec:
            continue
        chunks.append(_chunk_especificacion_partida(p, spec))
    return chunks


@con_moneda_del_proyecto
def _html_especificaciones(pid: int, proy: dict, items: list) -> str:
    """Hoja de especificaciones técnicas — bloques HTML por partida.
    Versión single-blob (usada por reporte 'completo'; el reporte
    'especificaciones' standalone usa renderizado chunked atómico)."""
    parts = ['<h2>Especificaciones Técnicas</h2>']
    cnt = 0
    primer = True
    for entry in items:
        p = dict(entry['partida'])
        spec = (p.get('especificaciones') or '').strip()
        if not spec:
            continue
        cnt += 1
        if not primer:
            parts.append('<p style="margin:0;font-size:28pt">&nbsp;</p>')
        primer = False
        parts.append(_chunk_especificacion_partida(p, spec))

    if cnt == 0:
        parts.append('<p style="color:#888;font-style:italic">'
                     'No hay especificaciones técnicas registradas en este proyecto.</p>')
    return "\n".join(parts)


def _png_curva_s_b64(periodos: list[float], acum_pct: list[float], *,
                     etiqueta_x: str = 'Semana',
                     width: int = 560, height: int = 280) -> str:
    """Renderiza una curva S (avance acumulado %) como PNG embebible."""
    import base64
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF, QBrush
    o, od, _os = _brand_colors()

    img = QImage(width * 2, height * 2, QImage.Format_ARGB32)
    img.fill(Qt.white)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, True)

    # Márgenes (en coordenadas 2x)
    ml, mr, mt, mb = 80, 50, 30, 70
    plot_w = width * 2 - ml - mr
    plot_h = height * 2 - mt - mb
    plot_l = ml
    plot_t = mt
    plot_r = ml + plot_w
    plot_b = mt + plot_h

    n = max(1, len(acum_pct))

    # Fondo grilla
    painter.setPen(QPen(QColor("#E2E8F0"), 1, Qt.DashLine))
    for i in range(0, 11):
        y = plot_b - (i / 10) * plot_h
        painter.drawLine(int(plot_l), int(y), int(plot_r), int(y))
    for i in range(0, n + 1):
        x = plot_l + (i / max(1, n)) * plot_w
        painter.drawLine(int(x), int(plot_t), int(x), int(plot_b))

    # Ejes principales
    painter.setPen(QPen(QColor("#475569"), 2))
    painter.drawLine(int(plot_l), int(plot_t), int(plot_l), int(plot_b))
    painter.drawLine(int(plot_l), int(plot_b), int(plot_r), int(plot_b))

    # Etiquetas Y (porcentaje)
    f = QFont('Inter', 16)
    painter.setFont(f)
    painter.setPen(QColor("#475569"))
    for i in range(0, 11, 2):
        y = plot_b - (i / 10) * plot_h
        painter.drawText(QRectF(20, y - 12, ml - 30, 24),
                         Qt.AlignRight | Qt.AlignVCenter, f"{i*10}%")

    # Etiquetas X (períodos)
    step = max(1, n // 12)
    for i in range(0, n, step):
        x = plot_l + ((i + 1) / max(1, n)) * plot_w
        painter.drawText(QRectF(x - 30, plot_b + 10, 60, 20),
                         Qt.AlignCenter, str(i + 1))
    # Título eje X
    f_t = QFont('Inter', 16); f_t.setItalic(True)
    painter.setFont(f_t)
    painter.setPen(QColor("#94A3B8"))
    painter.drawText(QRectF(plot_l, plot_b + 36, plot_w, 24),
                     Qt.AlignCenter, etiqueta_x)

    # Trazado de la curva (relleno)
    if n > 0:
        pts = []
        for i, v in enumerate(acum_pct):
            x = plot_l + ((i + 1) / max(1, n)) * plot_w
            y = plot_b - max(0, min(100, v)) / 100 * plot_h
            pts.append(QPointF(x, y))
        # Punto inicial en (plot_l, plot_b) para área
        area = QPolygonF([QPointF(plot_l, plot_b)] + pts + [QPointF(pts[-1].x(), plot_b)])
        painter.setPen(Qt.NoPen)
        # Área translúcida bajo la curva — derivada del color de marca
        _fill = QColor(o); _fill.setAlpha(60)
        painter.setBrush(QBrush(_fill))
        painter.drawPolygon(area)
        # Línea (más oscura para mejor contraste sobre el área translúcida)
        painter.setPen(QPen(QColor(od), 4))
        painter.setBrush(Qt.NoBrush)
        for i in range(len(pts) - 1):
            painter.drawLine(pts[i], pts[i + 1])
        # Puntos (color de marca pleno)
        painter.setBrush(QBrush(QColor(o)))
        painter.setPen(QPen(QColor("white"), 2))
        for p in pts:
            painter.drawEllipse(p, 5, 5)

    painter.end()

    img = img.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    b64 = bytes(ba.toBase64()).decode('ascii')
    return f'<img src="data:image/png;base64,{b64}" width="{width}" height="{height}"/>'


def _non_working_set_for(proy: dict, n_dias: int) -> set:
    """Días corridos no laborables, la misma regla que la pantalla
    (`core.cronograma.dias_no_laborables`)."""
    from core.cronograma import dias_no_laborables
    return dias_no_laborables(proy, n_dias)


def _cargar_cronograma_data(pid: int) -> tuple[dict, dict, dict]:
    """Devuelve (cronograma_map, items_dict, ...) — helper interno."""
    conn = get_db()
    rows = conn.execute(
        "SELECT c.partida_id, c.duracion, c.inicio_dia, c.predecesoras, "
        "       c.es_hito, c.segmentos "
        "FROM cronograma_partidas c "
        "JOIN partidas p ON p.id = c.partida_id "
        "WHERE p.proyecto_id = ?",
        (pid,)
    ).fetchall()
    conn.close()
    return {r['partida_id']: dict(r) for r in rows}


def _cpm_reporte(pid: int, proy: dict, cron: dict, plazo: int) -> dict:
    """El CPM de la pantalla para los reportes: `{partida_id: {ES, EF…}}`.

    Corre sobre TODAS las partidas del proyecto en el orden del Gantt
    (`partidas_ops.partidas_en_orden`), no sobre los `items` del reporte: las
    predecesoras se escriben con el «#» de fila, que solo existe en esa
    numeración (agrupada por sub-presupuesto). Con otra lista —la de
    `calcular_totales`, o un extracto— cada «#» apuntaba a otra partida.
    `{}` si algo falla: el reporte cae al `inicio_dia` guardado."""
    from core.cronograma import cpm
    from core.partidas_ops import COLUMNAS_CPM, partidas_en_orden
    try:
        conn = get_db()
        try:
            partidas = partidas_en_orden(conn, pid, COLUMNAS_CPM)
        finally:
            conn.close()
        nw = _non_working_set_for(proy, plazo + 365)
        # Gantt, valorizado, adquisiciones y Curva S (y su vista previa)
        # piden el mismo CPM: la clave lleva TODO lo que entra al cálculo,
        # así que cualquier cambio lo recalcula.
        clave = (pid, plazo, frozenset(nw),
                 tuple(tuple(p[c] for c in COLUMNAS_CPM) for p in partidas),
                 tuple(sorted((k, tuple(sorted(v.items())))
                              for k, v in cron.items())))
        res = _CPM_CACHE.get(clave)
        if res is None:
            res = cpm(cron, partidas, plazo, nw)
            if len(_CPM_CACHE) >= 8:
                _CPM_CACHE.pop(next(iter(_CPM_CACHE)))
            _CPM_CACHE[clave] = res
        return {k: dict(v) for k, v in res.items()}
    except Exception:                                   # noqa: BLE001
        return {}


_CPM_CACHE: dict = {}


#: Hueco ante cada monto de los cronogramas por período (issue #49).
#: QTextDocument solo aplica el `padding` de celda escrito en px: el
#: «padding:5pt 6pt» de esas tablas no hace nada, y con montos grandes cada
#: columna queda al ancho justo de su cifra y la siguiente empieza pegada
#: («129,05» + «3.961.800,89» → «129,053.961.800,89»).
_HUECO_MONTO = 'padding-left:6px;'


def _ancho_cuerpo_px(pid: int, paper: str, orient: str) -> float:
    """Ancho del cuerpo del PDF en px del documento, como lo maqueta
    `_PdfRenderer`: papel menos márgenes, dividido por la escala del texto
    (a 90 % la página lógica es más ancha)."""
    formato = get_formato(pid)
    w_in, h_in = _PdfRenderer.PAPER_SIZES_IN.get(paper, _PdfRenderer.PAPER_SIZES_IN['A4'])
    if orient == 'landscape':
        w_in, h_in = h_in, w_in
    mm = margenes_mm(formato)
    _px = lambda v: int(round(v / 25.4 * 96))
    return (int(w_in * 96) - _px(mm['izq']) - _px(mm['der'])) / texto_escala(formato)


#: Ancho mínimo de la descripción en el cronograma valorizado (px): por debajo
#: cada partida se parte en demasiados renglones. Es lo que le quedaba con
#: montos normales en A4 vertical antes de medir las columnas.
_DESC_MIN_CRONO_PX = 80

#: Las cifras se cuentan al 70 % de su ancho: `_ajustar_montos` las estrecha
#: sin tocar el tamaño hasta el 62 %, así que con este margen nunca llega a
#: achicar la letra, y los montos normales conservan los 3 períodos por hoja
#: de A4 vertical que tenían (ya salían estrechadas así).
_ESTRECHO_CRONO = 0.70


def _anchos_cronograma_valorizado(partidas_data, totales_periodo, acumulado,
                                  pct_per, pct_acum, dec, w_item) -> tuple:
    """(px de las columnas fijas, px de cada período) del cronograma
    valorizado, medidos con las cifras que de verdad se imprimen.

    Antes se suponía 84 pt por período y 341 pt de columnas fijas, sin mirar
    los montos: con cifras de 1 200 millones las columnas reales eran el
    doble, la tabla no cabía y `_ajustar_montos` estrechaba y achicaba las
    cifras hasta 5 pt en A4 vertical. QTextDocument da a cada columna el
    ancho de su contenido más el `padding` en px: el `width:52pt` y el
    `padding:5pt 6pt` de las cabeceras y celdas NO cuentan (medido). Cada
    celda de monto: su cifra (8.5 pt; negrita en las filas resumen) +
    `_HUECO_MONTO` (6 px) + 2 px de redondeo, contada al `_ESTRECHO_CRONO`.
    Medido con la tipografía del reporte (`_w_item_fijo` ya la fijó)."""
    hueco = 6 + 2
    cache: dict = {}

    def w(txt: str, bold: bool = False) -> float:
        k = (txt, bold)
        if k not in cache:
            cache[k] = _fm_item(8.5, bold).horizontalAdvance(txt) * _ESTRECHO_CRONO
        return cache[k]

    filas = [rp for rp in partidas_data if not rp['titulo']]
    met = max([w(fmt_doc(v)) for rp in filas for v in rp['distrib_met'] if v > 0]
              or [0])
    val = max([w(_fmt(v, dec)) for rp in filas for v in rp['distrib'] if v > 0]
              + [w(_fmt(v, dec), True) for v in (*totales_periodo, *acumulado) if v > 0]
              + [w(fmt_pct(v), True) for v in (*pct_per, *pct_acum)] or [0])
    # Cabeceras Met. / Valor. (7 pt negrita) por si las cifras son mínimas.
    sub_min = _fm_item(7, True).horizontalAdvance('Valor.') + 2
    por_periodo = max(sub_min, met + hueco) + max(sub_min, val + hueco) + 1

    und = max([_fm_item(8.5, False).horizontalAdvance(str(rp['p'].get('unidad') or
                                                         rp['p'].get('und') or ''))
               for rp in filas]
              + [_fm_item(8, True).horizontalAdvance('Und')]) + 2
    cant = max([w(fmt_doc(rp['p'].get('metrado') or 0)) for rp in filas] or [0]) + hueco
    precio = max([w(_fmt(rp['p'].get('precio_unitario') or 0, dec)) for rp in filas]
                 or [0]) + hueco
    parcial = max([w(_fmt(rp['parcial'] or 0, dec)) for rp in filas] or [0]) + hueco
    total = w(_fmt(sum(totales_periodo), dec), True) + hueco
    cab = _fm_item(8, True).horizontalAdvance('Cantidad') + 2
    fijo = (w_item + _DESC_MIN_CRONO_PX
            + und + max(cab, cant) + max(cab, precio) + max(cab, parcial)
            + max(cab, total, parcial)
            + 2 + 1)                        # divisorias medias (la 2.ª, del último período)
    return fijo, por_periodo


@con_moneda_del_proyecto
def _html_cronograma_valorizado(pid: int, proy: dict, items: list, *,
                                 escala: str = 'semana',
                                 paper: str = 'A4',
                                 orient: str = 'portrait',
                                 periodos_por_pagina: int = 0,
                                 show_fechas: bool = False) -> str:
    """Cronograma valorizado — distribución del parcial por período (semana
    o mes). Paginación automática horizontal: divide los períodos en
    chunks según el ancho de papel y genera una tabla por chunk con su
    page-break. Cada chunk repite las partidas con su subconjunto de
    períodos y las 4 filas de resumen (TOTAL · % PERÍODO · ACUMULADO ·
    % ACUMULADO) calculadas globalmente."""
    from core.cronograma import (distribuir_ventanas, ventanas_periodos,
                                 corte_fin_de_mes, nombre_mes_corte, cpm)
    o, od, _os = _brand_colors()
    dec = get_decimales_ppto()
    plazo = int(proy.get('plazo') or 30)
    cron = _cargar_cronograma_data(pid)

    period_days = 7 if escala == 'semana' else 30
    label = 'Semana' if escala == 'semana' else 'Mes'
    label_plural = 'semanas' if escala == 'semana' else 'meses'

    # Correr CPM como en la UI — usa las predecesoras + saltos por feriados
    # para calcular la fecha real de cada partida (no la "inicio_dia" cruda).
    tasks_cpm = _cpm_reporte(pid, proy, cron, plazo)
    max_ef = max((t['EF'] for t in tasks_cpm.values() if t.get('EF', 0) > 0),
                  default=plazo)
    ventanas = ventanas_periodos(proy, max(max_ef, plazo), period_days)
    n_periods = len(ventanas)

    # Paleta — alineada con `table.data` del resto de reportes (ver
    # `_base_css()`). Gridlines suaves silver-100, header sin fondo con
    # solo borde inferior slate-700, filas resumen con bg muy sutil.
    GRID         = "#CBD5E1"   # silver/slate sutil — un poco más visible que SLATE_100
    GRID_HDR_BOT = SLATE_700   # borde inferior acentuado del header (idem)
    BG_MONTO     = "#F1F5F9"   # silver muy claro para filas TOTAL/ACUMULADO
    BG_PCT       = "#FBFCFD"   # casi imperceptible para filas %
    HDR_BG       = "white"     # sin fondo — solo bordes (como table.data th)
    BG_TITLE1    = "white"     # títulos con borde, no con bg
    TXT_DK       = SLATE_900
    LBL_GREY     = SLATE_700

    # ── Calcular distribuciones completas para TODAS las partidas ─────────
    # Cabecera por sub-presupuesto (proyectos con más de uno), igual que en
    # la vista del valorizado: se marca la 1ª entrada de cada grupo.
    _cab_sub_val: dict = {}
    for _nom_sub, _its in agrupar_items_por_sub(pid, items):
        if _its:
            _cab_sub_val[id(_its[0])] = _nom_sub

    partidas_data = []
    for i, entry in enumerate(items):
        p = entry['partida']
        es_titulo = bool(p.get('es_titulo'))
        _cab = _cab_sub_val.get(id(entry))
        if _cab:
            partidas_data.append({'titulo': True, 'sub': _cab, 'p': p,
                                  'parcial': 0, 'nivel': 0})
        if es_titulo:
            partidas_data.append({
                'titulo': True, 'p': p, 'parcial': entry['total'],
                'nivel': p.get('nivel') or 1,
            })
            continue
        c = cron.get(p['id'], {})
        dur = c.get('duracion') or 0
        segs = c.get('segmentos') or ''
        parcial = entry['total'] or 0
        # Usar el ES calculado por CPM (igual que la UI). Si CPM no devolvió
        # nada, caer al inicio_dia crudo.
        t_cpm = tasks_cpm.get(p['id'], {})
        ini = t_cpm.get('ES') or (c.get('inicio_dia') or 1)
        metrado_tot = p.get('metrado') or 0
        if dur > 0 and parcial > 0:
            distrib = distribuir_ventanas(segs, ini, dur, parcial, ventanas)
            distrib_met = (distribuir_ventanas(segs, ini, dur, metrado_tot, ventanas)
                           if metrado_tot else [0.0] * n_periods)
        else:
            distrib = [0.0] * n_periods
            distrib_met = [0.0] * n_periods
        partidas_data.append({
            'titulo': False, 'p': p, 'parcial': parcial,
            'distrib': distrib, 'distrib_met': distrib_met, 'idx': i,
        })

    # Totales globales por período (para los pies, mismos en todos los chunks)
    totales_periodo = [0.0] * n_periods
    for rp in partidas_data:
        if rp['titulo']:
            continue
        for k, v in enumerate(rp['distrib']):
            totales_periodo[k] += v
    total_total = sum(totales_periodo)
    # CD total de partidas no-título (para calcular "% Total" por partida)
    cd_total = sum((rp['parcial'] or 0)
                    for rp in partidas_data if not rp['titulo'])
    acumulado = []
    s = 0.0
    for v in totales_periodo:
        s += v
        acumulado.append(s)
    pct_per_all = [(v / total_total * 100.0 if total_total else 0.0)
                    for v in totales_periodo]
    pct_acum_all = [(v / total_total * 100.0 if total_total else 0.0)
                     for v in acumulado]

    # Ítem + Descripción: ancho fijo del código (ver `_item_desc` más abajo).
    def _fuente_kind(kind: str) -> tuple:
        return {'n1': (9.5, True, True), 'tit': (9.0, True, False)}.get(kind, (8.5, False, False))

    def _kind_de(rp) -> str:
        if rp.get('sub'):
            return 'n1'
        if rp.get('titulo'):
            return 'n1' if (rp.get('nivel') or 1) <= 1 else 'tit'
        return 'part'

    _W_ITEM = _w_item_fijo([(rp['p'].get('item') or '',) + _fuente_kind(_kind_de(rp))
                            for rp in partidas_data])

    # ── n_show: períodos por hoja ─────────────────────────────────────────
    #   -1 → todo en una sola hoja (n_show = n_periods)
    #    0 → auto: los que caben en el ancho del cuerpo, con las columnas
    #        medidas con las cifras reales (`_anchos_cronograma_valorizado`)
    #   N>0 → N períodos por hoja exactos
    if periodos_por_pagina == -1:
        n_show = n_periods
    elif periodos_por_pagina and periodos_por_pagina > 0:
        n_show = min(int(periodos_por_pagina), n_periods)
    else:
        # Los que CABEN: columnas medidas con las cifras reales.
        fijo, por_periodo = _anchos_cronograma_valorizado(
            partidas_data, totales_periodo, acumulado, pct_per_all, pct_acum_all,
            dec, _W_ITEM)
        n_caben = max(1, int((_ancho_cuerpo_px(pid, paper, orient) - fijo) // por_periodo))
        # Y no más que la cuenta de siempre (pt fijos por columna): con más
        # períodos la descripción se angosta, cada partida ocupa más
        # renglones y el reporte crece en hojas verticales. Con montos
        # normales manda esta; con montos grandes, `n_caben` (antes se
        # forzaban 3 y las cifras salían a 5 pt en A4 vertical).
        w_in, h_in = _PdfRenderer.PAPER_SIZES_IN.get(paper, (8.27, 11.69))
        if orient == 'landscape':
            w_in, h_in = h_in, w_in
        n_cuenta = max(3, int((w_in * 72 - 2 * 0.6 * 72 - 341) / 84))
        n_show = min(n_caben, n_cuenta, n_periods)

    # ── Generar HTML por chunks ───────────────────────────────────────────
    chunks = []
    k0 = 0
    while k0 < n_periods:
        chunks.append((k0, min(k0 + n_show, n_periods)))
        k0 += n_show

    # H2 canónico (estilado por `_base_css()` — izquierda + borde inferior
    # color de marca + margin-top 14pt) — consistente con el resto de
    # reportes. Sin inline style para que herede del CSS base.
    parts = [
        f'<h2>Cronograma Valorizado — por {label}</h2>'
    ]
    parts.append(
        f'<p style="color:{SLATE_500};font-size:9pt;margin:0 0 12pt 0">'
        f'Plazo: <b>{plazo} días</b> &nbsp;·&nbsp; '
        f'Períodos: <b>{n_periods} {label_plural}</b> &nbsp;·&nbsp; '
        f'Páginas horizontales: <b>{len(chunks)}</b>'
        f'</p>'
    )

    # Sin líneas horizontales en filas de datos — espejo del look "sin
    # bordes" del Presupuesto (que Marco validó). El PDF queda limpio:
    # solo border-bottom acentuado en el header de columnas y border-top
    # slate-700 en la fila TOTAL del pie. La diferenciación visual se
    # logra con bg zebra muy sutil y peso/color de la tipografía.
    BORDER_TD = ''

    # Fecha de inicio del proyecto (para mostrar rangos en headers)
    from datetime import datetime as _dt, timedelta as _td_obj
    f_ini_proy = None
    fi_str = (proy.get('fecha_inicio') or '').strip() or (proy.get('costo_al') or '').strip()
    if fi_str:
        try:
            f_ini_proy = _dt.strptime(fi_str, '%Y-%m-%d')
        except Exception:
            f_ini_proy = None
    MESES_ABBR = ["Ene", "Feb", "Mar", "Abr", "May", "Jun",
                   "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]

    def _periodo_label_html(k: int) -> str:
        """Devuelve el HTML interno del header para el período k (0-based)."""
        base = f"{label[0]}{k+1}"
        if not show_fechas or f_ini_proy is None:
            if corte_fin_de_mes(proy, period_days):
                return (f"{base}<br/><span style='font-weight:400;font-size:7pt'>"
                        f"{nombre_mes_corte(proy, ventanas[k])}</span>")
            return base
        start_day, end_day = ventanas[k]
        d_ini = f_ini_proy + _td_obj(days=start_day - 1)
        d_fin = f_ini_proy + _td_obj(days=end_day - 1)
        if d_ini.month == d_fin.month and d_ini.year == d_fin.year:
            rng = f"{d_ini.day:02d}-{d_fin.day:02d} {MESES_ABBR[d_ini.month - 1]}"
        elif d_ini.year == d_fin.year:
            rng = (f"{d_ini.day:02d} {MESES_ABBR[d_ini.month - 1]} - "
                    f"{d_fin.day:02d} {MESES_ABBR[d_fin.month - 1]}")
        else:
            rng = (f"{d_ini.day:02d}/{d_ini.month:02d}/{str(d_ini.year)[-2:]} - "
                    f"{d_fin.day:02d}/{d_fin.month:02d}/{str(d_fin.year)[-2:]}")
        return f"{base}<br/><span style='font-weight:400;font-size:7pt'>{rng}</span>"

    # Modo "una sola hoja" → comprimir columnas (sin width fijo) para que
    # QTextDocument distribuya proporcionalmente y todo entre en una página.
    one_page_mode = (periodos_por_pagina == -1)
    sub_w_css = "" if one_page_mode else "width:42pt;"

    # ── Divisorias VERTICALES como COLUMNAS-ESPACADOR con fondo de color ──
    # QTextDocument NO dibuja bordes verticales por celda de forma fiable
    # (salen entrecortados y de grosor irregular fila a fila). En cambio SÍ
    # rellena fondos de celda de forma consistente (como la zebra) y respeta
    # el ANCHO solo como atributo HTML `width=N` (no en CSS). Por eso una
    # columna delgada con `background` = divisoria perfectamente continua.
    # Media (3px, slate-400) tras el bloque izq. y antes de Total; fina (1px,
    # slate-300) entre meses. NO se dibujan horizontales (la zebra separa).
    SEP_MED    = '<td width="2" style="background:#94A3B8;padding:0;font-size:1px"></td>'
    SEP_THIN   = '<td width="1" style="background:#CBD5E1;padding:0;font-size:1px"></td>'
    SEP_MED_H  = '<th rowspan="2" width="2" style="background:#94A3B8;padding:0;font-size:1px"></th>'
    SEP_THIN_H = '<th rowspan="2" width="1" style="background:#CBD5E1;padding:0;font-size:1px"></th>'

    # Colores de fuente por nivel = espejo del programa (NIVEL_ESTILO en
    # proyecto_view.py), igual que el reporte de Presupuesto: N1 rojo, N2
    # arándano, N3 morado, N4 rosa, N5 marrón.
    _NIVEL_COL = colores_titulos()

    # Tab de la columna Descripción (igual que Presupuesto): sangría colgante
    # por profundidad real del ítem (`item.count('.')-min_dots`, NO `nivel`).
    # QTextDocument ignora padding/margin de celda → tabla-espaciador anidada.
    _dots = [(rp['p'].get('item') or '').count('.') for rp in partidas_data]
    _min_dots = min(_dots) if _dots else 0

    # ── Ítem + Descripción en UNA celda ──────────────────────────────────
    # Una columna Ítem de tabla mide lo que mide el código más largo y en las
    # filas de códigos cortos sobra un hueco (captura de Marco, 9 sep 2026).
    # En vez de dos columnas, cada fila lleva una tabla anidada [código |
    # descripción]: el código ocupa un ancho fijo `_W_ITEM` (el de los
    # códigos de hasta cinco tramos, medido con la fuente de su fila) y solo
    # en una fila con código más largo esa celda se ensancha y empuja SU
    # descripción — el mismo desborde del árbol del programa. Los anchos van
    # en px del documento (1 pt = 4/3 px) como atributo HTML, que es lo que
    # QTextDocument respeta como fijo.
    def _item_desc(item: str, desc_html: str, depth: int, kind: str) -> str:
        pt, bold, upper = _fuente_kind(kind)
        return _celda_item_desc(item, desc_html, depth, pt=pt, bold=bold, w_fijo=_W_ITEM,
                                ind_por_nivel=14, upper=upper, subrayar=(kind == 'n1'))

    def _ind(depth, inner_html):
        return _ind_px_html(depth * 14, inner_html)

    def _build_chunk_table(k_start: int, k_end: int, is_first_chunk: bool) -> str:
        """Genera la tabla HTML para un rango de períodos [k_start, k_end).
        Cada período tiene DOS sub-columnas: Metrado y Valorización."""
        n_cols_per = k_end - k_start
        n_sub      = 2 * n_cols_per   # sub-columnas de período (Met. + Valor.)

        # Header sin bordes verticales — solo border-bottom acentuado.
        head_css = (f'border-bottom:1.5pt solid {o};'
                    f'background:#F1F5F9;color:{SLATE_900};'
                    f'font-weight:700;font-size:8pt;padding:5pt 6pt;')
        sub_css  = (f'border-bottom:1.5pt solid {o};'
                    f'background:#F1F5F9;color:{SLATE_700};'
                    f'font-weight:700;font-size:7pt;padding:2pt 4pt;'
                    f'text-align:right;{sub_w_css}')
        # Fila 1 del header: nombre de período abarcando 2 sub-columnas, con
        # divisoria-columna tras cada mes (media el último, antes de Total).
        encabezados = ''.join(
            f'<th colspan="2" style="{head_css}text-align:center;">'
            f'{_periodo_label_html(k)}</th>'
            + (SEP_MED_H if k == k_end - 1 else SEP_THIN_H)
            for k in range(k_start, k_end)
        )
        # Fila 2 del header: sub-cabeceras Met. / Valor. por período.
        sub_encabezados = ''.join(
            f'<th style="{sub_css}">Met.</th><th style="{sub_css}">Valor.</th>'
            for _ in range(k_start, k_end)
        )

        rows = []

        def _td(content: str, *, bg: str = 'white',
                   bold: bool = False, txt_color: str = TXT_DK,
                   align: str = 'left', colspan: int = 1) -> str:
            css = (f'{BORDER_TD}padding:5pt 6pt;color:{txt_color};'
                    f'background:{bg};text-align:{align};')
            if bold:
                css += 'font-weight:700;'
            if align == 'right':
                css += _HUECO_MONTO
            cs = f' colspan="{colspan}"' if colspan != 1 else ''
            return f'<td{cs} style="{css}">{content}</td>'

        for rp in partidas_data:
            p = rp['p']
            if rp.get('sub'):
                # Cabecera de sub-presupuesto: subrayada y en oscuro (el rojo
                # queda para los títulos de partida, que van debajo).
                _s_css = (f'padding:9pt 6pt 4pt;color:{_NIVEL_COL[0]};background:white;'
                          'font-weight:700;font-size:10pt;'
                          'text-decoration:underline;')
                _celdas_s = ''.join(
                    f'<td style="{_s_css}"></td><td style="{_s_css}"></td>'
                    + (SEP_MED if k == k_end - 1 else SEP_THIN)
                    for k in range(k_start, k_end)
                )
                rows.append(
                    f'<tr><td colspan="5" style="{_s_css}">'
                    f'{_ancla_sub(rp["sub"])}{escape(rp["sub"])}</td>{SEP_MED}{_celdas_s}'
                    f'<td style="{_s_css}"></td></tr>'
                )
                continue
            if rp['titulo']:
                niv = rp['nivel']
                _depth = max(0, (p.get('item') or '').count('.') - _min_dots)
                _tcolor = _NIVEL_COL[1] if niv <= 1 else _NIVEL_COL.get(niv, _NIVEL_COL[5])
                if niv <= 1:
                    t_css = (f'padding:5pt 6pt;color:{_NIVEL_COL[1]};'
                              f'background:white;font-weight:700;'
                              f'font-size:9.5pt;text-transform:uppercase;'
                              f'letter-spacing:0.5pt;')
                    _u0, _u1 = '<u>', '</u>'
                else:
                    t_css = (f'padding:5pt 6pt;color:{_NIVEL_COL.get(niv, _NIVEL_COL[5])};'
                              f'background:white;font-weight:700;'
                              f'font-size:9pt;')
                    _u0, _u1 = '', ''
                # El monto de la columna Total va al MISMO tamaño que las demás
                # columnas (8.5pt), conservando color de nivel + negrita; sin el
                # uppercase/letter-spacing del título (no aplican a un número).
                t_total_css = (f'padding:5pt 6pt;color:{_tcolor};background:white;'
                               f'font-weight:700;font-size:8.5pt;text-align:right;')
                # Item + Descripción(colspan 5 = Desc..%Total) + sep + celdas
                # de período vacías (con sus divisorias) + Total.
                celdas_per_titulo = ''.join(
                    f'<td style="{t_css}"></td><td style="{t_css}"></td>'
                    + (SEP_MED if k == k_end - 1 else SEP_THIN)
                    for k in range(k_start, k_end)
                )
                _desc_t = escape(p.get("descripcion") or "")
                _desc_html = f'{_u0}{_desc_t}{_u1}'
                rows.append(
                    f'<tr>'
                    f'<td colspan="5" style="{t_css}">'
                    f'{_item_desc(p.get("item") or "", _desc_html, _depth, "n1" if niv <= 1 else "tit")}'
                    f'</td>'
                    f'{SEP_MED}'
                    f'{celdas_per_titulo}'
                    f'<td style="{t_total_css}"></td>'
                    f'</tr>'
                )
                continue

            row_bg = "#FBFCFD" if (rp['idx'] % 2) else "white"
            cells_p = ''.join(
                _td(fmt_doc(rp['distrib_met'][k]) if rp['distrib_met'][k] > 0 else "",
                     bg=row_bg, align='right')
                + _td(_fmt(rp['distrib'][k], dec) if rp['distrib'][k] > 0 else "",
                       bg=row_bg, align='right')
                + (SEP_MED if k == k_end - 1 else SEP_THIN)
                for k in range(k_start, k_end)
            )
            metrado_v = p.get('metrado') or 0
            pu_v      = p.get('precio_unitario') or 0
            und_v     = p.get('unidad') or p.get('und') or ''
            # Precio Total de la partida = precio unitario × metrado (= parcial).
            precio_total = rp['parcial'] or 0
            cant_txt  = fmt_doc(metrado_v) if metrado_v else ''
            pu_txt    = _fmt(pu_v, dec) if pu_v else ''
            total_fila = sum(rp['distrib'][k] for k in range(k_start, k_end))
            _depth = max(0, (p.get('item') or '').count('.') - _min_dots)
            rows.append(
                f'<tr>'
                f'{_td(_item_desc(p.get("item") or "", escape(p.get("descripcion") or ""), _depth, "part"), bg=row_bg)}'
                f'{_td(escape(str(und_v)), bg=row_bg, align="center")}'
                f'{_td(cant_txt, bg=row_bg, align="right")}'
                f'{_td(pu_txt, bg=row_bg, align="right")}'
                f'{_td(_fmt(precio_total, dec) if precio_total else "", bg=row_bg, align="right")}'
                f'{SEP_MED}'
                f'{cells_p}'
                f'{_td(_fmt(total_fila, dec), bg=row_bg, align="right")}'
                f'</tr>'
            )

        def _row_resumen(lbl, vals, total_val, bg, pct=False, top_thick=False):
            # En las filas resumen la sub-columna Metrado va vacía (sumar
            # metrados de distintas unidades no tiene sentido); solo la
            # sub-columna Valorización lleva el monto/porcentaje.
            tcss = (f'border-top:2pt solid {SLATE_900};'
                     if top_thick
                     else f'border-top:0.4pt solid {SLATE_300};')
            css_lbl = (f'{tcss}padding:5pt 8pt;background:{bg};color:{LBL_GREY};'
                        f'font-weight:700;text-align:right;')
            css_val = (f'{tcss}padding:5pt 6pt;background:{bg};color:{TXT_DK};'
                        f'font-weight:700;text-align:right;{_HUECO_MONTO}')
            css_met = (f'{tcss}padding:5pt 6pt;background:{bg};')
            # Divisorias-columna que conservan el borde-top de la fila para no
            # interrumpir la línea (sobre todo el 2pt slate del TOTAL).
            sep_med  = (f'<td width="2" style="{tcss}background:#94A3B8;'
                        f'padding:0;font-size:1px"></td>')
            sep_thin = (f'<td width="1" style="{tcss}background:#CBD5E1;'
                        f'padding:0;font-size:1px"></td>')

            def _sp(k):
                return sep_med if k == k_end - 1 else sep_thin
            if pct:
                cells = ''.join(
                    f'<td style="{css_met}"></td>'
                    f'<td style="{css_val}">{fmt_pct(vals[k])}</td>'
                    f'{_sp(k)}'
                    for k in range(k_start, k_end)
                )
                tot_txt = fmt_pct(total_val)
            else:
                cells = ''.join(
                    f'<td style="{css_met}"></td>'
                    f'<td style="{css_val}">'
                    f'{_fmt(vals[k], dec) if vals[k] > 0 else "—"}</td>'
                    f'{_sp(k)}'
                    for k in range(k_start, k_end)
                )
                tot_txt = _fmt(total_val, dec)
            return (
                f'<tr>'
                f'<td colspan="5" style="{css_lbl}">{lbl}</td>'
                f'{sep_med}'
                f'{cells}'
                f'<td style="{css_val}">{tot_txt}</td>'
                f'</tr>'
            )

        rows.append(_row_resumen("TOTAL", totales_periodo, total_total,
                                    BG_MONTO, top_thick=True))
        rows.append(_row_resumen("% PERÍODO", pct_per_all,
                                    100.0 if total_total else 0.0,
                                    BG_PCT, pct=True))
        rows.append(_row_resumen("ACUMULADO", acumulado, total_total, BG_MONTO))
        rows.append(_row_resumen("% ACUMULADO", pct_acum_all,
                                    100.0 if total_total else 0.0,
                                    BG_PCT, pct=True))

        return (
            f'<table cellspacing="0" cellpadding="0" width="100%" '
            f'style="border-collapse:collapse;width:100%;font-size:8.5pt;">'
            f'<thead>'
            f'<tr>'
            # Ítem + Descripción: una sola columna con la cabecera anidada al
            # mismo ancho fijo que las filas (ver `_item_desc`).
            f'<th rowspan="2" style="{head_css}text-align:left">{_cabecera_item_desc(_W_ITEM)}</th>'
            f'<th rowspan="2" style="{head_css}width:30pt;text-align:center">Und</th>'
            f'<th rowspan="2" style="{head_css}width:52pt;text-align:right">Cantidad</th>'
            f'<th rowspan="2" style="{head_css}width:58pt;text-align:right">Precio</th>'
            f'<th rowspan="2" style="{head_css}width:62pt;text-align:right">Total</th>'
            f'{SEP_MED_H}'
            f'{encabezados}'
            f'<th rowspan="2" style="{head_css}width:70pt;text-align:right">Total</th>'
            f'</tr>'
            f'<tr>{sub_encabezados}</tr>'
            f'</thead>'
            f'<tbody>{"".join(rows)}</tbody></table>'
        )

    for ci, (k0, k1) in enumerate(chunks):
        if ci > 0:
            parts.append('<div style="page-break-before:always"></div>')
            parts.append(
                f'<h3 style="color:{TXT_DK};margin:0 0 6pt 0;font-weight:700">'
                f'Cronograma Valorizado — {label_plural.capitalize()} {k0 + 1} a {k1}'
                f' (página {ci + 1} de {len(chunks)})</h3>'
            )
        parts.append(_build_chunk_table(k0, k1, ci == 0))

    return "\n".join(parts)


@con_moneda_del_proyecto
def _html_cronograma_curva_s(pid: int, proy: dict, items: list, *,
                              escala: str = 'semana') -> str:
    """Curva S — avance acumulado en % a lo largo del tiempo."""
    from core.cronograma import distribuir_ventanas, ventanas_periodos
    sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
    dec = get_decimales_ppto()
    plazo = int(proy.get('plazo') or 30)
    cron = _cargar_cronograma_data(pid)

    period_days = 7 if escala == 'semana' else 30
    label = 'Semana' if escala == 'semana' else 'Mes'
    # Fechas del CPM, como la pantalla: con el `inicio_dia` guardado se
    # ignoraban las predecesoras, y con ventanas hasta el plazo lo programado
    # después se perdía (la curva no llegaba al 100 %).
    tasks_cpm = _cpm_reporte(pid, proy, cron, plazo)
    max_ef = max((t['EF'] for t in tasks_cpm.values() if t.get('EF', 0) > 0),
                 default=plazo)
    ventanas = ventanas_periodos(proy, max(max_ef, plazo), period_days)
    n_periods = len(ventanas)

    totales_periodo = [0.0] * n_periods
    cd_total = 0.0
    for entry in items:
        p = entry['partida']
        if p.get('es_titulo'):
            continue
        parcial = entry['total'] or 0
        cd_total += parcial
        c = cron.get(p['id'], {})
        dur = c.get('duracion') or 0
        ini = tasks_cpm.get(p['id'], {}).get('ES') or c.get('inicio_dia') or 1
        segs = c.get('segmentos') or ''
        if dur > 0 and parcial > 0:
            distrib = distribuir_ventanas(segs, ini, dur, parcial, ventanas)
            for k, v in enumerate(distrib):
                totales_periodo[k] += v

    acum = 0.0
    acum_pct = []
    serie = []
    for v in totales_periodo:
        acum += v
        pct = (acum / cd_total * 100) if cd_total else 0
        acum_pct.append(pct)
        serie.append(v)

    # Gráfico
    chart = _png_curva_s_b64(serie, acum_pct, etiqueta_x=label,
                              width=560, height=280)

    # Tabla resumen
    rows_t = []
    acum2 = 0.0
    for i, (v, pct) in enumerate(zip(serie, acum_pct)):
        acum2 += v
        cls = "alt" if (i % 2) else ""
        rows_t.append(
            f'<tr class="{cls}">'
            f'<td class="c">{label[0]}{i+1}</td>'
            f'<td class="r">{_fmt(v, dec)}</td>'
            f'<td class="r">{_fmt(acum2, dec)}</td>'
            f'<td class="r">{fmt_pct(pct, 2)}</td>'
            f'</tr>'
        )

    parts = [
        f'<h2>Curva S de Avance Físico</h2>',
        f'<p style="color:{SLATE_500};font-size:9pt;margin-top:0;margin-bottom:8pt">'
        f'Avance acumulado en porcentaje del costo directo a lo largo del tiempo. '
        f'Plazo: <b>{plazo} días</b>, distribución por <b>{label.lower()}</b>.</p>',
        f'<div align="center" style="margin:10pt 0">{chart}</div>',
        f'<h3>Detalle por {label.lower()}</h3>',
        '<table class="data" style="width:80%">'
        '<thead><tr>'
        f'<th style="width:50pt;text-align:center">{label}</th>'
        '<th style="width:120pt;text-align:right">Avance del período</th>'
        '<th style="width:120pt;text-align:right">Acumulado</th>'
        '<th style="width:80pt;text-align:right">% Avance</th>'
        '</tr></thead>'
        f'<tbody>{"".join(rows_t)}</tbody></table>',
    ]
    return "\n".join(parts)


@con_moneda_del_proyecto
def _html_cronograma_adquisiciones(pid: int, proy: dict, items: list, *,
                                    escala: str = 'semana',
                                    paper: str = 'A4',
                                    orient: str = 'portrait',
                                    periodos_por_pagina: int = 0,
                                    show_fechas: bool = False) -> str:
    """Cronograma de adquisición de insumos — espejo visual del Valorizado.
    Columnas: Tipo · Código · Descripción · Und · Precio · % Total · [períodos] · Total.
    4 filas de resumen al pie. Paginación horizontal y CPM como en UI."""
    return _html_cronograma_adquisiciones_v2(
        pid, proy, items, escala=escala, paper=paper, orient=orient,
        periodos_por_pagina=periodos_por_pagina, show_fechas=show_fechas)


@con_moneda_del_proyecto
def _html_cronograma_adquisiciones_v2(pid: int, proy: dict, items: list, *,
                                       escala: str = 'semana',
                                       paper: str = 'A4',
                                       orient: str = 'portrait',
                                       periodos_por_pagina: int = 0,
                                       show_fechas: bool = False) -> str:
    """Versión nueva del reporte de adquisiciones — sigue el mismo patrón
    visual que `_html_cronograma_valorizado` pero usando insumos como
    "filas" en lugar de partidas."""
    from core.cronograma import (distribuir_ventanas, ventanas_periodos,
                                 corte_fin_de_mes, nombre_mes_corte, cpm)
    from datetime import datetime as _dt, timedelta as _td_obj

    o, od, _os = _brand_colors()
    dec = get_decimales_ppto()
    plazo = int(proy.get('plazo') or 30)
    cron = _cargar_cronograma_data(pid)

    period_days = 7 if escala == 'semana' else 30
    label = 'Semana' if escala == 'semana' else 'Mes'
    label_plural = 'semanas' if escala == 'semana' else 'meses'

    # CPM (mismo cálculo que la UI)
    tasks_cpm = _cpm_reporte(pid, proy, cron, plazo)
    max_ef = max((t['EF'] for t in tasks_cpm.values() if t.get('EF', 0) > 0),
                  default=plazo)
    ventanas = ventanas_periodos(proy, max(max_ef, plazo), period_days)
    n_periods = len(ventanas)

    # Paleta — espejo del valorizado, alineada con `table.data`.
    GRID         = "#CBD5E1"   # idem valorizado
    GRID_HDR_BOT = SLATE_700
    BG_MONTO     = "#F1F5F9"
    BG_PCT       = "#FBFCFD"
    HDR_BG       = "white"
    TXT_DK       = SLATE_900
    LBL_GREY     = SLATE_700

    # Períodos por hoja
    if periodos_por_pagina == -1:
        n_show = n_periods
    elif periodos_por_pagina and periodos_por_pagina > 0:
        n_show = min(int(periodos_por_pagina), n_periods)
    else:
        w_in, h_in = _PdfRenderer.PAPER_SIZES_IN.get(paper, (8.27, 11.69))
        if orient == 'landscape':
            w_in, h_in = h_in, w_in
        usable_pts = w_in * 72 - 2 * 0.6 * 72
        fixed_cols_pts = 28 + 60 + 130 + 28 + 52 + 58
        per_col_pts = 84   # cada período = 2 sub-cols (Cantidad + Valorización)
        n_show = max(3, int((usable_pts - fixed_cols_pts) / per_col_pts))
        n_show = min(n_show, n_periods)

    # Cargar insumos y distribuirlos por período usando CPM ES.
    # INCLUYE items con unidad `%MO`/`%MAT` (overhead) — su parcial real lo
    # calcula `get_acu_items` (cantidad/100 × subtotal_base × metrado). Sin
    # esto, items como "HERRAMIENTAS MANUALES 2 %MO" desaparecen del
    # cronograma aunque su monto distribuido sea ≠ 0.
    # Distribución proporcional al `parcial_wysiwyg` de cada partida (=
    # contribución al CD) → garantiza que `sum(montos)` = CD exactamente.
    from core.database import (_clave_insumo, get_acu_hojas,
                               parcial_wysiwyg as _pw)
    conn = get_db()
    partidas_db = conn.execute(
        "SELECT id, metrado, precio_unitario FROM partidas_ppto "
        "WHERE proyecto_id=? AND es_titulo=0",
        (pid,)
    ).fetchall()

    solo_monto = herramientas_solo_monto()
    insumos = {}
    cache_sub: dict = {}
    for p_row in partidas_db:
        partida_id = p_row['id']
        metrado    = float(p_row['metrado'] or 0)
        pu         = float(p_row['precio_unitario'] or 0)
        items = get_acu_hojas(conn, partida_id, cache_sub)
        partida_total = _pw(metrado, pu) if (metrado and pu) else 0.0
        sum_p = sum((it.get('parcial') or 0) for it in items)
        c = cron.get(partida_id, {})
        dur  = c.get('duracion') or 0
        segs = c.get('segmentos') or ''
        t_cpm = tasks_cpm.get(partida_id, {})
        ini   = t_cpm.get('ES') or (c.get('inicio_dia') or 1)
        for it in items:
            rid = _clave_insumo(it)
            # Reparto proporcional del partida_total entre items.
            if sum_p > 0:
                ratio = (it.get('parcial') or 0) / sum_p
                monto_total = partida_total * ratio
            else:
                monto_total = 0.0
            und_i = it.get('unidad') or ''
            qty_total = (it.get('cantidad') or 0) * metrado
            if dur > 0 and monto_total > 0:
                distrib = distribuir_ventanas(segs, ini, dur, monto_total, ventanas)
            else:
                distrib = [0.0] * n_periods
            if dur > 0 and qty_total > 0 and not und_i.startswith('%'):
                distrib_qty = distribuir_ventanas(segs, ini, dur, qty_total, ventanas)
            else:
                distrib_qty = [0.0] * n_periods
            if rid not in insumos:
                insumos[rid] = {
                    'codigo':      it.get('codigo')      or '',
                    'descripcion': it.get('descripcion') or '',
                    'tipo':        it.get('tipo')        or 'MAT',
                    'unidad':      it.get('unidad')      or '',
                    'precio':      it.get('precio')      or 0,
                    'monto_total': 0.0,
                    'periodos':    [0.0] * n_periods,
                    'periodos_qty': [0.0] * n_periods,
                }
            d = insumos[rid]
            d['monto_total'] += monto_total
            precio_i = it.get('precio') or 0
            if precio_i > d['precio']:
                d['precio'] = precio_i
            for k in range(n_periods):
                d['periodos'][k] += distrib[k]
                d['periodos_qty'][k] += distrib_qty[k]
    conn.close()

    orden_tipo = {'MO': 0, 'MAT': 1, 'EQ': 2, 'SC': 3}
    insumos_sorted = sorted(
        insumos.values(),
        key=lambda d: (orden_tipo.get(d['tipo'], 9),
                       _orden_mo(d['descripcion']) if d['tipo'] == 'MO' else 0,
                       d['descripcion'])
    )

    # Totales globales
    totales_periodo = [0.0] * n_periods
    for d in insumos_sorted:
        for k, v in enumerate(d['periodos']):
            totales_periodo[k] += v
    total_total = sum(totales_periodo)
    acumulado = []
    s = 0.0
    for v in totales_periodo:
        s += v
        acumulado.append(s)
    pct_per_all = [(v / total_total * 100.0 if total_total else 0.0)
                    for v in totales_periodo]
    pct_acum_all = [(v / total_total * 100.0 if total_total else 0.0)
                     for v in acumulado]

    # Chunks
    chunks = []
    k0 = 0
    while k0 < n_periods:
        chunks.append((k0, min(k0 + n_show, n_periods)))
        k0 += n_show

    parts = [
        f'<h2>Cronograma de Adquisición de Insumos — por {label}</h2>'
    ]
    parts.append(
        f'<p style="color:{SLATE_500};font-size:9pt;margin:0 0 12pt 0">'
        f'Plazo: <b>{plazo} días</b> &nbsp;·&nbsp; '
        f'Períodos: <b>{n_periods} {label_plural}</b> &nbsp;·&nbsp; '
        f'Insumos: <b>{len(insumos_sorted)}</b> &nbsp;·&nbsp; '
        f'Páginas horizontales: <b>{len(chunks)}</b>'
        f'</p>'
    )

    # Sin bordes inline — look limpio espejo del Presupuesto/Valorizado.
    # Solo persisten: border-bottom acentuado del header de columnas
    # (eliminado tras feedback) y border-top slate-700 de la fila TOTAL.
    BORDER_TD = ''
    one_page_mode = (periodos_por_pagina == -1)
    sub_w_css = "" if one_page_mode else "width:42pt;"

    # Divisorias VERTICALES como columnas-espacador con fondo (ver explicación
    # en _html_cronograma_valorizado): QTextDocument no dibuja bordes
    # verticales fiables, pero sí rellena fondos y respeta width=N como
    # atributo HTML → columna delgada coloreada = divisoria continua.
    SEP_MED    = '<td width="2" style="background:#94A3B8;padding:0;font-size:1px"></td>'
    SEP_THIN   = '<td width="1" style="background:#CBD5E1;padding:0;font-size:1px"></td>'
    SEP_MED_H  = '<th rowspan="2" width="2" style="background:#94A3B8;padding:0;font-size:1px"></th>'
    SEP_THIN_H = '<th rowspan="2" width="1" style="background:#CBD5E1;padding:0;font-size:1px"></th>'

    f_ini_proy = None
    fi_str = (proy.get('fecha_inicio') or '').strip() or (proy.get('costo_al') or '').strip()
    if fi_str:
        try:
            f_ini_proy = _dt.strptime(fi_str, '%Y-%m-%d')
        except Exception:
            f_ini_proy = None
    MESES_ABBR = ["Ene", "Feb", "Mar", "Abr", "May", "Jun",
                   "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]

    def _periodo_label_html(k: int) -> str:
        base = f"{label[0]}{k+1}"
        if not show_fechas or f_ini_proy is None:
            if corte_fin_de_mes(proy, period_days):
                return (f"{base}<br/><span style='font-weight:400;font-size:7pt'>"
                        f"{nombre_mes_corte(proy, ventanas[k])}</span>")
            return base
        s_day, e_day = ventanas[k]
        d_i = f_ini_proy + _td_obj(days=s_day - 1)
        d_f = f_ini_proy + _td_obj(days=e_day - 1)
        if d_i.month == d_f.month and d_i.year == d_f.year:
            rng = f"{d_i.day:02d}-{d_f.day:02d} {MESES_ABBR[d_i.month - 1]}"
        elif d_i.year == d_f.year:
            rng = (f"{d_i.day:02d} {MESES_ABBR[d_i.month - 1]} - "
                    f"{d_f.day:02d} {MESES_ABBR[d_f.month - 1]}")
        else:
            rng = (f"{d_i.day:02d}/{d_i.month:02d}/{str(d_i.year)[-2:]} - "
                    f"{d_f.day:02d}/{d_f.month:02d}/{str(d_f.year)[-2:]}")
        return f"{base}<br/><span style='font-weight:400;font-size:7pt'>{rng}</span>"

    def _build_chunk_table(k_start: int, k_end: int) -> str:
        n_cols_per = k_end - k_start
        n_sub      = 2 * n_cols_per   # sub-columnas (Cantidad + Valorización)

        head_css = (f'border-bottom:1.5pt solid {o};'
                    f'background:#F1F5F9;color:{SLATE_900};'
                    f'font-weight:700;font-size:8pt;padding:5pt 6pt;')
        sub_css  = (f'border-bottom:1.5pt solid {o};'
                    f'background:#F1F5F9;color:{SLATE_700};'
                    f'font-weight:700;font-size:7pt;padding:2pt 4pt;'
                    f'text-align:right;{sub_w_css}')
        encabezados = ''.join(
            f'<th colspan="2" style="{head_css}text-align:center;">'
            f'{_periodo_label_html(k)}</th>'
            + (SEP_MED_H if k == k_end - 1 else SEP_THIN_H)
            for k in range(k_start, k_end)
        )
        sub_encabezados = ''.join(
            f'<th style="{sub_css}">Cant.</th><th style="{sub_css}">Valor.</th>'
            for _ in range(k_start, k_end)
        )

        rows = []

        def _td(content, *, bg='white', bold=False, txt_color=TXT_DK,
                  align='left', colspan=1):
            css = (f'{BORDER_TD}padding:5pt 6pt;color:{txt_color};'
                    f'background:{bg};text-align:{align};')
            if bold:
                css += 'font-weight:700;'
            if align == 'right':
                css += _HUECO_MONTO
            cs = f' colspan="{colspan}"' if colspan != 1 else ''
            return f'<td{cs} style="{css}">{content}</td>'

        TIPO_LABEL = {
            'MO':  'MANO DE OBRA',
            'MAT': 'MATERIALES',
            'EQ':  'EQUIPOS Y HERRAMIENTAS',
            'SC':  'SUB-CONTRATOS / SERVICIOS',
        }
        # 6 (izq) + n_sub períodos + 1 (Total)
        n_cols_full = n_sub + 7
        # Título de grupo = banda con tinte suave del tipo + texto del color
        # del tipo (igual que el reporte de Insumos). MO naranja/ámbar, MAT
        # verde, EQ gris-acero, SC morado.
        _TIPO_COL  = {'MO': '#F39C12', 'MAT': '#27AE60',
                      'EQ': '#607D8B', 'SC': '#7A36B1'}
        _TIPO_SOFT = {'MO': '#FEF3DD', 'MAT': '#E3F4EA',
                      'EQ': '#ECEEF1', 'SC': '#F1E7F9'}
        def _title_css(tipo):
            return (f'padding:5pt 8pt;background:{_TIPO_SOFT.get(tipo, "white")};'
                    f'color:{_TIPO_COL.get(tipo, SLATE_900)};font-weight:700;'
                    f'font-size:9.5pt;letter-spacing:0.5pt;text-align:left;'
                    f'text-transform:uppercase;')

        last_tipo = None
        for ri, d in enumerate(insumos_sorted):
            if d['tipo'] != last_tipo:
                # Banner del tipo: colspan 6 (bloque izq.) + sep + celdas de
                # período vacías (con divisorias) + Total vacío.
                tcss = _title_css(d['tipo'])
                celdas_per_tipo = ''.join(
                    f'<td style="{tcss}"></td><td style="{tcss}"></td>'
                    + (SEP_MED if k == k_end - 1 else SEP_THIN)
                    for k in range(k_start, k_end)
                )
                rows.append(
                    f'<tr>'
                    f'<td colspan="6" style="{tcss}">'
                    f'{TIPO_LABEL.get(d["tipo"], d["tipo"])}</td>'
                    f'{SEP_MED}'
                    f'{celdas_per_tipo}'
                    f'<td style="{tcss}"></td>'
                    f'</tr>'
                )
                last_tipo = d['tipo']

            row_bg = "#FBFCFD" if (ri % 2) else "white"
            dq = d.get('periodos_qty', [0.0] * n_periods)
            cells_p = ''.join(
                _td(fmt_doc(dq[k]) if dq[k] > 0 else "", bg=row_bg, align='right')
                + _td(_fmt(d['periodos'][k], dec) if d['periodos'][k] > 0 else "",
                       bg=row_bg, align='right')
                + (SEP_MED if k == k_end - 1 else SEP_THIN)
                for k in range(k_start, k_end)
            )
            total_fila = sum(d['periodos'][k] for k in range(k_start, k_end))
            # Cantidad y Precio = TOTALES del insumo en el proyecto.
            qty_proj = sum(d.get('periodos_qty', []))
            cant_txt = fmt_doc(qty_proj) if qty_proj > 0 else ""
            oculta = solo_monto and es_herramienta_pct(d['tipo'], d['unidad'])
            rows.append(
                f'<tr>'
                f'{_td(escape(d["tipo"]), bg=row_bg, align="center")}'
                f'{_td(escape(d["codigo"]), bg=row_bg)}'
                f'{_td(escape(d["descripcion"]), bg=row_bg)}'
                f'{_td("" if oculta else escape(d["unidad"]), bg=row_bg, align="center")}'
                f'{_td(cant_txt, bg=row_bg, align="right")}'
                f'{_td(_fmt(d["monto_total"], dec) if d["monto_total"] else "", bg=row_bg, align="right")}'
                f'{SEP_MED}'
                f'{cells_p}'
                f'{_td(_fmt(total_fila, dec), bg=row_bg, align="right")}'
                f'</tr>'
            )

        def _row_resumen(lbl, vals, total_val, bg, pct=False, top_thick=False):
            tcss = (f'border-top:2pt solid {SLATE_900};'
                     if top_thick
                     else f'border-top:0.4pt solid {SLATE_300};')
            css_lbl = (f'{tcss}padding:5pt 8pt;background:{bg};color:{LBL_GREY};'
                        f'font-weight:700;text-align:right;')
            css_val = (f'{tcss}padding:5pt 6pt;background:{bg};color:{TXT_DK};'
                        f'font-weight:700;text-align:right;{_HUECO_MONTO}')
            css_qty = (f'{tcss}padding:5pt 6pt;background:{bg};')
            # Divisorias-columna que conservan el borde-top de la fila.
            sep_med  = (f'<td width="2" style="{tcss}background:#94A3B8;'
                        f'padding:0;font-size:1px"></td>')
            sep_thin = (f'<td width="1" style="{tcss}background:#CBD5E1;'
                        f'padding:0;font-size:1px"></td>')

            def _sp(k):
                return sep_med if k == k_end - 1 else sep_thin
            # En las filas resumen la sub-columna Cantidad va vacía.
            if pct:
                cells = ''.join(
                    f'<td style="{css_qty}"></td>'
                    f'<td style="{css_val}">{fmt_pct(vals[k])}</td>'
                    f'{_sp(k)}'
                    for k in range(k_start, k_end)
                )
                tot_txt = fmt_pct(total_val)
            else:
                cells = ''.join(
                    f'<td style="{css_qty}"></td>'
                    f'<td style="{css_val}">'
                    f'{_fmt(vals[k], dec) if vals[k] > 0 else "—"}</td>'
                    f'{_sp(k)}'
                    for k in range(k_start, k_end)
                )
                tot_txt = _fmt(total_val, dec)
            return (
                f'<tr>'
                f'<td colspan="6" style="{css_lbl}">{lbl}</td>'
                f'{sep_med}'
                f'{cells}'
                f'<td style="{css_val}">{tot_txt}</td>'
                f'</tr>'
            )

        rows.append(_row_resumen("TOTAL", totales_periodo, total_total,
                                    BG_MONTO, top_thick=True))
        rows.append(_row_resumen("% PERÍODO", pct_per_all,
                                    100.0 if total_total else 0.0,
                                    BG_PCT, pct=True))
        rows.append(_row_resumen("ACUMULADO", acumulado, total_total, BG_MONTO))
        rows.append(_row_resumen("% ACUMULADO", pct_acum_all,
                                    100.0 if total_total else 0.0,
                                    BG_PCT, pct=True))

        return (
            f'<table cellspacing="0" cellpadding="0" width="100%" '
            f'style="border-collapse:collapse;width:100%;font-size:8.5pt;">'
            f'<thead>'
            f'<tr>'
            f'<th rowspan="2" style="{head_css}width:28pt;text-align:center">Tipo</th>'
            f'<th rowspan="2" style="{head_css}width:60pt;text-align:left">Código</th>'
            f'<th rowspan="2" style="{head_css}text-align:left">Descripción</th>'
            f'<th rowspan="2" style="{head_css}width:28pt;text-align:center">Und</th>'
            f'<th rowspan="2" style="{head_css}width:52pt;text-align:right">Cantidad</th>'
            f'<th rowspan="2" style="{head_css}width:58pt;text-align:right">Monto</th>'
            f'{SEP_MED_H}'
            f'{encabezados}'
            f'<th rowspan="2" style="{head_css}width:70pt;text-align:right">Total</th>'
            f'</tr>'
            f'<tr>{sub_encabezados}</tr>'
            f'</thead>'
            f'<tbody>{"".join(rows)}</tbody></table>'
        )

    for ci, (k0, k1) in enumerate(chunks):
        if ci > 0:
            parts.append('<div style="page-break-before:always"></div>')
            parts.append(
                f'<h3 style="color:{TXT_DK};margin:0 0 6pt 0;font-weight:700">'
                f'Adquisiciones — {label_plural.capitalize()} {k0 + 1} a {k1}'
                f' (página {ci + 1} de {len(chunks)})</h3>'
            )
        parts.append(_build_chunk_table(k0, k1))

    return "\n".join(parts)


@con_moneda_del_proyecto
def _html_cronograma_adquisiciones_legacy(pid: int, proy: dict, items: list, *,
                                          escala: str = 'semana') -> str:
    """Versión anterior (preservada por si rompe algo). NO usar — espejada
    al nuevo formato mediante _html_cronograma_adquisiciones."""
    o, od, _os = _brand_colors()
    from core.cronograma import distribuir_periodos
    sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
    dec = get_decimales_ppto()
    plazo = int(proy.get('plazo') or 30)
    cron = _cargar_cronograma_data(pid)

    period_days = 7 if escala == 'semana' else 30
    label = 'Semana' if escala == 'semana' else 'Mes'
    n_periods = max(1, (plazo + period_days - 1) // period_days)

    # Por cada partida hoja, distribuir cada insumo según el cronograma
    conn = get_db()
    rows_ins = conn.execute(
        """SELECT ai.partida_id, r.id as recurso_id, r.codigo, r.descripcion,
                  r.tipo, r.unidad, COALESCE(ai.precio, r.precio, 0) as precio,
                  ai.cantidad as cant_unit, p.metrado
           FROM acu_hojas ai
           JOIN recursos r ON r.id = ai.recurso_id
           JOIN partidas_ppto p ON p.id = ai.partida_id
           WHERE p.proyecto_id = ? AND SUBSTR(r.unidad, 1, 1) != '%'
           ORDER BY r.tipo,
                    CASE WHEN r.tipo='MO' THEN mo_rank(r.descripcion) ELSE 0 END,
                    r.descripcion""",
        (pid,)
    ).fetchall()
    conn.close()

    # Acumular: por (recurso_id, periodo) → cantidad y monto
    n_show = min(n_periods, 10)
    insumos_data = {}   # rid → {codigo, descripcion, tipo, unidad, precio, cantidad_total, monto_total, periodos}
    totales_periodo_monto = [0.0] * n_periods
    totales_periodo_cant  = {}   # tipo → [cant_periodo]

    for r in rows_ins:
        r = dict(r)
        rid = r['recurso_id']
        cant_total = (r['cant_unit'] or 0) * (r['metrado'] or 0)
        monto_total = cant_total * (r['precio'] or 0)
        c = cron.get(r['partida_id'], {})
        dur = c.get('duracion') or 0
        ini = c.get('inicio_dia') or 1
        segs = c.get('segmentos') or ''
        if dur > 0 and cant_total > 0:
            distrib_cant  = distribuir_periodos(segs, ini, dur, cant_total,  n_periods, period_days)
            distrib_monto = distribuir_periodos(segs, ini, dur, monto_total, n_periods, period_days)
        else:
            distrib_cant  = [0.0] * n_periods
            distrib_monto = [0.0] * n_periods

        if rid not in insumos_data:
            insumos_data[rid] = {
                'codigo': r['codigo'], 'descripcion': r['descripcion'],
                'tipo': r['tipo'], 'unidad': r['unidad'], 'precio': r['precio'],
                'cantidad_total': 0.0, 'monto_total': 0.0,
                'periodos_cant':  [0.0] * n_periods,
                'periodos_monto': [0.0] * n_periods,
            }
        d = insumos_data[rid]
        d['cantidad_total'] += cant_total
        d['monto_total']    += monto_total
        for k in range(n_periods):
            d['periodos_cant'][k]  += distrib_cant[k]
            d['periodos_monto'][k] += distrib_monto[k]
            totales_periodo_monto[k] += distrib_monto[k]

    # Render: agrupar por tipo
    parts = [f'<h2>Cronograma de Adquisiciones — por {label}</h2>']
    parts.append(
        f'<p style="color:{SLATE_500};font-size:9pt;margin-top:0;margin-bottom:8pt">'
        f'Distribución de insumos a lo largo del plazo de obra. '
        f'Plazo: <b>{plazo} días</b> &nbsp;·&nbsp; Períodos: <b>{n_periods} {label.lower()}s</b>'
        f'</p>'
    )

    encabezados = ''.join(
        f'<th style="text-align:right;width:48pt">{label[0]}{i+1}</th>'
        for i in range(n_show)
    )

    for tipo, label_tipo in [('MO', 'Mano de Obra'),
                              ('MAT', 'Materiales'),
                              ('EQ',  'Equipos y Herramientas'),
                              ('SC',  'Sub-contratos / Servicios')]:
        recursos_t = [d for d in insumos_data.values() if d['tipo'] == tipo]
        if not recursos_t:
            continue
        recursos_t.sort(key=lambda d: d['monto_total'], reverse=True)
        parts.append(f'<h3>{escape(label_tipo)}</h3>')

        rows = []
        for j, d in enumerate(recursos_t):
            cls = "alt" if (j % 2) else ""
            cells = ''.join(
                f'<td class="r">{_fmt(d["periodos_cant"][k], 2) if d["periodos_cant"][k] > 0 else ""}</td>'
                for k in range(n_show)
            )
            rows.append(
                f'<tr class="{cls}">'
                f'<td>{escape(d["codigo"] or "")}</td>'
                f'<td>{escape(d["descripcion"] or "")}</td>'
                f'<td class="c">{escape(d["unidad"] or "")}</td>'
                f'<td class="r">{_fmt(d["cantidad_total"], 2)}</td>'
                f'{cells}'
                f'</tr>'
            )
        parts.append(
            '<table class="data" width="100%">'
            '<thead><tr>'
            '<th style="width:55pt">Código</th>'
            '<th>Descripción</th>'
            '<th style="width:30pt;text-align:center">Und</th>'
            '<th style="width:60pt;text-align:right">Cant. total</th>'
            f'{encabezados}'
            '</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>'
        )

    # Resumen monto por período
    if any(totales_periodo_monto):
        cells_t = ''.join(
            f'<td class="r">{_fmt(totales_periodo_monto[k], 0)}</td>'
            for k in range(n_show)
        )
        acum = 0.0
        cells_a = []
        for k in range(n_show):
            acum += totales_periodo_monto[k]
            cells_a.append(f'<td class="r">{_fmt(acum, 0)}</td>')
        parts.append(
            '<h3>Monto total a adquirir por período</h3>'
            '<table class="data" width="100%">'
            '<thead><tr>'
            f'<th style="width:140pt">Concepto ({sym})</th>'
            f'{encabezados}'
            '</tr></thead>'
            '<tbody>'
            f'<tr style="background:white;color:{od};font-weight:700;'
        f' border-top:1.5pt solid {o};border-bottom:1.5pt solid {o}">'
            f'<td>Adquisición del período</td>{cells_t}</tr>'
            f'<tr style="background:white;color:{od};font-weight:600;'
        f' border-bottom:0.6pt solid {od}">'
            f'<td>Acumulado</td>{"".join(cells_a)}</tr>'
            '</tbody></table>'
        )

    if n_periods > n_show:
        parts.append(
            f'<p style="color:{SLATE_500};font-size:8.5pt;font-style:italic;margin-top:6pt">'
            f'Mostrando los primeros {n_show} {label.lower()}s.</p>'
        )

    return "\n".join(parts)


@con_moneda_del_proyecto
def _html_cronograma(pid: int, proy: dict, items: list) -> str:
    """Cronograma de obra — tabla con duración/inicio/fin/predecesoras + Gantt simple."""
    o, od, _os = _brand_colors()
    conn = get_db()
    plazo = int(proy.get('plazo') or 30)

    # Cargar datos del cronograma (solo este proyecto)
    rows_cron = conn.execute(
        "SELECT c.partida_id, c.duracion, c.inicio_dia, c.predecesoras, "
        "       c.es_hito, c.segmentos "
        "FROM cronograma_partidas c "
        "JOIN partidas p ON p.id = c.partida_id "
        "WHERE p.proyecto_id = ?",
        (pid,)
    ).fetchall()
    conn.close()
    cron = {r['partida_id']: dict(r) for r in rows_cron}
    # Inicio y fin del CPM (predecesoras, domingos y feriados), los mismos de
    # la pantalla; el `inicio_dia` guardado es solo la restricción «no antes».
    tasks_cpm = _cpm_reporte(pid, proy, cron, plazo)

    def _ini_fin(pid_p, c):
        t = tasks_cpm.get(pid_p) or {}
        if (t.get('EF') or 0) > 0:
            return t['ES'], t['EF']
        ini = c.get('inicio_dia') or 1
        dur = c.get('duracion') or 0
        return ini, (ini + dur - 1 if dur else ini)

    parts = ['<h2>Cronograma de Obra</h2>']

    # Resumen del plazo
    parts.append(
        f'<table border="0" cellpadding="0" cellspacing="6" width="100%" style="margin-bottom:8pt">'
        f'<tr>'
        f'<td bgcolor="white" width="33%" valign="top"'
        f' style="border:0.6pt solid {SLATE_300};border-top:2.5pt solid {o};padding:8pt">'
        f'<p style="color:{SLATE_500};font-size:8pt;margin:0 0 4pt 0;letter-spacing:1pt">PLAZO TOTAL</p>'
        f'<p style="color:{SLATE_900};font-size:14pt;font-weight:700;margin:0">{plazo} días</p>'
        f'</td>'
        f'<td bgcolor="white" width="33%" valign="top"'
        f' style="border:0.6pt solid {SLATE_300};border-top:2.5pt solid {o};padding:8pt">'
        f'<p style="color:{SLATE_500};font-size:8pt;margin:0 0 4pt 0;letter-spacing:1pt">PARTIDAS PROGRAMADAS</p>'
        f'<p style="color:{SLATE_900};font-size:14pt;font-weight:700;margin:0">{len(cron)}</p>'
        f'</td>'
        f'<td bgcolor="white" width="33%" valign="top"'
        f' style="border:0.6pt solid {SLATE_300};border-top:2.5pt solid {o};padding:8pt">'
        f'<p style="color:{SLATE_500};font-size:8pt;margin:0 0 4pt 0;letter-spacing:1pt">MODALIDAD</p>'
        f'<p style="color:{SLATE_900};font-size:14pt;font-weight:700;margin:0">'
        f'{escape(proy.get("modalidad") or "Contrata")}</p>'
        f'</td>'
        f'</tr></table>'
    )

    # Tabla de cronograma con barra Gantt embebida
    if not items:
        parts.append('<p style="color:#888;font-style:italic">Sin partidas programadas.</p>')
        return "\n".join(parts)

    # Calcular max_dia para escalar barras
    max_dia = plazo
    for entry in items:
        p = entry['partida']
        c = cron.get(p['id'])
        if c and not p.get('es_titulo'):
            fin = _ini_fin(p['id'], c)[1]
            if fin > max_dia:
                max_dia = fin
    max_dia = max(max_dia, 1)

    # Cabecera de la tabla
    rows = []
    for i, entry in enumerate(items):
        p = entry['partida']
        c = cron.get(p['id'], {})
        dur = c.get('duracion') or 0
        ini, fin = _ini_fin(p['id'], c)
        pred = c.get('predecesoras') or ''
        es_hito = c.get('es_hito') or 0
        es_titulo = bool(p.get('es_titulo'))

        # Estilo de fila por jerarquía
        if es_titulo and (p.get('nivel') == 1):
            cls = "titulo1"
        elif es_titulo:
            cls = "titulo2"
        else:
            cls = "alt" if (i % 2) else ""

        # Barra Gantt: tabla de 100 columnas conceptuales con offset/width
        if (dur > 0 or es_hito == 1) and not es_titulo:
            # Hito puro (es_hito==1, dur=0) → barrita morada de 1% en ini
            if es_hito == 1:
                offset_pct = max(0, (ini - 1) / max_dia * 100)
                width_pct = max(0.8, 100 / max_dia)   # ~1 día visual
            else:
                offset_pct = max(0, (ini - 1) / max_dia * 100)
                width_pct  = max(1, (fin - ini + 1) / max_dia * 100)
            # Truncar para que no exceda
            if offset_pct + width_pct > 100:
                width_pct = 100 - offset_pct

            # Construir las celdas según el tipo:
            #  • es_hito==1 → barra morada puramente (hito)
            #  • es_hito==2 → naranja con marcador azul al INICIO
            #  • es_hito==3 → naranja con marcador verde al FIN
            #  • normal     → naranja
            cells = []
            if offset_pct > 0:
                cells.append(
                    f'<td bgcolor="{SLATE_100}" width="{offset_pct:.1f}%">&nbsp;</td>'
                )
            if es_hito == 1:
                cells.append(
                    f'<td bgcolor="#7A36B1" width="{width_pct:.1f}%">&nbsp;</td>'
                )
            elif es_hito in (2, 3):
                # Marker pct: máximo 40% del ancho de la barra, mínimo 0.5%
                # del total — así se ve incluso en tareas cortas en proyectos
                # largos. Si la barra es muy chica, se hace toda del color
                # marcador para que sea visible.
                marker_pct = max(0.5, min(width_pct * 0.4, width_pct - 0.3))
                if marker_pct >= width_pct - 0.1:
                    rest_pct = 0
                    marker_pct = width_pct
                else:
                    rest_pct = width_pct - marker_pct
                marker_color = "#3689E6" if es_hito == 2 else "#3A9104"
                if es_hito == 2:
                    cells.append(
                        f'<td bgcolor="{marker_color}" width="{marker_pct:.2f}%">&nbsp;</td>'
                    )
                    if rest_pct > 0:
                        cells.append(
                            f'<td bgcolor="{o}" width="{rest_pct:.2f}%">&nbsp;</td>'
                        )
                else:
                    if rest_pct > 0:
                        cells.append(
                            f'<td bgcolor="{o}" width="{rest_pct:.2f}%">&nbsp;</td>'
                        )
                    cells.append(
                        f'<td bgcolor="{marker_color}" width="{marker_pct:.2f}%">&nbsp;</td>'
                    )
            else:
                cells.append(
                    f'<td bgcolor="{o}" width="{width_pct:.1f}%">&nbsp;</td>'
                )
            if (offset_pct + width_pct) < 100:
                cells.append(f'<td bgcolor="{SLATE_100}">&nbsp;</td>')

            bar_html = (
                f'<table border="0" cellpadding="0" cellspacing="0" width="100%"'
                f' bgcolor="{SLATE_100}" height="12">'
                f'<tr>{"".join(cells)}</tr></table>'
            )
            dur_text = f"{dur} d" if dur > 0 else '0 d'
            ini_text = str(ini)
            fin_text = str(fin)
        elif es_titulo:
            bar_html = ''
            dur_text = ''
            ini_text = ''
            fin_text = ''
        else:
            bar_html = (
                f'<table border="0" cellpadding="0" cellspacing="0" width="100%"'
                f' bgcolor="{SLATE_100}" height="12"><tr><td>&nbsp;</td></tr></table>'
            )
            dur_text = '—'
            ini_text = '—'
            fin_text = '—'

        rows.append(
            f'<tr class="{cls}">'
            f'<td>{escape(p.get("item") or "")}</td>'
            f'<td>{escape(p.get("descripcion") or "")}</td>'
            f'<td class="r">{dur_text}</td>'
            f'<td class="r">{ini_text}</td>'
            f'<td class="r">{fin_text}</td>'
            f'<td class="c">{escape(pred)}</td>'
            f'<td>{bar_html}</td>'
            f'</tr>'
        )

    parts.append(
        '<table class="data" width="100%">'
        '<thead><tr>'
        '<th style="width:50pt">Ítem</th>'
        '<th>Descripción</th>'
        '<th style="width:42pt;text-align:right">Dur.&nbsp;(d)</th>'
        '<th style="width:42pt;text-align:right">Inicio</th>'
        '<th style="width:36pt;text-align:right">Fin</th>'
        '<th style="width:55pt;text-align:center">Pred.</th>'
        '<th style="width:210pt">Diagrama Gantt</th>'
        '</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>'
    )

    parts.append(
        f'<p style="font-size:8.5pt;color:{SLATE_500};font-style:italic;margin-top:6pt">'
        f'Escala: barras proporcionales a {max_dia} días. '
        f'<font color="{o}"><b>■</b></font> Tarea regular &nbsp;'
        f'<font color="#7A36B1"><b>■</b></font> Hito &nbsp;'
        f'<font color="#3689E6"><b>■</b></font> Inicio de fase &nbsp;'
        f'<font color="#3A9104"><b>■</b></font> Fin de fase'
        f'</p>'
    )

    return "\n".join(parts)


@con_moneda_del_proyecto
def _html_insumos(pid: int, proy: dict, por_sub: bool = False,
                  solo_ids=None) -> str:
    """Relación de insumos del proyecto.

    ``por_sub=True`` y proyecto con varios sub-presupuestos → una sección
    completa por sub (con su propio resumen por tipo), en vez de una única
    consolidada. Se elige en el Centro de Reportes; el default (False)
    mantiene el reporte histórico.
    """
    if por_sub:
        _subs = subpresupuestos_de(pid)
        if _subs:
            _conn = get_db()
            try:
                _bloques = []
                for _s in _subs:
                    _ids = [r['id'] for r in _conn.execute(
                        "SELECT id FROM partidas_ppto WHERE proyecto_id=? "
                        "AND es_titulo=0 AND sub_presupuesto_id IS ?",
                        (pid, _s['id'])
                    ).fetchall()]
                    _ins = get_insumos_para_partidas(_conn, _ids) if _ids else []
                    _bloques.append((_s['nombre'], _ins))
            finally:
                _conn.close()
            _o2, _od2, _os2 = _brand_colors()
            _out = ['<h2>Relación de Insumos por Sub-presupuesto</h2>']
            for _i, (_nom, _ins) in enumerate(_bloques):
                if _i:
                    _out.append('<p style="margin-top:30pt">&nbsp;</p>')
                _out.append(
                    f'<p style="margin:0 0 10pt 0;font-size:11pt;font-weight:700;'
                    f' color:{colores_titulos()[0]};text-decoration:underline">'
                    f'{_ancla_sub(_nom)}{escape(_nom)}</p>'
                )
                _out.append(_html_insumos_bloque(pid, proy, _ins))
            return "\n".join(_out)

    conn = get_db()
    if solo_ids is not None:        # un solo sub-presupuesto (#77)
        insumos = get_insumos_para_partidas(conn, solo_ids) if solo_ids else []
    else:
        insumos = get_insumos_proyecto(conn, pid)
    conn.close()
    return ('<h2>Relación de Insumos</h2>\n'
            + _html_insumos_bloque(pid, proy, insumos))


@con_moneda_del_proyecto
def _html_insumos_bloque(pid: int, proy: dict, insumos: list) -> str:
    """Cuerpo del reporte de insumos para un conjunto ya resuelto de
    recursos (todo el proyecto o los de un sub-presupuesto)."""
    o, od, _os = _brand_colors()
    sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
    dec = get_decimales_ppto()

    from core import temas
    cols = temas.columnas(get_formato(), 'insumos')
    _campos = [c['campo'] for c in cols]
    n_col = len(cols)
    _antes = _campos.index('parcial') if 'parcial' in _campos else n_col
    _despues = max(0, n_col - _antes - 1)
    parts = []

    if not insumos:
        parts.append('<p style="color:#888;font-style:italic">Sin insumos.</p>')
        return "\n".join(parts)

    # Agrupar por tipo
    por_tipo = {'MO': [], 'MAT': [], 'EQ': [], 'SC': []}
    for r in insumos:
        t = r.get('tipo') if r.get('tipo') in por_tipo else 'MAT'
        por_tipo[t].append(r)

    # Subtotales
    subtotal_tipo = {}
    for t, lst in por_tipo.items():
        subtotal_tipo[t] = sum((x.get('parcial_total') or 0) for x in lst)
    total_general = sum(subtotal_tipo.values())
    solo_monto = herramientas_solo_monto()

    # ── Detalle: UNA tabla única con barras suaves por tipo
    #    (mismas columnas alineadas entre MO/MAT/EQ/SC + diferenciación sutil
    #    como el header de las cards de ACU/Metrados)
    TIPO_COLOR = {'MO': MO_COLOR, 'MAT': MAT_COLOR, 'EQ': EQ_COLOR, 'SC': SC_COLOR}
    TIPO_SOFT  = {'MO': '#FEF3DD',   # ámbar suave
                  'MAT': '#E3F4EA',  # verde suave
                  'EQ': '#ECEEF1',   # slate suave
                  'SC': '#F1E7F9'}   # morado suave
    all_rows = []
    primer_tipo = True
    for t, label in [('MO', 'Mano de Obra'), ('MAT', 'Materiales'),
                     ('EQ', 'Equipos y Herramientas'),
                     ('SC', 'Sub-contratos / Servicios')]:
        lst = por_tipo.get(t, [])
        if not lst:
            continue

        # Espaciador antes de cada sección (excepto la primera)
        if not primer_tipo:
            all_rows.append(
                f'<tr><td colspan="{n_col}" style="border:none;padding:0;font-size:10pt">&nbsp;</td></tr>'
            )
        primer_tipo = False

        # Barra de sección — fondo suave del tipo, texto del color del tipo
        bar_color = TIPO_COLOR[t]
        bar_soft  = TIPO_SOFT[t]
        all_rows.append(
            f'<tr><td colspan="{n_col}" style="'
            f'background:{bar_soft};color:{bar_color};'
            f'padding:8pt 12pt;'
            f'font-size:11pt;font-weight:700;letter-spacing:0.6pt;'
            f'border:none;">'
            f'{t.upper()} &nbsp;&nbsp; {escape(label.upper())}'
            f'</td></tr>'
        )

        for j, r in enumerate(lst):
            cls = "alt" if (j % 2) else ""
            oculta = solo_monto and es_herramienta_pct(t, r.get('unidad'))
            celda = {
                'codigo': f'<td>{escape(r.get("codigo") or "")}</td>',
                'descripcion': f'<td>{escape(r.get("descripcion") or "")}</td>',
                'unidad': f'<td class="c">{"" if oculta else escape(r.get("unidad") or "")}</td>',
                'cantidad': f'<td class="r">{"" if oculta else _fmt(r.get("cantidad_total"), 4)}</td>',
                'precio': f'<td class="r">{"" if oculta else _fmt(r.get("precio"), dec)}</td>',
                'parcial': f'<td class="r">{_fmt(r.get("parcial_total"), dec)}</td>',
            }
            all_rows.append(f'<tr class="{cls}">'
                            + ''.join(celda[c] for c in _campos) + '</tr>')
        # Subtotal del tipo — color del tipo en texto + borde slate sutil
        all_rows.append(
            f'<tr style="background:white;border-top:1pt solid {SLATE_700}">'
            f'<td colspan="{_antes}" class="r" style="font-weight:700;color:{bar_color}">'
            f'Subtotal {escape(label)}</td>'
            + ((f'<td class="r" style="font-weight:700;color:{bar_color}">'
                f'{_fmt(subtotal_tipo.get(t, 0), dec)}</td>')
               if 'parcial' in _campos else '')
            + (f'<td colspan="{_despues}"></td>' if _despues else '') +
            '</tr>'
        )

    # Header con bg accent_soft (espejo del Presupuesto): la fila de
    # cabecera (Código · Descripción · ...) actúa como divisor visual.
    _estilo = {'codigo': (60, ''), 'descripcion': (None, ''),
               'unidad': (35, 'text-align:center;'),
               'cantidad': (65, 'text-align:right;'),
               'precio': (60, 'text-align:right;'),
               'parcial': (75, 'text-align:right;')}

    def _th(c):
        w, alinear = _estilo[c['campo']]
        w = c['ancho'] or w
        return (f'<th style="{f"width:{w:g}pt;" if w else ""}{alinear}'
                f'background:{_os}">{escape(c["titulo"])}</th>')
    parts.append(
        '<table class="data" width="100%">'
        '<thead><tr>'
        + ''.join(_th(c) for c in cols) +
        '</tr></thead>'
        f'<tbody>{"".join(all_rows)}</tbody></table>'
    )

    # ── Resumen final (al pie del reporte): subtotales por tipo + CD
    parts.append('<p style="margin-top:28pt">&nbsp;</p>')
    parts.append(f'<h3>Resumen por Tipo de Insumo</h3>')
    resumen_rows = []
    for t, label in [('MO', 'Mano de Obra'), ('MAT', 'Materiales'),
                     ('EQ', 'Equipos / Herramientas'),
                     ('SC', 'Sub-contratos / Servicios')]:
        v = subtotal_tipo.get(t, 0)
        pct = (v / total_general * 100) if total_general else 0
        pill_cls = {'MO': 'pill-mo', 'MAT': 'pill-mat',
                    'EQ': 'pill-eq', 'SC': 'pill-sc'}[t]
        resumen_rows.append(
            f'<tr>'
            f'<td><span class="pill {pill_cls}">{t}</span> &nbsp;{escape(label)}</td>'
            f'<td class="r" style="font-weight:600">{sym} {_fmt(v, dec)}</td>'
            f'<td class="r">{fmt_pct(pct)}</td>'
            f'</tr>'
        )
    parts.append(
        '<table class="data" width="100%">'
        '<thead><tr>'
        f'<th width="70%" style="background:{_os}">Tipo</th>'
        f'<th width="20%" style="text-align:right;background:{_os}">Subtotal</th>'
        f'<th width="10%" style="text-align:right;background:{_os}">% del CD</th>'
        '</tr></thead>'
        f'<tbody>{"".join(resumen_rows)}'
        f'<tr style="background:white;color:{od}">'
        f'<td style="font-weight:700;'
        f' border-top:1.5pt solid {SLATE_700};border-bottom:1.5pt solid {SLATE_700}">'
        f'TOTAL COSTO DIRECTO</td>'
        f'<td class="r" style="font-weight:700;'
        f' border-top:1.5pt solid {SLATE_700};border-bottom:1.5pt solid {SLATE_700}">'
        f'{sym} {_fmt(total_general, dec)}</td>'
        f'<td class="r" style="font-weight:700;'
        f' border-top:1.5pt solid {SLATE_700};border-bottom:1.5pt solid {SLATE_700}">'
        f'{fmt_pct(100)}</td></tr>'
        '</tbody></table>'
    )
    por_prov = _html_insumos_por_proveedor(insumos, sym, dec, _os, total_general)
    if por_prov:
        parts.append(por_prov)
    return "\n".join(parts)


def _html_insumos_por_proveedor(insumos: list, sym: str, dec: int, bg_cab: str,
                                total_general: float) -> str:
    """Los insumos agrupados por proveedor, para separar las compras
    (issue #60). Va al final de la Relación de Insumos y SOLO si algún insumo
    tiene proveedor: sin ellos devuelve '' y el reporte sale como siempre.

    Es una lista de compra, no otro presupuesto: código, descripción, unidad,
    cantidad y parcial, con el subtotal de cada proveedor y su % del CD. Los
    que no tienen proveedor van al final, en «Sin proveedor»."""
    if not all('proveedor' in i for i in insumos):
        from core.database import anotar_proveedores
        conn = get_db()
        try:
            anotar_proveedores(conn, insumos)
        finally:
            conn.close()
    if not any(i.get('proveedor') for i in insumos):
        return ''
    grupos: dict[str, list] = {}
    for i in insumos:
        grupos.setdefault(i.get('proveedor') or '', []).append(i)
    orden = sorted((k for k in grupos if k), key=str.lower)
    if '' in grupos:
        orden.append('')
    solo_monto = herramientas_solo_monto()
    filas = []
    for k in orden:
        lst = grupos[k]
        sub = sum((x.get('parcial_total') or 0) for x in lst)
        pct = (sub / total_general * 100) if total_general else 0
        # Marcada como fila de título (`_evitar_cortes`): va con su primer
        # insumo. Sin la marca quedaba sola al pie de la hoja y su % pasaba a
        # la siguiente, debajo de la cabecera repetida. La marca va DESPUÉS
        # del nombre: el texto que sigue a un ancla sale partido al extraerlo
        # del PDF («P» / «roveedor»), y así el nombre se busca entero.
        filas.append(
            f'<tr><td colspan="4" style="background:{bg_cab};font-weight:700;'
            f'padding:5pt 8pt">{escape(k or "Sin proveedor")}'
            f'<a name="{_MARCA_TITULO}"></a></td>'
            f'<td class="r" style="background:{bg_cab};font-weight:700">'
            f'{sym} {_fmt(sub, dec)}<br/>'
            f'<span style="font-weight:400;font-size:8pt">{fmt_pct(pct)}</span></td></tr>')
        for j, r in enumerate(lst):
            oculta = solo_monto and es_herramienta_pct(r.get('tipo'), r.get('unidad'))
            filas.append(
                f'<tr class="{"alt" if j % 2 else ""}">'
                f'<td>{escape(r.get("codigo") or "")}</td>'
                f'<td>{escape(r.get("descripcion") or "")}</td>'
                f'<td class="c">{"" if oculta else escape(r.get("unidad") or "")}</td>'
                f'<td class="r">{"" if oculta else _fmt(r.get("cantidad_total"), 4)}</td>'
                f'<td class="r">{_fmt(r.get("parcial_total"), dec)}</td></tr>')
    return (
        '<p style="margin-top:28pt">&nbsp;</p>'
        '<h3>Insumos por Proveedor</h3>'
        '<table class="data" width="100%"><thead><tr>'
        f'<th style="width:60pt;background:{bg_cab}">Código</th>'
        f'<th style="background:{bg_cab}">Descripción</th>'
        f'<th style="width:35pt;text-align:center;background:{bg_cab}">Und.</th>'
        f'<th style="width:65pt;text-align:right;background:{bg_cab}">Cantidad</th>'
        f'<th style="width:75pt;text-align:right;background:{bg_cab}">Parcial</th>'
        f'</tr></thead><tbody>{"".join(filas)}</tbody></table>')


def _png_donut_bytes(mo: float, mat: float, eq: float,
                     sc: float = 0.0, size: int = 220) -> bytes:
    """Devuelve los bytes PNG del donut (reusable para Word/HTML/etc.)."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen
    total = (mo or 0) + (mat or 0) + (eq or 0) + (sc or 0)
    img = QImage(size * 2, size * 2, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, True)
    rect_outer = QRectF(8, 8, size * 2 - 16, size * 2 - 16)
    cx = cy = size
    r_inner = (size - 8) * 0.55
    if total <= 0:
        painter.setPen(QPen(QColor("#94A3B8"), 4))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(rect_outer)
    else:
        start_angle_deg = 90.0
        for value, color in [(mo, MO_COLOR), (mat, MAT_COLOR),
                              (eq, EQ_COLOR), (sc, SC_COLOR)]:
            if value <= 0:
                continue
            span_deg = -(value / total) * 360.0
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawPie(rect_outer,
                            int(start_angle_deg * 16),
                            int(span_deg * 16))
            start_angle_deg += span_deg
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.white)
        painter.drawEllipse(QPointF(cx, cy), r_inner, r_inner)
    painter.end()
    img = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def _png_donut_b64(mo: float, mat: float, eq: float,
                    sc: float = 0.0, size: int = 220) -> str:
    """Genera un donut como PNG en base64 (QPainter), embebible en HTML <img>."""
    import base64
    import math
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen

    total = (mo or 0) + (mat or 0) + (eq or 0) + (sc or 0)
    img = QImage(size * 2, size * 2, QImage.Format_ARGB32)  # 2x para nitidez
    img.fill(Qt.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, True)

    rect_outer = QRectF(8, 8, size * 2 - 16, size * 2 - 16)
    cx = cy = size  # centro
    r_inner = (size - 8) * 0.55

    if total <= 0:
        painter.setPen(QPen(QColor("#94A3B8"), 4))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(rect_outer)
    else:
        start_angle_deg = 90.0   # 12 en punto
        for value, color in [(mo, MO_COLOR), (mat, MAT_COLOR),
                              (eq, EQ_COLOR), (sc, SC_COLOR)]:
            if value <= 0:
                continue
            span_deg = -(value / total) * 360.0   # sentido horario
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            # Qt drawPie usa ángulos en 1/16 de grado
            painter.drawPie(
                rect_outer,
                int(start_angle_deg * 16),
                int(span_deg * 16),
            )
            start_angle_deg += span_deg

        # Hueco central (donut)
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.white)
        painter.drawEllipse(QPointF(cx, cy), r_inner, r_inner)

    painter.end()

    # Reducir a tamaño deseado
    img = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    b64 = bytes(ba.toBase64()).decode('ascii')
    return f'<img src="data:image/png;base64,{b64}" width="{size}" height="{size}"/>'


def _build_pie_rows(pid: int, cd: float) -> list:
    """Construye las filas del pie de presupuesto para el reporte, desde
    `core.pie.calcular_pie` (el mismo cálculo que la pantalla y el Excel).

    Devuelve lista de tuplas (label, monto, cls) donde cls es:
      'sub'  → subtotal (CD, Sub Total)
      ''     → rubro normal (GG, Util, IGV, supervisión…)
      'gran' → total final (siempre el último) y separadores destacados
    """
    from core.pie import etiqueta, nombre_total, pie_efectivo
    conn = get_db()
    lineas, total = pie_efectivo(conn, pid, cd)
    conn.close()
    filas = [('Costo Directo', _rn(cd or 0, get_decimales_ppto()), 'sub')]
    for l in lineas or []:
        cls = 'gran' if l['destacado'] else 'sub' if l['tipo'] == 'subtotal' else ''
        filas.append((etiqueta(l), l['valor'], cls))
    filas.append((nombre_total(pid), total, 'gran'))
    return filas


def _todo_costo_factor_pie(pid: int, cd: float):
    """Para el «Presupuesto para Cliente»: calcula el factor de mayoración que
    disuelve gastos generales + utilidad (y cualquier otro rubro que NO sea
    impuesto) dentro del precio unitario de cada partida, dejando el IGV/IVA
    SIEMPRE abajo, separado — porque es un impuesto de ley que el cliente debe
    ver. Así se oculta el margen del usuario pero el impuesto queda transparente.

    Devuelve `(factor, pie_rows)`:
      - `factor`   = (total − impuestos) / cd   (1.0 si cd == 0)
      - `pie_rows` = tuplas `(label, monto, cls)` a mostrar bajo la tabla:
        Sub Total (= CD + GG + utilidad, ya disueltos en los PU) + IGV/IVA +
        PRESUPUESTO TOTAL. Si no hay impuesto, solo el total final.
    """
    import re
    pie = _build_pie_rows(pid, cd)
    if not pie:
        return (1.0, [('PRESUPUESTO TOTAL', cd, 'gran')])
    nom_total = pie[-1][0]
    total = pie[-1][1] or 0
    # Filas de impuesto (IGV/IVA) — se mantienen abajo, separadas del PU.
    # `\b` evita falsos positivos (p.ej. «IVA» dentro de otra palabra).
    es_tax = lambda lbl: bool(re.search(r'\b(IGV|IVA|ISV|ITBMS|ITBIS)\b', (lbl or '').upper()))
    tax_rows = [(lbl, val, cls) for (lbl, val, cls) in pie
                if cls not in ('sub', 'gran') and es_tax(lbl)]
    tax_total = sum(v for (_l, v, _c) in tax_rows)
    # Base = todo lo que NO es impuesto (CD + GG + utilidad + …) → va al PU.
    base = total - tax_total
    factor = (base / cd) if cd else 1.0
    if tax_rows:
        pie_rows = ([('Sub Total', base, 'sub')] + tax_rows
                    + [(nom_total, total, 'gran')])
    else:
        pie_rows = [(nom_total, total, 'gran')]
    return (factor, pie_rows)


@con_moneda_del_proyecto
def _html_gastos_generales(pid: int, proy: dict, totales: dict) -> str:
    """Desagregado de Gastos Generales — espeja la hoja Excel
    `_hoja_gastos_generales`: planilla por rubro con su detalle
    (N° personas × tiempo × %participación × precio) y los subtotales que
    componen el pie del presupuesto."""
    o, od, _os = _brand_colors()
    from core.pie import pie_efectivo
    sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
    dec = get_decimales_ppto()
    cd  = totales.get('cd', 0) or 0

    conn = get_db()
    rubros_pie, total_final = pie_efectivo(conn, pid, cd)

    parts = ['<h2>Desagregado del Pie de Presupuesto</h2>']

    def _fila_resumen(label, monto, bold=False, top=False):
        peso = '700' if bold else '400'
        bt = f'border-top:1pt solid {SLATE_700};' if top else ''
        return (
            f'<table width="100%" style="margin:2pt 0"><tr>'
            f'<td style="padding:4pt 8pt;font-weight:{peso};color:{SLATE_900};{bt}">'
            f'{escape(label)}</td>'
            f'<td align="right" width="170" style="padding:4pt 8pt;'
            f'font-weight:{peso};color:{SLATE_900};{bt}">{sym} {_fmt(monto, dec)}</td>'
            f'</tr></table>'
        )

    # Costo Directo — base del desagregado
    parts.append(_fila_resumen('COSTO DIRECTO', cd, bold=True))

    # Sin pie configurado → fallback: GG como % plano del CD
    if not rubros_pie:
        gf  = totales.get('gf', 0) or 0
        pct = (gf / cd * 100) if cd else 0
        parts.append(_fila_resumen(
            f'GASTOS GENERALES ({con_separadores(f"{pct:g}")}%)' if pct else 'GASTOS GENERALES',
            gf, bold=True))
        conn.close()
        return ''.join(parts)

    for rub in rubros_pie:
        tipo = rub['tipo']

        # Rubros con detalle (personal/insumos): tipo 'rubro' con ítems.
        if tipo == 'rubro' and rub.get('has_items'):
            # Título de rubro en rojo (#B71C1C) para diferenciarlo de los grupos
            # y los items. Mismo rojo del título N1 de Presupuesto.
            parts.append(
                f'<p style="margin:12pt 0 4pt 0;font-size:10pt;font-weight:700;'
                f'color:{colores_titulos()[1]}">{escape(rub["nombre"].upper())}</p>'
            )
            gg_items = conn.execute(
                "SELECT * FROM gastos_generales WHERE proyecto_id=? AND rubro=? "
                "ORDER BY orden, id",
                (pid, rub['codigo'])
            ).fetchall()
            rows = []
            z = 0
            grupo_activo = False
            # Sangría colgante para los items (tab). QTextDocument ignora
            # `padding-left`/`margin-left` de celda → tabla-espaciador anidada
            # (ver gotcha). Items bajo un grupo se indentan un nivel.
            def _ind(depth, inner):
                if depth <= 0:
                    return inner
                return (
                    '<table border="0" cellspacing="0" cellpadding="0"'
                    ' width="100%"><tr>'
                    f'<td width="{depth * 16}" style="border:none;padding:0;'
                    'background:transparent"></td><td style="border:none;'
                    f'padding:0;background:transparent">{inner}</td></tr></table>'
                )
            for item in gg_items:
                it = dict(item)
                if it.get('tipo') == 'grupo':
                    grupo_activo = True
                    rows.append(
                        f'<tr style="background:white">'
                        f'<td colspan="6" style="font-weight:700;color:{od};'
                        f'padding-top:3pt;text-decoration:underline">'
                        f'{escape(it.get("descripcion") or "")}</td>'
                        f'</tr>'
                    )
                    continue
                if it.get('tipo') != 'item':
                    continue
                pctp = it.get('pct_participacion') or 100
                cant = it.get('cantidad') or 0
                pr_  = it.get('precio') or 0
                parcial = cant * (pctp / 100) * pr_
                cls = 'alt' if (z % 2) else ''
                _d = 1 if grupo_activo else 0
                rows.append(
                    f'<tr class="{cls}">'
                    f'<td>{_ind(_d, escape(it.get("descripcion") or ""))}</td>'
                    f'<td class="c">{escape(it.get("unidad") or "")}</td>'
                    f'<td class="r">{_fmt(pctp, 2)}</td>'
                    f'<td class="r">{_fmt(cant, 2) if cant else ""}</td>'
                    f'<td class="r">{_fmt(pr_, dec)}</td>'
                    f'<td class="r">{_fmt(parcial, dec)}</td>'
                    f'</tr>'
                )
                z += 1
            # Subtotal del rubro
            rows.append(
                f'<tr style="background:white;border-top:1pt solid {SLATE_700}">'
                f'<td colspan="5" class="r" style="font-weight:700;color:{od}">'
                f'{escape(rub["nombre"].upper())}</td>'
                f'<td class="r" style="font-weight:700;color:{od}">'
                f'{sym} {_fmt(rub["valor"], dec)}</td>'
                f'</tr>'
            )
            parts.append(
                '<table class="data" width="100%">'
                '<thead><tr>'
                f'<th width="34%" style="background:{_os}">Descripción</th>'
                f'<th width="10%" align="center" style="background:{_os}">Unidad</th>'
                f'<th width="14%" align="right" style="background:{_os}">% Particip.</th>'
                f'<th width="12%" align="right" style="background:{_os}">Cantidad</th>'
                f'<th width="14%" align="right" style="background:{_os}">Precio</th>'
                f'<th width="16%" align="right" style="background:{_os}">Total</th>'
                '</tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table>'
            )
            continue

        # Líneas de resumen (subtotales y porcentajes planos).
        mp  = rub.get('mostrar_pct', 1)
        if tipo in ('pct_cd', 'pct_sub', 'pct_util'):
            pct = rub.get('pct') or 0
            label = f'{rub["nombre"].upper()} ({con_separadores(f"{pct:g}")}%)' if (mp and pct) else rub['nombre'].upper()
            parts.append(_fila_resumen(label, rub['valor']))
        elif tipo == 'rubro':            # rubro sin ítems → % real sobre CD
            pct = rub.get('pct_real') or 0
            label = f'{rub["nombre"].upper()} ({con_separadores(f"{pct:g}")}%)' if (mp and pct) else rub['nombre'].upper()
            parts.append(_fila_resumen(label, rub['valor'], bold=True))
        else:                            # subtotal
            parts.append(_fila_resumen(rub['nombre'].upper(), rub['valor'], bold=True))

    conn.close()
    from core.pie import nombre_total
    parts.append(_fila_resumen(nombre_total(proy, 'COSTO TOTAL DE OBRA'), total_final, bold=True, top=True))
    return ''.join(parts)


@con_moneda_del_proyecto
def _html_resumen_ejecutivo(pid: int, proy: dict, items: list, totales: dict) -> str:
    o, od, _os = _brand_colors()
    sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
    dec = get_decimales_ppto()
    conn = get_db()
    if proy.get('_sub_filtro'):     # un solo sub-presupuesto (#77)
        _ids = [e['partida']['id'] for e in items if not e['partida'].get('es_titulo')]
        insumos = get_insumos_para_partidas(conn, _ids) if _ids else []
    else:
        insumos = get_insumos_proyecto(conn, pid)
    conn.close()

    # Totales por tipo
    tipo_total = {'MO': 0.0, 'MAT': 0.0, 'EQ': 0.0, 'SC': 0.0}
    for r in insumos:
        t = r.get('tipo') if r.get('tipo') in tipo_total else 'MAT'
        tipo_total[t] += float(r.get('parcial_total') or 0)

    # Top partidas (no títulos, top 5 por monto)
    hojas = [e for e in items if not e['partida'].get('es_titulo')]
    hojas.sort(key=lambda e: e['total'] or 0, reverse=True)
    top5 = hojas[:5]
    cd = totales['cd'] or 1

    n_partidas = len(hojas)
    n_titulos  = len(items) - n_partidas

    parts = []
    parts.append('<h2>Resumen Ejecutivo</h2>')

    from core.pie import nombre_total
    # KPIs en grilla 4 columnas — usando atributos HTML que QTextDocument respeta
    kpis = [
        (nombre_total(proy, 'Presupuesto Total'), f'{sym} {_fmt(totales["total"], dec)}', 'Todos los conceptos'),
        ('Costo Directo',     f'{sym} {_fmt(totales["cd"], dec)}',
         f'{fmt_pct(totales["cd"]/totales["total"]*100 if totales["total"] else 0)} del total'),
        ('Partidas',          f'{n_partidas}',  f'{n_titulos} títulos'),
        ('Plazo de Obra',     f'{proy.get("plazo") or 0} d',  proy.get('modalidad') or 'Contrata'),
    ]
    kpi_cells = []
    for label, value, sub in kpis:
        kpi_cells.append(
            # Sin marco, sin barra — puramente tipográficas. Cero ruido
            # visual; la jerarquía la define el peso y tamaño de la fuente.
            f'<td bgcolor="white" width="25%" valign="top"'
            f' style="padding:8pt">'
            f'<p style="color:{SLATE_500};font-size:8pt;margin:0 0 4pt 0;'
            f' letter-spacing:1pt">{escape(label.upper())}</p>'
            f'<p style="color:{SLATE_900};font-size:14pt;font-weight:700;margin:0">{value}</p>'
            f'<p style="color:{SLATE_500};font-size:8pt;margin:4pt 0 0 0;font-style:italic">{escape(sub)}</p>'
            f'</td>'
        )
    parts.append(
        '<table border="0" cellpadding="0" cellspacing="6" width="100%" style="margin-top:18pt">'
        f'<tr>{"".join(kpi_cells)}</tr>'
        '</table>'
    )

    # ── Estructura del presupuesto: títulos de nivel 1 y 2 con sus montos ──
    # Eco-mode: sin fondos sólidos, jerarquía con peso de fuente y bordes.
    # Con varios sub-presupuestos se agrupa por sub y se antepone una banda
    # con su nombre y su costo directo; si no, sale la lista plana de siempre.
    estructura_rows = []
    _grupos_re = agrupar_items_por_sub(pid, items)
    _cab_sub: dict = {}
    if _grupos_re:
        for _nom_sub, _its in _grupos_re:
            _prim = next((e for e in _its
                          if e['partida'].get('es_titulo')
                          and int(e['partida'].get('nivel') or 1) <= 2), None)
            if _prim is not None:
                _cab_sub[id(_prim)] = (
                    _nom_sub,
                    sum((e['total'] or 0) for e in _its
                        if not e['partida'].get('es_titulo'))
                )
    for e in items:
        p = e['partida']
        _c = _cab_sub.get(id(e))
        if _c:
            _nom_sub, _cd_sub = _c
            estructura_rows.append(
                f'<tr><td colspan="2" style="padding:10pt 6pt 4pt;'
                f' font-size:9.5pt;font-weight:700;color:{colores_titulos()[0]};'
                f' text-decoration:underline">'
                f'{escape(_nom_sub)}</td>'
                f'<td align="right" style="padding:10pt 8pt 4pt;'
                f' font-size:9.5pt;font-weight:700;color:{colores_titulos()[0]};'
                f' text-decoration:underline">'
                f'{sym} {_fmt(_cd_sub, dec)}</td></tr>'
            )
        if not p.get('es_titulo'):
            continue
        niv = int(p.get('nivel') or 1)
        if niv > 2:
            continue   # solo macroestructura
        monto = e['total'] or 0
        # Tabs por nivel en la columna DESCRIPCIÓN. QTextDocument NO respeta
        # `padding-left` por celda como indentación (igual que los bordes
        # verticales) → se usa un prefijo de espacios duros, igual que el Word.
        tab = '&nbsp;' * (8 * (niv - 1))
        if niv == 1:
            peso = 700; color = SLATE_900
        else:
            peso = 400; color = SLATE_500
        estructura_rows.append(
            f'<tr>'
            f'<td width="55" style="padding:4pt 6pt;'
            f' font-weight:{peso};color:{color};'
            f' border-bottom:1px solid {SLATE_100}">'
            f'{escape(p.get("item") or "")}</td>'
            f'<td style="padding:4pt 6pt;'
            f' font-weight:{peso};color:{color};'
            f' border-bottom:1px solid {SLATE_100}">'
            f'{tab}{escape(p.get("descripcion") or "")}</td>'
            f'<td align="right" width="120" style="padding:4pt 8pt;'
            f' font-weight:{peso};color:{color};'
            f' border-bottom:1px solid {SLATE_100}">'
            f'{sym} {_fmt(monto, dec)}</td>'
            f'</tr>'
        )
    if estructura_rows:
        parts.append('<p style="margin-top:36pt">&nbsp;</p>')
        parts.append('<h3>Estructura del Presupuesto</h3>')
        parts.append(
            '<table border="0" cellpadding="0" cellspacing="0" width="100%"'
            ' style="margin-top:14pt">'
            f'{"".join(estructura_rows)}</table>'
        )

    # ── Pie de presupuesto — refleja exactamente lo configurado en la
    # pestaña «Pie» del proyecto (lee `pie_rubros` activos + `gastos_generales`).
    pie_rows = _build_pie_rows(pid, totales.get('cd', 0))
    pie_html = []
    # Eco-mode: bordes para jerarquía, sin fondos sólidos.
    # Total: solo borde superior grueso + texto bold.
    for label, val, cls in pie_rows:
        if cls == 'gran':
            color = SLATE_900; peso = 700; sz = "11pt"
            border = f"border-top:2pt solid {SLATE_700};" \
                     f" border-bottom:2pt solid {SLATE_700}"
        elif cls == 'sub':
            color = SLATE_900; peso = 600; sz = "10pt"
            border = f"border-top:1px solid {SLATE_300};" \
                     f" border-bottom:1px solid {SLATE_300}"
        else:
            color = SLATE_700; peso = 400; sz = "10pt"
            border = f"border-bottom:1px solid {SLATE_100}"
        pie_html.append(
            f'<tr>'
            f'<td style="padding:4pt 8pt;font-size:{sz};font-weight:{peso};'
            f' color:{color};{border}">{escape(label)}</td>'
            f'<td align="right" style="padding:4pt 8pt;font-size:{sz};'
            f' font-weight:{peso};color:{color};width:120pt;{border}">'
            f'{sym} {_fmt(val, dec)}</td>'
            f'</tr>'
        )
    # El pie sin título (los nombres de los rubros ya son auto-explicativos)
    parts.append('<p style="margin-top:36pt">&nbsp;</p>')
    parts.append(
        '<table border="0" cellpadding="0" cellspacing="0" width="100%">'
        f'{"".join(pie_html)}</table>'
    )
    # Monto total escrito en letras (formato peruano de obras): el de la
    # fila del total que se acaba de imprimir (issue #56).
    total_letras = _monto_en_letras(pie_rows[-1][1], proy.get('moneda') or 'Soles')
    parts.append(
        f'<p style="margin-top:6pt;font-style:italic;color:{SLATE_700};'
        f' font-size:9pt">Son: {escape(total_letras)}.</p>'
    )

    # Distribución MO / MAT / EQ / SC con donut + tabla
    donut = _png_donut_b64(
        tipo_total['MO'], tipo_total['MAT'], tipo_total['EQ'],
        sc=tipo_total['SC'], size=180,
    )
    leyenda_rows = []
    total_cd = sum(tipo_total.values()) or 1
    leyenda_tipos = [
        ('MO',  'Mano de Obra',   MO_COLOR),
        ('MAT', 'Materiales',     MAT_COLOR),
        ('EQ',  'Equipos',        EQ_COLOR),
    ]
    if tipo_total['SC'] > 0:
        leyenda_tipos.append(('SC', 'Sub-contratos', SC_COLOR))
    for k, label, color in leyenda_tipos:
        v = tipo_total[k]
        pct = v / total_cd * 100
        bar_w = max(0, min(100, pct))
        leyenda_rows.append(
            f'<tr>'
            f'<td valign="middle" width="100" style="padding:5pt 4pt">'
            f'<font color="{color}"><b>■</b></font> &nbsp;<b>{escape(label)}</b>'
            f'</td>'
            f'<td valign="middle" width="180" style="padding:5pt 4pt">'
            f'<table border="0" cellpadding="0" cellspacing="0" width="160"'
            f' bgcolor="{SLATE_100}" height="10">'
            f'<tr><td bgcolor="{color}" width="{bar_w:.1f}%">&nbsp;</td>'
            f'<td bgcolor="{SLATE_100}">&nbsp;</td></tr></table>'
            f'</td>'
            f'<td align="right" valign="middle" style="padding:5pt 4pt;font-variant-numeric:tabular-nums"><b>{sym} {_fmt(v, dec)}</b></td>'
            f'<td align="right" valign="middle" width="60" style="padding:5pt 4pt">{fmt_pct(pct)}</td>'
            f'</tr>'
        )
    parts.append(
        '<div class="pagebreak"></div>'
        '<h3>Distribución del Costo Directo</h3>'
        '<p style="margin-top:8pt">&nbsp;</p>'
        f'<p align="center">{donut}</p>'
        '<p style="margin-top:8pt">&nbsp;</p>'
        '<table border="0" cellpadding="0" cellspacing="0" width="100%">'
        f'{"".join(leyenda_rows)}'
        '</table>'
    )

    # Top 5 partidas — con separador visual.
    # Mismo styling que la tabla del Presupuesto (class="data" + width="100%"
    # inline para forzar que QTextDocument respete el ancho del 100%).
    parts.append('<p style="margin-top:36pt">&nbsp;</p>')
    parts.append('<h3>Top 5 Partidas por Monto</h3>')
    parts.append('<p style="margin-top:8pt">&nbsp;</p>')
    if not top5:
        parts.append('<p style="color:#888;font-style:italic">Sin partidas valorizadas.</p>')
    else:
        rows = []
        for i, e in enumerate(top5):
            p = e['partida']
            pct = (e['total'] or 0) / cd * 100 if cd else 0
            cls = "alt" if (i % 2) else ""
            rows.append(
                f'<tr class="{cls}">'
                f'<td class="c" style="font-weight:600;color:{od}">#{i+1}</td>'
                f'<td>{escape(p.get("item") or "")}</td>'
                f'<td>{escape(p.get("descripcion") or "")}</td>'
                f'<td class="r">{sym} {_fmt(e["total"], dec)}</td>'
                f'<td class="r">{fmt_pct(pct)}</td>'
                f'</tr>'
            )
        parts.append(
            '<table class="data" width="100%">'
            '<thead><tr>'
            '<th style="width:30pt;text-align:center">#</th>'
            '<th style="width:60pt">Ítem</th>'
            '<th>Descripción</th>'
            '<th style="width:90pt;text-align:right">Parcial</th>'
            '<th style="width:55pt;text-align:right">% CD</th>'
            '</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>'
        )
    return "\n".join(parts)


# ══════════════════════════════════════════════════════════════════════════════
# Renderizador a PDF — encabezado + contenido + pie con paginación
# ══════════════════════════════════════════════════════════════════════════════

# Un monto solo en su celda: «1,151,768,681.69», «COP$ 924.206.545,00», «12.5%».
_RE_MONTO_CELDA = re.compile(r"^[^\d\n]{0,10}?-?\d[\d.,' \u00a0\u202f]*%?$")


def _ajustar_montos(doc: QTextDocument) -> int:
    """Estrecha la letra de los montos que no caben en su columna (issue #49).

    QTextDocument parte en dos renglones el número que no entra («44,000,» +
    «000.00»), que se lee como otro monto. Solo toca los números partidos: un
    reporte donde todo cabe sale igual que antes. Primero estrecha (hasta 62 %
    del ancho) y, si aun así no entra, además achica la letra.
    Devuelve cuántas celdas se ajustaron."""
    tocadas = 0
    for _ in range(3):          # al estrechar se reparten de nuevo las columnas
        doc.documentLayout().documentSize()        # fuerza la composición
        cambios = []
        b = doc.begin()
        while b.isValid():
            lay = b.layout()
            if lay.lineCount() > 1 and len(b.text()) < 40:
                txt = b.text().strip()
                # A la izquierda solo cuenta con símbolo delante (los KPI del
                # resumen): «01.02.03» es un código de ítem, no un monto.
                der = bool(b.blockFormat().alignment() & Qt.AlignRight)
                if ((der or (txt and not txt[0].isdigit()))
                        and _RE_MONTO_CELDA.match(txt)):
                    ancho = min(lay.lineAt(i).width()
                                for i in range(lay.lineCount()))
                    cur = QTextCursor(b)
                    cur.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
                    cambios.append((cur, lay, ancho, txt))
            b = b.next()
        if not cambios:
            break
        tocadas = max(tocadas, len(cambios))
        c0 = QTextCursor(doc)
        c0.beginEditBlock()
        for cur, lay, ancho, txt in cambios:
            it = cur.block().begin()
            fuente = it.fragment().charFormat().font()
            base = it.fragment().charFormat().fontPointSize() or fuente.pointSizeF()
            actual = fuente.stretch() or 100
            fuente.setStretch(100)
            natural = QFontMetricsF(fuente).horizontalAdvance(txt)
            est = int(100 * (ancho - 4) / natural) if natural else actual
            est = min(est, actual - 4)
            cf = QTextCharFormat()
            cf.setFontStretch(max(_MONTO_ESTRECHO_MIN, est))
            if est < _MONTO_ESTRECHO_MIN and base > 0:
                cf.setFontPointSize(max(5.0, base * est / _MONTO_ESTRECHO_MIN))
            cur.mergeCharFormat(cf)
        c0.endEditBlock()
    return tocadas


_MONTO_ESTRECHO_MIN = 62


# ── Paginación sin cortes (issue #72) ────────────────────────────────────────
# QTextDocument parte cualquier tabla donde se acaba la hoja: un ACU quedaba
# con la cabecera abajo y los recursos en la página siguiente, y un título de
# fase podía ser la última fila de una hoja. Se marcan en el HTML (un ancla
# vacía: QTextDocument conserva el nombre y no dibuja nada) y, ya maquetado,
# se inserta un salto de página delante de lo que quedaría cortado.
_MARCA_JUNTO = 'ip-junto'      # tabla que va entera (ACU, metrado, totales)
_MARCA_TITULO = 'ip-titulo'    # fila de título: va con la fila siguiente
_RE_TABLA_JUNTA = re.compile(
    r'(<table class="(?:acu-wrap|totales)"[^>]*>\s*<tr[^>]*>\s*<td[^>]*>)')
_RE_FILA_TITULO = re.compile(r'(<tr class="titulo\d+"[^>]*>\s*<td[^>]*>)')


#: Ancla con el nombre del sub-presupuesto que empieza ahí (issue #73): el
#: encabezado de cada hoja muestra el sub-presupuesto en curso.
_PREFIJO_SUB = 'ip-sub:'


def _ancla_sub(nombre: str) -> str:
    from urllib.parse import quote
    return f'<a name="{_PREFIJO_SUB}{quote(nombre or "", safe="")}"></a>'


# ── Reporte compuesto (el Reporte Completo del Centro de Reportes) ───────────
# El Centro de Reportes arma el Completo sección por sección y en DOS pasadas:
# la primera solo cuenta las hojas de cada sección (para la numeración global)
# y la segunda dibuja con «Página n de N». Maquetar es lo que cuesta, y lo que
# se maqueta es lo mismo en las dos pasadas (el número de página lo pinta el
# pie, no el cuerpo). Así que, mientras dura `reporte_compuesto()`, cada cuerpo
# maquetado se guarda y la segunda pasada lo reutiliza; y con `contar` puesto
# no se dibuja nada: sale un PDF con tantas hojas en blanco como tendría.
_COMPUESTO: dict | None = None


class reporte_compuesto:
    """`with reporte_compuesto() as comp:` … `comp['contar'] = True` durante
    la pasada que solo cuenta hojas. Lo demás (el cronograma cargado) vale
    para UNA generación: los datos no cambian entre las dos pasadas, pero sí
    entre una vista previa y otra."""

    def __enter__(self):
        global _COMPUESTO
        self._previo = _COMPUESTO
        # Los cuerpos maquetados duran la sesión (core/cache_reportes): la
        # clave es el HTML mismo, así que el Completo siguiente reutiliza los
        # de las secciones que no cambiaron. Y los de ESTA generación se
        # quedan hasta que termine aunque la sesión los suelte por tope.
        from core.cache_reportes import maquetas_de_una_generacion
        _COMPUESTO = {'docs': maquetas_de_una_generacion(), 'contar': False}
        return _COMPUESTO

    def __exit__(self, *_exc):
        global _COMPUESTO
        _COMPUESTO = self._previo
        return False


def _hojas_en_blanco(out_path: str, n: int):
    """Un PDF de `n` hojas vacías (la pasada que solo cuenta hojas)."""
    from PySide6.QtGui import QPdfWriter
    writer = QPdfWriter(out_path)
    painter = QPainter()
    if not painter.begin(writer):
        raise RuntimeError("No se pudo iniciar QPdfWriter")
    try:
        for _ in range(max(1, n) - 1):
            writer.newPage()
    finally:
        painter.end()


def _subs_por_pagina(doc: QTextDocument, alto_pagina: float, n_paginas: int):
    """{página: nombre del sub-presupuesto en curso} según las anclas de
    `_ancla_sub`; {} si el cuerpo no las tiene. Una hoja muestra el
    sub-presupuesto vigente al empezarla (o el que arranca en su cabeza)."""
    return _subs_de_marcas(_marcas_sub(doc), alto_pagina, n_paginas)


def _marcas_sub(doc: QTextDocument) -> list:
    """[(arriba, nombre)] de las anclas de `_ancla_sub`, en el orden del
    documento."""
    from urllib.parse import unquote
    lay = doc.documentLayout()
    marcas = []
    b = doc.begin()
    while b.isValid():
        for a in _anclas_del_bloque(b):
            if a.startswith(_PREFIJO_SUB):
                marcas.append((lay.blockBoundingRect(b).top(),
                               unquote(a[len(_PREFIJO_SUB):])))
        b = b.next()
    return marcas


def _subs_de_marcas(marcas: list, alto_pagina: float, n_paginas: int) -> dict:
    if not marcas:
        return {}
    marcas = sorted(marcas, key=lambda m: m[0])
    out = {}
    for i in range(n_paginas):
        tope = i * alto_pagina + alto_pagina * 0.15
        vigentes = [n for y, n in marcas if y <= tope]
        if vigentes:
            out[i] = vigentes[-1]
        elif marcas[0][0] < (i + 1) * alto_pagina:
            out[i] = marcas[0][1]
    return out


def _marcar_cortes(html: str) -> str:
    html = _RE_TABLA_JUNTA.sub(rf'\1<a name="{_MARCA_JUNTO}"></a>', html)
    return _RE_FILA_TITULO.sub(rf'\1<a name="{_MARCA_TITULO}"></a>', html)


def _anclas_del_bloque(b) -> set:
    out = set()
    it = b.begin()
    while not it.atEnd():
        out.update(it.fragment().charFormat().anchorNames())
        it += 1
    return out


def _tabla_de_raiz(doc, cursor):
    """La tabla de primer nivel que contiene el cursor (o None)."""
    t = cursor.currentTable()
    raiz = doc.rootFrame()
    while t is not None and t.parentFrame() is not raiz:
        t = t.parentFrame()
    return t if hasattr(t, 'cellAt') else None


def _fila_de(tabla, pos: int) -> int:
    lo, hi = 0, tabla.rows() - 1
    while lo < hi:                      # última fila que empieza antes de pos
        mid = (lo + hi + 1) // 2
        if tabla.cellAt(mid, 0).firstPosition() <= pos:
            lo = mid
        else:
            hi = mid - 1
    return lo


#: Si es True, cada medida de `_MedidorTablas` se compara con la de
#: `frameBoundingRect` (lenta: maqueta todo cada vez). Solo para los tests.
_VERIFICAR_MEDIDAS = False

#: Si es True, `_evitar_cortes` decide las reglas literalmente, de una en
#: una con `frameBoundingRect` (lo de la 3.2.6, lento). Solo para los tests:
#: el camino rápido debe dar exactamente lo mismo.
_CORTES_LITERAL = False

#: Contadores de la última llamada a `_evitar_cortes` (para los tests).
_ULTIMOS_CORTES = {}


def _a_perezoso(doc: QTextDocument):
    """Vuelve a la maquetación perezosa (ver `_MedidorTablas`).

    `setPageSize` la reinicia, pero sola deja mal a Qt: los bloques de un
    tramo que maqueta sin habérselos pedido quedan sin líneas (alto 0) y lo
    que sigue se corre. Marcar todo sucio en la misma edición los rehace."""
    from PySide6.QtGui import QTextCursor as _Cursor
    c = _Cursor(doc)
    c.beginEditBlock()
    doc.setPageSize(doc.pageSize())
    doc.markContentsDirty(0, doc.characterCount())
    c.endEditBlock()


class _MedidorTablas:
    """`rect(tabla) -> (arriba, abajo)` de una tabla de primer nivel, igual a
    `frameBoundingRect`, pero sin obligar a Qt a maquetar el documento
    entero.

    Por qué: con páginas, cada cambio de formato hace que Qt maquete de nuevo
    TODO lo que sigue, tablas incluidas (~1.4 s el Reporte Completo del seed).
    En modo perezoso (el de `setHtml` antes de pedir medidas; se vuelve a él
    con `setPageSize`) Qt solo maqueta hasta donde se le pregunta, y un cambio
    rehace solo un tramo. Pero `frameBoundingRect` (y `documentSize`,
    `pageCount`) termina la maquetación entera; `blockBoundingRect`, no.

    Las medidas salen de bloques, con las reglas de `QTextDocumentLayout`
    (Qt 6, qtextdocumentlayout.cpp). `frameBoundingRect` de una tabla es
    (posición + celda (0, 0), tamaño):
    - arriba: el desplazamiento del primer bloque de la celda (0, 0) (su
      rect menos su posición en la celda) es exactamente ese arriba.
    - posición: donde termina lo anterior, o el arriba de la hoja siguiente
      si la tabla salta.
    - posición + alto: donde Qt deja el bloque que sigue a la tabla.
    Se calibra contra `frameBoundingRect` con todo maquetado: si alguna tabla
    no cuadra exacto, `perezoso` queda en False y se mide siempre con
    `frameBoundingRect` (lento, como antes). Un caso que el cálculo no cubre
    también la pide, y vuelve al modo perezoso."""

    def __init__(self, doc: QTextDocument, tablas: list):
        from PySide6.QtGui import QTextFormat
        self.doc = doc
        self.lay = doc.documentLayout()
        self.lh = doc.pageSize().height()
        self.inicios = {t.firstPosition() for t in tablas}
        self.exactas = 0
        self._HR = QTextFormat.BlockTrailingHorizontalRulerWidth
        # Arriba de la celda (0, 0) menos la posición de la tabla, cuando Qt
        # no bajó la primera fila: se calibra con las que no están al pie.
        # Las que están al pie toman la de otra con el mismo formato.
        self.celda, por_formato = {}, {}
        for t in tablas:
            top, y = self.arriba(t), self.y_antes(t)
            if (y is not None and not self.salta(t.format())
                    and top < (int(y // self.lh) + 1) * self.lh):
                self.celda[t.firstPosition()] = top - y
                por_formato.setdefault(self._firma(t), set()).add(top - y)
        for t in tablas:
            vistas = por_formato.get(self._firma(t), ())
            if t.firstPosition() not in self.celda and len(vistas) == 1:
                self.celda[t.firstPosition()] = next(iter(vistas))
        malas = 0
        for t in tablas:
            r = self.calcular(t)
            malas += r is not None and r != self.exacta(t)
        self.perezoso = not malas

    @staticmethod
    def _firma(t):
        """Lo que decide dónde va la celda (0, 0) dentro de la tabla."""
        f = t.format()
        cf = t.cellAt(0, 0).format().toTableCellFormat()
        return (t.columns(), f.topMargin(), f.border(), f.padding(),
                f.cellSpacing(), f.cellPadding(), cf.topPadding(),
                cf.topBorder(), cf.verticalAlignment().value,
                t.cellAt(0, 0).columnSpan())

    @staticmethod
    def salta(fmt) -> bool:
        from PySide6.QtGui import QTextFormat
        return bool(fmt.pageBreakPolicy() & QTextFormat.PageBreak_AlwaysBefore)

    def exacta(self, t):
        r = self.lay.frameBoundingRect(t)
        return r.top(), r.bottom()

    def arriba(self, t):
        b0 = self.doc.findBlock(t.cellAt(0, 0).firstPosition())
        return self.lay.blockBoundingRect(b0).top() - b0.layout().position().y()

    def y_antes(self, t):
        """Donde Qt deja la `y` justo antes de la tabla (o None)."""
        import math
        from PySide6.QtGui import QTextBlockFormat, QTextFormat
        eb = self.doc.findBlock(t.firstPosition() - 1)
        bf = eb.blockFormat()
        # (Un salto ANTES de este bloque no importa: su posición y sus
        # líneas ya lo incluyen. Uno después, sí.)
        if (eb.position() + eb.length() != t.firstPosition()
                or bf.pageBreakPolicy() & QTextFormat.PageBreak_AlwaysAfter):
            return None
        self.lay.blockBoundingRect(eb)      # que Qt lo haya maquetado ya
        tl = eb.layout()
        if (eb.length() == 1 and not bf.hasProperty(self._HR)
                and not bf.hasProperty(QTextFormat.BackgroundBrush)):
            # El bloque vacío que Qt esconde delante de la tabla: su posición
            # no se mueve aunque su línea pase a la hoja siguiente.
            return tl.position().y()
        if not tl.lineCount():
            return tl.position().y()        # sin líneas: no ocupa alto
        if bf.lineHeightType() in (QTextBlockFormat.FixedHeight,
                                   QTextBlockFormat.MinimumHeight):
            return None                     # esas corren la línea
        # Tras su última línea (`blockBoundingRect` no ve que Qt bajó las
        # líneas que cruzaban el pie: las mide donde estaban).
        ln = tl.lineAt(tl.lineCount() - 1)
        fijo = lambda v: round(v * 64) / 64                     # noqa: E731
        crudo = math.ceil(ln.ascent() + ln.descent() + ln.leading())
        alto = max(fijo(bf.lineHeight(crudo, 1)),
                   fijo(bf.lineHeight(ln.height(), 1)))
        return tl.position().y() + ln.y() + alto

    def y_despues(self, t):
        """Donde Qt deja la `y` justo después de la tabla (o None)."""
        from PySide6.QtGui import QTextFormat
        nb = self.doc.findBlock(t.lastPosition() + 1)
        if not nb.isValid() or nb.position() != t.lastPosition() + 1:
            return None
        self.lay.blockBoundingRect(nb)      # maqueta hasta pasar la tabla
        tl = nb.layout()
        bf = nb.blockFormat()
        if nb.length() == 1:
            antes_de_tabla = (nb.position() + 1 in self.inicios
                              and not bf.hasProperty(self._HR)
                              and not bf.hasProperty(QTextFormat.BackgroundBrush))
            if not antes_de_tabla:          # Qt lo esconde al pie de la tabla
                return tl.position().y() + tl.boundingRect().height()
        elif nb.text()[:1] == '\u2028':
            return None
        return None if self.salta(bf) else tl.position().y()

    def calcular(self, t):
        """(arriba, abajo) desde los bloques, o None si no es seguro."""
        top, fin, y = self.arriba(t), self.y_despues(t), self.y_antes(t)
        if fin is None or y is None:
            return None
        hoja_sig = (int(y // self.lh) + 1) * self.lh
        if self.salta(t.format()):
            pos = hoja_sig
        elif top < hoja_sig or hoja_sig - y > 8:
            # Aunque Qt baje la primera fila a la hoja siguiente (y con ella
            # el arriba de la celda), la tabla sigue donde iba.
            pos = y
        else:
            # Pegada al pie: o Qt pasó la tabla entera a la hoja siguiente
            # (la celda queda donde siempre respecto de ella) o solo su
            # primera fila (la celda queda más arriba: sin borde ni margen).
            celda = self.celda.get(t.firstPosition())
            if celda is None or celda <= 0:
                return None
            if top - hoja_sig == celda:
                pos = hoja_sig
            elif top - hoja_sig < celda:
                pos = y
            else:
                return None
        return top, top + fin - pos

    def rect(self, t):
        if not self.perezoso:
            return self.exacta(t)
        r = self.calcular(t)
        if r is None:
            self.exactas += 1
            r = self.exacta(t)
            _a_perezoso(self.doc)
        elif _VERIFICAR_MEDIDAS:
            assert r == self.exacta(t), (t.firstPosition(), r, self.exacta(t))
            _a_perezoso(self.doc)
        return r

    def primera_linea(self, t):
        """Alto de la línea más alta con que empieza la fila 0 (None si
        alguna celda empieza con otra tabla)."""
        alto = 0.0
        for c in range(t.columns()):
            b = self.doc.findBlock(t.cellAt(0, c).firstPosition())
            tl = b.layout()
            if b.length() == 1 or not tl.lineCount():
                return None
            alto = max(alto, tl.lineAt(0).height())
        return alto

    def holgura(self, t, sin_cabeceras: bool) -> float:
        """Cota de lo que Qt puede estirar la tabla al partirla entre dos
        hojas: en un corte empuja a la hoja siguiente a lo más una línea (o
        la fila cuya primera línea no entra) por columna, repite márgenes y
        bordes de las tablas que siguen y sus cabeceras. Se cuenta de más:
        una cota grande solo hace que se mida de verdad más seguido."""
        maxlinea = 0.0
        b = self.doc.findBlock(t.firstPosition())
        while b.isValid() and b.position() <= t.lastPosition():
            tl = b.layout()
            for i in range(tl.lineCount()):
                maxlinea = max(maxlinea, tl.lineAt(i).height())
            b = b.next()
        margen = cabeceras = 0.0
        pila = [t]
        while pila:
            f = pila.pop()
            ff = f.format()
            margen += (ff.topMargin() + ff.bottomMargin()
                       + 2 * ff.border() + 2 * ff.padding())
            if hasattr(f, 'cellAt'):
                tf = f.format()
                margen += tf.cellSpacing() + 2 * tf.cellPadding()
                if tf.headerRowCount() and (f is t or not sin_cabeceras):
                    cabeceras += tf.headerRowCount() * (
                        2 * maxlinea + 2 * tf.cellPadding() + 10)
            pila.extend(f.childFrames())
        return 2 * maxlinea + 2 * margen + cabeceras + 20


def _evitar_cortes(doc: QTextDocument, alto_pagina: float) -> int:
    """Salta de página delante de cada ACU/tabla marcada que quedaría partida
    (si cabe en una hoja), de cada título que quedaría solo al pie (con la
    fila que lo sigue) y de cada encabezado `<h2>` sin lo que encabeza.
    Lo que no cabe en una hoja se deja partir: un salto no lo arregla y
    dejaría una hoja casi en blanco. Devuelve cuántos saltos insertó.

    Las reglas se deciden en orden, cada una medida con los saltos de las
    anteriores ya puestos. Hacerlo así, literal, costaba una maquetación
    entera por salto (57 s el Reporte Completo del seed); ver
    `_decidir_cortes` para cómo se llega al mismo resultado más rápido."""
    from PySide6.QtGui import QTextFormat
    lay = doc.documentLayout()
    raiz = doc.rootFrame()
    lh = alto_pagina
    MIN_SIGUE = 40      # px de lo que encabeza un título que deben acompañarlo

    def alto_fila(tabla, r):
        # El arriba de la fila es el de su celda más alta, no solo el de la
        # primera: si una celda ya pasó a la hoja siguiente, la fila sigue
        # empezando en la anterior.
        top = bot = None
        for c in range(tabla.columns()):
            cel = tabla.cellAt(r, c)
            a = lay.blockBoundingRect(doc.findBlock(cel.firstPosition())).top()
            z = lay.blockBoundingRect(doc.findBlock(cel.lastPosition())).bottom()
            top = a if top is None else min(top, a)
            bot = z if bot is None else max(bot, z)
        return top, bot

    # Cada salto devuelve cómo deshacerlo (los formatos de antes, tal cual).
    def saltar_bloque(cursor):
        viejo = cursor.blockFormat()
        bf = cursor.blockFormat()
        bf.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore)
        cursor.setBlockFormat(bf)
        return lambda: cursor.setBlockFormat(viejo)

    def saltar_fila(tabla, r):
        # El salto va en la primera celda (Ítem+Descripción). Qt mueve SOLO
        # esa celda a la hoja siguiente; las demás (el monto del título) se
        # quedaban arriba, al pie de la hoja anterior. Alineadas abajo, bajan
        # con ella: la fila se ve entera en la hoja nueva. (Poner el salto en
        # todas las celdas tampoco sirve: Qt baja la fila entera y luego
        # vuelve a saltar, dejando una hoja casi en blanco.)
        deshacer = [saltar_bloque(tabla.cellAt(r, 0).firstCursorPosition())]
        filas_saltadas.add((tabla.firstPosition(), r))
        deshacer.append(lambda: filas_saltadas.discard((tabla.firstPosition(), r)))
        for c in range(1, tabla.columns()):
            cel = tabla.cellAt(r, c)
            if cel.column() != c:           # parte de una celda combinada
                continue
            viejo = cel.format().toTableCellFormat()
            cf = cel.format().toTableCellFormat()
            cf.setVerticalAlignment(QTextCharFormat.AlignBottom)
            cel.setFormat(cf)
            deshacer.append(lambda cel=cel, viejo=viejo: cel.setFormat(viejo))

        def deshacer_todo():
            for d in reversed(deshacer):
                d()
        return deshacer_todo

    def saltar_tabla(tabla):
        viejo = tabla.format()
        f = tabla.format()
        f.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore)
        tabla.setFormat(f)
        return lambda: tabla.setFormat(viejo)

    filas_saltadas = set()      # (tabla, fila) con `saltar_fila` puesto
    juntas = set()
    elementos = []      # primer nivel en orden: ('b', bloque) | ('t', tabla)
    it = raiz.begin()
    while not it.atEnd():
        fr = it.currentFrame()
        if fr is not None:
            if hasattr(fr, 'cellAt'):
                elementos.append(('t', fr))
                if _MARCA_JUNTO in _anclas_del_bloque(
                        doc.findBlock(fr.cellAt(0, 0).firstPosition())):
                    juntas.add(fr.firstPosition())
        else:
            b = it.currentBlock()
            if b.isValid():
                elementos.append(('b', b))
        it += 1

    # Una tabla que cabe entera no necesita repetir la cabecera de sus tablas
    # anidadas, y Qt la repetía igual al empujarla: la pintaba encima del
    # título de la partida.
    caben = [el for tipo, el in elementos
             if tipo == 't' and el.firstPosition() in juntas
             and lay.frameBoundingRect(el).height() < lh * 0.97]

    con_cabecera = [hija for el in caben for hija in el.childFrames()
                    if hasattr(hija, 'cellAt') and hija.format().headerRowCount()]

    def sin_cabeceras():
        for hija in con_cabecera:
            f = hija.format()
            f.setHeaderRowCount(0)
            hija.setFormat(f)

    med = _MedidorTablas(doc, [el for tipo, el in elementos if tipo == 't'])
    rect_tabla = med.exacta if _CORTES_LITERAL else med.rect

    reglas = []
    for k, (tipo, el) in enumerate(elementos):
        if tipo == 't' and el.firstPosition() in juntas:
            reglas.append(_Regla(el.firstPosition(), el.lastPosition(),
                                 lambda t=el: rect_tabla(t),
                                 lambda t=el: saltar_tabla(t), tabla=el))
        elif tipo == 'b' and el.blockFormat().headingLevel() > 0:
            sig = next((e for e in elementos[k + 1:]
                        if e[0] == 't' or e[1].text().strip()), None)
            if sig is None:
                continue

            def medir(b=el, s=sig):
                top = lay.blockBoundingRect(b).top()
                if s[0] == 't':
                    r_top, r_bot = rect_tabla(s[1])
                    r_alto = r_bot - r_top
                    alto = (r_alto if s[1].firstPosition() in juntas
                            and r_alto <= lh else MIN_SIGUE)
                    return top, r_top + min(r_alto, alto)
                return top, lay.blockBoundingRect(s[1]).bottom()
            if sig[0] == 'b':
                fin = sig[1].position()
            elif (sig[1].firstPosition() in juntas
                  or lay.frameBoundingRect(sig[1]).height() < 2 * MIN_SIGUE):
                fin = sig[1].lastPosition()
            else:
                # Solo cuenta el arriba de la tabla (y su alto, que con
                # saltos dentro solo crece): basta su primera celda.
                fin = sig[1].cellAt(0, 0).firstPosition()
            reglas.append(_Regla(
                el.position(), fin, medir,
                lambda b=el: saltar_bloque(QTextCursor(b)),
                titulo=el, sig=sig[1] if sig[0] == 't' else None))

    # Filas de título (con su racha de títulos seguidos) + la fila siguiente.
    titulos: dict = {}
    b = doc.begin()
    while b.isValid():
        if _MARCA_TITULO in _anclas_del_bloque(b):
            t = _tabla_de_raiz(doc, QTextCursor(b))
            if t is not None and t.firstPosition() not in juntas:
                titulos.setdefault(t.firstPosition(), (t, set()))[1].add(
                    _fila_de(t, b.position()))
        b = b.next()
    for t, filas in titulos.values():
        for r in sorted(filas):
            if r + 1 in filas or r + 1 >= t.rows():
                continue
            r0 = r
            while r0 - 1 in filas:
                r0 -= 1
            reglas.append(_Regla(
                t.cellAt(r0, 0).firstPosition(),
                t.cellAt(r + 1, t.columns() - 1).lastPosition(),
                lambda t=t, a=r0, z=r + 1: (alto_fila(t, a)[0], alto_fila(t, z)[1]),
                lambda t=t, a=r0: saltar_fila(t, a)))

    reglas.sort(key=lambda x: x.pos)
    if _CORTES_LITERAL:
        sin_cabeceras()
        saltos = 0
        for R in reglas:
            top, bot = R.medir()
            if bot - top < lh * 0.97 and int(top // lh) != int((bot - 1) // lh):
                R.aplicar()
                saltos += 1
    else:
        saltos = _decidir_cortes(doc, reglas, lh, med,
                                 sin_cabeceras if con_cabecera else None,
                                 {el.firstPosition() for el in caben},
                                 MIN_SIGUE)
    tablas = {el.firstPosition(): el for tipo, el in elementos if tipo == 't'}
    _bajar_celdas_rezagadas(
        doc, lh, [(tablas[p], r) for p, r in sorted(filas_saltadas)])
    return saltos


def _celdas_de_fila(tabla, r):
    for c in range(tabla.columns()):
        cel = tabla.cellAt(r, c)
        if cel.column() == c:           # no la parte de una celda combinada
            yield cel


def _primer_texto(doc, cel):
    """El primer bloque con texto de la celda (None si no tiene)."""
    b = doc.findBlock(cel.firstPosition())
    while b.isValid() and b.position() <= cel.lastPosition():
        if b.length() > 1:
            return b
        b = b.next()
    return None


def _bajar_celdas_rezagadas(doc: QTextDocument, lh: float, filas) -> int:
    """Baja a la hoja de su primera celda (la del salto) el texto de las
    demás celdas de cada fila de `filas` que quedó en la hoja anterior.
    Devuelve cuántas celdas bajó (0 si no hacía falta: el documento no se
    toca).

    `saltar_fila` confía en la alineación abajo para que el monto baje con
    el título, y así es hasta Qt 6.11. Qt 6.12 ya no corre una celda
    alineada abajo cuando su fila cruza de hoja: el monto se quedaba solo al
    pie de la hoja anterior (lo vio la prueba en Windows; aquí se reproduce
    con PySide6 6.12). Lo que sí respeta Qt: un bloque cuyo margen de arriba
    lo deja pasado el pie empieza arriba de la hoja siguiente, como el que
    lleva el salto. Pero Qt ignora el margen del PRIMER bloque de una celda:
    va delante un bloque vacío (sin él tampoco sirve un salto en la celda:
    con todas las celdas empezando en la hoja siguiente, Qt baja la fila
    entera y el salto vuelve a saltar). Con el margen justo (lo que falta
    para llegar adonde empieza la primera celda) la celda no crece más que
    la fila: nada de lo que sigue se mueve."""
    from PySide6.QtGui import QTextCursor as _Cursor
    lay = doc.documentLayout()
    pag = lambda y: int(y // lh)                                  # noqa: E731
    top = lambda b: lay.blockBoundingRect(b).top()                # noqa: E731

    def rezagadas():
        """[(celda, bloque de texto, dónde debe empezar)]"""
        out = []
        for t, r in filas:
            cels = list(_celdas_de_fila(t, r))
            meta = top(doc.findBlock(cels[0].firstPosition()))
            for cel in cels[1:]:
                b = _primer_texto(doc, cel)
                if b is not None and pag(top(b)) < pag(meta):
                    out.append((cel, b, meta))
        return out

    malas = rezagadas()
    if not malas:
        return 0
    edicion = _Cursor(doc)
    desde = min(cel.firstPosition() for cel, _, _ in malas)
    edicion.beginEditBlock()
    for cel, b, _ in malas:
        if b.position() == cel.firstPosition():
            cur = cel.firstCursorPosition()
            bf = cur.blockFormat()
            bf.setTopMargin(0)
            cur.insertBlock(bf, cur.charFormat())
    doc.markContentsDirty(desde, doc.characterCount() - desde)
    edicion.endEditBlock()
    # Ya con el bloque vacío delante (que corre el texto una línea), el
    # margen justo de cada uno.
    margenes = []
    for cel, _, meta in malas:
        b = _primer_texto(doc, cel)
        margenes.append((b, meta - top(b)))
    edicion.beginEditBlock()
    for b, falta in margenes:
        cur = _Cursor(b)
        bf = cur.blockFormat()
        bf.setTopMargin(bf.topMargin() + falta)
        cur.setBlockFormat(bf)
    doc.markContentsDirty(desde, doc.characterCount() - desde)
    edicion.endEditBlock()
    return len(malas)


class _Regla:
    """Una regla de `_evitar_cortes`. `medir() -> (arriba, abajo)` del bloque
    que no debe partirse; `aplicar()` pone el salto y devuelve cómo
    deshacerlo. `fin`: la última posición cuyo maquetado puede cambiar la
    medida (un salto más allá no la afecta). `tabla`: la tabla marcada que
    salta (reglas de ACU); `titulo`/`sig`: el encabezado y la tabla que lo
    sigue (reglas de `<h2>`)."""
    __slots__ = ('pos', 'fin', 'medir', 'aplicar', 'tabla', 'titulo', 'sig')

    def __init__(self, pos, fin, medir, aplicar, tabla=None, titulo=None,
                 sig=None):
        self.pos, self.fin, self.medir, self.aplicar = pos, fin, medir, aplicar
        self.tabla, self.titulo, self.sig = tabla, titulo, sig


def _decidir_cortes(doc, reglas, lh, med, sin_cabeceras, caben,
                    MIN_SIGUE) -> int:
    """Decide las reglas como si se fuera de una en una (cada una medida con
    los saltos de las anteriores puestos), con muchas menos maquetaciones.

    1. Plan: con la maquetación que ya está hecha (sin saltos) se simula el
       documento corriendo hacia abajo lo que sigue a cada salto, y se ponen
       de una vez los saltos de ACU que salen, en modo perezoso (Qt solo
       maqueta lo que se le pregunta).
    2. Verificación, regla por regla y en orden, con la maquetación real.
       Donde la simulación falló (Qt también estira lo que cruza una hoja,
       borra el alto del párrafo que sigue a una tabla que saltó…) se corrige
       esa regla y se vuelve a simular el resto desde ahí, aprendiendo el
       error. Corregir no invalida lo ya verificado: lo de antes no cambia.
       - Regla sin salto: se mide tal cual. Es la medida exacta salvo que un
         salto posterior caiga dentro de lo que mide (`fin`); entonces, o se
         acota (un `<h2>` y su ACU), o se quita ese salto y se mide.
       - Salto puesto: la regla se decidió sin él. Se sabe dónde empezaría
         la tabla (lo de antes no cambia) y su alto sin cortar (el de ahora,
         arriba de la hoja); cortada, Qt la estira menos que
         `_MedidorTablas.holgura`. Si con eso la decisión no queda segura,
         se quita el salto, se mide y se vuelve a poner si corresponde."""
    from PySide6.QtGui import QTextCursor as _Cursor
    pag = lambda y: int(y // lh)                                  # noqa: E731

    def corta(top, bot):
        return bot - top < lh * 0.97 and pag(top) != pag(bot - 1)

    n = len(reglas)
    stats = {'reglas': n, 'perezoso': med.perezoso, 'plan': 0, 'cambios': 0,
             'quitados': 0, 'replanes': 0}
    hechos = {}         # índice de regla -> deshacer()
    edicion = _Cursor(doc)
    perezoso_ya = []
    directo = False     # ver más abajo, tras el plan

    def cambiar(fn, pos):
        # En modo perezoso Qt rehace solo un tramo tras el cambio, y los
        # bloques de ese tramo que aún no había maquetado los deja sin
        # líneas (alto 0: se comían los espacios entre tablas). Marcar sucio
        # hasta el final, en la misma edición, los rehace enteros.
        stats['cambios'] += 1
        desde = max(0, pos - 1)
        edicion.beginEditBlock()
        try:
            if directo and stats['cambios'] == 1:
                # Sin plan, el primer cambio suele ser el único: Qt rehace
                # solo de ahí en adelante (en modo perezoso rehacía todo).
                # Si viene otro, ese pasa a modo perezoso.
                pass
            elif med.perezoso and not perezoso_ya:
                # Al primer cambio, a maquetación perezosa (antes no: si no
                # hay nada que cambiar, la maquetación entera que ya está
                # sirve). Como en `_a_perezoso`, marcando todo sucio.
                doc.setPageSize(doc.pageSize())
                perezoso_ya.append(True)
                desde = 0
            fn()
            doc.markContentsDirty(desde, doc.characterCount() - desde)
        finally:
            edicion.endEditBlock()

    def poner(j, y_luego=None):
        def fn():
            hechos[j] = reglas[j].aplicar()
            if y_luego is not None:
                y_luego()
        cambiar(fn, reglas[j].pos)

    def quitar(j, y_luego=None):
        stats['quitados'] += 1
        deshacer = hechos.pop(j)

        def fn():
            deshacer()
            if y_luego is not None:
                y_luego()
        cambiar(fn, reglas[j].pos)

    # Lo medido sin saltos (la maquetación de ahora está completa: medir es
    # barato), y por tabla de ACU su celda (arriba - posición) y su holgura.
    foto, celda, holgura, linea = [], {}, {}, {}
    if med.perezoso:
        for j, R in enumerate(reglas):
            foto.append(R.medir())
            if R.tabla is not None:
                celda[j] = med.celda.get(R.tabla.firstPosition(), 0.0)
                holgura[j] = med.holgura(R.tabla,
                                         R.tabla.firstPosition() in caben)
                linea[j] = med.primera_linea(R.tabla)
    # Lo que la simulación erra tras un salto (Qt borra el alto del párrafo
    # que sigue a la tabla que saltó, le quita lo que estiraba…): la mediana
    # de lo visto (casi siempre 0; el promedio corría todo lo que seguía).
    errores = []
    aprendido = [0.0]

    def simular(desde, d):
        """Saltos de ACU de `desde` en adelante, corriendo lo medido `d`."""
        plan = set()
        for i in range(desde, n):
            top, bot = foto[i]
            top, bot = top + d, bot + d
            if corta(top, bot):
                if reglas[i].tabla is not None:
                    plan.add(i)
                d += (pag(top) + 1) * lh + celda.get(i, 0.0) - top + aprendido[0]
        return plan

    def difiere(desde, d):
        """¿La simulación desde aquí contradice los saltos puestos antes del
        próximo salto (el que se puede prever bien)?"""
        for i in range(desde, n):
            top, bot = foto[i]
            si = corta(top + d, bot + d) and reglas[i].tabla is not None
            if si != (i in hechos):
                return True
            if si or corta(top + d, bot + d):
                return False
        return False

    def replanear(desde, d, antes=None):
        """Rehace los saltos de ACU de `desde` en adelante (si el documento
        está corrido `d` respecto de lo medido sin saltos), en un solo cambio
        junto con `antes` (la regla `desde - 1`: poner o quitar su salto)."""
        if not med.perezoso:
            if antes is not None:
                antes(None)
            return
        nuevo = simular(desde, d)
        sacar = sorted((a for a in hechos if a >= desde and a not in nuevo),
                       reverse=True)
        meter = sorted(a for a in nuevo if a not in hechos)
        if sacar or meter:
            stats['replanes'] += 1
        elif antes is None:
            return

        def fn():
            for a in sacar:
                hechos.pop(a)()
            for a in meter:
                hechos[a] = reglas[a].aplicar()
        if antes is None:
            cambiar(fn, reglas[min(sacar + meter)].pos)
        else:
            antes(fn)

    def corrido(j, top):
        """Cuánto está corrida la regla j (en `top`) respecto de la foto."""
        return top - foto[j][0] if med.perezoso else 0.0

    def tras_poner(j, top):
        """`d` previsto tras el salto de la regla j, que estaba en `top`."""
        if not med.perezoso:
            return 0.0
        return ((pag(top) + 1) * lh + celda.get(j, 0.0) - foto[j][0]
                + aprendido[0])

    plan = simular(0, 0.0) if med.perezoso else set()
    stats['plan'] = len(plan)
    directo = not plan and sin_cabeceras is None

    def poner_plan():
        if sin_cabeceras is not None:
            sin_cabeceras()
        for j in sorted(plan):
            hechos[j] = reglas[j].aplicar()
    if plan or sin_cabeceras is not None:
        cambiar(poner_plan, 0)

    def sin_salto(j):
        """(arriba, alto mínimo, alto máximo) de la tabla de la regla j, ya
        con su salto, si no lo tuviera; None si no se puede acotar."""
        t = reglas[j].tabla
        top_c, bot_c = med.rect(t)
        alto = bot_c - top_c
        if pag(bot_c - 1) != pag(top_c):
            return None                 # ni arriba de la hoja entra sin cortar
        y = med.y_antes(t)
        if y is None:
            return None
        top_u = y + top_c - pag(top_c) * lh
        borde = (pag(y) + 1) * lh
        if top_u + alto <= borde:
            return top_u, alto, alto    # entera antes del corte: sin estirar
        primera = linea[j] if linea[j] is not None else holgura[j]
        if top_u + primera + 1 >= borde:
            return None                 # su primera fila pudo pasar entera
        return top_u, alto, alto + holgura[j]

    def acotar(cruza, entra, lo, hi):
        """`cruza` y `entra` son monótonas en el alto: ¿corta para todo alto
        en [lo, hi]? True/False, o None si depende."""
        if cruza(lo) and entra(hi):
            return True
        if not cruza(hi) or not entra(lo):
            return False
        return None

    def decide_tabla_puesta(j):
        """(¿corta sin el salto?, dónde empezaría sin él), o (None, None)."""
        su = sin_salto(j)
        if su is None:
            return None, None
        top_u, lo, hi = su
        return acotar(lambda s: pag(top_u) != pag(top_u + s - 1),
                      lambda s: s < lh * 0.97, lo, hi), top_u

    def decide_titulo(i, j):
        """La regla `<h2>` i, con la tabla que encabeza (regla j) saltada."""
        su = sin_salto(j)
        if su is None:
            return None
        top_u, lo, hi = su
        top_h = med.lay.blockBoundingRect(reglas[i].titulo).top()
        if hi <= lh:                    # alto = el de la tabla entera
            return acotar(lambda s: pag(top_h) != pag(top_u + s - 1),
                          lambda s: top_u + s - top_h < lh * 0.97, lo, hi)
        if lo > lh:
            return corta(top_h, top_u + MIN_SIGUE)
        return None

    # Cada corrección va en un solo cambio con el replan de lo que sigue (el
    # replan solo adivina: lo que adivine mal se corrige al verificarlo).
    tras_salto = None   # regla de ACU que saltó justo antes (para aprender)
    for j in range(n):
        R = reglas[j]
        if j in hechos:
            v, top_u = decide_tabla_puesta(j)
            if v is None:
                quitar(j)
                top, bot = R.medir()
                v = corta(top, bot)
                if v:
                    replanear(j + 1, tras_poner(j, top),
                              lambda fn, j=j: poner(j, fn))
                else:
                    replanear(j + 1, corrido(j, top))
            elif not v:
                replanear(j + 1, corrido(j, top_u),
                          lambda fn, j=j: quitar(j, fn))
            tras_salto = j if v else None
            continue
        dentro = sorted(a for a in hechos if a > j and reglas[a].pos <= R.fin)
        v = None
        if (len(dentro) == 1 and R.sig is not None
                and reglas[dentro[0]].tabla is not None
                and reglas[dentro[0]].pos == R.sig.firstPosition()):
            v = decide_titulo(j, dentro[0])
            top = None
        if v is None:
            for a in reversed(dentro):
                quitar(a)
            top, bot = R.medir()
            v = corta(top, bot)
            if med.perezoso and tras_salto is not None:
                # Cuánto corrió lo que sigue al salto, de más o de menos.
                k = tras_salto
                errores.append(top - foto[j][0]
                               - (reglas[k].medir()[0] - foto[k][0]))
                aprendido[0] = sorted(errores)[len(errores) // 2]
            tras_salto = None
            if med.perezoso and not v and difiere(j + 1, top - foto[j][0]):
                replanear(j + 1, top - foto[j][0])
        if v:
            if top is None:
                top = R.medir()[0]
            replanear(j + 1, tras_poner(j, top),
                      lambda fn, j=j: poner(j, fn))
            tras_salto = j if R.tabla is not None else None

    stats['saltos'] = len(hechos)
    stats['exactas'] = med.exactas
    _ULTIMOS_CORTES.clear()
    _ULTIMOS_CORTES.update(stats)
    return len(hechos)


# ── Paginación por bloques (ACU y metrados) ─────────────────────────────────
# `_evitar_cortes` decide los saltos sobre el documento ya maquetado y cada
# salto obliga a Qt a maquetar de nuevo todo lo que sigue: en los ACU eso
# costaba más que el resto del reporte (3.2.6: 2,0 s; 3.2.4: 1,16 s).
#
# Aquí cada ACU (o planilla de metrados), con lo que lo sigue hasta el
# próximo, es un documento aparte («trozo») que se maqueta ya en su lugar
# definitivo: delante lleva unos bloques vacíos que dejan a Qt exactamente
# como lo dejaría lo anterior del reporte (la misma `y` y el mismo pie de
# hoja; ver `_Trozos._prefijo`). Así Qt hace las mismas cuentas que en el
# documento entero: las medidas son las del reporte y cada hoja se dibuja con
# las mismas coordenadas, sin corrimientos (el PDF guarda los números con 9
# cifras: un trozo corrido escribiría otros redondeos y `pdftotext` armaría
# distinto algunas líneas).
#
# Las reglas de `_evitar_cortes` se aplican en el mismo orden y con las mismas
# medidas (literal): la tabla que quedaría partida se vuelve a maquetar en la
# hoja siguiente, y el título que quedaría solo al pie salta con ella. Cada
# tabla se maqueta una vez (dos si salta): el costo crece en línea con el
# reporte. Lo que no se sabe repetir con certeza devuelve None y va el camino
# de siempre (`_evitar_cortes`).

#: Reportes que se paginan por bloques (ver `_PdfRenderer.por_bloques`).
_TIPOS_POR_BLOQUES = frozenset({'acus', 'metrados', 'metrados_acero'})

#: En False, siempre el camino de siempre (para comparar en los tests).
_POR_BLOQUES = True

_Q = 64                     # QFixed: Qt mide en 1/64 de px
_MIN_SIGUE = 40             # como en `_evitar_cortes`
_RE_JUNTA_HTML = re.compile(r'<table class="(?:acu-wrap|totales)"')
_RE_ETIQUETA_TROZO = re.compile(
    r'<table\b|</table>|<h[1-6]\b|<thead\b[^>]*>(.*?)</thead>', re.S)


class _NoPorBloques(Exception):
    """Algo que la paginación por bloques no sabe repetir con certeza."""


def _q(v: float) -> int:
    return round(v * _Q)


def _pie_tras_marco(y: int, ph: int) -> int:
    """El pie de hoja que Qt pone tras una tabla que acaba en `y` (1/64 px):
    `(currentPage() + 1) · pageHeight`, con `currentPage()` =
    `(y / pageHeight).truncate()` en QFixed, cuya división REDONDEA a 1/64:
    a menos de ph/128 (~7 px en A4) del pie ya cuenta la hoja siguiente."""
    return ((((y << 6) + (ph >> 1)) // ph >> 6) + 1) * ph


class _Flujo:
    """`QTextLayoutStruct` del marco raíz: la `y` y el pie de la hoja en
    curso, en 1/64 de px. El margen del documento es 0."""
    __slots__ = ('ph', 'y', 'pie')

    def __init__(self, ph: int, y: int = 0, pie: int | None = None):
        self.ph, self.y, self.pie = ph, y, ph if pie is None else pie

    def copia(self):
        return _Flujo(self.ph, self.y, self.pie)

    def nueva_hoja(self):                   # QTextLayoutStruct::newPage
        self.pie += self.ph
        self.y = max(self.y, self.pie - self.ph)


class _Bloque:
    """Un bloque del marco raíz de un trozo, con sus renglones (1/64 px)."""
    __slots__ = ('b', 'tipo', 'salto_antes', 'salto_despues', 'tras_bloque',
                 'margen', 'pos', 'lineas', 'titulo', 'texto')


def _bloques_de_trozo(doc, desde: int) -> list:
    """Los bloques del marco raíz de `doc` a partir del número de bloque
    `desde` (lo que sigue a la tabla del trozo). Tras la tabla no puede
    haber otro marco."""
    import math
    from PySide6.QtGui import QTextBlockFormat, QTextFormat
    antes = QTextFormat.PageBreak_AlwaysBefore
    despues = QTextFormat.PageBreak_AlwaysAfter
    regla = QTextFormat.BlockTrailingHorizontalRulerWidth
    fondo = QTextFormat.BackgroundBrush
    tabla = None
    for fr in doc.rootFrame().childFrames():
        if fr.lastPosition() < doc.findBlockByNumber(desde).position():
            tabla = fr
        else:
            raise _NoPorBloques('marco tras la tabla')
    out = []
    b = doc.findBlockByNumber(desde)
    prev = None
    while b.isValid():
        bf = b.blockFormat()
        pol = bf.pageBreakPolicy()
        e = _Bloque()
        e.b = b
        e.salto_antes, e.salto_despues = bool(pol & antes), bool(pol & despues)
        con_fondo = bf.hasProperty(regla) or bf.hasProperty(fondo)
        tras_tabla = (prev is None and tabla is not None
                      and tabla.lastPosition() == b.position() - 1)
        if b.length() == 1 and tras_tabla:
            e.tipo = 'HD'               # el vacío que Qt esconde tras la tabla
            if con_fondo or e.salto_antes or e.salto_despues:
                raise _NoPorBloques('bloque escondido con formato')
        elif tras_tabla and b.text()[:1] == '\u2028':
            raise _NoPorBloques('separador de línea tras tabla')
        else:
            e.tipo = 'B'
            if bf.lineHeightType() in (QTextBlockFormat.FixedHeight,
                                       QTextBlockFormat.MinimumHeight):
                raise _NoPorBloques('alto de renglón fijo')
        e.tras_bloque = prev is not None or tabla is None and b.blockNumber() > 0
        tl = b.layout()
        e.pos = _q(tl.position().y())
        e.titulo = bf.headingLevel() > 0
        e.texto = b.text()
        e.lineas = []
        for i in range(tl.lineCount()):
            ln = tl.lineAt(i)
            crudo = math.ceil(ln.ascent() + ln.descent() + ln.leading())
            e.lineas.append((_q(ln.y()), _q(ln.height()),
                             int(bf.lineHeight(crudo, 1) * _Q),
                             int(bf.lineHeight(ln.height(), 1) * _Q)))
        out.append(e)
        prev = b
        b = b.next()
    return out


def _bloque_en(e, st: _Flujo):
    """Coloca el bloque `e` en el flujo (`layoutFlow` + `layoutBlock`).
    Devuelve (posición, [y de cada renglón])."""
    if e.salto_antes:
        st.nueva_hoja()
    y0, pie0 = st.y, st.pie
    if e.tras_bloque:
        st.y += e.margen
    pos = st.y
    ys = []
    fondo = None
    for _ry, alto, avance, abajo in e.lineas:
        while st.y + alto > st.pie and st.ph >= alto:
            st.nueva_hoja()
        ys.append(st.y)
        fondo = st.y + abajo
        st.y += avance
    if fondo is not None:
        st.y = max(st.y, fondo)
    if e.tipo == 'HD':
        st.y, st.pie = y0, pie0
    elif e.salto_despues:
        st.nueva_hoja()
    return pos, ys


def _seguir_bloques(els: list, st: _Flujo):
    """Repite el flujo de los bloques de un trozo y exige que cada bloque y
    cada renglón caiga donde lo puso Qt: así se conoce el pie de hoja con
    que sigue el reporte (Qt no lo dice)."""
    for e in els:
        entrada = st.copia()
        if e.salto_antes:
            entrada.nueva_hoja()
        e.margen = e.pos - entrada.y if e.tras_bloque else 0
        if e.margen < 0:
            raise _NoPorBloques('margen negativo')
        pos, ys = _bloque_en(e, st)
        if e.tipo == 'HD':
            continue                # Qt lo pone sobre el borde de la tabla
        if pos != e.pos or ys != [e.pos + ry for ry, *_ in e.lineas]:
            raise _NoPorBloques('el flujo no cuadra')


def _trozos_html(html: str):
    """(cabeza, [trozos], cola) del HTML del cuerpo: el primer trozo es lo
    que va antes de la primera tabla junta; cada uno de los demás empieza en
    una tabla junta y sigue hasta la próxima."""
    i = html.index('<body>') + len('<body>')
    j = html.rindex('</body>')
    cuerpo = html[i:j]
    inicios = [m.start() for m in _RE_JUNTA_HTML.finditer(cuerpo)]
    if not inicios:
        raise _NoPorBloques('sin tablas juntas')
    trozos = [cuerpo[:inicios[0]]] + [
        cuerpo[a:z] for a, z in zip(inicios, inicios[1:] + [len(cuerpo)])]
    return html[:i], trozos, html[j:]


def _preparar_trozo(html: str, sin_cabeceras: bool, titulos: set):
    """El HTML del trozo con lo que le hace `_evitar_cortes`: sin la cabecera
    de las tablas anidadas en la tabla junta (si cabe en una hoja) y con un
    salto delante de los títulos `<hN>` de primer nivel cuyo número (en el
    trozo) está en `titulos`. Devuelve (html, filas de cabecera quitadas)."""
    out, pos, nivel, n_titulo, quitadas = [], 0, 0, 0, []
    for m in _RE_ETIQUETA_TROZO.finditer(html):
        g = m.group(0)
        if g.startswith('<table'):
            nivel += 1
        elif g.startswith('</table'):
            nivel -= 1
        elif g.startswith('<h'):
            if nivel == 0:
                if n_titulo in titulos:
                    if 'style' in html[m.end():html.index('>', m.end())]:
                        raise _NoPorBloques('título con estilo propio')
                    out.append(html[pos:m.end()])
                    out.append(' style="page-break-before:always"')
                    pos = m.end()
                n_titulo += 1
        elif nivel == 2 and sin_cabeceras:
            out.append(html[pos:m.start()])
            out.append(m.group(1))
            pos = m.end()
            quitadas.append(m.group(1).count('<tr'))
    out.append(html[pos:])
    if any(t >= n_titulo for t in titulos):
        raise _NoPorBloques('título que no está')
    return ''.join(out), quitadas


class _Armado:
    """Un trozo maquetado en su lugar: el documento, su tabla, la `y` donde
    empieza lo que se dibuja y el flujo con que sigue el reporte."""
    __slots__ = ('doc', 'tabla', 'pos', 'inicio', 'fin', 'desde', 'entrada', 'st',
                 'bloques', 'cabe', 'quitadas', 'titulos', 'rect')


class _Trozos:
    """Arma cada trozo como documento aparte, en su lugar del reporte."""

    def __init__(self, cabeza: str, cola: str, css: str, lw: float, lh: float):
        self.cabeza, self.cola, self.css = cabeza, cola, css
        self.lw, self.lh = lw, lh
        self.ph = int(lh * _Q)
        self.maquetados = 0
        self.atrasados = 0          # trozos con el pie atrasado (tests)

    def _doc(self):
        d = documento_pdf()
        d.setDefaultStyleSheet(self.css)
        d.setDocumentMargin(0)
        d.setPageSize(QSizeF(self.lw, self.lh))
        # Con el documento ya maquetado (vacío), insertar el HTML lo maqueta
        # de una sola pasada. Tras `setHtml` Qt maqueta por tramos y, con
        # hojas, rehace cada tramo dos veces (~el doble de tiempo).
        d.documentLayout().documentSize()
        return d

    def _prefijo(self, c, st: _Flujo):
        """Bloques vacíos que dejan el flujo en `st` (la `y` y el pie de hoja
        que deja lo anterior del reporte) justo delante de la tabla. El
        último es el vacío que Qt esconde ante una tabla: salta a `st.y` sin
        tocar el pie. Devuelve la `y` donde Qt debe dejar ese último."""
        from PySide6.QtGui import QTextBlockFormat, QTextFormat
        ph, pos = self.ph, st.y
        hoja = pos // ph
        fijo = QTextBlockFormat()
        fijo.setLineHeight(1.0, QTextBlockFormat.FixedHeight.value)

        def hasta_hoja_anterior():
            # Un renglón de 1 px arriba del documento y, si hace falta, otro
            # en la hoja anterior a la de la tabla (el margen lo lleva allí:
            # Qt empuja el renglón hoja por hoja y deja el pie en esa hoja).
            # Devuelve dónde acaba el último.
            c.setBlockFormat(fijo)
            if hoja < 2:
                return _Q
            bf = QTextBlockFormat(fijo)
            bf.setTopMargin(((hoja - 1) * ph + 9 * _Q) / _Q)
            c.insertBlock(bf)
            return (hoja - 1) * ph + 11 * _Q

        oculto = QTextBlockFormat()
        if st.pie == (hoja + 1) * ph:
            if hoja == 0:
                oculto.setTopMargin(pos / _Q)
                c.setBlockFormat(oculto)
                return pos, False
            hasta_hoja_anterior()
            oculto.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore)
            oculto.setTopMargin((pos - hoja * ph) / _Q)
            c.insertBlock(oculto)
            return pos, True
        if st.pie == hoja * ph and hoja >= 1:
            # Pie atrasado (un margen pasó la `y` del pie sin hoja nueva).
            self.atrasados += 1
            fin = hasta_hoja_anterior()
            oculto.setTopMargin((pos - fin) / _Q)
            c.insertBlock(oculto)
            return pos, True
        # Pie adelantado (`_pie_tras_marco`) justo antes de una tabla: no pasa
        # en ACU ni metrados (entre tabla y tabla hay un renglón).
        raise _NoPorBloques('pie de hoja que no se sabe repetir')

    def armar(self, k: int, html: str, st: _Flujo, cabe: bool = True,
              titulos: frozenset = frozenset()) -> _Armado:
        """Maqueta el trozo `k` (0: lo de antes de la primera tabla) con el
        flujo `st` de lo anterior. `cabe`: la tabla junta cabe en una hoja
        (sus anidadas van sin cabecera, como las deja `_evitar_cortes`)."""
        from PySide6.QtGui import QTextCursor as _C
        html, quitadas = _preparar_trozo(html, k > 0 and cabe, titulos)
        d = self._doc()
        c = _C(d)
        c.beginEditBlock()
        if k:
            y_oculto, con_previo = self._prefijo(c, st)
        elif st.y or st.pie != self.ph:
            raise _NoPorBloques('el principio no está arriba')
        c.insertHtml(self.cabeza + html + self.cola)
        c.endEditBlock()
        self.maquetados += 1
        _ajustar_montos(d)
        lay = d.documentLayout()
        a = _Armado()
        a.doc, a.cabe, a.quitadas, a.titulos = d, cabe, quitadas, titulos
        a.entrada = st.copia()
        if not k:
            a.tabla, a.pos, a.inicio, a.desde, a.rect = None, 0, 0, 0, None
            a.fin = 0
            a.bloques = _bloques_de_trozo(d, 0)
            a.st = st.copia()
            _seguir_bloques(a.bloques, a.st)
            return a
        tablas = [fr for fr in d.rootFrame().childFrames()
                  if _MARCA_JUNTO in _anclas_del_bloque(
                      d.findBlock(fr.cellAt(0, 0).firstPosition()))]
        if len(tablas) != 1 or not hasattr(tablas[0], 'cellAt'):
            raise _NoPorBloques('trozo sin su tabla')
        t = tablas[0]
        oculto = d.findBlock(t.firstPosition() - 1)
        if con_previo and _q(oculto.layout().position().y()) != y_oculto:
            raise _NoPorBloques('el prefijo no cuadra')
        hd = d.findBlock(t.lastPosition() + 1)
        if not hd.isValid() or hd.length() != 1:
            raise _NoPorBloques('tabla sin el vacío de después')
        r = lay.frameBoundingRect(t)
        fin = _q(hd.layout().position().y() + hd.layout().boundingRect().height())
        inicio = fin - _q(r.height())
        # Qt puede pasar la tabla entera a la hoja siguiente: también lo
        # haría en el documento entero.
        if inicio != st.y and inicio != (st.y // self.ph + 1) * self.ph:
            raise _NoPorBloques('la tabla no quedó en su lugar')
        a.tabla, a.pos, a.inicio, a.rect = t, st.y, inicio, (r.top(), r.bottom())
        a.fin = fin
        a.desde = hd.blockNumber()
        a.st = _Flujo(self.ph, fin, _pie_tras_marco(fin, self.ph))
        a.bloques = _bloques_de_trozo(d, a.desde)
        _seguir_bloques(a.bloques, a.st)
        return a

    def holgura(self, a: _Armado) -> float:
        """`_MedidorTablas.holgura(t, False)` de la tabla con todas sus
        cabeceras (las quitadas cuentan como en el documento entero)."""
        med = _MedidorTablas.__new__(_MedidorTablas)
        med.doc, med.lay = a.doc, a.doc.documentLayout()
        h = med.holgura(a.tabla, False)
        if a.quitadas:
            maxlinea = 0.0
            b = a.doc.findBlock(a.tabla.firstPosition())
            while b.isValid() and b.position() <= a.tabla.lastPosition():
                tl = b.layout()
                for i in range(tl.lineCount()):
                    maxlinea = max(maxlinea, tl.lineAt(i).height())
                b = b.next()
            pads = [h2.format().cellPadding() for h2 in a.tabla.childFrames()
                    if hasattr(h2, 'cellAt')]
            pad = max(pads) if pads else 0.0
            h += sum(f * (2 * maxlinea + 2 * pad + 10) for f in a.quitadas)
        return h


class _CuerpoPorBloques:
    """El cuerpo paginado: `pageCount()` y cada hoja dibujada con los
    documentos de los trozos que caen en ella. Lo dibuja
    `_PdfRenderer._dibujar_hojas`."""

    def __init__(self, trozos, paginas: int, subs: dict):
        self.trozos = trozos        # [(doc, desde px, hasta px)]
        self.paginas = paginas
        self.subs = subs

    def pageCount(self) -> int:
        return self.paginas

    def dibujar_hoja(self, painter, g: int, lw: float, lh: float):
        """Como `doc.drawContents(painter, QRectF(0, g·lh, lw, lh))` del
        documento entero, con el painter ya corrido −g·lh: cada trozo está
        maquetado en su lugar del reporte."""
        arriba, abajo = g * lh, (g + 1) * lh
        hoja = QRectF(0, arriba, lw, lh)
        for doc, y0, y1 in self.trozos:
            if y1 >= arriba - 1 and y0 <= abajo + 1:
                doc.drawContents(painter, hoja)


def _corta_px(top: float, bot: float, lh: float) -> bool:
    """La regla de `_evitar_cortes`, con las mismas cuentas en px."""
    return bot - top < lh * 0.97 and int(top // lh) != int((bot - 1) // lh)


def _paginar_por_bloques(html: str, css: str, lw: float,
                         lh: float) -> _CuerpoPorBloques:
    """Decide los saltos como `_evitar_cortes` (literal: regla por regla, en
    orden, cada una medida con los saltos de las anteriores) maquetando cada
    trozo en su lugar, y arma el cuerpo."""
    import math
    from urllib.parse import unquote
    cabeza, htmls, cola = _trozos_html(html)
    # El CSS de la cabeza es el mismo que el de `setDefaultStyleSheet`: dos
    # veces da lo mismo y leerlo en cada trozo costaba ~13 % del reporte.
    i, j = cabeza.find('<style>'), cabeza.find('</style>')
    if 0 <= i < j and cabeza[i + 7:j].strip() == css.strip():
        cabeza = cabeza[:i] + cabeza[j + 8:]
    T = _Trozos(cabeza, cola, css, lw, lh)
    saltos = 0

    ph = T.ph
    zona = 40 * _Q
    naturales = {}          # k → alto natural (px), con cabeceras, de la tabla k

    def armar(k, st, cabe=True, titulos=frozenset()):
        a = T.armar(k, htmls[k], st, cabe, titulos)
        if a.tabla is not None and not cabe and a.inicio == st.y:
            top, bot = a.rect
            # Lejos del pie Qt no la toca: ese es su alto natural.
            if _q(bot) + zona <= (a.inicio // ph + 1) * ph:
                naturales[k] = bot - top
        return a

    def cabe_en_hoja(a):
        """True/False: la tabla cabe en una hoja según `_evitar_cortes`, que
        mira su alto en el documento sin saltos. Casi siempre basta acotarlo:
        el alto aquí y lo que Qt puede estirarla al partirla. None: hay que
        mirarlo en el documento sin saltos (`x_alto`)."""
        top, bot = a.rect
        alto = bot - top
        partida = int((a.inicio / _Q) // lh) != int((bot - 1) // lh)
        if alto + T.holgura(a) < lh * 0.97:     # estirada o no, el natural
            return True                          # no es más alto
        if alto >= lh * 0.97 and (not partida
                                  or alto - T.holgura(a) >= lh * 0.97):
            return False
        return None

    # El documento sin saltos, hasta donde haga falta: el flujo al empezar
    # cada trozo, con las tablas en su alto natural salvo las que allí
    # quedan cerca del pie (esas se maquetan en su lugar, con cabeceras).
    x_flujo = {}

    def x_bloques(a, st):
        titulos = [e for e in a.bloques if e.titulo]
        for e in a.bloques:
            puesto = e.titulo and titulos.index(e) in a.titulos
            if puesto:
                e.salto_antes = False
            try:
                _bloque_en(e, st)
            finally:
                if puesto:
                    e.salto_antes = True

    def x_tabla(k, st):
        """Pone la tabla del trozo k en `st` (documento sin saltos) y
        devuelve su alto allí."""
        alto = naturales.get(k)
        if (alto is not None and st.pie == (st.y // ph + 1) * ph
                and st.y + _q(alto) + zona <= st.pie):
            st.y += _q(alto)
        else:
            m = T.armar(k, htmls[k], st, False)
            alto = m.rect[1] - m.rect[0]
            st.y = m.fin
        st.pie = _pie_tras_marco(st.y, ph)
        return alto

    def x_alto(k):
        if not x_flujo:
            st = _Flujo(ph)
            x_bloques(armados[0], st)
            x_flujo[1] = st
        for j in range(max(x_flujo), k):
            st = x_flujo[j].copia()
            x_tabla(j, st)
            x_bloques(armados[j], st)
            x_flujo[j + 1] = st
        return x_tabla(k, x_flujo[k].copia())

    def regla_tabla(k, st, crudo=None):
        """El trozo k (k ≥ 1) con la regla de su tabla: si quedaría partida y
        cabe en una hoja, salta a la siguiente. Se mide como la mide
        `_evitar_cortes`: sin la cabecera de las anidadas solo si cabe."""
        nonlocal saltos
        a = crudo if crudo is not None else armar(k, st)
        salta = _corta_px(*a.rect, lh)
        if salta:
            sig = st.copia()
            sig.nueva_hoja()
            a = armar(k, sig)
        # Cabe o no es del documento sin saltos: da igual dónde se mire.
        cabe = cabe_en_hoja(a)
        if cabe is None:
            cabe = x_alto(k) < lh * 0.97
        if not cabe:
            # Alta: conserva sus cabeceras y con ellas se mide.
            a = armar(k, st, False)
            salta = _corta_px(*a.rect, lh)
            if salta:
                sig = st.copia()
                sig.nueva_hoja()
                a = armar(k, sig, False)
        saltos += salta
        return a

    armados = []
    a = armar(0, _Flujo(ph))
    k = 0
    crudo = None                    # el trozo k+1 sin salto, ya armado
    while True:
        # Reglas de los títulos del trozo k, en orden; el que no tiene nada
        # con texto detrás se mide con la tabla del trozo k+1.
        n = 0
        while True:
            titulos = [e for e in a.bloques if e.titulo]
            if n >= len(titulos):
                break
            if n in a.titulos:
                n += 1
                continue
            e = titulos[n]
            lay = a.doc.documentLayout()
            i = a.bloques.index(e)
            sig = next((x for x in a.bloques[i + 1:] if x.texto.strip()), None)
            top = lay.blockBoundingRect(e.b).top()
            if sig is not None:
                bot = lay.blockBoundingRect(sig.b).bottom()
            elif k + 1 < len(htmls):
                if crudo is None:
                    crudo = armar(k + 1, a.st)
                r_top, r_bot = crudo.rect
                r_alto = r_bot - r_top
                bot = r_top + min(r_alto, r_alto if r_alto <= lh else _MIN_SIGUE)
            else:
                n += 1
                continue
            if _corta_px(top, bot, lh):
                saltos += 1
                a = armar(k, a.entrada, a.cabe, a.titulos | {n})
                crudo = None
            n += 1
        armados.append(a)
        if k + 1 >= len(htmls):
            break
        k += 1
        a = regla_tabla(k, a.st, crudo)
        crudo = None

    fin = a.st.y
    raiz = a.doc.documentLayout().frameBoundingRect(a.doc.rootFrame())
    if _q(raiz.height()) != fin:
        raise _NoPorBloques('el final no cuadra')
    paginas = max(1, math.ceil((fin / _Q) / lh))
    trozos, marcas = [], []
    for a in armados:
        trozos.append((a.doc, a.pos / _Q - 1, a.st.y / _Q + 1))
        lay = a.doc.documentLayout()
        b = (a.doc.findBlock(a.tabla.firstPosition()) if a.tabla is not None
             else a.doc.begin())
        while b.isValid():
            for an in _anclas_del_bloque(b):
                if an.startswith(_PREFIJO_SUB):
                    marcas.append((lay.blockBoundingRect(b).top(),
                                   unquote(an[len(_PREFIJO_SUB):])))
            b = b.next()
    _ULTIMOS_CORTES.clear()
    _ULTIMOS_CORTES.update({'por_bloques': True, 'saltos': saltos,
                            'trozos': len(armados),
                            'maquetados': T.maquetados,
                            'pie_atrasado': T.atrasados})
    return _CuerpoPorBloques(trozos, paginas,
                             _subs_de_marcas(marcas, lh, paginas))


class _PdfRenderer:
    """Renderiza HTML a PDF con encabezado y pie de página dibujados con QPainter."""

    # Mapa de tamaños de papel (pulgadas, ancho × alto en retrato)
    PAPER_SIZES_IN = {
        'A4':      (8.27, 11.69),
        'A3':      (11.69, 16.54),
        'A2':      (16.54, 23.39),
        'A1':      (23.39, 33.11),
        'A0':      (33.11, 46.81),
        'Letter':  (8.5,  11.0),
        'Tabloid': (11.0, 17.0),
    }

    # Distancia de las franjas de imagen al borde del papel (con los márgenes
    # por defecto): la misma a la que empieza el encabezado de texto.
    _FRANJA_BORDE = 14

    def __init__(self, proyecto: dict, titulo_reporte: str, *, with_cover: bool = True,
                  paper: str = 'A4', orient: str = 'portrait',
                  pie_offset: int = 0, pie_total: int | None = None):
        self.proyecto = proyecto
        self.titulo = titulo_reporte
        self.with_cover = with_cover
        self.formato = get_formato(proyecto.get('id') if proyecto else None)
        self._tema = self.formato.get('_tema') or {}
        self.paper = paper if paper in self.PAPER_SIZES_IN else 'A4'
        self.orient = 'landscape' if str(orient).lower() == 'landscape' else 'portrait'
        # Numeración continua: si `pie_total` se especifica, el footer usa
        # `page_index + pie_offset + 1` de `pie_total`. Útil para el Reporte
        # Completo que mergea varios PDFs y quiere paginación global.
        self.pie_offset = int(pie_offset or 0)
        self.pie_total  = int(pie_total) if pie_total else None
        # Título alternativo SOLO para la portada (eyebrow). Permite que el
        # Reporte Completo muestre el nombre de la sección en el encabezado
        # de cada página y otro título general en la carátula.
        self.titulo_cover: str | None = None
        self._sub_pagina: str | None = None
        self._varios_subs: bool | None = None
        #: Paginar el cuerpo por bloques (`_TIPOS_POR_BLOQUES`): lo pone quien
        #: sabe qué reporte es.
        self.por_bloques = False

        # Geometría — escalada al papel y orientación elegidos.
        w_in, h_in = self.PAPER_SIZES_IN[self.paper]
        if self.orient == 'landscape':
            w_in, h_in = h_in, w_in
        self.dpi = 96
        self.page_w = int(w_in * self.dpi)
        self.page_h = int(h_in * self.dpi)
        # Márgenes configurables (mm → px). Con los valores por defecto los
        # cuatro `_dy`/`margin_*` dan lo mismo que las constantes de siempre
        # (57 / 100 / 67 px en A4 a 96 dpi), así que el PDF no cambia.
        mm = margenes_mm(self.formato)
        _px = lambda v: int(round(v / 25.4 * self.dpi))
        self.margin_x = _px(mm['izq'])          # izquierdo
        self.margin_r = _px(mm['der'])          # derecho
        # Sin encabezado el cuerpo arranca con un margen normal (el mismo que
        # los laterales) en vez de dejar en blanco la franja del encabezado.
        self.sin_encabezado = _oculto(self.formato, 'rep_encabezado_oculto')
        self.header_h = int(0.85 * self.dpi)
        self.footer_h = int(0.5 * self.dpi)
        # El encabezado y el pie están cotados desde el borde del papel; el
        # margen superior/inferior los desplaza en bloque junto con el cuerpo.
        _base_sup = _px(float(FORMATO_CLAVES['rep_margen_sup']))
        _base_inf = _px(float(FORMATO_CLAVES['rep_margen_inf']))
        self.header_dy = _px(mm['sup']) - _base_sup
        self.footer_dy = _px(mm['inf']) - _base_inf
        if self.sin_encabezado:
            self.margin_top_body = _px(mm['sup'])
        else:
            self.margin_top_body = int(1.05 * self.dpi) + self.header_dy
        self.margin_bot_body = _px(mm['inf'])
        # Franjas de imagen de la empresa (issue #14): reemplazan la banda de
        # texto y el cuerpo se corre lo que ellas midan. Arriba la franja
        # arranca donde arrancaba el encabezado (14 px + margen); abajo
        # termina a la misma distancia del borde, con el número de página
        # en un renglón encima.
        ancho_util = self.page_w - self.margin_x - self.margin_r
        self.franja_cab = franja_cabecera(self.formato)
        self.franja_cab_rect = None
        if self.franja_cab is not None:
            x, w, h = rect_franja(self.franja_cab, self.margin_x, ancho_util,
                                  _px(FRANJA_CABECERA_MAX_MM))
            self.franja_cab_rect = QRectF(x, self._FRANJA_BORDE + self.header_dy, w, h)
            self.margin_top_body = int(self.franja_cab_rect.bottom()) + 12
        self.franja_pie = franja_pie(self.formato)
        self.franja_pie_rect = None
        if self.franja_pie is not None:
            x, w, h = rect_franja(self.franja_pie, self.margin_x, ancho_util,
                                  _px(FRANJA_PIE_MAX_MM))
            y = self.page_h - self._FRANJA_BORDE - self.footer_dy - h
            self.franja_pie_rect = QRectF(x, y, w, h)
            self.margin_bot_body = max(self.margin_bot_body,
                                       int(self.page_h - y) + 16 + 10)
        # Tamaño del texto del cuerpo (1.0 = como siempre). El cuerpo se
        # maqueta a body/k —página lógica más grande, entran más filas— y se
        # dibuja con painter.scale(k). Encabezado, pie y portada no cambian.
        self.escala_texto = texto_escala(self.formato)

    def _aplicar_escala(self, painter: QPainter):
        """Escala uniforme del cuerpo. Con factor 1 NO toca el painter: el
        PDF de siempre sale byte a byte igual (verificado píxel a píxel en los
        13 tipos de reporte el 3 sep 2026)."""
        k = self.escala_texto
        if k != 1.0:
            painter.scale(k, k)

    # --- HTML helpers --------------------------------------------------------

    def _sub_de_la_hoja(self) -> str:
        """Sub-presupuesto que se imprime en el encabezado: el de la hoja si
        el cuerpo lo marca (`_ancla_sub`); si el proyecto tiene uno solo, su
        nombre (el campo «Sub-presupuesto» del proyecto) en todas."""
        sub = getattr(self, '_sub_pagina', None)
        if sub:
            return sub
        if self.proyecto.get('_sub_filtro'):      # reporte de un solo sub (#77)
            return self.proyecto['_sub_filtro']
        if self._varios_subs is None:
            pid = self.proyecto.get('id')
            self._varios_subs = bool(pid and subpresupuestos_de(pid))
        if self._varios_subs:
            return ''
        return (self.proyecto.get('sub_presupuesto') or '').strip()

    def _qf(self, pt: int) -> QFont:
        return sin_alternativas(QFont(self._tema.get('_familia') or 'Inter', pt))

    def _texto_tema(self, seccion: str, clave: str, page_index=None,
                    page_count=None) -> str | None:
        """El texto del tema para ese hueco, ya con sus marcadores; None si el
        tema no dice nada."""
        texto = (self._tema.get(seccion) or {}).get(clave)
        if texto is None:
            return None
        from core import temas
        mas = {'titulo': self.titulo}
        if page_index is not None:
            mas['pagina'] = page_index + 1 + (self.pie_offset if self.pie_total else 0)
            mas['paginas'] = self.pie_total or page_count
        return temas.expandir(texto, temas.valores_de(self.proyecto, self.formato,
                                                      **mas))

    def _wrap_html(self, body_html: str) -> str:
        return f"<html><head>{_base_css(self.formato)}</head><body>{body_html}</body></html>"

    def _draw_cover(self, painter: QPainter):
        """Dibuja la portada completa con QPainter — control preciso de centrado."""
        proy = self.proyecto
        cx = self.page_w / 2
        # Si el usuario configuró un color custom (rep_color_marca) lo respetamos;
        # si no, fallback al color de marca actual (naranja o slate sobrio).
        _o, _od, _os = _brand_colors(self.formato)
        color_marca = QColor(self.formato.get('rep_color_marca') or _o)
        empresa     = self.formato.get('rep_empresa_nombre') or 'ingePresupuestos'

        # Línea superior delgada color marca (en vez de banda llena de 60px)
        painter.fillRect(0, 0, self.page_w, 4, color_marca)

        # Logo Y razón social (antes el logo REEMPLAZABA al texto).
        txt_x = self.margin_x
        img = cargar_logo(self.formato)
        if img is not None:
            esc = logo_escala(self.formato)
            w, h = _rect_logo(img, 240 * esc, 36 * esc)
            painter.drawImage(QRectF(self.margin_x, 18, w, h), img)
            txt_x = self.margin_x + w + 12

        _o2, _od2, _os2 = _brand_colors(self.formato)
        color_marca_dk = QColor(self.formato.get('rep_color_marca_dk') or _od2)
        # La fecha ocupa la derecha; dejar holgura para no pisarla.
        txt_w = self.page_w - self.margin_r - txt_x - 150
        if txt_w >= 90:
            f = self._qf(14); f.setBold(True)
            painter.setFont(f); painter.setPen(color_marca_dk)
            painter.drawText(QRectF(txt_x, 18, txt_w, 30),
                             Qt.AlignVCenter | Qt.AlignLeft,
                             QFontMetrics(f).elidedText(empresa, Qt.ElideRight,
                                                        int(txt_w)))

        f2 = self._qf(9)
        painter.setFont(f2); painter.setPen(QColor(SLATE_300))
        painter.drawText(QRectF(0, 18, self.page_w - self.margin_r, 30),
                         Qt.AlignVCenter | Qt.AlignRight, _hoy_formateado())

        # Tipo de reporte (eyebrow)
        y = 160
        f3 = self._qf(11); f3.setLetterSpacing(QFont.AbsoluteSpacing, 2.0)
        painter.setFont(f3); painter.setPen(QColor(SLATE_500))
        painter.drawText(QRectF(0, y, self.page_w, 20),
                         Qt.AlignCenter, (self.titulo_cover or self.titulo).upper())

        # Línea decorativa color marca
        y += 32
        line_w = 80
        painter.fillRect(int(cx - line_w/2), int(y), line_w, 2, color_marca)

        # Nombre del proyecto (título grande, multi-línea centrado)
        y += 30
        nombre = proy.get('nombre') or '—'
        f4 = self._qf(22); f4.setBold(True)
        painter.setFont(f4); painter.setPen(QColor(SLATE_900))
        rect_nombre = QRectF(self.margin_x + 20, y,
                             self.page_w - self.margin_x - self.margin_r - 40, 200)
        flags = Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap
        # Calcular alto necesario
        bound = painter.boundingRect(rect_nombre, flags, nombre)
        painter.drawText(rect_nombre, flags, nombre)
        y_after_title = y + max(60, int(bound.height()))

        # Sub-presupuesto opcional
        sub = proy.get('sub_presupuesto') or ''
        if sub:
            y_after_title += 8
            f5 = self._qf(11); f5.setItalic(True)
            painter.setFont(f5); painter.setPen(QColor(SLATE_500))
            painter.drawText(QRectF(self.margin_x, y_after_title,
                                     self.page_w - self.margin_x - self.margin_r, 22),
                              Qt.AlignCenter, sub)
            y_after_title += 22

        # Tabla de datos del proyecto centrada.
        # En lugar de "Moneda", mostrar el Monto Total del proyecto
        # (la moneda ya queda implícita en el símbolo del monto).
        y = y_after_title + 60
        sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
        dec = get_decimales_ppto()
        monto_total_txt = "—"
        try:
            from core.database import calcular_totales
            pid = proy.get('id')
            if proy.get('_total_filtro') is not None:     # un solo sub (#77)
                monto_total_txt = f"{sym} {_fmt(proy['_total_filtro'], dec)}"
            elif pid is not None:
                _, tot = calcular_totales(int(pid))
                monto_total_txt = f"{sym} {_fmt(tot.get('total', 0), dec)}"
        except Exception:
            pass
        rows = [
            ("Cliente",        proy.get('cliente') or '—'),
            ("Ubicación",      proy.get('ubicacion') or '—'),
            ("Costo al",       proy.get('costo_al') or '—'),
            ("Plazo",          f"{proy.get('plazo') or 0} días calendario"),
            ("Modalidad",      proy.get('modalidad') or 'Contrata'),
            ("Monto Total",    monto_total_txt),
        ]
        # Administrador de la obra (#63): solo si lo tiene, bajo el cliente.
        _admin = (proy.get('administrador') or '').strip()
        if _admin:
            rows.insert(1, ("Administrador", _admin))

        f_k = self._qf(10); f_k.setItalic(True)
        f_v = self._qf(11); f_v.setBold(True)
        fm_k = QFontMetrics(f_k); fm_v = QFontMetrics(f_v)

        # Anchos de columnas y de bloque. Fijamos un ancho de valor amplio
        # (no truncado) — preferimos WRAP a múltiples líneas para campos
        # largos como "Ubicación" en proyectos públicos peruanos.
        max_k = max(fm_k.horizontalAdvance(k) for k, _ in rows)
        gap = 18
        avail = self.page_w - self.margin_x - self.margin_r - 40
        max_v = avail - max_k - gap
        block_w = max_k + gap + max_v
        block_x = (self.page_w - block_w) / 2
        row_h_min = 22
        line_v = fm_v.lineSpacing()

        # Pre-medir alturas de cada fila con wrap (max 3 líneas por valor)
        row_heights = []
        wrapped_values = []
        max_lines = 3
        for k, v in rows:
            v_text = str(v)
            r_rect = fm_v.boundingRect(
                QRectF(0, 0, max_v, line_v * max_lines).toRect(),
                Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                v_text,
            )
            n_lines = max(1, min(max_lines,
                                  -(-r_rect.height() // line_v)))
            if n_lines > max_lines:
                # Truncar el texto a max_lines × max_v aprox.
                v_text = fm_v.elidedText(v_text, Qt.ElideRight,
                                              int(max_v * max_lines))
                n_lines = max_lines
            wrapped_values.append(v_text)
            row_heights.append(max(row_h_min, n_lines * line_v + 4))

        block_h = sum(row_heights) + 20

        # Marco sutil sin relleno (solo línea fina)
        pen = QPen(QColor(SLATE_300)); pen.setWidth(1)
        painter.setPen(pen); painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(block_x - 18, y - 10,
                                 block_w + 36, block_h))

        ry = y
        for i, ((k, _v), v_text, rh) in enumerate(zip(rows, wrapped_values, row_heights)):
            painter.setFont(f_k); painter.setPen(QColor(SLATE_500))
            painter.drawText(QRectF(block_x, ry, max_k, rh),
                             Qt.AlignLeft | Qt.AlignTop, k)
            painter.setFont(f_v); painter.setPen(QColor(SLATE_900))
            painter.drawText(QRectF(block_x + max_k + gap, ry, max_v, rh),
                              Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                              v_text)
            ry += rh

        # Footer del proyecto
        f_foot = self._qf(9)
        painter.setFont(f_foot); painter.setPen(QColor(SLATE_300))
        painter.drawText(QRectF(0, self.page_h - 80, self.page_w, 14),
                         Qt.AlignCenter,
                         f"Documento generado el {_hoy_formateado()}")
        f_foot2 = self._qf(8); f_foot2.setItalic(True)
        painter.setFont(f_foot2)
        sub = self.formato.get('rep_empresa_subtitulo') or 'Sistema de Presupuestos de Obra Pública'
        painter.drawText(QRectF(0, self.page_h - 60, self.page_w, 14),
                         Qt.AlignCenter,
                         f"{empresa} · {sub}")

        # Datos fiscales/contacto. La tarjeta de Configuración prometía que
        # aparecían en los reportes y no se pintaban en ningún sitio; este es
        # el único lugar con espacio real para ellos.
        _datos = [t for t in (
            (f"{etiqueta_tributaria()}: {self.formato.get('rep_empresa_ruc')}"
             if self.formato.get('rep_empresa_ruc') else ''),
            self.formato.get('rep_empresa_direccion') or '',
            (f"Tel. {self.formato.get('rep_empresa_telefono')}"
             if self.formato.get('rep_empresa_telefono') else ''),
        ) if t]
        if _datos:
            f_foot3 = self._qf(8)
            painter.setFont(f_foot3); painter.setPen(QColor(SLATE_300))
            painter.drawText(QRectF(0, self.page_h - 46, self.page_w, 14),
                             Qt.AlignCenter, "  ·  ".join(_datos))

        # Línea inferior delgada color marca
        painter.fillRect(0, self.page_h - 4, self.page_w, 4, color_marca)

    # --- Pintado de encabezado / pie ----------------------------------------

    def _draw_header(self, painter: QPainter, page_index: int):
        if page_index == 0 and self.with_cover:
            return  # sin encabezado en portada
        if self.sin_encabezado:
            return  # el usuario lo apagó en «Editar formato»
        if self.franja_cab is not None:
            # La franja de la empresa reemplaza al encabezado de texto.
            painter.drawImage(self.franja_cab_rect, self.franja_cab)
            return
        painter.save()
        painter.translate(0, self.header_dy)     # margen superior configurable
        try:
            self._draw_header_contenido(painter)
        finally:
            painter.restore()

    def _draw_header_contenido(self, painter: QPainter):
        _o, _od, _os = _brand_colors(self.formato)
        color_marca    = QColor(self.formato.get('rep_color_marca') or _o)
        color_marca_dk = QColor(self.formato.get('rep_color_marca_dk') or _od)
        empresa        = self.formato.get('rep_empresa_nombre') or 'ingePresupuestos'
        sub_emp        = self.formato.get('rep_empresa_subtitulo') or 'Presupuestos de Obra Pública'

        # (sin banda naranja superior — ahorra tinta y se ve más limpio)

        # Tres bloques: izq (logo), centro (título reporte), der (costo al)
        y = 14
        left_w  = 175
        right_w = 165

        # Logo Y nombre de empresa. Antes eran EXCLUYENTES (`if not
        # logo_drawn`): poner un logo hacía desaparecer la razón social, que
        # no es lo que espera nadie. El logo va a la izquierda y el texto
        # ocupa lo que quede de la columna; si el logo se la come entera, el
        # texto se omite (el logo ya identifica).
        txt_x, txt_w = self.margin_x, left_w
        pt_emp = 11
        img = cargar_logo(self.formato)
        if img is not None:
            # Con logo la columna se ensancha y el nombre baja un punto: si no,
            # una razón social normal («CONSTRUCTORA … S.A.C.») se cortaba a
            # media palabra en el hueco que dejaba el logo.
            left_w = 245
            pt_emp = 9
            # Tope de alto: la banda del header (menos el margen superior `y`),
            # para que no invada el cuerpo del reporte.
            esc = logo_escala(self.formato)
            box_h = min(30 * esc, self.header_h - y - 2)
            w, h = _rect_logo(img, left_w * esc, box_h)
            painter.drawImage(QRectF(self.margin_x, y, w, h), img)
            txt_x = self.margin_x + w + 10
            txt_w = left_w - w - 10

        if txt_w >= 70:      # menos que esto no cabe ni el nombre elidido
            f = self._qf(pt_emp)
            f.setBold(True)
            fm_e = QFontMetrics(f)
            painter.setPen(color_marca_dk)
            painter.setFont(f)
            painter.drawText(QRectF(txt_x, y, txt_w, 18),
                             Qt.AlignLeft | Qt.AlignVCenter,
                             fm_e.elidedText(empresa, Qt.ElideRight, int(txt_w)))

            f2 = self._qf(7)
            painter.setFont(f2)
            painter.setPen(QColor(SLATE_300))
            painter.drawText(QRectF(txt_x, y + 18, txt_w, 14),
                             Qt.AlignLeft | Qt.AlignVCenter,
                             QFontMetrics(f2).elidedText(sub_emp, Qt.ElideRight,
                                                         int(txt_w)))

        # Centro: título reporte (en banda visual)
        center_x = self.margin_x + left_w + 12
        center_w = self.page_w - self.margin_x - self.margin_r - left_w - right_w - 24
        f3 = self._qf(10)
        f3.setBold(True)
        painter.setFont(f3)
        painter.setPen(QColor(SLATE_900))
        rect_titulo = QRectF(center_x, y, center_w, 18)
        _tt = self._texto_tema('encabezado', 'titulo')
        painter.drawText(rect_titulo, Qt.AlignCenter | Qt.AlignVCenter,
                         self.titulo if _tt is None else _tt)

        # Centro: la obra y, debajo, el sub-presupuesto en negrita y más
        # grande (issue #73: identificar cada hoja de un vistazo). Antes la
        # obra iba en cursiva gris de 7 pt y el sub-presupuesto no salía.
        _tl = self._texto_tema('encabezado', 'linea')
        nombre = (self.proyecto.get('nombre') or '').strip() if _tl is None else _tl
        sub = self._sub_de_la_hoja() if _tl is None else ''
        f4 = self._qf(7)
        f4.setBold(True)
        fm = QFontMetrics(f4)
        line_h = fm.height()
        f_sub = self._qf(9)
        f_sub.setBold(True)
        fm_sub = QFontMetrics(f_sub)
        # Hasta la línea separadora (header_h - 8).
        alto_libre = self.header_h - 9 - (y + 18)
        if sub:
            alto_libre -= fm_sub.height()
        MAX_LINES = max(1, min(3, int(alto_libre // line_h)))
        # Wrap greedy a MAX_LINES líneas; la última se elide si no entra todo
        words = nombre.split()
        lines: list[list[str]] = [[]]
        for w in words:
            test = ' '.join(lines[-1] + [w])
            if fm.horizontalAdvance(test) <= int(center_w):
                lines[-1].append(w)
            else:
                if len(lines) < MAX_LINES:
                    lines.append([w])
                else:
                    # Sobra texto en la última línea — elide al final
                    last = ' '.join(lines[-1] + [w])
                    lines[-1] = [fm.elidedText(last, Qt.ElideRight, int(center_w))]
                    break
        texto_lineas = '\n'.join(' '.join(ws) for ws in lines if ws)
        n_lineas = max(1, len([ws for ws in lines if ws]))
        painter.setFont(f4)
        painter.setPen(QColor(SLATE_700))
        rect_proy = QRectF(center_x, y + 18, center_w, line_h * n_lineas)
        painter.drawText(rect_proy,
                         Qt.AlignHCenter | Qt.AlignTop,
                         texto_lineas)
        if sub:
            painter.setFont(f_sub)
            painter.setPen(color_marca_dk)
            painter.drawText(
                QRectF(center_x, rect_proy.bottom(), center_w,
                       fm_sub.height()),
                Qt.AlignHCenter | Qt.AlignTop,
                fm_sub.elidedText(sub, Qt.ElideRight, int(center_w)))

        # Derecha: solo costo al (cliente lo movemos al pie)
        _td = self._texto_tema('encabezado', 'derecha')
        right_x = self.page_w - self.margin_r - right_w
        f5 = self._qf(8)
        f5.setBold(True)
        painter.setFont(f5)
        painter.setPen(QColor(SLATE_700))
        painter.drawText(QRectF(right_x, y, right_w, 16),
                         Qt.AlignRight | Qt.AlignVCenter,
                         f"Costo al: {_clean_costo_al(self.proyecto.get('costo_al'))}"
                         if _td is None else _td)
        f6 = self._qf(7)
        f6.setItalic(True)
        painter.setFont(f6)
        painter.setPen(QColor(SLATE_300))
        _td2 = self._texto_tema('encabezado', 'derecha2')
        modalidad = (self.proyecto.get('modalidad') or '') if _td2 is None else _td2
        painter.drawText(QRectF(right_x, y + 18, right_w, 14),
                         Qt.AlignRight | Qt.AlignVCenter,
                         modalidad)

        # Línea separadora
        pen = QPen(QColor(SLATE_100))
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawLine(self.margin_x, self.header_h - 8,
                         self.page_w - self.margin_r, self.header_h - 8)

    def _draw_footer(self, painter: QPainter, page_index: int, page_count: int):
        if page_index == 0 and self.with_cover:
            return  # sin pie en portada
        if _oculto(self.formato, 'rep_pie_oculto'):
            return  # el usuario lo apagó en «Editar formato»

        if self.franja_pie is not None:
            self._draw_footer_franja(painter, page_index, page_count)
            return

        y = self.page_h - self.footer_h + 6 - self.footer_dy   # margen inferior configurable
        # Línea separadora (opcional: «Editar formato → Encabezado y pie»)
        if not _oculto(self.formato, 'rep_pie_linea_oculta'):
            pen = QPen(QColor(SLATE_100))
            pen.setWidth(1)
            painter.setPen(pen)
            painter.drawLine(self.margin_x, y,
                             self.page_w - self.margin_r, y)

        f = self._qf(7)
        painter.setFont(f)
        painter.setPen(QColor(SLATE_300))

        # Izquierda: pie izquierdo custom o cliente del proyecto
        pie_izq = self.formato.get('rep_pie_izquierdo') or ''
        if not pie_izq:
            cliente = self.proyecto.get('cliente') or ''
            pie_izq = f"Cliente: {cliente}" if cliente else ''
        if _oculto(self.formato, 'rep_pie_izq_oculto'):
            pie_izq = ''
        elif self._texto_tema('pie', 'izquierda') is not None:
            pie_izq = self._texto_tema('pie', 'izquierda', page_index, page_count)
        if pie_izq:
            fm = QFontMetrics(f)
            elided = fm.elidedText(pie_izq, Qt.ElideRight, 320)
            rect_l = QRectF(self.margin_x, y + 6, 320, 14)
            painter.drawText(rect_l, Qt.AlignLeft | Qt.AlignVCenter, elided)

        # Centro: pie central custom o fecha
        if not _oculto(self.formato, 'rep_pie_cen_oculto'):
            pie_cen = self.formato.get('rep_pie_central') or _hoy_formateado()
            if self._texto_tema('pie', 'centro') is not None:
                pie_cen = self._texto_tema('pie', 'centro', page_index, page_count)
            rect_c = QRectF(0, y + 6, self.page_w, 14)
            painter.drawText(rect_c, Qt.AlignCenter, pie_cen)

        # Derecha: pie derecho custom o paginación.
        # Si hay numeración global (pie_total seteado por el Reporte Completo),
        # usamos `index + offset + 1 / pie_total` en vez del local.
        if self.pie_total:
            pie_der = (f"Página {page_index + 1 + self.pie_offset} "
                       f"de {self.pie_total}")
        else:
            pie_der = self.formato.get('rep_pie_derecho') or \
                      f"Página {page_index + 1} de {page_count}"
        if self._texto_tema('pie', 'derecha') is not None:
            pie_der = self._texto_tema('pie', 'derecha', page_index, page_count)
        if _oculto(self.formato, 'rep_pie_der_oculto'):
            pie_der = ''
        if pie_der:
            rect_r = QRectF(self.page_w - self.margin_r - 160, y + 6, 160, 14)
            painter.drawText(rect_r, Qt.AlignRight | Qt.AlignVCenter, pie_der)

    def _texto_pagina(self, page_index: int, page_count: int) -> str:
        """El texto de la ranura derecha del pie («Página X de N», el propio
        del usuario, o vacío si la apagó)."""
        if _oculto(self.formato, 'rep_pie_der_oculto'):
            return ''
        if self._texto_tema('pie', 'derecha') is not None:
            return self._texto_tema('pie', 'derecha', page_index, page_count)
        if self.pie_total:
            return (f"Página {page_index + 1 + self.pie_offset} "
                    f"de {self.pie_total}")
        return (self.formato.get('rep_pie_derecho')
                or f"Página {page_index + 1} de {page_count}")

    def _draw_footer_franja(self, painter: QPainter, page_index: int, page_count: int):
        """Pie con la franja de la empresa: la imagen abajo y, encima, solo
        el número de página a la derecha (issue #14)."""
        r = self.franja_pie_rect
        painter.drawImage(r, self.franja_pie)
        pie_der = self._texto_pagina(page_index, page_count)
        if pie_der:
            painter.setFont(self._qf(7))
            painter.setPen(QColor(SLATE_300))
            painter.drawText(QRectF(self.page_w - self.margin_r - 160, r.top() - 16, 160, 14),
                             Qt.AlignRight | Qt.AlignVCenter, pie_der)

    # --- Render principal ----------------------------------------------------

    def render_to_buffer(self, body_html: str) -> io.BytesIO:
        """Renderiza body_html (HTML del cuerpo del reporte) a un BytesIO con PDF."""
        buf = io.BytesIO()
        # QPdfWriter necesita un QIODevice o ruta. Usamos archivo temporal.
        import tempfile
        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as tmp:
            tmp_path = tmp.name
        try:
            self._render_to_path(body_html, tmp_path)
            with open(tmp_path, 'rb') as f:
                buf.write(f.read())
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        buf.seek(0)
        return buf

    def render_to_file(self, body_html: str, out_path: str):
        self._render_to_path(body_html, out_path)

    def _nuevo_writer(self, out_path: str):
        """(writer, painter) del PDF en `out_path`, con el papel del reporte."""
        writer = QPdfWriter(out_path)
        _qps_map = {
            'A4': QPageSize.A4, 'A3': QPageSize.A3, 'A2': QPageSize.A2,
            'A1': QPageSize.A1, 'A0': QPageSize.A0,
            'Letter': QPageSize.Letter, 'Tabloid': QPageSize.Tabloid,
        }
        _layout = QPageLayout(
            QPageSize(_qps_map.get(self.paper, QPageSize.A4)),
            QPageLayout.Landscape if self.orient == 'landscape' else QPageLayout.Portrait,
            QMarginsF(0, 0, 0, 0)
        )
        writer.setPageLayout(_layout)
        writer.setResolution(self.dpi)
        writer.setPageMargins(QMarginsF(0, 0, 0, 0))
        writer.setTitle(f"{self.titulo} — {self.proyecto.get('nombre','')}")
        writer.setCreator('ingePresupuestos')

        painter = QPainter()
        if not painter.begin(writer):
            raise RuntimeError("No se pudo iniciar QPdfWriter")
        painter.setFont(sin_alternativas(painter.font()))
        return writer, painter

    def _pagina_logica(self):
        """(ancho, alto) de la página LÓGICA del cuerpo (ver escala_texto):
        a k<1 es más grande y al dibujar se reduce con painter.scale."""
        body_w = self.page_w - self.margin_x - self.margin_r
        body_h = self.page_h - self.margin_top_body - self.margin_bot_body
        k = self.escala_texto
        return body_w / k, body_h / k

    def _maquetar(self, body_html: str, prefijo: str = '') -> QTextDocument:
        """El cuerpo maquetado en páginas, con los montos ajustados y los
        saltos que evitan cortes. `prefijo` va delante (ver `pdf_paralelo`:
        lo que precede a un salto de página forzado)."""
        doc = documento_pdf()
        doc.setDefaultStyleSheet(_base_css(self.formato).replace('<style>', '').replace('</style>', ''))
        doc.setHtml(_marcar_cortes(self._wrap_html(prefijo + body_html)))
        lw, lh = self._pagina_logica()
        doc.setPageSize(QSizeF(lw, lh))
        doc.setDocumentMargin(0)
        _ajustar_montos(doc)
        _evitar_cortes(doc, lh)
        return doc

    def _maquetar_por_bloques(self, body_html: str):
        """El cuerpo paginado por bloques (ver `_paginar_por_bloques`), o
        None si hay que ir por el camino de siempre (`_maquetar`)."""
        html = _marcar_cortes(self._wrap_html(body_html))
        if _MARCA_TITULO in html:
            return None
        lw, lh = self._pagina_logica()
        css = _base_css(self.formato).replace('<style>', '').replace('</style>', '')
        try:
            return _paginar_por_bloques(html, css, lw, lh)
        except _NoPorBloques as ex:
            _ULTIMOS_CORTES.clear()
            _ULTIMOS_CORTES.update({'por_bloques': False, 'motivo': str(ex)})
            return None

    def _dibujar_hojas(self, writer, painter, doc, hojas, total_pages: int,
                       subs_pag: dict, portada: bool):
        """Dibuja las hojas del cuerpo `hojas` = [(j, g)]: la hoja j de `doc`
        es la hoja g del cuerpo del reporte entero (la misma si `doc` es el
        cuerpo entero). `portada`: este PDF empieza con la portada."""
        body_w = self.page_w - self.margin_x - self.margin_r
        body_h = self.page_h - self.margin_top_body - self.margin_bot_body
        lw, lh = self._pagina_logica()
        # Alto de hoja con que maqueta Qt (QFixed: 1/64 de px, truncado). Si
        # `doc` empieza más adelante que el cuerpo entero (j < g), su hoja j
        # está en j·ph y no en g·ph: se corre lo que falta para que cada
        # cosa caiga en el mismo punto que en el cuerpo entero.
        ph = int(lh * 64) / 64
        nueva = False
        if portada:
            self._draw_cover(painter)
            nueva = True
        cover = 1 if self.with_cover else 0
        for j, g in hojas:
            if nueva:
                writer.newPage()
            nueva = True
            page_idx = g + cover
            self._sub_pagina = subs_pag.get(g)
            self._draw_header(painter, page_idx)

            # Dibujar fragmento de página g del documento de cuerpo
            painter.save()
            painter.translate(self.margin_x, self.margin_top_body)
            clip = QRectF(0, 0, body_w, body_h)
            painter.setClipRect(clip)
            self._aplicar_escala(painter)
            # Mover el cuerpo para que muestre la página g
            if j == g:
                painter.translate(0, -g * lh)
                if isinstance(doc, _CuerpoPorBloques):
                    doc.dibujar_hoja(painter, g, lw, lh)
                else:
                    doc.drawContents(painter, QRectF(0, g * lh, lw, lh))
            else:
                corr = (g - j) * ph
                painter.translate(0, corr - g * lh)
                doc.drawContents(painter, QRectF(0, g * lh - corr, lw, lh))
            painter.restore()

            self._draw_footer(painter, page_idx, total_pages)

    def _render_to_path(self, body_html: str, out_path: str):
        comp = _COMPUESTO
        if comp is None:
            # Un cuerpo con saltos de página forzados (el Reporte Completo,
            # el Cronograma Valorizado) se reparte en procesos
            # (core/pdf_paralelo). Dentro de un reporte compuesto no: ahí
            # la segunda pasada reutiliza la maquetación de la primera, que
            # tiene que estar en este proceso (ver `reporte_compuesto`).
            from core import pdf_paralelo
            if pdf_paralelo.renderizar(self, body_html, out_path):
                return
        lw, lh = self._pagina_logica()
        maquetado = None
        if comp is not None:
            clave = (self._wrap_html(body_html), lw, lh)
            maquetado = comp['docs'].get(clave)
        if maquetado is None:
            # ── Pre-render: paginar el cuerpo para saber total de páginas
            doc = None
            if self.por_bloques and _POR_BLOQUES and not _CORTES_LITERAL:
                doc = self._maquetar_por_bloques(body_html)
            if doc is not None:
                maquetado = (doc, doc.pageCount(), doc.subs)
            else:
                doc = self._maquetar(body_html)
                n_body_pages = max(1, doc.pageCount())
                maquetado = (doc, n_body_pages, _subs_por_pagina(doc, lh, n_body_pages))
            if comp is not None:
                comp['docs'][clave] = maquetado
        doc, n_body_pages, subs_pag = maquetado
        total_pages = n_body_pages + (1 if self.with_cover else 0)
        if comp is not None and comp['contar']:
            _hojas_en_blanco(out_path, total_pages)
            return
        writer, painter = self._nuevo_writer(out_path)
        try:
            self._dibujar_hojas(writer, painter, doc,
                                [(i, i) for i in range(n_body_pages)],
                                total_pages, subs_pag, self.with_cover)
        finally:
            painter.end()

    # ─── Paginación atómica por chunks ───────────────────────────────────────
    # Para reportes donde cada bloque debe quedar íntegro en una página
    # (especificaciones técnicas: evita gaps cuando una imagen no cabe en el
    # espacio restante y QTextDocument empuja el bloque entero a la sgte página).

    def render_chunks_to_buffer(self, title_html: str, chunks: list) -> io.BytesIO:
        buf = io.BytesIO()
        import tempfile
        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as tmp:
            tmp_path = tmp.name
        try:
            self._render_chunks_to_path(title_html, chunks, tmp_path)
            with open(tmp_path, 'rb') as f:
                buf.write(f.read())
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        buf.seek(0)
        return buf

    def render_chunks_to_file(self, title_html: str, chunks: list, out_path: str):
        self._render_chunks_to_path(title_html, chunks, out_path)

    def _measure_html(self, html: str, body_w: float):
        """Crea un QTextDocument para html y devuelve (doc, altura)."""
        doc = documento_pdf()
        doc.setDefaultStyleSheet(_base_css(self.formato).replace('<style>', '').replace('</style>', ''))
        doc.setHtml(self._wrap_html(html))
        # Setear ancho fijo; alto "infinito" para medir el contenido completo
        doc.setPageSize(QSizeF(body_w, 1_000_000))
        doc.setDocumentMargin(0)
        _ajustar_montos(doc)
        h = doc.documentLayout().documentSize().height()
        return doc, h

    def _find_block_break_points(self, doc, body_h: float) -> list:
        """Devuelve [(src_y, h_visible), ...] — uno por página del chunk.
        Cada par indica qué porción del documento natural (sin paginar) se
        renderiza en cada página. Los cortes caen entre bloques y la
        siguiente página arranca en el SIGUIENTE bloque (saltando los gaps
        internos que QTextDocument introduce — p.ej. alrededor de imágenes
        centradas, donde el `<p>` ocupa más alto que la imagen visible)."""
        layout = doc.documentLayout()
        total_h = layout.documentSize().height()
        blocks = []
        block = doc.begin()
        while block.isValid():
            rect = layout.blockBoundingRect(block)
            if rect.height() > 0.1:
                blocks.append((rect.top(), rect.bottom()))
            block = block.next()
        if not blocks:
            return [(0.0, total_h)]

        pages = []
        cur_top = 0.0
        idx = 0
        while idx < len(blocks):
            target = cur_top + body_h
            last_fit_bot = cur_top
            j = idx
            while j < len(blocks):
                top, bot = blocks[j]
                if bot <= target:
                    last_fit_bot = bot
                    j += 1
                else:
                    break
            if j == len(blocks):
                # Todo lo que queda cabe → última página
                pages.append((cur_top, last_fit_bot - cur_top))
                break
            if j == idx:
                # El primer bloque no cabe → forzar corte (caso raro)
                pages.append((cur_top, body_h))
                # Saltar al siguiente bloque para no entrar en bucle infinito
                idx += 1
                if idx < len(blocks):
                    cur_top = blocks[idx][0]
                continue
            # Página: cur_top → last_fit_bot. Próxima arranca en blocks[j].top
            pages.append((cur_top, last_fit_bot - cur_top))
            idx = j
            cur_top = blocks[idx][0]
        if not pages:
            pages.append((0.0, total_h))
        return pages

    def _render_chunks_to_path(self, title_html: str, chunks: list, out_path: str):
        writer = QPdfWriter(out_path)
        _qps_map = {
            'A4': QPageSize.A4, 'A3': QPageSize.A3, 'A2': QPageSize.A2,
            'A1': QPageSize.A1, 'A0': QPageSize.A0,
            'Letter': QPageSize.Letter, 'Tabloid': QPageSize.Tabloid,
        }
        _layout = QPageLayout(
            QPageSize(_qps_map.get(self.paper, QPageSize.A4)),
            QPageLayout.Landscape if self.orient == 'landscape' else QPageLayout.Portrait,
            QMarginsF(0, 0, 0, 0)
        )
        writer.setPageLayout(_layout)
        writer.setResolution(self.dpi)
        writer.setPageMargins(QMarginsF(0, 0, 0, 0))
        writer.setTitle(f"{self.titulo} — {self.proyecto.get('nombre','')}")
        writer.setCreator('ingePresupuestos')

        painter = QPainter()
        if not painter.begin(writer):
            raise RuntimeError("No se pudo iniciar QPdfWriter")
        painter.setFont(sin_alternativas(painter.font()))

        try:
            body_w = self.page_w - self.margin_x - self.margin_r
            body_h = self.page_h - self.margin_top_body - self.margin_bot_body
            # Todo el plan de páginas se hace en unidades LÓGICAS (cuerpo/k);
            # solo al dibujar se vuelve a píxeles con painter.scale(k).
            k = self.escala_texto
            lw, lh = body_w / k, body_h / k

            comp = _COMPUESTO
            clave = ('chunks', _base_css(self.formato), title_html, tuple(chunks),
                     lw, lh)
            pages = comp['docs'].get(clave) if comp is not None else None
            if pages is None:
                # Separador vertical entre chunks consecutivos en la misma página
                sep_h = 18.0

                # Plan: lista de páginas, cada una con bloques (doc, y_off, src_y, h_visible)
                pages = []
                cur_page = []
                cur_y = 0.0

                for chunk_html in chunks:
                    # Medición natural (alto sin paginar)
                    nat_doc, nat_h = self._measure_html(chunk_html, lw)

                    if cur_y + nat_h <= lh:
                        # Cabe entero en el espacio restante
                        cur_page.append((nat_doc, cur_y, 0.0, nat_h))
                        cur_y += nat_h + sep_h
                    elif nat_h <= lh:
                        # No cabe ahora pero sí en una página completa → nueva página
                        if cur_page:
                            pages.append(cur_page)
                        cur_page = [(nat_doc, 0.0, 0.0, nat_h)]
                        cur_y = nat_h + sep_h
                    else:
                        # Chunk más alto que una página → slicear el doc natural
                        # por bloques (saltando gaps internos como los que
                        # introducen las imágenes centradas)
                        page_slices = self._find_block_break_points(nat_doc, lh)
                        # page_slices = [(src_y, visible_h), ...]

                        if cur_page:
                            pages.append(cur_page)
                            cur_page = []
                            cur_y = 0.0

                        for i, (src_y, visible_h) in enumerate(page_slices):
                            cur_page = [(nat_doc, 0.0, src_y, visible_h)]
                            if i < len(page_slices) - 1:
                                pages.append(cur_page)
                                cur_page = []
                        # cur_y queda en la altura ocupada por la última porción
                        cur_y = page_slices[-1][1] + sep_h

                if cur_page:
                    pages.append(cur_page)

                if not pages:
                    # Sin chunks — al menos una página vacía con header
                    pages = [[]]
                if comp is not None:
                    comp['docs'][clave] = pages

            total_pages = len(pages) + (1 if self.with_cover else 0)
            if comp is not None and comp['contar']:
                for _ in range(total_pages - 1):        # solo cuenta hojas
                    writer.newPage()
                return
            page_idx = 0

            # Portada
            if self.with_cover:
                self._draw_cover(painter)
                page_idx += 1

            # Páginas del cuerpo
            for blocks in pages:
                if page_idx > 0:
                    writer.newPage()
                self._draw_header(painter, page_idx)

                for doc, y_off, src_y, h_visible in blocks:
                    painter.save()
                    painter.translate(self.margin_x, self.margin_top_body + y_off * k)
                    # Clip vertical exacto a la porción visible (en píxeles)
                    painter.setClipRect(QRectF(0, 0, body_w, h_visible * k + 5))
                    self._aplicar_escala(painter)
                    # Si es porción de un chunk multi-página, desplazar el origen
                    painter.translate(0, -src_y)
                    doc.drawContents(painter, QRectF(0, src_y, lw, h_visible))
                    painter.restore()

                self._draw_footer(painter, page_idx, total_pages)
                page_idx += 1
        finally:
            painter.end()


# ══════════════════════════════════════════════════════════════════════════════
# API pública — funciones de generación
# ══════════════════════════════════════════════════════════════════════════════

REPORT_TYPES = [
    ('memoria_descriptiva',     'Memoria Descriptiva',        'Documento descriptivo del proyecto (antecedentes, justificación, localización, metas, presupuesto, plazo).'),
    ('resumen',                 'Resumen Ejecutivo',          'Una página con KPIs, distribución MO/MAT/EQ y top 5 partidas.'),
    ('presupuesto',             'Presupuesto',                'Listado completo de partidas con metrados, precios y totales.'),
    ('gastos_generales',        'Desagregado del Pie de Presupuesto', 'Desglose del pie por rubro (GG, Supervisión, Expediente, Liquidación) con su detalle y subtotales.'),
    ('insumos',                 'Insumos',                    'Recursos consolidados por categoría y montos.'),
    ('insumos_sub',             'Insumos por Sub-presupuesto','Los mismos recursos pero separados por sub-presupuesto, cada uno con su resumen por tipo. Solo aparece si el proyecto tiene más de un sub-presupuesto.'),
    ('acus',                    'Análisis de Costos',         'ACU detallado de cada partida con sus recursos.'),
    ('metrados',                'Hoja de Metrados',           'Detalle por partida con dimensiones y parciales.'),
    ('especificaciones',        'Especificaciones Técnicas',  'Texto técnico de cada partida con especificaciones.'),
    ('cronograma',              'Cronograma — Diagrama Gantt','Tabla y barras Gantt con duración, inicio, fin y predecesoras.'),
    ('cronograma_valorizado',   'Cronograma — Valorizado',    'Distribución del costo por semana o mes a lo largo del plazo.'),
    ('cronograma_adquisiciones','Cronograma — Adquisiciones', 'Insumos a comprar por período, agrupados por categoría.'),
    ('cronograma_curva_s',      'Cronograma — Curva S',       'Avance acumulado del proyecto en porcentaje, gráfico y tabla.'),
    ('presupuesto_formula',     'Presupuesto por Fórmula Polinómica', 'Las partidas de cada fórmula polinómica con su subtotal de costo directo, y la incidencia de cada fórmula en la obra.'),
    ('presupuesto_cerrado',     'Presupuesto para Cliente',   'Precios unitarios «a todo costo» (incluyen gastos generales y utilidad disueltos en el PU), SIN desglose de costos. Ideal para entregar a clientes.'),
    ('completo',                'Reporte Completo',           'Todos los reportes anteriores en un solo documento.'),
]


# Pasar paper/orient + escala + paginación a _html_cronograma_valorizado
# sin romper firmas preexistentes.
_BUILD_HTML_PAPER: dict = {
    'paper': 'A4', 'orient': 'portrait',
    'escala': 'semana',          # 'semana' | 'mes'
    'periodos_por_pagina': 0,    # -1 = todo en una hoja, 0 = auto, N = N períodos/hoja
    'show_fechas': False,        # True → muestra rango DD-DD mes bajo el label
}


def _section_divider(n: int, nombre: str, descripcion: str = '',
                        first: bool = False) -> str:
    """Mini-portada que separa secciones dentro del Reporte Completo.
    Centra título grande + número de sección + descripción corta en una
    página propia.

    `first=True` para el primer divisor del documento — omite el page-break
    inicial porque el body ya arranca en una página nueva tras la portada.
    Sin eso, se generaría una página en blanco con solo header/footer.
    """
    o, od, _os = _brand_colors()
    desc_html = (
        f'<p align="center" style="color:{SLATE_500}; font-size:11pt;'
        f' font-style:italic;">{descripcion}</p>' if descripcion else ''
    )
    # ~8 párrafos en blanco ≈ 3cm de empuje vertical en A4
    spacer = '<p>&nbsp;</p>' * 8
    leading_break = '' if first else '<div class="pagebreak"></div>'
    return (
        f'{leading_break}'
        f'{spacer}'
        f'<p align="center" style="color:{o}; font-size:12pt;'
        f' font-weight:700;">— SECCIÓN {n} —</p>'
        f'<p>&nbsp;</p>'
        f'<p align="center" style="color:{SLATE_900}; font-size:24pt;'
        f' font-weight:700;">{nombre}</p>'
        f'<p align="center" style="color:{o}; font-size:14pt;">'
        f'━━━━━━━━━━━━━━━</p>'
        f'<p>&nbsp;</p>'
        f'{desc_html}'
        f'<div class="pagebreak"></div>'
    )


@con_moneda_del_proyecto
def _html_formula_polinomica(pid: int, proy: dict) -> str:
    """Fórmula polinómica: expresión K + tabla de monomios (símbolo,
    descripción, índice INEI, coeficiente, % participación) + total.
    Espejo del export Excel (`exporter.exportar_formula_polinomica`)."""
    conn = get_db()
    try:
        monomios = conn.execute(
            "SELECT * FROM formula_monomios WHERE proyecto_id=? ORDER BY orden",
            (pid,)).fetchall()
    finally:
        conn.close()

    if monomios:
        partes = []
        for mo in monomios:
            k = float(mo['coeficiente'] or 0)
            sim = (mo['simbolo'] or '?')
            partes.append(f"{fmt_doc(k, 4)}·({sim}r/{sim}o)")
        expresion = "K = " + " + ".join(partes)
    else:
        expresion = "K = (sin monomios)"

    filas = ''
    suma_k = 0.0
    for i, mo in enumerate(monomios):
        k = float(mo['coeficiente'] or 0)
        suma_k += k
        alt = ' class="alt"' if i % 2 else ''
        filas += (
            f'<tr{alt}>'
            f'<td class="c" style="font-weight:700">{escape(mo["simbolo"] or "")}</td>'
            f'<td>{escape(mo["descripcion"] or "")}</td>'
            f'<td class="c">{escape(mo["indice_inei"] or "—")}</td>'
            f'<td class="r">{fmt_doc(k, 4)}</td>'
            f'<td class="r">{fmt_pct(k * 100, 2)}</td>'
            f'</tr>'
        )
    _tot = f'font-weight:700;border-top:1.5pt solid {SLATE_900}'
    filas += (
        f'<tr>'
        f'<td colspan="3" class="r" style="{_tot}">TOTAL</td>'
        f'<td class="r" style="{_tot}">{fmt_doc(suma_k, 4)}</td>'
        f'<td class="r" style="{_tot}">{fmt_pct(suma_k * 100, 2)}</td>'
        f'</tr>'
    )

    return (
        f'<p style="font-family:monospace;font-size:11pt;font-weight:700;'
        f'color:{SLATE_900};padding:6pt 0 8pt 0">{escape(expresion)}</p>'
        f'<table class="data" width="100%">'
        f'<tr>'
        f'<th style="text-align:center">Símbolo</th>'
        f'<th>Descripción</th>'
        f'<th style="text-align:center">Índice INEI</th>'
        f'<th style="text-align:right">Coeficiente k</th>'
        f'<th style="text-align:right">% Participación</th>'
        f'</tr>'
        f'{filas}'
        f'</table>'
        f'{_html_composicion_monomios(pid, monomios)}'
    )


@con_moneda_del_proyecto
def _html_composicion_monomios(pid: int, monomios) -> str:
    """Cuadro de agrupamiento: qué índices unificados forman cada monomio.

    Es el desglose que el reporte no traía y que hace auditable la fórmula: sin
    él, un monomio agrupado es un coeficiente sin origen. Los monomios de una
    sola línea se listan igual, para que el cuadro cierre contra el costo
    directo.

    Vacío si la fórmula no tiene composición guardada (escrita a mano, o de una
    versión anterior a la 3.0.4).
    """
    from core.formula_polinomica import cargar_componentes
    comps = cargar_componentes(pid)
    if not comps:
        return ''

    cd = sum(c['monto'] for lista in comps.values() for c in lista)
    if cd <= 0:
        return ''

    bloques = ''
    for mo in monomios:
        lista = comps.get(mo['orden'], [])
        if not lista:
            continue
        monto_mono = sum(c['monto'] for c in lista) or 1
        filas = ''
        for i, c in enumerate(lista):
            alt = ' class="alt"' if i % 2 else ''
            filas += (
                f'<tr{alt}>'
                f'<td class="c">{escape(c["codigo"])}</td>'
                f'<td>{escape(c["nombre"])}</td>'
                f'<td class="r">{fmt_pct(c["monto"] / monto_mono * 100, 2)}</td>'
                f'<td class="r">{fmt_pct(c["monto"] / cd * 100, 2)}</td>'
                f'</tr>'
            )
        bloques += (
            f'<p style="font-weight:700;color:{SLATE_900};'
            f'padding:8pt 0 3pt 0">'
            f'{escape(mo["simbolo"] or "?")} — {escape(mo["descripcion"] or "")}'
            f'  ({len(lista)} índice{"s" if len(lista) != 1 else ""})</p>'
            f'<table class="data" width="100%">'
            f'<tr>'
            f'<th style="text-align:center">Índice</th>'
            f'<th>Descripción</th>'
            f'<th style="text-align:right">% del monomio</th>'
            f'<th style="text-align:right">% del C.D.</th>'
            f'</tr>{filas}</table>'
        )

    if not bloques:
        return ''
    return (
        f'<p style="font-size:11pt;font-weight:700;color:{SLATE_900};'
        f'padding:14pt 0 2pt 0">Composición de los monomios</p>'
        f'<p style="font-size:8pt;color:#667885;padding:0 0 4pt 0">'
        f'Índices unificados agrupados en cada monomio. Al calcular el '
        f'reajuste, el índice de un monomio agrupado es el promedio de los '
        f'suyos ponderado por estos pesos.</p>'
        f'{bloques}'
    )


def filtrar_items_por_pids(items: list, solo_pids) -> list:
    """Recorta `items` a las partidas indicadas, **conservando los títulos
    padre** para que el extracto no pierda el contexto de sección, y con el
    subtotal de cada título **recalculado sobre lo que queda**.

    Se trabaja por POSICIÓN, no por código de ítem: en proyectos con varios
    sub-presupuestos los códigos se repiten (verificado en el seed: un
    proyecto con 1028 filas y solo 957 ítems únicos). Buscar por código
    arrastraría partidas homónimas de otro sub-presupuesto y sumaría sus
    montos en el título equivocado. Para cada partida elegida se toma el
    título ANTERIOR más cercano cuyo código sea prefijo del suyo.

    Con `solo_pids` vacío o None devuelve `items` tal cual.
    """
    if not solo_pids:
        return items
    solo_pids = set(solo_pids)

    conservar: set[int] = set()
    #: índice del título → total acumulado de las partidas elegidas que cuelgan
    aporte: dict[int, float] = {}

    for i, e in enumerate(items):
        p = e['partida']
        if p.get('es_titulo') or p['id'] not in solo_pids:
            continue
        conservar.add(i)
        partes = (p.get('item') or '').split('.')
        pendientes = {'.'.join(partes[:k]) for k in range(1, len(partes))}
        for j in range(i - 1, -1, -1):          # hacia atrás: el más cercano
            if not pendientes:
                break
            q = items[j]['partida']
            code = q.get('item') or ''
            if q.get('es_titulo') and code in pendientes:
                conservar.add(j)
                pendientes.discard(code)
                aporte[j] = aporte.get(j, 0) + (e.get('total') or 0)

    return [dict(e, total=aporte.get(i, 0)) if e['partida'].get('es_titulo')
            else dict(e)
            for i, e in enumerate(items) if i in conservar]


@con_moneda_del_proyecto
def _build_html_for(tipo: str, pid: int, solo_pids=None, sub=None) -> tuple[str, str, dict]:
    titulo, body, proy = _build_html_de_fabrica(tipo, pid, solo_pids, sub=sub)
    nombre = ((get_formato(pid).get('_tema') or {}).get('nombres') or {}).get(tipo)
    return (nombre if nombre and not solo_pids else titulo), body, proy


def _build_html_de_fabrica(tipo: str, pid: int, solo_pids=None, sub=None) -> tuple[str, str, dict]:
    """Devuelve (titulo, body_html, proy) para el tipo de reporte solicitado.

    `solo_pids` restringe el reporte a un subconjunto de partidas (impresión
    de la selección del árbol). El presupuesto pasa a modo **extracto**: sin
    pie de GG/utilidad/IGV, porque esos porcentajes son del proyecto entero y
    aplicarlos a una selección parcial daría un total que no existe.
    """
    proy = _proyecto_info(pid)
    items, totales = calcular_totales(pid)

    if solo_pids:
        # filtrar_items_por_pids ya deja los subtotales de los títulos
        # recalculados sobre las partidas que de verdad se imprimen.
        items = filtrar_items_por_pids(items, solo_pids)
        cd_sel = sum((e.get('total') or 0) for e in items
                     if not e['partida'].get('es_titulo'))
        totales = {'cd': cd_sel, 'gf': 0, 'utilidad': 0,
                   'subtotal': cd_sel, 'igv': 0, 'total': cd_sel}

    # Un solo sub-presupuesto (issue #77): sus partidas, su CD con el pie del
    # proyecto y su nombre en el encabezado. Ver `core.reporte_sub`.
    if sub is not None and tipo in _RS.TIPOS_PDF:
        items, totales, proy = _RS.aplicar(pid, proy, items, sub)
        if tipo in ('insumos', 'insumos_sub'):
            return ('Relación de Insumos',
                    _html_insumos(pid, proy, solo_ids=_RS.ids_hoja(items)),
                    proy)

    if tipo == 'memoria_descriptiva':
        return ('Memoria Descriptiva',
                _html_memoria_descriptiva(pid, proy),
                proy)
    if tipo == 'resumen':
        return ('Resumen Ejecutivo',
                _html_resumen_ejecutivo(pid, proy, items, totales),
                proy)
    if tipo == 'presupuesto':
        return ('Presupuesto' if not solo_pids else 'Presupuesto — extracto',
                _html_presupuesto(pid, proy, items, totales,
                                  extracto=bool(solo_pids)),
                proy)
    if tipo == 'presupuesto_formula':
        return ('Presupuesto por Fórmula Polinómica',
                _html_presupuesto_por_formula(pid, proy, items),
                proy)
    if tipo == 'presupuesto_cerrado':
        # Título neutro «Presupuesto» a propósito: el documento que el usuario
        # entrega a su cliente NO debe delatar que es un precio mayorado.
        return ('Presupuesto',
                _html_presupuesto(pid, proy, items, totales, todo_costo=True),
                proy)
    if tipo == 'acus':
        return ('Análisis de Costos Unitarios',
                _html_acus(pid, proy, items),
                proy)
    if tipo == 'metrados':
        return ('Hoja de Metrados',
                _html_metrados(pid, proy, items),
                proy)
    if tipo == 'metrados_acero':
        return ('Planilla de Acero',
                _html_metrados(pid, proy, items, solo_acero=True),
                proy)
    if tipo == 'insumos':
        return ('Relación de Insumos',
                _html_insumos(pid, proy),
                proy)
    if tipo == 'insumos_sub':
        return ('Relación de Insumos por Sub-presupuesto',
                _html_insumos(pid, proy, por_sub=True),
                proy)
    if tipo == 'especificaciones':
        return ('Especificaciones Técnicas',
                _html_especificaciones(pid, proy, items),
                proy)
    if tipo == 'gastos_generales':
        return ('Desagregado del Pie de Presupuesto',
                _html_gastos_generales(pid, proy, totales),
                proy)
    if tipo == 'formula_polinomica':
        return ('Fórmula Polinómica',
                _html_formula_polinomica(pid, proy),
                proy)
    if tipo == 'cronograma':
        return ('Cronograma — Diagrama Gantt',
                _html_cronograma(pid, proy, items),
                proy)
    if tipo == 'cronograma_valorizado':
        return ('Cronograma Valorizado',
                _html_cronograma_valorizado(
                    pid, proy, items,
                    escala=_BUILD_HTML_PAPER.get('escala', 'semana'),
                    paper=_BUILD_HTML_PAPER.get('paper', 'A4'),
                    orient=_BUILD_HTML_PAPER.get('orient', 'portrait'),
                    periodos_por_pagina=_BUILD_HTML_PAPER.get('periodos_por_pagina', 0),
                    show_fechas=_BUILD_HTML_PAPER.get('show_fechas', False),
                ),
                proy)
    if tipo == 'cronograma_curva_s':
        return ('Curva S de Avance Físico',
                _html_cronograma_curva_s(pid, proy, items),
                proy)
    if tipo == 'cronograma_adquisiciones':
        return ('Cronograma de Adquisiciones',
                _html_cronograma_adquisiciones(
                    pid, proy, items,
                    escala=_BUILD_HTML_PAPER.get('escala', 'semana'),
                    paper=_BUILD_HTML_PAPER.get('paper', 'A4'),
                    orient=_BUILD_HTML_PAPER.get('orient', 'portrait'),
                    periodos_por_pagina=_BUILD_HTML_PAPER.get('periodos_por_pagina', 0),
                    show_fechas=_BUILD_HTML_PAPER.get('show_fechas', False),
                ),
                proy)
    if tipo == 'completo_nucleo':
        # Núcleo del reporte completo: solo secciones no-cronograma.
        # Los cronogramas (Gantt, Valorizado, Adquisiciones, Curva S) se
        # generan aparte con sus renderizadores ricos y se mergean con pypdf
        # desde reportes_view.
        body = (
            _section_divider(1, 'Memoria Descriptiva',
                              'Documento descriptivo del proyecto: antecedentes, justificación, localización, metas, presupuesto y plazo.',
                              first=True) +
            _html_memoria_descriptiva(pid, proy) +
            _section_divider(2, 'Resumen Ejecutivo',
                              'Una página con KPIs, distribución MO/MAT/EQ y top 5 partidas.') +
            _html_resumen_ejecutivo(pid, proy, items, totales) +
            _section_divider(3, 'Presupuesto',
                              'Listado completo de partidas con metrados, precios y totales.') +
            _html_presupuesto(pid, proy, items, totales) +
            _section_divider(4, 'Desagregado del Pie de Presupuesto',
                              'Desglose del pie por rubro (GG, Supervisión, Expediente, Liquidación) con su detalle y subtotales.') +
            _html_gastos_generales(pid, proy, totales) +
            _section_divider(5, 'Relación de Insumos',
                              'Recursos consolidados por categoría y montos.') +
            _html_insumos(pid, proy) +
            _section_divider(6, 'Análisis de Costos Unitarios',
                              'ACU detallado de cada partida con sus recursos.') +
            _html_acus(pid, proy, items) +
            _section_divider(7, 'Hoja de Metrados',
                              'Detalle por partida con dimensiones y parciales.') +
            _html_metrados(pid, proy, items) +
            _section_divider(12, 'Especificaciones Técnicas',
                              'Texto técnico de cada partida con especificaciones.') +
            _html_especificaciones(pid, proy, items)
        )
        return ('Expediente Técnico — Reporte Completo', body, proy)

    if tipo == 'completo':
        body = (
            _section_divider(1, 'Memoria Descriptiva',
                              'Documento descriptivo del proyecto: antecedentes, justificación, localización, metas, presupuesto y plazo.',
                              first=True) +
            _html_memoria_descriptiva(pid, proy) +
            _section_divider(2, 'Resumen Ejecutivo',
                              'Una página con KPIs, distribución MO/MAT/EQ y top 5 partidas.') +
            _html_resumen_ejecutivo(pid, proy, items, totales) +
            _section_divider(3, 'Presupuesto',
                              'Listado completo de partidas con metrados, precios y totales.') +
            _html_presupuesto(pid, proy, items, totales) +
            _section_divider(4, 'Desagregado del Pie de Presupuesto',
                              'Desglose del pie por rubro (GG, Supervisión, Expediente, Liquidación) con su detalle y subtotales.') +
            _html_gastos_generales(pid, proy, totales) +
            _section_divider(5, 'Relación de Insumos',
                              'Recursos consolidados por categoría y montos.') +
            _html_insumos(pid, proy) +
            _section_divider(6, 'Análisis de Costos Unitarios',
                              'ACU detallado de cada partida con sus recursos.') +
            _html_acus(pid, proy, items) +
            _section_divider(7, 'Hoja de Metrados',
                              'Detalle por partida con dimensiones y parciales.') +
            _html_metrados(pid, proy, items) +
            _section_divider(8, 'Cronograma — Diagrama Gantt',
                              'Tabla y barras Gantt con duración, inicio, fin y predecesoras.') +
            _html_cronograma(pid, proy, items) +
            _section_divider(9, 'Cronograma — Valorizado',
                              'Distribución del costo por semana o mes a lo largo del plazo.') +
            _html_cronograma_valorizado(pid, proy, items) +
            _section_divider(10, 'Cronograma — Adquisiciones',
                              'Insumos a comprar por período, agrupados por categoría.') +
            _html_cronograma_adquisiciones(pid, proy, items) +
            _section_divider(11, 'Cronograma — Curva S',
                              'Avance acumulado del proyecto en porcentaje, gráfico y tabla.') +
            _html_cronograma_curva_s(pid, proy, items) +
            _section_divider(12, 'Especificaciones Técnicas',
                              'Texto técnico de cada partida con especificaciones.') +
            _html_especificaciones(pid, proy, items)
        )
        return ('Expediente Técnico — Reporte Completo', body, proy)

    raise ValueError(f"Tipo de reporte desconocido: {tipo}")


@con_moneda_del_proyecto
def _especificaciones_chunked(pid: int, with_cover: bool,
                                  paper: str = 'A4', orient: str = 'portrait',
                                  solo_pids=None, sub=None):
    """Helper común para especificaciones: prepara proy + chunks + renderer."""
    proy = _proyecto_info(pid)
    items, _ = calcular_totales(pid)
    if sub is not None:             # un solo sub-presupuesto (#77)
        items, _, proy = _RS.aplicar(pid, proy, items, sub)
    if solo_pids:
        # Impresión de la selección del árbol: sin este filtro, el camino
        # chunked imprimía las especificaciones del proyecto ENTERO aunque
        # el resto de reportes sí respetara la selección.
        items = filtrar_items_por_pids(items, solo_pids)
    chunks = chunks_especificaciones(pid, proy, items)
    if not chunks:
        # Fallback al render normal para mostrar el mensaje "sin specs"
        return None
    renderer = _PdfRenderer(proy, 'Especificaciones Técnicas',
                              with_cover=with_cover, paper=paper, orient=orient)
    # El título "Especificaciones Técnicas" ya aparece en el header de cada
    # página — no lo duplicamos en el cuerpo (ahorra una página casi vacía).
    title_html = ''
    return renderer, title_html, chunks


#: Los que suelen salir largos y con saltos forzados: se reparten en procesos
#: (core/pdf_paralelo), que se arrancan antes de armar el HTML.
_TIPOS_GRANDES = {'completo', 'cronograma_valorizado', 'cronograma_adquisiciones'}


@con_moneda_del_proyecto
def generar_pdf(tipo: str, pid: int, *, with_cover: bool = True,
                  paper: str = 'A4', orient: str = 'portrait',
                  solo_pids=None, sub=None) -> io.BytesIO:
    """Genera un PDF en memoria para el tipo y proyecto dado.

    `solo_pids` restringe el reporte a esas partidas (ver `_build_html_for`).
    `sub` lo restringe a un sub-presupuesto (`core.reporte_sub`, issue #77).
    """
    _BUILD_HTML_PAPER['paper'] = paper
    _BUILD_HTML_PAPER['orient'] = orient
    if tipo == 'especificaciones':
        prep = _especificaciones_chunked(pid, with_cover, paper=paper,
                                         orient=orient, solo_pids=solo_pids,
                                         sub=sub)
        if prep is not None:
            renderer, title_html, chunks = prep
            return renderer.render_chunks_to_buffer(title_html, chunks)
    if tipo in _TIPOS_GRANDES and _COMPUESTO is None:
        from core import pdf_paralelo   # que arranquen mientras se arma el HTML
        pdf_paralelo.precalentar()
    titulo, body, proy = _build_html_for(tipo, pid, solo_pids, sub=sub)
    renderer = _PdfRenderer(proy, titulo, with_cover=with_cover,
                              paper=paper, orient=orient)
    renderer.por_bloques = tipo in _TIPOS_POR_BLOQUES
    return renderer.render_to_buffer(body)


@con_moneda_del_proyecto
def generar_pdf_archivo(tipo: str, pid: int, out_path: str, **kw):
    """Genera un PDF y lo guarda en disco.

    `pie_offset` / `pie_total` permiten numeración continua cuando este PDF
    forma parte de un compuesto (Reporte Completo merged): el footer mostrará
    `Página {index+offset+1} de {pie_total}`.

    Qt no avisa si no pudo escribir (disco lleno, cuota): el PDF quedaba
    cortado y se daba por bueno. Se comprueba que termine en %%EOF.
    """
    _generar_pdf_archivo(tipo, pid, out_path, **kw)
    comprobar_pdf_completo(out_path)


def comprobar_pdf_completo(ruta: str) -> None:
    from utils.i18n import tr
    try:
        with open(ruta, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 1024))
            completo = b'%%EOF' in f.read()
    except OSError:
        completo = False
    if not completo:
        raise OSError(tr("El PDF quedó incompleto: no se pudo escribir entero "
                         "(¿disco lleno?)."))


def _generar_pdf_archivo(tipo: str, pid: int, out_path: str, *,
                         with_cover: bool = True,
                         paper: str = 'A4', orient: str = 'portrait',
                         pie_offset: int = 0, pie_total: int | None = None,
                         solo_pids=None, sub=None):
    _BUILD_HTML_PAPER['paper'] = paper
    _BUILD_HTML_PAPER['orient'] = orient
    _pids_fichas = solo_pids        # fichas adjuntas: solo las del sub (#77)
    if tipo == 'especificaciones' and sub is not None and not solo_pids:
        _pids_fichas = _RS.ids_partidas(pid, sub) or [0]   # [] = «todas»
    if tipo == 'especificaciones':
        prep = _especificaciones_chunked(pid, with_cover, paper=paper,
                                         orient=orient, solo_pids=solo_pids,
                                         sub=sub)
        if prep is not None:
            renderer, title_html, chunks = prep
            renderer.pie_offset = int(pie_offset or 0)
            renderer.pie_total  = int(pie_total) if pie_total else None
            renderer.render_chunks_to_file(title_html, chunks, out_path)
            _anexar_fichas_especificaciones(pid, out_path, pie_offset, pie_total,
                                            solo_pids=_pids_fichas)
            return
    if tipo in _TIPOS_GRANDES and _COMPUESTO is None:
        from core import pdf_paralelo   # que arranquen mientras se arma el HTML
        pdf_paralelo.precalentar()
    titulo, body, proy = _build_html_for(tipo, pid, solo_pids, sub=sub)
    renderer = _PdfRenderer(proy, titulo, with_cover=with_cover,
                              paper=paper, orient=orient,
                              pie_offset=pie_offset, pie_total=pie_total)
    renderer.por_bloques = tipo in _TIPOS_POR_BLOQUES
    renderer.render_to_file(body, out_path)
    if tipo == 'especificaciones':
        _anexar_fichas_especificaciones(pid, out_path, pie_offset, pie_total,
                                        solo_pids=_pids_fichas)


def _anexar_fichas_especificaciones(pid: int, out_path: str,
                                    pie_offset=0, pie_total=None,
                                    solo_pids=None):
    """Fusiona al final del reporte de Especificaciones las fichas técnicas
    (PDF) adjuntas a las partidas, en orden de ítem y sin repetir archivo.

    SOLO en el export suelto: dentro del Reporte Completo (pie_offset/
    pie_total puestos) los anexos caerían en MEDIO del documento merged y
    además romperían la numeración global de páginas, que se calcula antes.

    `solo_pids` (impresión de la selección del árbol) limita las fichas a
    las partidas seleccionadas — igual que el cuerpo del reporte.
    """
    if pie_offset or pie_total:
        return
    import os
    from core import adjuntos as ADJ
    conn = get_db()
    try:
        partidas = conn.execute(
            """SELECT id FROM partidas_ppto
               WHERE proyecto_id=? AND es_titulo=0
                 AND COALESCE(spec_adjuntos, '') != ''
               ORDER BY item""", (pid,)).fetchall()
    finally:
        conn.close()
    if solo_pids:
        solo_pids = set(solo_pids)
        partidas = [p for p in partidas if p['id'] in solo_pids]
    rutas, vistas = [], set()
    for p in partidas:
        for f in ADJ.spec_adjuntos(p['id']):
            ruta = f.get('ruta') or ''
            if ruta and ruta not in vistas and os.path.exists(ruta):
                vistas.add(ruta)
                rutas.append(ruta)
    if not rutas:
        return
    try:
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.append(out_path)
        anexadas = 0
        for ruta in rutas:
            try:
                writer.append(ruta)
                anexadas += 1
            except Exception:
                continue
        if anexadas:
            with open(out_path, 'wb') as fh:
                writer.write(fh)
    except Exception:
        pass  # sin anexos antes que sin reporte


# ── Control de Obra · reporte de Valorización (generado DESDE la vista, no en
#    el Centro de Reportes — es por período, no del expediente) ───────────────

@con_moneda_del_proyecto
def _html_valorizacion(val: dict, proy: dict, filas: list, resumen: dict) -> str:
    """Cuerpo HTML de la valorización: tabla Base · Anterior · Actual ·
    Acumulado · Saldo por partida, con subtotales de título y fila TOTAL.
    Reusa las clases CSS de `table.data` (mismo look que el resto de reportes).
    """
    sym = _moneda_simbolo(proy.get('moneda') or 'Soles')
    dm = get_decimales_metrado()
    dp = get_decimales_ppto()
    _o, _od, _os = _brand_colors()

    def m(v):
        return _fmt(v, dm) if v is not None else ""

    def d(v):
        return _fmt(v, dp) if v is not None else ""

    def _fch(iso):
        """yyyy-MM-dd → dd/MM/yyyy para mostrar."""
        if not iso:
            return ""
        p = str(iso).split('-')
        return (f"{p[2]}/{p[1]}/{p[0]}"
                if (len(p) == 3 and len(p[0]) == 4) else str(iso))

    # ── Paleta (espejo del reporte valorizado del cronograma) ───────────────
    BANANA = "#FFF9CC"           # grupo «Actual» (período en curso)
    GHBG = "#F1F5F9"             # fondo de cabeceras de grupo
    GRID = "#CBD5E1"             # gridline sutil
    _NIVEL = colores_titulos()       # el esquema activo, como en Presupuesto
    BORDER_TD = f'border-bottom:0.4pt solid {GRID};'

    parts = []
    parts.append(f'<h2 align="center" style="text-align:center">'
                 f'Valorización N° {val["numero"]}</h2>')
    sub = []
    if val.get('periodo_desde') or val.get('periodo_hasta'):
        sub.append(f'Período: {escape(_fch(val["periodo_desde"]))} '
                   f'al {escape(_fch(val["periodo_hasta"]))}')
    sub.append(f'Avance físico acumulado: <b>{fmt_pct(resumen.get("pct_fisico", 0), 2)}</b>')
    parts.append(f'<p align="center" style="text-align:center;color:{SLATE_700};'
                 f'font-size:10pt">{" &nbsp;·&nbsp; ".join(sub)}</p>')

    # ── Estructura de columnas de valor (con separadores entre grupos) ──────
    SEP = object()
    layout = [('base', 'metr'), ('base', 'pu'), ('base', 'parc'), SEP,
              ('ant', 'metr'), ('ant', 'val'), ('ant', 'pct'), SEP,
              ('act', 'metr'), ('act', 'val'), ('act', 'pct'), SEP,
              ('acu', 'metr'), ('acu', 'val'), ('acu', 'pct'), SEP,
              ('sal', 'metr'), ('sal', 'val'), ('sal', 'pct')]
    groups = [('Contractual (Base)', 3, False), ('Anterior', 3, False),
              ('Actual', 3, True), ('Acumulado', 3, False), ('Saldo', 3, False)]
    _SUB = {'metr': 'Metr.', 'pu': 'P.U.', 'parc': 'Parcial',
            'val': 'Valor.', 'pct': '%'}
    # Ancho fijo por sub-columna (px) — QTextDocument lo respeta mejor que el
    # padding. Es un MÍNIMO: un monto más ancho ensancha su columna, y como
    # el «padding:4pt 3pt 4pt 8pt» de las celdas (en pt) no hace nada, la
    # cifra quedaba pegada a la de al lado («1,0016.440,00» = metrado 1,00 +
    # P.U. 16.440,00, aun con montos normales en pesos). Por eso la celda de
    # valor que sigue a otra (o a Und) lleva además `_HUECO_MONTO` (3.2.8), y
    # los mínimos de Metr. y % bajaron (40→34, 46→36 px: les sobraba) para
    # que la descripción no pierda ancho.
    _W = {'metr': 34, 'pu': 46, 'parc': 52, 'val': 52, 'pct': 36}
    SEP_H = ('<th rowspan="2" width="2" style="background:#94A3B8;padding:0;'
             'font-size:1px"></th>')
    SEP_TD = '<td width="2" style="background:#94A3B8;padding:0;font-size:1px"></td>'

    def _valor(f, grp, fld, es_tit):
        if es_tit and fld in ('metr', 'pu'):
            return ''
        base = f.get('base_val') or 0

        def _pct(v):   # % del valor sobre la base contractual (como la pantalla)
            return fmt_pct((v or 0) / base * 100 if base else 0, 2)

        if grp == 'base':
            return {'metr': m(f['base_metr']), 'pu': d(f['precio_unitario']),
                    'parc': d(f['base_val'])}[fld]
        if grp == 'ant':
            return {'metr': m(f['ant_metr']), 'val': d(f['ant_val']),
                    'pct': _pct(f['ant_val'])}[fld]
        if grp == 'act':
            return {'metr': m(f['act_metr']), 'val': d(f['act_val']),
                    'pct': _pct(f['act_val'])}[fld]
        if grp == 'acu':
            return {'metr': m(f['acu_metr']), 'val': d(f['acu_val']),
                    'pct': fmt_pct(f["pct"], 2)}[fld]
        return {'metr': m(f['sal_metr']), 'val': d(f['sal_val']),
                'pct': _pct(f['sal_val'])}[fld]

    # ── Cabecera de 2 niveles ───────────────────────────────────────────────
    fix_css = (f'background:{GHBG};color:{SLATE_900};font-weight:700;'
               f'font-size:7.5pt;padding:5pt 6pt;border-bottom:1.5pt solid {_o};')
    gh = [f'<th rowspan="2" style="{fix_css}text-align:left">Ítem</th>',
          f'<th rowspan="2" style="{fix_css}text-align:left">Descripción</th>',
          f'<th rowspan="2" style="{fix_css}text-align:center">Und</th>']
    for gi, (glbl, gspan, ban) in enumerate(groups):
        bg = BANANA if ban else GHBG
        gh.append(f'<th colspan="{gspan}" style="background:{bg};color:{SLATE_900};'
                  f'font-weight:700;font-size:7.5pt;padding:4pt 6pt;'
                  f'border-bottom:1.5pt solid {_o};text-align:center">{glbl}</th>')
        if gi < len(groups) - 1:
            gh.append(SEP_H)
    sh = []
    for col in layout:
        if col is SEP:
            continue   # cubierto por SEP_H (rowspan 2)
        grp, fld = col
        bg = BANANA if grp == 'act' else GHBG
        sh.append(f'<th width="{_W[fld]}" style="background:{bg};color:{SLATE_700};'
                  f'font-weight:700;font-size:6.5pt;padding:2pt 4pt;'
                  f'border-bottom:1.5pt solid {_o};text-align:right">{_SUB[fld]}</th>')

    # ── Filas ────────────────────────────────────────────────────────────────
    rows = []
    _dots = [(f.get('item') or '').count('.') for f in filas if not f['es_titulo']]
    _min_dots = min(_dots) if _dots else 0
    partida_idx = 0

    def _fila(f, *, total=False):
        es_tit = bool(f['es_titulo']) or total
        if total:
            niv, cel_desc = 1, 'TOTAL'
            item = ''
        else:
            niv = f.get('nivel', 1) if es_tit else 1
            item = escape(f['item'] or '')
            cel_desc = escape(f['descripcion'] or '')
        if es_tit:
            col = _NIVEL.get(min(max(niv, 1), N_NIVELES), _NIVEL[N_NIVELES])
            deco = 'text-transform:uppercase;letter-spacing:0.4pt;' if niv <= 1 else ''
            btop = f'border-top:1.2pt solid {SLATE_700};' if (niv <= 1 or total) else ''
            base_css = (f'{BORDER_TD}{btop}padding:5pt 6pt;color:{col};'
                        f'font-weight:700;font-size:8pt;{deco}')
            it_css = base_css; ds_css = base_css
            # En títulos, los VALORES van en negro (no el color de nivel); el
            # color de nivel queda solo en Ítem/Descripción.
            def cell_css(grp, hueco):
                bg = BANANA if grp == 'act' else 'white'
                return (f'{BORDER_TD}{btop}padding:5pt 3pt 5pt 8pt;color:{SLATE_900};'
                        f'font-weight:700;font-size:7pt;background:{bg};'
                        f'text-align:right;white-space:nowrap;'
                        f'{_HUECO_MONTO if hueco else ""}')
            row_bg = 'white'
        else:
            partidas_bg = '#FBFCFD' if (partida_idx % 2) else 'white'
            row_bg = partidas_bg
            it_css = f'{BORDER_TD}padding:4pt 6pt;color:{SLATE_900};font-size:7.5pt;background:{row_bg};'
            depth = max(0, (f.get('item') or '').count('.') - _min_dots)
            ds_inner = escape(f['descripcion'] or '')
            ds_css = it_css
            def cell_css(grp, hueco):
                bg = BANANA if grp == 'act' else row_bg
                return (f'{BORDER_TD}padding:4pt 3pt 4pt 8pt;color:{SLATE_900};'
                        f'font-size:6.8pt;background:{bg};text-align:right;'
                        f'white-space:nowrap;'
                        f'{_HUECO_MONTO if hueco else ""}')
        # Ítem, Descripción, Und
        r = [f'<td style="{it_css}">{item}</td>',
             f'<td style="{ds_css}">{cel_desc}</td>',
             f'<td style="{it_css}text-align:center">'
             f'{"" if es_tit else escape(f.get("unidad") or "")}</td>']
        # El hueco en TODAS las celdas de valor: también tras una divisoria
        # de grupo, donde la barra (2 px) no separa nada y el metrado más
        # ancho de la columna quedaba a 1,9 pt de ella («|216.00»).
        for col in layout:
            if col is SEP:
                r.append(SEP_TD); continue
            grp, fld = col
            r.append(f'<td width="{_W[fld]}" style="{cell_css(grp, True)}">'
                     f'{_valor(f, grp, fld, es_tit)}</td>')
        return '<tr>' + ''.join(r) + '</tr>'

    for f in filas:
        if not f['es_titulo']:
            partida_idx += 1
        rows.append(_fila(f))
    # Fila TOTAL (usa el resumen; se arma como un "fila título" con sus valores).
    tot = {'es_titulo': True, 'nivel': 1, 'item': '', 'descripcion': 'TOTAL',
           'unidad': '', 'base_metr': None, 'precio_unitario': None,
           'base_val': resumen.get('base_val'), 'ant_metr': None,
           'ant_val': resumen.get('ant_val'), 'act_metr': None,
           'act_val': resumen.get('act_val'), 'acu_metr': None,
           'acu_val': resumen.get('acu_val'), 'pct': resumen.get('pct_fisico', 0),
           'sal_metr': None, 'sal_val': resumen.get('sal_val')}
    rows.append(_fila(tot, total=True))

    parts.append(
        '<table border="0" cellspacing="0" cellpadding="0" width="100%">'
        f'<thead><tr>{"".join(gh)}</tr><tr>{"".join(sh)}</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>')
    return "\n".join(parts)


@con_moneda_del_proyecto
def _html_kardex_material(pid: int, f: dict, dm: int, colors) -> str:
    """Una hoja de KÁRDEX DE ALMACÉN para un material: cabecera Material/Unidad +
    tabla Fecha · Entradas · Salidas · Saldos · Observaciones (saldo corrido)."""
    import core.almacen as _alm
    _o, _od, _os = colors

    def m(v):
        return _fmt(v, dm) if v not in (None, 0, 0.0) else ""

    movs = _alm.kardex(pid, f['recurso_id'])
    filas_html = []
    for mv in movs:
        filas_html.append(
            '<tr>'
            f'<td class="c">{escape(_dmy(mv["fecha"]))}</td>'
            f'<td class="r">{m(mv["entrada"])}</td>'
            f'<td class="r">{m(mv["salida"])}</td>'
            f'<td class="r">{_fmt(mv["saldo"], dm)}</td>'
            f'<td>{escape(mv["observacion"] or "")}</td>'
            '</tr>')
    # Filas en blanco para poder anotar a mano (como el formato físico).
    for _ in range(max(0, 6 - len(movs))):
        filas_html.append('<tr><td>&nbsp;</td><td></td><td></td><td></td><td></td></tr>')
    cab = (f'<p style="margin:2pt 0"><b>MATERIAL:</b> '
           f'{escape(f["descripcion"] or "")} &nbsp;&nbsp;&nbsp;'
           f'<b>UNIDAD:</b> {escape(f["unidad"] or "")}</p>')
    tabla = (
        '<table class="data" width="100%"><thead>'
        f'<tr><th style="background:{_os};text-align:center;width:18%">FECHA</th>'
        f'<th style="background:{_os};text-align:center;width:14%">ENTRADAS</th>'
        f'<th style="background:{_os};text-align:center;width:14%">SALIDAS</th>'
        f'<th style="background:{_os};text-align:center;width:14%">SALDOS</th>'
        f'<th style="background:{_os};text-align:center">OBSERVACIONES</th></tr></thead>'
        f'<tbody>{"".join(filas_html)}</tbody></table>')
    return cab + tabla


def _html_firmas_almacen(colors) -> str:
    """Bloque de firmas del kárdex: Residente · Supervisor · Almacenero de obra."""
    _o, _od, _os = colors
    cel = ('<td align="center" style="padding-top:34pt;font-size:9pt;'
           'color:#555">______________________<br/>{}</td>')
    return ('<table width="100%" style="margin-top:24pt"><tr>'
            + cel.format('RESIDENTE') + cel.format('SUPERVISOR')
            + cel.format('ALMACENERO DE OBRA') + '</tr></table>')


@con_moneda_del_proyecto
def _html_almacen(proy: dict, filas: list, pid: int = None) -> str:
    """Cuerpo HTML del kárdex de materiales: RESUMEN (por insumo, Pedido ·
    Ingresado · Consumido · Stock · Por llegar) + una hoja de KÁRDEX por material
    con movimiento (Fecha · Entradas · Salidas · Saldos · Observaciones)."""
    dm = get_decimales_metrado()
    _o, _od, _os = _brand_colors()

    def m(v):
        return _fmt(v, dm) if v is not None else ""

    def _tabla_resumen(grupo):
        rows = []
        for i, f in enumerate(grupo):
            zebra = ' class="alt"' if (i % 2) else ''
            stock_neg = f['stock'] < -1e-6
            st = (f'<b style="color:#B71C1C">{m(f["stock"])}</b>' if stock_neg
                  else m(f['stock']))
            rows.append(
                f'<tr{zebra}>'
                f'<td>{escape(f["descripcion"] or "")}</td>'
                f'<td class="c">{escape(f["unidad"] or "")}</td>'
                f'<td class="r">{m(f["pedido"])}</td>'
                f'<td class="r">{m(f["ingresado"])}</td>'
                f'<td class="r">{m(f["consumido"])}</td>'
                f'<td class="r">{st}</td>'
                f'<td class="r">{m(f["por_llegar"])}</td>'
                f'</tr>')
        return (
            '<table class="data" width="100%"><thead>'
            f'<tr><th style="background:{_os}">Insumo</th>'
            f'<th style="background:{_os}">Und</th>'
            f'<th style="background:{_os};text-align:right">Pedido</th>'
            f'<th style="background:{_os};text-align:right">Ingresado</th>'
            f'<th style="background:{_os};text-align:right">Consumido</th>'
            f'<th style="background:{_os};text-align:right">Stock</th>'
            f'<th style="background:{_os};text-align:right">Por llegar</th>'
            '</tr></thead>'
            f'<tbody>{"".join(rows) or "<tr><td>—</td></tr>"}</tbody></table>')

    con_req = [f for f in filas if (f.get('pedido') or 0) > 1e-6]
    sin_req = [f for f in filas if (f.get('pedido') or 0) <= 1e-6]

    def _subtit(txt):
        return (f'<p style="color:{_od};font-size:11pt;font-weight:700;'
                f'margin:10pt 0 3pt 0">{txt}</p>')

    parts = ['<h2>Control de materiales — Kárdex de obra</h2>']
    if con_req:
        parts.append(_subtit("Pedidos en requerimientos"))
        parts.append(_tabla_resumen(con_req))
    if sin_req:
        parts.append(_subtit("Otros — sin requerimiento"))
        parts.append(_tabla_resumen(sin_req))
    if not con_req and not sin_req:
        parts.append(_tabla_resumen([]))

    # ── Kárdex por material (solo los que tuvieron movimiento) ───────────────
    if pid is not None:
        con_mov = [f for f in filas
                   if (f.get('ingresado') or 0) > 1e-6 or (f.get('consumido') or 0) > 1e-6]
        if con_mov:
            parts.append('<p class="pagebreak">&nbsp;</p>')
            parts.append('<h2>Kárdex de almacén por material</h2>')
            for i, f in enumerate(con_mov):
                if i:
                    parts.append('<p style="font-size:12pt;margin:0">&nbsp;</p>')
                parts.append(_html_kardex_material(pid, f, dm, (_o, _od, _os)))
            parts.append(_html_firmas_almacen((_o, _od, _os)))
    return "\n".join(parts)


@con_moneda_del_proyecto
def generar_almacen_pdf(pid: int, out_path: str, *, paper: str = 'A4'):
    """PDF del kárdex de materiales (control de almacén) del proyecto."""
    import core.requerimientos as _req
    proy = _proyecto_info(pid)
    filas = _req.control_almacen(pid)
    body = _html_almacen(proy, filas, pid)
    renderer = _PdfRenderer(proy, "Control de materiales", with_cover=False,
                            paper=paper, orient='portrait')
    renderer.render_to_file(body, out_path)


_MESES_ES = ['ENERO', 'FEBRERO', 'MARZO', 'ABRIL', 'MAYO', 'JUNIO', 'JULIO',
             'AGOSTO', 'SEPTIEMBRE', 'OCTUBRE', 'NOVIEMBRE', 'DICIEMBRE']
_DIAS_ES = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado',
            'domingo']


def _fecha_larga_es(iso: str) -> str:
    """«yyyy-MM-dd» → «Lunes 24 de junio de 2026»."""
    from datetime import date
    p = str(iso or '').split('-')
    if len(p) == 3 and len(p[0]) == 4:
        try:
            d = date(int(p[0]), int(p[1]), int(p[2]))
            return (f"{_DIAS_ES[d.weekday()].capitalize()} {int(p[2])} de "
                    f"{_MESES_ES[int(p[1]) - 1].lower()} de {p[0]}")
        except ValueError:
            pass
    return str(iso or '')


@con_moneda_del_proyecto
def _html_cuaderno(proy: dict, pid: int, parte_ids: list) -> str:
    """Cuerpo HTML del cuaderno de obra: un asiento por día (mano de obra,
    actividades, materiales/equipos/servicios, observaciones)."""
    import core.parte_diario as _pd
    dm = get_decimales_metrado()
    _o, _od, _os = _brand_colors()
    SZ = "10pt"   # tamaño único para todo el cuerpo del asiento
    # Título centrado.
    parts = ['<h2 align="center" style="text-align:center">Cuaderno de obra</h2>']
    primero = True

    def _rotulo(txt):
        """Rótulo de sección con viñeta (bloque propio)."""
        return (f'<p style="font-size:{SZ};margin:6pt 0 2pt 0">'
                f'<b>•&nbsp;&nbsp;{escape(txt)}</b></p>')

    for pidx in parte_ids:
        parte = _pd.get_parte(pidx)
        if not parte:
            continue
        mo = _pd.get_recursos_dia(pidx, 'mo')
        acts = _pd.get_actividades_dia(pidx)
        recursos = {c: _pd.get_recursos_dia(pidx, c) for c in ('mat', 'eq', 'sc')}
        obs = (parte.get('observaciones') or '').strip()
        # Omitir días SIN nada registrado (no ensuciar el reporte con asientos
        # vacíos: ni mano de obra, ni actividades, ni insumos, ni incidencias).
        if not (mo or acts or any(recursos.values()) or obs):
            continue
        if not primero:   # espacio entre un día y el siguiente
            parts.append('<p style="font-size:14pt; margin:0">&nbsp;</p>')
        primero = False
        parts.append(f'<h3 style="color:{_od};margin-top:14pt;'
                     f'border-bottom:1pt solid {_os};padding-bottom:2pt">'
                     f'Asiento del día — {escape(_fecha_larga_es(parte["fecha"]))}'
                     f'</h3>')
        if mo:
            txt = " · ".join(
                escape(f"{_cant(x['cantidad'])} {x['descripcion']}".strip())
                for x in mo)
            parts.append(f'<p style="font-size:{SZ};margin:6pt 0 2pt 0">'
                         f'<b>•&nbsp;&nbsp;Mano de obra:</b> {txt}</p>')
        if acts:
            parts.append(_rotulo("Actividades realizadas:"))
            rows = "".join(
                f'<tr><td width="64" style="font-size:{SZ}">{escape(a["item"] or "")}</td>'
                f'<td style="font-size:{SZ}">{escape(a["descripcion"] or "")}</td>'
                f'<td width="80" class="r" style="font-size:{SZ}">{_fmt(a["metrado_dia"], dm)}</td>'
                f'<td width="54" class="c" style="font-size:{SZ}">{escape(a["unidad"] or "")}</td></tr>'
                for a in acts)
            parts.append(
                '<table class="data" width="100%"><thead>'
                f'<tr><th width="64" style="background:{_os};font-size:{SZ}">Ítem</th>'
                f'<th style="background:{_os};font-size:{SZ}">Actividad realizada</th>'
                f'<th width="80" style="background:{_os};text-align:right;font-size:{SZ}">Metrado</th>'
                f'<th width="54" style="background:{_os};text-align:center;font-size:{SZ}">Und</th>'
                '</tr></thead>'
                f'<tbody>{rows}</tbody></table>')
        for clase, tit in (('mat', 'Materiales'), ('eq', 'Equipos'),
                           ('sc', 'Servicios')):
            rs = recursos.get(clase)
            if rs:
                txt = " · ".join(
                    escape(" ".join(s for s in (
                        x['descripcion'], _fmt(x['cantidad'], dm), x['unidad'])
                        if s).strip()) for x in rs)
                parts.append(f'<p style="font-size:{SZ};margin:6pt 0 2pt 0">'
                             f'<b>•&nbsp;&nbsp;{tit}:</b> {txt}</p>')
        if obs:
            parts.append(_rotulo("Observaciones:"))
            parts.append(f'<p style="font-size:{SZ};margin:0 0 0 14pt;'
                         f'white-space:pre-wrap">{escape(obs)}</p>')
    if len(parts) == 1:
        parts.append('<p>No hay partes para los días seleccionados.</p>')
    return "\n".join(parts)


def _cant(v):
    """Cantidad entera si es redonda, si no con 2 decimales."""
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        return "0"
    return str(int(round(v))) if abs(v - round(v)) < 1e-9 else _fmt(v, 2)


@con_moneda_del_proyecto
def generar_cuaderno_pdf(pid: int, parte_ids: list, out_path: str, *,
                         paper: str = 'A4'):
    """PDF del cuaderno de obra para los días (partes) indicados."""
    proy = _proyecto_info(pid)
    body = _html_cuaderno(proy, pid, parte_ids)
    renderer = _PdfRenderer(proy, "Cuaderno de obra", with_cover=False,
                            paper=paper, orient='portrait')
    renderer.render_to_file(body, out_path)


def _png_curva_s_real_b64(d: dict, *, width: int = 720, height: int = 300,
                          vis: dict = None) -> str:
    """Renderiza la curva S programado/reprogramado/real (3 series) como PNG b64.
    `vis` = {'prog','reprog','real','pct'} controla qué series y las etiquetas de
    % se dibujan (espejo de los toggles del panel)."""
    if vis is None:
        vis = {'prog': True, 'reprog': True, 'real': True, 'pct': True}
    import base64
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
    img = QImage(width * 2, height * 2, QImage.Format_ARGB32)
    img.fill(Qt.white)
    p = QPainter(img); p.setRenderHint(QPainter.Antialiasing, True)
    ml, mr, mt, mb = 74, 30, 30, 64
    pl, pt = ml, mt
    pr, pb = width * 2 - mr, height * 2 - mb
    n = max(1, d.get('n_periods', 1))

    def px(x):
        return pl + (x / n) * (pr - pl)

    def py(v):
        return pb - (v / 100.0) * (pb - pt)

    p.setPen(QPen(QColor("#E2E8F0"), 1, Qt.DashLine))
    f = QFont('Inter', 15); p.setFont(f)
    for g in (0, 25, 50, 75, 100):
        y = py(g)
        p.setPen(QPen(QColor("#E2E8F0"), 1, Qt.DashLine))
        p.drawLine(int(pl), int(y), int(pr), int(y))
        p.setPen(QColor("#475569"))
        p.drawText(QRectF(10, y - 14, ml - 18, 28), Qt.AlignRight | Qt.AlignVCenter,
                   f"{g}%")
    p.setPen(QPen(QColor("#475569"), 2))
    p.drawLine(int(pl), int(pb), int(pr), int(pb))
    labels = d.get('labels', [])
    for i in range(1, n + 1):
        x = px(i)
        p.setPen(QColor("#94A3B8"))
        lab = labels[i - 1] if i <= len(labels) else str(i)
        p.drawText(QRectF(x - 55, pb + 8, 110, 26), Qt.AlignCenter, lab)

    series = [('prog_pts', 'prog', "#3689E6", Qt.SolidLine, 'Programado', -42),
              ('reprog_pts', 'reprog', "#8E44AD", Qt.DashLine, 'Reprogramado', -42),
              ('real_pts', 'real', "#F37329", Qt.SolidLine, 'Real', 12)]
    leyenda = []
    for key, vkey, col, estilo, lbl, dy in series:
        if not vis.get(vkey, True):
            continue   # serie oculta por el toggle del panel
        pts = d.get(key, [])
        if len(pts) <= 1:
            continue
        leyenda.append((col, estilo, lbl))
        poly = QPolygonF([QPointF(px(x), py(v)) for x, v in pts])
        p.setPen(QPen(QColor(col), 4, estilo)); p.setBrush(Qt.NoBrush)
        p.drawPolyline(poly)
        p.setBrush(QColor(col)); p.setPen(QColor(col))
        for x, v in pts[1:]:
            p.drawEllipse(QPointF(px(x), py(v)), 5, 5)
        # Etiquetas de % por punto (chip blanco, borde del color), si el toggle
        # «Mostrar %» está activo.
        if vis.get('pct', True):
            fl = QFont('Inter', 13); fl.setBold(True); p.setFont(fl)
            for x, v in pts[1:]:
                txt = f"{v:.0f}%"
                w = 20 + 11 * len(txt)
                cx, cy = px(x), py(v)
                cy_l = cy + dy
                if cy_l < 2:            # se saldría por arriba → ponla debajo
                    cy_l = cy + 14
                chip = QRectF(cx - w / 2, cy_l, w, 26)
                p.setPen(QPen(QColor(col), 1)); p.setBrush(QColor("white"))
                p.drawRoundedRect(chip, 5, 5)
                p.setPen(QColor("black")); p.drawText(chip, Qt.AlignCenter, txt)
    # Leyenda (caja arriba-izquierda).
    if leyenda:
        bx, by, rh = pl + 16, pt + 10, 30
        p.setPen(QPen(QColor("#CBD5E1"), 1)); p.setBrush(QColor(255, 255, 255, 235))
        p.drawRoundedRect(QRectF(bx, by, 250, 12 + rh * len(leyenda)), 8, 8)
        for i, (col, estilo, lbl) in enumerate(leyenda):
            cy = by + 6 + i * rh + rh / 2
            p.setPen(QPen(QColor(col), 4, estilo))
            p.drawLine(int(bx + 12), int(cy), int(bx + 52), int(cy))
            p.setPen(QColor("#273445"))
            p.drawText(QRectF(bx + 62, cy - 14, 180, 28),
                       Qt.AlignLeft | Qt.AlignVCenter, lbl)
    p.end()
    ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG"); buf.close()
    return base64.b64encode(ba.data()).decode('ascii')


@con_moneda_del_proyecto
def _html_curva_s(proy: dict, d: dict, *, vis: dict = None) -> str:
    """Cuerpo HTML de la Curva S real: gráfico (PNG) + tabla por período con
    Programado · Reprogramado · Real (Monto·%Ejec·%Acum) y Desviación.
    `vis` = {'prog','reprog','real','pct'} muestra/oculta series y columnas
    (espejo de los toggles del panel)."""
    if vis is None:
        vis = {'prog': True, 'reprog': True, 'real': True, 'pct': True}
    dp = get_decimales_ppto()
    _o, _od, _os = _brand_colors()

    def mo(v):
        return _fmt(v, dp) if v is not None else ""

    def pc(v):
        return fmt_pct(v) if v is not None else ""

    img_b64 = _png_curva_s_real_b64(d, vis=vis)
    parts = ['<h2 align="center" style="text-align:center">'
             'Curva S — programado vs reprogramado vs real</h2>',
             f'<p style="text-align:center"><img src="data:image/png;base64,'
             f'{img_b64}" width="760"/></p>']
    # ── Paleta + separadores (mismo estilo que el reporte de Valorización) ──
    GHBG = "#F1F5F9"; GRID = "#CBD5E1"
    SEP_H = ('<th rowspan="2" width="2" style="background:#94A3B8;padding:0;'
             'font-size:1px"></th>')
    SEP_TD = '<td width="2" style="background:#94A3B8;padding:0;font-size:1px"></td>'
    _SUBS = ['Monto', '% Ejecutado', '% Acumulado']

    # Grupos activos según los toggles; «Desv.» acompaña a «Real».
    GROUPS = [('prog', 'Programado'), ('reprog', 'Reprogramado'), ('real', 'Real')]
    active = [(k, lbl) for k, lbl in GROUPS if vis.get(k, True)]
    show_desv = vis.get('real', True)

    # Cabecera de 2 niveles.
    fix_css = (f'background:{GHBG};color:{SLATE_900};font-weight:700;'
               f'font-size:8pt;padding:5pt 6pt;border-bottom:1.5pt solid {_o};')
    gh = [f'<th rowspan="2" style="{fix_css}text-align:left">Período</th>']
    for _k, glbl in active:
        gh.append(SEP_H)
        gh.append(f'<th colspan="3" style="{fix_css}text-align:center">{glbl}</th>')
    if show_desv:
        gh.append(SEP_H)
        gh.append(f'<th rowspan="2" style="{fix_css}text-align:right">Desv.</th>')
    sub_css = (f'background:{GHBG};color:{SLATE_700};font-weight:700;'
               f'font-size:7pt;padding:2pt 5pt;border-bottom:1.5pt solid {_o};'
               f'text-align:right;')
    sh = ''.join(f'<th style="{sub_css}">{s}</th>' for _k, _l in active for s in _SUBS)

    rows = []
    tp = {'p_mon': 0.0, 'r_mon': 0.0, 'x_mon': 0.0}
    ult = {'p_acu': None, 'r_acu': None, 'x_acu': None}

    def _row(label, gvals, desv, *, bg='', extra=''):
        """gvals = {grupo: [Monto, %Ej, %Ac]}. Emite solo los grupos activos."""
        base = (f'border-bottom:0.4pt solid {GRID};{extra}padding:4pt 6pt;'
                f'color:{SLATE_900};font-size:8pt;{bg}')
        r = [f'<td style="{base}text-align:left">{label}</td>']
        for k, _l in active:
            r.append(SEP_TD)
            for v in gvals[k]:
                r.append(f'<td style="{base}text-align:right">{v}</td>')
        if show_desv:
            r.append(SEP_TD)
            r.append(f'<td style="{base}text-align:right">{desv}</td>')
        return '<tr>' + ''.join(r) + '</tr>'

    for i, f in enumerate(d.get('filas', [])):
        bg = 'background:#FBFCFD;' if (i % 2) else ''
        dv = f.get('desviacion')
        dvs = ""
        if dv is not None:
            col = "#B71C1C" if dv < -1e-6 else "#16A34A"
            dvs = f'<b style="color:{col}">{dv:+.1f}%</b>'
        for k in tp:
            if f.get(k) is not None:
                tp[k] += f[k]
        for k in ult:
            if f.get(k) is not None:
                ult[k] = f[k]
        gvals = {'prog': [mo(f["p_mon"]), pc(f["p_eje"]), pc(f["p_acu"])],
                 'reprog': [mo(f["r_mon"]), pc(f["r_eje"]), pc(f["r_acu"])],
                 'real': [mo(f["x_mon"]), pc(f["x_eje"]), pc(f["x_acu"])]}
        rows.append(_row(escape(f["label"]), gvals, dvs, bg=bg))
    # Fila TOTAL: negrita en NEGRO con borde superior (sin rojo ni subrayado).
    gtot = {'prog': [mo(tp["p_mon"]), "", pc(ult["p_acu"])],
            'reprog': [mo(tp["r_mon"]), "", pc(ult["r_acu"])],
            'real': [mo(tp["x_mon"]), "", pc(ult["x_acu"])]}
    rows.append(_row("TOTAL", gtot, "",
                     extra=f'font-weight:700;border-top:1.2pt solid {SLATE_700};'))

    parts.append(
        '<table border="0" cellspacing="0" cellpadding="0" width="100%">'
        f'<thead><tr>{"".join(gh)}</tr><tr>{sh}</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>')
    return "\n".join(parts)


@con_moneda_del_proyecto
def generar_curva_s_pdf(pid: int, out_path: str, *, base: str = 'mes_cal',
                        paper: str = 'A4', vis: dict = None):
    """PDF de la Curva S real (gráfico + tabla comparativa) del proyecto."""
    import core.curva_s as _cs
    proy = _proyecto_info(pid)
    d = _cs.curva_s_comparada(pid, base)
    body = _html_curva_s(proy, d, vis=vis)
    renderer = _PdfRenderer(proy, "Curva S — avance real", with_cover=False,
                            paper=paper, orient='landscape')
    renderer.render_to_file(body, out_path)


@con_moneda_del_proyecto
def generar_valorizacion_pdf(val_id: int, out_path: str, *, paper: str = 'A4'):
    """Genera el PDF de una valorización (landscape) y lo guarda en disco."""
    import core.valorizacion as _val
    val = _val.get_valorizacion(val_id)
    if not val:
        raise ValueError("Valorización no encontrada")
    proy = _proyecto_info(val['proyecto_id'])
    filas, resumen = _val.get_valorizacion_detalle(val_id)
    body = _html_valorizacion(val, proy, filas, resumen)
    renderer = _PdfRenderer(proy, f"Valorización N° {val['numero']}",
                            with_cover=False, paper=paper, orient='landscape')
    renderer.render_to_file(body, out_path)


_TDR_NUM_CELL = None


def _es_celda_numerica(s: str) -> bool:
    """True si la celda parece un número/monto (para alinear a la derecha)."""
    import re
    global _TDR_NUM_CELL
    if _TDR_NUM_CELL is None:
        _TDR_NUM_CELL = re.compile(
            r'^[\s]*(S/|US\$|\$)?[\s]*[\d][\d.,\s]*%?[\s]*$')
    t = (s or '').strip()
    return bool(t) and bool(_TDR_NUM_CELL.match(t))


import re as _re_tdr
# Fila separadora estilo markdown («----|----|----») que la IA a veces intercala
# tras la cabecera: se descarta para que no salga como una fila de guiones.
_MD_SEP = _re_tdr.compile(r'^[\s|:+_-]*[-_]{3,}[\s|:+_-]*$')


def _tdr_split_fila(ln: str) -> list:
    """Divide una fila de tabla en celdas. Soporta los dos formatos que produce
    la IA: separada por «|» o alineada con 2+ espacios."""
    if '|' in ln:
        s = ln.strip()
        if s.startswith('|'):
            s = s[1:]
        if s.endswith('|'):
            s = s[:-1]
        return [c.strip() for c in s.split('|')]
    return [c.strip() for c in _re_tdr.split(r'\s{2,}', ln.strip())]


def _tdr_filas(block: list) -> list:
    """Convierte un bloque de líneas de tabla (con «|» o alineadas con espacios)
    en una lista de filas (cada fila = lista de celdas). Descarta separadores
    markdown y filas vacías. La primera fila es la cabecera."""
    filas = []
    for ln in block:
        if _MD_SEP.match(ln.strip()):
            continue   # separador markdown, no es una fila real
        cells = _tdr_split_fila(ln)
        if any(c for c in cells):
            filas.append(cells)
    return filas


def _tdr_tabla_html(block: list) -> str:
    """Convierte un bloque de filas (separadas por «|» o alineadas con espacios)
    en una TABLA con cuadros visibles (atributo `border` + `cellpadding`, lo más
    fiable en QTextDocument). La primera fila es la cabecera."""
    filas = _tdr_filas(block)
    if not filas:
        return ''
    return _tdr_tabla_html_filas(filas)


def _tdr_tabla_html_filas(filas: list) -> str:
    """Render HTML de una tabla ya dividida en filas/celdas."""
    if not filas:
        return ''
    ncols = max(len(f) for f in filas)
    # `border`/`cellpadding`/`cellspacing` como ATRIBUTOS → rejilla limpia (las
    # líneas verticales por CSS salen entrecortadas en QTextDocument).
    html = ['<table width="100%" border="1" cellspacing="0" cellpadding="7" '
            'style="margin:6px 0 8px 0; border-color:#9AA4AE;">']
    for ri, cells in enumerate(filas):
        cells = cells + [''] * (ncols - len(cells))
        if ri == 0:   # cabecera
            html.append('<tr>' + ''.join(
                '<td align="center" style="background:#E8EDF2; font-weight:bold; '
                f'font-size:8.5pt;">{escape(c)}</td>' for c in cells) + '</tr>')
            continue
        bg = '#FFFFFF' if ri % 2 else '#F6F8FA'
        tds = []
        for c in cells:
            al = 'right' if _es_celda_numerica(c) else 'left'
            tds.append(f'<td align="{al}" style="background:{bg}; font-size:8.5pt;">'
                       f'{escape(c)}</td>')
        html.append('<tr>' + ''.join(tds) + '</tr>')
    html.append('</table>')
    return ''.join(html)


_TDR_NUM = _re_tdr.compile(r'^(\d+(\.\d+)*|[IVXLA-Z])[\.\)]\s+\S')  # «1.»,«1.1»,«A)»
_TDR_LABEL = _re_tdr.compile(r'^([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ0-9 /.\-]{1,38}):\s+(\S.*)$')
_TDR_BULLET = _re_tdr.compile(r'^\s*[-–•*]\s+(.*)$')   # viñeta «- …» / «• …»
# Cabecera de la tabla de ítems alineada con espacios (sin «|»): «ÍTEM …
# DESCRIPCIÓN …». La IA a veces emite la tabla así en vez de con pipes.
_TDR_THEAD = _re_tdr.compile(r'^\s*[ÍI]TEM\b.*\bDESCRIP', _re_tdr.IGNORECASE)


def parse_tdr_bloques(texto: str) -> list:
    """Analiza el texto del TDR (generado/editado) en una lista de bloques
    tipados — fuente única de verdad para el render en PDF y en Word/ODT.

    Cada bloque es una tupla:
      ('blank',)                     línea en blanco (espaciador)
      ('table', filas)               filas = lista de listas de celdas
      ('bullet', texto)              viñeta «- …» / «• …»
      ('heading_num', texto, depth)  subsección numerada «1.», «5.1.»
      ('heading_major', texto)       título MAYÚSCULAS sin número («ESPECIF…»)
      ('sublabel', texto)            rótulo MAYÚSCULAS con «:» al final
      ('label', etiqueta, valor)     «ASUNTO: …» / «FECHA: …»
      ('para', texto)                párrafo de cuerpo
    """
    lineas = (texto or '').split('\n')
    blocks = []
    i, n = 0, len(lineas)
    while i < n:
        raw = lineas[i]
        # Bloque de tabla: líneas consecutivas con 2+ «|».
        if raw.count('|') >= 2:
            block = []
            while i < n and lineas[i].count('|') >= 2:
                block.append(lineas[i]); i += 1
            filas = _tdr_filas(block)
            if filas:
                blocks.append(('table', filas))
            continue
        # Bloque de tabla alineado con espacios: cabecera «ÍTEM … DESCRIPCIÓN …»
        # seguida de filas (2+ celdas al partir por 2+ espacios) hasta un blanco.
        if _TDR_THEAD.match(raw) and len(_re_tdr.split(r'\s{2,}', raw.strip())) >= 3:
            block = [raw]; i += 1
            while i < n and lineas[i].strip() and lineas[i].count('|') < 2 \
                    and len(_re_tdr.split(r'\s{2,}', lineas[i].strip())) >= 2:
                block.append(lineas[i]); i += 1
            filas = _tdr_filas(block)
            if filas:
                blocks.append(('table', filas))
            continue
        stripped = raw.strip()
        if not stripped:
            blocks.append(('blank',)); i += 1
            continue
        mb = _TDR_BULLET.match(raw)
        if mb:
            blocks.append(('bullet', mb.group(1))); i += 1
            continue
        letras = [c for c in stripped if c.isalpha()]
        es_may = bool(letras) and stripped == stripped.upper() and len(stripped) <= 80
        mnum = _TDR_NUM.match(stripped)
        mlab = _TDR_LABEL.match(stripped)
        # Numerado ANTES que mayúsculas: casi todos van en mayúscula pero NO
        # deben llevar filete (quedaría un documento sobrecargado de rayas).
        if mnum:
            blocks.append(('heading_num', stripped, mnum.group(1).count('.')))
        elif es_may:
            if stripped.endswith(':'):
                blocks.append(('sublabel', stripped))
            else:
                blocks.append(('heading_major', stripped))
        elif mlab:
            blocks.append(('label', mlab.group(1), mlab.group(2)))
        else:
            blocks.append(('para', stripped))
        i += 1
    return blocks


def _html_tdr(texto: str) -> str:
    """Convierte el texto del TDR en HTML con la MISMA tipografía y formato que
    las Especificaciones Técnicas: fuente proporcional (Inter, heredada del
    `_base_css`), párrafos justificados con interlineado 1.5, viñetas «•» y
    encabezados de sección. Renderiza desde `parse_tdr_bloques`."""
    o, od, _os = _brand_colors()
    out = ['<div class="tdr" style="line-height:1.5;">']
    prev = None   # 'blank' | 'head' | 'text' | 'bullet' | 'table' | None

    def _aire(pt):
        out.append(f'<div style="font-size:{pt}pt;">&nbsp;</div>')

    for blk in parse_tdr_bloques(texto):
        kind = blk[0]
        if kind == 'blank':
            _aire(4); prev = 'blank'
        elif kind == 'table':
            out.append(_tdr_tabla_html_filas(blk[1])); prev = 'table'
        elif kind == 'bullet':
            out.append('<p align="justify" style="margin:0 0 3pt 16pt;'
                       'text-indent:-12pt;text-align:justify;">'
                       f'•&nbsp;&nbsp;{escape(blk[1])}</p>')
            prev = 'bullet'
        elif kind == 'heading_num':
            # Más aire ANTES de cada subsección numerada (1. / 2. / 3.…).
            if prev not in (None, 'blank'):
                _aire(12 if blk[2] == 0 else 6)
            if blk[2] == 0:
                sz, col = '10.5pt', od
            else:
                sz, col = '9.5pt', SLATE_700
            out.append(f'<p style="margin:5pt 0 3pt 0;color:{col};'
                       f'font-weight:700;font-size:{sz};">{escape(blk[1])}</p>')
            prev = 'head'
        elif kind == 'heading_major':
            # Título de sección (p. ej. «ESPECIFICACIONES TÉCNICAS»): espacio
            # grande antes + CENTRADO con filete de marca.
            if prev not in (None, 'blank'):
                _aire(24)
            out.append(f'<p align="center" style="margin:6pt 0 6pt 0;color:{od};'
                       f'font-weight:700;font-size:13pt;text-align:center;'
                       f'text-transform:uppercase;letter-spacing:0.5pt;'
                       f'border-bottom:1.2pt solid {o};padding-bottom:3pt;">'
                       f'{escape(blk[1])}</p>')
            prev = 'head'
        elif kind == 'sublabel':
            if prev not in (None, 'blank'):
                _aire(6)
            out.append(f'<p style="margin:2pt 0 3pt 0;color:{SLATE_700};'
                       f'font-weight:700;font-size:9.5pt;">{escape(blk[1])}</p>')
            prev = 'head'
        elif kind == 'label':
            out.append('<p style="margin:0 0 3pt 0;text-align:justify;">'
                       f'<b>{escape(blk[1])}:</b> {escape(blk[2])}</p>')
            prev = 'text'
        else:   # 'para'
            out.append('<p align="justify" style="margin:0 0 4pt 0;'
                       f'text-align:justify;">{escape(blk[1])}</p>')
            prev = 'text'

    out.append('</div>')
    return ''.join(out)


def _html_tdr_encabezado(datos: dict) -> str:
    """Encabezado del documento (memorando público o membrete privado) compuesto
    por la app con los datos del diálogo — aparece SOLO en el PDF. Misma
    tipografía proporcional que el resto del reporte; las etiquetas se alinean
    con una tabla borderless (etiqueta | valor)."""
    if not datos:
        return ''
    def g(k):
        v = datos.get(k)
        return v.strip() if isinstance(v, str) else (v or '')
    o, od, _os = _brand_colors()
    numero = g('numero'); asunto = g('asunto'); fecha = g('fecha'); lugar = g('lugar')
    fl = f"{lugar}, {fecha}".strip(', ') if (lugar or fecha) else ''
    out = []
    filas = []   # (label, value) alineadas en una tabla

    def fila(label, value):
        if value:
            filas.append((label, value))

    def _flush_filas():
        if not filas:
            return
        out.append('<table style="border-collapse:collapse;margin:2pt 0 0 0;'
                   'font-size:9.5pt;">')
        for lb, val in filas:
            out.append(
                f'<tr><td style="padding:1pt 10pt 1pt 0;vertical-align:top;'
                f'white-space:nowrap;color:{SLATE_700};font-weight:700;">'
                f'{escape(lb)}:</td>'
                f'<td style="padding:1pt 0;vertical-align:top;color:{SLATE_900};">'
                f'{escape(val)}</td></tr>')
        out.append('</table>')
        filas.clear()

    _titulo = (f'<p align="center" style="margin:0 0 4pt 0;color:{od};'
               f'font-weight:700;font-size:15pt;letter-spacing:0.4pt;'
               f'text-align:center;">REQUERIMIENTO N° {escape(numero)}</p>')

    if g('es_publico'):
        out.append(_titulo)
        dest = g('destinatario') + (f" — {g('cargo_destinatario')}"
                                    if g('cargo_destinatario') else '')
        deq = g('solicitante') + (f" — {g('cargo_solicitante')}"
                                  if g('cargo_solicitante') else '')
        ent = g('entidad') + (f" / {g('unidad_organica')}"
                              if g('unidad_organica') else '')
        fila('A', dest)
        fila('ATENCIÓN', g('atencion'))
        fila('DE', deq)
        fila('ENTIDAD', ent)
        fila('ASUNTO', asunto)
        fila('FECHA', fl)
        _flush_filas()
    else:
        if g('solicitante'):
            out.append(f'<p style="margin:0;color:{SLATE_900};font-weight:700;'
                       f'font-size:12pt;">{escape(g("solicitante"))}</p>')
        sub = '  ·  '.join(x for x in (g('ruc') and f"{etiqueta_tributaria()}: {g('ruc')}",
                                       g('direccion'), g('telefono')) if x)
        if sub:
            out.append(f'<p style="margin:0 0 3pt 0;color:{SLATE_500};'
                       f'font-size:9pt;">{escape(sub)}</p>')
        out.append(_titulo)
        fila('ASUNTO', asunto)
        fila('FECHA', fl)
        _flush_filas()

    # Divisor + aire antes del cuerpo.
    out.append('<div style="font-size:4pt;">&nbsp;</div>')
    out.append(f'<hr color="{o}" size="1" width="100%">')
    out.append('<div style="font-size:6pt;">&nbsp;</div>')
    return ''.join(out)


@con_moneda_del_proyecto
def generar_tdr_pdf(out_path: str, req_id: int):
    """PDF del Requerimiento + TDR / EE.TT.: encabezado armado por la app (con los
    datos guardados del diálogo) + el cuerpo generado por la IA/editado, con el
    membrete del proyecto y pie."""
    import json
    import core.requerimientos as _req
    q = _req.get_requerimiento(req_id)
    if not q:
        raise ValueError("Requerimiento no encontrado")
    proy = _proyecto_info(q['proyecto_id'])
    # Encabezado de página: solo «Requerimiento» (sin número — el número va en
    # el título del cuerpo).
    titulo = "Requerimiento"
    try:
        datos = json.loads(q.get('tdr_datos') or '{}')
    except (ValueError, TypeError):
        datos = {}
    # El número del título del cuerpo SIEMPRE es el real del requerimiento
    # (q['numero']), no el que quedó guardado en tdr_datos (podía estar viejo).
    datos['numero'] = str(q['numero'])
    body = _html_tdr_encabezado(datos) + _html_tdr(q.get('tdr') or '')
    renderer = _PdfRenderer(proy, titulo, with_cover=False,
                            paper='A4', orient='portrait')
    renderer.render_to_file(body, out_path)

    # ── Anexar las fichas técnicas (PDF) al final del documento ──────────
    # Solo en el PDF: Word/ODT no pueden llevar un PDF incrustado. Una ficha
    # borrada o ilegible se salta sin tumbar el reporte.
    fichas = _req.get_adjuntos(req_id)
    if fichas:
        import os
        try:
            from pypdf import PdfWriter
            writer = PdfWriter()
            writer.append(out_path)
            anexadas = 0
            for f in fichas:
                ruta = f.get('ruta') or ''
                if not os.path.exists(ruta):
                    continue
                try:
                    writer.append(ruta)
                    anexadas += 1
                except Exception:
                    continue
            if anexadas:
                with open(out_path, 'wb') as fh:
                    writer.write(fh)
        except Exception:
            pass  # sin anexos antes que sin reporte


@con_moneda_del_proyecto
def generar_pdf_seccion_archivo(seccion: str, num: int, pid: int,
                                  out_path: str, *,
                                  with_cover: bool = False,
                                  titulo_cover: str | None = None,
                                  pie_offset: int = 0,
                                  pie_total: int | None = None,
                                  con_divisor: bool = True):
    """Una sección del Reporte Completo como PDF propio: divisor «SECCIÓN num»
    + contenido. El encabezado de cada página muestra el TÍTULO DE LA SECCIÓN
    (Presupuesto, ACU, Insumos…) en lugar de «Expediente Técnico», para
    distinguir las hojas en documentos gruesos. `with_cover=True` solo en la
    primera sección del merge; `titulo_cover` es el título de la carátula.
    `con_divisor=False` omite la mini-portada «— SECCIÓN n —» (modo compacto
    «Sin separadores»); la sección sigue identificándose por el encabezado."""
    _BUILD_HTML_PAPER['paper'] = 'A4'
    _BUILD_HTML_PAPER['orient'] = 'portrait'
    titulo, cuerpo, proy = _build_html_for(seccion, pid)
    desc = next((d for c, _t, d in REPORT_TYPES if c == seccion), '')
    body = (_section_divider(num, titulo, desc, first=True) + cuerpo
            if con_divisor else cuerpo)
    renderer = _PdfRenderer(proy, titulo, with_cover=with_cover,
                              paper='A4', orient='portrait',
                              pie_offset=pie_offset, pie_total=pie_total)
    renderer.titulo_cover = titulo_cover
    renderer.por_bloques = seccion in _TIPOS_POR_BLOQUES
    renderer.render_to_file(body, out_path)
