# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Un proyecto «En revisión» (o más allá) no se edita por puertas traseras.

Los botones y el doble clic ya preguntan `_require_editable`, pero el menú
contextual y el teclado del ACU (Eliminar, Supr, Pegar, Ctrl+V) escribían
directo en la base: el presupuesto cambiaba con el candado puesto.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QMessageBox       # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                     # noqa: E402
from models.usuario import Usuario                            # noqa: E402

PID = 397
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')


@pytest.fixture(autouse=True)
def bd(tmp_path, monkeypatch):
    db = tmp_path / 'p.db'
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', str(db))
    d.init_db()
    avisos = []
    monkeypatch.setattr(QMessageBox, 'information',
                        staticmethod(lambda *a, **k: avisos.append(a[1:3])))
    # La confirmación de «Eliminar recurso» diría que sí.
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: 0)
    monkeypatch.setattr(QMessageBox, 'clickedButton',
                        lambda self: self.buttons()[0])
    yield avisos


def sql(q, *p):
    conn = d.get_db()
    r = [dict(x) for x in conn.execute(q, p).fetchall()]
    conn.commit()
    conn.close()
    return r


def _acu_del_proyecto():
    return sql("SELECT a.id, a.partida_id, a.recurso_id, a.cantidad FROM acu_items a"
               " JOIN partidas p ON p.id=a.partida_id WHERE p.proyecto_id=?"
               " ORDER BY a.id", PID)


def _vista_con_acu(estado):
    sql("UPDATE proyectos SET estado=? WHERE id=?", estado, PID)
    from views.proyecto_view import ProyectoView
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    part = sql("SELECT partida_id FROM acu_items a JOIN partidas p ON p.id=a.partida_id"
               " WHERE p.proyecto_id=? GROUP BY partida_id HAVING COUNT(*)>3"
               " LIMIT 1", PID)[0]['partida_id']
    v._partida_actual_id = part
    v.cargar_acu(part)
    fila = next(i for i, x in enumerate(v._acu_row_ids) if x != -1)
    return v, part, fila


@pytest.mark.parametrize('estado', ['revision', 'ejecutado'])
def test_eliminar_insumo_del_acu_respeta_el_candado(bd, estado):
    v, _part, fila = _vista_con_acu(estado)
    antes = _acu_del_proyecto()
    v._eliminar_acu_item(v._acu_row_ids[fila])
    assert _acu_del_proyecto() == antes
    assert bd, "debe avisar por qué no se puede"


@pytest.mark.parametrize('estado', ['revision', 'aprobado'])
def test_pegar_en_el_acu_respeta_el_candado(bd, estado):
    v, part, fila = _vista_con_acu(estado)
    v.tbl_acu.selectRow(fila)
    v._copiar_acu_seleccionados()
    assert v._acu_clipboard
    otra = sql("SELECT id FROM partidas WHERE proyecto_id=? AND es_titulo=0"
               " AND id!=? LIMIT 1", PID, part)[0]['id']
    v._partida_actual_id = otra
    v.cargar_acu(otra)
    antes = _acu_del_proyecto()
    v._pegar_acu()
    assert _acu_del_proyecto() == antes


def test_en_elaboracion_eliminar_sigue_funcionando(bd):
    v, _part, fila = _vista_con_acu('elaboracion')
    n = len(_acu_del_proyecto())
    v._eliminar_acu_item(v._acu_row_ids[fila])
    assert len(_acu_del_proyecto()) == n - 1


def test_control_de_obra_relee_el_estado_al_cambiar_de_pestana():
    """El estado cambiado desde Inicio (badge de la tarjeta) con Control de
    Obra abierto: los paneles seguían editables en «En revisión»."""
    from views.control_obra_view import ControlObraView
    sql("UPDATE proyectos SET estado='ejecutado' WHERE id=?", PID)
    proy = sql("SELECT * FROM proyectos WHERE id=?", PID)[0]
    cv = ControlObraView(PID, proy, lambda: None)
    cv.cargar()
    cv.mostrar_tab(cv._idx_valo)
    assert cv._valo_panel.btn_nueva.isEnabled()
    sql("UPDATE proyectos SET estado='revision' WHERE id=?", PID)
    cv.mostrar_tab(cv._idx_cuaderno)
    cv.mostrar_tab(cv._idx_valo)
    assert not cv._valo_panel.btn_nueva.isEnabled()
    assert not cv._ro_banner.isHidden()


def test_cuaderno_vacio_no_crea_dias_fuera_de_ejecucion(monkeypatch):
    """El aviso «Sin días registrados — haz clic aquí» abría el diálogo y
    creaba partes con el proyecto «En revisión» (el botón «+ Días» sí estaba
    deshabilitado)."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QDialog
    import views.control_obra_view as COV
    sql("UPDATE proyectos SET estado='revision' WHERE id=?", PID)
    proy = sql("SELECT * FROM proyectos WHERE id=?", PID)[0]
    cv = COV.ControlObraView(PID, proy, lambda: None)
    cv.cargar()
    cv.mostrar_tab(cv._idx_cuaderno)
    cp = cv._cuaderno_panel
    assert not cp.btn_nuevo.isEnabled()
    monkeypatch.setattr(COV._FechaDialog, 'exec', lambda self: QDialog.Accepted)
    ev = QMouseEvent(QEvent.MouseButtonRelease, QPointF(5, 5), QPointF(5, 5),
                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(cp._lbl_dias_vacio, ev)
    assert not sql("SELECT id FROM parte_diario WHERE proyecto_id=?", PID)
