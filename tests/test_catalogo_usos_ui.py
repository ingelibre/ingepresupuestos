# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Issue #70: las ventanas de «¿Dónde se usa?», reemplazar y base limpia."""
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt                                       # noqa: E402
from PySide6.QtWidgets import (QApplication, QMainWindow, QMessageBox,  # noqa: E402
                               QStackedWidget, QTreeWidget, QTreeWidgetItem, QWidget)

import core.config as cfg                                           # noqa: E402
import core.database as d                                           # noqa: E402

_app = QApplication.instance() or QApplication([])
SEED = Path(__file__).resolve().parent.parent / 'presupuestos_seed.db'


@pytest.fixture(autouse=True)
def _bd(tmp_path, monkeypatch):
    ruta = tmp_path / 'u.db'
    shutil.copy(SEED, ruta)
    viejo = d.DB_PATH, cfg.DB_PATH
    d.DB_PATH = cfg.DB_PATH = str(ruta)
    import core.backup as bk
    monkeypatch.setattr(bk, 'DB_PATH', ruta)
    monkeypatch.setattr(bk, 'BACKUPS_DIR', tmp_path / 'backups')
    monkeypatch.setattr(QMessageBox, 'information', staticmethod(lambda *a, **k: None))
    d.init_db()
    yield
    d.DB_PATH, cfg.DB_PATH = viejo


def _proyecto():
    conn = d.get_db()
    pid = conn.execute("INSERT INTO proyectos (nombre, estado) VALUES ('P', 'elaboracion')"
                       ).lastrowid
    a = conn.execute("INSERT INTO recursos (codigo,descripcion,tipo,unidad,precio)"
                     " VALUES ('X1','ZZCEMENTO A','MAT','bls',10)").lastrowid
    b = conn.execute("INSERT INTO recursos (codigo,descripcion,tipo,unidad,precio)"
                     " VALUES ('X2','ZZCEMENTO B','MAT','bls',20)").lastrowid
    libre = conn.execute("INSERT INTO recursos (codigo,descripcion,tipo,unidad,precio)"
                         " VALUES ('X3','ZZLIBRE','MAT','bls',1)").lastrowid
    p1 = conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,unidad,nivel)"
                      " VALUES (?,'01','MURO','m2',1)", (pid,)).lastrowid
    conn.execute("INSERT INTO acu_items (partida_id,recurso_id,cantidad) VALUES (?,?,2)", (p1, a))
    conn.commit()
    conn.close()
    return pid, a, b, libre, p1


def _existe(rid):
    conn = d.get_db()
    r = conn.execute("SELECT 1 FROM recursos WHERE id=?", (rid,)).fetchone()
    conn.close()
    return r is not None


def test_menu_de_los_dos_catalogos_ofrece_donde_se_usa():
    from views.recursos_view import RecursosView
    from views.biblioteca_view import BibliotecaView
    assert hasattr(RecursosView, '_donde_se_usa_id') and hasattr(RecursosView, '_reemplazar_id')
    assert hasattr(BibliotecaView, '_donde_se_usa_id')
    import inspect
    import views._catalogo_base as base
    src = inspect.getsource(base.CatalogoTablaMixin._menu_contextual)
    assert '_donde_se_usa_id' in src and '_reemplazar_id' in src


def test_donde_se_usa_lista_y_navega(monkeypatch):
    from views import catalogo_usos_dialog as U
    pid, a, b, libre, p1 = _proyecto()
    dlg = U.donde_se_usa_recurso(None, a)
    assert dlg.tbl.rowCount() == 1 and dlg.tbl.item(0, 2).text() == '01'
    llamadas = []
    monkeypatch.setattr(U, 'ir_a_partida', lambda w, p, q, pie=False: llamadas.append((p, q)) or True)
    dlg.tbl.setCurrentCell(0, 0)
    assert dlg.btn_ir.isEnabled()
    dlg.tbl.cellDoubleClicked.emit(0, 0)
    assert llamadas == [(pid, p1)] and dlg.result() == 1


def test_ir_a_partida_espera_al_arbol_y_la_selecciona():
    from views.catalogo_usos_dialog import ir_a_partida

    class Vista(QWidget):
        def __init__(self):
            super().__init__()
            self.setProperty("vista_nombre", "proyecto_7")
            self.tree = QTreeWidget(self)
            raiz = QTreeWidgetItem(self.tree, ['01'])
            self.hoja = QTreeWidgetItem(raiz, ['01.01'])
            self._id_to_item = {}          # el árbol se arma después

    class MW(QMainWindow):
        def __init__(self):
            super().__init__()
            self.stack = QStackedWidget()
            self.setCentralWidget(self.stack)
            self.abiertos = []

        def _abrir_proyecto(self, pid):
            self.abiertos.append(pid)
            self.vista = Vista()
            self.stack.addWidget(self.vista)

    mw = MW()
    hijo = QWidget(mw)
    assert ir_a_partida(hijo, 7, 55)
    assert mw.abiertos == [7]
    for _ in range(3):
        QApplication.processEvents()
    mw.vista._id_to_item = {55: mw.vista.hoja}
    fin = time.time() + 3
    while mw.vista.tree.currentItem() is not mw.vista.hoja and time.time() < fin:
        QApplication.processEvents()
        time.sleep(0.02)
    assert mw.vista.tree.currentItem() is mw.vista.hoja


def test_reemplazar_insumo_desde_su_ventana():
    from views.catalogo_usos_dialog import ReemplazarRecursoDialog
    pid, a, b, libre, p1 = _proyecto()
    dlg = ReemplazarRecursoDialog(None, a)
    dlg.inp.setText('ZZCEMENTO B')
    dlg._buscar()
    assert dlg.nuevo_id() == b and dlg.lbl_aviso.isHidden()
    dlg._aplicar()
    assert dlg.resultado['borrado'] and not _existe(a)


def test_borrar_en_uso_ofrece_salidas_en_vez_de_negarse(monkeypatch):
    from views.recursos_view import RecursosView
    pid, a, b, libre, p1 = _proyecto()
    v = RecursosView()
    vistos = []

    def preguntar(usados, n_libres):
        vistos.append(([u['id'] for u in usados], n_libres))
        return 'libres'
    monkeypatch.setattr(v, '_preguntar_en_uso', preguntar)
    monkeypatch.setattr(QMessageBox, 'question', staticmethod(lambda *a, **k: QMessageBox.Yes))
    v._eliminar_ids([a, libre])
    assert vistos == [([a], 1)]
    assert _existe(a) and not _existe(libre)

    reemplazos = []
    monkeypatch.setattr(v, '_preguntar_en_uso', lambda u, n: 'reemplazar')
    monkeypatch.setattr(v, '_reemplazar_id', reemplazos.append)
    v._eliminar_ids([a])
    assert reemplazos == [a]


def test_gestor_de_unidades_quita_reemplaza_y_une(monkeypatch):
    from views.catalogo_usos_dialog import GestorUnidadesCatalogoDialog, ReemplazarUnidadDialog
    from core import unidades
    g = GestorUnidadesCatalogoDialog()
    fila = {g.tbl.item(r, 0).text(): r for r in range(g.tbl.rowCount())}
    assert {'gbl', 'hh', 'pie³'} <= set(fila)
    g.tbl.setCurrentCell(fila['pie³'], 0)                  # no se usa
    assert g.btn_quitar.isEnabled() and not g.btn_reemp.isEnabled()
    g._quitar()
    assert 'pie³' not in unidades.lista()
    fila = {g.tbl.item(r, 0).text(): r for r in range(g.tbl.rowCount())}
    g.tbl.setCurrentCell(fila['pie³'], 0)
    assert g.btn_quitar.text() == 'Volver a la lista'      # sigue en el gestor
    g.tbl.setCurrentCell(fila['gbl'], 0)
    assert g.btn_reemp.isEnabled() and not g.btn_quitar.isEnabled()

    r = ReemplazarUnidadDialog(None, 'hh')
    r.inp.setText('und')
    assert r.chk.isVisibleTo(r) and not r.btn_ok.isEnabled()    # pide confirmar
    r.chk.setChecked(True)
    assert r.btn_ok.isEnabled()
    r2 = ReemplazarUnidadDialog(None, 'gbl')
    r2.inp.setText('P.A.')
    assert not r2.chk.isVisibleTo(r2) and r2.btn_ok.isEnabled()
    r2._aplicar()
    assert r2.resultado['filas'] > 0


def test_base_limpia_resumen_y_aplicar(monkeypatch):
    from views.catalogo_usos_dialog import BaseLimpiaDialog
    dlg = BaseLimpiaDialog()
    n_cu = int(dlg._lbls['cu'].text())
    assert n_cu > 7000 and int(dlg._lbls['recursos'].text()) > 4000
    dlg.chk_cu.setChecked(False)
    assert dlg._lbls['cu'].text() == '0'
    assert int(dlg._lbls['recursos'].text()) < 1000        # los usan los CU que quedan
    dlg.chk_cu.setChecked(True)
    monkeypatch.setattr(dlg, '_confirmar', lambda: True)
    dlg._aplicar()
    assert dlg.resultado['cu'] == n_cu and dlg.resultado['respaldo'].exists()


def test_configuracion_tiene_catalogos_y_datos():
    from views.configuracion_view import ConfiguracionView
    v = ConfiguracionView()
    v.set_tab('datos')
    assert v._menu.currentItem().data(Qt.UserRole) == 'catalogos'
    assert hasattr(v, '_btn_base_limpia') and len(v._botones_catalogos) == 5


def test_gestor_de_unidades_no_corta_los_rotulos():
    """«Gastos generales» salía cortado con el ancho por defecto."""
    from views.catalogo_usos_dialog import GestorUnidadesCatalogoDialog
    g = GestorUnidadesCatalogoDialog()
    g.show()
    QApplication.processEvents()
    cab = g.tbl.horizontalHeader()
    for c in range(1, g.tbl.columnCount()):
        rotulo = g.tbl.horizontalHeaderItem(c).text()
        assert cab.sectionSize(c) >= cab.sectionSizeHint(c), rotulo
    g.close()


def test_el_resumen_dice_que_cuenta_y_cuadra_con_la_columna_usos():
    """Ronda Windows 29-11: ARENA FINA M3 decía «620 referencias en 2
    proyectos» y su columna «Usos» 75. Eran 75 líneas de ACU (en 75
    partidas de 2 proyectos) + 545 análisis de la biblioteca: medidas
    distintas con un texto que no lo decía."""
    from core import catalogo_usos as CU
    from views.catalogo_usos_dialog import donde_se_usa_recurso, resumen_usos
    conn = d.get_db()
    rid, = conn.execute("SELECT id FROM recursos WHERE codigo='0200352'").fetchone()
    usos_columna, = conn.execute(       # la misma consulta de recursos_view
        "SELECT COUNT(*) FROM acu_items ai WHERE ai.recurso_id=?", (rid,)).fetchone()
    filas = CU.usos_recurso(conn, rid)
    conn.close()
    partidas = [f for f in filas if f['donde'] == 'proyecto']
    bib = [f for f in filas if f['donde'] == 'biblioteca']
    assert sum(f['n'] for f in partidas) == usos_columna
    texto = resumen_usos(filas, lineas_de_acu=True)
    n_proy = len({f['proyecto_id'] for f in partidas})
    assert texto.startswith(
        f"{usos_columna} líneas de ACU en {len(partidas)} partidas de {n_proy} proyectos")
    assert f"{len(bib)} análisis de la biblioteca" in texto
    assert "referencias" not in texto
    from PySide6.QtWidgets import QLabel
    dlg = donde_se_usa_recurso(None, rid)
    assert texto in [w.text() for w in dlg.findChildren(QLabel)]
    dlg.deleteLater()


@pytest.mark.parametrize("filas, lineas, esperado", [
    ([], False, "No se usa en ningún sitio."),
    ([{'donde': 'proyecto', 'proyecto_id': 1, 'n': 3}], True,
     "3 líneas de ACU en 1 partida de 1 proyecto."),
    ([{'donde': 'proyecto', 'proyecto_id': 1, 'n': 1},
      {'donde': 'proyecto', 'proyecto_id': 2, 'n': 1},
      {'donde': 'pie', 'proyecto_id': 2, 'n': 1},
      {'donde': 'insumo', 'proyecto_id': None, 'n': 1}], False,
     "2 partidas de 2 proyectos · 1 gasto general · 1 insumo."),
    ([{'donde': 'biblioteca', 'proyecto_id': None, 'n': 2},
      {'donde': 'documento', 'proyecto_id': 4, 'n': 5}], True,
     "2 líneas en 1 análisis de la biblioteca · 5 líneas en documentos de obra."),
])
def test_resumen_por_clase(filas, lineas, esperado):
    from views.catalogo_usos_dialog import resumen_usos
    assert resumen_usos(filas, lineas) == esperado
