"""Editores de especificaciones y memoria descriptiva: alineación, guardado y
solo lectura (pendientes de la caza de bugs de la 3.2.8, 1-12-2026).

Cada prueba arma un proyecto desde cero sobre una copia temporal del seed,
nunca la BD activa. La IA se simula: nunca hay red ni claves.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest                                               # noqa: E402
from PySide6.QtCore import Qt                               # noqa: E402
from PySide6.QtGui import QTextCursor                       # noqa: E402
from PySide6.QtWidgets import QApplication                  # noqa: E402

import core.database as d                                   # noqa: E402

_app = QApplication.instance() or QApplication([])

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_specs_memoria_test.db')
os.close(_fd)
shutil.copy(SEED, _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

from core import partidas_ops as ops                        # noqa: E402

_VIVAS = []


def teardown_module(_m):
    for w in _VIVAS:
        try:
            w.hide()
            w.deleteLater()
        except RuntimeError:
            pass                 # la cerró `_cerrar_proyecto_tab`
    QApplication.processEvents()


def _sql(q, *a):
    conn = d.get_db()
    try:
        r = conn.execute(q, a).fetchall()
        conn.commit()
        return [tuple(x) for x in r]
    finally:
        conn.close()


def _proyecto(nombre='ZZ specs', estado='elaboracion'):
    c = d.get_db()
    pid = c.execute(
        "INSERT INTO proyectos (nombre, jornada_laboral, plazo, gf_pct,"
        " utilidad_pct, igv_pct, moneda, estado)"
        " VALUES (?,8,60,10,5,18,'Soles',?)", (nombre, estado)).lastrowid
    ops.insertar_titulo(c, pid, '01', 'ESTRUCTURAS', None)
    ids = [ops.insertar_partida(c, pid, item, desc, 'm3', None)
           for item, desc in (('01.01', 'ZZ ZAPATAS'), ('01.02', 'ZZ MUROS'))]
    c.commit()
    c.close()
    return pid, ids


def _vista(pid):
    from views.proyecto_view import ProyectoView
    from models.usuario import Usuario
    v = ProyectoView(pid, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _VIVAS.append(v)
    QApplication.processEvents()
    return v


def _spec(p):
    return _sql("SELECT especificaciones FROM partidas WHERE id=?", p)[0][0] or ''


def _memoria(pid):
    return _sql("SELECT memoria_descriptiva FROM proyectos WHERE id=?", pid)[0][0] or ''


def _cursor_en_bloque(edit, n):
    c = edit.textCursor()
    c.setPosition(edit.document().findBlockByNumber(n).position())
    edit.setTextCursor(c)


_IZQ = next(a for _i, t, a in __import__('views.proyecto_view', fromlist=['x'])
            ._ALINEACIONES_TEXTO if t == "Alinear izquierda")


# ── 1. «Alinear izquierda» llega al PDF y al Word ───────────────────────────

LARGO = ("Texto bastante largo para que ocupe varias líneas en el reporte y se "
         "note si sale justificado o a la izquierda. ") * 4


def _spec_con_izquierda():
    """Partida con tres párrafos: el 1.º alineado a la izquierda por el
    usuario, el 2.º sin tocar y el 3.º centrado."""
    pid, (p, _o) = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    v.txt_spec.setHtml(f'<p>IZQ {LARGO}</p><p>JUS {LARGO}</p><p>CEN corto</p>')
    _cursor_en_bloque(v.txt_spec, 0)
    v._spec_align(_IZQ)
    _cursor_en_bloque(v.txt_spec, 2)
    v._spec_align(Qt.AlignHCenter)
    v._guardar_spec()
    return pid, p, v


def test_alinear_izquierda_se_guarda_y_vuelve_al_editor():
    pid, p, v = _spec_con_izquierda()
    html = _spec(p)
    assert html.count('align="left"') == 1
    # Vuelve a cargarse como izquierda explícita y se conserva al regrabar.
    v.cargar_acu(p)
    al = v.txt_spec.document().findBlockByNumber(0).blockFormat().alignment()
    assert al & Qt.AlignAbsolute
    v._guardar_spec()
    assert _spec(p).count('align="left"') == 1


def test_alinear_izquierda_sale_a_la_izquierda_en_word(tmp_path):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from core import word_reports as wr
    pid, p, _v = _spec_con_izquierda()
    out = str(tmp_path / 'specs.docx')
    wr.generar_word('especificaciones', pid, out)
    pars = {x.text[:3]: x.alignment for x in Document(out).paragraphs
            if x.text[:3] in ('IZQ', 'JUS', 'CEN')}
    assert pars == {'IZQ': WD_ALIGN_PARAGRAPH.LEFT,
                    'JUS': WD_ALIGN_PARAGRAPH.JUSTIFY,
                    'CEN': WD_ALIGN_PARAGRAPH.CENTER}


def test_alinear_izquierda_sale_a_la_izquierda_en_pdf():
    """El HTML del PDF lo respeta: el párrafo izquierdo conserva su
    `align="left"`; el que nadie tocó sigue justificado."""
    import re
    from core import pdf_reports as pr
    pid, p, _v = _spec_con_izquierda()
    html = pr._chunk_especificacion_partida(
        {'item': '01.01', 'descripcion': 'ZZ', 'es_titulo': 0}, _spec(p))
    tag_izq = re.search(r'<p[^>]*>IZQ', html).group(0)
    tag_jus = re.search(r'<p[^>]*>JUS', html).group(0)
    assert 'align="left"' in tag_izq and 'justify' not in tag_izq
    assert 'justify' in tag_jus


def test_memoria_alinear_izquierda_en_pdf_y_word(tmp_path):
    import re
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from core import pdf_reports as pr, word_reports as wr
    pid, _ids = _proyecto()
    v = _vista(pid)
    v.txt_memoria.setHtml(f'<p>IZQ {LARGO}</p><p>JUS {LARGO}</p>')
    _cursor_en_bloque(v.txt_memoria, 0)
    v._mem_align(_IZQ)
    v._guardar_memoria()
    html = pr._procesar_cuerpo_html_spec(_memoria(pid))
    assert 'align="left"' in re.search(r'<p[^>]*>IZQ', html).group(0)
    assert 'justify' in re.search(r'<p[^>]*>JUS', html).group(0)
    out = str(tmp_path / 'memoria.docx')
    wr.generar_word('memoria_descriptiva', pid, out)
    pars = {x.text[:3]: x.alignment for x in Document(out).paragraphs
            if x.text[:3] in ('IZQ', 'JUS')}
    assert pars == {'IZQ': WD_ALIGN_PARAGRAPH.LEFT,
                    'JUS': WD_ALIGN_PARAGRAPH.JUSTIFY}


def test_titulo_de_la_ia_y_parrafo_siguiente_siguen_justificados():
    """Los títulos de `a_html` traen `text-align:left` de estilo: no cuentan
    como «izquierda del usuario», ni el párrafo que se escribe tras ellos."""
    from core.textos_spec import a_html
    pid, (p, _o) = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    v.txt_spec.setHtml(a_html('1. DESCRIPCIÓN\nTexto de la IA.'))
    c = v.txt_spec.textCursor()
    c.setPosition(v.txt_spec.document().findBlockByNumber(0).position())
    c.movePosition(QTextCursor.EndOfBlock)
    v.txt_spec.setTextCursor(c)
    v.txt_spec.textCursor().insertBlock()
    v.txt_spec.textCursor().insertText('Escrito tras el título')
    v._guardar_spec()
    assert 'align="left"' not in _spec(p)


# ── 3. Solo lectura: la barra de formato no actúa ───────────────────────────

def test_en_solo_lectura_la_barra_de_formato_queda_desactivada():
    """En «Aprobado» la barra (negrita, alinear, lista) seguía actuando sobre
    el editor de solo lectura y lo marcaba «Sin guardar» sin guardar."""
    pid, (p, _o) = _proyecto(estado='aprobado')
    _sql("UPDATE partidas SET especificaciones='<p>Hola</p>' WHERE id=?", p)
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    assert v.txt_spec.isReadOnly() and v.txt_memoria.isReadOnly()
    assert not v._spec_toolbar.isEnabled()
    assert not v._mem_toolbar.isEnabled()
    assert not v.btn_bold.isEnabled() and not v.btn_mem_bold.isEnabled()
    # Aunque algo llegue a tocar el documento, no queda «Sin guardar».
    v._spec_bold()
    v._on_spec_modificada()
    v._on_memoria_editada()
    assert not v._spec_modificada
    assert v.lbl_spec_estado.text() == '' and v.lbl_memoria_estado.text() == ''


def test_al_volver_a_elaboracion_la_barra_se_reactiva():
    pid, (_p, _o) = _proyecto(estado='aprobado')
    v = _vista(pid)
    assert not v._spec_toolbar.isEnabled()
    _sql("UPDATE proyectos SET estado='elaboracion' WHERE id=?", pid)
    v._proy['estado'] = 'elaboracion'
    v._recalcular_estado_flags()
    v._aplicar_modo_solo_lectura()
    assert v._spec_toolbar.isEnabled() and v._mem_toolbar.isEnabled()


# ── 2. Lo escrito en specs y memoria no se pierde ───────────────────────────

def _escribir(edit, texto):
    """Como el usuario: con el cursor al final (dispara textChanged)."""
    c = edit.textCursor()
    c.movePosition(QTextCursor.End)
    edit.setTextCursor(c)
    edit.textCursor().insertText(texto)


def _ctrl_s(widget):
    """Ctrl+S como lo entrega Qt: primero ShortcutOverride, luego la tecla."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    ov = QKeyEvent(QEvent.ShortcutOverride, Qt.Key_S, Qt.ControlModifier, 's')
    QApplication.sendEvent(widget, ov)
    assert ov.isAccepted()           # el QShortcut del bloc no se lo lleva
    QApplication.sendEvent(
        widget, QKeyEvent(QEvent.KeyPress, Qt.Key_S, Qt.ControlModifier, 's'))


def test_ctrl_s_guarda_la_especificacion_y_la_memoria():
    pid, (p, _o) = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    _escribir(v.txt_spec, 'Spec escrita')
    _ctrl_s(v.txt_spec)
    assert 'Spec escrita' in _spec(p) and not v._spec_modificada
    _escribir(v.txt_memoria, 'Memoria escrita')
    _ctrl_s(v.txt_memoria)
    assert 'Memoria escrita' in _memoria(pid) and not v._memoria_modificada


def test_autoguardado_tras_dejar_de_escribir():
    pid, (p, _o) = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    _escribir(v.txt_spec, 'Spec sola')
    _escribir(v.txt_memoria, 'Memoria sola')
    assert v._timer_textos.isActive()
    assert 'Spec sola' not in _spec(p)
    v._timer_textos.timeout.emit()          # pasaron los 2 s
    assert 'Spec sola' in _spec(p)
    assert 'Memoria sola' in _memoria(pid)


def test_al_salir_del_editor_se_guarda():
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QFocusEvent
    pid, (p, _o) = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    _escribir(v.txt_spec, 'Al salir')
    QApplication.sendEvent(v.txt_spec, QFocusEvent(QEvent.FocusOut, Qt.TabFocusReason))
    assert 'Al salir' in _spec(p)


def test_antes_de_generar_reportes_se_guarda():
    pid, (p, _o) = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    _escribir(v.txt_spec, 'Para el reporte')
    _escribir(v.txt_memoria, 'Memoria al reporte')
    v._reportes_view_para_generar()          # Ctrl+P y el Centro pasan por aquí
    assert 'Para el reporte' in _spec(p)
    assert 'Memoria al reporte' in _memoria(pid)


def test_al_cerrar_la_pestana_o_la_app_se_guarda():
    from views.main_window import MainWindow
    pid, (p, _o) = _proyecto()
    v = _vista(pid)
    v.setProperty("vista_nombre", f"proyecto_{pid}")
    v.tree.setCurrentItem(v._id_to_item[p])

    class _Falsa:                            # solo lo que usan los dos métodos
        pass
    mw = _Falsa()
    from PySide6.QtWidgets import QStackedWidget
    mw.stack = QStackedWidget()
    mw.stack.addWidget(v)
    mw._proyectos_abiertos = [{'pid': pid}]
    mw._ir_a_dashboard = lambda: None
    mw._abrir_proyecto = lambda _p: None
    mw._notificar_tabs_proyectos = lambda: None
    _escribir(v.txt_spec, 'Cierre de pestaña')
    v._timer_textos.stop()
    MainWindow._cerrar_proyecto_tab(mw, pid)
    assert 'Cierre de pestaña' in _spec(p)

    # Cierre de la app: otra vista con memoria sin guardar.
    pid2, _ids = _proyecto('ZZ cierre app')
    v2 = _vista(pid2)
    mw.stack.addWidget(v2)
    _escribir(v2.txt_memoria, 'Cierre de la app')
    v2._timer_textos.stop()
    from PySide6.QtGui import QCloseEvent
    import core.backup as bk
    orig = (bk.crear_backup, bk.rotar_backups)
    bk.crear_backup, bk.rotar_backups = (lambda *a, **k: None), (lambda *a, **k: None)
    try:
        mw.findChildren = lambda *_a: []
        try:
            MainWindow.closeEvent(mw, QCloseEvent())
        except (TypeError, AttributeError):
            pass                             # super().closeEvent de la falsa
    finally:
        bk.crear_backup, bk.rotar_backups = orig
    assert 'Cierre de la app' in _memoria(pid2)


def test_en_solo_lectura_no_se_guarda_nada(monkeypatch):
    """Si el proyecto pasó a «Aprobado» (desde Inicio) con texto pendiente,
    ni el autoguardado ni Ctrl+S escriben."""
    pid, (p, _o) = _proyecto()
    v = _vista(pid)
    v.tree.setCurrentItem(v._id_to_item[p])
    _escribir(v.txt_spec, 'No debe guardarse')
    _escribir(v.txt_memoria, 'Tampoco esto')
    _sql("UPDATE proyectos SET estado='aprobado' WHERE id=?", pid)
    v.guardar_textos_pendientes()
    _ctrl_s(v.txt_spec)
    assert 'No debe guardarse' not in _spec(p)
    assert 'Tampoco esto' not in _memoria(pid)
    assert v.txt_spec.isReadOnly()


# ── 5. «Ampliar sección» conserva el resto de la memoria ────────────────────

def _png_b64():
    import base64
    from PySide6.QtCore import QBuffer, QByteArray, QIODeviceBase
    from PySide6.QtGui import QImage, QColor
    img = QImage(8, 8, QImage.Format_RGB32)
    img.fill(QColor('#F37329'))
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODeviceBase.WriteOnly)
    img.save(buf, 'PNG')
    buf.close()
    return base64.b64encode(bytes(ba)).decode('ascii')


def test_ampliar_seccion_solo_cambia_esa_seccion(monkeypatch):
    """Rehacía TODA la memoria desde texto plano: se perdían las imágenes y
    el formato de las demás secciones. La IA está simulada (sin red)."""
    import core.ai_specs as ai
    import views.proyecto_view as pv
    pid, _ids = _proyecto()
    v = _vista(pid)
    img = _png_b64()
    v.txt_memoria.setHtml(
        '<p><b>1. ANTECEDENTES</b></p>'
        f'<p>Texto con <i>cursiva</i> y foto <img src="data:image/png;base64,{img}" width="8"/></p>'
        '<p></p>'
        '<p><b>2. OBJETIVOS</b></p><p>Objetivo corto.</p><p></p>'
        '<p><b>3. JUSTIFICACION</b></p><p align="center"><u>Centrado subrayado</u></p>')
    v._guardar_memoria()

    pedidos = []

    def _falsa(proyecto_id, numero, nombre, contenido, extra=None):
        pedidos.append((numero, contenido))
        return ('2. OBJETIVOS\nObjetivo ampliado uno.\nObjetivo ampliado dos.', None)
    monkeypatch.setattr(ai, 'ampliar_seccion_memoria', _falsa)
    monkeypatch.setattr(pv._WorkerAmpliarSeccion, 'start', lambda s: s.run())
    monkeypatch.setattr(pv._DialogAmpliarSeccion, 'exec',
                        lambda s: (s._generar(), s.result())[1])

    v.cmb_memoria_seccion.setCurrentIndex(v.cmb_memoria_seccion.findData(2))
    v._ampliar_seccion_memoria()

    assert pedidos == [(2, '2. OBJETIVOS\nObjetivo corto.')]
    html = _memoria(pid)
    txt = v.txt_memoria.toPlainText()
    assert 'Objetivo corto' not in txt
    assert 'Objetivo ampliado uno.' in txt and 'Objetivo ampliado dos.' in txt
    # Lo demás sigue: la imagen, la cursiva, el centrado y el subrayado.
    assert f'base64,{img}' in html
    assert 'font-style:italic' in html and 'text-decoration: underline' in html
    assert 'align="center"' in html
    # Orden de las secciones intacto; la 3 sigue en su propio párrafo.
    bloques = txt.split('\n')
    i2 = bloques.index('2. OBJETIVOS')
    i3 = bloques.index('3. JUSTIFICACION')
    assert bloques.index('1. ANTECEDENTES') < i2 < i3
    assert bloques[i3 - 1] == 'Objetivo ampliado dos.'


def test_ampliar_la_ultima_seccion(monkeypatch):
    import core.ai_specs as ai
    import views.proyecto_view as pv
    pid, _ids = _proyecto()
    v = _vista(pid)
    img = _png_b64()
    v.txt_memoria.setHtml(
        f'<p><b>1. ANTECEDENTES</b></p><p>Con foto <img src="data:image/png;base64,{img}"/></p>'
        '<p><b>2. OBJETIVOS</b></p><p>Viejo.</p>')
    v._guardar_memoria()
    monkeypatch.setattr(ai, 'ampliar_seccion_memoria',
                        lambda *a, **k: ('2. OBJETIVOS\nNuevo y largo.', None))
    monkeypatch.setattr(pv._WorkerAmpliarSeccion, 'start', lambda s: s.run())
    monkeypatch.setattr(pv._DialogAmpliarSeccion, 'exec',
                        lambda s: (s._generar(), s.result())[1])
    v.cmb_memoria_seccion.setCurrentIndex(v.cmb_memoria_seccion.findData(2))
    v._ampliar_seccion_memoria()
    txt = v.txt_memoria.toPlainText()
    assert 'Viejo.' not in txt and txt.rstrip().endswith('Nuevo y largo.')
    assert f'base64,{img}' in _memoria(pid)
