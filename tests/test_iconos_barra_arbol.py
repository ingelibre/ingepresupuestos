# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Issue #47: «en la vista del presupuesto, el símbolo de un botón no se ve».

Corre con:  QT_QPA_PLATFORM=offscreen venv/bin/python3 -m pytest tests/test_iconos_barra_arbol.py

Recalcular, Niveles e Ir a la selección eran los glifos «⟳», «≡» y «◎», que
Inter —la fuente de la app— no trae: cada sistema los dibujaba con la fuente
de reserva que encontrara, o con ninguna. Ahora son SVG empaquetados en
blanco. Estos tests vigilan que ningún botón de la barra del árbol vuelva a
depender de un glifo ajeno a Inter y que los iconos se vean sobre el fondo.
Usa una COPIA temporal del seed.
"""
import os
import shutil
import sys
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
AQUI = os.path.dirname(__file__)
RAIZ = os.path.join(AQUI, '..')
sys.path.insert(0, RAIZ)

from PySide6.QtGui import QColor, QFont, QFontMetrics, QRawFont   # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QApplication       # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                          # noqa: E402

_fd, _tmpdb = tempfile.mkstemp(suffix='_iconos_barra_test.db')
os.close(_fd)
shutil.copy(os.path.join(RAIZ, 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

from models.usuario import Usuario                                 # noqa: E402
from utils.theme import SLATE_500                                  # noqa: E402
from views.proyecto_view import ProyectoView, _DonutChart          # noqa: E402

_VIVAS = []


def _vista() -> ProyectoView:
    pid = d.get_db().execute("SELECT id FROM proyectos ORDER BY id").fetchone()['id']
    v = ProyectoView(pid, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _VIVAS.append(v)
    return v


def _inter() -> list:
    return [QRawFont(open(os.path.join(RAIZ, 'resources', 'fonts', f), 'rb').read(), 12)
            for f in ('Inter.ttf', 'Inter-Bold.ttf')]


def _luminancia(c: QColor) -> float:
    def lin(x):
        x /= 255
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(c.red()) + 0.7152 * lin(c.green()) + 0.0722 * lin(c.blue())


def _contraste(a: QColor, b: QColor) -> float:
    la, lb = sorted((_luminancia(a), _luminancia(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_los_botones_de_la_barra_del_arbol_no_dependen_de_glifos_ajenos():
    v = _vista()
    barra = v._btn_niveles.parentWidget()
    inter = _inter()
    botones = barra.findChildren(QAbstractButton)
    assert len(botones) >= 9
    for b in botones:
        for ch in b.text():
            if ch.isspace():
                continue
            assert all(r.glyphIndexesForString(ch) != [0] for r in inter), (
                f"«{ch}» de {b.toolTip() or b.text()!r} no está en Inter")


def test_los_iconos_se_ven_sobre_el_fondo_de_la_barra():
    v = _vista()
    fondo = QColor(SLATE_500)
    for b in (v._btn_recalcular, v._btn_niveles, v._btn_ir_seleccion):
        assert b.text() == ''
        assert not b.icon().isNull(), b.toolTip()
        img = b.icon().pixmap(16, 16).toImage()
        visibles = 0
        for x in range(img.width()):
            for y in range(img.height()):
                c = img.pixelColor(x, y)
                if c.alpha() > 200 and _contraste(c, fondo) >= 4.5:
                    visibles += 1
        # Un trazo de 16 px deja decenas de píxeles; un icono vacío, cero.
        assert visibles >= 12, (b.toolTip(), visibles)


def test_en_el_ancho_minimo_del_donut_cada_monto_va_en_una_linea():
    """El mínimo salía solo de la fila Total: en ese ancho las cuatro
    entradas partían el monto aunque la letra ya estuviera en 6.5 pt."""
    datos = [("Mano de Obra", 1_119_876.15, "#F39C12"),
             ("Materiales", 2_107_483.16, "#27AE60"),
             ("Equipo", 4_334.51, "#607D8B"), ("Sub-contratos", 2_508.37, "#7A36B1")]
    ch = _DonutChart(datos, moneda="S/")
    W = ch.minimumSizeHint().width()
    f = ch._fuente_leyenda(W)
    filas = ch._filas_leyenda(W, QFontMetrics(f), f.pointSizeF())
    assert not any(dos for *_r, dos in filas), [x[0] for x in filas if x[3]]
    # Con espacio de sobra sigue en el cuerpo normal, en tres columnas.
    assert ch._fuente_leyenda(600).pointSizeF() == 8
    # Y el mínimo no crece sin motivo: sigue siendo una tarjeta angosta.
    assert W < 260


# ── Glifos de botones fuera de la barra (3.2.8) ─────────────────────────────
# Emojis: los dibuja la fuente de color del sistema, no Inter; quedan fuera
# de esta vigilancia (son otra discusión). «▾» sigue en los menús del topbar
# a la espera de que Marco decida su reemplazo (⌄ U+2304 sí está en Inter).
_EMOJI_BMP = set('✨⏳⤴\ufe0f')
_TOLERADOS = {'▾'}


def _glifo_ajeno(ch: str, inter) -> bool:
    if ch.isspace() or ord(ch) >= 0x1F000 or ch in _EMOJI_BMP or ch in _TOLERADOS:
        return False
    return any(r.glyphIndexesForString(ch) == [0] for r in inter)


def test_ningun_boton_de_las_vistas_usa_un_glifo_ajeno_a_inter():
    """Lectura estática de views/ y widgets/: el texto literal de cada
    QPushButton/QToolButton solo lleva caracteres que Inter dibuja."""
    import ast
    import glob
    inter = _inter()
    malos = []
    for f in sorted(glob.glob(os.path.join(RAIZ, 'views', '*.py'))
                    + glob.glob(os.path.join(RAIZ, 'widgets', '*.py'))):
        arbol = ast.parse(open(f, encoding='utf-8').read())
        for n in ast.walk(arbol):
            if not (isinstance(n, ast.Call) and n.args):
                continue
            fn = n.func
            nombre = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, 'id', '')
            if nombre not in ('QPushButton', 'QToolButton'):
                continue
            for c in ast.walk(n.args[0]):
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    feos = {ch for ch in c.value if _glifo_ajeno(ch, inter)}
                    if feos:
                        malos.append(f"{os.path.basename(f)}:{n.lineno} {''.join(feos)}")
    assert not malos, malos


def test_los_botones_del_proyecto_dibujan_con_inter():
    """En vivo: todos los botones de la vista de proyecto (pie, Especificaciones,
    Memoria, panel de IA, deshacer/rehacer, globo de Tuxia)."""
    v = _vista()
    v.cargar_pie()
    inter = _inter()
    malos = {b.text() for b in v.findChildren(QAbstractButton)
             if any(_glifo_ajeno(ch, inter) for ch in b.text())}
    assert not malos, malos
    # Deshacer / Rehacer: ↺ ↻ (Inter), no ↶ ↷.
    textos = {b.text() for b in v.findChildren(QAbstractButton)}
    assert {'↺', '↻'} <= textos, textos
    # La línea del pie se borra con «×».
    assert '×' in textos


def test_alineacion_de_especificaciones_y_memoria_con_iconos():
    from views.proyecto_view import _ALINEACIONES_TEXTO
    v = _vista()
    tips = {tr_ for _i, tr_, _a in _ALINEACIONES_TEXTO}
    botones = [b for b in v.findChildren(QAbstractButton) if b.toolTip() in tips]
    # Cuatro en Especificaciones y cuatro en Memoria descriptiva.
    assert len(botones) == 8, [b.toolTip() for b in botones]
    for b in botones:
        assert b.text() == '' and not b.icon().isNull(), b.toolTip()
        img = b.icon().pixmap(16, 16).toImage()
        tinta = sum(1 for x in range(img.width()) for y in range(img.height())
                    if img.pixelColor(x, y).alpha() > 100)
        assert tinta >= 20, (b.toolTip(), tinta)


def teardown_module(_m):
    try:
        os.remove(_tmpdb)
    except OSError:
        pass
