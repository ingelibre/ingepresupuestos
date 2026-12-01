# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Caché de los PDF del Centro de Reportes (3.2.6).

Volver a un reporte que ya se vio lo generaba de nuevo: el Completo del seed
tarda ~7 s en Linux y 11–13 s en Windows, la segunda vez igual que la primera.
Aquí se guardan, en memoria y por sesión, dos cosas:

1. **El PDF terminado** (`con_cache`), con una clave que cubre TODO lo que
   entra al reporte. Un PDF viejo mostrado después de editar es peor que uno
   lento, así que la clave es conservadora: cualquier cambio en la base, en
   el formato o en el entorno la invalida.

2. **El cuerpo maquetado** del Reporte Completo (`maquetas`), que es lo que
   cuesta (QTextDocument). La clave es el HTML del cuerpo mismo más el tamaño
   de la hoja lógica, así que es correcta por construcción: el mismo HTML se
   maqueta igual. Sirve cuando el Completo se rehace por algo que no cambia
   todas sus secciones (editar un metrado no toca el HTML de los ACU, mover
   una sección o quitar la portada no toca ninguno): solo se vuelve a dibujar.

Lo que entra en la huella (`entorno`):

- **La base de datos**: el contador de cambios de la cabecera del archivo
  SQLite (bytes 24–27, «file change counter»; SQLite lo sube en CADA
  transacción que escribe, venga de la conexión o del proceso que venga), más
  dispositivo, inodo, tamaño y mtime del archivo. Cubre partidas, ACU,
  metrados, recursos, pie, gastos generales, cronograma, especificaciones,
  sub-presupuestos, configuración (formato, decimales, moneda, país)… sin
  tener que enumerar tablas. `proyectos.modificado_en` NO sirve: lo suben
  solo cuatro tablas y tiene resolución de un segundo. `PRAGMA data_version`
  necesitaría una conexión abierta toda la sesión (en Windows estorba a quien
  quiera reemplazar el archivo). En modo WAL el contador no se mueve: ahí, y
  con un diario a medio escribir, no se cachea.
- **El formato ya resuelto** (`get_formato(pid)`: lo del usuario con el tema
  del proyecto encima, incluida la vista previa de un tema).
- Decimales, idioma, vocabulario de los complementos activos y su huella de
  contenido, la versión del programa y la fecha de hoy (portada, línea HOY
  del Gantt).
- Las opciones del Centro y el estado del cronograma oculto las pone quien
  llama (`opciones`).

Se guarda solo si la huella de antes de generar es igual a la de después
(nada cambió mientras tanto). Apagar: ``INGEPPTO_PDF_SIN_CACHE=1``.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from collections import OrderedDict
from datetime import date

#: Límite del caché de PDF terminados (bytes) y tamaño máximo de un PDF.
LIMITE_PDF = 128 * 2**20
MAX_UN_PDF = 48 * 2**20
#: Límite estimado de los cuerpos maquetados. Un QTextDocument maquetado ocupa
#: ~100 bytes por carácter de HTML (ACU del seed: 0,23 MB de HTML → 23 MB).
LIMITE_MAQUETAS = 192 * 2**20
BYTES_POR_CARACTER = 100

_lock = threading.RLock()
estadisticas = {'aciertos': 0, 'fallos': 0, 'guardados': 0, 'descartados': 0,
                'maquetas_reusadas': 0, 'maquetas_nuevas': 0}


def activa() -> bool:
    return os.environ.get('INGEPPTO_PDF_SIN_CACHE', '') != '1'


class _LRU:
    """OrderedDict con un tope de peso: lo menos usado sale primero."""

    def __init__(self, limite: int):
        self.limite = limite
        self._d: OrderedDict = OrderedDict()
        self.peso = 0

    def get(self, k, default=None):
        with _lock:
            par = self._d.get(k)
            if par is None:
                return default
            self._d.move_to_end(k)
            return par[0]

    def put(self, k, v, peso: int):
        with _lock:
            viejo = self._d.pop(k, None)
            if viejo is not None:
                self.peso -= viejo[1]
            if peso > self.limite:
                return
            self._d[k] = (v, peso)
            self.peso += peso
            while self.peso > self.limite and self._d:
                _k, (_v, p) = self._d.popitem(last=False)
                self.peso -= p

    def clear(self):
        with _lock:
            self._d.clear()
            self.peso = 0

    def __len__(self):
        return len(self._d)


_PDFS = _LRU(LIMITE_PDF)


def limpiar():
    """Olvida todo (pruebas; también sirve tras restaurar una copia)."""
    _PDFS.clear()
    _MAQUETAS.clear()
    for k in estadisticas:
        estadisticas[k] = 0


# ── Huella ───────────────────────────────────────────────────────────────────

def _estado_bd():
    """Identidad + contador de cambios del archivo de la base, o None si no
    se puede confiar en él (WAL, diario a medio escribir, archivo raro)."""
    from core import database
    ruta = str(database.DB_PATH)
    try:
        st = os.stat(ruta)
        with open(ruta, 'rb') as fh:
            cab = fh.read(100)
    except OSError:
        return None
    if len(cab) < 100 or not cab.startswith(b'SQLite format 3\x00'):
        return None
    if cab[18] != 1 or cab[19] != 1:          # 2 = WAL: el contador no se mueve
        return None
    for sufijo in ('-journal', '-wal'):
        try:
            if os.path.getsize(ruta + sufijo) > 0:
                return None                    # alguien escribe ahora mismo
        except OSError:
            pass
    return (os.path.realpath(ruta), st.st_dev, st.st_ino, st.st_size,
            st.st_mtime_ns, bytes(cab[24:28]), bytes(cab[92:96]))


def _digesto(obj) -> str:
    return hashlib.sha256(repr(obj).encode('utf-8', 'surrogatepass')).hexdigest()


def entorno(pid):
    """Todo lo que entra a un reporte y no pone quien llama, o None (= no
    cachear). Barato: ~2 ms (lo que más pesa es `get_formato`)."""
    bd = _estado_bd()
    if bd is None:
        return None
    try:
        from core import database as d
        from core import pdf_reports
        from core.update_manager import CURRENT_VERSION
        from core.complementos import gestor
        from utils import i18n
        idioma = i18n.idioma_actual()
        vocab = i18n._vocab(idioma)
        decimales = (d.get_decimales_ppto(), d.get_decimales_metrado(),
                     tuple(d.get_decimales_cant_acu(t)
                           for t in ('MO', 'MAT', 'EQ', 'SC')))
        complementos = tuple(
            (i.id, i.paquete.huella if i.paquete else '')
            for i in gestor.activos())
        formato = _digesto(sorted(pdf_reports.get_formato(pid).items()))
    except Exception:  # noqa: BLE001 — sin huella fiable, sin caché
        return None
    return (bd, date.today().isoformat(), CURRENT_VERSION, idioma,
            _digesto(sorted(vocab.items())), complementos, decimales, formato)


# ── PDF terminado ────────────────────────────────────────────────────────────

def _a_temporal(datos: bytes, prefijo: str) -> str:
    tmp = tempfile.NamedTemporaryFile(prefix=prefijo, suffix='.pdf', delete=False)
    try:
        tmp.write(datos)
    finally:
        tmp.close()
    return tmp.name


def buscar(pid, nombre: str, opciones, *, prefijo='reporte_'):
    """(ruta, ficha): la ruta de un PDF temporal NUEVO del caché (el que
    llama lo puede borrar) o None; con None, generar y luego
    `guardar(ficha, ruta)`. Para quien genera en varios pasos (el Completo
    progresivo del Centro); los demás, `con_cache`.

    `opciones()` → (lo_que_eligió_el_usuario, estado_interno): se llama al
    buscar y al guardar. Se guarda solo si la huella y lo elegido no
    cambiaron mientras tanto; el estado interno (el cronograma oculto, que la
    primera vez se crea al generar) se toma del final, que es con lo que
    arrancará la próxima vez."""
    if not activa():
        return None, None
    ent = entorno(pid)
    if ent is None:
        estadisticas['fallos'] += 1
        return None, None
    usuario, interno = opciones()
    datos = _PDFS.get((nombre, pid, usuario, interno, ent))
    if datos is not None:
        estadisticas['aciertos'] += 1
        return _a_temporal(datos, prefijo), None
    estadisticas['fallos'] += 1
    return None, (pid, nombre, usuario, ent, opciones)


def guardar(ficha, ruta):
    """Guarda `ruta` con la `ficha` de `buscar`, si nada cambió desde
    entonces. Con ficha None (caché apagado, sin huella) no hace nada."""
    if ficha is None or not ruta:
        return
    pid, nombre, usuario, ent, opciones = ficha
    usuario2, interno2 = opciones()
    if usuario2 != usuario or entorno(pid) != ent:
        estadisticas['descartados'] += 1
        return
    try:
        with open(ruta, 'rb') as fh:
            datos = fh.read(MAX_UN_PDF + 1)
    except OSError:
        return
    if len(datos) > MAX_UN_PDF:
        return
    _PDFS.put((nombre, pid, usuario2, interno2, ent), datos, len(datos))
    estadisticas['guardados'] += 1


def con_cache(pid, nombre: str, opciones, generar, *, prefijo='reporte_'):
    """La ruta de un PDF temporal NUEVO: del caché si está, o la de
    `generar()` (una ruta o None), que queda guardada (ver `buscar`)."""
    ruta, ficha = buscar(pid, nombre, opciones, prefijo=prefijo)
    if ruta:
        return ruta
    ruta = generar()
    guardar(ficha, ruta)
    return ruta


# ── Cuerpos maquetados del Reporte Completo ─────────────────────────────────

def _clave_maqueta(clave):
    """La clave de `pdf_reports` lleva el HTML entero: se guarda su digesto
    (no el texto) y su tamaño, que da el peso estimado."""
    h = hashlib.sha256()
    n = 0

    def _poner(x):
        nonlocal n
        if isinstance(x, str):
            b = x.encode('utf-8', 'surrogatepass')
            n += len(x)
            h.update(b's%d:' % len(b))
            h.update(b)
        elif isinstance(x, (tuple, list)):
            h.update(b't%d(' % len(x))
            for y in x:
                _poner(y)
            h.update(b')')
        else:
            h.update(('r' + repr(x) + ';').encode())
    _poner(clave)
    return h.hexdigest(), n


class _Maquetas:
    """Lo que `reporte_compuesto` usa como `comp['docs']` (get / []=), pero
    con vida de sesión y tope de memoria."""

    def __init__(self, limite: int):
        self._lru = _LRU(limite)

    def get(self, clave, default=None):
        k, _n = _clave_maqueta(clave)
        v = self._lru.get(k)
        if v is None:
            return default
        estadisticas['maquetas_reusadas'] += 1
        return v

    def __setitem__(self, clave, valor):
        k, n = _clave_maqueta(clave)
        estadisticas['maquetas_nuevas'] += 1
        self._lru.put(k, valor, max(1, n) * BYTES_POR_CARACTER)

    def clear(self):
        self._lru.clear()

    def __len__(self):
        return len(self._lru)


_MAQUETAS = _Maquetas(LIMITE_MAQUETAS)


def maquetas():
    """El almacén de cuerpos maquetados para un reporte compuesto: el de la
    sesión en el hilo de la interfaz; un dict de una sola generación en
    cualquier otro hilo (un QTextDocument no se comparte entre hilos) o con
    el caché apagado."""
    if activa() and threading.current_thread() is threading.main_thread():
        _al_salir()
        return _MAQUETAS
    return {}


class _DeUnaGeneracion:
    """El `comp['docs']` de UN reporte compuesto: el almacén de la sesión
    (`maquetas()`) más una referencia propia a todo lo que esta generación
    maquetó o reutilizó, que dura lo que dura la generación.

    El Completo pide cada cuerpo dos o tres veces (contar hojas, dibujar y,
    si cambió el «de N», redibujar). Con un proyecto grande (Llamkasun, ~919
    partidas) los cuerpos pesan más que el tope de la sesión y el LRU los
    soltaba antes de que se volvieran a pedir: cada sección se maquetaba tres
    veces (99 s en vez de ~35). Lo propio no tiene tope pero solo vive
    mientras vive la generación (el `comp` de `reporte_compuesto` o de
    `_TrabajoCompleto`), así que no sobrevive a una edición: la clave sigue
    siendo el HTML mismo."""

    def __init__(self, sesion):
        self._sesion = sesion
        self._propias: dict = {}

    def get(self, clave, default=None):
        k = _clave_maqueta(clave)[0]
        v = self._propias.get(k)
        if v is None:
            v = self._sesion.get(clave)
            if v is None:
                return default
            self._propias[k] = v
        return v

    def __setitem__(self, clave, valor):
        self._propias[_clave_maqueta(clave)[0]] = valor
        self._sesion[clave] = valor

    def __len__(self):
        return len(self._propias)


def maquetas_de_una_generacion():
    """`comp['docs']` para un reporte compuesto (ver `_DeUnaGeneracion`)."""
    return _DeUnaGeneracion(maquetas())


_enganchado = False


def _al_salir():
    """Los QTextDocument guardados se sueltan antes de que se vaya la
    QApplication (destruirlos después, al desmontar el módulo, puede tumbar
    el cierre)."""
    global _enganchado
    if _enganchado:
        return
    _enganchado = True
    import atexit
    atexit.register(_MAQUETAS.clear)
    try:
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(_MAQUETAS.clear)
    except Exception:  # noqa: BLE001
        pass


# ── Enganches del Centro de Reportes ────────────────────────────────────────

#: Los tipos cuyo HTML lee `_BUILD_HTML_PAPER` más allá de papel/orientación.
_LEEN_PAPEL = {'cronograma_valorizado', 'cronograma_adquisiciones',
               'completo', 'completo_nucleo'}


def pdf_simple(tipo: str, pid: int, sub=None, with_cover: bool = False) -> str:
    """`pdf_reports.generar_pdf_archivo` a un temporal, con caché: la vista
    previa de los reportes de una pieza (en su hilo) y Ctrl+P."""
    from core import pdf_reports

    def generar():
        tmp = tempfile.NamedTemporaryFile(prefix=f"reporte_{tipo}_",
                                          suffix='.pdf', delete=False)
        tmp.close()
        pdf_reports.generar_pdf_archivo(tipo, pid, tmp.name,
                                        with_cover=with_cover, sub=sub)
        return tmp.name

    papel = (tuple(sorted(pdf_reports._BUILD_HTML_PAPER.items()))
             if tipo in _LEEN_PAPEL else ())

    def opciones():
        anexos = _fichas(pid) if tipo == 'especificaciones' else ()
        return (tipo, sub, with_cover, papel, anexos), ()
    return con_cache(pid, 'pdf', opciones, generar, prefijo=f"reporte_{tipo}_")


def _fichas(pid):
    """Las fichas técnicas (PDF) que Especificaciones anexa al final: viven
    en disco, y volver a adjuntar una con el mismo nombre la pisa sin cambiar
    la base. Ruta, tamaño y fecha de cada una."""
    import json
    from core.database import get_db
    conn = get_db()
    try:
        filas = conn.execute(
            "SELECT spec_adjuntos FROM partidas_ppto WHERE proyecto_id=? "
            "AND COALESCE(spec_adjuntos, '') != ''", (pid,)).fetchall()
    finally:
        conn.close()
    out = []
    for (crudo,) in filas:
        try:
            lista = json.loads(crudo) or []
        except (TypeError, ValueError):
            lista = []
        for a in lista if isinstance(lista, list) else []:
            ruta = str((a or {}).get('ruta') or '') if isinstance(a, dict) else ''
            try:
                st = os.stat(ruta)
                out.append((ruta, st.st_size, st.st_mtime_ns))
            except OSError:
                out.append((ruta, None, None))
    return tuple(sorted(out))


def _estado_cronograma(vista):
    """El del CronogramaView oculto del Centro (Gantt y Curva S salen de sus
    widgets): se crea la primera vez que se genera y después no cambia solo."""
    h = getattr(vista, '_cron_helper', None)
    if h is None:
        return None
    g = getattr(h, '_gantt_w', None)
    c = getattr(h, '_curva_w', None)
    ocultas = ()
    try:
        t = g.tbl
        ocultas = tuple(i for i in range(t.columnCount()) if t.isColumnHidden(i))
    except Exception:  # noqa: BLE001
        pass
    return (id(h), getattr(g, 'DAY_W', None), getattr(g, '_escala_unit', None),
            getattr(g, '_show_slack', None), ocultas,
            getattr(c, '_period_days', None))


def opciones_centro(vista, args=(), kwargs=None):
    """Lo que el usuario eligió en el Centro (todo, aunque el reporte no lo
    use: ante la duda, que invalide) y el estado interno del cronograma."""
    def idx(nombre):
        w = getattr(vista, nombre, None)
        return w.currentIndex() if w is not None else None

    def marcado(nombre):
        w = getattr(vista, nombre, None)
        return w.isChecked() if w is not None else None

    try:
        secciones = tuple(vista._secciones_completo_sel())
    except Exception:  # noqa: BLE001
        secciones = None
    try:
        sub = vista._sub_seleccionado()
    except Exception:  # noqa: BLE001
        sub = None
    llamada = (tuple(a for a in args if not callable(a)),
               tuple(sorted((k, v) for k, v in (kwargs or {}).items()
                            if k != 'progress' and not callable(v))))
    usuario = (llamada, idx('_cmb_periodo'), idx('_cmb_papel'),
               marcado('_chk_unahoja'), marcado('_chk_sin_sep'), sub, secciones)
    return usuario, _estado_cronograma(vista)


def buscar_centro(vista, nombre: str, prefijo: str = 'reporte_', **kwargs):
    """`buscar` con las opciones del Centro (`vista`) y la llamada `kwargs`:
    la misma clave que `cacheado(nombre)` sobre un método llamado así."""
    return buscar(vista.pid, nombre, lambda: opciones_centro(vista, (), kwargs),
                  prefijo=prefijo)


def cacheado(nombre: str, prefijo: str = 'reporte_'):
    """Decorador de los `_render_*_pdf` de ReportesView (devuelven una ruta
    temporal o None)."""
    import functools

    def deco(metodo):
        @functools.wraps(metodo)
        def envoltura(self, *a, **k):
            return con_cache(self.pid, nombre,
                             lambda: opciones_centro(self, a, k),
                             lambda: metodo(self, *a, **k), prefijo=prefijo)
        return envoltura
    return deco
