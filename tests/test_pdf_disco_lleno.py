# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Un PDF que no se pudo escribir entero es un error, no un éxito."""
import os
import shutil
import sys

try:
    import resource          # solo Unix (RLIMIT_FSIZE)
except ImportError:          # Windows: el test que lo usa se salta
    resource = None

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from PySide6.QtWidgets import QApplication                 # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                  # noqa: E402
from core import pdf_reports                               # noqa: E402

SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')


@pytest.mark.skipif(sys.platform == 'win32', reason='RLIMIT_FSIZE')
def test_pdf_cortado_por_disco_lleno_falla(tmp_path, monkeypatch):
    """Con el disco lleno Qt dejaba un PDF cortado (justo el tamaño que
    cabía) y lo daba por bueno: export_report respondía «bytes: 20000» y el
    reporte completo de la app quedaba ilegible."""
    db = tmp_path / 'p.db'
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', str(db))
    d.init_db()
    ruta = str(tmp_path / 'presupuesto.pdf')
    blando, duro = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (20000, duro))
    try:
        with pytest.raises(OSError):
            pdf_reports.generar_pdf_archivo('presupuesto', 397, ruta)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (blando, duro))
    pdf_reports.generar_pdf_archivo('presupuesto', 397, ruta)   # con sitio: bien
