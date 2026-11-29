# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Perfiles de atajos de teclado del árbol del presupuesto (issue #67).

Quien llega de PowerCost o de S10 trae las manos hechas a sus teclas. El
perfil se elige en Configuración ▸ Apariencia y F1 muestra el activo.

Lo que se sabe de cada programa:
- PowerCost: `Ins` agrega partida y `Ctrl+Ins` agrega título (lo contó un
  usuario que se pasó a IngePresupuestos). El resto —`Shift+Ins`
  subtítulo, `Alt+↑/↓` mover, `Tab/Shift+Tab` nivel, `F2` editar— es lo
  propuesto en la issue: SUPUESTO, sin manual a la vista.
- S10: no se encontró una lista pública de sus teclas. El perfil es un
  SUPUESTO razonable (`Ins` partida, `Ctrl+T` título, `Ctrl+Shift+T`
  subtítulo, `Ctrl+↑/↓` mover, `Ctrl+←/→` nivel) a confirmar con un
  usuario de S10.

`Ctrl+Ins` y `Shift+Ins` son también Copiar y Pegar del sistema (Windows y
Linux): en el árbol esas dos variantes se le quitan a Copiar/Pegar para
que no queden ambiguas; `Ctrl+C`/`Ctrl+V` siguen igual.
"""
from __future__ import annotations

CLAVE = 'perfil_atajos'
PREDETERMINADO = 'ingepresupuestos'

# Acciones del árbol → teclas (texto de QKeySequence, formato portable).
# `tab_nivel`: Tab / Shift+Tab bajan / suben de nivel cuando no se edita una
# celda (con una celda en edición, Tab sigue siendo de la celda).
PERFILES: dict[str, dict] = {
    'ingepresupuestos': {
        'nombre': 'IngePresupuestos',
        'partida':      ['Ins'],
        'titulo':       ['Ctrl+Ins'],
        'subtitulo':    ['Shift+Ins'],
        'editar':       ['F2'],
        'duplicar':     ['Ctrl+D'],
        'mover_arriba': ['Alt+Up'],
        'mover_abajo':  ['Alt+Down'],
        'bajar_nivel':  ['Alt+Right'],
        'subir_nivel':  ['Alt+Left'],
        'tab_nivel': True,
    },
    'powercost': {
        'nombre': 'PowerCost',
        'partida':      ['Ins'],
        'titulo':       ['Ctrl+Ins'],
        'subtitulo':    ['Shift+Ins'],
        'editar':       ['F2'],
        'duplicar':     ['Ctrl+D'],
        'mover_arriba': ['Alt+Up'],
        'mover_abajo':  ['Alt+Down'],
        'bajar_nivel':  [],
        'subir_nivel':  [],
        'tab_nivel': True,
    },
    's10': {
        'nombre': 'S10',
        'partida':      ['Ins'],
        'titulo':       ['Ctrl+T'],
        'subtitulo':    ['Ctrl+Shift+T'],
        'editar':       ['F2'],
        'duplicar':     ['Ctrl+D'],
        'mover_arriba': ['Ctrl+Up'],
        'mover_abajo':  ['Ctrl+Down'],
        'bajar_nivel':  ['Ctrl+Right'],
        'subir_nivel':  ['Ctrl+Left'],
        'tab_nivel': True,
    },
}

ACCIONES = ('partida', 'titulo', 'subtitulo', 'editar', 'duplicar',
            'mover_arriba', 'mover_abajo', 'bajar_nivel', 'subir_nivel')


def perfil_activo() -> str:
    from core.database import get_config
    p = get_config(CLAVE, PREDETERMINADO)
    return p if p in PERFILES else PREDETERMINADO


def set_perfil(clave: str) -> None:
    from core.database import set_config
    set_config(CLAVE, clave if clave in PERFILES else PREDETERMINADO)


def teclas(perfil: str | None = None) -> dict:
    return PERFILES.get(perfil or perfil_activo(), PERFILES[PREDETERMINADO])


def teclas_usadas(perfil: str | None = None) -> set[str]:
    """Todas las teclas que el perfil ocupa en el árbol, normalizadas."""
    from PySide6.QtGui import QKeySequence
    t = teclas(perfil)
    return {QKeySequence(k).toString(QKeySequence.PortableText)
            for a in ACCIONES for k in t[a]}
