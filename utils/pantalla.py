# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Tamaño de ventanas acotado a la pantalla disponible.

Un `resize(1060, 620)` a secas deja el diálogo más grande que la pantalla
en una laptop al 200 % (≈960×520 lógicos): los botones de abajo quedan
fuera y solo se cierra con Escape. Varios diálogos ya lo acotaban cada uno
a su manera (Formato de reporte, Actualizar precios, Complementos); este
es el mismo cálculo para los demás.
"""
from __future__ import annotations

from PySide6.QtWidgets import QApplication, QWidget

# Margen para la barra de título y el borde de la ventana.
MARGEN_ANCHO = 40
MARGEN_ALTO = 80


def tope_pantalla(w: QWidget) -> tuple[int, int] | None:
    """(ancho, alto) máximos para una ventana `w` en su pantalla."""
    pantalla = w.screen() or QApplication.primaryScreen()
    if pantalla is None:
        return None
    geo = pantalla.availableGeometry()
    return (max(320, geo.width() - MARGEN_ANCHO),
            max(240, geo.height() - MARGEN_ALTO))


def acotar_minimo(w: QWidget) -> None:
    """Baja el tamaño mínimo de `w` si no cabe en la pantalla (para las
    ventanas que fijan un mínimo y dejan el tamaño inicial a Qt)."""
    tope = tope_pantalla(w)
    if tope is None:
        return
    mn = w.minimumSize()
    if mn.width() > tope[0] or mn.height() > tope[1]:
        w.setMinimumSize(min(mn.width(), tope[0]), min(mn.height(), tope[1]))


def acotar_a_pantalla(w: QWidget, ancho: int, alto: int) -> None:
    """`w.resize(ancho, alto)` sin pasar de la pantalla disponible. Si el
    mínimo de la ventana tampoco cabe, lo baja también."""
    tope = tope_pantalla(w)
    if tope is not None:
        ancho, alto = min(ancho, tope[0]), min(alto, tope[1])
        acotar_minimo(w)
    w.resize(ancho, alto)
