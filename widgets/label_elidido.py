# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Rótulo que termina en «…» cuando no cabe, en una o en varias líneas.

Un QLabel a secas exige su texto entero de ancho mínimo (y empuja o se
sale de su caja) o, con `setWordWrap`, corta la última línea a media
palabra cuando el alto es fijo. Este se adapta al ancho que le den: parte
el texto en `lineas` renglones como mucho y elide el último.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QTextLayout
from PySide6.QtWidgets import QLabel, QSizePolicy


class LabelElidido(QLabel):
    """`lineas` renglones como mucho; el último termina en «…» si sobra
    texto. Con `tooltip=True` el texto completo va al tooltip cuando se
    recorta (si no, lo pone quien lo usa: p. ej. la tarjeta que lo
    contiene)."""

    def __init__(self, texto: str = '', lineas: int = 1, tooltip: bool = True,
                 parent=None):
        super().__init__(parent)
        self._completo = ''
        self._cortado = False
        self._clave = None     # (texto, ancho, fuente) del último recorte
        self._lineas = max(1, lineas)
        self._con_tooltip = tooltip
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setText(texto)

    def setText(self, texto: str):
        self._completo = texto or ''
        self._aplicar()

    def text(self) -> str:
        return self._completo

    def texto_visible(self) -> str:
        return super().text()

    def recortado(self) -> bool:
        return self._cortado

    def _alto(self) -> int:
        """Alto de `lineas` renglones, haya el texto que haya: las filas de
        tarjetas quedan parejas aunque una descripción sea corta."""
        fm = self.fontMetrics()
        m = self.contentsMargins()
        return (fm.lineSpacing() * (self._lineas - 1) + fm.height()
                + m.top() + m.bottom() + 2 * self.margin())

    # Con varios renglones se comporta como un QLabel con setWordWrap ante
    # el layout (alto por ancho): así una tarjeta que es QPushButton —que
    # no toma su alto del layout— lo recibe igual que antes.
    def hasHeightForWidth(self) -> bool:
        return self._lineas > 1

    def heightForWidth(self, ancho: int) -> int:
        return self._alto() if self._lineas > 1 else -1

    def sizeHint(self) -> QSize:
        if self._lineas == 1:
            # El texto ENTERO: con política Preferred crece hasta aquí y se
            # achica con «…». Más barato que el sizeHint de QLabel.
            m = self.contentsMargins()
            ancho = (self.fontMetrics().horizontalAdvance(self._completo) + 4
                     + m.left() + m.right() + 2 * self.margin())
            return QSize(ancho, self._alto())
        return QSize(super().sizeHint().width(), self._alto())

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self._alto())

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._aplicar()

    # Sin changeEvent: cada StyleChange de un ancestro pasaba por Python
    # (~2000 al armar el Centro de Reportes). Un cambio de fuente se nota
    # al pintar: la clave de `_aplicar` incluye la fuente.
    def paintEvent(self, ev):
        self._aplicar()
        super().paintEvent(ev)

    def _aplicar(self):
        ancho = max(0, self.contentsRect().width() - 2)
        texto = self._completo
        # Al armar una vista, cada cambio de estilo de un ancestro llega
        # como StyleChange: sin esto el Centro de Reportes recortaba sus
        # 32 rótulos unas 2000 veces (+50 ms al abrir, 3.2.10).
        clave = (texto, ancho, self.font().key(), self._lineas)
        if clave == self._clave:
            return
        self._clave = clave
        fm = self.fontMetrics()
        if self._lineas == 1:
            visible = fm.elidedText(texto, Qt.ElideRight, ancho)
            self._cortado = visible != texto
        else:
            capa = QTextLayout(texto, self.font())
            capa.beginLayout()
            tramos = []
            while True:
                linea = capa.createLine()
                if not linea.isValid():
                    break
                linea.setLineWidth(ancho)
                tramos.append((linea.textStart(), linea.textLength()))
            capa.endLayout()
            self._cortado = len(tramos) > self._lineas
            if len(tramos) <= self._lineas:
                visible = '\n'.join(texto[s:s + n].rstrip() for s, n in tramos)
            else:
                partes = [texto[s:s + n].rstrip() for s, n in tramos[:self._lineas - 1]]
                resto = texto[tramos[self._lineas - 1][0]:]
                partes.append(fm.elidedText(resto, Qt.ElideRight, ancho))
                visible = '\n'.join(partes)
        if visible != super().text():
            super().setText(visible)
        if self._con_tooltip:
            tip = self._completo if self.recortado() else ''
            if tip != self.toolTip():
                self.setToolTip(tip)
