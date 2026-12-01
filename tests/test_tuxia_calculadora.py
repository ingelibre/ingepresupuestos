# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""La calculadora de tuxia corre en el hilo de la interfaz: nunca se cuelga."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from core.asistente_local import evaluar_calculo                # noqa: E402


def test_potencias_enormes_no_cuelgan_la_app():
    """«9^9^9» en el chat de tuxia dejaba la ventana colgada (minutos
    calculando un entero de 370 millones de cifras)."""
    for expr in ("9^9^9", "10^10^7", "2**100000", "(10^5000)*1.5",
                 "99999^99999", "2^4000*2^4000"):
        t = time.perf_counter()
        assert evaluar_calculo(expr) is None
        assert time.perf_counter() - t < 1


def test_lo_normal_sigue_igual():
    assert evaluar_calculo("2+2") == "🧮 2+2 = 4"
    assert evaluar_calculo("1,5 x 2") == "🧮 1.5*2 = 3"
    assert evaluar_calculo("2^10").endswith("= 1,024")
    assert evaluar_calculo("0.5^2").endswith("= 0.25")
    assert evaluar_calculo("10^-2").endswith("= 0.01")
