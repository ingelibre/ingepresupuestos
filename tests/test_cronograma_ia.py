# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Auto-programar y feriados con IA: respuestas raras y sin clave (sin red)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import core.database as d                                  # noqa: E402
from core import ai_specs, cronograma                      # noqa: E402

PARTIDAS = [{"id": 1, "item": "01", "descripcion": "Trazo", "es_titulo": 0,
             "nivel": 1, "sub_presupuesto_id": None},
            {"id": 2, "item": "02", "descripcion": "Excavación", "es_titulo": 0,
             "nivel": 1, "sub_presupuesto_id": None}]


@pytest.fixture
def bd(tmp_path, monkeypatch):
    monkeypatch.setattr(d, 'DB_PATH', str(tmp_path / 'p.db'))
    d.init_db()


def test_una_lista_en_vez_de_objeto_es_un_error_no_una_excepcion(bd, monkeypatch):
    """La IA devolvía una lista JSON y auto_programar_ia moría con
    AttributeError dentro del slot del botón (sin mensaje ni fallback)."""
    d.set_config('api_key', 'x')
    monkeypatch.setattr(ai_specs, '_llamar_ia',
                        lambda *a, **k: ('[{"1": ""}, 5]', None))
    mapa, err = cronograma.auto_programar_ia(PARTIDAS, {})
    assert mapa is None and err


def test_sin_clave_no_llama_a_la_ia(bd, monkeypatch):
    """Sin clave decía «Clave Anthropic incorrecta» tras intentar la llamada."""
    d.set_config('api_key', '')
    llamadas = []
    monkeypatch.setattr(ai_specs, '_llamar_ia',
                        lambda *a, **k: (llamadas.append(1), (None, 'x'))[1])
    for r in (cronograma.auto_programar_ia(PARTIDAS, {}),
              cronograma.cargar_feriados_ia([2026])):
        assert r[0] is None and 'clave' in r[1].lower()
    assert not llamadas
