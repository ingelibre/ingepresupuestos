# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""recursos_view — Catálogo de Insumos (≈ recursos.html de Flask).

Lista todos los recursos del catálogo (MO/MAT/EQ) con filtros, KPIs, edición
inline del precio, CRUD completo (nuevo/editar/duplicar/eliminar) y
import/export Excel. Reusa el pool de Índices INEI del recurso_selector.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QModelIndex, QRect, QTimer, Signal
from PySide6.QtGui import (
    QFont, QKeySequence, QShortcut, QColor, QPalette, QPainter,
)
from PySide6.QtWidgets import (
    QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QComboBox,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QMessageBox, QFileDialog, QDialog, QDialogButtonBox, QFormLayout,
    QSizePolicy, QStyledItemDelegate, QStyle, QStyleOptionViewItem, QApplication,
)

from core.database import get_db, _siguiente_codigo_inei
from views._catalogo_base import (CatalogoTablaMixin, UnidadSuperindiceMixin,
                                 poner_completador_proveedores)
from core.config import TIPOS_RECURSO, INEI_DEFAULT
from utils.formatting import fmt, parse_num, moneda_defecto
from widgets.num_item import NumItem
from utils.icons import icon
from utils.theme import C
from utils.i18n import N_, tr
from views.unidades_dialog import poner_lista


# ── Paleta — aliases de los tokens centralizados (utils/theme.py) ───────────
BLUE_500   = C.brand            # naranja marca (legacy name)
SLATE_700  = C.text
SLATE_500  = C.text_secondary
SLATE_300  = C.text_muted
SILVER_100 = C.bg
SILVER_200 = C.surface_subtle
SILVER_300 = C.border
GREEN_500  = "#68B723"
RED_500    = C.error

# Tonos para los badges MO/MAT/EQ (canónicos en el tema)
TIPO_FONDO = {'MO': C.mo_bg, 'MAT': C.mat_bg, 'EQ': C.eq_bg, 'SC': C.sc_bg}
TIPO_TEXTO = {'MO': C.mo_fg, 'MAT': C.mat_fg, 'EQ': C.eq_fg, 'SC': C.sc_fg}
TIPO_LARGO = {
    'MO': N_('Mano de Obra'),
    'MAT': N_('Material'),
    'EQ': N_('Equipo / Herram.'),
    'SC': N_('Sub-contrato / Servicio'),
}


# ── Catálogo de Índices Unificados INEI ──────────────────────────────────────
# Estaba escrito a mano aquí Y otra vez en core/indices_inei.py: dos copias de
# la misma lista, la forma exacta que ya nos costó la regla de la cuadrilla.
# Ahora las dos vistas leen la tabla `indices_inei`, que es la única verdad y
# la única que refleja los índices que el usuario da de alta.
def catalogo_inei() -> list[tuple[str, str]]:
    """El catálogo vigente de índices unificados, como (código, nombre)."""
    from core.indices_inei import catalogo
    return catalogo()


def nombre_inei(codigo: str) -> str:
    """Nombre de un índice, o cadena vacía si no está en el catálogo."""
    return dict(catalogo_inei()).get(str(codigo or '').strip(), '')


# ── Delegate: badge de tipo (píldora coloreada) ──────────────────────────────
class _TipoBadgeDelegate(QStyledItemDelegate):
    """Pinta una píldora coloreada con MO/MAT/EQ — sin fondo de fila alterno."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        QApplication.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        tipo = (index.data(Qt.DisplayRole) or "").strip()
        if not tipo:
            return

        bg = QColor(TIPO_FONDO.get(tipo, '#EEEEEE'))
        fg = QColor(TIPO_TEXTO.get(tipo, '#444444'))

        rect = option.rect
        cx = rect.center().x()
        cy = rect.center().y()
        w, h = 38, 18
        pill = QRect(cx - w // 2, cy - h // 2, w, h)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setBrush(bg)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(pill, 9, 9)
        painter.setPen(fg)
        f = painter.font()
        f.setBold(True)
        f.setPointSize(9)
        painter.setFont(f)
        painter.drawText(pill, Qt.AlignCenter, tipo)
        painter.restore()


# ── Diálogo: formulario de recurso (nuevo / editar) ──────────────────────────
class RecursoFormDialog(UnidadSuperindiceMixin, QDialog):
    """Form para crear o editar un recurso del catálogo."""

    def __init__(self, parent=None, recurso: dict | None = None):
        super().__init__(parent)
        self.recurso = recurso or {}
        self.es_edicion = bool(recurso and recurso.get('id'))
        self.setWindowTitle(tr("Editar insumo") if self.es_edicion else tr("Nuevo insumo"))
        self.setMinimumWidth(480)
        self._build()
        if self.es_edicion:
            self._cargar()
        else:
            self._on_tipo_change()  # preselecciona índice por defecto

    def _build(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)

        # Cabecera color marca
        head = QFrame()
        head.setStyleSheet(
            f"QFrame {{ background:{SLATE_500}; border-radius:6px; }}"
            f"QLabel {{ color:white; padding:8px 12px; font-weight:600; font-size:13px; }}"
        )
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        ico_h = QLabel()
        ico_h.setPixmap(icon("editar" if self.es_edicion else "add").pixmap(20, 20))
        hl.addWidget(ico_h)
        hl.addWidget(QLabel(tr("Editar insumo") if self.es_edicion else tr("Nuevo insumo")))
        v.addWidget(head)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.setContentsMargins(0, 4, 0, 4)
        form.setSpacing(8)

        # Tipo
        self.cmb_tipo = QComboBox()
        for t in TIPOS_RECURSO:
            self.cmb_tipo.addItem(f"{t} — {tr(TIPO_LARGO[t])}", t)
        self.cmb_tipo.currentIndexChanged.connect(self._on_tipo_change)
        form.addRow(tr("Tipo *:"), self.cmb_tipo)

        # Índice INEI
        self.cmb_inei = QComboBox()
        self.cmb_inei.setEditable(True)
        self.cmb_inei.addItem(tr("— Seleccione índice INEI —"), "")
        for cod, desc in catalogo_inei():
            self.cmb_inei.addItem(f"{cod} — {desc}", cod)
        self.cmb_inei.addItem(tr("Otro (ingresar manualmente)"), "OTRO")
        self.cmb_inei.currentIndexChanged.connect(self._on_inei_change)
        form.addRow(tr("Índice INEI *:"), self.cmb_inei)

        self.inp_inei_libre = QLineEdit()
        self.inp_inei_libre.setPlaceholderText(tr("Código de 2 dígitos, ej: 15"))
        self.inp_inei_libre.setMaxLength(4)   # «47-1»
        self.inp_inei_libre.setVisible(False)
        self.inp_inei_libre.textChanged.connect(self._auto_codigo)
        form.addRow("", self.inp_inei_libre)

        # Código + bloqueo manual
        cod_row = QHBoxLayout()
        cod_row.setContentsMargins(0, 0, 0, 0)
        cod_row.setSpacing(6)
        self.inp_codigo = QLineEdit()
        self.inp_codigo.setMaxLength(7)
        self.inp_codigo.setPlaceholderText(tr("Se genera al elegir el índice"))
        self.inp_codigo.setReadOnly(True)
        self._codigo_lock_style(True)
        self.btn_codigo_manual = QPushButton(tr("Editar"))
        # Ancho al contenido y alto del campo de al lado: con 56 px fijos el
        # texto salía cortado («dita») y el botón sobresalía 8 px por abajo.
        self.btn_codigo_manual.setMinimumWidth(72)
        # El QSS global pone min-height 28 + padding 4 al botón (38 px) y el
        # campo mide 27: se iguala rebajando esas dos medidas, sin tocar
        # colores ni borde, que siguen viniendo del QSS.
        self.btn_codigo_manual.setStyleSheet(
            "QPushButton { min-height:19px; padding:3px 12px; }")
        self.btn_codigo_manual.setCursor(Qt.PointingHandCursor)
        self.btn_codigo_manual.setToolTip(tr("Editar manualmente"))
        self.btn_codigo_manual.clicked.connect(self._toggle_codigo_manual)
        cod_row.addWidget(self.inp_codigo, 1)
        cod_row.addWidget(self.btn_codigo_manual)
        wcod = QWidget()
        wcod.setLayout(cod_row)
        form.addRow(tr("Código:"), wcod)
        self._codigo_manual = False

        # Descripción
        self.inp_desc = QLineEdit()
        self.inp_desc.setPlaceholderText(tr("Descripción del insumo"))
        form.addRow(tr("Descripción *:"), self.inp_desc)

        # Unidad
        self.inp_unidad = QLineEdit()
        self.inp_unidad.setPlaceholderText("hh · m³ · kg · glb …")
        poner_lista(self.inp_unidad)
        self.inp_unidad.textEdited.connect(self._auto_superindice_unidad)
        form.addRow(tr("Unidad:"), self.inp_unidad)

        # Precio
        self.inp_precio = QLineEdit("0.00")
        self.inp_precio.setMaximumWidth(140)
        form.addRow(tr("Precio:"), self.inp_precio)

        # Proveedor (issue #60): texto libre, autocompleta con los ya escritos
        # para que «Ferretería Sol» no termine en tres grupos distintos.
        self.inp_proveedor = QLineEdit()
        self.inp_proveedor.setPlaceholderText(tr("Opcional: a quién se le compra"))
        poner_completador_proveedores(self.inp_proveedor)
        form.addRow(tr("Proveedor:"), self.inp_proveedor)

        v.addLayout(form)

        # Mensaje de error
        self.lbl_err = QLabel("")
        self.lbl_err.setStyleSheet(f"color:{RED_500}; font-size:12px; padding:2px 0;")
        v.addWidget(self.lbl_err)

        # Botones
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).setText(
            tr("Guardar cambios") if self.es_edicion else tr("Crear insumo")
        )
        btns.accepted.connect(self._aceptar)
        btns.rejected.connect(self.reject)
        v.addWidget(btns)

    def _codigo_lock_style(self, locked: bool):
        if locked:
            self.inp_codigo.setStyleSheet(
                f"QLineEdit {{ background:{SILVER_100}; color:{SLATE_300}; "
                "border:1px solid #D4D4D4; border-radius:4px; padding:4px 8px; "
                "font-family: monospace; }"
            )
        else:
            self.inp_codigo.setStyleSheet(
                "QLineEdit { background:white; border:1px solid #C0621A; "
                "border-radius:4px; padding:4px 8px; font-family: monospace; }"
            )

    def _toggle_codigo_manual(self):
        self._codigo_manual = not self._codigo_manual
        self.inp_codigo.setReadOnly(not self._codigo_manual)
        self._codigo_lock_style(not self._codigo_manual)
        self.btn_codigo_manual.setText(tr("Auto") if self._codigo_manual else tr("Editar"))
        self.btn_codigo_manual.setToolTip(
            tr("Volver a auto-generado") if self._codigo_manual else tr("Editar manualmente")
        )

    def _on_tipo_change(self):
        if self.es_edicion:
            return  # no auto-modificar al editar
        tipo = self.cmb_tipo.currentData()
        inei_def = INEI_DEFAULT.get(tipo, '39')
        for i in range(self.cmb_inei.count()):
            if self.cmb_inei.itemData(i) == inei_def:
                self.cmb_inei.setCurrentIndex(i)
                return

    def _on_inei_change(self):
        es_otro = self.cmb_inei.currentData() == 'OTRO'
        self.inp_inei_libre.setVisible(es_otro)
        if es_otro:
            self.inp_inei_libre.setFocus()
            return
        self._auto_codigo()

    def _inei_actual(self) -> str:
        v = self.cmb_inei.currentData() or ''
        if v == 'OTRO':
            return self.inp_inei_libre.text().strip()
        return v

    def _auto_codigo(self):
        if self._codigo_manual:
            return
        inei = self._inei_actual()
        from core.indices_inei import es_codigo_iu
        if es_codigo_iu(inei):
            conn = get_db()
            self.inp_codigo.setText(_siguiente_codigo_inei(conn, inei))
            conn.close()
        else:
            if not self.es_edicion:
                self.inp_codigo.clear()

    def _cargar(self):
        r = self.recurso
        for i in range(self.cmb_tipo.count()):
            if self.cmb_tipo.itemData(i) == r.get('tipo'):
                self.cmb_tipo.setCurrentIndex(i)
                break
        ind = (r.get('indice_inei') or
               (r.get('codigo', '')[:2] if r.get('codigo') and len(r.get('codigo')) >= 2 else ''))
        encontrado = False
        for i in range(self.cmb_inei.count()):
            if self.cmb_inei.itemData(i) == ind:
                self.cmb_inei.setCurrentIndex(i)
                encontrado = True
                break
        if not encontrado and ind:
            for i in range(self.cmb_inei.count()):
                if self.cmb_inei.itemData(i) == 'OTRO':
                    self.cmb_inei.setCurrentIndex(i)
                    self.inp_inei_libre.setText(ind)
                    break
        self.inp_codigo.setText(r.get('codigo', '') or '')
        self.inp_desc.setText(r.get('descripcion', '') or '')
        self.inp_unidad.setText(r.get('unidad', '') or '')
        precio = r.get('precio', 0) or 0
        self.inp_precio.setText(f"{float(precio):.2f}")
        self.inp_proveedor.setText(r.get('proveedor', '') or '')

    def _aceptar(self):
        desc = self.inp_desc.text().strip()
        if not desc:
            self.lbl_err.setText(tr("La descripción es obligatoria."))
            self.inp_desc.setFocus()
            return

        inei = self._inei_actual()
        from core.indices_inei import codigo_iu, es_codigo_iu
        if not es_codigo_iu(inei):
            self.lbl_err.setText(tr("El Índice INEI es obligatorio: dos dígitos, o con su "
                                    "guion como el 47-1."))
            self.cmb_inei.setFocus()
            return
        inei = codigo_iu(inei)

        tipo = self.cmb_tipo.currentData()
        unidad = self.inp_unidad.text().strip()
        precio = parse_num(self.inp_precio.text())
        codigo = self.inp_codigo.text().strip()
        proveedor = self.inp_proveedor.text().strip()

        conn = get_db()
        if not codigo:
            codigo = _siguiente_codigo_inei(conn, inei)

        # Para overhead (% MO / % MAT / % EQ) el precio debe ser 0
        if unidad.startswith('%'):
            precio = 0.0

        try:
            if self.es_edicion:
                conn.execute(
                    "UPDATE recursos SET codigo=?, descripcion=?, tipo=?, unidad=?, "
                    "precio=?, indice_inei=?, proveedor=? WHERE id=?",
                    (codigo, desc, tipo, unidad, precio, inei, proveedor,
                     self.recurso['id'])
                )
                self.recurso_id = self.recurso['id']
            else:
                cur = conn.execute(
                    "INSERT INTO recursos "
                    "(codigo, descripcion, tipo, unidad, precio, indice_inei, proveedor) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (codigo, desc, tipo, unidad, precio, inei, proveedor)
                )
                self.recurso_id = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
        self.accept()


# ── Vista principal del catálogo ─────────────────────────────────────────────
#: Columna del proveedor (al final; oculta si ningún insumo tiene) y valor del
#: filtro «Sin proveedor» (no puede chocar con un nombre real).
_COL_PROV = 7
_SIN_PROVEEDOR = "\x00sin"


class RecursosView(CatalogoTablaMixin, QWidget):
    """Catálogo de Insumos — lista, filtros, KPIs y CRUD completo."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setProperty("vista_nombre", "recursos")
        self._row_ids: list[int] = []
        self._build()
        self.cargar()

    # -- construcción UI -------------------------------------------------------
    def _build(self):
        layout, top, pie = self._armar_marco_catalogo("paquete", tr("Catálogo de Insumos"), tr("{n} insumos").format(n=0))

        self.btn_nuevo = self._mk_btn(tr("Nuevo insumo"), primary=True, icon_name="add", on_dark=True)
        self.btn_nuevo.clicked.connect(self._nuevo)
        top.addWidget(self.btn_nuevo)

        # Menú Importar (Excel / JSON)
        from PySide6.QtWidgets import QMenu as _QMenu
        self.btn_import = self._mk_btn(tr("Importar ▾"), icon_name="importar", on_dark=True)
        menu_imp = _QMenu(self.btn_import)
        a_xlsx_i = menu_imp.addAction(icon("xlsx"), tr("Desde Excel (.xlsx)"))
        a_xlsx_i.triggered.connect(self._importar_excel)
        a_json_i = menu_imp.addAction(icon("rep-presupuesto"), tr("Desde JSON (.json)"))
        a_json_i.triggered.connect(self._importar_json)
        self.btn_import.setMenu(menu_imp)
        top.addWidget(self.btn_import)

        # Menú Exportar (Excel / JSON)
        self.btn_export = self._mk_btn(tr("Exportar ▾"), icon_name="exportar", on_dark=True)
        menu_exp = _QMenu(self.btn_export)
        a_xlsx_e = menu_exp.addAction(icon("xlsx"), tr("A Excel (.xlsx) — vista filtrada"))
        a_xlsx_e.triggered.connect(self._exportar_excel)
        a_json_e = menu_exp.addAction(icon("rep-presupuesto"), tr("A JSON (.json) — catálogo completo"))
        a_json_e.triggered.connect(self._exportar_json)
        self.btn_export.setMenu(menu_exp)
        top.addWidget(self.btn_export)

        self.btn_unidades = self._mk_btn(tr("Unidades…"), on_dark=True)
        self.btn_unidades.setToolTip(tr("Dónde se usa cada unidad, reemplazarla, quitarla de la "
                                        "lista o unir las repetidas (M2, m2, m²)"))
        self.btn_unidades.clicked.connect(self._gestor_unidades)
        top.addWidget(self.btn_unidades)

        # ── Tarjetas KPI ──
        self.kpi_total = self._mk_kpi(tr("Insumos"), "0", SLATE_500)
        self.kpi_mo = self._mk_kpi(tr("Mano de Obra"), "0", TIPO_TEXTO['MO'])
        self.kpi_mat = self._mk_kpi(tr("Materiales"), "0", TIPO_TEXTO['MAT'])
        self.kpi_eq = self._mk_kpi(tr("Equipos"), "0", TIPO_TEXTO['EQ'])
        self.kpi_sc = self._mk_kpi(tr("Sub-contratos"), "0", TIPO_TEXTO['SC'])
        from utils.theme import accent_color as _acc
        self.kpi_valor = self._mk_kpi(tr("Valor catálogo"), fmt(0, moneda_defecto()), _acc())
        for k in (self.kpi_total, self.kpi_mo, self.kpi_mat,
                  self.kpi_eq, self.kpi_sc, self.kpi_valor):
            pie.addWidget(k)
        pie.addStretch(1)

        # ── Filtros ──
        filt_card = QFrame()
        filt_card.setStyleSheet(
            f"QFrame {{ background:white; border:1px solid {SILVER_300}; border-radius:6px; }}"
        )
        fl = QHBoxLayout(filt_card)
        fl.setContentsMargins(10, 8, 10, 8)
        fl.setSpacing(8)

        ico_search = QLabel()
        ico_search.setPixmap(icon("buscar").pixmap(18, 18))
        ico_search.setFixedSize(20, 20)
        fl.addWidget(ico_search)
        self.inp_q = QLineEdit()
        self.inp_q.setPlaceholderText(tr("Buscar por descripción o código…"))
        self.inp_q.setClearButtonEnabled(True)
        self._timer_q = QTimer(self)
        self._timer_q.setSingleShot(True)
        self._timer_q.timeout.connect(self.cargar)
        self.inp_q.textChanged.connect(lambda _: self._timer_q.start(250))
        fl.addWidget(self.inp_q, 2)

        self.cmb_tipo = QComboBox()
        self.cmb_tipo.addItem(tr("Todos los tipos"), "")
        for t in TIPOS_RECURSO:
            self.cmb_tipo.addItem(tr(TIPO_LARGO[t]), t)
        self.cmb_tipo.currentIndexChanged.connect(self.cargar)
        fl.addWidget(self.cmb_tipo)

        self.cmb_inei = QComboBox()
        self.cmb_inei.addItem(tr("Todos los índices INEI"), "")
        for cod, desc in catalogo_inei():
            self.cmb_inei.addItem(f"{cod} — {desc}", cod)
        self.cmb_inei.currentIndexChanged.connect(self.cargar)
        fl.addWidget(self.cmb_inei)

        self.cmb_uso = QComboBox()
        self.cmb_uso.addItem(tr("Todos"), "")
        self.cmb_uso.addItem(tr("En uso"), "usados")
        self.cmb_uso.addItem(tr("Sin uso"), "no_usados")
        self.cmb_uso.currentIndexChanged.connect(self.cargar)
        fl.addWidget(self.cmb_uso)

        # Proveedor (issue #60): solo aparece cuando algún insumo tiene uno;
        # quien no usa proveedores no ve ni el filtro ni la columna.
        self.cmb_prov = QComboBox()
        # Ancho propio, no el del proveedor más largo (ver cmb_prov_ins).
        self.cmb_prov.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_prov.setMinimumContentsLength(20)
        self.cmb_prov.addItem(tr("Todos los proveedores"), "")
        self.cmb_prov.currentIndexChanged.connect(self.cargar)
        self.cmb_prov.setVisible(False)
        fl.addWidget(self.cmb_prov)

        self.btn_limpiar = self._mk_btn(tr("Limpiar"), icon_name="limpiar")
        self.btn_limpiar.clicked.connect(self._limpiar_filtros)
        fl.addWidget(self.btn_limpiar)

        layout.addWidget(filt_card)

        # ── Tabla ──
        self.tbl = QTableWidget(0, 8)
        self.tbl.setHorizontalHeaderLabels(
            [tr("Código"), tr("Tipo"), tr("Descripción"), tr("Unidad"), tr("Precio"), "INEI", tr("Usos"),
             tr("Proveedor")]
        )
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)  # solo Precio editable (controlado)
        self.tbl.setSortingEnabled(True)
        self.tbl.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tbl.customContextMenuRequested.connect(self._menu_contextual)
        self.tbl.cellDoubleClicked.connect(self._on_double_click)
        self.tbl.itemChanged.connect(self._on_item_changed)
        self.tbl.setItemDelegateForColumn(1, _TipoBadgeDelegate(self.tbl))
        # «Usos» cuenta líneas de ACU de proyectos, no la biblioteca: no es el
        # mismo número que el resumen de «¿Dónde se usa?», que también lista
        # los análisis de la biblioteca.
        self.tbl.horizontalHeaderItem(6).setToolTip(tr(
            "Usos: líneas de ACU de los proyectos que llevan este insumo (la "
            "biblioteca no cuenta). Clic derecho ▸ ¿Dónde se usa? para verlas "
            "junto con la biblioteca."))
        # Hint visual: doble clic edita, clic derecho menú
        self.tbl.setToolTip(tr("Doble clic: editar  ·  Clic derecho: menú  ·  Del: eliminar"))

        h = self.tbl.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Fixed)
        h.resizeSection(0, 100)
        h.setSectionResizeMode(1, QHeaderView.Fixed)
        h.resizeSection(1, 70)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        h.setSectionResizeMode(3, QHeaderView.Fixed)
        h.resizeSection(3, 70)
        h.setSectionResizeMode(4, QHeaderView.Fixed)
        h.resizeSection(4, 110)
        h.setSectionResizeMode(5, QHeaderView.Fixed)
        h.resizeSection(5, 60)
        h.setSectionResizeMode(6, QHeaderView.Fixed)
        h.setSectionResizeMode(_COL_PROV, QHeaderView.Interactive)
        h.resizeSection(_COL_PROV, 160)
        self.tbl.setColumnHidden(_COL_PROV, True)

        layout.addWidget(self.tbl, 1)

        # ── Atajos ──
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self._nuevo)
        QShortcut(QKeySequence("Delete"), self, activated=self._eliminar_seleccion)
        QShortcut(QKeySequence("F5"), self, activated=self.cargar)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=lambda: self.inp_q.setFocus())

    # -- carga / consulta ------------------------------------------------------
    def _gestor_unidades(self):
        from views.catalogo_usos_dialog import GestorUnidadesCatalogoDialog
        dlg = GestorUnidadesCatalogoDialog(self)
        dlg.exec()
        if dlg.cambios:
            self.cargar()

    def cargar(self):
        self._moneda = moneda_defecto()   # catálogo global → moneda de Configuración (#1)
        from utils.formatting import norm_busqueda
        q = norm_busqueda(self.inp_q.text().strip()) if hasattr(self, 'inp_q') else ''
        tipo = self.cmb_tipo.currentData() if hasattr(self, 'cmb_tipo') else ''
        inei = self.cmb_inei.currentData() if hasattr(self, 'cmb_inei') else ''
        uso = self.cmb_uso.currentData() if hasattr(self, 'cmb_uso') else ''
        prov = self.cmb_prov.currentData() if hasattr(self, 'cmb_prov') else ''

        sql = (
            "SELECT r.id, r.codigo, r.descripcion, r.tipo, r.unidad, r.precio, "
            "       r.indice_inei, r.proveedor, "
            "       (SELECT COUNT(*) FROM acu_items ai WHERE ai.recurso_id=r.id) AS usos "
            "FROM recursos r WHERE COALESCE(r.codigo,'') != 'SUBPARTIDA'"
        )
        params: list = []
        if q:
            sql += (" AND (_norm(r.descripcion) LIKE ? OR _norm(r.codigo) LIKE ?"
                    " OR _norm(COALESCE(r.proveedor,'')) LIKE ?)")
            like = f"%{q}%"
            params += [like, like, like]
        if tipo:
            sql += " AND r.tipo = ?"
            params.append(tipo)
        if inei:
            sql += " AND (r.indice_inei = ? OR (COALESCE(r.indice_inei,'')='' AND SUBSTR(r.codigo,1,2)=?))"
            params += [inei, inei]
        if uso == 'usados':
            sql += " AND EXISTS (SELECT 1 FROM acu_items ai WHERE ai.recurso_id=r.id)"
        elif uso == 'no_usados':
            sql += " AND NOT EXISTS (SELECT 1 FROM acu_items ai WHERE ai.recurso_id=r.id)"
        if prov == _SIN_PROVEEDOR:
            sql += " AND TRIM(COALESCE(r.proveedor,'')) = ''"
        elif prov:
            sql += " AND TRIM(r.proveedor) = ?"
            params.append(prov)
        sql += " ORDER BY r.tipo, r.codigo, r.descripcion"

        conn = get_db()
        conn.create_function("_norm", 1, norm_busqueda)
        rows = conn.execute(sql, params).fetchall()
        # KPIs globales (no afectados por filtros) — un único query
        tot = conn.execute(
            "SELECT tipo, COUNT(*) AS n, COALESCE(SUM(precio),0) AS valor "
            "FROM recursos GROUP BY tipo"
        ).fetchall()
        from core.database import proveedores_existentes
        proveedores = proveedores_existentes(conn)
        conn.close()
        self._actualizar_filtro_proveedor(proveedores)

        # ── Llenar tabla (optimizado para 7K+ filas) ──
        # Cachear colores/fuentes una sola vez
        col_codigo = QColor(SLATE_500)
        col_muted = QColor(SLATE_300)
        font_mono = QFont("monospace")
        font_pre = QFont()
        font_pre.setWeight(QFont.DemiBold)
        flag_no_edit = Qt.ItemIsSelectable | Qt.ItemIsEnabled
        flag_edit = flag_no_edit | Qt.ItemIsEditable
        align_center = Qt.AlignCenter
        tip_usos = tr("{n} líneas de ACU en proyectos (sin la biblioteca)")
        align_right = Qt.AlignRight | Qt.AlignVCenter

        self.tbl.setUpdatesEnabled(False)
        self.tbl.blockSignals(True)
        try:
            self.tbl.setSortingEnabled(False)
            self.tbl.clearContents()
            self.tbl.setRowCount(len(rows))
            self._row_ids = []
            for row, r in enumerate(rows):
                self._row_ids.append(r['id'])

                it_cod = QTableWidgetItem(r['codigo'] or '—')
                it_cod.setFont(font_mono)
                it_cod.setForeground(col_codigo)
                it_cod.setFlags(flag_no_edit)
                it_cod.setData(Qt.UserRole, r['id'])
                self.tbl.setItem(row, 0, it_cod)

                it_tipo = QTableWidgetItem(r['tipo'] or '')
                it_tipo.setTextAlignment(align_center)
                it_tipo.setFlags(flag_no_edit)
                self.tbl.setItem(row, 1, it_tipo)

                it_desc = QTableWidgetItem(r['descripcion'] or '')
                it_desc.setFlags(flag_no_edit)
                self.tbl.setItem(row, 2, it_desc)

                it_und = QTableWidgetItem(r['unidad'] or '')
                it_und.setTextAlignment(align_center)
                it_und.setFlags(flag_no_edit)
                self.tbl.setItem(row, 3, it_und)

                precio = float(r['precio'] or 0)
                it_pre = NumItem(fmt(precio, self._moneda), precio)
                it_pre.setTextAlignment(align_right)
                es_overhead = (r['unidad'] or '').startswith('%')
                if es_overhead:
                    it_pre.setFlags(flag_no_edit)
                    it_pre.setForeground(col_muted)
                else:
                    it_pre.setFlags(flag_edit)
                    it_pre.setFont(font_pre)
                self.tbl.setItem(row, 4, it_pre)

                cod_inei = r['indice_inei']
                it_inei = QTableWidgetItem(cod_inei or '')
                it_inei.setTextAlignment(align_center)
                it_inei.setFlags(flag_no_edit)
                self.tbl.setItem(row, 5, it_inei)

                usos = r['usos'] or 0
                it_usos = NumItem(str(usos) if usos else '—', usos)
                it_usos.setTextAlignment(align_center)
                it_usos.setFlags(flag_no_edit)
                it_usos.setToolTip(tip_usos.format(n=usos))
                if usos == 0:
                    it_usos.setForeground(col_muted)
                self.tbl.setItem(row, 6, it_usos)

                it_prov = QTableWidgetItem((r['proveedor'] or '').strip())
                it_prov.setFlags(flag_no_edit)
                self.tbl.setItem(row, _COL_PROV, it_prov)

            self.tbl.setSortingEnabled(True)
        finally:
            self.tbl.blockSignals(False)
            self.tbl.setUpdatesEnabled(True)

        # ── KPIs ──
        n_total = sum(r['n'] for r in tot) or 0
        n_mo = next((r['n'] for r in tot if r['tipo'] == 'MO'), 0)
        n_mat = next((r['n'] for r in tot if r['tipo'] == 'MAT'), 0)
        n_eq = next((r['n'] for r in tot if r['tipo'] == 'EQ'), 0)
        n_sc = next((r['n'] for r in tot if r['tipo'] == 'SC'), 0)
        valor = sum(r['valor'] for r in tot) or 0.0
        self.kpi_total.lbl_valor.setText(str(n_total))
        self.kpi_mo.lbl_valor.setText(str(n_mo))
        self.kpi_mat.lbl_valor.setText(str(n_mat))
        self.kpi_eq.lbl_valor.setText(str(n_eq))
        self.kpi_sc.lbl_valor.setText(str(n_sc))
        self.kpi_valor.lbl_valor.setText(fmt(valor, self._moneda))

        n_filt = len(rows)
        if n_filt == n_total:
            self.lbl_subt.setText(
                tr("1 insumo") if n_total == 1 else tr("{n} insumos").format(n=n_total))
        else:
            self.lbl_subt.setText(
                tr("{n} de {total} insumos").format(n=n_filt, total=n_total))

    def _actualizar_filtro_proveedor(self, proveedores: list[str]):
        """Rellena el filtro de proveedor sin perder la elección, y muestra
        filtro y columna solo si algún insumo tiene proveedor (issue #60)."""
        if not hasattr(self, 'cmb_prov'):
            return
        actual = self.cmb_prov.currentData() or ''
        hay = bool(proveedores)
        self.cmb_prov.blockSignals(True)
        try:
            self.cmb_prov.clear()
            self.cmb_prov.addItem(tr("Todos los proveedores"), "")
            for p in proveedores:
                self.cmb_prov.addItem(p, p)
            if hay:
                self.cmb_prov.addItem(tr("Sin proveedor"), _SIN_PROVEEDOR)
            i = self.cmb_prov.findData(actual)
            self.cmb_prov.setCurrentIndex(i if i >= 0 else 0)
        finally:
            self.cmb_prov.blockSignals(False)
        self.cmb_prov.setVisible(hay or bool(actual))
        self.tbl.setColumnHidden(_COL_PROV, not hay)

    # -- helper: obtener rid robusto a sorting --------------------------------
    # -- edición inline del precio --------------------------------------------
    def _on_item_changed(self, item: QTableWidgetItem):
        if item.column() != 4:
            return
        rid = self._rid_at(item.row())
        if rid is None:
            return
        nuevo = parse_num(item.text())
        anterior = float(item.data(Qt.UserRole) or 0)
        if abs(nuevo - anterior) < 0.0001:
            self.tbl.blockSignals(True)
            item.setText(fmt(anterior, self._moneda))
            self.tbl.blockSignals(False)
            return
        conn = get_db()
        conn.execute("UPDATE recursos SET precio=? WHERE id=?", (nuevo, rid))
        conn.commit()
        conn.close()
        self.tbl.blockSignals(True)
        item.setData(Qt.UserRole, nuevo)
        item.setText(fmt(nuevo, self._moneda))
        self.tbl.blockSignals(False)

    def _on_double_click(self, row: int, col: int):
        if col == 4:
            it = self.tbl.item(row, col)
            if it and (it.flags() & Qt.ItemIsEditable):
                self.tbl.editItem(it)
            return
        rid = self._rid_at(row)
        if rid is not None:
            self._editar_id(rid)

    # -- CRUD ------------------------------------------------------------------
    def _nuevo(self):
        dlg = RecursoFormDialog(self)
        if dlg.exec() == QDialog.Accepted:
            self.cargar()

    def _editar_id(self, rid: int):
        conn = get_db()
        r = conn.execute(
            "SELECT id, codigo, descripcion, tipo, unidad, precio, indice_inei, "
            "proveedor FROM recursos WHERE id=?", (rid,)
        ).fetchone()
        conn.close()
        if not r:
            return
        dlg = RecursoFormDialog(self, recurso=dict(r))
        if dlg.exec() == QDialog.Accepted:
            self.cargar()

    def _duplicar_id(self, rid: int):
        conn = get_db()
        r = conn.execute(
            "SELECT codigo, descripcion, tipo, unidad, precio, indice_inei, "
            "proveedor FROM recursos WHERE id=?", (rid,)
        ).fetchone()
        if not r:
            conn.close()
            return
        inei = r['indice_inei'] or (r['codigo'][:2] if r['codigo'] else '39')
        nuevo_cod = _siguiente_codigo_inei(conn, inei)
        conn.execute(
            "INSERT INTO recursos (codigo, descripcion, tipo, unidad, precio, indice_inei, "
            "proveedor) VALUES (?,?,?,?,?,?,?)",
            (nuevo_cod, r['descripcion'] + " (copia)", r['tipo'],
             r['unidad'], r['precio'], inei, r['proveedor'] or '')
        )
        conn.commit()
        conn.close()
        self.cargar()

    def _eliminar_id(self, rid: int):
        self._eliminar_ids([rid])

    def _eliminar_ids(self, ids: list[int]):
        if not ids:
            return
        conn = get_db()
        try:
            placeholders = ','.join('?' * len(ids))
            usados = conn.execute(
                f"SELECT r.id, r.descripcion, COUNT(ai.id) AS n "
                f"FROM recursos r LEFT JOIN acu_items ai ON ai.recurso_id = r.id "
                f"WHERE r.id IN ({placeholders}) GROUP BY r.id HAVING n > 0",
                ids
            ).fetchall()
            if usados:
                # En uso (#70): decir dónde y ofrecer reemplazarlo, no solo negarse.
                libres = [i for i in ids if i not in {u['id'] for u in usados}]
                conn.close()
                conn = None
                que = self._preguntar_en_uso(usados, len(libres))
                if que == 'donde':
                    self._donde_se_usa_id(usados[0]['id'])
                elif que == 'reemplazar':
                    self._reemplazar_id(usados[0]['id'])
                elif que == 'libres' and libres:
                    self._eliminar_ids(libres)
                return
            n = len(ids)
            msg = (tr("¿Eliminar {n} insumos del catálogo?").format(n=n) if n > 1
                   else tr("¿Eliminar este insumo del catálogo?"))
            # Los CU de la biblioteca lo pierden en cascada: que se sepa antes.
            n_cu = conn.execute(
                f"SELECT COUNT(DISTINCT cu_id) FROM biblioteca_acu_items"
                f" WHERE recurso_id IN ({placeholders})", ids).fetchone()[0]
            if n_cu:
                msg += "\n\n" + tr("Se quitará también de {n} costos unitarios de la "
                                   "biblioteca.").format(n=n_cu)
            res = QMessageBox.question(self, tr("Confirmar eliminación"), msg,
                                       QMessageBox.Yes | QMessageBox.No)
            if res != QMessageBox.Yes:
                return
            conn.execute(f"DELETE FROM recursos WHERE id IN ({placeholders})", ids)
            conn.commit()
        finally:
            if conn is not None:
                conn.close()
        self.cargar()

    def _preguntar_en_uso(self, usados, n_libres: int) -> str | None:
        """Qué hacer con insumos en uso: 'donde' | 'reemplazar' | 'libres' | None."""
        detalle = "\n".join(f"  • {u['descripcion']}  " + tr("({n} usos)").format(n=u['n'])
                            for u in usados[:5])
        if len(usados) > 5:
            detalle += "\n  " + tr("…y {n} más.").format(n=len(usados) - 5)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(tr("Insumo en uso"))
        box.setText(tr("{n} recurso(s) están en uso por análisis de costos:\n\n{detalle}").format(
            n=len(usados), detalle=detalle))
        botones = {}
        if len(usados) == 1:
            box.setInformativeText(tr("Puede ver dónde se usa o reemplazarlo por otro insumo en "
                                      "todos los ACU; después se elimina."))
            botones[box.addButton(tr("¿Dónde se usa?"), QMessageBox.ActionRole)] = 'donde'
            botones[box.addButton(tr("Reemplazar por…"), QMessageBox.AcceptRole)] = 'reemplazar'
        else:
            box.setInformativeText(tr("Para ver dónde se usa uno o reemplazarlo, use el clic "
                                      "derecho sobre él."))
        if n_libres:
            botones[box.addButton(tr("Eliminar los {n} sin uso").format(n=n_libres),
                                  QMessageBox.DestructiveRole)] = 'libres'
        box.addButton(tr("Cancelar"), QMessageBox.RejectRole)
        box.exec()
        return botones.get(box.clickedButton())

    def _donde_se_usa_id(self, rid: int):
        from views.catalogo_usos_dialog import donde_se_usa_recurso
        donde_se_usa_recurso(self, rid).exec()

    def _reemplazar_id(self, rid: int):
        from views.catalogo_usos_dialog import ReemplazarRecursoDialog, texto_resultado_recurso
        dlg = ReemplazarRecursoDialog(self, rid)
        if dlg.exec() and dlg.resultado:
            QMessageBox.information(self, tr("Reemplazar insumo"),
                                    texto_resultado_recurso(dlg.resultado))
            self.cargar()

    # -- filtros ---------------------------------------------------------------
    def _limpiar_filtros(self):
        self.inp_q.blockSignals(True)
        self.inp_q.clear()
        self.inp_q.blockSignals(False)
        self.cmb_tipo.setCurrentIndex(0)
        self.cmb_inei.setCurrentIndex(0)
        self.cmb_uso.setCurrentIndex(0)
        self.cmb_prov.setCurrentIndex(0)
        self.cargar()

    # -- import / export Excel -------------------------------------------------
    def _exportar_excel(self):
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        except ImportError:
            QMessageBox.warning(self, "openpyxl no instalado",
                                "Instale openpyxl para exportar:\n\npip install openpyxl")
            return

        ruta, _ = QFileDialog.getSaveFileName(
            self, "Exportar catálogo de insumos",
            "catalogo_insumos.xlsx", "Excel (*.xlsx)"
        )
        if not ruta:
            return
        if not ruta.lower().endswith(".xlsx"):
            ruta += ".xlsx"

        # Exporta lo que esté visible (respeta filtros actuales)
        filas = []
        for row in range(self.tbl.rowCount()):
            rid = self._rid_at(row)
            if rid:
                filas.append(rid)

        if not filas:
            QMessageBox.information(self, "Sin datos", "No hay insumos para exportar.")
            return

        conn = get_db()
        placeholders = ','.join('?' * len(filas))
        rows = conn.execute(
            f"SELECT codigo, descripcion, tipo, unidad, precio, indice_inei, proveedor "
            f"FROM recursos WHERE id IN ({placeholders}) "
            f"ORDER BY tipo, codigo, descripcion",
            filas
        ).fetchall()
        conn.close()

        wb = Workbook()
        ws = wb.active
        ws.title = "Insumos"
        head_fill = PatternFill("solid", fgColor="485A6C")
        head_font = Font(bold=True, color="FFFFFF", size=11)
        thin = Side(style="thin", color="D4D4D4")
        bd = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center")
        right = Alignment(horizontal="right", vertical="center")

        headers = ["Código", "Tipo", "Descripción", "Unidad", "Precio", "Índice INEI"]
        # La columna Proveedor va solo si alguno tiene (issue #60); el
        # importador de Excel la reconoce por su título.
        con_prov = any((r['proveedor'] or '').strip() for r in rows)
        if con_prov:
            headers.append("Proveedor")
        for c, h in enumerate(headers, 1):
            cell = ws.cell(row=1, column=c, value=h)
            cell.fill = head_fill
            cell.font = head_font
            cell.alignment = center
            cell.border = bd

        for i, r in enumerate(rows, 2):
            ws.cell(row=i, column=1, value=r['codigo'] or '').border = bd
            tcell = ws.cell(row=i, column=2, value=r['tipo'] or '')
            tcell.alignment = center
            tcell.border = bd
            ws.cell(row=i, column=3, value=r['descripcion'] or '').border = bd
            ucell = ws.cell(row=i, column=4, value=r['unidad'] or '')
            ucell.alignment = center
            ucell.border = bd
            pcell = ws.cell(row=i, column=5, value=float(r['precio'] or 0))
            pcell.number_format = '#,##0.00'
            pcell.alignment = right
            pcell.border = bd
            icell = ws.cell(row=i, column=6, value=r['indice_inei'] or '')
            icell.alignment = center
            icell.border = bd
            if con_prov:
                ws.cell(row=i, column=7, value=(r['proveedor'] or '').strip()).border = bd

        widths = [12, 8, 60, 10, 14, 12] + ([28] if con_prov else [])
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[chr(64 + i)].width = w
        ws.freeze_panes = "A2"

        try:
            wb.save(ruta)
        except PermissionError:
            QMessageBox.critical(self, "Error",
                                 "No se pudo escribir el archivo. ¿Está abierto en Excel?")
            return
        QMessageBox.information(self, "Exportado",
                                f"Catálogo exportado:\n{ruta}\n\n{len(rows)} insumos.")

    def _importar_excel(self):
        # Excel con cualquier formato: el diálogo detecta la cabecera y deja
        # asignar columnas (Lista del MTOP, Menfis, SINAPI, el formato propio).
        from core.importar_excel_insumos import leer_libro
        from views.importar_excel_dialog import ImportarExcelDialog
        ruta, _ = QFileDialog.getOpenFileName(
            self, tr("Importar catálogo de insumos"), "", "Excel (*.xlsx *.xlsm *.xls)"
        )
        if not ruta:
            return
        try:
            libro = leer_libro(ruta)
        except Exception as e:
            QMessageBox.critical(self, tr("Error"),
                                 tr("No se pudo abrir el archivo:\n{e}").format(e=e))
            return
        if not any(libro.filas.values()):
            QMessageBox.warning(self, tr("Vacío"), tr("El archivo no tiene datos."))
            return
        dlg = ImportarExcelDialog(libro, self)
        if dlg.exec() != QDialog.Accepted:
            return
        self.cargar()
        QMessageBox.information(self, tr("Importación completa"), dlg.texto_resumen)

    # ── Import / Export JSON ───────────────────────────────────────────────
    def _exportar_json(self):
        from datetime import datetime as _dt
        from core.catalogos_json import exportar_recursos_json
        fecha = _dt.now().strftime("%Y%m%d_%H%M")
        sugerido = f"catalogo_insumos_{fecha}.json"
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar catálogo a JSON", sugerido, "JSON (*.json)"
        )
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            n = exportar_recursos_json(path)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo exportar:\n{e}")
            return
        QMessageBox.information(
            self, "Exportado",
            f"{n} recursos exportados a:\n{path}"
        )

    def _importar_json(self):
        from core.catalogos_json import importar_recursos_json
        path, _ = QFileDialog.getOpenFileName(
            self, "Importar catálogo desde JSON", "", "JSON (*.json)"
        )
        if not path:
            return

        # Preguntar modo
        from PySide6.QtWidgets import QMessageBox as _QMB
        res = _QMB.question(
            self, "Modo de importación",
            "¿Cómo manejar los recursos que ya existen (por código)?\n\n"
            "• Sí (Merge): actualiza los existentes con los datos del JSON\n"
            "• No (Solo nuevos): ignora los existentes, solo agrega los nuevos",
            _QMB.Yes | _QMB.No | _QMB.Cancel
        )
        if res == _QMB.Cancel:
            return
        modo = 'merge' if res == _QMB.Yes else 'solo_nuevos'

        try:
            r = importar_recursos_json(path, modo=modo)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo importar:\n{e}")
            return
        if not r['ok']:
            QMessageBox.warning(self, "Importar", r.get('msg'))
            return
        self.cargar()
        QMessageBox.information(
            self, "Importación completa",
            f"{r['msg']}\nTotal en archivo: {r['n_total']}"
        )
