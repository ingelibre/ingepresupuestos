# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Enter en «Agregar partida» agrega la partida en vez de cerrar la ventana.

Un usuario (29-11-2026): «si presiono enter, la ventana se cierra y no queda
agregada la partida». Enter pulsaba el primer botón «autoDefault» (× o una
pestaña). Usa una COPIA temporal del seed, en `offscreen`.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt                               # noqa: E402
from PySide6.QtTest import QTest                            # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog         # noqa: E402

import core.database as d                                   # noqa: E402

_app = QApplication.instance() or QApplication([])
PID = 397
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_enter_test.db')
os.close(_fd)


def _bd_fresca():
    shutil.copy(SEED, _tmpdb)
    d.DB_PATH = _tmpdb
    d.init_db()
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado='elaboracion' WHERE id=?", (PID,))
    conn.commit()
    conn.close()


def _n_partidas(desc):
    conn = d.get_db()
    n = conn.execute("SELECT COUNT(*) FROM partidas WHERE proyecto_id=? AND descripcion=?",
                     (PID, desc)).fetchone()[0]
    conn.close()
    return n


def _dialogo(tab):
    from views.agregar_partida_dialog import AgregarPartidaDialog
    from models.usuario import Usuario
    dlg = AgregarPartidaDialog(PID, Usuario(id=1, nombre='t', rol='admin'),
                               tab_inicial=tab)
    dlg.show()
    QApplication.processEvents()
    return dlg


def test_enter_en_manual_agrega_la_partida():
    _bd_fresca()
    dlg = _dialogo(1)
    dlg.inp_m_desc.setFocus()
    QTest.keyClicks(dlg.inp_m_desc, "PARTIDA CON ENTER")
    QTest.keyClick(dlg.inp_m_desc, Qt.Key_Return)
    QApplication.processEvents()
    assert _n_partidas("PARTIDA CON ENTER") == 1
    assert dlg.result() == QDialog.Accepted


def test_enter_sin_descripcion_no_cierra():
    _bd_fresca()
    dlg = _dialogo(1)
    dlg.inp_m_desc.setFocus()
    QTest.keyClick(dlg.inp_m_desc, Qt.Key_Return)
    QApplication.processEvents()
    assert dlg.isVisible(), "Enter con la descripción vacía cerró la ventana"
    assert dlg.lbl_m_error.text()
    dlg.reject()


def test_enter_en_biblioteca_sin_marcadas_no_cierra():
    _bd_fresca()
    dlg = _dialogo(0)
    dlg.inp_bib.setFocus()
    QTest.keyClick(dlg.inp_bib, Qt.Key_Return)
    QApplication.processEvents()
    assert dlg.isVisible()
    dlg.reject()


def test_ningun_boton_es_predeterminado():
    _bd_fresca()
    from PySide6.QtWidgets import QPushButton
    dlg = _dialogo(1)
    assert not any(b.autoDefault() or b.isDefault()
                   for b in dlg.findChildren(QPushButton))
    dlg.reject()
