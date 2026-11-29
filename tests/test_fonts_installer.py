# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Instalador de Inter en Windows, simulado (sys.platform + winreg falso).

En la ronda de Windows 11 (29-11) una corrida con APPDATA/LOCALAPPDATA
aislados en una carpeta temporal volvió a registrar las 4 Inter en
HKCU\\...\\Fonts apuntando a esa carpeta y pisó el registro bueno."""
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from core import fonts_installer as fi  # noqa: E402

HKCU, HKLM = 'HKCU', 'HKLM'
NOMBRES = [a for _f, a in fi._FUENTES]


class Registro:
    def __init__(self):
        self.valores = {}           # (raíz, nombre) → valor
        self.escritos = []

    def modulo(self):
        r = self
        m = types.ModuleType('winreg')
        m.HKEY_CURRENT_USER, m.HKEY_LOCAL_MACHINE = HKCU, HKLM
        m.KEY_READ, m.KEY_SET_VALUE, m.REG_SZ = 1, 2, 1

        def OpenKey(raiz, clave, _res=0, _acceso=1):
            assert clave == fi._CLAVE_FUENTES
            return raiz

        def QueryValueEx(raiz, nombre):
            try:
                return r.valores[(raiz, nombre)], m.REG_SZ
            except KeyError:
                raise FileNotFoundError(2, 'no está') from None

        def SetValueEx(raiz, nombre, _res, _tipo, valor):
            r.valores[(raiz, nombre)] = valor
            r.escritos.append((raiz, nombre, valor))

        m.OpenKey, m.QueryValueEx, m.SetValueEx = OpenKey, QueryValueEx, SetValueEx
        m.CloseKey = lambda k: None
        return m


@pytest.fixture
def win(tmp_path, monkeypatch):
    reg = Registro()
    monkeypatch.setitem(sys.modules, 'winreg', reg.modulo())
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(fi, '_broadcast_font_change_windows', lambda: None)
    aislado = tmp_path / 'aislado'
    monkeypatch.setenv('LOCALAPPDATA', str(aislado / 'Local'))
    monkeypatch.setenv('WINDIR', str(tmp_path / 'Windows'))
    monkeypatch.setattr(fi, 'USER_DATA_DIR', aislado / 'Roaming')
    monkeypatch.setattr(fi, '_MARKER', aislado / 'Roaming' / '.marker')
    reg.aislado = aislado
    reg.fuentes_aisladas = aislado / 'Local' / 'Microsoft' / 'Windows' / 'Fonts'
    return reg


def _instalacion_buena(tmp_path, reg, relativo=False):
    buena = tmp_path / 'bueno' / 'Microsoft' / 'Windows' / 'Fonts'
    buena.mkdir(parents=True)
    for f, a in fi._FUENTES:
        (buena / f).write_bytes(b'ttf')
        reg.valores[(HKCU, a)] = f if relativo else str(buena / f)
    return buena


def test_datos_aislados_no_pisan_el_registro_bueno(win, tmp_path):
    _instalacion_buena(tmp_path, win)
    antes = dict(win.valores)
    assert fi.instalar_fuentes_si_falta() is False
    assert win.escritos == [] and win.valores == antes
    assert not win.fuentes_aisladas.exists()      # no se instaló nada


def test_entrada_relativa_a_la_carpeta_de_fuentes(win, tmp_path, monkeypatch):
    buena = _instalacion_buena(tmp_path, win, relativo=True)
    # La carpeta de fuentes del usuario es la buena (sin aislar).
    monkeypatch.setenv('LOCALAPPDATA', str(buena.parents[2]))
    assert fi.instalar_fuentes_si_falta() is False
    assert win.escritos == []


def test_inter_del_sistema_tampoco_se_toca(win, tmp_path):
    sist = tmp_path / 'Windows' / 'Fonts'
    sist.mkdir(parents=True)
    for f, a in fi._FUENTES:
        (sist / f).write_bytes(b'ttf')
        win.valores[(HKLM, a)] = f
    assert fi.instalar_fuentes_si_falta() is False
    assert win.escritos == []


def test_sin_inter_se_instala_y_registra(win):
    assert fi.instalar_fuentes_si_falta() is True
    assert sorted(n for _r, n, _v in win.escritos) == sorted(NOMBRES)
    for f, a in fi._FUENTES:
        assert win.valores[(HKCU, a)] == str(win.fuentes_aisladas / f)
        assert (win.fuentes_aisladas / f).is_file()


def test_una_entrada_rota_se_repara_sin_tocar_las_buenas(win, tmp_path):
    buena = _instalacion_buena(tmp_path, win)
    (buena / 'Inter-Bold.ttf').unlink()         # p. ej. la temporal de antes
    assert fi.instalar_fuentes_si_falta() is True
    assert win.escritos == [(HKCU, 'Inter Bold (TrueType)',
                             str(win.fuentes_aisladas / 'Inter-Bold.ttf'))]
    assert win.valores[(HKCU, 'Inter (TrueType)')] == str(buena / 'Inter.ttf')
