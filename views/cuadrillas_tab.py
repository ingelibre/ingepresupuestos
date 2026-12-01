# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Pestaña «Cuadrillas (FSR)» del diálogo de agregar recursos (issue #76):
categorías de mano de obra con factor de salario real, cuadrillas y los
parámetros del FSR del proyecto. La lógica está en `core/cuadrillas.py`."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from core import cuadrillas as CQ
from core import fsr as F
from core.database import get_db, get_decimales_ppto
from utils.formatting import fmt_doc, parse_num, parse_num_opt
from utils.i18n import N_, tr
from utils.pantalla import acotar_a_pantalla

_ROJO = "color:#dc3545; font-size:11px;"
_GRIS = "color:#6c757d; font-size:11px;"


def _botones(dlg, texto_ok) -> QDialogButtonBox:
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.button(QDialogButtonBox.Ok).setText(texto_ok)
    bb.button(QDialogButtonBox.Cancel).setText(tr("Cancelar"))
    bb.rejected.connect(dlg.reject)
    return bb


def _num(v, dec=6) -> str:
    """Un número para editar: sin miles y sin ceros de más."""
    s = f"{float(v):.{dec}f}".rstrip('0').rstrip('.')
    return s or '0'


# ── Parámetros ───────────────────────────────────────────────────────────────

# (clave, etiqueta, en %): los «en %» se muestran ×100.
_CAMPOS = (
    ('dias_anio', N_("Días del año"), False),
    ('aguinaldo', N_("Aguinaldo (días)"), False),
    ('vacaciones', N_("Vacaciones (días)"), False),
    ('prima_vacacional', N_("Prima vacacional (%)"), True),
    ('descansos', N_("Descansos (días)"), False),
    ('festivos', N_("Festivos sin traslape (días)"), False),
    ('otros_no_laborados', N_("Otros días pagados no laborados"), False),
    ('uma', N_("UMA diaria"), False),
    ('salario_minimo', N_("Salario mínimo diario"), False),
    ('tope_sbc_uma', N_("Tope del SBC (veces la UMA)"), False),
    ('riesgo_trabajo', N_("Prima de riesgo de trabajo (%)"), True),
    ('cuota_fija_em', N_("Enfermedades y maternidad, cuota fija (% UMA)"), True),
    ('excedente_em', N_("Enfermedades y maternidad, excedente (%)"), True),
    ('excedente_em_desde_uma', N_("Excedente sobre (veces la UMA)"), False),
    ('prestaciones_dinero', N_("Prestaciones en dinero (%)"), True),
    ('gastos_medicos', N_("Gastos médicos pensionados (%)"), True),
    ('invalidez_vida', N_("Invalidez y vida (%)"), True),
    ('guarderias', N_("Guarderías (%)"), True),
    ('retiro', N_("Retiro (%)"), True),
    ('infonavit', N_("INFONAVIT (%)"), True),
    ('ceav_un_sm', N_("CEAV con SBC igual a un salario mínimo (%)"), True),
)


class ParametrosFSRDialog(QDialog):
    """Los datos del FSR que son iguales para todas las categorías."""

    def __init__(self, proyecto_id: int, parent=None):
        super().__init__(parent)
        self.proyecto_id = proyecto_id
        self.setWindowTitle(tr("Parámetros del factor de salario real"))
        acotar_a_pantalla(self, 520, 640)
        conn = get_db()
        p = CQ.parametros(conn, proyecto_id)
        conn.close()
        self._p0 = p
        vl = QVBoxLayout(self)
        fila = QHBoxLayout()
        fila.addWidget(QLabel(tr("Método:")))
        self.cmb_metodo = QComboBox()
        self.cmb_metodo.addItem(tr("Cargas sociales en % (Argentina y otros)"),
                                F.METODO_INCIDENCIAS)
        self.cmb_metodo.addItem(tr("México (LOPSRM, IMSS e INFONAVIT)"), F.METODO_MX)
        fila.addWidget(self.cmb_metodo, 1)
        vl.addLayout(fila)
        self.stack = QStackedWidget()
        vl.addWidget(self.stack, 1)
        self.stack.addWidget(self._pagina_incidencias(p))
        pag_mx = QWidget()
        self.stack.addWidget(pag_mx)
        vl_externo, vl = vl, QVBoxLayout(pag_mx)
        vl.setContentsMargins(0, 0, 0, 0)
        nota = QLabel(tr("Estimación anualizada según el Reglamento de la LOPSRM, "
                         "arts. 190 y 191. Los valores de fábrica son los de 2026 y la "
                         "prima de riesgo es ilustrativa: ponga la de su registro patronal."))
        nota.setWordWrap(True)
        nota.setStyleSheet(_GRIS)
        vl.addWidget(nota)
        cuerpo = QWidget()
        form = QFormLayout(cuerpo)
        self._inp = {}
        for clave, etiqueta, pct in _CAMPOS:
            v = getattr(p, clave)
            inp = QLineEdit(_num(v * 100 if pct else v))
            inp.setMaximumWidth(120)
            self._inp[clave] = (inp, pct)
            form.addRow(tr(etiqueta) + ":", inp)
        form.addRow(QLabel(tr("CEAV patronal por tramo (hasta veces la UMA, %):")))
        self.tbl = QTableWidget(len(p.ceav) + 1, 2)
        self.tbl.setHorizontalHeaderLabels([tr("Hasta (UMA)"), tr("Tasa (%)")])
        self.tbl.verticalHeader().hide()
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for r, (hasta, tasa) in enumerate(p.ceav):
            self.tbl.setItem(r, 0, QTableWidgetItem(_num(hasta)))
            self.tbl.setItem(r, 1, QTableWidgetItem(_num(tasa * 100)))
        self.tbl.setMinimumHeight(230)
        form.addRow(self.tbl)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(cuerpo)
        vl.addWidget(sc, 1)
        vl = vl_externo
        self.cmb_metodo.currentIndexChanged.connect(self.stack.setCurrentIndex)
        self.cmb_metodo.setCurrentIndex(
            self.cmb_metodo.findData(p.metodo) if self.cmb_metodo.findData(p.metodo) >= 0
            else 1)
        self.stack.setCurrentIndex(self.cmb_metodo.currentIndex())
        self.lbl_error = QLabel("")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setStyleSheet(_ROJO)
        vl.addWidget(self.lbl_error)
        bb = _botones(self, tr("Guardar y recalcular"))
        bb.accepted.connect(self._guardar)
        vl.addWidget(bb)

    # ── Método «cargas sociales en %» ────────────────────────────────────────

    def _pagina_incidencias(self, p: F.ParametrosFSR) -> QWidget:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 0, 0, 0)
        nota = QLabel(tr("Cargas sociales en % sobre el salario por tiempo efectivamente "
                         "trabajado (100 %), que se suman: FSR = (100 % + cargas) / 100. "
                         "Los de fábrica son los del CCT UOCRA 76/75 de Argentina: ponga "
                         "los de su estudio de incidencias. El salario nominal de cada "
                         "categoría es el de la jornada (valor hora × horas)."))
        nota.setWordWrap(True)
        nota.setStyleSheet(_GRIS)
        vl.addWidget(nota)
        self.tbl_inc = QTableWidget(0, 2)
        self.tbl_inc.setHorizontalHeaderLabels([tr("Concepto"), tr("%")])
        self.tbl_inc.verticalHeader().hide()
        self.tbl_inc.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl_inc.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self._llenar_incidencias(p.incidencias)
        self.tbl_inc.itemChanged.connect(lambda _i: self._total_incidencias())
        vl.addWidget(self.tbl_inc, 1)
        hl = QHBoxLayout()
        for texto, f in ((tr("Agregar fila"), self._fila_incidencia),
                         (tr("Quitar fila"), self._quitar_incidencia),
                         (tr("Valores UOCRA (Argentina)"), self._uocra)):
            b = QPushButton(texto)
            b.clicked.connect(f)
            hl.addWidget(b)
        hl.addStretch()
        self.lbl_total_inc = QLabel("")
        self.lbl_total_inc.setStyleSheet("font-weight:600;")
        hl.addWidget(self.lbl_total_inc)
        vl.addLayout(hl)
        self._total_incidencias()
        return w

    def _llenar_incidencias(self, lista):
        self.tbl_inc.blockSignals(True)
        self.tbl_inc.setRowCount(0)
        for n, x in lista:
            r = self.tbl_inc.rowCount()
            self.tbl_inc.insertRow(r)
            self.tbl_inc.setItem(r, 0, QTableWidgetItem(tr(n)))
            it = QTableWidgetItem(_num(x, 4))
            it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.tbl_inc.setItem(r, 1, it)
        self.tbl_inc.blockSignals(False)
        if hasattr(self, 'lbl_total_inc'):
            self._total_incidencias()

    def _fila_incidencia(self):
        r = self.tbl_inc.rowCount()
        self.tbl_inc.insertRow(r)
        self.tbl_inc.setItem(r, 0, QTableWidgetItem(""))
        self.tbl_inc.setItem(r, 1, QTableWidgetItem("0"))
        self.tbl_inc.editItem(self.tbl_inc.item(r, 0))

    def _quitar_incidencia(self):
        r = self.tbl_inc.currentRow()
        if r >= 0:
            self.tbl_inc.removeRow(r)
            self._total_incidencias()

    def _uocra(self):
        self._llenar_incidencias(F.INCIDENCIAS_UOCRA)

    def _leer_incidencias(self) -> list:
        lista = []
        for r in range(self.tbl_inc.rowCount()):
            a, b = self.tbl_inc.item(r, 0), self.tbl_inc.item(r, 1)
            nombre = (a.text() if a else '').strip()
            x = parse_num_opt(b.text() if b else '')
            if not nombre and x is None:
                continue
            if not nombre or x is None:
                raise ValueError(tr("Revise la fila {n} de las cargas sociales: necesita "
                                    "un concepto y un porcentaje.").format(n=r + 1))
            lista.append([nombre, x])
        return lista

    def _total_incidencias(self):
        try:
            total = 100 + sum(x for _n, x in self._leer_incidencias())
        except ValueError:
            self.lbl_total_inc.setText("")
            return
        self.lbl_total_inc.setText(tr("Total {t} % · FSR {f}").format(
            t=_num(total, 2), f=_num(total / 100, 4)))

    def parametros(self) -> F.ParametrosFSR:
        if self.cmb_metodo.currentData() == F.METODO_INCIDENCIAS:
            datos = self._p0.a_dict()     # conserva lo de México
            datos['metodo'] = F.METODO_INCIDENCIAS
            datos['incidencias'] = self._leer_incidencias()
            return F.ParametrosFSR.de_dict(datos)
        datos = {'metodo': F.METODO_MX,
                 'incidencias': self._leer_incidencias_o_vacias()}
        for clave, (inp, pct) in self._inp.items():
            v = parse_num_opt(inp.text())
            if v is None:
                raise ValueError(tr("Falta un número en «{campo}».").format(
                    campo=tr(next(e for c, e, _p in _CAMPOS if c == clave))))
            datos[clave] = v / 100 if pct else v
        tramos = []
        for r in range(self.tbl.rowCount()):
            a, b = self.tbl.item(r, 0), self.tbl.item(r, 1)
            ha = parse_num_opt(a.text() if a else '')
            ta = parse_num_opt(b.text() if b else '')
            if ha is None and ta is None:
                continue
            if ha is None or ta is None or ha <= 0 or not 0 < ta <= 100:
                raise ValueError(tr("Revise la tabla de CEAV: cada tramo necesita un "
                                    "límite mayor que cero y una tasa entre 0 y 100 %."))
            tramos.append([ha, ta / 100])
        if not tramos:
            raise ValueError(tr("La tabla de CEAV necesita al menos un tramo."))
        datos['ceav'] = tramos
        return F.ParametrosFSR.de_dict(datos)

    def _leer_incidencias_o_vacias(self) -> list:
        try:
            return self._leer_incidencias()
        except ValueError:
            return [list(t) for t in F.INCIDENCIAS_UOCRA]

    def _guardar(self):
        conn = get_db()
        try:
            CQ.guardar_parametros(conn, self.proyecto_id, self.parametros())
            conn.commit()
        except ValueError as e:
            self.lbl_error.setText(str(e))
            return
        finally:
            conn.close()
        self.accept()


# ── Categoría ────────────────────────────────────────────────────────────────

class CategoriaDialog(QDialog):
    """Ficha de una categoría; al aceptar ya está grabada (`cat_id`)."""

    def __init__(self, proyecto_id: int, cat_id: int | None = None, parent=None):
        super().__init__(parent)
        self.proyecto_id, self.cat_id = proyecto_id, cat_id
        self.setWindowTitle(tr("Editar categoría") if cat_id else tr("Nueva categoría"))
        self.setMinimumWidth(440)
        conn = get_db()
        self._p = CQ.parametros(conn, proyecto_id)
        c = (conn.execute("SELECT * FROM mo_categorias WHERE id=?", (cat_id,)).fetchone()
             if cat_id else None)
        conn.close()
        self.inp_desc = QLineEdit(c['descripcion'] if c else '')
        self.inp_desc.setPlaceholderText(tr("p. ej. Oficial albañil"))
        self.inp_sn = QLineEdit(_num(c['salario_nominal'], 2) if c else '')
        self.inp_sn.setMaximumWidth(120)
        self.chk_manual = QCheckBox(tr("FSR manual (calculado en otra parte)"))
        self.inp_fsr = QLineEdit(_num(c['fsr_manual'], 8) if c and c['fsr_manual'] else '')
        self.inp_fsr.setMaximumWidth(120)
        self.inp_proc = QLineEdit(c['procedencia'] if c else '')
        self.inp_proc.setPlaceholderText(tr("De dónde sale el FSR manual"))
        self.chk_manual.setChecked(bool(c and c['fsr_manual']))
        form = QFormLayout(self)
        form.addRow(tr("Descripción:"), self.inp_desc)
        form.addRow(tr("Salario nominal diario:"), self.inp_sn)
        form.addRow(self.chk_manual)
        form.addRow(tr("FSR:"), self.inp_fsr)
        form.addRow(tr("Procedencia:"), self.inp_proc)
        self.lbl_calc = QLabel("")
        self.lbl_calc.setStyleSheet(_GRIS)
        form.addRow(self.lbl_calc)
        self.lbl_error = QLabel("")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setStyleSheet(_ROJO)
        form.addRow(self.lbl_error)
        bb = _botones(self, tr("Guardar"))
        bb.accepted.connect(self._guardar)
        form.addRow(bb)
        for w in (self.inp_sn, self.inp_fsr):
            w.textChanged.connect(self._previa)
        self.chk_manual.toggled.connect(self._previa)
        self._previa()

    def _valores(self):
        sn = parse_num(self.inp_sn.text())
        fsr = parse_num_opt(self.inp_fsr.text()) if self.chk_manual.isChecked() else None
        if self.chk_manual.isChecked() and fsr is None:
            raise ValueError(tr("Escriba el FSR manual."))
        return sn, fsr

    def _previa(self):
        manual = self.chk_manual.isChecked()
        self.inp_fsr.setEnabled(manual)
        self.inp_proc.setEnabled(manual)
        try:
            sn, fsr_m = self._valores()
            fsr, sr = F.salario_real(sn, self._p, fsr_m)
            self.lbl_calc.setText(tr("FSR {fsr} · salario real {sr} por jornada").format(
                fsr=f"{fsr:.8f}", sr=fmt_doc(sr, 2)))
        except ValueError as e:
            self.lbl_calc.setText(str(e))

    def _guardar(self):
        conn = get_db()
        try:
            sn, fsr = self._valores()
            args = (self.inp_desc.text(), sn, fsr,
                    self.inp_proc.text().strip() if fsr is not None else '')
            if self.cat_id:
                CQ.editar_categoria(conn, self.cat_id, *args)
            else:
                self.cat_id = CQ.crear_categoria(conn, self.proyecto_id, *args)
            conn.commit()
        except ValueError as e:
            self.lbl_error.setText(str(e))
            return
        finally:
            conn.close()
        self.accept()


# ── Cuadrilla ────────────────────────────────────────────────────────────────

class CuadrillaDialog(QDialog):
    """Descripción y cuántos de cada categoría; al aceptar ya está grabada."""

    def __init__(self, proyecto_id: int, cuad_id: int | None = None, parent=None):
        super().__init__(parent)
        self.proyecto_id, self.cuad_id = proyecto_id, cuad_id
        self.setWindowTitle(tr("Editar cuadrilla") if cuad_id else tr("Nueva cuadrilla"))
        self.resize(520, 420)
        conn = get_db()
        self._cats = CQ.listar_categorias(conn, proyecto_id)
        q = (conn.execute("SELECT * FROM cuadrillas WHERE id=?", (cuad_id,)).fetchone()
             if cuad_id else None)
        cant = {m['categoria_id']: m['cantidad'] for m in CQ.miembros(conn, cuad_id)} \
            if cuad_id else {}
        conn.close()
        vl = QVBoxLayout(self)
        form = QFormLayout()
        self.inp_desc = QLineEdit(q['descripcion'] if q else '')
        self.inp_desc.setPlaceholderText(tr("p. ej. 1 Oficial + 1 Peón"))
        form.addRow(tr("Descripción:"), self.inp_desc)
        vl.addLayout(form)
        hint = QLabel(tr("Escriba cuántos de cada categoría lleva la cuadrilla "
                         "(0.1 = un décimo de jornada, p. ej. el mando intermedio)."))
        hint.setWordWrap(True)
        hint.setStyleSheet(_GRIS)
        vl.addWidget(hint)
        self.tbl = QTableWidget(len(self._cats), 3)
        self.tbl.setHorizontalHeaderLabels(
            [tr("Categoría"), tr("Salario real"), tr("Cantidad")])
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl.verticalHeader().hide()
        for r, c in enumerate(self._cats):
            for col, txt in enumerate((c['descripcion'], fmt_doc(c['salario_real'] or 0, 2),
                                       _num(cant.get(c['id'], 0), 4))):
                it = QTableWidgetItem(txt)
                if col < 2:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if col:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tbl.setItem(r, col, it)
        self.tbl.itemChanged.connect(lambda _i: self._previa())
        vl.addWidget(self.tbl, 1)
        self.lbl_total = QLabel("")
        self.lbl_total.setStyleSheet("font-weight:600;")
        vl.addWidget(self.lbl_total)
        self.lbl_error = QLabel("" if self._cats else
                                tr("Primero cree las categorías de mano de obra."))
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setStyleSheet(_ROJO)
        vl.addWidget(self.lbl_error)
        bb = _botones(self, tr("Guardar"))
        bb.accepted.connect(self._guardar)
        vl.addWidget(bb)
        self._previa()

    def lista(self) -> list[tuple[int, float]]:
        out = []
        for r, c in enumerate(self._cats):
            it = self.tbl.item(r, 2)
            out.append((c['id'], parse_num(it.text() if it else '')))
        return out

    def _previa(self):
        sr = {c['id']: c['salario_real'] or 0 for c in self._cats}
        try:
            total = F.costo_cuadrilla([(q, sr[c]) for c, q in self.lista()])
            self.lbl_total.setText(tr("Costo de la cuadrilla: {v} por jornada").format(
                v=fmt_doc(total, 2)))
        except ValueError as e:
            self.lbl_total.setText(str(e))

    def _guardar(self):
        conn = get_db()
        try:
            if self.cuad_id:
                CQ.editar_cuadrilla(conn, self.cuad_id, self.inp_desc.text(), self.lista())
            else:
                self.cuad_id = CQ.crear_cuadrilla(conn, self.proyecto_id,
                                                  self.inp_desc.text(), self.lista())
            conn.commit()
        except ValueError as e:
            self.lbl_error.setText(str(e))
            return
        finally:
            conn.close()
        self.accept()


def texto_desglose(r: dict, descripcion: str, salario_nominal: float) -> str:
    """El cálculo del FSR de una categoría, para leerlo o copiarlo."""
    if r.get('metodo') == F.METODO_INCIDENCIAS:
        lineas = [descripcion, '',
                  tr("Salario nominal (Sn): {v}").format(v=f"{salario_nominal:,.2f}"),
                  '', tr("Cargas sociales sobre el salario por tiempo trabajado:"),
                  f"  {tr('Salarios por tiempo efectivamente trabajado')}: 100 %"]
        lineas += [f"  {tr(n)}: {_num(x, 4)} % = {v:,.4f}" for n, x, v in r['cargas']]
        lineas += ['',
                   tr("Total: {v} %").format(v=_num(r['total_pct'], 4)),
                   tr("FSR = total / 100 = {v}").format(v=f"{r['fsr']:.8f}"),
                   tr("Salario real = Sn × FSR = {v}").format(v=f"{r['salario_real']:,.6f}")]
        return '\n'.join(lineas)
    lineas = [descripcion, '',
              tr("Salario nominal (Sn): {v}").format(v=f"{salario_nominal:,.2f}"),
              tr("Días pagados (Tp): {v}").format(v=_num(r['tp'], 4)),
              tr("Días laborados (Tl): {v}").format(v=_num(r['tl'], 4)),
              tr("SBC diario: {v}").format(v=f"{r['sbc']:,.6f}"),
              tr("Tasa CEAV aplicada: {v} %").format(v=_num(r['tasa_ceav'] * 100, 4)),
              '', tr("Cuotas patronales diarias:")]
    lineas += [f"  {tr(n)}: {v:,.6f}" for n, v in r['cuotas']]
    lineas += ['',
               tr("Cuota diaria total: {v}").format(v=f"{r['cuota_diaria']:,.6f}"),
               tr("Cuota anual: {v}").format(v=f"{r['cuota_anual']:,.5f}"),
               tr("Ps = cuota anual / (Sn × Tp) = {v}").format(v=f"{r['ps']:.8f}"),
               tr("FSR = (1 + Ps) × Tp / Tl = {v}").format(v=f"{r['fsr']:.8f}"),
               tr("Salario real = Sn × FSR = {v}").format(v=f"{r['salario_real']:,.6f}")]
    return '\n'.join(lineas)


# ── Pestaña ──────────────────────────────────────────────────────────────────

class CuadrillasTab(QWidget):
    """`agregar()` mete la fila elegida (categoría o cuadrilla) en el ACU;
    `cambio` avisa de que pudieron moverse precios del proyecto."""
    cambio = Signal()
    doble_clic = Signal()

    def __init__(self, part_id: int, proyecto_id: int, parent=None):
        super().__init__(parent)
        self.part_id, self.proyecto_id = part_id, proyecto_id
        vl = QVBoxLayout(self)
        vl.setContentsMargins(8, 8, 8, 8)
        vl.setSpacing(6)
        hint = QLabel(tr("Categorías de mano de obra con factor de salario real (México, o "
                         "cargas sociales en % como en Argentina) y cuadrillas que las combinan. Entran al ACU como mano de obra por "
                         "jornada: cantidad = cuadrilla / rendimiento. Si cambia un salario "
                         "o el FSR, se recalculan las cuadrillas y los ACU que las usan."))
        hint.setWordWrap(True)
        hint.setStyleSheet(_GRIS)
        vl.addWidget(hint)
        hl = QHBoxLayout()
        botones = (
            (tr("Parámetros del FSR…"), self._parametros),
            (tr("Nueva categoría…"), self._nueva_categoria),
            (tr("Nueva cuadrilla…"), self._nueva_cuadrilla),
            (tr("Editar…"), self._editar),
            (tr("Desglose…"), self._desglose),
            (tr("Eliminar"), self._eliminar),
        )
        self._botones = []
        for texto, f in botones:
            b = QPushButton(texto)
            b.setFixedHeight(28)
            b.setStyleSheet("QPushButton { font-size:11px; padding:0 8px; min-height:0; }")
            b.clicked.connect(f)
            hl.addWidget(b)
            self._botones.append(b)
        hl.addStretch()
        vl.addLayout(hl)
        hl2 = QHBoxLayout()
        hl2.addStretch()
        hl2.addWidget(QLabel(tr("Cuadrilla:")))
        self.inp_cuad = QLineEdit("1")
        self.inp_cuad.setMaximumWidth(80)
        hl2.addWidget(self.inp_cuad)
        vl.addLayout(hl2)
        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels(
            [tr("Tipo"), tr("Descripción"), tr("FSR"), tr("Costo por jornada"), tr("Usos")])
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tbl.verticalHeader().hide()
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.itemDoubleClicked.connect(lambda _i: self.doble_clic.emit())
        vl.addWidget(self.tbl, 1)
        self.cargar()

    def cargar(self, seleccionar: tuple | None = None):
        conn = get_db()
        self._moneda = conn.execute("SELECT moneda FROM proyectos WHERE id=?",
                                    (self.proyecto_id,)).fetchone()[0]
        cats = CQ.listar_categorias(conn, self.proyecto_id)
        cuads = CQ.listar_cuadrillas(conn, self.proyecto_id)
        usos = {r[0]: r[1] for r in conn.execute(
            "SELECT recurso_id, COUNT(DISTINCT partida_id) FROM acu_items"
            " GROUP BY recurso_id")}
        conn.close()
        dec = get_decimales_ppto()
        self._filas = []
        datos = []
        for c in cats:
            self._filas.append(('cat', c['id'], c['recurso_id']))
            fsr = (c['error'] or '') and tr("Revisar")
            datos.append((tr("Categoría"), c['descripcion'],
                          fsr or (f"{c['fsr']:.6f}" if c['fsr'] else ''),
                          fmt_doc(c['salario_real'] or 0, dec, moneda=self._moneda),
                          str(usos.get(c['recurso_id'], 0)), c['error']))
        for q in cuads:
            self._filas.append(('cuad', q['id'], q['recurso_id']))
            datos.append((tr("Cuadrilla"), q['descripcion'], '',
                          fmt_doc(q['costo'] or 0, dec, moneda=self._moneda),
                          str(q['n_usos']), ''))
        self.tbl.setRowCount(len(datos))
        for r, fila in enumerate(datos):
            for col, v in enumerate(fila[:5]):
                it = QTableWidgetItem(v)
                if col >= 2:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if fila[5]:
                    it.setToolTip(fila[5])
                self.tbl.setItem(r, col, it)
        claves = [f[:2] for f in self._filas]
        if seleccionar in claves:
            self.tbl.selectRow(claves.index(seleccionar))

    def seleccionada(self):
        r = self.tbl.currentRow()
        if 0 <= r < len(self._filas) and self.tbl.selectedItems():
            return self._filas[r]
        return None

    def _tras(self, dlg, tipo, attr):
        if dlg.exec() == QDialog.Accepted:
            self.cargar((tipo, getattr(dlg, attr)) if attr else None)
            self.cambio.emit()

    def _parametros(self):
        self._tras(ParametrosFSRDialog(self.proyecto_id, self), None, None)

    def _nueva_categoria(self):
        self._tras(CategoriaDialog(self.proyecto_id, None, self), 'cat', 'cat_id')

    def _nueva_cuadrilla(self):
        self._tras(CuadrillaDialog(self.proyecto_id, None, self), 'cuad', 'cuad_id')

    def _editar(self):
        s = self.seleccionada()
        if not s:
            return
        if s[0] == 'cat':
            self._tras(CategoriaDialog(self.proyecto_id, s[1], self), 'cat', 'cat_id')
        else:
            self._tras(CuadrillaDialog(self.proyecto_id, s[1], self), 'cuad', 'cuad_id')

    def _desglose(self):
        s = self.seleccionada()
        if not s or s[0] != 'cat':
            QMessageBox.information(self, tr("Desglose del FSR"),
                                    tr("Elija una categoría."))
            return
        conn = get_db()
        c = conn.execute("SELECT * FROM mo_categorias WHERE id=?", (s[1],)).fetchone()
        try:
            r = CQ.desglose(conn, s[1])
        except ValueError as e:
            r, texto = None, str(e)
        else:
            texto = (texto_desglose(r, c['descripcion'], c['salario_nominal']) if r else
                     tr("FSR manual: {fsr}\nProcedencia: {p}").format(
                         fsr=c['fsr_manual'], p=c['procedencia'] or '—'))
        finally:
            conn.close()
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Desglose del FSR"))
        dlg.resize(480, 520)
        vl = QVBoxLayout(dlg)
        txt = QPlainTextEdit(texto)
        txt.setReadOnly(True)
        vl.addWidget(txt)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText(tr("Cerrar"))
        bb.rejected.connect(dlg.reject)
        vl.addWidget(bb)
        dlg.exec()

    def _eliminar(self):
        s = self.seleccionada()
        if not s:
            return
        if QMessageBox.question(self, tr("Eliminar"), tr("¿Eliminar la fila elegida?"),
                                QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        conn = get_db()
        try:
            (CQ.eliminar_categoria if s[0] == 'cat' else CQ.eliminar_cuadrilla)(conn, s[1])
            conn.commit()
        except ValueError as e:
            QMessageBox.warning(self, tr("Eliminar"), str(e))
            return
        finally:
            conn.close()
        self.cargar()
        self.cambio.emit()

    def agregar(self) -> str:
        """'' si entró en el ACU; si no, el motivo."""
        from core.database import _recalcular_pu
        from core.partidas_ops import insertar_insumo
        s = self.seleccionada()
        if s is None or not s[2]:
            return tr("Elija una categoría o una cuadrilla.")
        cuad = parse_num(self.inp_cuad.text(), self._moneda)
        if cuad <= 0:
            return tr("La cuadrilla debe ser mayor que cero.")
        conn = get_db()
        try:
            insertar_insumo(conn, self.part_id, s[2], cuadrilla=cuad, cantidad=cuad)
            _recalcular_pu(conn, self.part_id)
            conn.commit()
        finally:
            conn.close()
        return ''
