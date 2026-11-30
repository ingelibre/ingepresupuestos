# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Benchmark de rendimiento: compara esta versión con la anterior.

Regla desde el 29-11-2026: antes de cada release se corre contra la versión
publicada anterior, y lo que salga >1,5× más lento se explica o se arregla.

Uso:
    # comparar el árbol actual con otra versión (tag o rama), 3 rondas:
    venv/bin/python3 scripts/benchmark.py versus main
    venv/bin/python3 scripts/benchmark.py versus v3.2.4 --rondas 5 --rapido

    # una sola medición del código de un directorio (JSON a la salida):
    venv/bin/python3 scripts/benchmark.py medir --codigo . --seed presupuestos_seed.db

Cada ronda es un proceso nuevo (el arranque se mide en frío) con una copia
del seed en un XDG_DATA_HOME temporal: nunca toca las BD reales. Las dos
versiones se alternan ronda a ronda para que el ruido les afecte igual, y se
compara la mediana. Los dos lados usan el MISMO seed (el del árbol actual).
Un escenario que una versión no tiene sale «—».
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

PID = int(os.environ.get("INGEPPTO_BENCH_PID", 397))  # 397 = PLAZA PRINCIPAL DE YANQUE (seed público); 396 = Llamkasun, el grande
AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)


# ── Medición (corre dentro del código que se mide) ───────────────────────────

def medir(codigo: str, seed: str, rapido: bool) -> dict:
    sys.path.insert(0, codigo)
    os.chdir(codigo)
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    tmp = tempfile.mkdtemp(prefix='bench_')
    os.environ['XDG_DATA_HOME'] = tmp
    # QSettings (Linux) vive en XDG_CONFIG_HOME: también temporal, para no
    # leer ni pisar la configuración real (secciones del Completo, etc.).
    os.environ['XDG_CONFIG_HOME'] = os.path.join(tmp, 'config')
    res: dict[str, float | None] = {}

    def t(nombre, fn):
        a = time.perf_counter()
        try:
            fn()
            res[nombre] = round(time.perf_counter() - a, 3)
        except Exception as e:                       # escenario que no existe
            res[nombre] = None
            print(f"  {nombre}: {type(e).__name__}: {e}", file=sys.stderr)

    a = time.perf_counter()
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    res['importar_qt'] = round(time.perf_counter() - a, 3)

    import core.database as d
    db = os.path.join(tmp, 'bench.db')
    shutil.copy(seed, db)
    d.DB_PATH = db
    t('init_db', d.init_db)
    conn = d.get_db()
    conn.execute("UPDATE proyectos SET estado='elaboracion' WHERE id=?", (PID,))
    conn.commit()
    conn.close()

    from models.usuario import Usuario
    u = Usuario(id=1, nombre='bench', rol='admin')

    def pump():
        for _ in range(5):
            app.processEvents()

    ventanas = []

    def arranque():
        from views.main_window import MainWindow
        w = MainWindow(u)
        w.show()
        pump()
        ventanas.append(w)
    t('arranque_ventana', arranque)

    def abrir_proyecto():
        from views.proyecto_view import ProyectoView
        v = ProyectoView(PID, u)
        v.show()
        pump()
        ventanas.append(v)
    t('abrir_proyecto', abrir_proyecto)
    t('abrir_proyecto_2a_vez', abrir_proyecto)

    t('calcular_totales', lambda: d.calcular_totales(PID))

    def vista(modulo, clase, *args, **kw):
        def f():
            m = __import__(modulo, fromlist=[clase])
            w = getattr(m, clase)(*args, **kw)
            w.show()
            pump()
            ventanas.append(w)
        return f
    t('catalogo_insumos', vista('views.recursos_view', 'RecursosView'))
    t('biblioteca_acu', vista('views.biblioteca_view', 'BibliotecaView'))

    def centro_reportes():
        from views import reportes_view as rv
        try:
            w = rv.ReportesView(PID, 'bench', autoselect=False)
        except TypeError:
            w = rv.ReportesView(PID, 'bench')
        w.show()
        pump()
        ventanas.append(w)
    t('centro_reportes', centro_reportes)

    # El Reporte Completo como lo genera la app (Centro de Reportes: sección
    # por sección, unión con pypdf y numeración en dos pasadas), con TODAS
    # las secciones marcadas. No es lo mismo que `pdf_completo` (el HTML
    # único de pdf_reports), que la app no usa para la vista previa.
    def completo_app():
        from PySide6.QtCore import QSettings
        from views import reportes_view as rv
        cods = [c for c, _ in getattr(rv, '_SECCIONES_COMPLETO', [])]
        qs = QSettings('ingePresupuestos', 'reportes')
        qs.setValue(f'completo_secciones_{PID}', ','.join(cods))
        qs.setValue(f'completo_sin_separadores_{PID}', False)
        qs.sync()
        try:
            w = rv.ReportesView(PID, 'bench', autoselect=False)
        except TypeError:
            w = rv.ReportesView(PID, 'bench')
        ventanas.append(w)
        try:
            ruta = w.generar_pdf_sincrono('completo', rapido=False)
        except TypeError:
            ruta = w.generar_pdf_sincrono('completo')
        if not ruta:
            raise RuntimeError('el Completo no se generó')
        try:
            from pypdf import PdfReader
            res['completo_app_paginas'] = len(PdfReader(ruta).pages)
        except Exception:                            # noqa: BLE001
            pass
        os.unlink(ruta)
    t('completo_app', completo_app)

    # PDF: todos los tipos de esta versión (el Completo solo si no es --rapido)
    from core import pdf_reports as p
    for tipo, *_ in p.REPORT_TYPES:
        if rapido and tipo == 'completo':
            continue
        sal = os.path.join(tmp, f'{tipo}.pdf')
        t(f'pdf_{tipo}', lambda tipo=tipo, sal=sal: p.generar_pdf_archivo(
            tipo, PID, sal, with_cover=(tipo == 'completo')))

    from core import exporter as x
    for nombre in ('presupuesto', 'acus', 'insumos', 'metrados') + (
            () if rapido else ('reporte_completo',)):
        fn = getattr(x, f'exportar_{nombre}', None)
        t(f'xlsx_{nombre}', (lambda fn=fn: fn(PID)) if fn else (lambda: 1 / 0))

    from core import word_reports as wr
    for nombre in ('resumen_ejecutivo', 'especificaciones', 'memoria_descriptiva'):
        fn = getattr(wr, f'generar_word_{nombre}', None)
        sal = os.path.join(tmp, f'{nombre}.docx')
        t(f'docx_{nombre}', (lambda fn=fn, sal=sal: fn(PID, sal)) if fn else (lambda: 1 / 0))

    def exportar_db():
        x.exportar_proyecto_db(PID, os.path.join(tmp, 'copia.db'))
    t('exportar_proyecto_db', exportar_db)

    # La vista previa del Centro la 1.ª y la 2.ª vez (desde la 3.2.6 la 2.ª
    # sale del caché, core/cache_reportes), y el Completo después de editar
    # un metrado (reutiliza lo maquetado de las secciones que no cambiaron).
    # Al final, para no mover los escenarios de arriba.
    if not rapido:
        from views import reportes_view as rv2
        try:
            wc = rv2.ReportesView(PID, 'bench', autoselect=False)
        except TypeError:
            wc = rv2.ReportesView(PID, 'bench')
        ventanas.append(wc)

        def vista_previa(tipo):
            def f():
                try:
                    ruta = wc.generar_pdf_sincrono(tipo, rapido=False)
                except TypeError:
                    ruta = wc.generar_pdf_sincrono(tipo)
                if not ruta:
                    raise RuntimeError(f'{tipo}: no se generó')
                os.unlink(ruta)
            return f
        for tipo, corto in (('completo', 'completo'), ('acus', 'acus'),
                            ('cronograma_valorizado', 'valorizado')):
            t(f'vista_{corto}_1a_vez', vista_previa(tipo))
            t(f'vista_{corto}_2a_vez', vista_previa(tipo))

        def editar_metrado():
            cn = d.get_db()
            cn.execute("UPDATE partidas SET metrado=metrado+1 WHERE id=(SELECT MIN(id)"
                       " FROM partidas WHERE proyecto_id=? AND es_titulo=0)", (PID,))
            cn.commit()
            cn.close()
        editar_metrado()
        t('vista_completo_tras_editar', vista_previa('completo'))

    for w in ventanas:
        w.close()
    shutil.rmtree(tmp, ignore_errors=True)
    return res


# ── Comparación (corre desde el árbol actual) ────────────────────────────────

def _una_ronda(codigo: str, seed: str, rapido: bool) -> dict:
    cmd = [sys.executable, os.path.abspath(__file__), 'medir',
           '--codigo', codigo, '--seed', seed] + (['--rapido'] if rapido else [])
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    lineas = [ln for ln in r.stdout.splitlines() if ln.startswith('{')]
    if not lineas:
        raise SystemExit(f"Falló la medición en {codigo}:\n{r.stderr[-2000:]}")
    return json.loads(lineas[-1])


def versus(ref: str, rondas: int, rapido: bool, umbral: float):
    seed = os.path.join(RAIZ, 'presupuestos_seed.db')
    wt = tempfile.mkdtemp(prefix='bench_ref_')
    shutil.rmtree(wt)
    subprocess.run(['git', '-C', RAIZ, 'worktree', 'add', '-q', '--detach', wt, ref],
                   check=True)
    try:
        lados = {'ref': [], 'act': []}
        for i in range(rondas):
            print(f"ronda {i + 1}/{rondas}…", file=sys.stderr)
            lados['ref'].append(_una_ronda(wt, seed, rapido))
            lados['act'].append(_una_ronda(RAIZ, seed, rapido))
    finally:
        subprocess.run(['git', '-C', RAIZ, 'worktree', 'remove', '--force', wt])

    def mediana(lado, k):
        v = [r.get(k) for r in lados[lado] if r.get(k) is not None]
        return statistics.median(v) if v else None

    claves = list(dict.fromkeys(k for lado in lados.values() for r in lado for k in r))
    print(f"\n{'escenario':34} {ref:>10} {'actual':>10} {'×':>6}")
    peores = []
    for k in claves:
        a, b = mediana('ref', k), mediana('act', k)
        fa = f"{a:.2f}" if a is not None else '—'
        fb = f"{b:.2f}" if b is not None else '—'
        if a and b and a >= 0.05:
            f = b / a
            marca = '  ⚠ REGRESIÓN' if f > umbral else ('  ✓ mejor' if f < 1 / umbral else '')
            print(f"{k:34} {fa:>10} {fb:>10} {f:6.2f}{marca}")
            if f > umbral:
                peores.append(k)
        else:
            print(f"{k:34} {fa:>10} {fb:>10} {'':>6}")
    print(f"\n{len(peores)} regresiones > {umbral}×" + (f": {', '.join(peores)}" if peores else ''))
    return 1 if peores else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    m = sub.add_parser('medir')
    m.add_argument('--codigo', default=RAIZ)
    m.add_argument('--seed', default=os.path.join(RAIZ, 'presupuestos_seed.db'))
    m.add_argument('--rapido', action='store_true')
    v = sub.add_parser('versus')
    v.add_argument('ref', help='tag o rama de la versión anterior (p. ej. main, v3.2.4)')
    v.add_argument('--rondas', type=int, default=3)
    v.add_argument('--rapido', action='store_true', help='sin los reportes Completo')
    v.add_argument('--umbral', type=float, default=1.5)
    a = ap.parse_args()
    if a.cmd == 'medir':
        print(json.dumps(medir(os.path.abspath(a.codigo), os.path.abspath(a.seed), a.rapido)))
    else:
        sys.exit(versus(a.ref, a.rondas, a.rapido, a.umbral))


if __name__ == '__main__':
    main()
