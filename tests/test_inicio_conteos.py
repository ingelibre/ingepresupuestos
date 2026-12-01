# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Inicio: los conteos de la barra de portafolios siguen a los proyectos.

Crear, copiar, borrar o importar un proyecto solo llamaba a
`cargar_proyectos`; la barra («Todos · N», «Sin clasificar · N») se quedaba
con el número de antes hasta tocar un portafolio.

Usa una copia temporal del seed, nunca la BD activa.
"""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QPushButton       # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                     # noqa: E402
from models.usuario import Usuario                            # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')


@pytest.fixture(autouse=True)
def bd(tmp_path, monkeypatch):
    db = tmp_path / 'p.db'
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', str(db))
    d.init_db()
    yield db


def sql(q, *p):
    conn = d.get_db()
    r = [dict(x) for x in conn.execute(q, p).fetchall()]
    conn.commit()
    conn.close()
    return r


def _tags(dv) -> list[str]:
    hl = dv._portafolios_hl
    return [' '.join(hl.itemAt(i).widget().text().split())
            for i in range(hl.count())
            if isinstance(hl.itemAt(i).widget(), QPushButton)]


def _vista():
    from views.dashboard_view import DashboardView
    return DashboardView(Usuario(id=1, nombre="t", rol="admin"))


def test_todos_cuenta_el_proyecto_recien_creado():
    dv = _vista()
    n = sql("SELECT COUNT(*) n FROM proyectos")[0]['n']
    assert f"Todos · {n}" in _tags(dv)
    sql("INSERT INTO proyectos (nombre, estado) VALUES ('nuevo','elaboracion')")
    dv.cargar_proyectos()
    assert f"Todos · {n + 1}" in _tags(dv)
    assert "Sin clasificar · 1" in _tags(dv)


def test_todos_descuenta_el_proyecto_borrado():
    dv = _vista()
    n = sql("SELECT COUNT(*) n FROM proyectos")[0]['n']
    pid = sql("SELECT id FROM proyectos ORDER BY id LIMIT 1")[0]['id']
    sql("DELETE FROM proyectos WHERE id=?", pid)
    dv.cargar_proyectos()
    assert f"Todos · {n - 1}" in _tags(dv)


def test_buscar_no_reconstruye_la_barra():
    dv = _vista()
    antes = dv._portafolios_hl.itemAt(0).widget()
    dv.inp_buscar.setText("plaza")
    assert dv._portafolios_hl.itemAt(0).widget() is antes


def test_eliminar_desde_el_menu_borra_en_cascada_y_pregunta_una_vez(monkeypatch):
    """Clic derecho → Eliminar en una tarjeta: borraba con un sqlite3.connect
    sin `foreign_keys`, así que las partidas, el ACU, las valorizaciones…
    quedaban huérfanas, y después el dashboard volvía a preguntar."""
    import views.dashboard_view as DV
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QMenu
    monkeypatch.setattr(DV, 'DB_PATH', d.DB_PATH)
    preguntas = []
    monkeypatch.setattr(DV, '_confirmar',
                        lambda *a, **k: preguntas.append(a[2]) or True)

    class _Menu(QMenu):
        def exec(self, *a, **k):
            return next((x for x in self.actions()
                         if x.text().strip() == 'Eliminar'), None)
    import PySide6.QtWidgets as QW
    monkeypatch.setattr(QW, 'QMenu', _Menu)
    pid = 397
    assert sql("SELECT id FROM partidas WHERE proyecto_id=?", pid)
    dv = _vista()
    card = next(c for c in dv._cards_cache if c.pid == pid)
    DV._mostrar_menu_proyecto(pid, QPoint(0, 0), card, dv.usuario,
                              card_signals=card)
    assert len(preguntas) == 1
    assert not sql("SELECT id FROM proyectos WHERE id=?", pid)
    assert not sql("SELECT id FROM partidas WHERE proyecto_id=?", pid)
    assert not sql("SELECT id FROM pie_rubros WHERE proyecto_id=?", pid)


def test_borrar_desde_inicio_cierra_su_pestana(monkeypatch):
    """La pestaña del proyecto borrado quedaba abierta sobre un proyecto que
    ya no existía (lo que se editara ahí fallaba por clave foránea)."""
    import views.dashboard_view as DV
    from views.main_window import MainWindow
    monkeypatch.setattr(DV, '_confirmar', lambda *a, **k: True)
    mw = MainWindow(usuario=Usuario(id=1, nombre="t", rol="admin"))
    mw._abrir_proyecto(397)
    mw._ir_a_dashboard()
    dash = next(mw.stack.widget(i) for i in range(mw.stack.count())
                if mw.stack.widget(i).property("vista_nombre") == "dashboard")
    dash._eliminar_proyecto(397)
    assert not mw._proyectos_abiertos
    assert not any(mw.stack.widget(i).property("vista_nombre") == "proyecto_397"
                   for i in range(mw.stack.count()))
    assert mw.stack.currentWidget() is dash
    mw.hide()


def test_un_invitado_no_cambia_el_estado_desde_inicio(monkeypatch):
    """El badge de la tarjeta y «Cambiar estado» del clic derecho dejaban a un
    invitado (solo lectura) cambiar el estado; en el proyecto, el pill no."""
    import views.dashboard_view as DV
    import PySide6.QtWidgets as QW
    from PySide6.QtCore import QPoint
    monkeypatch.setattr(DV, 'DB_PATH', d.DB_PATH)
    habilitadas = []

    class _Menu(QW.QMenu):
        def exec(self, *a, **k):
            for x in self.actions():
                if 'revisión' in x.text() or 'elaboración' in x.text():
                    habilitadas.append(x.isEnabled())
                    return x
            for x in self.actions():
                if x.menu():
                    for y in x.menu().actions():
                        if 'revisión' in y.text():
                            habilitadas.append(y.isEnabled())
            return None
    monkeypatch.setattr(QW, 'QMenu', _Menu)
    sql("UPDATE proyectos SET estado='ejecutado' WHERE id=397")
    from views.dashboard_view import DashboardView
    dv = DashboardView(Usuario(id=1, nombre="t", rol="invitado"))
    card = next(c for c in dv._cards_cache if c.pid == 397)
    card._cambiar_estado()
    DV._mostrar_menu_proyecto(397, QPoint(0, 0), card, card.usuario,
                              card_signals=card)
    assert sql("SELECT estado FROM proyectos WHERE id=397")[0]['estado'] == 'ejecutado'
    assert not any(habilitadas)
