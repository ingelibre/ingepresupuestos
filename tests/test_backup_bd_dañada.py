# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Una BD dañada no se respalda (ni empuja fuera los respaldos buenos)."""
import os
import shutil
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from core import backup                                    # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')


def _dañar(ruta):
    with open(ruta, 'r+b') as f:
        f.seek(4096 * 3)
        f.write(b'\xff' * 8192)


def test_bd_dañada_no_se_respalda_ni_rota_los_buenos(tmp_path, monkeypatch):
    """Al arrancar con la BD dañada se creaba un «daily» dañado; tras una
    semana de arranques la rotación (7) ya había borrado todos los buenos."""
    db, dirb = tmp_path / 'p.db', tmp_path / 'backups'
    shutil.copy(SEED, db)
    monkeypatch.setattr(backup, 'DB_PATH', db)
    monkeypatch.setattr(backup, 'BACKUPS_DIR', dirb)
    assert backup.crear_backup('manual') is not None          # sana: sí
    dirb.mkdir(exist_ok=True)
    hoy = datetime.now()
    for n in range(1, 8):                                       # 7 buenos viejos
        shutil.copy(db, dirb / f"daily-{(hoy - timedelta(days=n)):%Y-%m-%d}.db")
    _dañar(db)
    assert backup.crear_backup('daily') is None
    assert backup.crear_backup('on-exit') is None
    backup.rotar_backups()
    assert not (dirb / f"daily-{hoy:%Y-%m-%d}.db").exists()
    assert (dirb / f"daily-{(hoy - timedelta(days=7)):%Y-%m-%d}.db").exists()
    assert not list(dirb.glob('on-exit-*.db'))
