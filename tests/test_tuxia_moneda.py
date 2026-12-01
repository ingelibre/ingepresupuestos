# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Los comandos locales de tuxia hablan en la moneda del proyecto."""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import core.database as d                                  # noqa: E402
from core import asistente_local as tux                    # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')


def test_tuxia_no_pone_soles_a_un_proyecto_en_pesos(tmp_path, monkeypatch):
    """/analizar, /partidas, /insumos y /duplicados escribían «S/» aunque el
    proyecto fuera de Colombia o México (/total ya usaba su moneda)."""
    db = tmp_path / 'p.db'
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', str(db))
    d.init_db()
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET moneda='Pesos Mexicanos' WHERE id=397")
    # Un insumo con dos precios, para que /duplicados tenga qué decir.
    a = conn.execute("SELECT a.id FROM acu_items a JOIN partidas p ON "
                     "p.id=a.partida_id WHERE p.proyecto_id=397 AND a.precio>0 "
                     "LIMIT 1").fetchone()[0]
    conn.execute("UPDATE acu_items SET precio=precio+1 WHERE id=?", (a,))
    conn.commit()
    conn.close()
    for texto in (tux.analizar_proyecto(397), tux.top_partidas(397),
                  tux.top_insumos(397), tux.duplicados_detalle(397),
                  tux.totales_detalle(397)):
        assert 'S/' not in texto and '$' in texto
