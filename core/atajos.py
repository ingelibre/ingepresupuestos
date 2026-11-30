# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Perfiles de atajos de teclado del árbol del presupuesto (issue #67).

Quien llega de PowerCost o de S10 trae las manos hechas a sus teclas. El
perfil se elige en Configuración ▸ Apariencia y F1 muestra el activo.

Lo que se sabe de cada programa:
- PowerCost 4.00: CONFIRMADO leyendo su ejecutable (botones de barra y
  textos de menú, 29-11-2026): `Ins` partida, `Ctrl+Ins` título,
  `Shift+Ins` subtítulo, `Ctrl+E` editar, `Supr` quitar, `Alt+↑/↓` subir /
  bajar, «Subir todo / Bajar todo» (aquí `Alt+Inicio` / `Alt+Fin`, en
  los tres perfiles), `Ctrl+B` buscar, `F5` recalcular y, en el menú Imprimir, `F6`
  Resumen, `F7` Presupuesto, `F8` Análisis de costos, `F9` Listado total de
  insumos, `F10` Insumos, `F11` Desagregado de gastos generales. Sus
  `Ctrl+P` (pie) y `Ctrl+S` (especificaciones) no se copian: aquí son
  Imprimir y Guardar. `Ctrl+D` duplicar se mantiene (en PowerCost
  «Duplicar» tiene la misma tecla que «Editar», un error de su EXE).
- S10: no se encontró una lista pública de sus teclas. El perfil es un
  SUPUESTO razonable (`Ins` partida, `Ctrl+T` título, `Ctrl+Shift+T`
  subtítulo, `Ctrl+↑/↓` mover, `Ctrl+←/→` nivel) a confirmar con un
  usuario de S10.

`Ctrl+Ins` y `Shift+Ins` son también Copiar y Pegar del sistema (Windows y
Linux): en el árbol esas dos variantes se le quitan a Copiar/Pegar para
que no queden ambiguas; `Ctrl+C`/`Ctrl+V` siguen igual.
"""
from __future__ import annotations

from utils.i18n import N_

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
        'mover_tope':   ['Alt+Home'],
        'mover_fondo':  ['Alt+End'],
        'bajar_nivel':  ['Alt+Right'],
        'subir_nivel':  ['Alt+Left'],
        'tab_nivel': True,
    },
    'powercost': {
        'nombre': N_('Clásico A'),
        'partida':      ['Ins'],
        'titulo':       ['Ctrl+Ins'],
        'subtitulo':    ['Shift+Ins'],
        'editar':       ['Ctrl+E', 'F2'],
        'duplicar':     ['Ctrl+D'],
        'mover_arriba': ['Alt+Up'],
        'mover_abajo':  ['Alt+Down'],
        # «Subir todo / Bajar todo» de PowerCost: al tope o al fondo del nivel.
        'mover_tope':   ['Alt+Home'],
        'mover_fondo':  ['Alt+End'],
        'bajar_nivel':  [],
        'subir_nivel':  [],
        'tab_nivel': True,
    },
    's10': {
        'nombre': N_('Clásico B'),
        'partida':      ['Ins'],
        'titulo':       ['Ctrl+T'],
        'subtitulo':    ['Ctrl+Shift+T'],
        'editar':       ['F2'],
        'duplicar':     ['Ctrl+D'],
        'mover_arriba': ['Ctrl+Up'],
        'mover_abajo':  ['Ctrl+Down'],
        'mover_tope':   ['Alt+Home'],
        'mover_fondo':  ['Alt+End'],
        'bajar_nivel':  ['Ctrl+Right'],
        'subir_nivel':  ['Ctrl+Left'],
        'tab_nivel': True,
    },
}

# Teclas de TODOS los perfiles (Marco, 30-11-2026): buscar con Ctrl+B y los
# reportes con F6–F11 (el orden del menú Imprimir de PowerCost). Solo actúan
# dentro del árbol, así que Ctrl+B no choca con la negrita de Especificaciones
# y Memoria. Un perfil puede pisarlas definiendo la suya.
COMUNES = {
    'buscar':   ['Ctrl+B'],
    'reportes': {'F6': 'resumen', 'F7': 'presupuesto', 'F8': 'acus',
                 'F9': 'insumos', 'F10': 'insumos_sub',
                 'F11': 'gastos_generales'},
}

ACCIONES = ('partida', 'titulo', 'subtitulo', 'editar', 'duplicar',
            'mover_arriba', 'mover_abajo', 'mover_tope', 'mover_fondo',
            'bajar_nivel', 'subir_nivel', 'buscar')


def perfil_activo() -> str:
    from core.database import get_config
    p = get_config(CLAVE, PREDETERMINADO)
    return p if p in PERFILES else PREDETERMINADO


def set_perfil(clave: str) -> None:
    from core.database import set_config
    set_config(CLAVE, clave if clave in PERFILES else PREDETERMINADO)


def teclas(perfil: str | None = None) -> dict:
    t = {**COMUNES,
         **PERFILES.get(perfil or perfil_activo(), PERFILES[PREDETERMINADO])}
    for a in ACCIONES:
        t.setdefault(a, [])
    t.setdefault('reportes', {})
    return t


def teclas_usadas(perfil: str | None = None) -> set[str]:
    """Todas las teclas que el perfil ocupa en el árbol, normalizadas."""
    from PySide6.QtGui import QKeySequence
    t = teclas(perfil)
    return ({QKeySequence(k).toString(QKeySequence.PortableText)
             for a in ACCIONES for k in t[a]}
            | {QKeySequence(k).toString(QKeySequence.PortableText)
               for k in t['reportes']})


# ── Filas de ayuda (teclas, qué hace) ─────────────────────────────────────
# UNA sola definición: las usan la ventana F1 del proyecto y Configuración ▸
# Atajos de teclado. Antes Configuración tenía su propia lista fija, que no
# seguía el perfil elegido (3.2.8).

def nombre(perfil: str | None = None) -> str:
    from utils.i18n import tr
    return tr(teclas(perfil)['nombre'])


def _texto_teclas(t: dict, *acciones) -> str:
    from utils.i18n import tr
    flechas = {'Up': '↑', 'Down': '↓', 'Left': '←', 'Right': '→'}
    nombres = {'Alt+Home': tr('Alt+Inicio'), 'Alt+End': tr('Alt+Fin')}
    out = []
    for a in acciones:
        for k in t[a]:
            if k in nombres:
                out.append(nombres[k])
                continue
            for en, fl in flechas.items():
                k = k.replace('+' + en, '+' + fl)
            out.append(k.replace('Ins', 'Insert'))
    return ' / '.join(out)


def filas_generales() -> list[tuple[str, str]]:
    """Atajos de la vista de proyecto que no dependen del perfil."""
    from utils.i18n import tr
    return [
        ('F1',                 tr('Mostrar este diálogo')),
        ('F5',                 tr('Recalcular precios y totales')),
        ('Ctrl+Z / Ctrl+Y',    tr('Deshacer / Rehacer')),
        ('Ctrl+H',             tr('Buscar y reemplazar')),
        ('Esc',                tr('Deseleccionar partida')),
        ('Ctrl+F',             tr('Enfocar buscador del topbar')),
        ('Ctrl+N',             tr('Nuevo proyecto')),
        ('Ctrl+O',             tr('Abrir otro proyecto')),
        ('Ctrl+P',             tr('Imprimir reporte')),
        ('Ctrl+R',             tr('Centro de Reportes')),
        ('Ctrl+S',             tr('Guardar (notas/memoria)')),
    ]


def filas_arbol(perfil: str | None = None) -> list[tuple[str, str]]:
    """Filas (teclas, qué hace) del árbol de partidas con `perfil` (#67)."""
    from utils.i18n import tr
    t = teclas(perfil)

    def _k(*acciones):
        return _texto_teclas(t, *acciones)

    filas = [
        (_k('partida'),   tr('Insertar partida debajo')),
        (_k('titulo'),    tr('Insertar título al mismo nivel')),
        (_k('subtitulo'), tr('Insertar subtítulo dentro del título')),
        (_k('editar'),    tr('Editar partida seleccionada')),
        (_k('duplicar'),  tr('Duplicar partida')),
        (tr('Supr / Delete'), tr('Eliminar partida(s)')),
        ('Ctrl+C / Ctrl+V', tr('Copiar / Pegar + subárbol')),
        ('Ctrl+X',        tr('Cortar (copia y elimina)')),
        (_k('mover_arriba', 'mover_abajo'), tr('Mover arriba / abajo')),
        (_k('mover_tope', 'mover_fondo'),
         tr('Mover al principio / al final de su nivel')),
    ]
    if t['subir_nivel'] or t['bajar_nivel']:
        filas.append((_k('subir_nivel', 'bajar_nivel'), tr('Subir / bajar nivel')))
    if t['tab_nivel']:
        filas.append(('Shift+Tab / Tab', tr('Subir / bajar nivel')))
    if t['buscar']:
        filas.append((_k('buscar'), tr('Buscar en el presupuesto')))
    if t['reportes']:
        from core.pdf_reports import REPORT_TYPES
        _nom = {c: n for c, n, _d in REPORT_TYPES}
        for _tecla, _codigo in t['reportes'].items():
            filas.append((_tecla, tr('Reporte: {r}').format(
                r=tr(_nom.get(_codigo, _codigo)).replace('&', ''))))
    filas += [
        (tr('Ctrl+Inicio'),  tr('Ir a la primera partida')),
        (tr('Ctrl+Fin'),     tr('Ir a la última partida')),
        (tr('Doble clic'),   tr('Editar metrado inline')),
        (tr('Clic derecho'), tr('Menú de partida')),
    ]
    return [f for f in filas if f[0]]
