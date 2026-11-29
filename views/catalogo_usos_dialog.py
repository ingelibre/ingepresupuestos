# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Ventanas de «¿Dónde se usa?», «Reemplazar por…», el gestor de unidades
y «Empezar con base limpia» (issues #70 y #55).

La lógica vive en `core/catalogo_usos.py`; aquí solo se muestra y se
confirma. Todo se abre desde el catálogo de insumos, la biblioteca de CU y
Configuración ▸ Catálogos y datos (`tarjeta_catalogos`), que es el sitio
único desde donde se llega a cada lista.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from core import catalogo_usos as CU
from core.database import get_db
from utils.i18n import N_, tr
from utils.theme import BTN_PRIMARY_SS, C

_NOTA_SS = f"color:{C.text_secondary}; font-size:12px; background:transparent; border:none;"
_AVISO_SS = (f"color:{C.error_dark}; font-size:12px; background:{C.error_soft};"
             " border-radius:6px; padding:6px 10px;")

_DONDE = {
    'proyecto':   N_("Partida"),
    'pie':        N_("Gastos generales"),
    'biblioteca': N_("Biblioteca"),
    'insumo':     N_("Insumo"),
    'documento':  N_("Documento de obra"),
}
_DOCS = {'almacen': N_("Almacén"), 'parte': N_("Parte diario"),
         'requerimiento': N_("Requerimiento")}


def _tabla(columnas: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(columnas))
    t.setHorizontalHeaderLabels(columnas)
    t.verticalHeader().setVisible(False)
    t.setAlternatingRowColors(True)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    return t


def _celda(texto, dato=None, derecha=False) -> QTableWidgetItem:
    it = QTableWidgetItem(str(texto))
    if dato is not None:
        it.setData(Qt.UserRole, dato)
    if derecha:
        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return it


def _ventana_principal(widget=None):
    """La MainWindow (la que sabe abrir proyectos), venga de donde venga."""
    w = widget.window() if widget is not None else None
    while w is not None and not hasattr(w, '_abrir_proyecto'):
        p = w.parentWidget()
        w = p.window() if p is not None else None
    if w is not None:
        return w
    return next((x for x in QApplication.topLevelWidgets()
                 if hasattr(x, '_abrir_proyecto')), None)


def ir_a_partida(widget, proyecto_id: int, partida_id: int | None = None,
                 pie: bool = False) -> bool:
    """Abre el proyecto y, cuando su árbol está armado, selecciona la partida
    (la vista se construye en dos etapas, así que se espera a que aparezca).
    Devuelve False si no hay ventana principal a la que pedírselo."""
    mw = _ventana_principal(widget)
    if mw is None or not proyecto_id:
        return False
    mw._abrir_proyecto(int(proyecto_id))
    nombre = f"proyecto_{int(proyecto_id)}"
    intentos = [0]

    def _vista():
        return next((mw.stack.widget(i) for i in range(mw.stack.count())
                     if mw.stack.widget(i).property("vista_nombre") == nombre), None)

    def _seleccionar():
        vista = _vista()
        if vista is None:
            return
        if pie:
            if hasattr(vista, '_ir_pie'):
                vista._ir_pie()
            return
        it = getattr(vista, '_id_to_item', {}).get(partida_id)
        if it is None:                   # sub-partida u oculta: basta el proyecto
            return
        it.setHidden(False)
        padre = it.parent()
        while padre is not None:
            padre.setHidden(False)
            padre.setExpanded(True)
            padre = padre.parent()
        vista.tree.setCurrentItem(it)            # con señales: carga su ACU
        vista.tree.scrollToItem(it, QAbstractItemView.PositionAtCenter)
        vista.tree.setFocus()

    def _esperar():
        # La vista se arma en dos etapas (árbol y luego paneles): se espera al
        # árbol y se deja un respiro para que terminen los paneles.
        vista = _vista()
        if vista is not None and getattr(vista, '_id_to_item', None):
            QTimer.singleShot(300, _seleccionar)
            return
        intentos[0] += 1
        if intentos[0] < 60:
            QTimer.singleShot(150, _esperar)
    if not (partida_id or pie):
        return True
    QTimer.singleShot(0, _esperar)
    return True


# ── ¿Dónde se usa? ───────────────────────────────────────────────────────────
def _cuenta(n: int, uno: str, varios: str) -> str:
    return (tr(uno) if n == 1 else tr(varios)).format(n=n)


def resumen_usos(filas: list[dict], lineas_de_acu: bool = False) -> str:
    """Qué se contó, por clase: no es lo mismo una línea de ACU que una
    partida ni que un análisis de la biblioteca.

    Antes se decía «{n} referencias en {p} proyectos» con n = filas de la
    tabla: ARENA FINA M3 daba «620 referencias en 2 proyectos» (75 partidas
    + 545 análisis de la biblioteca, que no son de ningún proyecto) mientras
    la columna «Usos» del catálogo decía 75 (líneas de ACU de proyectos).
    Con `lineas_de_acu` (un insumo) `n` de cada fila son líneas y se dicen."""
    if not filas:
        return tr("No se usa en ningún sitio.")
    de = {}
    for f in filas:
        de.setdefault(f['donde'], []).append(f)
    trozos = []
    partidas = de.get('proyecto', [])
    if partidas:
        txt_part = _cuenta(len(partidas), "{n} partida", "{n} partidas")
        txt_proy = _cuenta(len({f['proyecto_id'] for f in partidas}),
                           "{n} proyecto", "{n} proyectos")
        if lineas_de_acu:
            trozos.append(tr("{lineas} en {partidas} de {proyectos}").format(
                lineas=_cuenta(sum(f['n'] for f in partidas),
                               "{n} línea de ACU", "{n} líneas de ACU"),
                partidas=txt_part, proyectos=txt_proy))
        else:
            trozos.append(tr("{partidas} de {proyectos}").format(
                partidas=txt_part, proyectos=txt_proy))
    if de.get('pie'):
        trozos.append(_cuenta(len(de['pie']), "{n} gasto general",
                              "{n} gastos generales"))
    if de.get('biblioteca'):
        bib = de['biblioteca']
        txt_bib = _cuenta(len(bib), "{n} análisis de la biblioteca",
                          "{n} análisis de la biblioteca")
        if lineas_de_acu and sum(f['n'] for f in bib) != len(bib):
            txt_bib = tr("{lineas} en {analisis}").format(
                lineas=_cuenta(sum(f['n'] for f in bib), "{n} línea",
                               "{n} líneas"), analisis=txt_bib)
        trozos.append(txt_bib)
    if de.get('insumo'):
        trozos.append(_cuenta(len(de['insumo']), "{n} insumo", "{n} insumos"))
    if de.get('documento'):
        trozos.append(_cuenta(sum(f['n'] for f in de['documento']),
                              "{n} línea en documentos de obra",
                              "{n} líneas en documentos de obra"))
    return " · ".join(trozos) + "."


class DondeSeUsaDialog(QDialog):
    """Lista proyecto → partida (o CU, insumo…) de una cosa del catálogo.
    Doble clic en una partida la abre en su proyecto."""

    def __init__(self, parent, titulo: str, filas: list[dict], nota: str = '',
                 lineas_de_acu: bool = False):
        super().__init__(parent)
        self.setWindowTitle(tr("¿Dónde se usa?"))
        self.setWindowModality(Qt.WindowModal)
        self.resize(760, 460)
        self.filas = filas
        vl = QVBoxLayout(self)
        vl.setContentsMargins(18, 16, 18, 16)
        vl.setSpacing(10)
        lbl = QLabel(titulo)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"color:{C.text}; font-size:13px; font-weight:700;")
        vl.addWidget(lbl)
        resumen = resumen_usos(filas, lineas_de_acu)
        info = QLabel(resumen + (f"  {nota}" if nota else ''))
        info.setWordWrap(True)
        info.setStyleSheet(_NOTA_SS)
        vl.addWidget(info)

        self.tbl = _tabla([tr("Dónde"), tr("Proyecto"), tr("Ítem"),
                           tr("Descripción"), tr("Líneas")])
        self.tbl.setRowCount(len(filas))
        for r, f in enumerate(filas):
            donde = tr(_DONDE.get(f['donde'], f['donde']))
            if f.get('subpartida'):
                donde = tr("Sub-partida")
            proyecto = f['proyecto'] or ''
            if f['proyecto_id'] and not f['editable'] and f['donde'] != 'documento':
                proyecto += "  " + tr("(cerrado)")
            item = f['item']
            if f['donde'] == 'documento':
                item = tr(_DOCS.get(item, item))
            self.tbl.setItem(r, 0, _celda(donde, r))
            self.tbl.setItem(r, 1, _celda(proyecto))
            self.tbl.setItem(r, 2, _celda(item))
            self.tbl.setItem(r, 3, _celda(f['descripcion']))
            self.tbl.setItem(r, 4, _celda(f['n'], derecha=True))
            if self._navegable(f):
                for c in range(5):
                    self.tbl.item(r, c).setToolTip(tr("Doble clic: abrir en el proyecto"))
        h = self.tbl.horizontalHeader()
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl.cellDoubleClicked.connect(self._abrir)
        vl.addWidget(self.tbl, 1)

        hl = QHBoxLayout()
        hl.addStretch()
        self.btn_ir = QPushButton(tr("Ir a la partida"))
        self.btn_ir.clicked.connect(lambda: self._abrir(self.tbl.currentRow(), 0))
        hl.addWidget(self.btn_ir)
        b = QPushButton(tr("Cerrar"))
        b.clicked.connect(self.accept)
        hl.addWidget(b)
        vl.addLayout(hl)
        self.tbl.currentCellChanged.connect(lambda *_: self._sel())
        self._sel()

    @staticmethod
    def _navegable(f) -> bool:
        return bool(f['proyecto_id']) and f['donde'] in ('proyecto', 'pie')

    def _sel(self):
        r = self.tbl.currentRow()
        self.btn_ir.setEnabled(0 <= r < len(self.filas) and self._navegable(self.filas[r]))

    def _abrir(self, row: int, _col: int = 0):
        if not (0 <= row < len(self.filas)):
            return
        f = self.filas[row]
        if not self._navegable(f):
            return
        if ir_a_partida(self.parent() or self, f['proyecto_id'], f['partida_id'],
                        pie=f['donde'] == 'pie'):
            self.accept()


def donde_se_usa_recurso(parent, recurso_id: int) -> DondeSeUsaDialog:
    conn = get_db()
    r = conn.execute("SELECT codigo, descripcion, unidad FROM recursos WHERE id=?",
                     (recurso_id,)).fetchone()
    filas = CU.usos_recurso(conn, recurso_id)
    conn.close()
    titulo = f"{r['codigo'] or ''}  {r['descripcion']}  ({r['unidad'] or ''})" if r else ''
    return DondeSeUsaDialog(parent, titulo, filas, lineas_de_acu=True)


def donde_se_usa_unidad(parent, unidad: str) -> DondeSeUsaDialog:
    conn = get_db()
    filas = CU.usos_unidad(conn, unidad)
    conn.close()
    return DondeSeUsaDialog(parent, tr("Unidad «{u}»").format(u=unidad), filas)


def donde_se_usa_cu(parent, cu_id: int) -> DondeSeUsaDialog:
    conn = get_db()
    r = conn.execute("SELECT descripcion, unidad FROM biblioteca_cu WHERE id=?",
                     (cu_id,)).fetchone()
    filas = CU.usos_cu(conn, cu_id)
    conn.close()
    titulo = f"{r['descripcion']}  ({r['unidad'] or ''})" if r else ''
    return DondeSeUsaDialog(
        parent, titulo, filas,
        tr("Son las partidas con la misma descripción y unidad: al insertarse en un "
           "proyecto el CU se copia, así que borrarlo de la biblioteca no las cambia."))


# ── Reemplazar un insumo por otro ────────────────────────────────────────────
class ReemplazarRecursoDialog(QDialog):
    """Elige el insumo que ocupará el lugar de otro en todos los ACU."""

    def __init__(self, parent, recurso_id: int):
        super().__init__(parent)
        self.setWindowTitle(tr("Reemplazar insumo"))
        self.setWindowModality(Qt.WindowModal)
        self.resize(720, 500)
        self.viejo = recurso_id
        self.resultado: dict | None = None
        conn = get_db()
        self._v = dict(conn.execute(
            "SELECT id, codigo, descripcion, tipo, unidad, precio FROM recursos WHERE id=?",
            (recurso_id,)).fetchone())
        usos = CU.usos_recurso(conn, recurso_id)
        conn.close()
        vl = QVBoxLayout(self)
        vl.setContentsMargins(18, 16, 18, 16)
        vl.setSpacing(10)
        n_p = sum(u['n'] for u in usos if u['donde'] == 'proyecto' and u['editable'])
        n_b = sum(u['n'] for u in usos if u['donde'] == 'proyecto' and not u['editable'])
        n_c = sum(1 for u in usos if u['donde'] == 'biblioteca')
        t = QLabel(tr("Reemplazar «{d}» ({u}) en {p} líneas de ACU y {c} CU de la biblioteca "
                      "por:").format(d=self._v['descripcion'], u=self._v['unidad'] or '',
                                     p=n_p, c=n_c))
        t.setWordWrap(True)
        t.setStyleSheet(f"color:{C.text}; font-size:12px;")
        vl.addWidget(t)
        if n_b:
            b = QLabel(tr("{n} líneas están en presupuestos cerrados (revisión, aprobado o "
                          "ejecutado): esas no se cambian y el insumo no se borrará.").format(n=n_b))
            b.setWordWrap(True)
            b.setStyleSheet(_NOTA_SS)
            vl.addWidget(b)

        self.inp = QLineEdit()
        self.inp.setPlaceholderText(tr("Buscar por descripción o código…"))
        self.inp.setClearButtonEnabled(True)
        self._t = QTimer(self, singleShot=True, interval=200, timeout=self._buscar)
        self.inp.textChanged.connect(lambda _: self._t.start())
        vl.addWidget(self.inp)
        self.tbl = _tabla([tr("Código"), tr("Tipo"), tr("Descripción"), tr("Unidad"),
                           tr("Precio")])
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl.currentCellChanged.connect(lambda *_: self._sel())
        self.tbl.cellDoubleClicked.connect(lambda *_: self._aplicar())
        vl.addWidget(self.tbl, 1)
        self.lbl_aviso = QLabel("")
        self.lbl_aviso.setWordWrap(True)
        self.lbl_aviso.setStyleSheet(_AVISO_SS)
        self.lbl_aviso.hide()
        vl.addWidget(self.lbl_aviso)
        hl = QHBoxLayout()
        hl.addStretch()
        b_no = QPushButton(tr("Cancelar"))
        b_no.clicked.connect(self.reject)
        hl.addWidget(b_no)
        self.btn_ok = QPushButton(tr("Reemplazar"))
        self.btn_ok.setStyleSheet(BTN_PRIMARY_SS)
        self.btn_ok.clicked.connect(self._aplicar)
        hl.addWidget(self.btn_ok)
        vl.addLayout(hl)
        self.inp.setText(self._v['descripcion'].split()[0] if self._v['descripcion'] else '')
        self._buscar()

    def _buscar(self):
        from utils.formatting import fmt_num, norm_busqueda
        q = norm_busqueda(self.inp.text().strip())
        conn = get_db()
        conn.create_function("_norm", 1, norm_busqueda)
        sql = ("SELECT id, codigo, tipo, descripcion, unidad, precio FROM recursos"
               " WHERE id<>? AND COALESCE(codigo,'')<>'SUBPARTIDA'")
        params = [self.viejo]
        if q:
            sql += " AND (_norm(descripcion) LIKE ? OR _norm(codigo) LIKE ?)"
            params += [f"%{q}%", f"%{q}%"]
        # Primero los del mismo tipo: casi siempre es lo que se busca.
        sql += " ORDER BY (tipo<>?), descripcion LIMIT 300"
        params.append(self._v['tipo'])
        rows = conn.execute(sql, params).fetchall()
        conn.close()
        self.tbl.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.tbl.setItem(i, 0, _celda(r['codigo'] or '', r['id']))
            self.tbl.setItem(i, 1, _celda(r['tipo'] or ''))
            self.tbl.setItem(i, 2, _celda(r['descripcion'] or ''))
            self.tbl.setItem(i, 3, _celda(r['unidad'] or ''))
            self.tbl.setItem(i, 4, _celda(fmt_num(r['precio'] or 0), derecha=True))
        if rows:
            self.tbl.setCurrentCell(0, 0)
        self._sel()

    def nuevo_id(self) -> int | None:
        it = self.tbl.item(self.tbl.currentRow(), 0) if self.tbl.currentRow() >= 0 else None
        return int(it.data(Qt.UserRole)) if it else None

    def _sel(self):
        nid = self.nuevo_id()
        self.btn_ok.setEnabled(nid is not None)
        if nid is None:
            self.lbl_aviso.hide()
            return
        r = self.tbl.currentRow()
        tipo, und = self.tbl.item(r, 1).text(), self.tbl.item(r, 3).text()
        avisos = []
        if tipo != (self._v['tipo'] or ''):
            avisos.append(tr("es de otro tipo ({a} → {b})").format(a=self._v['tipo'], b=tipo))
        if CU.cambia_reglas(self._v['unidad'] or '', und):
            avisos.append(tr("su unidad se calcula distinto ({a} → {b}): revise las "
                             "cantidades de los ACU").format(a=self._v['unidad'] or '', b=und))
        self.lbl_aviso.setText(tr("Atención: el insumo elegido {que}.").format(
            que="; ".join(avisos)))
        self.lbl_aviso.setVisible(bool(avisos))

    def _aplicar(self):
        nid = self.nuevo_id()
        if nid is None:
            return
        conn = get_db()
        try:
            self.resultado = CU.reemplazar_recurso(conn, self.viejo, nid)
        except Exception as e:
            QMessageBox.warning(self, tr("Reemplazar insumo"), str(e))
            return
        finally:
            conn.close()
        self.accept()


def texto_resultado_recurso(r: dict) -> str:
    t = tr("Se cambiaron {n} líneas ({p} partidas y {c} CU).").format(
        n=r['lineas'], p=r['partidas'], c=r['cu'])
    if r['borrado']:
        t += " " + tr("El insumo anterior se eliminó del catálogo.")
    elif r['bloqueadas']:
        t += " " + tr("El insumo anterior se conserva: lo usan {n} líneas de presupuestos "
                      "cerrados.").format(n=r['bloqueadas'])
    t += "\n\n" + tr("Si tiene esos proyectos abiertos, ciérrelos y vuelva a abrirlos para "
                     "ver los precios nuevos.")
    return t


# ── Reemplazar una unidad por otra ───────────────────────────────────────────
class ReemplazarUnidadDialog(QDialog):
    def __init__(self, parent, unidad: str):
        super().__init__(parent)
        from views.unidades_dialog import poner_lista
        self.setWindowTitle(tr("Reemplazar unidad"))
        self.setWindowModality(Qt.WindowModal)
        self.resize(460, 220)
        self.vieja = unidad
        self.resultado: dict | None = None
        vl = QVBoxLayout(self)
        vl.setContentsMargins(18, 16, 18, 16)
        vl.setSpacing(10)
        t = QLabel(tr("Cambiar «{u}» en todos los insumos, CU, partidas y gastos generales "
                      "por:").format(u=unidad))
        t.setWordWrap(True)
        vl.addWidget(t)
        self.inp = poner_lista(QLineEdit())
        self.inp.textChanged.connect(self._sel)
        vl.addWidget(self.inp)
        self.lbl_aviso = QLabel(tr("La app calcula distinto con esas dos unidades (cuadrillas, "
                                   "partidas globales o redondeos): cambiarán cantidades o "
                                   "precios unitarios."))
        self.lbl_aviso.setWordWrap(True)
        self.lbl_aviso.setStyleSheet(_AVISO_SS)
        vl.addWidget(self.lbl_aviso)
        self.chk = QCheckBox(tr("Entiendo, cambiarla igual"))
        self.chk.toggled.connect(self._sel)
        vl.addWidget(self.chk)
        nota = QLabel(tr("Los presupuestos en revisión, aprobados o ejecutados no se tocan."))
        nota.setStyleSheet(_NOTA_SS)
        vl.addWidget(nota)
        vl.addStretch()
        hl = QHBoxLayout()
        hl.addStretch()
        b_no = QPushButton(tr("Cancelar"))
        b_no.clicked.connect(self.reject)
        hl.addWidget(b_no)
        self.btn_ok = QPushButton(tr("Reemplazar"))
        self.btn_ok.setStyleSheet(BTN_PRIMARY_SS)
        self.btn_ok.clicked.connect(self._aplicar)
        hl.addWidget(self.btn_ok)
        vl.addLayout(hl)
        self._sel()

    def _sel(self, *_):
        nueva = self.inp.text().strip()
        distinta = bool(nueva) and nueva != self.vieja
        cambia = distinta and CU.cambia_reglas(self.vieja, nueva)
        self.lbl_aviso.setVisible(cambia)
        self.chk.setVisible(cambia)
        self.btn_ok.setEnabled(distinta and (not cambia or self.chk.isChecked()))

    def _aplicar(self):
        conn = get_db()
        try:
            self.resultado = CU.reemplazar_unidad(conn, self.vieja, self.inp.text().strip(),
                                                  forzar=self.chk.isChecked())
        except Exception as e:
            QMessageBox.warning(self, tr("Reemplazar unidad"), str(e))
            return
        finally:
            conn.close()
        self.accept()


# ── Gestor de unidades ───────────────────────────────────────────────────────
class GestorUnidadesCatalogoDialog(QDialog):
    """Todas las unidades: dónde se usan, reemplazar, quitar de la lista y
    unir grafías repetidas (#55, que abre su propio diálogo)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Unidades"))
        self.setWindowModality(Qt.WindowModal)
        self.resize(760, 520)
        self.cambios = 0
        vl = QVBoxLayout(self)
        vl.setContentsMargins(18, 16, 18, 16)
        vl.setSpacing(10)
        nota = QLabel(tr("Las unidades de la lista desplegable y dónde se usa cada una. Una "
                         "unidad que nada usa se puede quitar de la lista; una en uso se puede "
                         "reemplazar por otra (por ejemplo gbl → P.A.)."))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTA_SS)
        vl.addWidget(nota)
        self.inp = QLineEdit()
        self.inp.setPlaceholderText(tr("Buscar unidad…"))
        self.inp.setClearButtonEnabled(True)
        self.inp.textChanged.connect(self._filtrar)
        vl.addWidget(self.inp)
        self.tbl = _tabla([tr("Unidad"), tr("Insumos"), tr("Biblioteca"), tr("Partidas"),
                           tr("Gastos generales"), tr("En la lista")])
        cab = self.tbl.horizontalHeader()
        cab.setSectionResizeMode(0, QHeaderView.Stretch)
        # Las de números, al ancho de su rótulo: «Gastos generales» salía
        # cortado con el ancho por defecto.
        for c in range(1, self.tbl.columnCount()):
            cab.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.tbl.currentCellChanged.connect(lambda *_: self._sel())
        self.tbl.cellDoubleClicked.connect(lambda *_: self._donde())
        vl.addWidget(self.tbl, 1)

        hl = QHBoxLayout()
        self.btn_donde = QPushButton(tr("¿Dónde se usa?"))
        self.btn_donde.clicked.connect(self._donde)
        self.btn_reemp = QPushButton(tr("Reemplazar por…"))
        self.btn_reemp.clicked.connect(self._reemplazar)
        self.btn_quitar = QPushButton(tr("Quitar de la lista"))
        self.btn_quitar.clicked.connect(self._quitar)
        self.btn_unir = QPushButton(tr("Unir repetidas (M2, m2, m²)…"))
        self.btn_unir.clicked.connect(self._unir)
        for b in (self.btn_donde, self.btn_reemp, self.btn_quitar, self.btn_unir):
            hl.addWidget(b)
        hl.addStretch()
        b = QPushButton(tr("Cerrar"))
        b.clicked.connect(self.accept)
        hl.addWidget(b)
        vl.addLayout(hl)
        self.cargar()

    def cargar(self):
        from core import unidades as U
        conn = get_db()
        usos = {}
        for t in ('recursos', 'biblioteca_cu', 'partidas', 'gastos_generales'):
            for u, n in conn.execute(f"SELECT unidad, COUNT(*) FROM {t}"
                                     " WHERE TRIM(COALESCE(unidad,''))<>'' GROUP BY unidad"):
                usos.setdefault(u, {})[t] = n
        en_lista = U.lista(conn)
        ocultas = CU.unidades_ocultas(conn)
        conn.close()
        todas = list(dict.fromkeys(en_lista + sorted(usos, key=str.lower)))
        # Las comunes que se quitaron siguen aquí, para poder devolverlas.
        todas += [c for c in U.COMUNES if U.clave(c) in ocultas and c not in todas]
        self._filas = todas
        lista_set = set(en_lista)
        self.tbl.setRowCount(len(todas))
        for r, u in enumerate(todas):
            n = usos.get(u, {})
            self.tbl.setItem(r, 0, _celda(u, u))
            for c, t in enumerate(('recursos', 'biblioteca_cu', 'partidas',
                                   'gastos_generales'), start=1):
                self.tbl.setItem(r, c, _celda(n.get(t, '') or '', derecha=True))
            self.tbl.setItem(r, 5, _celda(tr("Sí") if u in lista_set else tr("Quitada")))
        self._filtrar()
        self._sel()

    def _filtrar(self, *_):
        q = self.inp.text().strip().lower()
        for r in range(self.tbl.rowCount()):
            self.tbl.setRowHidden(r, bool(q) and q not in self.tbl.item(r, 0).text().lower())

    def actual(self) -> str | None:
        r = self.tbl.currentRow()
        return self.tbl.item(r, 0).data(Qt.UserRole) if r >= 0 and self.tbl.item(r, 0) else None

    def _en_uso(self, r: int) -> bool:
        return any(self.tbl.item(r, c).text() for c in range(1, 5))

    def _sel(self):
        u = self.actual()
        r = self.tbl.currentRow()
        uso = u is not None and self._en_uso(r)
        self.btn_donde.setEnabled(uso)
        self.btn_reemp.setEnabled(uso)
        self.btn_quitar.setEnabled(u is not None and not uso)
        if u is not None and not uso and self.tbl.item(r, 5).text() != tr("Sí"):
            self.btn_quitar.setText(tr("Volver a la lista"))
        else:
            self.btn_quitar.setText(tr("Quitar de la lista"))

    def _donde(self):
        u = self.actual()
        if u is not None and self._en_uso(self.tbl.currentRow()):
            donde_se_usa_unidad(self, u).exec()

    def _reemplazar(self):
        u = self.actual()
        if u is None:
            return
        dlg = ReemplazarUnidadDialog(self, u)
        if dlg.exec() and dlg.resultado:
            self.cambios += dlg.resultado['filas']
            self.cargar()

    def _quitar(self):
        u = self.actual()
        if u is None or self._en_uso(self.tbl.currentRow()):
            return
        conn = get_db()
        if self.tbl.item(self.tbl.currentRow(), 5).text() == tr("Sí"):
            CU.ocultar_unidad(conn, u)
        else:
            CU.mostrar_unidad(conn, u)
        conn.close()
        self.cambios += 1
        self.cargar()

    def _unir(self):
        from views.unidades_dialog import GestorUnidadesDialog
        dlg = GestorUnidadesDialog(self)
        if dlg.exec():
            self.cambios += dlg.cambiadas
            self.cargar()


# ── Empezar con base limpia ──────────────────────────────────────────────────
class BaseLimpiaDialog(QDialog):
    """Resumen de lo que se borraría, opciones y confirmación."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Empezar con base limpia"))
        self.setWindowModality(Qt.WindowModal)
        self.resize(560, 420)
        self.resultado: dict | None = None
        vl = QVBoxLayout(self)
        vl.setContentsMargins(20, 18, 20, 18)
        vl.setSpacing(10)
        t = QLabel(tr("Borra los insumos y costos unitarios de ejemplo que trae la app y que "
                      "ningún proyecto usa. Sus proyectos no cambian: un insumo que usa "
                      "alguna partida se queda. Antes de borrar se guarda una copia de "
                      "seguridad de toda la base."))
        t.setWordWrap(True)
        t.setStyleSheet(f"color:{C.text}; font-size:12px;")
        vl.addWidget(t)
        self.chk_cu = QCheckBox(tr("Borrar los costos unitarios de la biblioteca"))
        self.chk_cu.setChecked(True)
        self.chk_todo = QCheckBox(tr("Incluir también lo que no vino de ejemplo (lo importado "
                                     "o creado por usted y sin uso)"))
        self.chk_und = QCheckBox(tr("Quitar de la lista desplegable las unidades que ya no use nada"))
        for c in (self.chk_cu, self.chk_todo, self.chk_und):
            c.toggled.connect(self._calcular)
            vl.addWidget(c)
        caja = QFrame()
        caja.setObjectName("resumenLimpia")
        caja.setStyleSheet(f"QFrame#resumenLimpia {{ background:{C.bg};"
                           f" border:1px solid {C.surface_subtle}; border-radius:6px; }}")
        g = QGridLayout(caja)
        g.setContentsMargins(12, 10, 12, 10)
        self._lbls = {}
        for i, (k, txt) in enumerate((
                ('cu', N_("Costos unitarios que se borran")),
                ('recursos', N_("Insumos que se borran")),
                ('recursos_en_uso', N_("Insumos de ejemplo que se quedan (en uso)")),
                ('unidades', N_("Unidades que salen de la lista")),
                ('quedan', N_("Quedarán")))):
            g.addWidget(QLabel(tr(txt)), i, 0)
            v = QLabel("…")
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            v.setStyleSheet(f"font-weight:700; color:{C.text};")
            g.addWidget(v, i, 1)
            self._lbls[k] = v
        vl.addWidget(caja)
        vl.addStretch()
        hl = QHBoxLayout()
        hl.addStretch()
        b_no = QPushButton(tr("Cancelar"))
        b_no.clicked.connect(self.reject)
        hl.addWidget(b_no)
        self.btn_ok = QPushButton(tr("Hacer copia y borrar"))
        self.btn_ok.setStyleSheet(BTN_PRIMARY_SS)
        self.btn_ok.clicked.connect(self._aplicar)
        hl.addWidget(self.btn_ok)
        vl.addLayout(hl)
        self._calcular()

    def _calcular(self, *_):
        conn = get_db()
        self.resumen = CU.resumen_base_limpia(
            conn, solo_ejemplo=not self.chk_todo.isChecked(),
            incluir_cu=self.chk_cu.isChecked(), ocultar_unidades=self.chk_und.isChecked())
        conn.close()
        r = self.resumen
        self._lbls['cu'].setText(str(len(r['cu'])))
        self._lbls['recursos'].setText(str(len(r['recursos'])))
        self._lbls['recursos_en_uso'].setText(str(r['recursos_en_uso']))
        self._lbls['unidades'].setText(str(len(r['unidades'])))
        self._lbls['quedan'].setText(tr("{r} insumos · {c} CU").format(
            r=r['recursos_quedan'], c=r['cu_quedan']))
        self.btn_ok.setEnabled(bool(r['cu'] or r['recursos'] or r['unidades']))

    def _confirmar(self) -> bool:
        r = self.resumen
        return QMessageBox.question(
            self, tr("Empezar con base limpia"),
            tr("Se borrarán {c} costos unitarios y {r} insumos. Se hará antes una copia de "
               "seguridad. ¿Continuar?").format(c=len(r['cu']), r=len(r['recursos'])),
            QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes

    def _aplicar(self):
        if not self._confirmar():
            return
        conn = get_db()
        try:
            self.resultado = CU.aplicar_base_limpia(conn, self.resumen)
        except Exception as e:
            QMessageBox.warning(self, tr("Empezar con base limpia"),
                                tr("No se borró nada: {e}").format(e=e))
            return
        finally:
            conn.close()
        self.accept()


def texto_resultado_limpia(r: dict) -> str:
    t = tr("Se borraron {c} costos unitarios y {n} insumos.").format(c=r['cu'], n=r['recursos'])
    if r.get('unidades'):
        t += " " + tr("{n} unidades salieron de la lista.").format(n=r['unidades'])
    if r.get('respaldo'):
        t += "\n\n" + tr("Copia de seguridad: {ruta}").format(ruta=r['respaldo'])
    return t


# ── Configuración ▸ Catálogos y datos ────────────────────────────────────────
def tarjeta_catalogos(cfg_view) -> QFrame:
    """El sitio único de las listas: cada botón abre la vista o el gestor que
    ya existe (no hay una copia de ninguna), más la base limpia."""
    card = QFrame()
    card.setObjectName("cfgCard")
    card.setAttribute(Qt.WA_StyledBackground, True)
    card.setStyleSheet("QFrame#cfgCard { background:white; border-radius:10px;"
                       " border:1px solid #E3E6E9; }")
    vl = QVBoxLayout(card)
    vl.setContentsMargins(24, 20, 24, 24)
    vl.setSpacing(12)
    lbl = QLabel(tr("Catálogos y datos"))
    lbl.setStyleSheet(f"color:{C.text}; font-size:13px; font-weight:700;"
                      " background:transparent; border:none;")
    vl.addWidget(lbl)
    nota = QLabel(tr("Las listas que comparten todos sus proyectos. Desde cada una puede ver "
                     "dónde se usa algo y reemplazarlo antes de borrarlo."))
    nota.setWordWrap(True)
    nota.setStyleSheet(_NOTA_SS)
    vl.addWidget(nota)

    def _mw():
        return getattr(cfg_view, '_ventana', None) or _ventana_principal(cfg_view)

    def _vista(metodo):
        def ir():
            mw = _mw()
            if mw is not None and hasattr(mw, metodo):
                getattr(mw, metodo)()
        return ir

    def _unidades():
        GestorUnidadesCatalogoDialog(cfg_view).exec()

    def _titulos():
        from views.titulos_dialog import GestorTitulosDialog
        GestorTitulosDialog(cfg_view).exec()

    g = QGridLayout()
    g.setHorizontalSpacing(12)
    g.setVerticalSpacing(8)
    filas = (
        (N_("Catálogo de insumos"), N_("Mano de obra, materiales, equipos y subcontratos"),
         _vista('_ir_a_recursos')),
        (N_("Biblioteca de costos unitarios"), N_("Partidas-tipo con su ACU"),
         _vista('_ir_a_biblioteca')),
        (N_("Unidades"), N_("Dónde se usan, reemplazar, quitar y unir repetidas"), _unidades),
        (N_("Lista de títulos"), N_("Títulos que se ofrecen al armar el presupuesto"), _titulos),
        (N_("Índices unificados INEI"), N_("Histórico mensual de los índices"),
         _vista('_ir_a_indices_inei')),
    )
    cfg_view._botones_catalogos = {}
    for i, (titulo, desc, accion) in enumerate(filas):
        b = QPushButton(tr(titulo))
        b.setCursor(Qt.PointingHandCursor)
        b.setMinimumWidth(240)
        b.clicked.connect(accion)
        g.addWidget(b, i, 0)
        d = QLabel(tr(desc))
        d.setStyleSheet(_NOTA_SS)
        g.addWidget(d, i, 1)
        cfg_view._botones_catalogos[titulo] = b
    vl.addLayout(g)

    sep = QFrame()
    sep.setFrameShape(QFrame.HLine)
    sep.setStyleSheet("color:#D4D4D4;")
    vl.addWidget(sep)
    t2 = QLabel(tr("Empezar con base limpia"))
    t2.setStyleSheet(f"color:{C.text}; font-size:12px; font-weight:700;"
                     " background:transparent; border:none;")
    vl.addWidget(t2)
    n2 = QLabel(tr("Para quien llega de otro programa: borra los insumos y costos unitarios de "
                   "ejemplo que no usa ningún proyecto, con una copia de seguridad antes. "
                   "Muestra un resumen antes de confirmar."))
    n2.setWordWrap(True)
    n2.setStyleSheet(_NOTA_SS)
    vl.addWidget(n2)
    hl = QHBoxLayout()
    hl.addStretch()
    b_limpia = QPushButton(tr("Empezar con base limpia…"))
    b_limpia.setStyleSheet(BTN_PRIMARY_SS)
    b_limpia.setCursor(Qt.PointingHandCursor)

    def _limpia():
        dlg = BaseLimpiaDialog(cfg_view)
        if dlg.exec() and dlg.resultado:
            QMessageBox.information(cfg_view, tr("Empezar con base limpia"),
                                    texto_resultado_limpia(dlg.resultado))
            if hasattr(cfg_view, '_actualizar_info_backups'):
                try:
                    cfg_view._actualizar_info_backups()
                except Exception:
                    pass
    b_limpia.clicked.connect(_limpia)
    cfg_view._btn_base_limpia = b_limpia
    hl.addWidget(b_limpia)
    vl.addLayout(hl)
    return card
