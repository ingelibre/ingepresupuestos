"""El Reporte Completo se ve mientras se genera (3.2.6).

La vista previa del Completo ya no espera al PDF final: `_TrabajoCompleto`
avanza un paso por vuelta del bucle de eventos y la vista muestra lo que ya
está dibujado del principio. Aquí se vigila que:
- el PDF final sea el mismo que con las dos pasadas de antes (contar todo,
  luego dibujar todo con «Página n de N»);
- cambiar de reporte, de secciones o cerrar a mitad corte limpio: sin pasos
  sueltos, sin temporales y sin dejar activo el reporte compuesto;
- Guardar e Imprimir no se habiliten hasta tener el PDF final.
"""
import os
import re
import shutil
import sys
import tempfile

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, '..'))

from PySide6.QtCore import QSettings                              # noqa: E402
from PySide6.QtWidgets import QApplication                        # noqa: E402

_app = QApplication.instance() or QApplication([])

# QSettings en un temporal: la vista lee y escribe las secciones del Completo
# y las hojas recordadas; nunca las de verdad.
_QS_DIR = tempfile.mkdtemp(prefix='qs_completo_progresivo_')
QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, _QS_DIR)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, _QS_DIR)

import core.database as d                                         # noqa: E402

_fd, _tmpdb = tempfile.mkstemp(suffix='_completo_progresivo.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

from pypdf import PdfReader, PdfWriter                            # noqa: E402

import core.pdf_reports as pr                                     # noqa: E402
import views.reportes_view as rvm                                 # noqa: E402

PID = 397                     # PLAZA PRINCIPAL DE YANQUE (seed público)
# Un Completo corto pero con las tres clases de pieza: núcleo con portada,
# divisor, Gantt (se cuenta dibujándolo) y Valorizado (HTML, 2 hojas).
SECCIONES = ['resumen', 'presupuesto', 'cron_gantt', 'cron_valorizado']


def _textos(ruta):
    """Texto de cada hoja, sin la hora del pie del Gantt (cambia de un
    minuto a otro)."""
    return [re.sub(r'\b\d{2}:\d{2}\b', 'HH:MM', p.extract_text() or '')
            for p in PdfReader(ruta).pages]


def _vista(monkeypatch, secciones=SECCIONES):
    # Lo que se prueba aquí es la generación paso a paso: sin el caché de
    # PDF (core/cache_reportes), que la saltaría al repetir un Completo.
    monkeypatch.setenv('INGEPPTO_PDF_SIN_CACHE', '1')
    monkeypatch.setattr(rvm.ReportesView, '_set_busy_cursor', lambda self, on: None)
    v = rvm.ReportesView(PID, 'x', autoselect=False)
    v.resize(1200, 800)
    v.show()
    for c, chk in v._chk_sec.items():
        chk.blockSignals(True)
        chk.setChecked(c in secciones)
        chk.blockSignals(False)
    return v


def _esperar(cond, segundos=60):
    import time
    fin = time.monotonic() + segundos
    while not cond():
        if time.monotonic() > fin:
            raise AssertionError('no terminó a tiempo')
        QApplication.processEvents()


def _dos_pasadas(v) -> str:
    """El Completo como se hacía hasta la 3.2.6: contar TODAS las piezas
    (con el compuesto en modo contar) y después dibujarlas todas con el
    offset y el total global."""
    piezas = v._plan_completo(rapido=False)
    with pr.reporte_compuesto() as comp:
        comp['contar'] = True
        cuentas = []
        for p in piezas:
            r = p['fn']() if p['tipo'] == 'divisor' else p['fn'](0, 1)
            cuentas.append(len(PdfReader(r).pages) if r else 0)
            if r:
                os.unlink(r)
        comp['contar'] = False
        total, rutas, acc = sum(cuentas), [], 0
        for p, n in zip(piezas, cuentas):
            rutas.append(p['fn']() if p['tipo'] == 'divisor' else p['fn'](acc, total))
            acc += n
    w = PdfWriter()
    for r in rutas:
        if r:
            w.append(r)
            os.unlink(r)
    fd, out = tempfile.mkstemp(suffix='_dos_pasadas.pdf')
    os.close(fd)
    with open(out, 'wb') as fh:
        w.write(fh)
    return out


# ── El orden de los pasos, con piezas de mentira (rápido) ────────────────────

class _Pieza:
    """Pieza falsa: un PDF de `hojas` hojas en blanco, y anota con qué
    (offset, total) se dibujó y si fue solo para contar."""

    def __init__(self, hojas, comp_de, llamadas, nombre):
        self.hojas, self.comp_de, self.llamadas, self.nombre = hojas, comp_de, llamadas, nombre

    def __call__(self, offset=None, total=None):
        contar = bool(pr._COMPUESTO and pr._COMPUESTO['contar'])
        self.llamadas.append((self.nombre, 'contar' if contar else (offset, total)))
        w = PdfWriter()
        for _ in range(self.hojas):
            w.add_blank_page(100, 100)
        fd, ruta = tempfile.mkstemp(suffix='.pdf')
        os.close(fd)
        with open(ruta, 'wb') as fh:
            w.write(fh)
        return ruta


def _piezas_falsas(llamadas, gantt_hojas=1):
    defs = [('memoria', 'maquetado', 5), ('acus', 'maquetado', 28),
            ('div', 'divisor', 1), ('gantt', 'dibujado', gantt_hojas),
            ('div2', 'divisor', 1), ('valorizado', 'maquetado', 2)]
    return [dict(tipo=t, num=i + 1, nombre=n, clave=n,
                 fn=_Pieza(h, None, llamadas, n)) for i, (n, t, h) in enumerate(defs)]


@pytest.mark.parametrize('gantt_hojas', [1, 3])
@pytest.mark.parametrize('provisional', [False, True])
def test_cada_pieza_queda_dibujada_con_su_offset_y_el_total(provisional, gantt_hojas):
    llamadas = []
    piezas = _piezas_falsas(llamadas, gantt_hojas)
    t = rvm._TrabajoCompleto(piezas, provisional=provisional)
    t.PROVISIONAL_S = 0 if provisional else t.PROVISIONAL_S   # solo la primera
    vistas = []
    while not t.terminado:
        t.paso()
        assert pr._COMPUESTO is None          # entre pasos, nada activo
        if not t.terminado:                   # al unir se borran las piezas
            vistas.append(len(t.listas()))
    total = 5 + 28 + 1 + gantt_hojas + 1 + 2
    assert len(PdfReader(t.resultado).pages) == total
    os.unlink(t.resultado)
    # La última vez que se dibujó cada pieza numerada fue con su offset y N.
    ultimo = {}
    for nombre, como in llamadas:
        if como != 'contar':
            ultimo[nombre] = como
    acc, esperado = 0, {}
    for p in piezas:
        if p['tipo'] != 'divisor':
            esperado[p['nombre']] = (acc, total)
        acc += p['fn'].hojas
    assert {k: v for k, v in ultimo.items() if k in esperado} == esperado
    # Lo maquetado se cuenta una vez y se dibuja una vez si el Gantt salió
    # de 1 hoja como se estimó (salvo la primera pieza, provisional).
    dibujos = [n for n, c in llamadas if c != 'contar']
    assert [n for n, c in llamadas if c == 'contar'] == ['memoria', 'acus', 'valorizado']
    if gantt_hojas == 1:
        assert dibujos.count('acus') == 1 and dibujos.count('gantt') == 1
        assert dibujos.count('memoria') == (2 if provisional else 1)
    if not provisional:
        # Sin vista previa nada maquetado se dibuja con un N provisional:
        # espera a que el Gantt diga sus hojas (con 3 en vez de la 1
        # estimada se redibujaba todo; en el 396 eran ~7 s).
        assert all(dibujos.count(n) == 1 for n in ('memoria', 'acus', 'valorizado'))
    # La vista previa solo crece.
    assert vistas == sorted(vistas)
    assert t.hojas_por_clave()['gantt'] == gantt_hojas


def test_con_las_hojas_recordadas_nada_se_dibuja_dos_veces():
    llamadas = []
    piezas = _piezas_falsas(llamadas)
    recordadas = {p['clave']: p['fn'].hojas for p in piezas}
    t = rvm._TrabajoCompleto(piezas, provisional=True, recordadas=recordadas)
    while not t.terminado:
        t.paso()
    os.unlink(t.resultado)
    dibujos = [n for n, c in llamadas if c != 'contar']
    assert sorted(dibujos) == sorted(set(dibujos))


def test_cancelar_borra_los_temporales():
    llamadas = []
    t = rvm._TrabajoCompleto(_piezas_falsas(llamadas), provisional=True)
    t.PROVISIONAL_S = 60
    for _ in range(3):
        t.paso()
    rutas = [r for r in t.rutas if r]
    assert rutas
    t.cancelar()
    assert t.terminado and t.cancelado and t.resultado is None
    assert not any(os.path.exists(r) for r in rutas)
    n = len(llamadas)
    t.paso()                                   # ya no hace nada
    assert len(llamadas) == n


# ── En el Centro de Reportes, sobre el seed ──────────────────────────────────

def test_la_vista_previa_se_llena_y_el_pdf_final_es_el_de_dos_pasadas(monkeypatch):
    v = _vista(monkeypatch)
    try:
        ref = _dos_pasadas(v)
        sincrono = v.generar_pdf_sincrono('completo', rapido=False)
        assert _textos(sincrono) == _textos(ref)

        vistos = []
        orig = v._cargar_conservando_vista
        monkeypatch.setattr(v, '_cargar_conservando_vista',
                            lambda p: (vistos.append(v._lbl_generando.isVisible()), orig(p)))
        v._on_card_clicked('completo')
        assert v._trabajo is not None
        assert not v._btn_pdf.isEnabled() and not v._btn_print.isEnabled()
        _esperar(lambda: v._parcial_t is not None or v._trabajo is None)
        if v._trabajo is not None:            # vista provisional a la vista
            assert v._lbl_generando.isVisible()
            assert 'Generando' in v._lbl_generando.text()
            assert v._pdf_doc.pageCount() > 0
            assert not v._btn_pdf.isEnabled() and not v._btn_print.isEnabled()
            assert v._tmp_pdf is None          # nada que guardar todavía
        _esperar(lambda: v._trabajo is None)
        assert vistos and vistos[0]           # hubo vista antes del final
        assert not v._lbl_generando.isVisible()
        assert v._btn_pdf.isEnabled() and v._btn_print.isEnabled()
        assert _textos(v._tmp_pdf) == _textos(ref)
        assert v._pdf_doc.pageCount() == len(PdfReader(ref).pages)
        assert v._parciales == []              # provisionales borrados
        assert pr._COMPUESTO is None
        os.unlink(ref)
        os.unlink(sincrono)
    finally:
        v.close()
        v.deleteLater()


def test_cambiar_de_reporte_a_mitad_corta_el_completo(monkeypatch):
    lanzados = []

    class _Senal:
        def __init__(self):
            self.slots = []

        def connect(self, f):
            self.slots.append(f)

        def emit(self, *a):
            for f in self.slots:
                f(*a)

    class _Falso:
        def __init__(self, tipo, pid, parent=None, sub=None):
            self.tipo = tipo
            self.finished_ok, self.failed = _Senal(), _Senal()

        def start(self):
            lanzados.append(self)

        def isRunning(self):
            return False

    monkeypatch.setattr(rvm, '_PdfWorker', _Falso)
    v = _vista(monkeypatch)
    try:
        v._on_card_clicked('completo')
        trabajo = v._trabajo
        _esperar(lambda: trabajo._hechos >= 2)
        rutas = [r for r in trabajo.rutas if r]
        hechos = trabajo._hechos
        v._on_card_clicked('presupuesto')
        assert trabajo.cancelado and v._trabajo is None
        assert [w.tipo for w in lanzados] == ['presupuesto']
        assert not v._lbl_generando.isVisible()
        assert pr._COMPUESTO is None
        for _ in range(20):
            QApplication.processEvents()
        assert trabajo._hechos == hechos      # ningún paso suelto
        assert not any(os.path.exists(r) for r in rutas)
        lanzados[0].finished_ok.emit(v._tmp_pdf or '/nonexistent/x.pdf')
    finally:
        v.close()
        v.deleteLater()


def test_cambiar_las_secciones_a_mitad_vuelve_a_empezar(monkeypatch):
    v = _vista(monkeypatch)
    try:
        v._on_card_clicked('completo')
        primero = v._trabajo
        _esperar(lambda: primero._hechos >= 1)
        v.cargar()                             # lo mismo: sigue el que va
        assert v._trabajo is primero
        v._chk_sec['cron_gantt'].blockSignals(True)
        v._chk_sec['cron_gantt'].setChecked(False)
        v._chk_sec['cron_gantt'].blockSignals(False)
        v._on_secciones_cambiadas()
        assert primero.cancelado
        segundo = v._trabajo
        assert segundo is not None and segundo is not primero
        assert all(p['clave'] != 'cron_gantt' for p in segundo.piezas)
        _esperar(lambda: v._trabajo is None)
        assert 'Diagrama Gantt' not in ' '.join(_textos(v._tmp_pdf))
    finally:
        v.close()
        v.deleteLater()


def test_cerrar_a_mitad_no_deja_nada_corriendo(monkeypatch):
    v = _vista(monkeypatch)
    v._on_card_clicked('completo')
    trabajo = v._trabajo
    _esperar(lambda: trabajo._hechos >= 1)
    v.close()
    assert trabajo.cancelado and v._trabajo is None
    hechos = trabajo._hechos
    for _ in range(20):
        QApplication.processEvents()
    assert trabajo._hechos == hechos
    assert pr._COMPUESTO is None
    v.deleteLater()


def test_volver_al_completo_con_cache_muestra_la_vista_previa(monkeypatch):
    """Con el caché encendido: la 2.ª vez el Completo sale del caché, y la
    vista previa debe mostrarse. Se quedaba en «Generando vista previa…» para
    siempre porque `_parcial_t` de la 1.ª generación seguía puesto (ronda de
    Windows, 30-11-2026)."""
    from core import cache_reportes
    v = _vista(monkeypatch)
    monkeypatch.delenv('INGEPPTO_PDF_SIN_CACHE', raising=False)
    cache_reportes.limpiar() if hasattr(cache_reportes, 'limpiar') else None
    try:
        v._on_card_clicked('completo')
        _esperar(lambda: v._trabajo is None and v._btn_pdf.isEnabled())
        assert v._preview_stack.currentIndex() == 1
        v._on_card_clicked('presupuesto')
        _esperar(lambda: v._btn_pdf.isEnabled() and v._preview_stack.currentIndex() == 1)
        aciertos = cache_reportes.estadisticas['aciertos']
        v._on_card_clicked('completo')
        _esperar(lambda: v._btn_pdf.isEnabled(), segundos=20)
        for _ in range(10):
            QApplication.processEvents()
        assert cache_reportes.estadisticas['aciertos'] > aciertos   # salió del caché
        assert v._preview_stack.currentIndex() == 1, "la vista previa quedó en «Generando…»"
        assert v._pdf_doc.pageCount() > 0
    finally:
        v.close()
        v.deleteLater()
