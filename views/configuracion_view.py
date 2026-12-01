# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Configuración general del programa.

Vista unificada con tabs:
  - General        — decimales, apariencia
  - IA             — embebe IAView (proveedor, API key, modelos, conexión)
  - Accesibilidad  — placeholder, atajos/contraste/tamaños (próximamente)
  - Idioma         — placeholder (próximamente)

Para abrir la vista en una tab específica usar `set_tab(nombre)`.
"""
import os
import base64
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QSpinBox, QFormLayout,
    QButtonGroup, QScrollArea, QTabWidget,
    QTableWidget, QTableWidgetItem, QHeaderView,
    QDialog, QLineEdit, QComboBox, QMessageBox,
    QFileDialog,
)
from PySide6.QtCore import Qt, QByteArray
from PySide6.QtGui import QFont, QPixmap

from utils.i18n import N_, tr
from core.database import (get_db, get_decimales_ppto, set_decimales_ppto,
                           get_decimales_metrado, set_decimales_metrado,
                           get_decimales_cant_acu, set_decimales_cant_acu,
                           get_config, set_config)
from core.config import BACKUPS_DIR
from utils.theme import BTN_PRIMARY_SS
from utils.auth import (
    usuario_actual, listar_usuarios, crear_admin,
    actualizar_usuario, cambiar_password, toggle_activo, eliminar_usuario,
)

SLATE_700  = "#273445"
SLATE_500  = "#485A6C"
SLATE_300  = "#667885"
SILVER_100 = "#F8F9FA"
SILVER_300 = "#D4D4D4"
ORANGE     = "#F37329"
ORANGE_DRK = "#C0621A"
GREEN      = "#68B723"

_CARD_SS = "QFrame#cfgCard { background:white; border-radius:10px; border:1px solid #E3E6E9; }"
_SEC_SS  = (
    f"color:{SLATE_700}; font-size:13px; font-weight:700; "
    f"background:transparent; border:none;"
)
_NOTE_SS = (
    f"color:{SLATE_300}; font-size:11px; "
    f"background:transparent; border:none;"
)
_BTN_SAVE = BTN_PRIMARY_SS  # alias retro-compatible


def _fmt_rep() -> dict:
    """Formato de reportes (claves `rep_*`) — fuente única de los datos de
    empresa. `formato_propio` cae a las claves antiguas `empresa_*` si la `rep_*`
    está vacía, así que no se pierde lo ya configurado."""
    from core import pdf_reports
    return pdf_reports.formato_propio()


def _set_logo_rep(b64: str):
    """Fija/borra el logo en `rep_logo_b64` al instante (sin esperar a
    «Guardar»): es lo que hacía la versión anterior con su clave propia y
    mantener ese comportamiento evita sorpresas."""
    from core import pdf_reports
    fmt = pdf_reports.formato_propio()
    fmt['rep_logo_b64'] = b64 or ''
    pdf_reports.set_formato(fmt)


class ConfiguracionView(QWidget):

    def __init__(self, *args, ventana=None, **kwargs):
        super().__init__(*args, **kwargs)
        # La MainWindow: dueña del puente MCP (sección «Conexión con IA»).
        self._ventana = ventana
        self.setStyleSheet(f"background:{SILVER_100};")
        self._build_ui()

    # Secciones del menú lateral: clave → (título, grupo). El orden es el del
    # menú. Antes eran cuatro pestañas y la de «General» apilaba siete
    # tarjetas en un solo scroll (Marco, 8 sep 2026: «hago mucho scroll»);
    # ahora cada tarjeta es una sección, igual que «Editar formato».
    _SECCIONES = (
        ('pais',        N_("País"),                    N_("General")),
        ('empresa',     N_("Empresa"),                 N_("General")),
        ('jornada',     N_("Jornada laboral"),         N_("General")),
        ('decimales',   N_("Decimales"),               N_("General")),
        ('catalogos',   N_("Catálogos y datos"),       N_("General")),
        ('backups',     N_("Copias de seguridad"),     N_("Sistema")),
        ('exportacion', N_("Carpeta de exportación"),  N_("Sistema")),
        ('barra',       N_("Barra de título"),         N_("Sistema")),
        ('ia',          N_("Inteligencia artificial"), N_("Sistema")),
        ('complementos', N_("Complementos"),         N_("Sistema")),
        ('mcp',         N_("Conexión con IA (MCP)"),   N_("Sistema")),
        ('tuxia',       N_("Asistente Tuxia"),         N_("Sistema")),
        ('apariencia',  N_("Apariencia"),              N_("Interfaz")),
        ('atajos',      N_("Atajos de teclado"),       N_("Interfaz")),
        ('idioma',      N_("Idioma"),                  N_("Interfaz")),
        ('usuarios',    N_("Usuarios"),                N_("Cuenta")),
    )
    # Nombres viejos de pestaña que siguen llegando por `set_tab`.
    _ALIAS = {'general': 'empresa', 'accesibilidad': 'apariencia', 'datos': 'catalogos'}
    # Última sección abierta en la sesión (atributo de clase: la vista se
    # recrea al volver a entrar).
    _ultima_seccion = 'empresa'

    def _build_ui(self):
        from utils.i18n import tr
        main = QVBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        # Topbar oscuro con el título
        hdr = QFrame()
        hdr.setFixedHeight(44)
        hdr.setStyleSheet(f"background:{SLATE_700};")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(16, 0, 16, 0)
        hl.setSpacing(0)
        lbl_t = QLabel(tr("Configuración"))
        lbl_t.setStyleSheet(
            "color:white; font-size:13px; font-weight:700; letter-spacing:0.5px;"
            " background:transparent; border:none;"
        )
        hl.addWidget(lbl_t)
        hl.addStretch()
        main.addWidget(hdr)

        # Cuerpo: menú lateral + página de la sección elegida
        cuerpo = QWidget()
        cuerpo.setStyleSheet(f"background:{SILVER_100};")
        cl = QHBoxLayout(cuerpo)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)

        from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStackedWidget
        from PySide6.QtCore import QSize
        self._menu = QListWidget()
        self._menu.setFixedWidth(200)
        self._menu.setFocusPolicy(Qt.NoFocus)
        self._menu.setCursor(Qt.PointingHandCursor)
        self._menu.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._menu.setStyleSheet(
            f"QListWidget {{ background:white; border:none;"
            f" border-right:1px solid #E3E6E9; outline:none; padding:6px 0;"
            f" font-size:12px; color:{SLATE_700}; }}"
            f"QListWidget::item {{ padding:0 16px; border-left:3px solid transparent; }}"
            f"QListWidget::item:hover {{ background:{SILVER_100}; }}"
            f"QListWidget::item:selected {{ background:#FEF5EB; color:{ORANGE_DRK};"
            f" font-weight:700; border-left:3px solid {ORANGE}; }}"
            f"QListWidget::item:disabled {{ color:{SLATE_300}; font-size:10px;"
            f" font-weight:700; letter-spacing:1px; padding-top:10px; }}"
        )
        cl.addWidget(self._menu)

        self._paginas = QStackedWidget()
        self._paginas.setStyleSheet(f"background:{SILVER_100};")
        cl.addWidget(self._paginas, 1)
        main.addWidget(cuerpo, stretch=1)

        u = usuario_actual()
        es_admin = bool(u and u.es_admin)
        builders = {
            'pais':        lambda: self._pagina(self._card_pais()),
            'empresa':     lambda: self._pagina(self._card_empresa()),
            # La moneda vive en «País» desde el 24 sep 2026: tenerla también
            # aquí, con otro Guardar, confundía (Marco).
            'jornada':     lambda: self._pagina(self._card_jornada()),
            'decimales':   lambda: self._pagina(self._card_decimales()),
            'catalogos':   self._make_tab_catalogos,
            'backups':     lambda: self._pagina(self._card_backups()),
            'exportacion': lambda: self._pagina(self._card_ruta_exportacion()),
            'barra':       lambda: self._pagina(self._card_barra_titulo()),
            'ia':          self._make_tab_ia,
            'complementos': lambda: self._pagina(self._card_complementos()),
            'mcp':         lambda: self._pagina(self._card_mcp()),
            'tuxia':       lambda: self._pagina(self._card_tuxia()),
            'apariencia':  lambda: self._pagina(self._card_apariencia()),
            'atajos':      lambda: self._pagina(self._card_atajos()),
            'idioma':      lambda: self._pagina(self._make_tab_idioma(), top=0),
            'usuarios':    lambda: self._pagina(self._make_tab_usuarios(), top=0),
        }
        self._indice: dict[str, int] = {}     # clave → índice en el stack
        grupo_actual = None
        for clave, titulo, grupo in self._SECCIONES:
            if clave == 'usuarios' and not es_admin:
                continue
            if grupo != grupo_actual:
                cab = QListWidgetItem(tr(grupo).upper())
                cab.setFlags(Qt.NoItemFlags)
                cab.setSizeHint(QSize(180, 30))
                # La negrita va en la fuente del ítem: el QSS de `:disabled`
                # no la aplica a un ítem deshabilitado.
                from PySide6.QtGui import QFont, QColor
                f_cab = QFont(); f_cab.setPointSize(9); f_cab.setBold(True)
                f_cab.setLetterSpacing(QFont.AbsoluteSpacing, 1)
                cab.setFont(f_cab)
                cab.setForeground(QColor(SLATE_500))
                self._menu.addItem(cab)
                grupo_actual = grupo
            item = QListWidgetItem(tr(titulo))
            item.setData(Qt.UserRole, clave)
            item.setSizeHint(QSize(180, 34))
            self._menu.addItem(item)
            self._indice[clave] = self._paginas.addWidget(builders[clave]())

        self._menu.currentItemChanged.connect(self._on_menu)
        self.set_tab(ConfiguracionView._ultima_seccion)
        # Fix Qt: los labels auto-creados por QFormLayout pintan palette-Window
        # (#f8f9fa) como fondo pese al QSS global transparente → cajita gris.
        self._fix_form_label_bg()

    def _make_tab_catalogos(self) -> QWidget:
        """Catálogos y datos (#70): el sitio único de las listas y la base limpia."""
        from views.catalogo_usos_dialog import tarjeta_catalogos
        return self._pagina(tarjeta_catalogos(self))

    def _pagina(self, *widgets, top: int = 18) -> QWidget:
        """Una sección: sus tarjetas apiladas dentro de un scroll propio."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(f"QScrollArea {{ background:{SILVER_100}; border:none; }}")
        inner = QWidget()
        inner.setStyleSheet(f"background:{SILVER_100};")
        root = QVBoxLayout(inner)
        root.setContentsMargins(24, top, 24, 24)
        root.setSpacing(20)
        for w in widgets:
            root.addWidget(w)
        root.addStretch()
        scroll.setWidget(inner)
        return scroll

    def _fix_form_label_bg(self):
        """Quita el fondo gris (#f8f9fa) que Qt pinta en los labels de
        QFormLayout aplicando un stylesheet transparente a nivel de widget
        (el QSS global `QLabel{background:transparent}` no basta para estos)."""
        from PySide6.QtWidgets import QFormLayout, QLabel
        for form in self.findChildren(QFormLayout):
            for i in range(form.rowCount()):
                item = form.itemAt(i, QFormLayout.LabelRole)
                w = item.widget() if item else None
                if isinstance(w, QLabel) and not w.styleSheet():
                    w.setStyleSheet("background: transparent; border: none;")

    def _on_menu(self, actual, _anterior=None):
        if actual is None:
            return
        clave = actual.data(Qt.UserRole)
        if clave in self._indice:
            self._paginas.setCurrentIndex(self._indice[clave])
            ConfiguracionView._ultima_seccion = clave

    def set_tab(self, nombre: str):
        """Selecciona una sección por clave. Acepta los nombres viejos de
        pestaña (general | ia | accesibilidad | idioma | usuarios)."""
        clave = self._ALIAS.get((nombre or '').lower(), (nombre or '').lower())
        if clave not in self._indice:
            clave = next(iter(self._indice))
        for i in range(self._menu.count()):
            if self._menu.item(i).data(Qt.UserRole) == clave:
                self._menu.setCurrentRow(i)
                return

    # ── Sección IA (embebe IAView) ────────────────────────────────────────

    def _make_tab_ia(self) -> QWidget:
        from views.ia_view import IAView
        # El Asistente Tuxia tiene su propia sección justo debajo: las dos
        # tarjetas juntas no cabían sin scroll.
        return IAView()

    # ── Tab Idioma ────────────────────────────────────────────────────────

    def _make_tab_idioma(self) -> QWidget:
        from utils.theme import apply_shadow
        from utils.i18n import tr
        wrap = QWidget()
        wrap.setStyleSheet(f"background:{SILVER_100};")
        vl_outer = QVBoxLayout(wrap)
        vl_outer.setContentsMargins(0, 18, 0, 24)

        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Idioma"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(
            tr("Selecciona el idioma de la interfaz.") + "\n"
            + tr("Los reportes se mantienen en el idioma del proyecto.")
        )
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        actual = get_config('idioma', 'es')
        self._bg_idioma = QButtonGroup(self)
        hl = QHBoxLayout()
        hl.setSpacing(8)

        from utils.i18n import IDIOMAS

        for codigo, nombre, desc in IDIOMAS:
            btn = QPushButton(nombre)
            btn.setCheckable(True)
            btn.setFixedHeight(36)
            btn.setToolTip(desc)
            btn.setStyleSheet(
                f"QPushButton {{ background:{SILVER_100}; color:{SLATE_700};"
                f" border:1px solid {SILVER_300}; border-radius:6px;"
                f" font-size:12px; padding:0 14px; }}"
                f"QPushButton:hover {{ background:#E8EAED; }}"
                f"QPushButton:checked {{ background:{ORANGE}; color:white;"
                f" border-color:{ORANGE}; font-weight:600; }}"
            )
            if codigo == actual:
                btn.setChecked(True)
            btn.clicked.connect(lambda _ch, c=codigo, n=nombre: self._aplicar_idioma(c, n))
            self._bg_idioma.addButton(btn)
            hl.addWidget(btn)
        hl.addStretch()
        vl.addLayout(hl)

        self._lbl_idioma_estado = QLabel("")
        self._lbl_idioma_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; background:transparent; border:none;"
        )
        vl.addWidget(self._lbl_idioma_estado)

        vl_outer.addWidget(card)
        vl_outer.addStretch()
        return wrap

    def _aplicar_idioma(self, codigo: str, nombre: str):
        set_config('idioma', codigo)
        from utils.i18n import set_idioma, tr
        set_idioma(codigo)
        self._lbl_idioma_estado.setText(
            tr("Idioma aplicado. Reinicia la aplicación para ver el cambio completo.")
        )

    def _placeholder_card(self, titulo: str, descripcion: str) -> QWidget:
        from utils.theme import apply_shadow
        wrap = QWidget()
        wrap.setStyleSheet(f"background:{SILVER_100};")
        vl_outer = QVBoxLayout(wrap)
        vl_outer.setContentsMargins(0, 18, 0, 24)

        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)
        lbl = QLabel(titulo)
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)
        nota = QLabel(descripcion)
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)
        vl_outer.addWidget(card)
        vl_outer.addStretch()
        return wrap

    # ── Card empresa/profesional ─────────────────────────────────────────

    def _card_empresa(self) -> QFrame:
        from utils.theme import apply_shadow
        from utils.i18n import tr
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Datos de empresa / profesional"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(
            tr("Nombre y logo van en el encabezado de todos los reportes; "
               "RUC, dirección y teléfono, al pie de la portada del PDF. "
               "Es la misma configuración que «Editar formato» del Centro de "
               "Reportes, donde además puedes cambiar subtítulo, color y pies.")
        )
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        _INP = (
            f"QLineEdit {{ border:1.5px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 12px; font-size:12px; color:{SLATE_700}; background:white;"
            f" min-height:34px; }}"
            f"QLineEdit:focus {{ border-color:{ORANGE}; }}"
        )

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignRight)

        self._inp_emp_nombre = QLineEdit()
        self._inp_emp_nombre.setStyleSheet(_INP)
        self._inp_emp_nombre.setPlaceholderText(tr("Nombre de empresa o profesional"))
        self._inp_emp_nombre.setText(_fmt_rep().get('rep_empresa_nombre', ''))
        form.addRow(tr("Nombre:"), self._inp_emp_nombre)

        self._inp_emp_ruc = QLineEdit()
        self._inp_emp_ruc.setStyleSheet(_INP)
        from core.paises import etiqueta_tributaria
        self._inp_emp_ruc.setPlaceholderText(etiqueta_tributaria())
        self._inp_emp_ruc.setText(_fmt_rep().get('rep_empresa_ruc', ''))
        form.addRow(f"{etiqueta_tributaria()}:", self._inp_emp_ruc)

        self._inp_emp_direccion = QLineEdit()
        self._inp_emp_direccion.setStyleSheet(_INP)
        self._inp_emp_direccion.setPlaceholderText(tr("Dirección"))
        self._inp_emp_direccion.setText(_fmt_rep().get('rep_empresa_direccion', ''))
        form.addRow(tr("Dirección:"), self._inp_emp_direccion)

        self._inp_emp_telefono = QLineEdit()
        self._inp_emp_telefono.setStyleSheet(_INP)
        self._inp_emp_telefono.setPlaceholderText(tr("Teléfono / celular"))
        self._inp_emp_telefono.setText(_fmt_rep().get('rep_empresa_telefono', ''))
        form.addRow(tr("Teléfono:"), self._inp_emp_telefono)

        vl.addLayout(form)

        # Logo
        hl_logo = QHBoxLayout()
        hl_logo.setSpacing(10)
        self._lbl_logo_preview = QLabel()
        self._lbl_logo_preview.setFixedSize(64, 64)
        self._lbl_logo_preview.setStyleSheet(
            f"background:white; border:1px solid {SILVER_300}; border-radius:6px;"
        )
        self._lbl_logo_preview.setAlignment(Qt.AlignCenter)
        self._cargar_logo_preview()
        hl_logo.addWidget(self._lbl_logo_preview)

        vl_logo_btns = QVBoxLayout()
        vl_logo_btns.setSpacing(4)
        btn_logo = QPushButton(tr("Cargar logo"))
        btn_logo.setFixedHeight(28)
        btn_logo.setCursor(Qt.PointingHandCursor)
        btn_logo.setStyleSheet(
            f"QPushButton {{ background:white; color:{SLATE_700};"
            f" border:1px solid {SILVER_300}; border-radius:5px;"
            f" font-size:11px; padding:0 10px; }}"
            f"QPushButton:hover {{ background:#E8EAED; }}"
        )
        btn_logo.clicked.connect(self._emp_cargar_logo)
        vl_logo_btns.addWidget(btn_logo)

        btn_quitar_logo = QPushButton(tr("Quitar"))
        btn_quitar_logo.setFixedHeight(28)
        btn_quitar_logo.setCursor(Qt.PointingHandCursor)
        btn_quitar_logo.setStyleSheet(
            f"QPushButton {{ background:white; color:{SLATE_300};"
            f" border:1px solid {SILVER_300}; border-radius:5px;"
            f" font-size:11px; padding:0 10px; }}"
            f"QPushButton:hover {{ background:#FEF2F2; color:#C6262E; }}"
        )
        btn_quitar_logo.clicked.connect(self._emp_quitar_logo)
        vl_logo_btns.addWidget(btn_quitar_logo)
        hl_logo.addLayout(vl_logo_btns)
        hl_logo.addStretch()
        vl.addLayout(hl_logo)

        hl = QHBoxLayout()
        hl.addStretch()
        btn = QPushButton(tr("Guardar"))
        btn.setFixedHeight(34)
        btn.setStyleSheet(_BTN_SAVE)
        btn.clicked.connect(self._guardar_empresa)
        hl.addWidget(btn)
        vl.addLayout(hl)

        self._lbl_emp_estado = QLabel("")
        self._lbl_emp_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; background:transparent; border:none;"
        )
        vl.addWidget(self._lbl_emp_estado)
        return card

    # ── Puente a la configuración de reportes ────────────────────────────
    # Nombre, RUC, dirección, teléfono y logo viven en las claves `rep_*` de
    # `core.pdf_reports` — las mismas que edita «Editar formato». Esta tarjeta
    # y aquel diálogo son dos puertas al MISMO dato.

    def _cargar_logo_preview(self):
        logo_b64 = _fmt_rep().get('rep_logo_b64', '')
        if logo_b64:
            ba = QByteArray.fromBase64(logo_b64.encode('ascii'))
            pm = QPixmap()
            pm.loadFromData(ba)
            if not pm.isNull():
                self._lbl_logo_preview.setPixmap(
                    pm.scaled(60, 60, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
                return
        self._lbl_logo_preview.setText(tr("Sin logo"))
        self._lbl_logo_preview.setStyleSheet(
            f"background:white; border:1px solid {SILVER_300}; border-radius:6px;"
            f" color:{SLATE_300}; font-size:10px;"
        )

    def _emp_cargar_logo(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Seleccionar logo"),
            os.path.expanduser("~"),
            tr("Imágenes (*.png *.jpg *.jpeg *.bmp)")
        )
        if not path:
            return
        with open(path, 'rb') as f:
            data = f.read()
        b64 = base64.b64encode(data).decode('ascii')
        _set_logo_rep(b64)
        self._cargar_logo_preview()

    def _emp_quitar_logo(self):
        _set_logo_rep('')
        self._lbl_logo_preview.setPixmap(QPixmap())
        self._lbl_logo_preview.setText(tr("Sin logo"))
        self._lbl_logo_preview.setStyleSheet(
            f"background:white; border:1px solid {SILVER_300}; border-radius:6px;"
            f" color:{SLATE_300}; font-size:10px;"
        )

    def _guardar_empresa(self):
        """Guarda en las claves `rep_*` — la ÚNICA fuente de verdad.

        Antes esta tarjeta guardaba su propio juego `empresa_*` y solo copiaba
        nombre y logo a `rep_*`, y solo si no estaban vacíos: había dos
        verdades, no se sabía cuál mandaba y borrar el logo aquí no lo quitaba
        de los reportes. Ahora edita exactamente lo mismo que «Editar
        formato»."""
        from core import pdf_reports
        fmt = pdf_reports.formato_propio()
        fmt['rep_empresa_nombre']    = self._inp_emp_nombre.text().strip()
        fmt['rep_empresa_ruc']       = self._inp_emp_ruc.text().strip()
        fmt['rep_empresa_direccion'] = self._inp_emp_direccion.text().strip()
        fmt['rep_empresa_telefono']  = self._inp_emp_telefono.text().strip()
        pdf_reports.set_formato(fmt)
        self._lbl_emp_estado.setText("✓  " + tr("Datos de empresa guardados"))

    # ── Card jornada laboral ─────────────────────────────────────────────

    def _card_jornada(self) -> QFrame:
        from utils.theme import apply_shadow
        from utils.i18n import tr
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Jornada laboral por defecto"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(
            tr("Horas de la jornada laboral para nuevos proyectos.\n"
               "Se usa en el cálculo: cantidad MO = cuadrilla / rendimiento × jornada.")
        )
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        form = QFormLayout()
        form.setSpacing(10)
        self._spin_jornada = QSpinBox()
        self._spin_jornada.setRange(1, 24)
        self._spin_jornada.setValue(int(get_config('jornada_defecto', '8')))
        self._spin_jornada.setSuffix(" " + tr("horas"))
        self._spin_jornada.setMinimumHeight(34)
        self._spin_jornada.setMaximumWidth(120)
        form.addRow(tr("Jornada:"), self._spin_jornada)
        vl.addLayout(form)

        hl = QHBoxLayout()
        hl.addStretch()
        btn = QPushButton(tr("Guardar"))
        btn.setFixedHeight(34)
        btn.setStyleSheet(_BTN_SAVE)
        btn.clicked.connect(self._guardar_jornada)
        hl.addWidget(btn)
        vl.addLayout(hl)

        self._lbl_jornada_estado = QLabel("")
        self._lbl_jornada_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; background:transparent; border:none;"
        )
        vl.addWidget(self._lbl_jornada_estado)
        return card

    def _guardar_jornada(self):
        val = self._spin_jornada.value()
        set_config('jornada_defecto', str(val))
        self._lbl_jornada_estado.setText(
            "✓  " + tr("Jornada por defecto: {val} horas. Se aplica a proyectos nuevos.").format(val=val)
        )

    # ── Card país (issue #9) ─────────────────────────────────────────────

    def _card_pais(self) -> QFrame:
        from views.pais_dialog import PaisForm
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("País"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        nota = QLabel(tr(
            "El país fija los valores por defecto de los proyectos nuevos: "
            "moneda (también la de los catálogos), el nombre de la "
            "identificación tributaria en los reportes y el impuesto del pie "
            "de presupuesto. Los proyectos ya creados no cambian. Cambiar la "
            "moneda no convierte los precios."))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        self._form_pais = PaisForm(card)
        vl.addWidget(self._form_pais)

        hl = QHBoxLayout()
        hl.addStretch()
        btn = QPushButton(tr("Guardar"))
        btn.setFixedHeight(34)
        btn.setStyleSheet(_BTN_SAVE)
        btn.clicked.connect(self._guardar_pais)
        hl.addWidget(btn)
        vl.addLayout(hl)

        self._lbl_pais_estado = QLabel("")
        self._lbl_pais_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; background:transparent; border:none;")
        vl.addWidget(self._lbl_pais_estado)
        return card

    def _guardar_pais(self):
        from core.paises import perfil
        iso = self._form_pais.guardar()
        moneda = self._form_pais.cmb_moneda.currentText()
        self._lbl_pais_estado.setText(
            "✓  " + tr("{pais}: {moneda} · {etiqueta} · {impuesto} {pct:g} %. "
                       "Se aplica a proyectos nuevos.").format(
                pais=perfil(iso)['nombre'], moneda=moneda,
                etiqueta=self._form_pais.inp_etiqueta.text(),
                impuesto=self._form_pais.inp_imp_nombre.text(),
                pct=self._form_pais.spn_imp_pct.value()))

    # ── Card backups ─────────────────────────────────────────────────────

    def _card_backups(self) -> QFrame:
        from utils.theme import apply_shadow
        from utils.i18n import tr
        from core.backup import info_backups
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Copias de seguridad"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(
            tr("Se crean automáticamente al iniciar la app (diario) y al cerrarla.\n"
               "Retención: 7 diarios + 10 al cerrar + 10 manuales.")
        )
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        info = info_backups()
        info_frame = QFrame()
        info_frame.setObjectName("cfgEjemplo")
        info_frame.setAttribute(Qt.WA_StyledBackground, True)
        info_frame.setStyleSheet(
            f"QFrame#cfgEjemplo {{ background:{SILVER_100}; border-radius:6px;"
            f" border:1px solid {SILVER_300}; }}"
        )
        info_vl = QVBoxLayout(info_frame)
        info_vl.setContentsMargins(12, 8, 12, 8)
        info_vl.setSpacing(4)

        carpeta = str(info['carpeta'])
        self._lbl_bkp_info = QLabel()
        self._lbl_bkp_info.setStyleSheet(
            f"color:{SLATE_500}; font-size:11px; background:transparent; border:none;"
        )
        self._actualizar_info_backups()
        info_vl.addWidget(self._lbl_bkp_info)

        lbl_path = QLabel(tr("Carpeta: {carpeta}").format(carpeta=carpeta))
        lbl_path.setWordWrap(True)
        lbl_path.setStyleSheet(
            f"color:{SLATE_300}; font-size:10px; background:transparent; border:none;"
        )
        info_vl.addWidget(lbl_path)
        vl.addWidget(info_frame)

        hl = QHBoxLayout()
        hl.addStretch()
        btn_bkp = QPushButton(tr("Hacer backup ahora"))
        btn_bkp.setFixedHeight(34)
        btn_bkp.setCursor(Qt.PointingHandCursor)
        btn_bkp.setStyleSheet(_BTN_SAVE)
        btn_bkp.clicked.connect(self._hacer_backup)
        hl.addWidget(btn_bkp)
        vl.addLayout(hl)

        self._lbl_bkp_estado = QLabel("")
        self._lbl_bkp_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; background:transparent; border:none;"
        )
        vl.addWidget(self._lbl_bkp_estado)
        return card

    def _actualizar_info_backups(self):
        from core.backup import info_backups
        info = info_backups()
        cantidad = info['cantidad']
        ultimo_dt = info['ultimo_mtime']
        ultimo_str = ultimo_dt.strftime('%Y-%m-%d %H:%M') if ultimo_dt else "—"
        tamano_mb = info['tamano_total'] / (1024 * 1024)
        self._lbl_bkp_info.setText(
            tr("Backups: {cantidad}  |  Último: {ultimo}  |  "
               "Tamaño total: {mb:.1f} MB").format(
                cantidad=cantidad, ultimo=ultimo_str, mb=tamano_mb)
        )

    def _hacer_backup(self):
        from core.backup import crear_backup
        resultado = crear_backup('manual')
        if resultado:
            self._lbl_bkp_estado.setText("✓  " + tr("Backup creado: {nombre}").format(nombre=resultado.name))
            self._actualizar_info_backups()
        else:
            self._lbl_bkp_estado.setText("✗  " + tr("No se pudo crear el backup"))
            self._lbl_bkp_estado.setStyleSheet(
                "color:#C6262E; font-size:11px; background:transparent; border:none;"
            )

    # ── Card ruta exportación ────────────────────────────────────────────

    def _card_ruta_exportacion(self) -> QFrame:
        from utils.theme import apply_shadow
        from utils.i18n import tr
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Ruta de exportación por defecto"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(
            tr("Carpeta donde se guardan los reportes exportados (PDF, Excel, Word).\n"
               "Si está vacío se usa la carpeta de Descargas del sistema.")
        )
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        _INP = (
            f"QLineEdit {{ border:1.5px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 12px; font-size:12px; color:{SLATE_700}; background:white;"
            f" min-height:34px; }}"
            f"QLineEdit:focus {{ border-color:{ORANGE}; }}"
        )

        hl_path = QHBoxLayout()
        hl_path.setSpacing(8)
        self._inp_ruta_export = QLineEdit()
        self._inp_ruta_export.setStyleSheet(_INP)
        self._inp_ruta_export.setPlaceholderText(tr("Carpeta de descargas del sistema"))
        self._inp_ruta_export.setText(get_config('ruta_exportacion', ''))
        self._inp_ruta_export.setReadOnly(True)
        hl_path.addWidget(self._inp_ruta_export, stretch=1)

        btn_browse = QPushButton(tr("Examinar"))
        btn_browse.setFixedHeight(34)
        btn_browse.setCursor(Qt.PointingHandCursor)
        btn_browse.setStyleSheet(
            f"QPushButton {{ background:white; color:{SLATE_700};"
            f" border:1px solid {SILVER_300}; border-radius:6px;"
            f" font-size:12px; padding:0 14px; }}"
            f"QPushButton:hover {{ background:#E8EAED; }}"
        )
        btn_browse.clicked.connect(self._examinar_ruta_export)
        hl_path.addWidget(btn_browse)
        vl.addLayout(hl_path)

        hl = QHBoxLayout()
        hl.addStretch()
        btn_limpiar = QPushButton(tr("Restablecer"))
        btn_limpiar.setFixedHeight(34)
        btn_limpiar.setCursor(Qt.PointingHandCursor)
        btn_limpiar.setStyleSheet(
            f"QPushButton {{ background:white; color:{SLATE_700};"
            f" border:1px solid {SILVER_300}; border-radius:6px;"
            f" font-size:12px; padding:0 14px; }}"
            f"QPushButton:hover {{ background:#E8EAED; }}"
        )
        btn_limpiar.clicked.connect(self._limpiar_ruta_export)
        hl.addWidget(btn_limpiar)
        vl.addLayout(hl)

        self._lbl_ruta_estado = QLabel("")
        self._lbl_ruta_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; background:transparent; border:none;"
        )
        vl.addWidget(self._lbl_ruta_estado)
        return card

    def _examinar_ruta_export(self):
        actual = self._inp_ruta_export.text() or os.path.expanduser("~")
        carpeta = QFileDialog.getExistingDirectory(
            self, tr("Seleccionar carpeta de exportación"), actual
        )
        if carpeta:
            self._inp_ruta_export.setText(carpeta)
            set_config('ruta_exportacion', carpeta)
            self._lbl_ruta_estado.setText("✓  " + tr("Ruta guardada: {carpeta}").format(carpeta=carpeta))

    def _limpiar_ruta_export(self):
        self._inp_ruta_export.clear()
        set_config('ruta_exportacion', '')
        self._lbl_ruta_estado.setText("✓  " + tr("Restablecido a carpeta de Descargas del sistema"))

    # ── Card atajos de teclado ───────────────────────────────────────────

    def _card_atajos(self) -> QFrame:
        from utils.theme import apply_shadow
        from utils.i18n import tr
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Atajos de teclado"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(tr("Atajos disponibles en la vista de proyecto."))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        # Las filas salen de core/atajos.py — la misma fuente que F1 — y se
        # rehacen al cambiar el perfil en Apariencia (antes era una lista fija).
        self._atajos_cuerpo = QWidget()
        self._atajos_cuerpo.setStyleSheet("background:transparent;")
        self._atajos_cuerpo_vl = QVBoxLayout(self._atajos_cuerpo)
        self._atajos_cuerpo_vl.setContentsMargins(0, 0, 0, 0)
        self._atajos_cuerpo_vl.setSpacing(8)
        vl.addWidget(self._atajos_cuerpo)
        cmb = getattr(self, 'cmb_perfil_atajos', None)
        if cmb is not None:
            cmb.currentIndexChanged.connect(
                lambda _i: self._refrescar_atajos(cmb.currentData()))
            self._refrescar_atajos(cmb.currentData())
        else:
            self._refrescar_atajos(None)
        return card

    def _refrescar_atajos(self, perfil: str | None) -> None:
        """Rehace la lista de atajos de la tarjeta con `perfil`."""
        from core import atajos as _at
        lay = self._atajos_cuerpo_vl
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._atajos_perfil_mostrado = perfil
        lbl_p = QLabel(tr("Perfil de atajos: <b>{perfil}</b> — se cambia en "
                          "Configuración ▸ Apariencia.").format(
            perfil=_at.nombre(perfil)))
        lbl_p.setObjectName("perfil_atajos")
        lbl_p.setWordWrap(True)
        lbl_p.setStyleSheet(f"color:{SLATE_700}; font-size:11px;"
                            f" background:transparent; border:none;")
        lay.addWidget(lbl_p)
        secciones = [
            (tr('Generales'), _at.filas_generales()),
            (tr('Árbol de partidas — perfil {perfil}').format(
                perfil=_at.nombre(perfil)), _at.filas_arbol(perfil)),
        ]
        cols = QWidget()
        cols.setStyleSheet("background:transparent;")
        hl = QHBoxLayout(cols)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(24)
        for seccion, filas in secciones:
            col = QWidget()
            col.setStyleSheet("background:transparent;")
            col_vl = QVBoxLayout(col)
            col_vl.setContentsMargins(0, 0, 0, 0)
            col_vl.setSpacing(4)
            lbl_s = QLabel(seccion)
            lbl_s.setWordWrap(True)
            lbl_s.setStyleSheet(f"color:{SLATE_700}; font-size:12px; font-weight:700;"
                                f" background:transparent; border:none;")
            col_vl.addWidget(lbl_s)
            for key, desc in filas:
                row_hl = QHBoxLayout()
                row_hl.setSpacing(8)
                lbl_key = QLabel(key)
                lbl_key.setObjectName("atajo_tecla")
                lbl_key.setMinimumWidth(110)
                lbl_key.setStyleSheet(
                    f"color:{SLATE_700}; font-size:11px; font-weight:700;"
                    f" font-family:monospace; background:transparent; border:none;"
                )
                lbl_desc = QLabel(desc)
                lbl_desc.setObjectName("atajo_desc")
                lbl_desc.setWordWrap(True)
                lbl_desc.setStyleSheet(
                    f"color:{SLATE_500}; font-size:11px;"
                    f" background:transparent; border:none;"
                )
                row_hl.addWidget(lbl_key)
                row_hl.addWidget(lbl_desc, 1)
                col_vl.addLayout(row_hl)
            col_vl.addStretch()
            hl.addWidget(col, 1, Qt.AlignTop)
        lay.addWidget(cols)

    # ── Card decimales ────────────────────────────────────────────────────

    def _card_decimales(self) -> QFrame:
        from utils.theme import apply_shadow
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Precisión decimal"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(tr(
            "Define cuántos decimales se usan al calcular y mostrar cada parte "
            "del presupuesto (mismo criterio que S10 «Datos Adicionales»).\n"
            "Montos: precios unitarios, parciales y totales. Metrados: metrado "
            "de la partida y planilla. Cantidades: insumos del ACU, por tipo; "
            "la cantidad se redondea antes de multiplicarla por el precio.\n"
            "Los proyectos abiertos se actualizan al volver a ellos. El P.U. "
            "guardado de cada partida se recalcula con Recalcular (F5)."
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        form = QFormLayout()
        form.setSpacing(10)
        self.spin_dec = QSpinBox()
        self.spin_dec.setRange(0, 6)
        self.spin_dec.setValue(get_decimales_ppto())
        self.spin_dec.setMinimumHeight(34)
        self.spin_dec.setMaximumWidth(80)
        form.addRow(tr("Decimales en montos (PU y parciales):"), self.spin_dec)

        self.spin_dec_met = QSpinBox()
        self.spin_dec_met.setRange(0, 6)
        self.spin_dec_met.setValue(get_decimales_metrado())
        self.spin_dec_met.setMinimumHeight(34)
        self.spin_dec_met.setMaximumWidth(80)
        form.addRow(tr("Decimales en metrados:"), self.spin_dec_met)

        # Un ajuste por tipo de insumo (issue #2): S10 deja, p. ej., la MO y
        # el equipo derivados de la cuadrilla en 2 decimales y los
        # materiales en 4. La cantidad se redondea ANTES de multiplicar.
        self.spin_dec_cant = {}
        for tipo, etiqueta in (('MO', N_("Cantidades de mano de obra (MO):")),
                               ('MAT', N_("Cantidades de materiales (MAT):")),
                               ('EQ', N_("Cantidades de equipos (EQ):")),
                               ('SC', N_("Cantidades de subcontratos (SC):"))):
            sp = QSpinBox()
            sp.setRange(0, 6)
            sp.setValue(get_decimales_cant_acu(tipo))
            sp.setMinimumHeight(34)
            sp.setMaximumWidth(80)
            sp.valueChanged.connect(self._actualizar_ejemplo)
            form.addRow(tr(etiqueta), sp)
            self.spin_dec_cant[tipo] = sp
        vl.addLayout(form)

        ej = QFrame()
        ej.setObjectName("cfgEjemplo")
        ej.setAttribute(Qt.WA_StyledBackground, True)
        ej.setStyleSheet(
            f"QFrame#cfgEjemplo {{ background:{SILVER_100}; border-radius:6px; "
            f"  border:1px solid {SILVER_300}; }}"
        )
        ej_vl = QVBoxLayout(ej)
        ej_vl.setContentsMargins(12, 8, 12, 8)
        self.lbl_ej = QLabel()
        self.lbl_ej.setStyleSheet(
            f"color:{SLATE_500}; font-size:11px; "
            f"background:transparent; border:none;"
        )
        ej_vl.addWidget(self.lbl_ej)
        vl.addWidget(ej)
        self.spin_dec.valueChanged.connect(self._actualizar_ejemplo)
        self.spin_dec_met.valueChanged.connect(self._actualizar_ejemplo)
        self._actualizar_ejemplo()

        from PySide6.QtWidgets import QCheckBox
        from views.aviso_partidas_dialog import CLAVE, aviso_activo
        self.chk_aviso_precios = QCheckBox(
            tr("Avisar antes de imprimir o exportar si hay partidas con precio "
               "1.00 o sin precio"))
        self.chk_aviso_precios.setChecked(aviso_activo())
        self.chk_aviso_precios.toggled.connect(
            lambda on: set_config(CLAVE, '1' if on else '0'))
        vl.addWidget(self.chk_aviso_precios)

        hl = QHBoxLayout()
        hl.addStretch()
        btn = QPushButton(tr("Guardar"))
        btn.setFixedHeight(34)
        btn.setStyleSheet(_BTN_SAVE)
        btn.clicked.connect(self._guardar_decimales)
        hl.addWidget(btn)
        vl.addLayout(hl)

        self.lbl_dec_estado = QLabel("")
        self.lbl_dec_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; "
            f"background:transparent; border:none;"
        )
        vl.addWidget(self.lbl_dec_estado)
        return card

    # ── Card apariencia ───────────────────────────────────────────────────

    def _card_apariencia(self) -> QFrame:
        from utils.theme import apply_shadow
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Apariencia"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(tr(
            "Ajusta el tamaño del texto para monitores pequeños.\n"
            "El cambio se aplica de inmediato; algunos elementos se ven mejor al reiniciar."
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        _PRESETS = [
            (tr("Normal"),       1.0,  tr("100% — pantalla estándar")),
            (tr("Mediano"),      1.12, tr("112% — laptop 14\", cambio sutil")),
            (tr("Grande"),       1.22, tr("122% — fuentes notablemente mayores")),
            (tr("Extra grande"), 1.35, tr("135% — máxima legibilidad")),
        ]

        escala_actual = float(get_config('ui_escala', '1.0'))
        self._bg_escala = QButtonGroup(self)
        hl_presets = QHBoxLayout()
        hl_presets.setSpacing(8)

        for nombre, factor, desc in _PRESETS:
            btn = QPushButton(nombre)
            btn.setCheckable(True)
            btn.setFixedHeight(36)
            btn.setToolTip(desc)
            btn.setStyleSheet(
                f"QPushButton {{ background:{SILVER_100}; color:{SLATE_700};"
                f" border:1px solid {SILVER_300}; border-radius:6px;"
                f" font-size:12px; padding:0 12px; }}"
                f"QPushButton:hover {{ background:#E8EAED; }}"
                f"QPushButton:checked {{ background:{ORANGE}; color:white;"
                f" border-color:{ORANGE}; font-weight:600; }}"
            )
            if abs(factor - escala_actual) < 0.05:
                btn.setChecked(True)
            btn.clicked.connect(lambda _ch, f=factor, n=nombre: self._aplicar_escala(f, n))
            self._bg_escala.addButton(btn)
            hl_presets.addWidget(btn)
        vl.addLayout(hl_presets)

        prev = QFrame()
        prev.setObjectName("cfgPrev")
        prev.setAttribute(Qt.WA_StyledBackground, True)
        prev.setStyleSheet(
            f"QFrame#cfgPrev {{ background:{SILVER_100}; border-radius:6px; "
            f"  border:1px solid {SILVER_300}; }}"
        )
        prev_vl = QVBoxLayout(prev)
        prev_vl.setContentsMargins(12, 8, 12, 8)
        self.lbl_preview_escala = QLabel(tr(
            "Vista previa — Partida 01.01  TRABAJOS PRELIMINARES"
        ))
        self.lbl_preview_escala.setStyleSheet(
            f"color:{SLATE_500}; background:transparent; border:none;"
        )
        prev_vl.addWidget(self.lbl_preview_escala)
        vl.addWidget(prev)

        self.lbl_escala_estado = QLabel("")
        self.lbl_escala_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; "
            f"background:transparent; border:none;"
        )
        vl.addWidget(self.lbl_escala_estado)

        # Perfil de atajos del árbol del presupuesto (issue #67).
        from PySide6.QtWidgets import QComboBox
        from core import atajos as _at
        hl_at = QHBoxLayout()
        lbl_at = QLabel(tr("Atajos de teclado del presupuesto:"))
        lbl_at.setStyleSheet(f"color:{SLATE_700}; background:transparent; border:none;")
        hl_at.addWidget(lbl_at)
        self.cmb_perfil_atajos = QComboBox()
        for clave, p in _at.PERFILES.items():
            self.cmb_perfil_atajos.addItem(tr(p['nombre']), clave)
        self.cmb_perfil_atajos.setCurrentIndex(
            max(0, self.cmb_perfil_atajos.findData(_at.perfil_activo())))
        self.cmb_perfil_atajos.currentIndexChanged.connect(
            lambda _i: _at.set_perfil(self.cmb_perfil_atajos.currentData()))
        self.cmb_perfil_atajos.setToolTip(tr(
            "Teclas del árbol de partidas. En todos los perfiles Ctrl+B busca y "
            "F6–F11 abren los reportes. «Clásico A»: Ctrl+Ins agrega un título y "
            "Ctrl+E edita. «Clásico B»: Ctrl+T agrega un título y Ctrl+flechas "
            "mueven y cambian de nivel. F1 en el proyecto muestra las del perfil elegido."))
        hl_at.addWidget(self.cmb_perfil_atajos)
        hl_at.addStretch()
        vl.addLayout(hl_at)
        return card

    # ── Acciones ──────────────────────────────────────────────────────────

    def _aplicar_escala(self, factor: float, nombre: str):
        set_config('ui_escala', str(factor))
        pct = int(factor * 100)
        self.lbl_escala_estado.setText(
            "✓  " + tr("{nombre} ({pct}%) guardado. "
                       "Reinicia la aplicación para aplicar el cambio en todos los paneles.").format(
                nombre=nombre, pct=pct)
        )

    # ── Card barra de título ──────────────────────────────────────────────

    def _card_barra_titulo(self) -> QFrame:
        from utils.theme import apply_shadow
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Barra de título"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(tr(
            "Elige cómo quieres ver la barra superior de la ventana.\n"
            "El cambio se aplica al reiniciar la aplicación."
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        actual = get_config('barra_titulo_custom', '0')
        self._bg_barra = QButtonGroup(self)

        hl = QHBoxLayout()
        hl.setSpacing(8)
        for clave, nombre, desc in [
            ('0', tr("Del sistema (recomendada)"),
             tr("Barra de título nativa del sistema operativo — respeta el "
                "tema de tu entorno. Apariencia más profesional y consistente "
                "con el resto de tus apps.")),
            ('1', tr("Personalizada (oscura)"),
             tr("Barra de título integrada con el diseño de la app — misma "
                "apariencia en Linux, Windows y macOS.")),
        ]:
            btn = QPushButton(nombre)
            btn.setCheckable(True)
            btn.setFixedHeight(36)
            btn.setToolTip(desc)
            btn.setStyleSheet(
                f"QPushButton {{ background:{SILVER_100}; color:{SLATE_700};"
                f" border:1px solid {SILVER_300}; border-radius:6px;"
                f" font-size:12px; padding:0 14px; }}"
                f"QPushButton:hover {{ background:#E8EAED; }}"
                f"QPushButton:checked {{ background:{ORANGE}; color:white;"
                f" border-color:{ORANGE}; font-weight:600; }}"
            )
            if str(actual) == clave:
                btn.setChecked(True)
            btn.clicked.connect(lambda _ch, c=clave, n=nombre: self._aplicar_barra(c, n))
            self._bg_barra.addButton(btn)
            hl.addWidget(btn)
        hl.addStretch()
        vl.addLayout(hl)

        self.lbl_barra_estado = QLabel("")
        self.lbl_barra_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; background:transparent; border:none;"
        )
        vl.addWidget(self.lbl_barra_estado)
        return card

    def _aplicar_barra(self, clave: str, nombre: str):
        set_config('barra_titulo_custom', clave)
        self.lbl_barra_estado.setText(
            "✓  " + tr("{nombre} guardado. Reinicia la aplicación para aplicar el cambio.").format(
                nombre=nombre)
        )

    # ── Card asistente Tuxia ──────────────────────────────────────────────

    def _card_complementos(self) -> QFrame:
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)
        lbl = QLabel(tr("Complementos"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        nota = QLabel(tr(
            "Añaden un país, vocabulario, formatos de Excel, reportes o "
            "funciones propias. Se instalan desde un archivo .zip o una carpeta "
            "y quedan apagados hasta que los actives."))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)
        hl = QHBoxLayout()
        hl.addStretch()
        btn = QPushButton(tr("Gestionar complementos…"))
        btn.setFixedHeight(34)
        btn.setStyleSheet(_BTN_SAVE)
        btn.clicked.connect(self._abrir_complementos)
        hl.addWidget(btn)
        vl.addLayout(hl)
        return card

    def _abrir_complementos(self):
        from views.complementos_dialog import ComplementosDialog
        ComplementosDialog(self).exec()

    def _card_mcp(self) -> QFrame:
        from views.mcp_dialog import PanelMCP
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)
        lbl = QLabel(tr("Conexión con IA (MCP)"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        self._panel_mcp = PanelMCP(self._ventana, card)
        vl.addWidget(self._panel_mcp)
        return card

    def _card_tuxia(self) -> QFrame:
        from utils.theme import apply_shadow
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Asistente Tuxia"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(tr(
            "Tuxia es un pingüino flotante que da consejos contextuales, "
            "detecta incoherencias en el presupuesto y recuerda hacer "
            "backups.\n"
            "Si lo activas, aparece en la esquina inferior derecha al abrir "
            "un proyecto. El cambio se aplica al abrir el siguiente proyecto."
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        actual = get_config('mostrar_tuxia', '1')
        self._bg_tuxia = QButtonGroup(self)

        hl = QHBoxLayout()
        hl.setSpacing(8)
        for clave, nombre, desc in [
            ('0', tr("Ocultar"),
             tr("Interfaz limpia, sin asistente flotante. "
                "Las acciones (chat IA, validador, backups) siguen "
                "disponibles desde la barra de herramientas.")),
            ('1', tr("Mostrar"),
             tr("Activa el pingüino con tips contextuales, validaciones "
                "automáticas y recordatorios de backup.")),
        ]:
            btn = QPushButton(nombre)
            btn.setCheckable(True)
            btn.setFixedHeight(36)
            btn.setToolTip(desc)
            btn.setStyleSheet(
                f"QPushButton {{ background:{SILVER_100}; color:{SLATE_700};"
                f" border:1px solid {SILVER_300}; border-radius:6px;"
                f" font-size:12px; padding:0 14px; }}"
                f"QPushButton:hover {{ background:#E8EAED; }}"
                f"QPushButton:checked {{ background:{ORANGE}; color:white;"
                f" border-color:{ORANGE}; font-weight:600; }}"
            )
            if str(actual) == clave:
                btn.setChecked(True)
            btn.clicked.connect(lambda _ch, c=clave, n=nombre: self._aplicar_tuxia(c, n))
            self._bg_tuxia.addButton(btn)
            hl.addWidget(btn)
        hl.addStretch()
        vl.addLayout(hl)

        self.lbl_tuxia_estado = QLabel("")
        self.lbl_tuxia_estado.setStyleSheet(
            f"color:{GREEN}; font-size:11px; background:transparent; border:none;"
        )
        vl.addWidget(self.lbl_tuxia_estado)
        return card

    def _aplicar_tuxia(self, clave: str, nombre: str):
        set_config('mostrar_tuxia', clave)
        self.lbl_tuxia_estado.setText(
            "✓  " + tr("Asistente Tuxia: {estado}. "
                       "El cambio se aplica al abrir el siguiente proyecto.").format(
                estado=nombre.lower())
        )

    # ── Tab Usuarios (solo admin) ───────────────────────────────────────

    def _make_tab_usuarios(self) -> QWidget:
        from utils.theme import apply_shadow
        wrap = QWidget()
        wrap.setStyleSheet(f"background:{SILVER_100};")
        vl_outer = QVBoxLayout(wrap)
        vl_outer.setContentsMargins(0, 18, 0, 24)
        vl_outer.setSpacing(12)

        # Toolbar
        hl_bar = QHBoxLayout()
        hl_bar.setSpacing(8)
        lbl_sec = QLabel(tr("Administrar usuarios"))
        lbl_sec.setStyleSheet(_SEC_SS)
        hl_bar.addWidget(lbl_sec)
        hl_bar.addStretch()

        btn_nuevo = QPushButton("+ " + tr("Nuevo usuario"))
        btn_nuevo.setFixedHeight(34)
        btn_nuevo.setCursor(Qt.PointingHandCursor)
        btn_nuevo.setStyleSheet(BTN_PRIMARY_SS)
        btn_nuevo.clicked.connect(self._usr_nuevo)
        hl_bar.addWidget(btn_nuevo)
        vl_outer.addLayout(hl_bar)

        # Tabla
        card = QFrame()
        card.setObjectName("cfgCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        cv = QVBoxLayout(card)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)

        self._usr_table = QTableWidget()
        self._usr_table.setColumnCount(6)
        self._usr_table.setHorizontalHeaderLabels(
            [tr("Nombre"), tr("Usuario"), tr("Email"), tr("Rol"), tr("Estado"), tr("Creado")]
        )
        self._usr_table.setSelectionBehavior(QTableWidget.SelectRows)
        self._usr_table.setSelectionMode(QTableWidget.SingleSelection)
        self._usr_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._usr_table.setAlternatingRowColors(True)
        self._usr_table.verticalHeader().setVisible(False)
        hh = self._usr_table.horizontalHeader()
        # Nombre y Email se reparten el ancho sobrante y se cortan con «…»;
        # las demás van al contenido. Con Email «al contenido» un correo
        # largo obligaba a un scroll horizontal (Marco, 8 sep 2026).
        hh.setStretchLastSection(False)
        for c in (0, 2):
            hh.setSectionResizeMode(c, QHeaderView.Stretch)
        for c in (1, 3, 4, 5):
            hh.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self._usr_table.setTextElideMode(Qt.ElideRight)
        self._usr_table.setWordWrap(False)
        self._usr_table.setStyleSheet(
            f"QTableWidget {{ border:none; background:white; gridline-color:#E8EAED;"
            f" font-size:12px; color:{SLATE_700}; }}"
            f"QTableWidget::item {{ padding:6px 10px; }}"
            f"QTableWidget::item:selected {{ background:#E3F2FD; color:{SLATE_700}; }}"
            f"QHeaderView::section {{ background:{SLATE_700}; color:white;"
            f" font-size:11px; font-weight:600; padding:6px 10px;"
            f" border:none; border-right:1px solid {SLATE_500}; }}"
        )
        cv.addWidget(self._usr_table)
        vl_outer.addWidget(card, stretch=1)

        # Botones de acción
        hl_acc = QHBoxLayout()
        hl_acc.setSpacing(8)
        hl_acc.addStretch()

        _BTN_SS = (
            f"QPushButton {{ background:white; color:{SLATE_700};"
            f" border:1px solid {SILVER_300}; border-radius:6px;"
            f" font-size:12px; padding:6px 14px; }}"
            f"QPushButton:hover {{ background:#E8EAED; }}"
            f"QPushButton:disabled {{ color:{SILVER_300}; }}"
        )
        _BTN_RED = (
            f"QPushButton {{ background:white; color:#C6262E;"
            f" border:1px solid #E8A0A4; border-radius:6px;"
            f" font-size:12px; padding:6px 14px; }}"
            f"QPushButton:hover {{ background:#FEF2F2; }}"
            f"QPushButton:disabled {{ color:{SILVER_300}; border-color:{SILVER_300}; }}"
        )

        self._btn_editar = QPushButton(tr("Editar"))
        self._btn_editar.setFixedHeight(32)
        self._btn_editar.setCursor(Qt.PointingHandCursor)
        self._btn_editar.setStyleSheet(_BTN_SS)
        self._btn_editar.clicked.connect(self._usr_editar)
        hl_acc.addWidget(self._btn_editar)

        self._btn_password = QPushButton(tr("Cambiar contraseña"))
        self._btn_password.setFixedHeight(32)
        self._btn_password.setCursor(Qt.PointingHandCursor)
        self._btn_password.setStyleSheet(_BTN_SS)
        self._btn_password.clicked.connect(self._usr_cambiar_pass)
        hl_acc.addWidget(self._btn_password)

        self._btn_codigo = QPushButton(tr("Código de recuperación"))
        self._btn_codigo.setFixedHeight(32)
        self._btn_codigo.setCursor(Qt.PointingHandCursor)
        self._btn_codigo.setStyleSheet(_BTN_SS)
        self._btn_codigo.setToolTip(tr(
            "Crear un código nuevo para esta cuenta: sirve para poner otra "
            "contraseña si se olvida. El anterior deja de valer."))
        self._btn_codigo.clicked.connect(self._usr_codigo)
        hl_acc.addWidget(self._btn_codigo)

        self._btn_toggle = QPushButton(tr("Activar/Desactivar"))
        self._btn_toggle.setFixedHeight(32)
        self._btn_toggle.setCursor(Qt.PointingHandCursor)
        self._btn_toggle.setStyleSheet(_BTN_SS)
        self._btn_toggle.clicked.connect(self._usr_toggle)
        hl_acc.addWidget(self._btn_toggle)

        self._btn_eliminar = QPushButton(tr("Eliminar"))
        self._btn_eliminar.setFixedHeight(32)
        self._btn_eliminar.setCursor(Qt.PointingHandCursor)
        self._btn_eliminar.setStyleSheet(_BTN_RED)
        self._btn_eliminar.clicked.connect(self._usr_eliminar)
        hl_acc.addWidget(self._btn_eliminar)

        vl_outer.addLayout(hl_acc)

        self._usr_msg = QLabel("")
        self._usr_msg.setStyleSheet(
            f"color:{GREEN}; font-size:11px; background:transparent; border:none;"
        )
        vl_outer.addWidget(self._usr_msg)

        self._usr_cargar_tabla()
        self._usr_table.selectionModel().selectionChanged.connect(self._usr_sel_changed)
        self._usr_sel_changed()
        return wrap

    def _usr_cargar_tabla(self):
        usuarios = listar_usuarios()
        self._usr_table.setRowCount(len(usuarios))
        for i, u in enumerate(usuarios):
            self._usr_table.setItem(i, 0, QTableWidgetItem(u.nombre))
            self._usr_table.setItem(i, 1, QTableWidgetItem(u.username))
            self._usr_table.setItem(i, 2, QTableWidgetItem(u.email))
            rol_item = QTableWidgetItem(u.rol.capitalize())
            self._usr_table.setItem(i, 3, rol_item)
            estado = tr("Activo") if u.activo else tr("Inactivo")
            est_item = QTableWidgetItem(estado)
            if not u.activo:
                est_item.setForeground(Qt.red)
            self._usr_table.setItem(i, 4, est_item)
            from utils.formatting import fecha_local
            fecha = fecha_local(u.creado_en)
            self._usr_table.setItem(i, 5, QTableWidgetItem(fecha))
            self._usr_table.item(i, 0).setData(Qt.UserRole, u.id)

    def _usr_sel_changed(self):
        tiene = bool(self._usr_table.selectedItems())
        u_actual = usuario_actual()
        uid = self._usr_id_seleccionado()
        es_self = uid == (u_actual.id if u_actual else -1)
        self._btn_editar.setEnabled(tiene)
        self._btn_password.setEnabled(tiene)
        self._btn_codigo.setEnabled(tiene)
        self._btn_toggle.setEnabled(tiene and not es_self)
        self._btn_eliminar.setEnabled(tiene and not es_self)

    def _usr_id_seleccionado(self) -> int | None:
        row = self._usr_table.currentRow()
        if row < 0:
            return None
        item = self._usr_table.item(row, 0)
        return item.data(Qt.UserRole) if item else None

    def _usr_nuevo(self):
        dlg = _UsuarioDialog(self)
        if dlg.exec() == QDialog.Accepted:
            d = dlg.datos()
            ok, msg = crear_admin(
                d['nombre'], d['username'], d['password'],
                email=d['email'], rol=d['rol']
            )
            self._usr_msg.setText(f"{'✓' if ok else '✗'}  {msg}")
            self._usr_msg.setStyleSheet(
                f"color:{'#68B723' if ok else '#C6262E'}; font-size:11px;"
                f" background:transparent; border:none;"
            )
            if ok:
                self._usr_cargar_tabla()
                nuevo = next((u for u in listar_usuarios()
                              if u.username == d['username']), None)
                if nuevo:
                    from utils.auth import crear_codigo_recuperacion
                    from views.recuperar_dialog import CodigoRecuperacionDialog
                    CodigoRecuperacionDialog(
                        crear_codigo_recuperacion(nuevo.id), self).exec()

    def _usr_editar(self):
        uid = self._usr_id_seleccionado()
        if not uid:
            return
        usuarios = listar_usuarios()
        usr = next((u for u in usuarios if u.id == uid), None)
        if not usr:
            return
        dlg = _UsuarioDialog(self, usuario=usr)
        if dlg.exec() == QDialog.Accepted:
            d = dlg.datos()
            ok, msg = actualizar_usuario(uid, d['nombre'], d['username'], d['email'], d['rol'])
            self._usr_msg.setText(f"{'✓' if ok else '✗'}  {msg}")
            self._usr_msg.setStyleSheet(
                f"color:{'#68B723' if ok else '#C6262E'}; font-size:11px;"
                f" background:transparent; border:none;"
            )
            if ok:
                self._usr_cargar_tabla()

    def _usr_cambiar_pass(self):
        uid = self._usr_id_seleccionado()
        if not uid:
            return
        dlg = _CambiarPasswordDialog(self)
        if dlg.exec() == QDialog.Accepted:
            ok, msg = cambiar_password(uid, dlg.password())
            self._usr_msg.setText(f"{'✓' if ok else '✗'}  {msg}")
            self._usr_msg.setStyleSheet(
                f"color:{'#68B723' if ok else '#C6262E'}; font-size:11px;"
                f" background:transparent; border:none;"
            )

    def _usr_codigo(self):
        uid = self._usr_id_seleccionado()
        if not uid:
            return
        from utils.auth import crear_codigo_recuperacion, tiene_codigo_recuperacion
        from views.recuperar_dialog import CodigoRecuperacionDialog
        if tiene_codigo_recuperacion(uid) and QMessageBox.question(
                self, tr("Código de recuperación"),
                tr("Esta cuenta ya tiene un código. ¿Crear otro? El anterior "
                   "dejará de valer."),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        CodigoRecuperacionDialog(crear_codigo_recuperacion(uid), self).exec()

    def _usr_toggle(self):
        uid = self._usr_id_seleccionado()
        if not uid:
            return
        ok, msg = toggle_activo(uid)
        self._usr_msg.setText(f"{'✓' if ok else '✗'}  {msg}")
        self._usr_msg.setStyleSheet(
            f"color:{'#68B723' if ok else '#C6262E'}; font-size:11px;"
            f" background:transparent; border:none;"
        )
        if ok:
            self._usr_cargar_tabla()

    def _usr_eliminar(self):
        uid = self._usr_id_seleccionado()
        if not uid:
            return
        row = self._usr_table.currentRow()
        nombre = self._usr_table.item(row, 0).text()
        resp = QMessageBox.question(
            self, tr("Eliminar usuario"),
            tr("¿Eliminar permanentemente a «{nombre}»?\nEsta acción no se puede deshacer.").format(
                nombre=nombre),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if resp != QMessageBox.Yes:
            return
        ok, msg = eliminar_usuario(uid)
        self._usr_msg.setText(f"{'✓' if ok else '✗'}  {msg}")
        self._usr_msg.setStyleSheet(
            f"color:{'#68B723' if ok else '#C6262E'}; font-size:11px;"
            f" background:transparent; border:none;"
        )
        if ok:
            self._usr_cargar_tabla()

    def _actualizar_ejemplo(self, _n: int = 0):
        nm = self.spin_dec.value()
        nt = self.spin_dec_met.value()
        nc = self.spin_dec_cant['MO'].value()
        self.lbl_ej.setText(
            tr("Ejemplo — monto: {monto}   ·   "
               "metrado: {metrado}   ·   "
               "cantidad MO: {cantidad}").format(
                monto=f"{1234.5678:,.{nm}f}", metrado=f"{125.4567:,.{nt}f}",
                cantidad=f"{0.666667:.{nc}f}")
        )

    def _guardar_decimales(self):
        n_ppto = self.spin_dec.value()
        n_met  = self.spin_dec_met.value()
        n_cant = {t: sp.value() for t, sp in self.spin_dec_cant.items()}
        conn = get_db()
        for clave, val in (('decimales_presupuesto', n_ppto),
                           ('decimales_metrado', n_met),
                           *((f'decimales_cantidad_{t.lower()}', n) for t, n in n_cant.items())):
            conn.execute(
                "INSERT OR REPLACE INTO configuracion (clave, valor) VALUES (?, ?)",
                (clave, str(val))
            )
        conn.commit()
        conn.close()
        set_decimales_ppto(n_ppto)
        set_decimales_metrado(n_met)
        for t, n in n_cant.items():
            set_decimales_cant_acu(n, t)
        cant_txt = " · ".join(f"{t} {n}" for t, n in n_cant.items())
        self.lbl_dec_estado.setText(
            "✓  " + tr("Guardado: montos {n_ppto} · metrados {n_met} · cantidades {cant}. "
                       "Para recalcular el P.U. de las partidas, usa Recalcular (F5) en el proyecto.").format(
                n_ppto=n_ppto, n_met=n_met, cant=cant_txt)
        )


# ═══════════════════════════════════════════════════════════════════════════════
# Diálogos auxiliares para administración de usuarios
# ═══════════════════════════════════════════════════════════════════════════════

_DLG_INP_SS = (
    f"QLineEdit {{ border:1.5px solid {SILVER_300}; border-radius:6px;"
    f" padding:0 12px; font-size:13px; color:{SLATE_700}; background:white;"
    f" min-height:36px; }}"
    f"QLineEdit:focus {{ border-color:{ORANGE}; }}"
)
_DLG_COMBO_SS = (
    f"QComboBox {{ border:1.5px solid {SILVER_300}; border-radius:6px;"
    f" padding:0 12px; font-size:13px; color:{SLATE_700}; background:white;"
    f" min-height:36px; }}"
    f"QComboBox:focus {{ border-color:{ORANGE}; }}"
    f"QComboBox::drop-down {{ border:none; width:24px; }}"
)
_DLG_LBL_SS = f"color:{SLATE_700}; font-size:12px; background:transparent; border:none;"


class _UsuarioDialog(QDialog):
    """Crear o editar un usuario."""

    def __init__(self, parent=None, usuario=None):
        super().__init__(parent)
        self._usuario = usuario
        self.setWindowTitle(tr("Editar usuario") if usuario else tr("Nuevo usuario"))
        self.setFixedWidth(400)
        self.setWindowModality(Qt.WindowModal)
        self._build_ui()

    def _build_ui(self):
        vl = QVBoxLayout(self)
        vl.setContentsMargins(24, 20, 24, 20)
        vl.setSpacing(10)

        lbl_n = QLabel(tr("Nombre completo"))
        lbl_n.setStyleSheet(_DLG_LBL_SS)
        vl.addWidget(lbl_n)
        self._inp_nombre = QLineEdit()
        self._inp_nombre.setStyleSheet(_DLG_INP_SS)
        self._inp_nombre.setPlaceholderText(tr("Nombre y apellidos"))
        vl.addWidget(self._inp_nombre)

        lbl_u = QLabel(tr("Usuario"))
        lbl_u.setStyleSheet(_DLG_LBL_SS)
        vl.addWidget(lbl_u)
        self._inp_username = QLineEdit()
        self._inp_username.setStyleSheet(_DLG_INP_SS)
        self._inp_username.setPlaceholderText(tr("nombre de usuario"))
        vl.addWidget(self._inp_username)

        lbl_e = QLabel(tr("Email"))
        lbl_e.setStyleSheet(_DLG_LBL_SS)
        vl.addWidget(lbl_e)
        self._inp_email = QLineEdit()
        self._inp_email.setStyleSheet(_DLG_INP_SS)
        self._inp_email.setPlaceholderText(tr("correo@dominio.com (opcional)"))
        vl.addWidget(self._inp_email)

        lbl_r = QLabel(tr("Rol"))
        lbl_r.setStyleSheet(_DLG_LBL_SS)
        vl.addWidget(lbl_r)
        self._combo_rol = QComboBox()
        self._combo_rol.setStyleSheet(_DLG_COMBO_SS)
        self._combo_rol.addItems(["admin", "usuario"])
        vl.addWidget(self._combo_rol)

        if not self._usuario:
            lbl_p = QLabel(tr("Contraseña"))
            lbl_p.setStyleSheet(_DLG_LBL_SS)
            vl.addWidget(lbl_p)
            self._inp_pass = QLineEdit()
            self._inp_pass.setStyleSheet(_DLG_INP_SS)
            self._inp_pass.setEchoMode(QLineEdit.Password)
            self._inp_pass.setPlaceholderText(tr("mín. 6 caracteres"))
            vl.addWidget(self._inp_pass)

            lbl_p2 = QLabel(tr("Confirmar contraseña"))
            lbl_p2.setStyleSheet(_DLG_LBL_SS)
            vl.addWidget(lbl_p2)
            self._inp_pass2 = QLineEdit()
            self._inp_pass2.setStyleSheet(_DLG_INP_SS)
            self._inp_pass2.setEchoMode(QLineEdit.Password)
            vl.addWidget(self._inp_pass2)

        self._lbl_err = QLabel("")
        self._lbl_err.setStyleSheet(
            "color:#C6262E; font-size:12px; background:transparent; border:none;"
        )
        self._lbl_err.setAlignment(Qt.AlignCenter)
        vl.addWidget(self._lbl_err)

        hl = QHBoxLayout()
        hl.addStretch()
        btn_cancel = QPushButton(tr("Cancelar"))
        btn_cancel.setFixedHeight(34)
        btn_cancel.setStyleSheet(
            f"QPushButton {{ background:white; color:{SLATE_700};"
            f" border:1px solid {SILVER_300}; border-radius:6px;"
            f" font-size:12px; padding:0 16px; }}"
            f"QPushButton:hover {{ background:#E8EAED; }}"
        )
        btn_cancel.clicked.connect(self.reject)
        hl.addWidget(btn_cancel)

        btn_ok = QPushButton(tr("Guardar"))
        btn_ok.setFixedHeight(34)
        btn_ok.setStyleSheet(BTN_PRIMARY_SS)
        btn_ok.clicked.connect(self._validar)
        hl.addWidget(btn_ok)
        vl.addLayout(hl)

        if self._usuario:
            self._inp_nombre.setText(self._usuario.nombre)
            self._inp_username.setText(self._usuario.username)
            self._inp_email.setText(self._usuario.email)
            idx = self._combo_rol.findText(self._usuario.rol)
            if idx >= 0:
                self._combo_rol.setCurrentIndex(idx)

    def _validar(self):
        nombre = self._inp_nombre.text().strip()
        username = self._inp_username.text().strip()
        if not nombre or not username:
            self._lbl_err.setText(tr("Nombre y usuario son obligatorios"))
            return
        if not self._usuario:
            p1 = self._inp_pass.text()
            p2 = self._inp_pass2.text()
            if not p1:
                self._lbl_err.setText(tr("La contraseña es obligatoria"))
                return
            if p1 != p2:
                self._lbl_err.setText(tr("Las contraseñas no coinciden"))
                return
            if len(p1) < 6:
                self._lbl_err.setText(tr("Mínimo 6 caracteres"))
                return
        self.accept()

    def datos(self) -> dict:
        d = {
            'nombre': self._inp_nombre.text().strip(),
            'username': self._inp_username.text().strip(),
            'email': self._inp_email.text().strip(),
            'rol': self._combo_rol.currentText(),
        }
        if not self._usuario:
            d['password'] = self._inp_pass.text()
        return d


class _CambiarPasswordDialog(QDialog):
    """Diálogo para cambiar contraseña de un usuario."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Cambiar contraseña"))
        self.setFixedWidth(360)
        self.setWindowModality(Qt.WindowModal)
        self._build_ui()

    def _build_ui(self):
        vl = QVBoxLayout(self)
        vl.setContentsMargins(24, 20, 24, 20)
        vl.setSpacing(10)

        lbl = QLabel(tr("Nueva contraseña"))
        lbl.setStyleSheet(_DLG_LBL_SS)
        vl.addWidget(lbl)
        self._inp_pass = QLineEdit()
        self._inp_pass.setStyleSheet(_DLG_INP_SS)
        self._inp_pass.setEchoMode(QLineEdit.Password)
        self._inp_pass.setPlaceholderText(tr("mín. 6 caracteres"))
        vl.addWidget(self._inp_pass)

        lbl2 = QLabel(tr("Confirmar contraseña"))
        lbl2.setStyleSheet(_DLG_LBL_SS)
        vl.addWidget(lbl2)
        self._inp_pass2 = QLineEdit()
        self._inp_pass2.setStyleSheet(_DLG_INP_SS)
        self._inp_pass2.setEchoMode(QLineEdit.Password)
        vl.addWidget(self._inp_pass2)

        self._lbl_err = QLabel("")
        self._lbl_err.setStyleSheet(
            "color:#C6262E; font-size:12px; background:transparent; border:none;"
        )
        self._lbl_err.setAlignment(Qt.AlignCenter)
        vl.addWidget(self._lbl_err)

        hl = QHBoxLayout()
        hl.addStretch()
        btn_cancel = QPushButton(tr("Cancelar"))
        btn_cancel.setFixedHeight(34)
        btn_cancel.setStyleSheet(
            f"QPushButton {{ background:white; color:{SLATE_700};"
            f" border:1px solid {SILVER_300}; border-radius:6px;"
            f" font-size:12px; padding:0 16px; }}"
            f"QPushButton:hover {{ background:#E8EAED; }}"
        )
        btn_cancel.clicked.connect(self.reject)
        hl.addWidget(btn_cancel)

        btn_ok = QPushButton(tr("Cambiar"))
        btn_ok.setFixedHeight(34)
        btn_ok.setStyleSheet(BTN_PRIMARY_SS)
        btn_ok.clicked.connect(self._validar)
        hl.addWidget(btn_ok)
        vl.addLayout(hl)

    def _validar(self):
        p1 = self._inp_pass.text()
        p2 = self._inp_pass2.text()
        if not p1:
            self._lbl_err.setText(tr("Ingresa la nueva contraseña"))
            return
        if p1 != p2:
            self._lbl_err.setText(tr("Las contraseñas no coinciden"))
            return
        if len(p1) < 6:
            self._lbl_err.setText(tr("Mínimo 6 caracteres"))
            return
        self.accept()

    def password(self) -> str:
        return self._inp_pass.text()
