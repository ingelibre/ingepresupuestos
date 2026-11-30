# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Que las pruebas de Qt tengan fuentes de verdad en cualquier sistema.

En Windows el `offscreen` no traía ninguna: los PDF salían sin texto y
algunas pruebas pasaban sin probar nada (ver `preparar_qpa` en conftest)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

from conftest import _FUENTES_APP, preparar_qpa  # noqa: E402


def test_windows_offscreen_usa_las_fuentes_de_la_app(tmp_path):
    """Las del repo, aunque haya `%WINDIR%\\Fonts`: Inter instalada solo para
    el usuario no está ahí, y la negrita sintética de reserva duplicaba el
    texto extraído de los PDF (ver `preparar_qpa`)."""
    (tmp_path / 'Fonts').mkdir()
    env = {'WINDIR': str(tmp_path)}
    preparar_qpa(env, 'win32')
    assert env == {'WINDIR': str(tmp_path), 'QT_QPA_PLATFORM': 'offscreen',
                   'QT_QPA_FONTDIR': str(_FUENTES_APP)}
    for f in ('Inter.ttf', 'Inter-Bold.ttf', 'RobotoCondensed-Regular.ttf',
              'RobotoCondensed-Bold.ttf'):
        assert (_FUENTES_APP / f).is_file(), f


def test_lo_que_viene_del_entorno_se_respeta(tmp_path):
    env = {'QT_QPA_FONTDIR': 'X', 'WINDIR': str(tmp_path)}
    preparar_qpa(env, 'win32')
    assert env['QT_QPA_FONTDIR'] == 'X'
    env = {'QT_QPA_PLATFORM': 'windows'}
    preparar_qpa(env, 'win32')
    assert 'QT_QPA_FONTDIR' not in env
    env = {}
    preparar_qpa(env, 'linux')
    assert env == {'QT_QPA_PLATFORM': 'offscreen'}


def test_hay_fuentes_y_el_pdf_lleva_texto(tmp_path):
    """La comprobación real, en el sistema donde se corre."""
    from PySide6.QtCore import QMarginsF
    from PySide6.QtGui import (QFontDatabase, QPageLayout, QPageSize,
                               QPdfWriter, QTextDocument)
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    # Los alias genéricos los da fontconfig aunque no haya ningún archivo.
    reales = set(QFontDatabase.families()) - {'Monospace', 'Sans Serif', 'Serif'}
    assert reales, "Qt no ve ninguna fuente"
    pdf = tmp_path / 'x.pdf'
    w = QPdfWriter(str(pdf))
    w.setPageLayout(QPageLayout(QPageSize(QPageSize.A4),
                                QPageLayout.Portrait, QMarginsF(10, 10, 10, 10)))
    doc = QTextDocument()
    doc.setPlainText("Presupuesto de obra")
    doc.print_(w)
    del w
    assert b'/Font' in pdf.read_bytes(), "el PDF salió sin texto"
