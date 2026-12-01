# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Fila de botones que, si no cabe, esconde los últimos tras un «»».

La barra de menú del proyecto son QPushButton en una fila (no un QMenuBar),
así que no tenía el desborde que Qt da a las barras de menú: al 200 %
(≈960 px lógicos) «Fórmula Polinómica» salía cortado y lo de su derecha
quedaba inalcanzable. Aquí los que no caben se ocultan y el botón «»»
los ofrece en un menú — con sus submenús, si los tienen.
"""
from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QAbstractButton, QHBoxLayout, QMenu, QPushButton, QSizePolicy, QWidget,
)


class BarraConDesborde(QWidget):
    """Contenedor horizontal de botones (y separadores) con desborde «»».

    `agregar(w)` añade un botón o un separador. Los widgets se muestran de
    izquierda a derecha mientras quepan junto al «»»; del primero que no
    cabe en adelante se ocultan (los separadores, con su botón).
    """

    def __init__(self, boton_mas: QPushButton, parent=None):
        super().__init__(parent)
        self._items: list[QWidget] = []
        self._ocultos: list[QAbstractButton] = []
        self._hl = QHBoxLayout(self)
        self._hl.setContentsMargins(0, 0, 0, 0)
        self._hl.setSpacing(0)
        self._mas = boton_mas
        self._mas.clicked.connect(self._mostrar_menu)
        self._mas.setVisible(False)
        self._hl.addWidget(self._mas)
        self._hl.addStretch(1)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def agregar(self, w: QWidget) -> QWidget:
        self._hl.insertWidget(len(self._items), w)
        self._items.append(w)
        return w

    def botones_ocultos(self) -> list[QAbstractButton]:
        return list(self._ocultos)

    # El ancho preferido es el de todos los botones; el mínimo, el del «»»
    # solo. Fijos: ocultar botones no debe cambiar la petición al layout
    # padre (si no, cada resize pediría otro y se realimentaría).
    def sizeHint(self) -> QSize:
        return QSize(sum(w.sizeHint().width() for w in self._items),
                     super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        return QSize(self._mas.sizeHint().width(), super().minimumSizeHint().height())

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._repartir()

    def showEvent(self, ev):
        super().showEvent(ev)
        self._repartir()

    def _repartir(self):
        ancho = self.width()
        total = sum(w.sizeHint().width() for w in self._items)
        if total <= ancho:
            for w in self._items:
                w.setVisible(True)
            self._ocultos = []
            self._mas.setVisible(False)
            return
        disponible = ancho - self._mas.sizeHint().width()
        usado = 0
        cabe = True
        ocultos = []
        for w in self._items:
            usado += w.sizeHint().width()
            if cabe and usado > disponible:
                cabe = False
            w.setVisible(cabe)
            if not cabe and isinstance(w, QAbstractButton):
                ocultos.append(w)
        # Un separador no se queda colgando al final de la parte visible.
        visibles = [w for w in self._items if not w.isHidden()]
        while visibles and not isinstance(visibles[-1], QAbstractButton):
            visibles.pop().setVisible(False)
        self._ocultos = ocultos
        self._mas.setVisible(bool(ocultos))

    def _menu_desborde(self) -> QMenu:
        menu = QMenu(self)
        for b in self._ocultos:
            texto = b.text().replace(' ▾', '').strip()
            sub = b.menu() if isinstance(b, QPushButton) else None
            if sub is not None:
                sub.setTitle(texto)
                menu.addMenu(sub)
            else:
                menu.addAction(texto, b.click)
        return menu

    def _mostrar_menu(self):
        menu = self._menu_desborde()
        menu.exec(self._mas.mapToGlobal(self._mas.rect().bottomLeft()))
        menu.deleteLater()
