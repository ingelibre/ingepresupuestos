# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Dos campos pedidos desde España.

#63 — Administrador de la obra en los datos del proyecto (el cliente no
      siempre administra la obra) y filtro por él en el Dashboard.
#60 — Proveedor de cada insumo, para separar las compras: columna y filtro en
      el Catálogo y en la pestaña Insumos, y en los reportes de insumos.

La regla de los dos: quien no los usa no ve nada distinto. Sin proveedores,
la Relación de Insumos (PDF y Excel) sale igual que antes; sin administrador,
la portada tampoco cambia.

Usa una copia temporal del seed, nunca la BD activa.
"""
import io
import json
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QMainWindow       # noqa: E402

_app = QApplication.instance() or QApplication([])

import core.database as d                                     # noqa: E402
from models.usuario import Usuario                            # noqa: E402

PID = 397
SEED = os.path.join(os.path.dirname(__file__), '..', 'presupuestos_seed.db')
_VIVAS = []


@pytest.fixture(autouse=True)
def bd(tmp_path, monkeypatch):
    db = tmp_path / 'p.db'
    shutil.copy(SEED, db)
    monkeypatch.setattr(d, 'DB_PATH', str(db))
    d.init_db()
    sql("UPDATE proyectos SET estado='elaboracion' WHERE id=?", PID)
    sql("INSERT OR IGNORE INTO usuarios (id,nombre,username,email,password_hash,"
        "rol) VALUES (1,'t','t','t@x','h','admin')")
    yield db


def sql(q, *p):
    conn = d.get_db()
    r = [dict(x) for x in conn.execute(q, p).fetchall()]
    conn.commit()
    conn.close()
    return r


def _admin():
    return Usuario(id=1, nombre="t", rol="admin")


def _recursos_del_proyecto(n=2) -> list[int]:
    return [r['recurso_id'] for r in sql(
        "SELECT DISTINCT ai.recurso_id FROM acu_items ai JOIN partidas p "
        "ON p.id=ai.partida_id WHERE p.proyecto_id=? AND ai.sub_partida_id IS NULL "
        "ORDER BY ai.recurso_id LIMIT ?", PID, n)]


# ══ #63 Administrador de la obra ═════════════════════════════════════════════

def test_la_columna_administrador_existe_y_arranca_vacia():
    cols = {r['name'] for r in sql("PRAGMA table_info(proyectos)")}
    assert 'administrador' in cols
    assert sql("SELECT administrador FROM proyectos WHERE id=?", PID)[0]['administrador'] == ''


def test_el_formulario_del_proyecto_guarda_y_carga_el_administrador():
    from views.nuevo_proyecto_view import NuevoProyectoView
    v = NuevoProyectoView(_admin())
    _VIVAS.append(v)
    v.limpiar()
    v.inp_nombre.setPlainText("Obra con administrador")
    v.inp_admin.setText("  Gestiones Ibéricas SL ")
    creados = []
    v.proyecto_creado.connect(creados.append)
    v._crear()
    assert creados
    pid = creados[0]
    assert sql("SELECT administrador FROM proyectos WHERE id=?", pid)[0][
        'administrador'] == "Gestiones Ibéricas SL"

    e = NuevoProyectoView(_admin(), proyecto_id=pid)
    _VIVAS.append(e)
    assert e.inp_admin.text() == "Gestiones Ibéricas SL"
    e.inp_admin.setText("Otra SL")
    e._crear()
    assert sql("SELECT administrador FROM proyectos WHERE id=?", pid)[0][
        'administrador'] == "Otra SL"


def _dash():
    from views.dashboard_view import DashboardView
    win = QMainWindow()
    dv = DashboardView(_admin())
    win.setCentralWidget(dv)
    _VIVAS.extend([win, dv])
    dv.cargar_proyectos()
    return dv


def test_el_dashboard_filtra_por_administrador_solo_si_alguien_lo_usa():
    from views.dashboard_view import _SIN_ADMIN
    dv = _dash()
    assert dv.cmb_admin.isHidden()
    total = len(dv._rows_cache)

    otro = sql("SELECT id FROM proyectos WHERE id != ? ORDER BY id LIMIT 1", PID)[0]['id']
    sql("UPDATE proyectos SET administrador='Ana' WHERE id IN (?, ?)", PID, otro)
    dv.cargar_proyectos()
    assert not dv.cmb_admin.isHidden()
    assert [d_ for _l, d_ in dv.cmb_admin._options] == ['Ana', _SIN_ADMIN]

    dv.cmb_admin._select('Ana', 1)
    assert {r['id'] for r in dv._rows_cache} == {PID, otro}
    dv.cmb_admin._select(_SIN_ADMIN, 2)
    assert len(dv._rows_cache) == total - 2
    dv.cmb_admin._select(None, 0)
    assert len(dv._rows_cache) == total

    # La búsqueda también lo encuentra.
    dv.inp_buscar.setText("ana")
    assert {r['id'] for r in dv._rows_cache} >= {PID, otro}


def test_la_portada_lleva_el_administrador_solo_si_lo_hay():
    from pypdf import PdfReader
    from core.pdf_reports import generar_pdf

    def portada():
        buf = generar_pdf('insumos', PID, with_cover=True)
        return " ".join(PdfReader(io.BytesIO(buf.getvalue())).pages[0].extract_text().split())

    assert 'Administrador' not in portada()
    sql("UPDATE proyectos SET administrador='Gestiones Ibéricas SL' WHERE id=?", PID)
    txt = portada()
    assert 'Administrador' in txt and 'Gestiones Ibéricas SL' in txt


def test_viaja_al_exportar_e_importar_el_proyecto_db(tmp_path):
    from core.exporter import exportar_proyecto_db
    from core.ingepresupuestos_db_importer import importar_proyecto_db_directo
    sql("UPDATE proyectos SET administrador='Ana' WHERE id=?", PID)
    ruta = str(tmp_path / 'obra.db')
    exportar_proyecto_db(PID, ruta)
    nuevo = importar_proyecto_db_directo(ruta, PID)
    assert nuevo != PID
    assert sql("SELECT administrador FROM proyectos WHERE id=?", nuevo)[0][
        'administrador'] == 'Ana'


def test_importar_db_no_confunde_insumos_con_el_mismo_codigo(tmp_path):
    """En otra instalación el mismo código suele ser OTRO insumo: los que
    crea el usuario salen de un correlativo por índice INEI. Importar un
    .db no debe poner ese otro insumo en el ACU (antes, un aditivo MAT gal
    llegaba como un operador MO hh, con otro PU)."""
    from core.exporter import exportar_proyecto_db
    from core.ingepresupuestos_db_importer import importar_proyecto_db_directo
    part = sql("SELECT id FROM partidas WHERE proyecto_id=? AND es_titulo=0"
               " ORDER BY item LIMIT 1", PID)[0]['id']
    conn = d.get_db()
    rid = conn.execute("INSERT INTO recursos (codigo, descripcion, tipo, unidad,"
                       " precio, indice_inei) VALUES ('4799999','ZZ ADITIVO','MAT',"
                       "'gal',50,'47')").lastrowid
    conn.execute("INSERT INTO acu_items (partida_id, recurso_id, cantidad, precio)"
                 " VALUES (?,?,0.5,50)", (part, rid))
    d._recalcular_pu(conn, part)
    conn.commit()
    conn.close()
    ruta = str(tmp_path / 'obra.db')
    exportar_proyecto_db(PID, ruta)
    # «La otra instalación»: ese código es otro insumo.
    sql("UPDATE recursos SET descripcion='ZZ OPERADOR DE GRUA', tipo='MO',"
        " unidad='hh' WHERE id=?", rid)
    nuevo = importar_proyecto_db_directo(ruta, PID)
    filas = sql("SELECT r.descripcion, r.tipo, r.unidad FROM acu_items ai"
                " JOIN recursos r ON r.id=ai.recurso_id JOIN partidas p ON"
                " p.id=ai.partida_id WHERE p.proyecto_id=? AND r.descripcion"
                " LIKE 'ZZ %'", nuevo)
    assert [tuple(f.values()) for f in filas] == [('ZZ ADITIVO', 'MAT', 'gal')]
    conn = d.get_db()
    try:
        assert d.partidas_pu_inconsistente(conn, nuevo) == []
    finally:
        conn.close()


def test_viaja_al_convertir_un_sub_presupuesto_en_proyecto():
    from views.proyecto_view import ProyectoView
    sql("UPDATE proyectos SET administrador='Ana' WHERE id=?", PID)
    win = QMainWindow()
    v = ProyectoView(PID, _admin())
    win.setCentralWidget(v)
    _VIVAS.extend([win, v])
    nuevo, _n = v._crear_proyecto_desde_subppto(None, 'Principal', 'Copia')
    assert sql("SELECT administrador FROM proyectos WHERE id=?", nuevo)[0][
        'administrador'] == 'Ana'


def test_la_api_de_complementos_trae_el_administrador():
    from ingepresupuestos import api
    from core.complementos.contexto import presupuesto
    assert api.API_VERSION >= 3
    assert presupuesto(PID, _admin()).administrador == ''
    sql("UPDATE proyectos SET administrador=' Ana ' WHERE id=?", PID)
    assert presupuesto(PID, _admin()).administrador == 'Ana'


def test_mcp_lee_y_cambia_el_administrador(tmp_path):
    from core import mcp_deshacer
    from core.mcp_operaciones import Operaciones
    ops = Operaciones(Usuario(id=1, rol='admin'), mcp_deshacer.Pila(tmp_path / 'pila'))
    assert ops.project_info(PID)['site_manager'] == ''
    ops.update_project(PID, site_manager='Ana')
    assert ops.project_info(PID)['site_manager'] == 'Ana'
    assert any(p['site_manager'] == 'Ana'
               for p in ops.list_projects()['projects'])


# ══ #60 Proveedor del insumo ═════════════════════════════════════════════════

def test_la_columna_proveedor_existe_y_arranca_vacia():
    cols = {r['name'] for r in sql("PRAGMA table_info(recursos)")}
    assert 'proveedor' in cols
    assert not sql("SELECT 1 FROM recursos WHERE COALESCE(proveedor,'') != ''")


def test_anotar_proveedores():
    rid = _recursos_del_proyecto(1)[0]
    conn = d.get_db()
    ins = d.get_insumos_proyecto(conn, PID)
    assert d.anotar_proveedores(conn, ins) is False
    assert all(i['proveedor'] == '' for i in ins)
    conn.execute("UPDATE recursos SET proveedor=' Ferretería Sol ' WHERE id=?", (rid,))
    ins = d.get_insumos_proyecto(conn, PID)
    assert d.anotar_proveedores(conn, ins) is True
    assert {i['proveedor'] for i in ins if i['recurso_id'] == rid} == {'Ferretería Sol'}
    assert d.proveedores_existentes(conn) == ['Ferretería Sol']
    conn.close()


def test_formulario_del_catalogo_guarda_el_proveedor():
    from views.recursos_view import RecursoFormDialog
    rid = _recursos_del_proyecto(1)[0]
    r = sql("SELECT * FROM recursos WHERE id=?", rid)[0]
    dlg = RecursoFormDialog(None, recurso=r)
    assert dlg.inp_proveedor.text() == ''
    dlg.inp_proveedor.setText(' Ferretería Sol ')
    dlg._aceptar()
    assert sql("SELECT proveedor FROM recursos WHERE id=?", rid)[0]['proveedor'] == 'Ferretería Sol'
    dlg2 = RecursoFormDialog(None, recurso=sql("SELECT * FROM recursos WHERE id=?", rid)[0])
    assert dlg2.inp_proveedor.text() == 'Ferretería Sol'


def test_catalogo_columna_y_filtro_solo_con_proveedores():
    from views.recursos_view import RecursosView, _COL_PROV, _SIN_PROVEEDOR
    v = RecursosView()
    _VIVAS.append(v)
    assert v.tbl.isColumnHidden(_COL_PROV) and v.cmb_prov.isHidden()
    n_todos = v.tbl.rowCount()

    a, b = _recursos_del_proyecto(2)
    sql("UPDATE recursos SET proveedor='Ferretería Sol' WHERE id=?", a)
    sql("UPDATE recursos SET proveedor='Aceros Norte' WHERE id=?", b)
    v.cargar()
    assert not v.tbl.isColumnHidden(_COL_PROV) and not v.cmb_prov.isHidden()
    assert [v.cmb_prov.itemData(i) for i in range(v.cmb_prov.count())] == [
        '', 'Aceros Norte', 'Ferretería Sol', _SIN_PROVEEDOR]
    v.cmb_prov.setCurrentIndex(v.cmb_prov.findData('Ferretería Sol'))
    assert [v._rid_at(r) for r in range(v.tbl.rowCount())] == [a]
    assert v.tbl.item(0, _COL_PROV).text() == 'Ferretería Sol'
    v.cmb_prov.setCurrentIndex(v.cmb_prov.findData(_SIN_PROVEEDOR))
    assert v.tbl.rowCount() == n_todos - 2
    v._limpiar_filtros()
    assert v.tbl.rowCount() == n_todos
    # La búsqueda también mira el proveedor.
    v.inp_q.setText('aceros norte')
    v.cargar()
    assert b in [v._rid_at(r) for r in range(v.tbl.rowCount())]


def _vista_proyecto():
    from views.proyecto_view import ProyectoView
    win = QMainWindow()
    v = ProyectoView(PID, _admin())
    win.setCentralWidget(v)
    _VIVAS.extend([win, v])
    v._completar_panel_tabs()
    v._cargar_datos_inicial()
    _app.processEvents()
    return v


def test_pestana_insumos_columna_y_filtro_solo_con_proveedores():
    from views.proyecto_view import _COL_PROV_INS, _SIN_PROVEEDOR
    v = _vista_proyecto()
    v.cargar_insumos(None)
    assert v.tbl_ins.isColumnHidden(_COL_PROV_INS) and v.cmb_prov_ins.isHidden()
    n = v.tbl_ins.rowCount()

    a = _recursos_del_proyecto(1)[0]
    sql("UPDATE recursos SET proveedor='Ferretería Sol' WHERE id=?", a)
    v.cargar_insumos(None)
    assert not v.tbl_ins.isColumnHidden(_COL_PROV_INS)
    assert not v.cmb_prov_ins.isHidden()
    assert v.tbl_ins.horizontalHeaderItem(_COL_PROV_INS).text() == 'Proveedor'
    v.cmb_prov_ins.setCurrentIndex(v.cmb_prov_ins.findData('Ferretería Sol'))
    filas = v.tbl_ins.rowCount()
    assert filas >= 1
    assert {v.tbl_ins.item(r, _COL_PROV_INS).text() for r in range(filas)} == {'Ferretería Sol'}
    v.cmb_prov_ins.setCurrentIndex(v.cmb_prov_ins.findData(_SIN_PROVEEDOR))
    assert v.tbl_ins.rowCount() == n - filas
    v.cmb_prov_ins.setCurrentIndex(0)
    assert v.tbl_ins.rowCount() == n


def test_un_proveedor_de_nombre_largo_no_ensancha_el_panel():
    """El filtro tomaba el ancho del proveedor más largo: con nombres como
    «Distribuidora Ñañez Hermanos E.I.R.L.» el panel de Insumos crecía y,
    con el ACU a la derecha (1366×768), el árbol perdía la columna Parcial."""
    v = _vista_proyecto()
    a, b = _recursos_del_proyecto(2)
    sql("UPDATE recursos SET proveedor='Sol' WHERE id=?", a)
    v.cargar_insumos(None)
    corto = v.cmb_prov_ins.minimumSizeHint().width()
    sql("UPDATE recursos SET proveedor=? WHERE id=?",
        "Distribuidora de Materiales de Construcción Ñañez Hermanos E.I.R.L.", b)
    v.cargar_insumos(None)
    assert v.cmb_prov_ins.minimumSizeHint().width() == corto
    assert v.cmb_prov_ins.sizeHint().width() <= 260
    # Y el rótulo con el nombre de la partida se elide en vez de exigir su
    # ancho entero: la barra entera cabe en el panel de 1366×768 (~615 px).
    part = sql("SELECT p.id FROM partidas p JOIN acu_items ai ON ai.partida_id=p.id"
               " WHERE p.proyecto_id=? AND ai.recurso_id=? LIMIT 1", PID, b)[0]['id']
    sql("UPDATE partidas SET descripcion=? WHERE id=?",
        "NIPLE ROSCADO AMBOS LADOS DE FºGº DE 2\"X0.10M — SECTOR COCINA Y LAVANDERÍA", part)
    v.cargar_insumos(part)
    barra = v.lbl_ins_titulo.parentWidget()
    assert barra.minimumSizeHint().width() <= 560, barra.minimumSizeHint().width()


def test_reporte_pdf_de_insumos_sin_proveedores_no_cambia():
    from core.pdf_reports import _html_insumos
    proy = sql("SELECT * FROM proyectos WHERE id=?", PID)[0]
    antes = _html_insumos(PID, proy)
    assert 'Insumos por Proveedor' not in antes
    a, b = _recursos_del_proyecto(2)
    sql("UPDATE recursos SET proveedor='Ferretería Sol' WHERE id=?", a)
    con = _html_insumos(PID, proy)
    assert 'Insumos por Proveedor' in con and 'Ferretería Sol' in con
    assert 'Sin proveedor' in con
    # Lo de siempre queda intacto: la sección se agrega al final.
    assert con.startswith(antes)
    sql("UPDATE recursos SET proveedor='' WHERE id=?", a)
    assert _html_insumos(PID, proy) == antes


@pytest.mark.parametrize('n_prov', [8, 11])
def test_pdf_ningun_proveedor_queda_solo_al_pie(tmp_path, n_prov):
    """La fila de cada proveedor (nombre, subtotal y %) va con su primer
    insumo, como un título: sin la marca de título quedaba sola al pie de la
    hoja y su % pasaba a la siguiente, debajo de la cabecera repetida. Con 8
    y 11 proveedores en el seed le pasaba a «Sin proveedor» y a uno de ellos."""
    from pypdf import PdfReader
    from core.pdf_reports import generar_pdf_archivo
    nombres = [f"Proveedor número {j}" for j in range(n_prov)]
    rec = [r['recurso_id'] for r in sql(
        "SELECT DISTINCT ai.recurso_id FROM acu_items ai JOIN partidas p"
        " ON p.id=ai.partida_id WHERE p.proyecto_id=? ORDER BY ai.recurso_id", PID)]
    for i, r in enumerate(rec):
        if i % 3:
            sql("UPDATE recursos SET proveedor=? WHERE id=?", nombres[i % n_prov], r)
    ruta = str(tmp_path / 'ins.pdf')
    generar_pdf_archivo('insumos', PID, ruta, with_cover=False)
    vistos = set()
    for pg in PdfReader(ruta).pages:
        lineas = [' '.join(x.split()) for x in pg.extract_text().splitlines() if x.strip()]
        fin = next((j for j, x in enumerate(lineas) if x.startswith('Cliente')), len(lineas))
        cuerpo = lineas[:fin]

        # La fila del proveedor puede salir sola en su línea o, según cómo
        # el lector junte las celdas (en Windows las junta), seguida de su
        # subtotal y su %: «Sin proveedor S/ 1,234.56 12.3%».
        def es_fila(x, n):
            return x == n or x.startswith(n + ' ')
        vistos.update(n for n in nombres + ['Sin proveedor']
                      if any(es_fila(x, n) for x in cuerpo))
        for n in nombres + ['Sin proveedor']:
            assert not any(es_fila(x, n) for x in cuerpo[-2:]), \
                f"«{n}» quedó solo al pie: {cuerpo[-3:]}"
    assert "Sin proveedor" in vistos and len(vistos) == n_prov + 1


def test_reporte_excel_de_insumos_columna_proveedor_solo_si_hay():
    import openpyxl
    from core.exporter import exportar_insumos

    def hoja():
        return openpyxl.load_workbook(exportar_insumos(PID)).active

    def valores(ws):
        return [[c.value for c in fila] for fila in ws.iter_rows()]

    ws0 = hoja()
    assert ws0.max_column == 7
    v0 = valores(ws0)
    assert 'Proveedor' not in {x for f in v0 for x in f}

    a = _recursos_del_proyecto(1)[0]
    sql("UPDATE recursos SET proveedor='Ferretería Sol' WHERE id=?", a)
    ws1 = hoja()
    assert ws1.max_column == 8
    plano = [x for f in valores(ws1) for x in f]
    assert 'Proveedor' in plano and 'Ferretería Sol' in plano

    sql("UPDATE recursos SET proveedor='' WHERE id=?", a)
    assert valores(hoja()) == v0


def test_json_del_catalogo_lleva_el_proveedor(tmp_path):
    from core.catalogos_json import exportar_recursos_json, importar_recursos_json
    a = _recursos_del_proyecto(1)[0]
    cod = sql("SELECT codigo FROM recursos WHERE id=?", a)[0]['codigo']
    ruta = tmp_path / 'c.json'
    exportar_recursos_json(str(ruta))
    assert all('proveedor' not in r for r in json.loads(ruta.read_text(encoding="utf-8"))['recursos'])

    sql("UPDATE recursos SET proveedor='Ferretería Sol' WHERE id=?", a)
    exportar_recursos_json(str(ruta), filtro_ids=[a])
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    assert datos['recursos'][0]['proveedor'] == 'Ferretería Sol'

    sql("UPDATE recursos SET proveedor='' WHERE id=?", a)
    importar_recursos_json(str(ruta), modo='merge')
    assert sql("SELECT proveedor FROM recursos WHERE codigo=?", cod)[0]['proveedor'] == 'Ferretería Sol'

    # Un JSON sin la clave (de antes) no borra el proveedor.
    del datos['recursos'][0]['proveedor']
    ruta.write_text(json.dumps(datos))
    importar_recursos_json(str(ruta), modo='merge')
    assert sql("SELECT proveedor FROM recursos WHERE codigo=?", cod)[0]['proveedor'] == 'Ferretería Sol'


def test_importar_excel_reconoce_la_columna_proveedor():
    from core import importar_excel_insumos as imp
    for titulo in ('Proveedor', 'Fornecedor', 'Supplier'):
        cab = ['Código', 'Descripción', 'Unidad', 'Precio', titulo]
        assert imp.auto_asignar(cab, [])['proveedor'] == 4
    filas = [['Código', 'Descripción', 'Unidad', 'Precio', 'Proveedor'],
             ['ZZ-001', 'Cemento gris', 'bls', 30.5, 'Ferretería Sol'],
             ['ZZ-002', 'Arena fina', 'm3', 55, '']]
    op = imp.configuracion_inicial(filas, 'Hoja1', impuesto_pct=18.0)
    op.tipo_fijo = 'MAT'
    insumos, omitidos = imp.preparar_insumos(filas, op)
    assert not omitidos
    assert [i.proveedor for i in insumos] == ['Ferretería Sol', '']
    imp.importar_insumos(insumos)
    assert sql("SELECT proveedor FROM recursos WHERE codigo='ZZ-001'")[0]['proveedor'] == 'Ferretería Sol'
    assert sql("SELECT proveedor FROM recursos WHERE codigo='ZZ-002'")[0]['proveedor'] == ''
    # Al actualizar, una celda vacía no borra el proveedor que ya tenía.
    filas[1][4] = ''
    insumos, _ = imp.preparar_insumos(filas, op)
    imp.importar_insumos(insumos)
    assert sql("SELECT proveedor FROM recursos WHERE codigo='ZZ-001'")[0]['proveedor'] == 'Ferretería Sol'
