# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""«Ajustar a un importe…» (issue #40): el usuario escribe el presupuesto
total que quiere, elige dónde repartir la diferencia y ve antes la vista
previa. La lógica está en `core.ajuste_importe`; el diálogo aplica en UNA
transacción, así que Ctrl+Z lo deshace de una vez."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QRadioButton, QVBoxLayout)

from core import ajuste_importe as aj
from core.database import get_db, get_decimales_ppto
from utils.formatting import fmt, fmt_num, parse_num_opt
from utils.i18n import tr
from utils.theme import (BTN_PRIMARY_SS, SILVER_100, SILVER_300, SLATE_300,
                         SLATE_500, SLATE_700, WHITE, btn_secondary)


class AjusteImporteDialog(QDialog):
    """`exec()` devuelve Accepted solo si se aplicó; `propuesta` queda con
    lo aplicado y `total_final` con el total que resultó."""

    def __init__(self, pid: int, ids=None, moneda: str = 'Soles',
                 modo: str | None = None, parent=None):
        super().__init__(parent)
        self.pid, self.moneda = pid, moneda
        self.ids = list(ids or [])
        self.propuesta: aj.Propuesta | None = None
        self.total_final: float | None = None
        self._dec = get_decimales_ppto()
        conn = get_db()
        try:
            from core.database import calcular_totales
            self._total = calcular_totales(pid, conn)[1]['total']
            tabla, motivo, _ = aj.linea_utilidad(conn, pid)
        finally:
            conn.close()
        self._motivo_util = '' if tabla else motivo
        self.setWindowTitle(tr("Ajustar a un importe"))
        self.setWindowModality(Qt.WindowModal)
        self.setMinimumWidth(560)
        self.setStyleSheet(f"QDialog {{ background:{SILVER_100}; }}")
        self._timer = QTimer(self, singleShot=True, interval=250)
        self._timer.timeout.connect(self._recalcular)
        self._build(modo)
        self._recalcular()

    # ── UI ───────────────────────────────────────────────────────────────
    def _build(self, modo):
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        hdr = QFrame()
        hdr.setFixedHeight(44)
        hdr.setStyleSheet(f"background:{SLATE_700};")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(18, 0, 18, 0)
        t = QLabel(tr("Ajustar a un importe"))
        t.setStyleSheet("color:white; font-size:14px; font-weight:700;"
                        " background:transparent; border:none;")
        hl.addWidget(t)
        v.addWidget(hdr)

        cuerpo = QFrame()
        cl = QVBoxLayout(cuerpo)
        cl.setContentsMargins(18, 14, 18, 12)
        cl.setSpacing(8)

        actual = QLabel(tr("Presupuesto total actual: {t}").format(
            t=fmt(self._total, self.moneda, self._dec)))
        actual.setStyleSheet(f"color:{SLATE_700}; font-size:12px; font-weight:600;")
        cl.addWidget(actual)

        fila = QHBoxLayout()
        lbl = QLabel(tr("Importe objetivo:"))
        lbl.setStyleSheet(f"color:{SLATE_700}; font-size:12px;")
        fila.addWidget(lbl)
        self.inp = QLineEdit(fmt_num(self._total, self.moneda, self._dec))
        self.inp.setAlignment(Qt.AlignRight)
        self.inp.setMinimumWidth(180)
        self.inp.textChanged.connect(lambda *_: self._timer.start())
        fila.addWidget(self.inp)
        fila.addStretch(1)
        cl.addLayout(fila)

        cl.addSpacing(4)
        donde = QLabel(tr("¿Dónde se reparte la diferencia?"))
        donde.setStyleSheet(f"color:{SLATE_700}; font-size:12px; font-weight:600;")
        cl.addWidget(donde)
        self.grupo = QButtonGroup(self)
        self.radios = {}
        n_sel = len(self.ids)
        opciones = (
            ('todas', tr("En proporción en todas las partidas"), ''),
            ('seleccion',
             tr("Solo en los títulos o partidas seleccionados ({n} partidas)").format(n=n_sel),
             '' if n_sel else tr(aj.SIN_SELECCION)),
            ('utilidad', tr("Solo en el % de utilidad del pie de presupuesto"),
             tr(self._motivo_util) if self._motivo_util else ''),
        )
        for clave, texto, no in opciones:
            rb = QRadioButton(texto)
            rb.setStyleSheet(f"color:{SLATE_700}; font-size:12px;")
            rb.setEnabled(not no)
            self.grupo.addButton(rb)
            self.radios[clave] = rb
            cl.addWidget(rb)
            if no:
                nota = QLabel(no)
                nota.setWordWrap(True)
                nota.setStyleSheet(f"color:{SLATE_300}; font-size:10px;"
                                   " font-style:italic; margin-left:22px;")
                cl.addWidget(nota)
                rb.setToolTip(no)
        if modo not in self.radios or not self.radios[modo].isEnabled():
            modo = 'seleccion' if n_sel else 'todas'
        self.radios[modo].setChecked(True)
        self.grupo.buttonToggled.connect(lambda *_: self._recalcular())

        nota = QLabel(tr(
            "En las partidas se escalan las cantidades de los insumos de su ACU"
            " (en mano de obra y equipo, la cuadrilla); los precios de los"
            " insumos no cambian, porque cada insumo tiene un solo precio en"
            " todo el proyecto. Los porcentajes (%MO, %MT) siguen a su base."))
        nota.setWordWrap(True)
        nota.setStyleSheet(f"color:{SLATE_300}; font-size:10px; font-style:italic;")
        cl.addWidget(nota)

        self.lbl_prev = QLabel()
        self.lbl_prev.setWordWrap(True)
        self.lbl_prev.setTextFormat(Qt.RichText)
        self.lbl_prev.setStyleSheet(
            f"background:{WHITE}; border:1px solid {SILVER_300}; border-radius:6px;"
            f" color:{SLATE_700}; font-size:12px; padding:10px;")
        cl.addWidget(self.lbl_prev)
        v.addWidget(cuerpo, 1)

        bar = QFrame()
        bar.setFixedHeight(56)
        bar.setStyleSheet(f"background:{WHITE}; border-top:1px solid {SILVER_300};")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 8, 18, 8)
        bl.addStretch(1)
        btn_cancel = QPushButton(tr("Cancelar"))
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setStyleSheet(btn_secondary())
        btn_cancel.clicked.connect(self.reject)
        bl.addWidget(btn_cancel)
        self.btn_aplicar = QPushButton(tr("Aplicar"))
        self.btn_aplicar.setCursor(Qt.PointingHandCursor)
        self.btn_aplicar.setStyleSheet(BTN_PRIMARY_SS)
        self.btn_aplicar.clicked.connect(self._aplicar)
        bl.addWidget(self.btn_aplicar)
        v.addWidget(bar)

    def modo(self) -> str:
        return next(k for k, rb in self.radios.items() if rb.isChecked())

    # ── Vista previa ─────────────────────────────────────────────────────
    def _recalcular(self):
        self._timer.stop()
        objetivo = parse_num_opt(self.inp.text(), self.moneda)
        if objetivo is None or objetivo <= 0:
            self.propuesta = None
            self.lbl_prev.setText(tr("Escribe el presupuesto total que quieres."))
            self.btn_aplicar.setEnabled(False)
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        conn = get_db()
        try:
            self.propuesta = aj.proponer(conn, self.pid, objetivo, self.modo(),
                                         self.ids)
        finally:
            conn.rollback()
            conn.close()
            QApplication.restoreOverrideCursor()
        self._pintar()

    def _pintar(self):
        p = self.propuesta
        m = lambda x: fmt(x, self.moneda, self._dec)       # noqa: E731
        if not p.posible:
            self.lbl_prev.setText(tr(p.motivo).format(**p.motivo_datos))
            self.btn_aplicar.setEnabled(False)
            return
        filas = [(tr("Presupuesto total"),
                  f"{m(p.total_actual)} → <b>{m(p.total_nuevo)}</b>"),
                 (tr("Objetivo"), m(p.objetivo))]
        if p.modo == 'utilidad':
            filas.append((tr("Utilidad"), f"{p.pct_antes:g} % → <b>{p.pct_nuevo:g} %</b>"))
        else:
            filas.append((tr("Factor"), f"× {p.factor:.6f}"))
            filas.append((tr("Partidas afectadas"), str(p.n_partidas)))
            if p.sin_acu:
                filas.append((tr("Sin ACU (no cambian)"), str(p.sin_acu)))
        filas.append((tr("Diferencia que queda"),
                      f"<b>{m(p.residuo)}</b>" if p.residuo else tr("ninguna")))
        html = "<table cellspacing='0' cellpadding='2'>" + "".join(
            f"<tr><td style='color:{SLATE_500}; padding-right:14px;'>{a}</td>"
            f"<td align='right'>{b}</td></tr>" for a, b in filas) + "</table>"
        if p.residuo:
            if p.modo == 'utilidad':
                expl = tr("El % de utilidad va con dos decimales, como lo muestra"
                          " el pie: no se llega al céntimo exacto.")
            else:
                expl = tr("Las cantidades del ACU y los precios unitarios se"
                          " redondean a los decimales de la configuración: no"
                          " se llega al céntimo exacto. Es el total más cercano.")
            html += f"<p style='color:{SLATE_300}; font-size:10px;'>{expl}</p>"
        self.lbl_prev.setText(html)
        self.btn_aplicar.setEnabled(True)

    # ── Aplicar ──────────────────────────────────────────────────────────
    def _aplicar(self):
        if self._timer.isActive():
            self._recalcular()
        p = self.propuesta
        if p is None or not p.posible:
            return
        conn = get_db()
        try:
            self.total_final = aj.aplicar(conn, p)
            conn.commit()
        except Exception as e:
            conn.rollback()
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self, tr("Ajustar a un importe"),
                                 tr("No se pudo guardar:\n{e}").format(e=e))
            return
        finally:
            conn.close()
        self.accept()
