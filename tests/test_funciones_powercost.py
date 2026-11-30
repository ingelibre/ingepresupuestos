# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Funciones de PowerCost 4.00 que faltaban (3.2.6, leídas de sus menús).

- Esquema del árbol: contraer hasta el nivel N, expandir todo, expandir
  solo el título seleccionado. Solo la vista.
- Ordenar la vista por parcial, alfabético o metrado; «Orden original».
- Filtro de insumos por tipo con Ctrl+1…Ctrl+4.
- Multiplicar el metrado por un factor.
- Purgar sub-partidas que nadie usa.
- Separadores en el presupuesto.

Copia temporal del seed, ProyectoView real en offscreen.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest                                               # noqa: E402,F401
from PySide6.QtCore import Qt                               # noqa: E402
from PySide6.QtTest import QTest                            # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox     # noqa: E402

import core.database as d                                   # noqa: E402

_app = QApplication.instance() or QApplication([])

PID = 397  # PLAZA PRINCIPAL DE YANQUE (seed público)
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_powercost_test.db')
os.close(_fd)


def _bd_fresca(estado='elaboracion'):
    shutil.copy(SEED, _tmpdb)
    d.DB_PATH = _tmpdb
    d.init_db()
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado=? WHERE id=?", (estado, PID))
    conn.commit()
    conn.close()


_bd_fresca()

from views.proyecto_view import ProyectoView                # noqa: E402
from models.usuario import Usuario                          # noqa: E402

_VIVAS = []


def _vista(estado='elaboracion') -> ProyectoView:
    _bd_fresca(estado)
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _VIVAS.append(v)
    return v


def _filas(sql, *args):
    conn = d.get_db()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _items() -> dict:
    return {r[0]: r[1] for r in _filas(
        "SELECT id, item FROM partidas WHERE proyecto_id=?", PID)}


def _id_de(item: str) -> int:
    rows = _filas("SELECT id FROM partidas WHERE proyecto_id=? AND item=?"
                  " AND sub_presupuesto_id IS NULL", PID, item)
    assert rows, item
    return rows[0][0]


def _seleccionar(v, part_id):
    nodo = v._id_to_item[part_id]
    v.tree.clearSelection()
    v.tree.setCurrentItem(nodo)
    nodo.setSelected(True)


def _textos_menu(v, monkeypatch, pos=None):
    """Textos del menú del árbol, con submenús como «Sub ▸ acción»."""
    from PySide6.QtWidgets import QMenu
    import views.proyecto_view as pv
    textos = []

    def _junta(m, pref=''):
        for a in m.actions():
            if a.menu():
                _junta(a.menu(), pref + a.text() + ' ▸ ')
            elif a.text():
                textos.append(pref + a.text())

    class _Menu(QMenu):
        def exec(self, *a):
            _junta(self)

    monkeypatch.setattr(pv, 'QMenu', _Menu)
    v._menu_partida(pos if pos is not None else v.tree.viewport().rect().center())
    return textos


def teardown_module(_m):
    for v in _VIVAS:
        v.hide()
        v.deleteLater()
    QApplication.processEvents()


# ── 1. Esquema del árbol ─────────────────────────────────────────────────────

def test_expandir_solo_el_titulo_seleccionado(monkeypatch):
    v = _vista()
    antes = _items()
    n = v._id_to_item
    _seleccionar(v, _id_de('03.02.01'))          # una partida: vale su título
    v.expandir_solo_seleccion()
    assert n[_id_de('03.02')].isExpanded()
    assert n[_id_de('03')].isExpanded()          # el camino hasta él
    assert not n[_id_de('03.01')].isExpanded()   # el hermano, cerrado
    assert not n[_id_de('01')].isExpanded() and not n[_id_de('05')].isExpanded()
    assert not n[_id_de('03.02.01')].isHidden()
    # Sobrevive a una recarga (editar, recalcular) y no toca la numeración.
    v.recargar_partidas()
    n = v._id_to_item
    assert n[_id_de('03.02')].isExpanded() and not n[_id_de('01')].isExpanded()
    assert _items() == antes
    # «Expandir todo» lo deshace.
    v.mostrar_hasta_nivel(None)
    assert all(it.isExpanded() for it in v._id_to_item.values()
               if it.data(0, Qt.UserRole + 1) and it.childCount())


def test_el_menu_del_arbol_tiene_el_esquema(monkeypatch):
    v = _vista()
    _seleccionar(v, _id_de('02'))
    textos = _textos_menu(v, monkeypatch)
    for t in ('Esquema ▸ Contraer hasta el nivel 1',
              'Esquema ▸ Contraer hasta el nivel 2',
              'Esquema ▸ Expandir todo',
              'Esquema ▸ Expandir solo el título seleccionado'):
        assert t in textos, textos
    antes = _items()
    v.mostrar_hasta_nivel(1)
    assert not v._id_to_item[_id_de('02')].isExpanded()
    assert _items() == antes


# ── 3. Ordenar la vista ──────────────────────────────────────────────────────

def _hijos(v, item):
    nodo = v._id_to_item[_id_de(item)]
    return [nodo.child(i).text(0) for i in range(nodo.childCount())]


def test_ordenar_la_vista_no_toca_lo_guardado():
    v = _vista()
    antes = _items()
    orig_01 = _hijos(v, '01')
    v.ordenar_vista('parcial')
    nodo = v._id_to_item[_id_de('01')]
    parciales = [float(nodo.child(i).data(5, Qt.UserRole) or 0)
                 for i in range(nodo.childCount())]
    assert parciales == sorted(parciales, reverse=True)
    assert _hijos(v, '01') != orig_01            # el seed no viene así
    assert _items() == antes                     # ni un código cambió
    # Los títulos raíz, por su total.
    raiz = v.tree.invisibleRootItem()
    from views.proyecto_view import _parcial_nodo
    tot = [_parcial_nodo(raiz.child(i)) for i in range(raiz.childCount())]
    assert tot == sorted(tot, reverse=True)
    assert v._btn_orden_vista.isVisibleTo(v)

    v.ordenar_vista('alfabetico')
    descs = [nodo.child(i).text(1) for i in range(nodo.childCount())]
    assert descs[0].startswith('CARTEL') and descs[-1].startswith('SEGURIDAD'), descs

    v.ordenar_vista('metrado')
    v.recargar_partidas()                        # sobrevive a una recarga
    nodo = v._id_to_item[_id_de('09.03')]
    met = [nodo.child(i).data(3, Qt.UserRole + 1) for i in range(nodo.childCount())]
    assert met == sorted(met, reverse=True), met

    v.ordenar_vista(None)
    assert _hijos(v, '01') == orig_01
    assert not v._btn_orden_vista.isVisibleTo(v)
    assert _items() == antes


def test_mover_con_la_vista_ordenada_vuelve_al_orden_original():
    v = _vista()
    v.ordenar_vista('alfabetico')
    id_0103 = _id_de('01.03')
    _seleccionar(v, id_0103)
    v._mover_arriba()
    assert v.tree.orden_vista is None
    it = _items()
    assert it[id_0103] == '01.02'                # respecto al orden guardado
    assert sorted(i for i in it.values() if i.startswith('01.')) == \
        [f'01.{k:02d}' for k in range(1, 8)]


def test_renumerar_nunca_guarda_el_orden_de_la_vista():
    v = _vista()
    antes = _items()
    v.ordenar_vista('parcial')
    v.tree._renumerar()                          # la red de seguridad
    assert _items() == antes
    assert v.tree.orden_vista is None


def test_el_menu_ofrece_ordenar_la_vista(monkeypatch):
    v = _vista()
    textos = _textos_menu(v, monkeypatch)
    for t in ('Orden original', 'Por parcial (mayor primero)', 'Alfabético',
              'Por metrado (mayor primero)'):
        assert 'Ordenar vista ▸ ' + t in textos, textos


# ── 5. Insumos: Ctrl+1…Ctrl+5 filtran por grupo ──────────────────────────────

def _tipos_en_tabla(v):
    return {v.tbl_ins.item(r, 0).text() for r in range(v.tbl_ins.rowCount())}


def test_ctrl_numero_filtra_los_insumos_por_grupo():
    from PySide6.QtGui import QKeySequence, QShortcut
    v = _vista()
    for otra in _VIVAS:
        if otra is not v:
            otra.hide()
    # Bajo _MIN_WIDTH_BOTH_PANELS la vista oculta el panel ACU/Insumos y el
    # QShortcut de Ctrl+1 (contexto WidgetWithChildren) ya no se dispara. Con
    # las fuentes del repo en offscreen la vista quedaba en 1049 px (umbral
    # 1050) en Windows — diagnóstico de la minipc, 29-11-2026.
    v.resize(v._MIN_WIDTH_BOTH_PANELS + 300, 900)
    v.show()
    QApplication.processEvents()     # el panel de pestañas entra diferido
    QTest.qWait(300)                 # deja correr _on_resize_settled (200 ms)
    assert v.hsplit.widget(1).isVisible()
    v.tabs.setCurrentIndex(1)
    v.cargar_insumos(None)
    total = v.tbl_ins.rowCount()
    assert {'MO', 'MAT', 'EQ'} <= _tipos_en_tabla(v)
    sub_antes = {t: lv.text() for t, lv in v._ins_tipo_labels.items()}
    v.tbl_ins.setFocus()
    QApplication.processEvents()
    for tecla, tipo in ((Qt.Key_1, 'MO'), (Qt.Key_2, 'MAT'), (Qt.Key_3, 'EQ')):
        QTest.keyClick(v.tbl_ins, tecla, Qt.ControlModifier)
        assert v._ins_tipo_filtro == tipo
        assert 0 < v.tbl_ins.rowCount() < total
        assert _tipos_en_tabla(v) == {tipo}
        # Los subtotales del pie no cambian con el filtro.
        assert {t: lv.text() for t, lv in v._ins_tipo_labels.items()} == sub_antes
    assert 'EQUIPOS' in v.lbl_ins_titulo.text()
    QTest.keyClick(v.tbl_ins, Qt.Key_4, Qt.ControlModifier)
    assert v._ins_tipo_filtro is None and v.tbl_ins.rowCount() == total
    # Ninguna de las teclas está dos veces en la ventana.
    todas = [k.toString(QKeySequence.PortableText)
             for sc in v.findChildren(QShortcut) for k in sc.keys()]
    for k in ('Ctrl+1', 'Ctrl+2', 'Ctrl+3', 'Ctrl+4', 'Ctrl+5'):
        assert todas.count(k) == 1, (k, todas)


# ── 2. Multiplicar el metrado por un factor ──────────────────────────────────

def _metrados(*items):
    return {i: _filas("SELECT metrado FROM partidas WHERE proyecto_id=? AND item=?"
                      " AND sub_presupuesto_id IS NULL", PID, i)[0][0] for i in items}


def _factor(monkeypatch, valor, ok=True):
    from PySide6.QtWidgets import QInputDialog
    pedidos = []

    def _get(*a, **k):
        pedidos.append(a[2] if len(a) > 2 else '')
        return valor, ok
    monkeypatch.setattr(QInputDialog, 'getDouble', staticmethod(_get))
    return pedidos


def _planilla(item):
    return [tuple(r) for r in _filas(
        "SELECT id, descripcion, n_estructuras, largo, parcial FROM metrados_detalle"
        " WHERE partida_id=? ORDER BY orden", _id_de(item))]


def test_multiplicar_el_metrado_de_un_titulo_y_deshacerlo(monkeypatch):
    v = _vista()
    QApplication.processEvents()                 # arranca el historial
    items = ('03.01.01', '03.02.01', '03.04.01')
    # 03.01.01 sin planilla (se multiplica el número); las otras con planilla.
    id_sin = _id_de('03.01.01')
    conn = d.get_db()
    conn.execute("DELETE FROM metrados_detalle WHERE partida_id=?", (id_sin,))
    conn.commit()
    conn.close()
    v._historial.al_dia()
    antes = _metrados(*items, '01.01')
    plan_antes = _planilla('03.02.01')
    _, tot0 = d.calcular_totales(PID)
    _factor(monkeypatch, 1.10)
    _seleccionar(v, _id_de('03'))                # el título trae sus partidas
    v._multiplicar_metrado()
    ahora = _metrados(*items, '01.01')
    dm = d.get_decimales_metrado()
    for i in items:
        assert abs(ahora[i] - antes[i] * 1.10) <= 10 ** -dm, (i, antes[i], ahora[i])
    assert ahora['01.01'] == antes['01.01']             # fuera de la selección
    # La planilla conserva sus filas (y sus ids) y gana la de ajuste.
    plan = _planilla('03.02.01')
    assert plan[:-1] == plan_antes
    assert plan[-1][1] == 'Factor ×1.1' and abs(plan[-1][2] - 0.1) < 1e-9
    assert abs(sum(f[4] for f in plan) - ahora['03.02.01']) <= 10 ** -dm
    _, tot1 = d.calcular_totales(PID)
    assert tot1['cd'] > tot0['cd']
    nodo = v._id_to_item[id_sin]                 # el árbol ya lo muestra
    assert float(nodo.data(3, Qt.UserRole + 1)) == ahora['03.01.01']
    # Un solo Ctrl+Z lo deshace entero, planillas incluidas.
    QApplication.processEvents()
    v._historial.al_dia()
    assert v._historial.nombre() == 'metrado'
    v._historial.deshacer()
    assert _metrados(*items, '01.01') == antes
    assert _planilla('03.02.01') == plan_antes


def test_multiplicar_no_toca_un_presupuesto_aprobado(monkeypatch):
    v = _vista('aprobado')
    avisos = []
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: avisos.append(self.text()))
    monkeypatch.setattr(QMessageBox, 'information',
                        lambda *a, **k: avisos.append(a[2] if len(a) > 2 else ''))
    monkeypatch.setattr(QMessageBox, 'warning',
                        lambda *a, **k: avisos.append(a[2] if len(a) > 2 else ''))
    pedidos = _factor(monkeypatch, 2.0)
    antes = _metrados('03.01.01')
    _seleccionar(v, _id_de('03'))
    v._multiplicar_metrado()
    assert pedidos == [] and avisos
    assert _metrados('03.01.01') == antes


def test_multiplicar_metrados_salta_titulos_subpartidas_y_acero():
    from core.partidas_ops import multiplicar_metrados
    _bd_fresca()
    conn = d.get_db()
    id_t, id_p, id_ac = _id_de('03'), _id_de('03.01.01'), _id_de('10.03.03')
    sub = conn.execute("SELECT id FROM partidas WHERE es_subanalisis=1 LIMIT 1").fetchone()
    ids = [id_t, id_p, id_p, id_ac] + ([sub[0]] if sub else [])
    m_ac = conn.execute("SELECT metrado FROM partidas WHERE id=?", (id_ac,)).fetchone()[0]
    res = multiplicar_metrados(conn, ids, 2)
    assert res == {'cambiadas': [id_p], 'por_planilla': [id_p], 'omitidas': [id_ac]}
    assert conn.execute("SELECT metrado FROM partidas WHERE id=?",
                        (id_ac,)).fetchone()[0] == m_ac
    assert multiplicar_metrados(conn, [id_p], 0)['cambiadas'] == []
    assert multiplicar_metrados(conn, [id_p], 1)['cambiadas'] == []
    conn.rollback()
    conn.close()


def test_el_menu_ofrece_multiplicar(monkeypatch):
    v = _vista()
    _seleccionar(v, _id_de('03'))
    rect = v.tree.visualItemRect(v._id_to_item[_id_de('03')])
    assert 'Multiplicar metrado por un factor…' in _textos_menu(v, monkeypatch, rect.center())


# ── 4. Purgar sub-partidas que nadie usa ─────────────────────────────────────

def _subs():
    return {r[1]: r[0] for r in _filas(
        "SELECT id, descripcion FROM partidas WHERE proyecto_id=? AND es_subanalisis=1",
        PID)}


def test_purgar_borra_solo_las_sub_partidas_sin_uso(monkeypatch):
    from core import subpartidas as SP
    v = _vista()
    QApplication.processEvents()                 # arranca el historial
    conn = d.get_db()
    usada = SP.crear(conn, PID, 'MORTERO 1:4', 'm3')
    suelta = SP.crear(conn, PID, 'CONCRETO SOBRANTE', 'm3')
    otra = SP.crear(conn, PID, 'CUADRILLA SOBRANTE', 'hh')
    SP.enlazar(conn, _id_de('04.01.01'), usada, 0.5)
    conn.commit()
    conn.close()
    v._historial.al_dia()                        # crearlas es otro paso
    preguntas = []

    def _q(parent, titulo, texto, *a, **k):
        preguntas.append(texto)
        return QMessageBox.No
    monkeypatch.setattr(QMessageBox, 'question', _q)
    v._purgar_subpartidas()                      # «No»: no se borra nada
    assert 'CONCRETO SOBRANTE' in preguntas[0] and 'CUADRILLA SOBRANTE' in preguntas[0]
    assert 'MORTERO' not in preguntas[0]
    assert set(_subs()) == {'MORTERO 1:4', 'CONCRETO SOBRANTE', 'CUADRILLA SOBRANTE'}

    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.Yes)
    v._purgar_subpartidas()
    assert _subs() == {'MORTERO 1:4': usada}
    assert _filas("SELECT COUNT(*) FROM acu_items WHERE sub_partida_id=?", usada)[0][0] == 1
    # Ya no queda nada que purgar: lo dice y no pregunta.
    avisos = []
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: avisos.append(a[2]))
    v._purgar_subpartidas()
    assert avisos and 'No hay sub-partidas sin usar' in avisos[0]
    # Ctrl+Z las devuelve, con sus mismos ids.
    QApplication.processEvents()
    v._historial.al_dia()
    v._historial.deshacer()
    assert _subs() == {'MORTERO 1:4': usada, 'CONCRETO SOBRANTE': suelta,
                       'CUADRILLA SOBRANTE': otra}


def test_purgar_vuelve_a_mirar_el_uso_y_respeta_otros_proyectos():
    from core import subpartidas as SP
    _bd_fresca()
    conn = d.get_db()
    a = SP.crear(conn, PID, 'A', 'm3')
    b = SP.crear(conn, PID, 'B', 'm3')
    ajena = SP.crear(conn, 396, 'AJENA', 'm3')
    assert {f['id'] for f in SP.no_usadas(conn, PID)} == {a, b}
    SP.enlazar(conn, _id_de('04.01.01'), a)       # entró en uso después de listar
    assert SP.purgar(conn, PID, [a, b, ajena]) == [b]
    vivas = {r[0] for r in conn.execute(
        "SELECT id FROM partidas WHERE es_subanalisis=1")}
    assert {a, ajena} <= vivas and b not in vivas
    conn.rollback()
    conn.close()


def test_purgar_no_toca_un_presupuesto_aprobado(monkeypatch):
    from core import subpartidas as SP
    v = _vista('aprobado')
    conn = d.get_db()
    SP.crear(conn, PID, 'SUELTA', 'm3')
    conn.commit()
    conn.close()
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: None)
    avisos = []
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: avisos.append(a[2]))
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.Yes)
    v._purgar_subpartidas()
    assert 'SUELTA' in _subs() and 'Aprobado' in avisos[0]


# ── 6. Separadores en el presupuesto ─────────────────────────────────────────

def test_la_migracion_del_separador_es_idempotente():
    _bd_fresca()
    d.init_db()                                  # segunda vez: no falla
    cols = [r[1] for r in _filas("PRAGMA table_info(partidas)")]
    assert cols.count('separador') == 1
    assert {r[0] for r in _filas(
        "SELECT DISTINCT COALESCE(separador, '') FROM partidas")} == {''}


def test_separador_en_pantalla_y_en_el_pdf_sin_tocar_numeros(monkeypatch):
    import core.pdf_reports as pr
    v = _vista()
    antes = _items()
    _, tot0 = d.calcular_totales(PID)
    _seleccionar(v, _id_de('01.07'))
    rect = v.tree.visualItemRect(v._id_to_item[_id_de('01.07')])
    textos = _textos_menu(v, monkeypatch, rect.center())
    for t in ('Sin separador', 'Línea simple', 'Línea gruesa', 'Línea doble'):
        assert 'Separador debajo ▸ ' + t in textos, textos
    v.poner_separador('doble')
    assert _filas("SELECT separador FROM partidas WHERE id=?",
                  _id_de('01.07'))[0][0] == 'doble'
    v.recargar_partidas()                        # se relee de la base
    assert v._id_to_item[_id_de('01.07')].data(0, Qt.UserRole + 2) == 'doble'
    assert _items() == antes
    assert d.calcular_totales(PID)[1] == tot0
    # Se pinta: la fila con separador lleva tinta en su borde de abajo.
    from PySide6.QtGui import QImage
    v.resize(1200, 800)
    v.show()
    QApplication.processEvents()
    v.mostrar_hasta_nivel(None)
    v.tree.scrollToItem(v._id_to_item[_id_de('01.07')])
    QApplication.processEvents()
    r = v.tree.visualItemRect(v._id_to_item[_id_de('01.07')])
    img = v.tree.viewport().grab().toImage()
    abajo = img.pixelColor(r.left() + 200, r.bottom()).lightness()
    medio = img.pixelColor(r.left() + 200, r.bottom() - 2).lightness()
    assert abajo < 120 and medio > 200, (abajo, medio)
    # PDF: la línea va justo tras la fila de la partida.
    _, body, _ = pr._build_html_for('presupuesto', PID, None)
    assert body.count('cellpadding="0" border="0">') == 1
    tras = body[body.index('KIT DE IMPLEMENTOS'):]
    assert tras.index('cellpadding="0" border="0">') < tras.index('TRABAJOS')
    for tipo, marca in (('simple', '<hr/>'), ('gruesa', 'font-size:0.5pt')):
        v.poner_separador(tipo)
        _, body, _ = pr._build_html_for('presupuesto', PID, None)
        tras = body[body.index('KIT DE IMPLEMENTOS'):]
        assert body.count(marca) == 1 and tras.index(marca) < tras.index('TRABAJOS')
    v.poner_separador('')
    _, body2, _ = pr._build_html_for('presupuesto', PID, None)
    assert '<hr/>' not in body2 and 'cellpadding="0" border="0">' not in body2
