# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Un PDF de reporte repartido en varios procesos.

Maquetar con QTextDocument es lo que cuesta (el Reporte Completo del seed:
~8 s) y no se puede repartir en hilos. Pero lo que sigue a un salto de página
FORZADO (los divisores de sección del Reporte Completo, los tramos del
Cronograma Valorizado) se maqueta igual sin importar lo que vino antes: empieza
arriba de una hoja. Así que el cuerpo se corta ahí en tramos y cada tramo lo
maqueta y dibuja un proceso aparte; al final se unen los PDF en orden.

Cómo se garantiza el MISMO PDF que en un solo proceso:

- Solo se corta en un salto forzado de primer nivel (fuera de toda etiqueta),
  y solo si se sabe reproducir lo que lo precede: Qt suma al primer renglón
  del tramo el margen inferior del bloque anterior. Por eso cada tramo lleva
  delante, en una hoja que no se imprime, su «prefijo»: el mismo `<p>` que lo
  precedía, o una tabla mínima si lo precedía una tabla (detrás de toda tabla
  Qt deja un bloque vacío; es lo que ve el salto). Delante de un título no se
  corta (su regla de `_evitar_cortes` mira lo que sigue).
- Cada hoja se dibuja en el mismo punto: Qt pone la hoja g en g·alto (en
  QFixed) y el dibujo la corre g·alto (en coma flotante); `_dibujar_hojas`
  repone la diferencia.
- El proceso hijo usa la misma plataforma de Qt, las mismas fuentes (todas
  las que la app registró, en el mismo orden), el mismo formato y la misma
  base. Antes de maquetar compara una «huella» de la tipografía (dpi, fuentes
  registradas, la fuente efectiva, el ancho de números a los tamaños y
  estrechamientos del reporte, una tabla de montos con su hoja de estilo) con
  la del padre; si algo no cuadra, o un hijo falla o tarda, se descarta todo
  y el reporte sale en un solo proceso, como siempre. (En Windows salía un
  monto una fracción más cerca del siguiente en el hijo que en el padre.)
- Solo se reparte si compensa (`compensa`): arrancar un hijo cuesta ~0,5 s
  en Linux y 2–3 s en Windows, donde por eso está apagado (`ACTIVO`). El
  Reporte Completo del Centro de Reportes no reparte nunca: reutiliza la
  maquetación entre sus dos pasadas (`pdf_reports.reporte_compuesto`).

El hijo es el mismo binario con `--pdf-tramo` (lo atiende main.py, como
`--bim-geometria`); en desarrollo, este archivo como script. Se habla por
`multiprocessing.connection` (un socket local o una tubería con nombre en
Windows), no por stdin/stdout: el binario de Windows no los tiene.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

OPCION_PROCESO = '--pdf-tramo'          # la atiende main.py en el binario
_ENV = 'INGEPPTO_PDF_TRAMO'

#: Apagado: todo en un solo proceso (para comparar, o si algo falla).
#: En Windows, apagado salvo INGEPPTO_PDF_PARALELO=1: allí cada proceso hijo
#: tarda 2–3 s en arrancar (importar PySide6, cargar fuentes) y, medido en una
#: minipc de 4 núcleos, el Reporte Completo salía en 25 s contra 17 s en un
#: solo proceso. Se vuelve a encender cuando se mida que compensa.
ACTIVO = (os.environ.get('INGEPPTO_PDF_UN_PROCESO', '') != '1'
          and (sys.platform != 'win32'
               or os.environ.get('INGEPPTO_PDF_PARALELO', '') == '1'))

#: Lo que tarda, más o menos, en arrancar un proceso hijo hasta que puede
#: maquetar (segundos). Linux: ~0,45 s medido; Windows: 2–3 s.
#: INGEPPTO_PDF_ARRANQUE lo fija (para medir como en otra máquina).
ARRANQUE = {'win32': 2.5, 'darwin': 1.0}.get(sys.platform, 0.5)
try:
    ARRANQUE = float(os.environ.get('INGEPPTO_PDF_ARRANQUE') or ARRANQUE)
except ValueError:
    pass
#: Unidades de `costo` que se maquetan y dibujan por segundo en un proceso
#: (medido en el seed: el Cronograma Valorizado ~11 500/s, Adquisiciones
#: ~15 000/s, el Reporte Completo de pdf_reports ~7 500/s).
COSTO_POR_S = 12_000
#: Se reparte solo si lo que tardaría en un proceso pasa de esto veces el
#: arranque de un hijo. Medido con 4 procesos: el Valorizado del seed (3 s en
#: un proceso) gana con arranque de 0,5 s (1,5 s) y pierde con 2,5 s (4,2 s);
#: el Completo de pdf_reports (12 s) gana en los dos (3,6 s y 6 s).
VECES_ARRANQUE = 2.5

#: Por debajo de esto no compensa arrancar procesos (caracteres de HTML).
MIN_HTML = 300_000
#: Cada tramo, al menos esto (si no, se junta con el siguiente).
MIN_TRAMO = 60_000
#: Segundos que se espera a un hijo antes de darlo por perdido.
ESPERA = 600

#: Fuentes que la app registró con `registrar_fuente` (el hijo las repite).
FUENTES_APP: list[str] = []


def registrar_fuente(ruta) -> int:
    """`QFontDatabase.addApplicationFont`, recordando la ruta para que un
    proceso hijo cargue las mismas fuentes en el mismo orden. TODA fuente que
    registre la app pasa por aquí (Inter, Roboto Condensed, los iconos): una
    registrada por otro lado cambia `_familias_app` y el reporte sale en un
    solo proceso."""
    from PySide6.QtGui import QFontDatabase
    ruta = str(ruta)
    fid = QFontDatabase.addApplicationFont(ruta)
    if fid >= 0 and ruta not in FUENTES_APP:
        FUENTES_APP.append(ruta)
    return fid


def _familias_app() -> list[str]:
    """Las familias de todas las fuentes registradas en la aplicación (por
    `registrar_fuente` o directo con QFontDatabase), ordenadas."""
    from PySide6.QtGui import QFontDatabase
    out, vacios, i = [], 0, 0
    while vacios < 16 and i < 1024:     # los id son correlativos (con huecos
        fams = QFontDatabase.applicationFontFamilies(i)     # si se quitó una)
        vacios = 0 if fams else vacios + 1
        out += fams
        i += 1
    return sorted(out)


# ── Dónde se puede cortar ────────────────────────────────────────────────────

_RE_SALTO = re.compile(
    r'<div (?:class="pagebreak"|style="page-break-before:always")></div>')
_RE_ETIQUETA = re.compile(
    r'<!--.*?-->|<![^>]*>|<style\b[^>]*>.*?</style\s*>'
    r'|<(/?)([a-zA-Z][a-zA-Z0-9]*)\b[^>]*>', re.S | re.I)
_VACIAS = {'br', 'img', 'hr', 'meta', 'link', 'input', 'col', 'area', 'base',
           'param', 'source', 'wbr', 'embed'}
_TITULOS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
#: Lo que precede a un salto cuando lo precede una tabla: Qt deja detrás de
#: toda tabla un bloque vacío, y es él (sin márgenes) lo que ve el salto.
PREFIJO_TABLA = '<table><tr><td>.</td></tr></table>'
_RE_TEXTO = re.compile(r'<[^>]*>|&nbsp;|&#160;|\s')


def cortes(html: str) -> list[tuple[int, str, str]]:
    """[(posición, prefijo, sufijo)]: dónde se puede cortar `html` (delante
    de un salto forzado de primer nivel), qué se pone delante del tramo que
    empieza ahí y qué detrás del que termina ahí (ver `_sufijo`). Vacío si
    no hay dónde (o el HTML no está balanceado)."""
    out = []
    prof = 0
    inicio = 0              # dónde empezó el último elemento de primer nivel
    tag0 = ''               # su etiqueta
    ult_lleno = ''          # etiqueta del último elemento con contenido
    saltos = {m.start(): m.end() for m in _RE_SALTO.finditer(html)}
    estilos = ''        # hojas de estilo y <meta> vistas (Qt las aplica de ahí
    pos = 0             # en adelante: el tramo que sigue las necesita delante)
    for m in _RE_ETIQUETA.finditer(html):
        if prof == 0 and html[pos:m.start()].strip():
            return []           # texto suelto en el primer nivel: no se corta
        if m.group(2) is None:                  # comentario, <!DOCTYPE>, <style>
            if m.group(0)[:6].lower() == '<style':
                estilos += m.group(0)
            pos = m.end()
            continue
        nombre = m.group(2).lower()
        cierra = bool(m.group(1))
        if prof == 0 and not cierra and m.start() in saltos:
            previo = html[inicio:m.start()]
            if inicio < m.start() and tag0 and ult_lleno not in _TITULOS:
                if tag0 == 'table':
                    out.append((m.start(), estilos + PREFIJO_TABLA))
                elif tag0 == 'p' and len(previo) < 4000 and '<style' not in previo.lower():
                    out.append((m.start(), estilos + previo))
        if nombre in _VACIAS or m.group(0).endswith('/>'):
            if nombre == 'meta':
                # <meta name="qrichtext"> (lo que exporta un QTextEdit) cambia
                # cómo Qt trata los espacios de ahí en adelante.
                estilos += m.group(0)
            if prof == 0:
                inicio, tag0 = m.start(), nombre
            pos = m.end()
            continue
        if cierra:
            prof -= 1
            if prof < 0:
                return []
            if prof == 0:
                if tag0 == 'table' or _RE_TEXTO.sub('', html[inicio:m.end()]):
                    ult_lleno = tag0
        else:
            if prof == 0:
                inicio, tag0 = m.start(), nombre
            prof += 1
        pos = m.end()
    if prof != 0:
        return []
    return [(p, pref, _sufijo(html, p, saltos[p])) for p, pref in out]


def _sufijo(html: str, pos: int, fin_salto: int) -> str:
    """Lo que va detrás del tramo que termina en `pos`: el salto y el primer
    bloque del tramo siguiente. Qt, al dibujar la última hoja, también
    escribe en el PDF el texto del bloque que empieza justo en el borde (lo
    recorta, pero queda en el archivo); así queda igual. La hoja que agrega
    no se dibuja. Si lo que sigue no es un bloque corto, un bloque vacío."""
    salto = html[pos:fin_salto]
    prof = 0
    desde = None
    for m in _RE_ETIQUETA.finditer(html, fin_salto):
        if m.group(2) is None:
            if m.group(0)[:6].lower() == '<style':
                break
            continue
        if desde is None and html[fin_salto:m.start()].strip():
            break
        nombre = m.group(2).lower()
        if desde is None:
            if m.group(1) or nombre not in _TITULOS | {'p', 'div'}:
                break
            desde = m.start()
        if nombre in _VACIAS or m.group(0).endswith('/>'):
            continue
        prof += -1 if m.group(1) else 1
        if prof == 0:
            if m.end() - fin_salto < 4000 and not _RE_SALTO.match(html, desde):
                return html[pos:m.end()]
            break
        if m.end() - fin_salto > 4000:
            break
    return salto + '<p></p>'


def tramos(html: str) -> list[tuple[str, str, str]]:
    """`html` cortado en tramos: [(prefijo, html, sufijo)], el primero sin
    prefijo y el último sin sufijo. Los tramos chicos van juntos con el
    siguiente. Uno solo si no se puede."""
    cs = cortes(html) if len(html) >= MIN_HTML else []
    out, desde, pref = [], 0, ''
    for pos, prefijo, sufijo in cs:
        if pos - desde >= MIN_TRAMO and len(html) - pos >= MIN_TRAMO:
            out.append((pref, html[desde:pos], sufijo))
            desde, pref = pos, prefijo
    out.append((pref, html[desde:], ''))
    return out


def compensa(partes) -> bool:
    """Si repartir estos tramos ahorra tiempo: lo que tardaría en un proceso
    (estimado por `costo`) tiene que pasar de VECES_ARRANQUE arranques de
    hijo. Con arranque caro (Windows) solo un reporte muy largo se reparte."""
    segundos = sum(costo(p[1]) for p in partes) / COSTO_POR_S
    return segundos > VECES_ARRANQUE * ARRANQUE


def costo(html: str) -> float:
    """Lo que tarda en maquetarse, más o menos (para repartir primero lo
    largo): las celdas pesan más que el texto."""
    return 3 * html.count('<td') + html.count('<p') + len(html) / 1000


# ── Huella: que el hijo maquete igual que el padre ───────────────────────────

#: Montos como los del reporte: los anchos de sus columnas salen de aquí.
_NUMEROS = ('1,812.31', '18,123.10', '1.00', '25,000.00', '1,234,567.89',
            '0.0000', '100.00 %', '0123456789')


def huella(familia: str, css: str = '') -> tuple:
    """Lo que decide cómo maqueta Qt, medido en este proceso: plataforma, dpi,
    fuentes registradas, la fuente efectiva (tras la sustitución) y el ancho
    de una muestra de números en las fuentes del reporte, a los tamaños,
    pesos y estrechamientos que usa (`_ajustar_montos` estrecha hasta 62 %),
    y una tabla de montos maquetada con la hoja de estilo del reporte (`css`).
    Si la del hijo no es idéntica a la del padre, el reporte sale en un solo
    proceso: el PDF repartido o es el mismo o no se usa."""
    from PySide6.QtCore import QSizeF
    from PySide6.QtGui import (QFont, QFontInfo, QFontMetricsF, QGuiApplication,
                               QTextDocument)
    from core import pdf_reports as pr
    out = [QGuiApplication.platformName(), QGuiApplication.font().toString(),
           QTextDocument().defaultFont().toString(), tuple(_familias_app())]
    pantalla = QGuiApplication.primaryScreen()
    if pantalla is not None:
        out += [pantalla.logicalDotsPerInchX(), pantalla.logicalDotsPerInchY(),
                pantalla.devicePixelRatio(), pantalla.physicalDotsPerInch()]
    muestra = 'Presupuesto 1,234,567.89 ÁÉÍÓÚ ñ — Wq'
    for fam in dict.fromkeys(('Inter', familia, pr.FUENTE_ESTRECHA)):
        for negrita in (False, True):
            f = QFont(fam)
            f.setPointSizeF(9)
            f.setBold(negrita)
            f = pr.sin_alternativas(f)
            fm = QFontMetricsF(f)
            info = QFontInfo(f)
            out += [info.family(), info.styleName(), info.pointSizeF(),
                    fm.horizontalAdvance(muestra), fm.height(), fm.ascent()]
            for pt in (6, 6.5, 7, 7.5, 8, 8.5, 9, 9.5, 10):
                for estira in (100, 88, 75, 62):
                    f.setPointSizeF(pt)
                    f.setStretch(estira)
                    fm = QFontMetricsF(f)
                    out.append(tuple(fm.horizontalAdvance(n) for n in _NUMEROS))
                    out.append(QFontInfo(f).family())
    doc = QTextDocument()
    doc.setHtml(f'<p style="font-family:\'{familia}\';font-size:9pt">{muestra} '
                f'{muestra} {muestra}</p><table border="1"><tr><td>{muestra}'
                f'</td><td><b>{muestra}</b></td></tr></table>')
    doc.setPageSize(QSizeF(300, 200))
    sz = doc.documentLayout().documentSize()
    out += [sz.width(), sz.height(), doc.pageCount()]
    out += _huella_tabla(css)
    return tuple(out)


def _huella_tabla(css: str) -> list:
    """Una tabla de montos apretados maquetada como el cuerpo de un reporte
    (`documento_pdf`, la hoja de estilo, `_ajustar_montos`): dónde queda
    cada celda y cuántos renglones tiene."""
    from PySide6.QtCore import QSizeF
    from core import pdf_reports as pr
    filas = ''.join(
        f'<tr><td>01.0{i}</td><td>Partida de prueba {i}</td>'
        + ''.join(f'<td align="right">{n}</td>' for n in _NUMEROS[:5])
        + f'<td align="right"><b>{_NUMEROS[i % 5]}</b></td></tr>'
        for i in range(4))
    doc = pr.documento_pdf()
    doc.setDefaultStyleSheet(css.replace('<style>', '').replace('</style>', ''))
    doc.setHtml(f'<html><head>{css}</head><body><table width="100%" '
                f'cellspacing="0" cellpadding="2" border="1">{filas}'
                '</table></body></html>')
    doc.setPageSize(QSizeF(330, 2000))
    doc.setDocumentMargin(0)
    pr._ajustar_montos(doc)
    lay = doc.documentLayout()
    out = []
    b = doc.begin()
    while b.isValid():
        r = lay.blockBoundingRect(b)
        out.append((round(r.left() * 64), round(r.top() * 64),
                    round(r.width() * 64), b.layout().lineCount()))
        b = b.next()
    return out


# ── Padre ────────────────────────────────────────────────────────────────────

#: En un venv de Windows, `python.exe` es un lanzador que abre OTRO proceso
#: con el intérprete de verdad (dos procesos por hijo, y el arranque dos
#: veces). El hijo se arranca con el intérprete base y los site-packages del
#: venv (`proceso_hijo` los agrega). INGEPPTO_PDF_BASE_EXE=1 lo fuerza en
#: otro sistema (para probarlo).
_BASE_EXE = (sys.platform == 'win32'
             or os.environ.get('INGEPPTO_PDF_BASE_EXE', '') == '1')


def _interprete_base() -> str | None:
    """El intérprete base si este es el de un venv y conviene saltarse su
    lanzador; si no, None."""
    if not _BASE_EXE or getattr(sys, 'frozen', False) or sys.prefix == sys.base_prefix:
        return None
    base = getattr(sys, '_base_executable', '') or ''
    if (not base or not os.path.isfile(base)
            or os.path.normcase(os.path.abspath(base))
            == os.path.normcase(os.path.abspath(sys.executable))):
        return None
    return base


def _sitios() -> list[str]:
    """Los site-packages de este intérprete (los del venv), para el hijo
    arrancado con el intérprete base."""
    import site
    out = []
    try:
        out += site.getsitepackages()
    except Exception:                                   # noqa: BLE001
        pass
    out += [p for p in sys.path if p.rstrip('/\\').endswith('site-packages')]
    return [p for p in dict.fromkeys(out) if os.path.isdir(p)]


def comando() -> list[str]:
    if getattr(sys, 'frozen', False):
        # PyInstaller: el propio exe (no hay lanzador de por medio).
        return [sys.executable, OPCION_PROCESO]
    return [_interprete_base() or sys.executable, str(Path(__file__).resolve())]


def _n_procesos() -> int:
    tope = 4
    try:                    # para medir como en una máquina más chica
        tope = int(os.environ.get('INGEPPTO_PDF_PROCESOS') or tope)
    except ValueError:
        pass
    return max(1, min(tope, os.cpu_count() or 1))


class _Hijo:
    """Un proceso que maqueta los tramos que se le dan y luego los dibuja."""

    def __init__(self, clave: bytes, entorno: dict):
        import json
        import subprocess
        from multiprocessing.connection import Listener
        self._dir = None
        if sys.platform == 'win32':
            self.listener = Listener(family='AF_PIPE', authkey=clave)
        else:
            # El socket en una carpeta propia que se borra al cerrar (la que
            # elige multiprocessing se borra recién al salir de la app).
            self._dir = tempfile.mkdtemp(prefix='ingeppto_')
            self.listener = Listener(os.path.join(self._dir, 's'),
                                     family='AF_UNIX', authkey=clave)
        env = dict(os.environ)
        cmd = comando()
        extra_ent = {}
        if not getattr(sys, 'frozen', False) and cmd[0] != sys.executable:
            extra_ent['sitios'] = _sitios()
        env[_ENV] = json.dumps({**entorno, **extra_ent,
                                'direccion': self.listener.address,
                                'clave': clave.hex()})
        # Sin icono en el Dock (macOS): el hijo no abre ventanas.
        env['QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM'] = '1'
        extra = {}
        if sys.platform == 'win32':
            extra['creationflags'] = 0x08000000        # sin ventana de consola
        self.proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, **extra)
        self.conn = None
        self.ocupado = False
        self.tramos = []            # los que maquetó (índices)
        self._listo = threading.Event()
        self.con_trabajo = False
        threading.Thread(target=self._aceptar, daemon=True).start()

    def _aceptar(self):
        try:
            self.conn = self.listener.accept()
        except Exception:                               # noqa: BLE001
            self.conn = None
        self._listo.set()

    def conectado(self) -> bool:
        return self._listo.is_set() and self.conn is not None

    def vivo(self) -> bool:
        return self.proc.poll() is None and not (self._listo.is_set()
                                                 and self.conn is None)

    def recibir(self, limite: float):
        while not self.conn.poll(0.05):
            if self.proc.poll() is not None or time.monotonic() > limite:
                raise RuntimeError('el proceso del tramo no respondió')
        return self.conn.recv()

    def cerrar(self):
        for f in (lambda: self.conn and self.conn.close(),
                  self.listener.close,
                  lambda: self._dir and shutil.rmtree(self._dir, True)):
            try:
                f()
            except Exception:                           # noqa: BLE001
                pass
        if self.proc.poll() is None:
            try:
                self.proc.wait(2)
            except Exception:                           # noqa: BLE001
                self.proc.kill()
                self.proc.wait()


_POOL: list = []            # procesos ya arrancados: (entorno, _Hijo)


def _entorno() -> dict:
    from PySide6.QtGui import QFontDatabase, QGuiApplication
    from core import pdf_reports as pr
    return {
        'plataforma': QGuiApplication.platformName(),
        'fuentes': list(FUENTES_APP), 'fuente': QGuiApplication.font().toString(),
        'redondeo': QGuiApplication.highDpiScaleFactorRoundingPolicy().value,
        'estrecha': pr.FUENTE_ESTRECHA in QFontDatabase.families(),
        'raiz': str(Path(__file__).resolve().parent.parent),
    }


def precalentar():
    """Arranca los procesos antes de armar el HTML (un reporte que se sabe
    grande): así arrancan mientras tanto. `renderizar` los usa o los cierra."""
    if not ACTIVO or _POOL or ARRANQUE > 1.0 or _n_procesos() < 2:
        # Con arranque caro no se arranca nada a ciegas: puede que el
        # reporte no compense repartirlo (`compensa`), y los hijos le
        # quitarían núcleos al proceso que arma el HTML.
        return
    try:
        ent = _entorno()
        clave = os.urandom(16)
        for _ in range(_n_procesos()):
            _POOL.append((ent, clave, _Hijo(clave, ent)))
    except Exception:                                   # noqa: BLE001
        _soltar_pool()


def _soltar_pool():
    while _POOL:
        _POOL.pop()[2].cerrar()


def renderizar(renderer, body_html: str, out_path: str) -> bool:
    """Genera el PDF repartiendo el cuerpo en procesos. False si no hay que
    hacerlo (o algo falló): entonces se hace en un solo proceso."""
    try:
        if not ACTIVO or _n_procesos() < 2:
            return False
        partes = tramos(body_html)
        if len(partes) < 2 or not compensa(partes):
            return False
        try:
            return _renderizar(renderer, partes, out_path)
        except Exception:                               # noqa: BLE001
            import traceback
            traceback.print_exc()
            return False
    finally:
        _soltar_pool()


def _renderizar(renderer, partes, out_path) -> bool:
    import pickle
    from collections import deque
    from multiprocessing.connection import wait
    from core import database
    from core import pdf_reports as pr
    from utils import formatting as fm

    familia = pr._familia(renderer.formato)
    renderer._sub_de_la_hoja()              # resuelve `_varios_subs` aquí
    trabajo = {
        'proyecto': dict(renderer.proyecto), 'titulo': renderer.titulo,
        'with_cover': renderer.with_cover, 'paper': renderer.paper,
        'orient': renderer.orient, 'pie_offset': renderer.pie_offset,
        'pie_total': renderer.pie_total, 'titulo_cover': renderer.titulo_cover,
        'varios_subs': renderer._varios_subs, 'formato': renderer.formato,
        'moneda': fm._moneda_doc.get(), 'proyecto_doc': fm._proyecto_doc.get(),
        'db': str(database.DB_PATH), 'familia': familia,
        'literal': pr._CORTES_LITERAL, 'verificar': pr._VERIFICAR_MEDIDAS,
        'huella': huella(familia, pr._base_css(renderer.formato)),
    }
    pickle.dumps(trabajo)                   # que se pueda mandar (o nada)
    entorno = _entorno()
    n = min(_n_procesos(), len(partes))
    # Los ya arrancados sirven si arrancaron con lo mismo (fuentes…).
    hijos = [h for ent, _c, h in _POOL if ent == entorno][:n]
    _POOL[:] = [x for x in _POOL if x[2] not in hijos]
    _soltar_pool()
    clave = os.urandom(16)
    limite = time.monotonic() + ESPERA
    lw, lh = renderer._pagina_logica()
    ph = int(lh * 64) / 64
    # Lo más largo primero (lo que más tarda arranca antes).
    pend = deque(sorted(range(len(partes)), key=lambda i: -costo(partes[i][1])))
    hechos = {}                 # i -> (hojas, marcas)
    tmpdir = tempfile.mkdtemp(prefix='ingeppto_pdf_')
    try:
        while len(hijos) < n:
            hijos.append(_Hijo(clave, entorno))
        while len(hechos) < len(partes):
            if time.monotonic() > limite or not all(h.vivo() for h in hijos):
                return False
            for h in hijos:
                if pend and h.conectado() and h.ocupado is False:
                    if not h.con_trabajo:
                        h.conn.send(trabajo)
                        h.con_trabajo = True
                    i = pend.popleft()
                    h.conn.send({'tramo': i, 'prefijo': partes[i][0],
                                 'html': partes[i][1], 'sufijo': partes[i][2]})
                    h.ocupado = i
                    h.tramos.append(i)
            listos = [h for h in hijos if h.conectado() and h.ocupado is not False]
            for c in wait([h.conn for h in listos], 0.05) if listos else ():
                h = next(x for x in listos if x.conn is c)
                r = c.recv()
                if not r.get('ok'):
                    return False
                hechos[h.ocupado] = (r['hojas'], r['marcas'])
                h.ocupado = False
            if not listos:
                time.sleep(0.01)

        inicios, n_body = [], 0
        marcas = []
        for i in range(len(partes)):
            inicios.append(n_body)
            marcas += [(y + n_body * ph, nombre) for y, nombre in hechos[i][1]]
            n_body += hechos[i][0]
        total = n_body + (1 if renderer.with_cover else 0)
        subs = pr._subs_de_marcas(marcas, lh, n_body)

        salidas = [os.path.join(tmpdir, f'{i}.pdf') for i in range(len(partes))]
        usados = [h for h in hijos if h.tramos]
        for h in usados:
            h.conn.send({'dibujar': [(i, inicios[i], salidas[i]) for i in h.tramos],
                         'total': total, 'subs': subs})
        for h in usados:
            if not h.recibir(limite).get('ok'):
                return False
        _unir(salidas, out_path)
        return True
    finally:
        for h in hijos:
            h.cerrar()
        shutil.rmtree(tmpdir, ignore_errors=True)


def _contar(doc, con_prefijo: bool, con_sufijo: bool, ph: float, pr):
    """(hojas, marcas) del tramo maquetado en `doc`: sin la hoja del prefijo
    ni la del sufijo. (None, None) si alguno no quedó solo en su hoja: el
    tramo no sirve."""
    from PySide6.QtGui import QTextFormat
    n = max(1, doc.pageCount())
    lay = doc.documentLayout()
    salta = lambda b: bool(b.blockFormat().pageBreakPolicy()   # noqa: E731
                           & QTextFormat.PageBreak_AlwaysBefore)
    primera = 1 if con_prefijo else 0
    if primera:
        b = doc.begin()
        while b.isValid() and not salta(b):
            b = b.next()
        if not b.isValid() or int(lay.blockBoundingRect(b).top() // ph) != primera:
            return None, None
    fin = n
    if con_sufijo:
        b = doc.lastBlock()
        while b.isValid() and not salta(b):
            b = b.previous()
        if not b.isValid() or int(lay.blockBoundingRect(b).top() // ph) != n - 1:
            return None, None
        fin = n - 1
        tope = fin * ph
    else:
        tope = float('inf')
    marcas = [(y - primera * ph, nombre) for y, nombre in pr._marcas_sub(doc)
              if primera * ph <= y < tope]
    return fin - primera, marcas


def _correr(doc, n: int):
    """Corre todo `n` hojas hacia abajo: n bloques vacíos con salto delante.
    El tramo queda en las mismas coordenadas que en el cuerpo entero, y así
    se dibuja con las mismas cuentas (en coma flotante, un dibujo corrido no
    da los mismos dígitos en el PDF)."""
    from PySide6.QtGui import QTextCursor, QTextFormat
    if n <= 0:
        return
    cur = QTextCursor(doc)
    cur.beginEditBlock()
    cur.movePosition(QTextCursor.Start)
    for _ in range(n):
        cur.insertBlock()           # el contenido baja al bloque nuevo
    b = doc.begin().next()
    for _ in range(n):
        c = QTextCursor(b)
        bf = b.blockFormat()
        bf.setPageBreakPolicy(bf.pageBreakPolicy() | QTextFormat.PageBreak_AlwaysBefore)
        c.setBlockFormat(bf)
        b = b.next()
    cur.endEditBlock()


def _dibujar(renderer, doc, con_prefijo, hojas, inicio, total, subs, salida,
             portada):
    primera = 1 if con_prefijo else 0
    if primera:
        _correr(doc, inicio - primera)
        primera = inicio
    writer, painter = renderer._nuevo_writer(salida)
    try:
        renderer._dibujar_hojas(writer, painter, doc,
                                [(j, inicio + j - primera)
                                 for j in range(primera, primera + hojas)],
                                total, subs, portada and renderer.with_cover)
    finally:
        painter.end()


def _unir(entradas: list[str], salida: str):
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter()
    primero = PdfReader(entradas[0])
    for ruta in entradas:
        w.append(PdfReader(ruta) if ruta != entradas[0] else primero)
    if primero.metadata:
        w.add_metadata({k: v for k, v in primero.metadata.items()})
    with open(salida, 'wb') as f:
        w.write(f)


# ── Hijo ─────────────────────────────────────────────────────────────────────

def proceso_hijo():
    """Punto de entrada del proceso de un tramo. No vuelve."""
    import json
    codigo = 1
    conn = None
    try:
        ent = json.loads(os.environ.pop(_ENV))
        # Para medir como en una máquina donde arrancar un proceso es caro
        # (Windows: 2–3 s por hijo). Solo pruebas.
        retardo = float(os.environ.get('INGEPPTO_PDF_RETARDO_HIJO') or 0)
        if retardo > 0:
            time.sleep(retardo)
        raiz = ent.get('raiz')
        if ent.get('sitios'):           # arrancado con el intérprete base
            import site
            for sitio in ent['sitios']:
                site.addsitedir(sitio)
        if raiz and raiz not in sys.path:
            sys.path.insert(0, raiz)
        from multiprocessing.connection import Client
        conn = Client(ent['direccion'], authkey=bytes.fromhex(ent['clave']))
        codigo = _hijo(conn, ent)
    except Exception:                                   # noqa: BLE001
        import traceback
        try:
            if conn is not None:
                conn.send({'ok': False, 'error': traceback.format_exc()})
        except Exception:                               # noqa: BLE001
            pass
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:                               # noqa: BLE001
            pass
    os._exit(codigo)


def _hijo(conn, ent) -> int:
    os.environ['QT_QPA_PLATFORM'] = ent['plataforma']
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QGuiApplication
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy(ent['redondeo']))
    app = QGuiApplication([sys.argv[0]])                # noqa: F841
    for ruta in ent['fuentes']:
        registrar_fuente(ruta)
    f = QFont()
    if f.fromString(ent['fuente']):
        QGuiApplication.setFont(f)

    t = conn.recv()
    from core import database
    database.DB_PATH = t['db']
    from core import pdf_reports as pr
    from utils import formatting as fm
    if ent['estrecha']:
        pr.registrar_fuente_estrecha()
    formato = t['formato']
    pr.get_formato = lambda pid=None: formato           # el del padre, tal cual
    pr._CORTES_LITERAL = t['literal']
    pr._VERIFICAR_MEDIDAS = t['verificar']
    with fm.proyecto_documento(t['proyecto_doc']), fm.moneda_documento(t['moneda']):
        r = pr._PdfRenderer(t['proyecto'], t['titulo'], with_cover=t['with_cover'],
                            paper=t['paper'], orient=t['orient'],
                            pie_offset=t['pie_offset'], pie_total=t['pie_total'])
        r.titulo_cover = t['titulo_cover']
        r._varios_subs = t['varios_subs']
        pr._familia(r.formato)
        if huella(t['familia'], pr._base_css(r.formato)) != t['huella']:
            conn.send({'ok': False, 'error': 'la tipografía no coincide'})
            return 1
        lw, lh = r._pagina_logica()
        ph = int(lh * 64) / 64
        docs = {}
        while True:
            o = conn.recv()
            if 'tramo' in o:
                doc = r._maquetar(o['html'] + o['sufijo'], o['prefijo'])
                hojas, marcas = _contar(doc, bool(o['prefijo']), bool(o['sufijo']),
                                        ph, pr)
                if hojas is None:
                    conn.send({'ok': False, 'error': 'el tramo no quedó en sus hojas'})
                    return 1
                docs[o['tramo']] = (doc, bool(o['prefijo']), hojas)
                conn.send({'ok': True, 'hojas': hojas, 'marcas': marcas})
                continue
            for i, inicio, salida in o['dibujar']:
                doc, pref, hojas = docs[i]
                _dibujar(r, doc, pref, hojas, inicio, o['total'], o['subs'], salida,
                         i == 0)
            conn.send({'ok': True})
            return 0


if __name__ == '__main__':
    # Ejecutado como script, sys.path[0] es core/: quitarlo evita que un módulo
    # de core tape a uno de la biblioteca estándar.
    sys.path[0] = str(Path(__file__).resolve().parent.parent)
    proceso_hijo()
