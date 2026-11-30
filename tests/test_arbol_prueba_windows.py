# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Fallos del árbol del presupuesto vistos en la prueba en Windows con
teclado y ratón de verdad (29 nov 2026, 3.2.6).

Corre con:  QT_QPA_PLATFORM=offscreen venv/bin/python3 -m pytest -q tests/test_arbol_prueba_windows.py

1. Soltar una partida SOBRE otra partida la anidaba como hija (KIT pasó a
   01.03.01 bajo MOVILIZACIÓN) y el título 01 dejaba de cuadrar con el total
   de arriba. Una partida no tiene hijos: solo los títulos.

Usa una COPIA temporal del seed y una ProyectoView real en `offscreen`.
"""
import os
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt, QPoint                       # noqa: E402
from PySide6.QtGui import QDragMoveEvent                    # noqa: E402
from PySide6.QtWidgets import QAbstractItemView, QApplication  # noqa: E402

import core.database as d                                   # noqa: E402

_app = QApplication.instance() or QApplication([])

PID = 397  # PLAZA PRINCIPAL DE YANQUE (01 → 01.01…01.07 partidas)
MOVILIZACION = 24272   # 01.03
KIT = 24276            # 01.07, 4 500.00
TITULO_01 = 24269

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_fd, _tmpdb = tempfile.mkstemp(suffix='_arbol_windows_test.db')
os.close(_fd)


def _bd_fresca():
    shutil.copy(SEED, _tmpdb)
    d.DB_PATH = _tmpdb
    d.init_db()
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado='elaboracion' WHERE id=?", (PID,))
    conn.commit()
    conn.close()


_bd_fresca()

from views.proyecto_view import ProyectoView, sacar_de_partida   # noqa: E402
from models.usuario import Usuario                         # noqa: E402


def _vista(mostrar=False) -> ProyectoView:
    _bd_fresca()
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    if mostrar:
        v.resize(1500, 1000)
        v.show()
        _app.processEvents()
    return v


def _item_de(pid_part: int) -> str:
    conn = d.get_db()
    row = conn.execute("SELECT item FROM partidas WHERE id=?", (pid_part,)).fetchone()
    conn.close()
    return row[0]


def _indicador_al_arrastrar(v, arrastrado, destino, dy) -> object:
    """Dónde mostraría Qt el indicador al arrastrar `arrastrado` a `dy` px
    del borde superior de la fila `destino`. Un QDragMoveEvent sintético no
    trae `source()`, y en InternalMove Qt lo rechaza: para medir la posición
    se pasa a DragDrop solo durante la prueba (el cálculo es el mismo)."""
    t = v.tree
    t.setDragDropMode(QAbstractItemView.DragDrop)
    try:
        mime = t.model().mimeData([t.indexFromItem(arrastrado)])
        r = t.visualItemRect(destino)
        ev = QDragMoveEvent(QPoint(r.center().x(), r.top() + dy), Qt.MoveAction,
                            mime, Qt.LeftButton, Qt.NoModifier)
        t.dragMoveEvent(ev)
        assert ev.isAccepted()
        return t.dropIndicatorPosition()
    finally:
        t.setDragDropMode(QAbstractItemView.InternalMove)


# ── 1. Una partida no tiene hijos ────────────────────────────────────────────

def test_soltar_sobre_una_partida_la_deja_encima_o_debajo_no_dentro():
    v = _vista(mostrar=True)
    kit, mov = v._id_to_item[KIT], v._id_to_item[MOVILIZACION]
    alto = v.tree.visualItemRect(mov).height()
    P = QAbstractItemView.DropIndicatorPosition
    assert _indicador_al_arrastrar(v, kit, mov, alto // 2 - 2) == P.AboveItem
    assert _indicador_al_arrastrar(v, kit, mov, alto // 2 + 2) == P.BelowItem
    assert not (mov.flags() & Qt.ItemIsDropEnabled)
    v.deleteLater()


def test_soltar_sobre_un_titulo_si_anida():
    v = _vista(mostrar=True)
    kit, tit = v._id_to_item[KIT], v._id_to_item[24277]   # 02 TRABAJOS PRELIMINARES
    alto = v.tree.visualItemRect(tit).height()
    P = QAbstractItemView.DropIndicatorPosition
    assert _indicador_al_arrastrar(v, kit, tit, alto // 2) == P.OnItem
    assert tit.flags() & Qt.ItemIsDropEnabled
    v.deleteLater()


def test_si_algo_queda_dentro_de_una_partida_sale_como_hermana_debajo():
    """Red del `dropEvent`: lo arrastrado que acabe dentro de una partida
    pasa a hermana justo debajo de ella y se renumera."""
    v = _vista()
    kit, mov = v._id_to_item[KIT], v._id_to_item[MOVILIZACION]
    padre = kit.parent()
    padre.takeChild(padre.indexOfChild(kit))
    mov.addChild(kit)                 # lo que hacía Qt al soltar «sobre»
    assert sacar_de_partida(kit)
    assert kit.parent() is v._id_to_item[TITULO_01]
    assert padre.indexOfChild(kit) == padre.indexOfChild(mov) + 1
    v.tree._renumerar()
    assert _item_de(KIT) == '01.04'
    assert _item_de(MOVILIZACION) == '01.03'
    v.deleteLater()


def test_bajar_de_nivel_bajo_una_partida_no_la_anida():
    v = _vista()
    kit = v._id_to_item[KIT]          # su hermano anterior, 01.06, es partida
    v.tree.setCurrentItem(kit)
    kit.setSelected(True)
    v._bajar_nivel()
    assert _item_de(KIT) == '01.07'
    v.deleteLater()


def test_una_partida_con_hijas_de_una_bd_antigua_suma_en_su_titulo():
    """BD de antes con KIT como 01.03.01 bajo la partida 01.03: el total de
    arriba y los reportes (por prefijo) cuentan a KIT, el título también."""
    _bd_fresca()
    conn = d.get_db()
    conn.execute("UPDATE partidas SET item='01.03.01', nivel=3 WHERE id=?", (KIT,))
    conn.commit()
    conn.close()
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    kit, mov = v._id_to_item[KIT], v._id_to_item[MOVILIZACION]
    assert kit.parent() is mov        # no se migra nada: se ve como está
    esperado = sum(d.parcial_wysiwyg(r['metrado'], r['precio_unitario'])
                   for r in _filas_01())
    assert abs(esperado - 38375.63) < 0.01
    from views.proyecto_view import _parcial_nodo
    titulo = v._id_to_item[TITULO_01]
    assert abs(_parcial_nodo(titulo) - esperado) < 0.01
    assert abs(v._calcular_totales_titulos(titulo) - esperado) < 0.01
    # Lo mismo que el subtotal por prefijo de `calcular_totales` (reportes).
    items, _tot = d.calcular_totales(PID)
    fila = next(x for x in items if x['partida']['id'] == TITULO_01)
    assert abs(float(fila['total']) - esperado) < 0.01, fila['total']
    v.deleteLater()


def _filas_01():
    conn = d.get_db()
    rows = conn.execute("SELECT metrado, precio_unitario FROM partidas"
                        " WHERE proyecto_id=? AND item LIKE '01.%' AND es_titulo=0",
                        (PID,)).fetchall()
    conn.close()
    return rows


# ── 2. Esquema ▸ Contraer hasta el nivel N ───────────────────────────────────

def _agregar_filas(filas):
    """(item, es_titulo, descripción) en el Principal del proyecto."""
    conn = d.get_db()
    for item, es_tt, desc in filas:
        conn.execute(
            "INSERT INTO partidas (proyecto_id,item,descripcion,unidad,metrado,"
            "precio_unitario,nivel,es_titulo,rendimiento) VALUES (?,?,?,?,1,10,?,?,1)",
            (PID, item, desc, '' if es_tt else 'm3', len(item.split('.')), es_tt))
    conn.commit()
    conn.close()


def _id_de(item: str) -> int:
    conn = d.get_db()
    row = conn.execute("SELECT id FROM partidas WHERE proyecto_id=? AND item=?"
                       " AND sub_presupuesto_id IS NULL", (PID, item)).fetchone()
    conn.close()
    assert row, item
    return row[0]


def _vista_con_acarreo(mas_hondo=False) -> ProyectoView:
    """El caso de Marco: «01 OBRAS PROVISIONALES» con partidas 01.01…01.07
    y un subtítulo 01.08 ACARREO con sus partidas."""
    _bd_fresca()
    filas = [('01.08', 1, 'ACARREO'), ('01.08.01', 0, 'ACARREO DE MATERIAL')]
    if mas_hondo:
        filas += [('01.08.02', 1, 'ACARREO INTERNO'),
                  ('01.08.02.01', 1, 'CON CARRETILLA'),
                  ('01.08.02.01.01', 0, 'ARENA')]
    _agregar_filas(filas)
    v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    return v


def _visible(v, item) -> bool:
    """A la vista: ni oculta ni dentro de un título cerrado."""
    nodo = v._id_to_item[_id_de(item)]
    if nodo.isHidden():
        return False
    p = nodo.parent()
    while p is not None:
        if p.isHidden() or not p.isExpanded():
            return False
        p = p.parent()
    return True


def _textos_menu(v, monkeypatch, disparar=None, pos=None, acciones=None):
    """Textos del menú del árbol («Sub ▸ acción»); `disparar` lo elige."""
    from PySide6.QtWidgets import QMenu
    import views.proyecto_view as pv
    textos = []

    def _junta(m, pref=''):
        for a in m.actions():
            if a.menu():
                _junta(a.menu(), pref + a.text() + ' ▸ ')
            elif a.text():
                textos.append(pref + a.text())
                if pref + a.text() == disparar:
                    a.trigger()
                if acciones is not None:
                    acciones.append((a.text(), a.shortcut().isEmpty()))

    class _Menu(QMenu):
        def exec(self, *a):
            _junta(self)

    monkeypatch.setattr(pv, 'QMenu', _Menu)
    v._menu_partida(pos if pos is not None else v.tree.viewport().rect().center())
    return textos


def test_contraer_hasta_el_nivel_2_muestra_las_partidas_de_nivel_2():
    v = _vista_con_acarreo()
    v.mostrar_hasta_nivel(2, solo_titulos=False)
    for it in ('01', '01.01', '01.03', '01.07', '01.08', '02', '02.01'):
        assert _visible(v, it), it
    assert not v._id_to_item[_id_de('01.08')].isExpanded()   # nivel 2 cerrado
    assert not _visible(v, '01.08.01') and not _visible(v, '02.01.01')
    # Sobrevive a una recarga (editar, recalcular).
    v.recargar_partidas()
    assert _visible(v, '01.03') and not _visible(v, '01.08.01')
    v.mostrar_hasta_nivel(1, solo_titulos=False)
    assert _visible(v, '01') and not _visible(v, '01.01')
    v.mostrar_hasta_nivel(None)
    assert _visible(v, '01.08.01')
    v.deleteLater()


def test_el_boton_de_niveles_sigue_mostrando_solo_titulos():
    """El «≡» no cambia: el #6 pidió que un nivel muestre solo títulos."""
    v = _vista_con_acarreo()
    v.mostrar_hasta_nivel(2)
    assert _visible(v, '01.08') and not _visible(v, '01.03')
    v.deleteLater()


def test_el_esquema_ofrece_todos_los_niveles_de_titulo(monkeypatch):
    v = _vista_con_acarreo(mas_hondo=True)      # títulos hasta el nivel 4
    textos = _textos_menu(v, monkeypatch, 'Esquema ▸ Contraer hasta el nivel 2')
    for n in (1, 2, 3, 4):
        assert f'Esquema ▸ Contraer hasta el nivel {n}' in textos, textos
    assert 'Esquema ▸ Contraer hasta el nivel 5' not in textos
    # La acción del menú es la de PowerCost (todas las filas ≤ N).
    assert _visible(v, '01.03') and _visible(v, '01.08')
    assert not _visible(v, '01.08.01')
    v.deleteLater()


def test_el_esquema_ofrece_al_menos_dos_niveles(monkeypatch):
    v = _vista()                    # el seed: 02 → 02.01, dos niveles
    textos = _textos_menu(v, monkeypatch)
    assert 'Esquema ▸ Contraer hasta el nivel 2' in textos, textos
    v.deleteLater()


# ── 3. Shift+Ins abre «Agregar subtítulo» ────────────────────────────────────

def _titulo_del_dialogo(v, monkeypatch, accion) -> str:
    from views.agregar_titulo_dialog import AgregarTituloDialog
    vistos = []
    monkeypatch.setattr(AgregarTituloDialog, 'exec',
                        lambda self: vistos.append(self.windowTitle()) or 0)
    accion()
    assert len(vistos) == 1, vistos
    return vistos[0]


def test_shift_ins_con_un_titulo_abre_agregar_subtitulo(monkeypatch):
    v = _vista()
    tit = v._id_to_item[TITULO_01]
    v.tree.setCurrentItem(tit)
    tit.setSelected(True)
    assert _titulo_del_dialogo(v, monkeypatch, v._nuevo_titulo) == \
        'Agregar subtítulo (nivel 2)'
    v.deleteLater()


def test_agregar_titulo_en_la_raiz_sigue_diciendo_titulo(monkeypatch):
    v = _vista()
    v.tree.clearSelection()
    assert _titulo_del_dialogo(v, monkeypatch, v._nuevo_titulo) == 'Agregar título'
    # Ctrl+Ins (título hermano) con el capítulo 01 elegido: nivel 1.
    tit = v._id_to_item[TITULO_01]
    v.tree.setCurrentItem(tit)
    tit.setSelected(True)
    assert _titulo_del_dialogo(v, monkeypatch, v._nuevo_titulo_mismo_nivel) == \
        'Agregar título'
    v.deleteLater()


@pytest.mark.parametrize('fila, slot, titulo', [
    ('Agregar título', '_nuevo_titulo_mismo_nivel', 'Agregar título'),
    ('Agregar subtítulo', '_nuevo_titulo', 'Agregar subtítulo (nivel 2)'),
])
def test_el_menu_del_arbol_separa_titulo_y_subtitulo(monkeypatch, fila, slot,
                                                     titulo):
    """Prueba en Windows (29-11): «Agregar título» del menú abría «Agregar
    subtítulo (nivel 2)» y rotulaba Shift+Ins; no había fila para Ctrl+Ins.
    Cada fila dispara el MISMO slot que su tecla (`_aplicar_perfil_atajos`)."""
    from core import atajos
    v = _vista()
    tit = v._id_to_item[TITULO_01]
    v.tree.setCurrentItem(tit)
    tit.setSelected(True)
    tecla = 'titulo' if slot == '_nuevo_titulo_mismo_nivel' else 'subtitulo'
    rotulo = f'{fila}\t{_nat(atajos.teclas()[tecla][0])}'
    from views.agregar_titulo_dialog import AgregarTituloDialog
    vistos = []
    monkeypatch.setattr(AgregarTituloDialog, 'exec',
                        lambda self: vistos.append(self.windowTitle()) or 0)
    textos = _textos_menu(v, monkeypatch, disparar=rotulo)
    assert rotulo in textos, textos
    assert vistos == [titulo], vistos
    # Y es lo mismo que hace la tecla.
    vistos.clear()
    getattr(v, slot)()
    assert vistos == [titulo], vistos
    v.deleteLater()


def test_el_subtitulo_de_nivel_3_lo_dice():
    from views.agregar_titulo_dialog import AgregarTituloDialog
    _bd_fresca()
    dlg = AgregarTituloDialog(PID, Usuario(id=1, nombre="t", rol="admin"),
                              contexto_item='02.01', contexto_es_titulo=True)
    assert dlg.windowTitle() == 'Agregar subtítulo (nivel 3)'
    dlg.deleteLater()


# ── 4. Alt+Fin deja la partida como hermana, después del subtítulo ──────────

def test_alt_fin_deja_la_partida_como_hermana_del_subtitulo():
    """Ya estaba bien: `_mover_item(1, extremo=True)` la mueve dentro de su
    mismo padre; queda al final de «01», detrás del subtítulo y de sus
    partidas, al MISMO nivel que el subtítulo (no dentro de él)."""
    v = _vista_con_acarreo()
    acarreo, hija = _id_de('01.08'), _id_de('01.08.01')
    v.tree.setCurrentItem(v._id_to_item[KIT])
    v._mover_al_fondo()
    conn = d.get_db()
    fila = conn.execute("SELECT item, nivel FROM partidas WHERE id=?", (KIT,)).fetchone()
    conn.close()
    assert (fila[0], fila[1]) == ('01.08', 2)
    assert _item_de(acarreo) == '01.07' and _item_de(hija) == '01.07.01'
    nodo = v._id_to_item[KIT]
    assert nodo.parent() is v._id_to_item[TITULO_01]
    assert nodo.parent().indexOfChild(nodo) == nodo.parent().childCount() - 1
    assert v._id_to_item[acarreo].childCount() == 1
    v.deleteLater()


# ── 5. El menú del árbol rotula las teclas del perfil activo ────────────────

def _nat(k):
    from PySide6.QtGui import QKeySequence
    return QKeySequence(k).toString(QKeySequence.NativeText)


@pytest.mark.parametrize('perfil, teclas', [
    ('powercost',        {'Agregar partida': 'Ins', 'Agregar título': 'Ctrl+Ins',
                          'Agregar subtítulo': 'Shift+Ins',
                          'Editar': 'Ctrl+E', 'Duplicar': 'Ctrl+D'}),
    ('ingepresupuestos', {'Agregar partida': 'Ins', 'Agregar título': 'Ctrl+Ins',
                          'Agregar subtítulo': 'Shift+Ins',
                          'Editar': 'F2', 'Duplicar': 'Ctrl+D'}),
    ('s10',              {'Agregar partida': 'Ins', 'Agregar título': 'Ctrl+T',
                          'Agregar subtítulo': 'Ctrl+Shift+T',
                          'Editar': 'F2', 'Duplicar': 'Ctrl+D'}),
])
def test_el_menu_del_arbol_muestra_las_teclas_del_perfil(monkeypatch, perfil, teclas):
    from core import atajos
    _bd_fresca()
    atajos.set_perfil(perfil)
    try:
        v = ProyectoView(PID, Usuario(id=1, nombre="t", rol="admin"))
        v._completar_panel_tabs()
        v._cargar_datos_inicial()
        v.resize(1500, 1000)
        v.show()
        _app.processEvents()
        kit = v._id_to_item[KIT]
        v.tree.setCurrentItem(kit)
        kit.setSelected(True)
        acciones = []
        textos = _textos_menu(v, monkeypatch, pos=v.tree.visualItemRect(kit).center(),
                              acciones=acciones)
        for accion, tecla in teclas.items():
            assert f'{accion}\t{_nat(tecla)}' in textos, (accion, textos)
        assert 'Eliminar\tSupr' in textos, textos
        # Solo texto: ninguna acción del menú registra un atajo propio (con
        # dos dueños la tecla se vuelve ambigua y no dispara, como F1).
        assert all(vacio for _t, vacio in acciones), acciones
        v.deleteLater()
    finally:
        atajos.set_perfil(atajos.PREDETERMINADO)
