# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""El texto del PDF se puede copiar y buscar: sin caracteres de uso privado.

Inter cambia «(», «)», «-», «:», «+», «=», «<» y «—» junto a cifras o
mayúsculas por glifos alternativos (rasgos `calt`/`case`) que su cmap asigna
a uso privado (U+E081, U+E082, U+E088…), y el escritor PDF de Qt saca de ahí
el texto copiable: el PDF se veía bien, pero al copiar «(10 %)» o «P-014»
salían caracteres privados (la prueba en Windows; en Linux pasa igual en
cuanto Inter está cargada). Por eso el PDF apaga esos rasgos.

Los tests corren sin Inter instalada (con `XDG_DATA_HOME` temporal Qt cae en
Noto/DejaVu): aquí se registra como lo hace `main.py` y se quita al final.

Corre con:  QT_QPA_PLATFORM=offscreen venv/bin/python3 -m pytest -q tests/test_pdf_texto_copiable.py
"""
import os
import re
import shutil
import sys
import tempfile

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, '..'))

from PySide6.QtGui import QFont, QFontDatabase, QFontInfo           # noqa: E402
from PySide6.QtWidgets import QApplication                          # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                           # noqa: E402

_fd, _tmpdb = tempfile.mkstemp(suffix='_texto_copiable_test.db')
os.close(_fd)
shutil.copy(os.path.join(AQUI, '..', 'presupuestos_seed.db'), _tmpdb)
d.DB_PATH = _tmpdb
d.init_db()

import core.pdf_reports as pr                                       # noqa: E402

PUA = re.compile('[-]')
DESCRIPCION = "UTILIDAD (10 %) P-014 (S/) CONCRETO 1:10 +30% F'C=175 PIEDRA <1\""


@pytest.fixture(scope='module')
def inter():
    from core import pdf_paralelo
    ids, nuevas = [], []
    for f in ('Inter.ttf', 'Inter-Italic.ttf', 'Inter-Bold.ttf',
              'Inter-BoldItalic.ttf'):
        ruta = os.path.join(AQUI, '..', 'resources', 'fonts', f)
        antes = list(pdf_paralelo.FUENTES_APP)
        fid = pdf_paralelo.registrar_fuente(ruta)
        if fid >= 0:
            ids.append(fid)
            nuevas += [r for r in pdf_paralelo.FUENTES_APP if r not in antes]
    assert QFontInfo(QFont('Inter')).family() == 'Inter'
    yield
    for fid in ids:
        QFontDatabase.removeApplicationFont(fid)
    for r in nuevas:
        pdf_paralelo.FUENTES_APP.remove(r)


@pytest.fixture(scope='module')
def pid():
    conn = d.get_db()
    pid = conn.execute("INSERT INTO proyectos (nombre, moneda) VALUES "
                       "('OBRA A-1 (PRUEBA) - SECTOR 2', 'Soles')").lastrowid
    conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,"
                 "es_titulo,nivel) VALUES (?,?,?,1,1)",
                 (pid, '01', 'OBRAS PROVISIONALES (FASE-1)'))
    conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,unidad,"
                 "metrado,precio_unitario,es_titulo,nivel) "
                 "VALUES (?,?,?,'m3',10,60,0,2)", (pid, '01.01', DESCRIPCION))
    conn.commit()
    conn.close()
    return pid


def test_la_fuente_del_pdf_apaga_las_alternativas():
    """Lo que se puede ver en cualquier plataforma: la fuente por defecto del
    documento del PDF, la del encabezado y el pie, y la que mide los códigos
    llevan `calt` y `case` en 0 (los formatos del CSS la heredan)."""
    renderer = pr._PdfRenderer({'id': None, 'nombre': 'x'}, 'x')
    for f in (pr.documento_pdf().defaultFont(), renderer._qf(9),
              pr.sin_alternativas(QFont('Inter'))):
        for tag in ('calt', 'case'):
            assert f.isFeatureSet(QFont.Tag(tag)), tag
            assert f.featureValue(QFont.Tag(tag)) == 0, tag


@pytest.mark.parametrize('tipo', ['presupuesto', 'acus'])
def test_el_texto_del_pdf_no_trae_uso_privado(inter, pid, tipo, tmp_path):
    from pypdf import PdfReader
    ruta = tmp_path / f'{tipo}.pdf'
    pr.generar_pdf_archivo(tipo, pid, str(ruta))
    fuentes = set()
    lector = PdfReader(str(ruta))
    texto = ''
    for p in lector.pages:
        texto += (p.extract_text() or '') + '\n'
        for f in (p.get('/Resources', {}).get('/Font') or {}).values():
            fuentes.add(str(f.get_object().get('/BaseFont')))
    assert any('Inter' in f for f in fuentes), fuentes     # si no, no prueba nada
    privados = sorted({hex(ord(c)) for c in PUA.findall(texto)})
    assert not privados, (privados, texto[:400])
    plano = re.sub(r'\s+', ' ', texto)
    for frase in ('(10 %)', 'P-014', '(S/)', '1:10', '+30%', "F'C=175"):
        assert frase in plano, (frase, plano[:600])


# ── Curva S ──────────────────────────────────────────────────────────────────
# Su PDF (pestaña Curva S y Reporte Completo) dibuja la escena del gráfico con
# `scene.render`: los textos de la escena llevan su propia fuente (la de la
# app, Inter, como en `main.py`), no la del painter, y salían
# «CURVA S  Avance financiero acumulado» y «Avance del período % Acumulado %».

@pytest.fixture(scope='module')
def curva(inter):
    from views.cronograma_view import CronogramaView
    conn = d.get_db()
    pid = conn.execute("INSERT INTO proyectos (nombre, moneda, plazo, "
                       "fecha_inicio) VALUES ('CURVA (S-1)', 'Soles', 60, "
                       "'2026-06-01')").lastrowid
    rec = conn.execute("SELECT id FROM recursos WHERE tipo='MAT' LIMIT 1"
                       ).fetchone()['id']
    for i, (ini, dur) in enumerate(((1, 20), (15, 45)), 1):
        p = conn.execute("INSERT INTO partidas (proyecto_id,item,descripcion,"
                         "unidad,metrado,precio_unitario,nivel,es_titulo) "
                         "VALUES (?,?,?,'m2',10,?,1,0)",
                         (pid, f'{i:02d}', f'P-{i}', 100.0 * i)).lastrowid
        conn.execute("INSERT INTO acu_items (partida_id,recurso_id,cantidad,"
                     "precio) VALUES (?,?,1,?)", (p, rec, 100.0 * i))
        conn.execute("INSERT INTO cronograma_partidas (partida_id,inicio_dia,"
                     "duracion) VALUES (?,?,?)", (p, ini, dur))
    conn.commit()
    proy = dict(conn.execute("SELECT * FROM proyectos WHERE id=?",
                             (pid,)).fetchone())
    conn.close()
    fuente_app = QApplication.font()
    QApplication.setFont(QFont('Inter', 10))          # como main.py
    v = CronogramaView(pid, proy, on_back=lambda: None)
    v.cargar()
    v._curva_w.cargar()
    assert (v._curva_w._last_data or {}).get('total_general', 0) > 0
    yield v._curva_w
    v.hide()
    v.deleteLater()
    QApplication.setFont(fuente_app)


def test_la_escena_de_la_curva_s_apaga_las_alternativas(curva):
    from PySide6.QtWidgets import QGraphicsTextItem
    curva._dibujar_chart(traducir=False)
    textos = [it for it in curva.scene.items()
              if isinstance(it, QGraphicsTextItem)]
    assert any('CURVA S' in it.toPlainText() for it in textos)
    for it in textos:
        f = it.font()
        for tag in ('calt', 'case'):            # sin fijar, featureValue da 0
            assert f.isFeatureSet(QFont.Tag(tag)), (it.toPlainText(), tag)
            assert f.featureValue(QFont.Tag(tag)) == 0, (it.toPlainText(), tag)


def test_el_pdf_de_la_curva_s_no_trae_uso_privado(curva, tmp_path):
    from pypdf import PdfReader
    ruta = tmp_path / 'curva_s.pdf'
    curva._render_pdf(str(ruta), paper='A4', orient='portrait')
    lector = PdfReader(str(ruta))
    fuentes, texto = set(), ''
    for p in lector.pages:
        texto += (p.extract_text() or '') + '\n'
        for f in (p.get('/Resources', {}).get('/Font') or {}).values():
            fuentes.add(str(f.get_object().get('/BaseFont')))
    assert any('Inter' in f for f in fuentes), fuentes
    privados = sorted({hex(ord(c)) for c in PUA.findall(texto)})
    assert not privados, (privados, texto[:600])
    plano = re.sub(r'\s+', ' ', texto)
    for frase in ('CURVA S — Avance financiero acumulado',
                  'Avance del período (%)', 'Acumulado (%)'):
        assert frase in plano, (frase, plano[:900])
