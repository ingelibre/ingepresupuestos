# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Detalles de diseño en pantalla que encontró la ronda visual (1-12-2026).

- Al 200 % (≈960 px lógicos) la barra de menú del proyecto cortaba
  «Fórmula Polinómica» y lo de su derecha no se alcanzaba.
- Diálogos de tamaño fijo más grandes que una pantalla lógica pequeña.
- Textos que se cortaban sin «…»: tarjetas del Centro de Reportes, pestaña
  del proyecto, filas de la biblioteca de ACU.
- Cabeceras de las columnas numéricas del árbol alineadas a la izquierda
  mientras los valores van a la derecha.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRect, Qt                                # noqa: E402
from PySide6.QtGui import QScreen                                   # noqa: E402
from PySide6.QtWidgets import QApplication, QMainWindow             # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                           # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _DB = tempfile.mkstemp(suffix='_pantalla_chica.db')
os.close(_fd)
shutil.copy(SEED, _DB)
d.DB_PATH = _DB
d.init_db()
_VIVAS = []
PID = 397


def _admin():
    from models.usuario import Usuario
    return Usuario(id=1, nombre="t", rol="admin")


def _pump(n=5):
    for _ in range(n):
        _app.processEvents()


@pytest.fixture
def idioma():
    from utils import i18n
    previo = i18n.idioma_actual()

    def poner(codigo):
        i18n.set_idioma(codigo)
    yield poner
    i18n.set_idioma(previo)


@pytest.fixture
def pantalla(monkeypatch):
    """Simula una pantalla lógica de ancho × alto disponibles (1920×1080
    al 200 % ≈ 960×1040−barra de tareas)."""
    def poner(ancho, alto):
        monkeypatch.setattr(QScreen, 'availableGeometry',
                            lambda self: QRect(0, 0, ancho, alto))
    return poner


def _vista(ancho=1366, alto=728):
    from views.proyecto_view import ProyectoView
    win = QMainWindow()
    v = ProyectoView(PID, _admin())
    win.setCentralWidget(v)
    win.resize(ancho, alto)
    win.show()
    _pump(10)
    _VIVAS.append(win)
    return v


# ── 1. Barra de menú con desborde ────────────────────────────────────────────

@pytest.mark.parametrize('codigo', ['es', 'en', 'pt_BR'])
def test_a_960_px_todo_el_menu_del_proyecto_es_alcanzable(idioma, codigo):
    idioma(codigo)
    v = _vista(960, 500)
    barra = v._barra_menu
    from PySide6.QtWidgets import QPushButton
    botones = [b for b in barra.findChildren(QPushButton) if b is not barra._mas]
    assert len(botones) >= 12
    ocultos = barra.botones_ocultos()
    if codigo != 'en':   # en inglés los rótulos son cortos y caben
        assert ocultos, "a 960 px algo tiene que ir al «»»"
    assert barra._mas.isVisible() == bool(ocultos)
    for b in botones:
        if b in ocultos:
            assert b.isHidden()
        else:
            # Visible ENTERO: ni cortado ni tapado por el «»».
            assert b.isVisible()
            assert b.width() >= b.sizeHint().width(), b.text()
            limite = (barra._mas.geometry().left() if ocultos
                      else barra.width())
            assert b.geometry().right() < limite, b.text()
    # El menú del «»» trae cada botón escondido, con su submenú si lo tiene.
    menu = barra._menu_desborde()
    textos = [a.text() for a in menu.actions()]
    assert len(textos) == len(ocultos)
    for b in ocultos:
        assert b.text().replace(' ▾', '').strip() in textos
        if b.menu() is not None:
            act = next(a for a in menu.actions() if a.menu() is b.menu())
            assert act is not None


def test_a_1366_px_el_menu_cabe_entero_sin_desborde(idioma):
    idioma('es')
    v = _vista(1366, 728)
    assert v._barra_menu.botones_ocultos() == []
    assert not v._barra_menu._mas.isVisible()
