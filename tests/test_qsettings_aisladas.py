# SPDX-License-Identifier: GPL-3.0-or-later
"""Las pruebas no tocan la configuración del usuario (conftest.aislar_qsettings)."""
import os

from PySide6.QtCore import QSettings


def test_qsettings_va_a_un_temporal():
    qs = QSettings('ingePresupuestos', 'reportes')
    assert qs.format() == QSettings.Format.IniFormat
    ruta = os.path.realpath(qs.fileName())
    assert 'ingepres_qsettings_' in ruta, ruta
    casa = os.path.realpath(os.path.expanduser('~'))
    assert not ruta.startswith(os.path.join(casa, '.config')), ruta


def test_lo_que_importan_las_vistas_tambien_esta_aislado():
    from views import reportes_view
    qs = reportes_view.QSettings('ingePresupuestos', 'reportes') \
        if hasattr(reportes_view, 'QSettings') else QSettings('ingePresupuestos', 'reportes')
    assert 'ingepres_qsettings_' in qs.fileName()
