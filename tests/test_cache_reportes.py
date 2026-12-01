# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Caché de los PDF del Centro de Reportes (core/cache_reportes.py).

Lo que importa: tras CADA tipo de edición el PDF se regenera y es el mismo
(texto y píxeles hoja por hoja) que el de una generación sin caché; sin
edición, es un acierto. Un PDF viejo mostrado tras editar es peor que lento.

Corre con:  QT_QPA_PLATFORM=offscreen python3 -m pytest tests/test_cache_reportes.py -q
Usa una COPIA temporal del seed.
"""
import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication                          # noqa: E402

import core.config as cfg                                           # noqa: E402
import core.database as d                                           # noqa: E402

_app = QApplication.instance() or QApplication([])
RAIZ = Path(__file__).resolve().parent.parent
_fd, _tmpdb = tempfile.mkstemp(suffix='_cache_reportes.db')
os.close(_fd)
shutil.copy(RAIZ / 'presupuestos_seed.db', _tmpdb)
d.DB_PATH = _tmpdb
cfg.DB_PATH = _tmpdb
d.init_db()
# El pie central del Gantt, vacío, pone la HORA de generación («29 de
# noviembre de 2026, 21:59»): un acierto muestra la hora en que se generó, y
# una prueba que cruza el cambio de minuto vería otro PDF sin caché. Con un
# pie fijo se comparan solo los datos.
d.set_config('rep_pie_central', 'PIE CENTRAL DE PRUEBA')

from core import cache_reportes as cr                               # noqa: E402
from core import pdf_reports as pr                                  # noqa: E402
from views import reportes_view as rv                               # noqa: E402

PID = 397          # PLAZA PRINCIPAL DE YANQUE: ACU, metrados, cronograma, specs


def teardown_module(_m):
    try:
        os.unlink(_tmpdb)
    except OSError:
        pass


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.delenv('INGEPPTO_PDF_SIN_CACHE', raising=False)
    cr.limpiar()
    yield
    cr.limpiar()


@pytest.fixture(scope='module')
def vista():
    # La selección de secciones del Completo se guarda en QSettings, y otro
    # archivo de la misma corrida (test_completo_progresivo) puede haber
    # dejado una corta: aquí se parte de «todas» (ronda de Windows, 30-11).
    from PySide6.QtCore import QSettings
    QSettings('ingePresupuestos', 'reportes').remove(f'completo_secciones_{PID}')
    v = rv.ReportesView(PID, 'cache', autoselect=False)
    yield v
    v.close()


# ── Utilidades ───────────────────────────────────────────────────────────────

def _hojas(ruta):
    """(texto, digesto de los píxeles) de cada hoja."""
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(ruta)
    try:
        out = []
        for p in doc:
            tp = p.get_textpage()
            texto = tp.get_text_range()
            img = p.render(scale=0.75).to_numpy().tobytes()
            out.append((texto, hashlib.sha256(img).hexdigest()))
        return out
    finally:
        doc.close()


def _leer(ruta):
    hojas = _hojas(ruta)
    os.unlink(ruta)
    return hojas


def _diferencias(a, b):
    import difflib
    if len(a) != len(b):
        return f"hojas: {len(a)} con caché, {len(b)} sin caché"
    out = []
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            out.append(f"hoja {i}: " + ("píxeles" if x[0] == y[0] else "\n".join(
                difflib.unified_diff(x[0].splitlines(), y[0].splitlines(),
                                     lineterm='', n=0))[:1500]))
    return "\n".join(out[:4])


def _sin_cache(gen, monkeypatch):
    monkeypatch.setenv('INGEPPTO_PDF_SIN_CACHE', '1')
    try:
        return gen()
    finally:
        monkeypatch.delenv('INGEPPTO_PDF_SIN_CACHE')


def _sql(sql, args=()):
    conn = d.get_db()
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _uno(sql, args=()):
    conn = d.get_db()
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def _comprobar(gen, editar, monkeypatch, *, debe_cambiar=True):
    """Antes: miss y después acierto. Tras `editar`: miss, igual al PDF sin
    caché (y distinto del de antes), y después acierto de nuevo."""
    e = cr.estadisticas
    antes = gen()
    a0 = e['aciertos']
    assert gen() == antes and e['aciertos'] == a0 + 1     # sin edición: acierto
    editar()
    a1 = e['aciertos']
    despues = gen()
    assert e['aciertos'] == a1, "tras editar NO puede ser un acierto"
    sin = _sin_cache(gen, monkeypatch)
    assert despues == sin, _diferencias(despues, sin)
    if debe_cambiar:
        assert despues != antes, "la edición no cambió el reporte (prueba inútil)"
    assert gen() == despues and e['aciertos'] == a1 + 1
    return antes, despues


def _simple(vista, tipo):
    return lambda: _leer(vista.generar_pdf_sincrono(tipo, rapido=False))


def _worker(tipo, sub=None):
    """La vista previa de verdad de un reporte de una pieza: el hilo
    `_PdfWorker` (aquí, su `run` en este hilo)."""
    def gen():
        rutas, fallos = [], []
        w = rv._PdfWorker(tipo, PID, sub=sub)
        w.finished_ok.connect(rutas.append)
        w.failed.connect(fallos.append)
        w.run()
        assert not fallos and rutas
        return _leer(rutas[0])
    return gen


def _partida(n=0):
    return _uno("SELECT id FROM partidas_ppto WHERE proyecto_id=? AND es_titulo=0 "
                "ORDER BY item LIMIT 1 OFFSET ?", (PID, n))[0]


# ── La huella ────────────────────────────────────────────────────────────────

def test_la_huella_ve_lo_que_escribe_otra_conexion():
    """El contador de cambios del archivo cambia con cualquier escritura
    confirmada, venga de la conexión que venga (también las tablas que no
    suben `proyectos.modificado_en`, como `metrados_detalle`)."""
    h0 = cr.entorno(PID)
    assert h0 is not None and cr.entorno(PID) == h0
    conn = sqlite3.connect(_tmpdb)
    # Lo que no cambia nada no escribe (SQLite no toca la hoja): sigue valiendo.
    conn.execute("UPDATE metrados_detalle SET orden=orden "
                 "WHERE id=(SELECT MIN(id) FROM metrados_detalle)")
    conn.commit()
    assert cr.entorno(PID) == h0
    conn.execute("UPDATE metrados_detalle SET orden=COALESCE(orden,0)+1 "
                 "WHERE id=(SELECT MIN(id) FROM metrados_detalle)")
    conn.commit()
    conn.close()
    assert cr.entorno(PID) != h0


def test_con_una_escritura_a_medias_no_se_cachea():
    conn = sqlite3.connect(_tmpdb, isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE configuracion SET valor=valor WHERE clave='idioma'")
    try:
        # Con muchas páginas sucias SQLite ya escribió el diario; si no, el
        # contador todavía no cambió y lo leído sigue siendo lo confirmado.
        if os.path.exists(_tmpdb + '-journal') and os.path.getsize(_tmpdb + '-journal'):
            assert cr.entorno(PID) is None
    finally:
        conn.execute("ROLLBACK")
        conn.close()
    assert cr.entorno(PID) is not None


def test_la_huella_cubre_lo_que_no_esta_en_la_base(monkeypatch):
    from utils import i18n
    h0 = cr.entorno(PID)
    # decimales en memoria (Configuración los pone en la base Y aquí)
    viejo = d.get_decimales_ppto()
    d.set_decimales_ppto(viejo + 1)
    try:
        assert cr.entorno(PID) != h0
    finally:
        d.set_decimales_ppto(viejo)
    # idioma
    monkeypatch.setattr(i18n, '_idioma_actual', 'en')
    assert cr.entorno(PID) != h0
    monkeypatch.setattr(i18n, '_idioma_actual', 'es')
    # la fecha (portada, línea HOY del Gantt)
    import datetime as _dt

    class _Manana(_dt.date):
        @classmethod
        def today(cls):
            return _dt.date(2099, 1, 1)
    monkeypatch.setattr(cr, 'date', _Manana)
    assert cr.entorno(PID) != h0
    monkeypatch.undo()
    assert cr.entorno(PID) == h0


def test_apagada_no_guarda_ni_acierta(vista, monkeypatch):
    monkeypatch.setenv('INGEPPTO_PDF_SIN_CACHE', '1')
    _leer(vista.generar_pdf_sincrono('resumen'))
    _leer(vista.generar_pdf_sincrono('resumen'))
    assert not any(cr.estadisticas.values())
    assert len(cr._PDFS) == 0
    assert cr.maquetas() == {}


def test_un_acierto_es_un_archivo_nuevo(vista):
    """El Centro borra el PDF anterior al cambiar de reporte: cada acierto
    tiene que ser un temporal propio."""
    a = vista.generar_pdf_sincrono('resumen')
    b = vista.generar_pdf_sincrono('resumen')
    assert a != b and cr.estadisticas['aciertos'] == 1
    with open(a, 'rb') as fa, open(b, 'rb') as fb:
        assert fa.read() == fb.read()
    os.unlink(a)
    os.unlink(b)
    c = vista.generar_pdf_sincrono('resumen')
    assert os.path.getsize(c) > 0
    os.unlink(c)


def test_las_maquetas_solo_en_el_hilo_de_la_interfaz():
    assert cr.maquetas() is cr._MAQUETAS
    visto = []
    t = threading.Thread(target=lambda: visto.append(cr.maquetas()))
    t.start()
    t.join()
    assert visto == [{}]


def test_si_cambia_algo_mientras_se_genera_no_se_guarda(vista):
    def generar():
        ruta = pr_tmp()
        _sql("UPDATE partidas SET descripcion=descripcion||' ' WHERE id=?",
             (_partida(5),))
        return ruta

    def pr_tmp():
        fd, ruta = tempfile.mkstemp(suffix='.pdf')
        os.close(fd)
        pr.generar_pdf_archivo('resumen', PID, ruta, with_cover=False)
        return ruta
    ruta = cr.con_cache(PID, 'prueba', lambda: ((), ()), generar)
    os.unlink(ruta)
    assert cr.estadisticas['guardados'] == 0
    assert cr.estadisticas['descartados'] == 1


# ── Cada edición regenera, y sale igual que sin caché ───────────────────────

def test_metrado(monkeypatch):
    pid_p = _uno("SELECT p.id FROM partidas_ppto p JOIN metrados_detalle m "
                 "ON m.partida_id=p.id WHERE p.proyecto_id=? LIMIT 1", (PID,))[0]

    def editar():
        _sql("UPDATE metrados_detalle SET largo=COALESCE(largo,0)+7, "
             "parcial=COALESCE(parcial,0)+7 WHERE partida_id=?", (pid_p,))
        _sql("UPDATE partidas SET metrado=metrado+7 WHERE id=?", (pid_p,))
    _comprobar(_worker('presupuesto'), editar, monkeypatch)


def test_metrado_solo_en_la_planilla(monkeypatch):
    """`metrados_detalle` no tiene trigger hacia `proyectos.modificado_en`."""
    pid_p = _uno("SELECT p.id FROM partidas_ppto p JOIN metrados_detalle m "
                 "ON m.partida_id=p.id WHERE p.proyecto_id=? LIMIT 1", (PID,))[0]
    _comprobar(_worker('metrados'), lambda: _sql(
        "UPDATE metrados_detalle SET descripcion='EJE NUEVO PRUEBA' "
        "WHERE id=(SELECT MIN(id) FROM metrados_detalle WHERE partida_id=?)",
        (pid_p,)), monkeypatch)


def test_precio_de_un_insumo(vista, monkeypatch):
    rid = _uno("SELECT ai.recurso_id FROM acu_items ai JOIN partidas p "
               "ON p.id=ai.partida_id WHERE p.proyecto_id=? "
               "AND ai.sub_partida_id IS NULL LIMIT 1", (PID,))[0]

    def editar():
        conn = d.get_db()
        try:
            d.unificar_precio_recurso(conn, PID, rid, 123.45)
            conn.commit()
        finally:
            conn.close()
    _comprobar(_simple(vista, 'insumos'), editar, monkeypatch)


def test_acu(vista, monkeypatch):
    ai, part = _uno("SELECT ai.id, ai.partida_id FROM acu_items ai JOIN partidas p "
                    "ON p.id=ai.partida_id WHERE p.proyecto_id=? "
                    "AND ai.sub_partida_id IS NULL ORDER BY p.item LIMIT 1", (PID,))

    def editar():
        conn = d.get_db()
        try:
            conn.execute("UPDATE acu_items SET cantidad=cantidad*2+1, "
                         "cuadrilla=cuadrilla*2 WHERE id=?", (ai,))
            d._recalcular_pu(conn, part)
            conn.commit()
        finally:
            conn.close()
    _comprobar(_simple(vista, 'acus'), editar, monkeypatch)


def test_pie(vista, monkeypatch):
    """`pie_rubros` tampoco sube `proyectos.modificado_en`."""
    _comprobar(_simple(vista, 'presupuesto'), lambda: _sql(
        "UPDATE pie_rubros SET activo=1-activo, pct=pct+3 WHERE proyecto_id=? "
        "AND tipo='pct_cd'",
        (PID,)), monkeypatch)


def test_gastos_generales(vista, monkeypatch):
    _comprobar(_simple(vista, 'gastos_generales'), lambda: _sql(
        "INSERT INTO gastos_generales (proyecto_id, rubro, tipo, descripcion, "
        "unidad, n_personas, tiempo, pct_participacion, precio, orden) "
        "VALUES (?, 'GG', 'item', 'INGENIERO DE PRUEBA', 'MES', 1, 2, 100, 5000, 99)",
        (PID,)), monkeypatch)


def test_formato(vista, monkeypatch):
    _comprobar(_simple(vista, 'presupuesto'),
               lambda: d.set_config('rep_empresa_nombre', 'Constructora Caché SAC'),
               monkeypatch)


def test_escala_del_texto(vista, monkeypatch):
    _comprobar(_simple(vista, 'acus'),
               lambda: d.set_config('rep_escala_texto', '80'), monkeypatch)
    d.set_config('rep_escala_texto', '100')


def test_tema(vista, monkeypatch, tmp_path):
    from core import temas
    from core.complementos import gestor
    monkeypatch.setattr(gestor, 'raiz', lambda: tmp_path / 'compl')
    monkeypatch.delenv(gestor.VARIABLE_SEGURO, raising=False)
    gestor.invalidar()
    gen = _simple(vista, 'resumen')

    def editar():
        i = gestor.instalar(RAIZ / 'complementos' / 'tema-sobrio')
        gestor.activar(i.id, i.paquete.huella)
        temas.elegir_proyecto(PID, next(iter(temas.disponibles())))
    try:
        _comprobar(gen, editar, monkeypatch)
        # La vista previa de un tema no toca la base: entra por el formato
        # ya resuelto (`get_formato`).
        tema = next(iter(temas.disponibles().values()))
        temas.elegir_proyecto(PID, temas.DE_FABRICA)
        antes = gen()
        with temas.usando(tema):
            n = cr.estadisticas['aciertos']
            con = gen()
            assert cr.estadisticas['aciertos'] == n
            assert con == _sin_cache(gen, monkeypatch)
        assert con != antes
        assert gen() == antes
    finally:
        temas.elegir_proyecto(PID, '')
        monkeypatch.undo()
        gestor.invalidar()


def test_decimales(vista, monkeypatch):
    viejo = d.get_decimales_ppto()

    def editar():
        d.set_config('decimales_presupuesto', str(viejo + 1))
        d.set_decimales_ppto(viejo + 1)
    try:
        _comprobar(_simple(vista, 'presupuesto'), editar, monkeypatch)
    finally:
        d.set_config('decimales_presupuesto', str(viejo))
        d.set_decimales_ppto(viejo)


def test_moneda(vista, monkeypatch):
    viejo = _uno("SELECT moneda FROM proyectos WHERE id=?", (PID,))[0]
    try:
        _comprobar(_simple(vista, 'presupuesto'), lambda: _sql(
            "UPDATE proyectos SET moneda='Dólares' WHERE id=?", (PID,)), monkeypatch)
    finally:
        _sql("UPDATE proyectos SET moneda=? WHERE id=?", (viejo, PID))


def test_idioma(vista, monkeypatch):
    from utils import i18n
    try:
        # El cuerpo de los reportes sale en castellano en cualquier idioma,
        # pero lo que pasa por tr() podría cambiar: invalida igual.
        _comprobar(_simple(vista, 'resumen'), lambda: i18n.set_idioma('en'),
                   monkeypatch, debe_cambiar=False)
    finally:
        i18n.set_idioma('es')


def test_cronograma_valorizado(vista, monkeypatch):
    part = _uno("SELECT cp.partida_id FROM cronograma_partidas cp JOIN partidas p "
                "ON p.id=cp.partida_id WHERE p.proyecto_id=? AND p.es_titulo=0 "
                "ORDER BY p.item LIMIT 1", (PID,))[0]
    _comprobar(_simple(vista, 'cronograma_valorizado'), lambda: _sql(
        "UPDATE cronograma_partidas SET duracion=duracion+40 WHERE partida_id=?",
        (part,)), monkeypatch)


def test_cronograma_gantt_y_curva(vista, monkeypatch):
    part = _uno("SELECT cp.partida_id FROM cronograma_partidas cp JOIN partidas p "
                "ON p.id=cp.partida_id WHERE p.proyecto_id=? AND p.es_titulo=0 "
                "ORDER BY p.item LIMIT 1 OFFSET 1", (PID,))[0]
    gantt, curva = _simple(vista, 'cronograma'), _simple(vista, 'cronograma_curva_s')
    g0, c0 = gantt(), curva()
    _sql("UPDATE cronograma_partidas SET inicio_dia=inicio_dia+25 WHERE partida_id=?",
         (part,))
    n = cr.estadisticas['aciertos']
    g1, c1 = gantt(), curva()
    assert cr.estadisticas['aciertos'] == n
    assert g1 == _sin_cache(gantt, monkeypatch) and g1 != g0
    assert c1 == _sin_cache(curva, monkeypatch)
    assert gantt() == g1 and curva() == c1
    assert cr.estadisticas['aciertos'] == n + 2


def test_el_cronograma_oculto_recien_creado_da_lo_mismo(monkeypatch):
    """La primera vez el Gantt crea el CronogramaView oculto y se guarda con
    su estado de después: lo que sale con ese estado ya creado (sin caché)
    tiene que ser lo mismo que lo guardado."""
    v = rv.ReportesView(PID, 'cache2', autoselect=False)
    try:
        for tipo in ('cronograma', 'cronograma_curva_s'):
            gen = _simple(v, tipo)
            primero = gen()
            assert gen() == primero == _sin_cache(gen, monkeypatch)
        assert cr.estadisticas['aciertos'] == 2
    finally:
        v.close()


def test_opciones_del_centro(vista, monkeypatch):
    gen = _simple(vista, 'cronograma_valorizado')
    _comprobar(gen, lambda: vista._cmb_periodo.setCurrentIndex(1), monkeypatch)
    vista._cmb_periodo.setCurrentIndex(0)
    _comprobar(gen, lambda: vista._chk_unahoja.setChecked(
        not vista._chk_unahoja.isChecked()), monkeypatch)


def test_especificacion(vista, monkeypatch):
    part = _partida(2)
    _comprobar(_simple(vista, 'especificaciones'), lambda: _sql(
        "UPDATE partidas SET especificaciones=? WHERE id=?",
        ('<p>ESPECIFICACIÓN DE PRUEBA DEL CACHÉ: concreto f\'c=210.</p>', part)),
        monkeypatch)


def _pdf_de_una_hoja(ruta, texto):
    from PySide6.QtGui import QPainter, QPdfWriter
    w = QPdfWriter(str(ruta))
    p = QPainter(w)
    p.drawText(200, 400, texto)
    p.end()


def test_ficha_tecnica_pisada_en_disco(vista, monkeypatch, tmp_path):
    """La ficha anexa vive en disco: si el archivo cambia sin que cambie la
    base, la huella lo ve igual (mira ruta, tamaño y fecha)."""
    from core import adjuntos as ADJ
    monkeypatch.setattr(cfg, 'UPLOADS_DIR', tmp_path / 'uploads')
    part = _partida(4)
    origen = tmp_path / 'ficha.pdf'
    _pdf_de_una_hoja(origen, 'FICHA TECNICA VERSION UNO')
    ADJ.spec_agregar(part, str(origen))
    _pdf_de_una_hoja(origen, 'FICHA TECNICA VERSION DOS, OTRA')

    def pisar():
        destino = ADJ.spec_adjuntos(part)[0]['ruta']
        shutil.copyfile(origen, destino)
    try:
        antes, despues = _comprobar(_worker('especificaciones'), pisar, monkeypatch)
        assert 'VERSION DOS' in despues[-1][0] and 'VERSION UNO' in antes[-1][0]
    finally:
        ADJ.spec_quitar(part, 'ficha.pdf')


def test_sub_presupuesto(vista, monkeypatch):
    part = _partida(3)

    def editar():
        conn = d.get_db()
        try:
            cur = conn.execute("INSERT INTO sub_presupuestos (proyecto_id, nombre, orden) "
                               "VALUES (?, 'SUB DE PRUEBA', 9)", (PID,))
            conn.execute("UPDATE partidas SET sub_presupuesto_id=? WHERE id=?",
                         (cur.lastrowid, part))
            conn.commit()
        finally:
            conn.close()
    _comprobar(_worker('presupuesto'), editar, monkeypatch)
    sub = _uno("SELECT id FROM sub_presupuestos WHERE nombre='SUB DE PRUEBA'")[0]
    _comprobar(_worker('presupuesto', sub=sub), lambda: _sql(
        "UPDATE sub_presupuestos SET nombre='SUB RENOMBRADO' WHERE id=?", (sub,)),
        monkeypatch)


def test_renombrar_partida(vista, monkeypatch):
    part = _partida(0)
    _comprobar(_simple(vista, 'acus'), lambda: _sql(
        "UPDATE partidas SET descripcion='PARTIDA RENOMBRADA PARA EL CACHÉ' "
        "WHERE id=?", (part,)), monkeypatch)


def test_deshacer(vista, monkeypatch):
    from core.historial import Historial
    h = Historial(PID)
    gen = _simple(vista, 'presupuesto')
    original = gen()
    _sql("UPDATE partidas SET descripcion='ANTES DE DESHACER' WHERE id=?",
         (_partida(1),))
    assert h.revisar()
    editado = gen()
    assert editado != original
    n = cr.estadisticas['aciertos']
    assert h.deshacer()
    deshecho = gen()
    assert cr.estadisticas['aciertos'] == n, "deshacer cambió la base: no es acierto"
    assert deshecho == _sin_cache(gen, monkeypatch)
    assert [t for t, _ in deshecho] == [t for t, _ in original]


# ── El Reporte Completo ──────────────────────────────────────────────────────

def test_completo(vista, monkeypatch):
    """Sin edición, acierto. Tras editar un metrado se rehace reutilizando lo
    maquetado de las secciones cuyo HTML no cambió, e igual a sin caché.
    Quitando la última sección, todo lo maquetado se reutiliza (cambia solo
    la numeración) y sale igual a sin caché."""
    gen = lambda: _leer(vista.generar_pdf_sincrono('completo', rapido=False))  # noqa: E731
    pid_p = _uno("SELECT p.id FROM partidas_ppto p JOIN metrados_detalle m "
                 "ON m.partida_id=p.id WHERE p.proyecto_id=? LIMIT 1 OFFSET 2",
                 (PID,))[0]
    e = cr.estadisticas
    marcadas = vista._secciones_completo_sel()
    assert 'cron_curva' in marcadas and len(marcadas) > 8

    def editar():
        _sql("UPDATE metrados_detalle SET largo=COALESCE(largo,0)+3, "
             "parcial=COALESCE(parcial,0)+3 WHERE partida_id=?", (pid_p,))
        _sql("UPDATE partidas SET metrado=metrado+3 WHERE id=?", (pid_p,))
        e['maquetas_nuevas'] = 0
    _comprobar(gen, editar, monkeypatch)
    # Algunas secciones no cambian con un metrado (Memoria, Especificaciones…)
    assert 0 < e['maquetas_nuevas'] < len(marcadas) - 2

    def quitar():
        vista._chk_sec['cron_curva'].setChecked(False)
        e['maquetas_nuevas'] = 0
    try:
        _comprobar(gen, quitar, monkeypatch)
        assert e['maquetas_nuevas'] == 0
    finally:
        vista._chk_sec['cron_curva'].setChecked(True)


def test_completo_progresivo_del_centro(monkeypatch):
    """La vista previa del Completo (paso a paso, `_TrabajoCompleto`) usa la
    misma clave que el de una vez (Ctrl+P): uno guarda y el otro acierta, y
    tras editar se rehace paso a paso, igual que sin caché."""
    monkeypatch.setattr(rv.ReportesView, '_set_busy_cursor', lambda self, on: None)
    v = rv.ReportesView(PID, 'progresivo', autoselect=False)
    v.resize(1200, 800)
    v.show()
    for c, chk in v._chk_sec.items():          # un Completo corto
        chk.blockSignals(True)
        chk.setChecked(c in ('resumen', 'presupuesto', 'cron_valorizado'))
        chk.blockSignals(False)

    def esperar():
        import time
        fin = time.monotonic() + 120
        while v._trabajo is not None or v._tmp_pdf is None:
            assert time.monotonic() < fin, 'no terminó a tiempo'
            QApplication.processEvents()

    def vista_previa():
        v._tmp_pdf = None
        v._tipo_actual = None
        v._on_card_clicked('completo')
        esperar()
        with open(v._tmp_pdf, 'rb') as fh:
            datos = fh.read()
        return _hojas(v._tmp_pdf), datos

    try:
        sincrono = _leer(v.generar_pdf_sincrono('completo', rapido=False))
        n = cr.estadisticas['aciertos']
        hojas, _ = vista_previa()
        assert cr.estadisticas['aciertos'] == n + 1 and v._trabajo is None
        assert hojas == sincrono
        _sql("UPDATE partidas SET descripcion='PROGRESIVO TRAS EDITAR' WHERE id=?",
             (_partida(0),))
        hojas2, _ = vista_previa()
        assert cr.estadisticas['aciertos'] == n + 1
        sin = _sin_cache(lambda: _leer(v.generar_pdf_sincrono('completo', rapido=False)),
                         monkeypatch)
        assert hojas2 == sin, _diferencias(hojas2, sin)
        assert hojas2 != hojas
        assert _leer(v.generar_pdf_sincrono('completo', rapido=False)) == hojas2
        assert cr.estadisticas['aciertos'] == n + 2       # lo guardó el progresivo
    finally:
        v.close()
        v.deleteLater()


def test_el_completo_maqueta_cada_cuerpo_una_vez(vista, monkeypatch):
    """Una generación del Completo pide cada cuerpo dos o tres veces (contar
    hojas, dibujar y redibujar con el «de N» final), pero lo maqueta UNA vez
    aunque el almacén de la sesión no pueda guardarlo. Con el seed grande
    (396, ~919 partidas) los cuerpos pasan el tope de la sesión y el LRU los
    soltaba entre pasada y pasada: cada sección se maquetaba tres veces (99 s
    en vez de ~35). Y sale igual que sin caché."""
    from collections import Counter
    monkeypatch.setattr(cr, '_MAQUETAS', cr._Maquetas(1))     # no cabe nada
    pedidos, maquetados = Counter(), Counter()
    R = pr._PdfRenderer

    def contar(nombre, cuenta):
        orig = getattr(R, nombre)

        def envoltura(self, body_html, *a, **k):
            cuenta[(nombre, body_html, self._pagina_logica())] += 1
            return orig(self, body_html, *a, **k)
        monkeypatch.setattr(R, nombre, envoltura)
    contar('_render_to_path', pedidos)
    contar('_maquetar', maquetados)
    contar('_maquetar_por_bloques', maquetados)
    hojas = _leer(vista.generar_pdf_sincrono('completo', rapido=False))
    assert max(pedidos.values()) >= 2, "la prueba no pidió nada dos veces"
    veces = sorted(maquetados.values())
    assert veces and veces[-1] == 1, veces
    sin = _sin_cache(lambda: _leer(vista.generar_pdf_sincrono(
        'completo', rapido=False)), monkeypatch)
    assert hojas == sin, _diferencias(hojas, sin)
