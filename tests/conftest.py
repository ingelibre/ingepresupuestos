"""Shared pytest guard: a test must never block.

Offscreen, a modal QMessageBox waits forever for a click that never comes, and
the whole run hangs with no clue.  Every static message box raises instead,
naming the dialog, so the test fails at once and says why.  A test that
expects a message box patches it itself (monkeypatch wins over this).
"""
import os
import sys
from pathlib import Path

import shutil
import tempfile

import pytest

_FUENTES_APP = Path(__file__).resolve().parent.parent / 'resources' / 'fonts'


def preparar_qpa(env=os.environ, plataforma=sys.platform):
    """Plataforma de Qt para las pruebas: `offscreen` salvo que se pida otra.

    Windows: el `offscreen` de Qt no usa el DirectWrite/GDI del sistema, sino
    una base de fuentes propia que solo mira `QT_QPA_FONTDIR` (y si no, una
    carpeta `lib/fonts` que PySide no trae). Sin ella no hay NINGUNA fuente:
    los PDF salen sin texto, 57 pruebas fallaban y otras (como
    test_paginacion_velocidad) pasaban sin medir nada.

    Se apunta a `resources/fonts` del repo (Inter y Roboto Condensed), que es
    exactamente con lo que se dibujan los PDF. Antes se apuntaba a
    `%WINDIR%\\Fonts`, pero ahí no está Inter cuando se instaló «solo para
    este usuario» (va a `%LOCALAPPDATA%\\Microsoft\\Windows\\Fonts`, como en
    la minipc): offscreen caía en una fuente de reserva sin negrita real, la
    negrita SINTÉTICA dibuja cada glifo dos veces, y el texto extraído salía
    duplicado («IInngePresupuestgePresupuestooss»): 9 archivos de pruebas
    fallaban por la máquina, no por el código. Con las fuentes del repo el
    resultado no depende de qué tenga instalado cada equipo.

    No se usa la plataforma `windows`: abriría ventanas de verdad y cambiaría
    el comportamiento de las pruebas respecto de Linux. Si ya viene
    `QT_QPA_FONTDIR` se respeta (así se puede probar contra otra carpeta).
    """
    env.setdefault('QT_QPA_PLATFORM', 'offscreen')
    if plataforma == 'win32' and env['QT_QPA_PLATFORM'].startswith('offscreen'):
        env.setdefault('QT_QPA_FONTDIR', str(_FUENTES_APP))


preparar_qpa()


_QSETTINGS_TMP = tempfile.mkdtemp(prefix='ingepres_qsettings_')


def aislar_qsettings(carpeta=_QSETTINGS_TMP):
    """Ninguna prueba lee ni escribe la configuración del usuario.

    Las vistas usan `QSettings('ingePresupuestos', '<app>')`, que va al
    formato NATIVO: un .conf en ~/.config en Linux, el registro (HKCU) en
    Windows y un plist en macOS. Las pruebas escribían ahí: secciones del
    Completo, hojas recordadas, rutas de exportación… — se vio el 30-11-2026
    en ~/.config/ingePresupuestos/reportes.conf, y por eso la minipc tenía
    que respaldar y restaurar el registro en cada ronda. Además, una prueba
    leía lo que había dejado otra corrida (test_cache_reportes falló con las
    secciones guardadas por otra).

    Se reemplaza la clase antes de que se importe ninguna vista: con
    (organización, aplicación) va a un .ini en una carpeta temporal; con
    ruta explícita, como la pidieron. `XDG_CONFIG_HOME` también, por lo que
    no pase por QSettings."""
    os.environ['XDG_CONFIG_HOME'] = os.path.join(carpeta, 'xdg')
    from PySide6 import QtCore
    if getattr(QtCore.QSettings, '_aislada', False):
        return
    _Original = QtCore.QSettings

    class _QSettingsAislada(_Original):
        _aislada = True

        def __init__(self, *args, **kw):
            if (len(args) in (1, 2) and not kw
                    and all(isinstance(a, str) for a in args)
                    and not args[0].lower().endswith(('.ini', '.conf'))):
                org = args[0]
                app = args[1] if len(args) == 2 else org
                super().__init__(os.path.join(carpeta, f'{org}-{app}.ini'),
                                 _Original.Format.IniFormat)
            elif not args and not kw:
                super().__init__(os.path.join(carpeta, 'defecto.ini'),
                                 _Original.Format.IniFormat)
            else:
                super().__init__(*args, **kw)

    QtCore.QSettings = _QSettingsAislada


aislar_qsettings()


def _no_modal(kind):
    def _raise(parent=None, title='', text='', *args, **kwargs):
        raise RuntimeError(f"modal QMessageBox.{kind} would block the test: "
                           f"{title!r}: {str(text)[:200]!r}")
    return staticmethod(_raise)


# Cada archivo de pruebas copia el seed (~10 MB) a un temporal que nadie
# borraba: unos 400 MB por corrida en /tmp, que en muchas distros es RAM.
_TMP = tempfile.mkdtemp(prefix='ingepres_tests_')
tempfile.tempdir = _TMP


def pytest_unconfigure(config):
    shutil.rmtree(_TMP, ignore_errors=True)
    shutil.rmtree(_QSETTINGS_TMP, ignore_errors=True)


def pytest_configure(config):
    from PySide6.QtWidgets import QMessageBox
    for kind in ('information', 'warning', 'critical', 'question'):
        setattr(QMessageBox, kind, _no_modal(kind))


# Vistas que las pruebas dejan abiertas.  Con una ventana a la vista al salir
# del proceso, PySide destruye los objetos de Qt en cualquier orden y el árbol
# recalcula su geometría sobre delegados ya borrados: segfault intermitente
# DESPUÉS de que todas las pruebas pasaron.

def _ventanas():
    import sys
    if 'PySide6.QtWidgets' not in sys.modules:
        return []
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    return app.topLevelWidgets() if isinstance(app, QApplication) else []


# Cada archivo apunta `core.database.DB_PATH` a su BD temporal AL IMPORTARSE, y
# pytest importa todos antes de correr el primero: en un solo proceso mandaba
# la del último.  Se recuerda la de cada uno y se repone al ejecutarlo.
_bd_del_modulo = {}


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    import sys
    antes = getattr(sys.modules.get('core.database'), 'DB_PATH', None)
    yield
    if isinstance(collector, pytest.Module):
        despues = getattr(sys.modules.get('core.database'), 'DB_PATH', None)
        if despues != antes:
            _bd_del_modulo[str(collector.path)] = despues


@pytest.fixture(autouse=True, scope='module')
def _reponer_bd_del_modulo(request):
    ruta = _bd_del_modulo.get(str(request.path))
    if ruta is not None:
        import core.database
        core.database.DB_PATH = ruta
    yield


@pytest.fixture(autouse=True, scope='module')
def _ocultar_ventanas_del_modulo():
    """Solo se ocultan: destruirlas aquí (deleteLater) también cae a veces."""
    from shiboken6 import isValid
    yield
    for w in _ventanas():
        if isValid(w):
            w.hide()
