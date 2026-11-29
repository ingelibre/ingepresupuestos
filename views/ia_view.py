# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""IAView — vista standalone para configurar Inteligencia Artificial.

Extraída de `ConfiguracionView` porque la configuración de IA es lo
suficientemente amplia (6 proveedores, claves, modelos, conexión) como para
merecer su propia entrada en el sidebar y la toolbar de proyecto.
"""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QFrame, QFormLayout,
    QLineEdit, QButtonGroup, QRadioButton, QStackedWidget,
    QScrollArea, QSizePolicy, QComboBox,
)
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont

from core.database import get_config, set_config
from utils.theme import BTN_PRIMARY_SS
from utils.i18n import tr, N_


SLATE_700  = "#273445"
SLATE_500  = "#485A6C"
SLATE_300  = "#667885"
SILVER_100 = "#F8F9FA"
SILVER_300 = "#D4D4D4"
ORANGE     = "#F37329"
ORANGE_DRK = "#C0621A"
GREEN      = "#68B723"
RED        = "#C6262E"

_CARD_SS = "QFrame#iaCard { background:white; border-radius:10px; border:none; }"
_SEC_SS  = (
    f"color:{SLATE_700}; font-size:13px; font-weight:700; "
    f"background:transparent; border:none;"
)
_NOTE_SS = (
    f"color:{SLATE_300}; font-size:11px; "
    f"background:transparent; border:none;"
)
_BTN_SAVE = BTN_PRIMARY_SS  # alias retro-compatible

# Cada proveedor recuerda su propia clave en un campo de config aparte.
# `api_key` (sin sufijo) sigue siendo la clave del proveedor ACTIVO — es la que
# lee el runtime (~20 sitios). Ollama no usa clave.
_API_KEY_CFG = {
    'groq':       'api_key_groq',
    'anthropic':  'api_key_anthropic',
    'openai':     'api_key_openai',
    'gemini':     'api_key_gemini',
    'openrouter': 'api_key_openrouter',
    'deepseek':   'api_key_deepseek',
    'qwen':       'api_key_qwen',
}


# ── Worker para obtener modelos de OpenRouter ─────────────────────────────

class _WorkerModelos(QThread):
    terminado = Signal(list, str)   # (lista_modelos, error)

    def __init__(self, api_key: str = ''):
        super().__init__()
        self.api_key = api_key

    def run(self):
        import json, urllib.request, urllib.error
        try:
            req = urllib.request.Request(
                'https://openrouter.ai/api/v1/models',
                headers={
                    'Authorization': f'Bearer {self.api_key}' if self.api_key else '',
                    'User-Agent': 'ingePresupuestos/1.0',
                },
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read())

            modelos = []
            for m in data.get('data', []):
                mid  = m.get('id', '')
                name = m.get('name', mid)
                if not mid:
                    continue
                arch = m.get('architecture', {}).get('modality', '') or ''
                if arch and 'text' not in arch:
                    continue
                price_in  = float(m.get('pricing', {}).get('prompt',     '0') or 0)
                price_out = float(m.get('pricing', {}).get('completion',  '0') or 0)
                es_gratis = (price_in == 0 and price_out == 0)
                modelos.append((mid, name, es_gratis, price_in, price_out))

            # Gratuitos primero, y dentro de ellos por familias de calidad
            # conocida (igual criterio que la auto-reparación del runtime):
            # el primer :free de la lista es una opción RECOMENDABLE, no el
            # primero del alfabeto (LiquidAI 2.6B quedaba arriba y es
            # demasiado chico para redactar especificaciones).
            _PREF = ('gpt-oss', 'glm', 'nemotron-3-super', 'gemma', 'nemotron')

            def _rango(mid: str) -> int:
                for i, fam in enumerate(_PREF):
                    if fam in mid:
                        return i
                return len(_PREF)

            modelos.sort(key=lambda x: (not x[2], _rango(x[0]), x[1].lower()))
            self.terminado.emit(modelos, '')
        except urllib.error.URLError as e:
            self.terminado.emit([], tr('Sin conexión: {motivo}').format(motivo=e.reason))
        except Exception as e:
            self.terminado.emit([], str(e))


class _WorkerModelosGemini(QThread):
    """Pregunta a Google qué modelos puede usar la clave (hilo aparte: es red)."""
    terminado = Signal(list, str)

    def __init__(self, api_key: str):
        super().__init__()
        self.api_key = api_key

    def run(self):
        from core.ai_specs import listar_modelos_gemini
        modelos, err = listar_modelos_gemini(self.api_key)
        self.terminado.emit(modelos, err)


# Modelos de Gemini que vale la pena ofrecer sin preguntarle a Google: pocos y
# con una nota de para qué sirve cada uno. La lista completa de Google trae
# quince entradas entre versiones viejas, imagen y audio, y eso sí confunde
# (Marco, 8 sep 2026). «Ver modelos de mi cuenta» trae los reales.
GEMINI_MODELOS = (
    ('gemini-2.5-flash',      N_('recomendado · gratuito y rápido')),
    ('gemini-2.5-flash-lite', N_('más rápido, menos preciso · gratuito')),
    ('gemini-2.5-pro',        N_('mejor razonamiento · cuota gratuita baja')),
    ('gemini-2.0-flash',      N_('generación anterior, estable · gratuito')),
)
GEMINI_MODELO_DEFECTO = 'gemini-2.5-flash'


class _ModeloCombo(QComboBox):
    """Desplegable EDITABLE de modelos: cada ítem muestra «id — nota» pero
    `text()` devuelve solo el id, y quien tenga un modelo nuevo puede
    escribirlo a mano. Conserva la API `text()`/`setText()` del QLineEdit
    al que reemplaza, así el guardado y la carga no cambian."""

    def __init__(self, modelos, defecto: str):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setFixedHeight(32)
        self._defecto = defecto
        self.poner(modelos)

    def poner(self, modelos, conservar: str | None = None):
        actual = conservar if conservar is not None else self.text()
        self.blockSignals(True)
        self.clear()
        for mid, nota in modelos:
            self.addItem(f"{mid}  —  {tr(nota)}" if nota else mid, mid)
        self.blockSignals(False)
        self.setText(actual or self._defecto)

    def text(self) -> str:
        i = self.currentIndex()
        if i >= 0 and self.currentText() == self.itemText(i):
            return str(self.itemData(i) or '').strip()
        return self.currentText().split('—')[0].strip()

    def setText(self, mid: str):
        mid = (mid or '').strip()
        i = self.findData(mid)
        if i >= 0:
            self.setCurrentIndex(i)
        else:
            self.setCurrentIndex(-1)
            self.setEditText(mid)


# ── Worker para probar conexión IA ────────────────────────────────────────

class _WorkerProbar(QThread):
    terminado = Signal(bool, str, str)   # (ok, mensaje, proveedor_nombre)

    def __init__(self, ia_proveedor, api_key, ollama_url, ollama_modelo,
                 openai_modelo='', gemini_modelo='', openrouter_modelo='',
                 deepseek_modelo='', qwen_modelo=''):
        super().__init__()
        self.ia_proveedor      = ia_proveedor
        self.api_key           = api_key
        self.ollama_url        = ollama_url
        self.ollama_modelo     = ollama_modelo
        self.openai_modelo     = openai_modelo
        self.gemini_modelo     = gemini_modelo
        self.openrouter_modelo = openrouter_modelo
        self.deepseek_modelo   = deepseek_modelo
        self.qwen_modelo       = qwen_modelo

    def run(self):
        try:
            set_config('ia_proveedor',    self.ia_proveedor)
            set_config('api_key',         self.api_key)
            # Recordar la clave de ESTE proveedor (persistencia por proveedor).
            if self.ia_proveedor in _API_KEY_CFG:
                set_config(_API_KEY_CFG[self.ia_proveedor], self.api_key)
            set_config('ollama_url',      self.ollama_url)
            set_config('ollama_modelo',   self.ollama_modelo)
            set_config('openai_modelo',   self.openai_modelo)
            set_config('gemini_modelo',   self.gemini_modelo)
            set_config('openrouter_modelo', self.openrouter_modelo)
            set_config('deepseek_modelo',   self.deepseek_modelo)
            set_config('qwen_modelo',       self.qwen_modelo)
            from core.ai_specs import probar_conexion
            ok, msg, prov = probar_conexion(self.api_key, self.ia_proveedor)
            self.terminado.emit(ok, msg, prov)
        except Exception as e:
            self.terminado.emit(False, str(e), '')


class IAView(QWidget):
    """Configuración de Inteligencia Artificial — vista standalone."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setProperty("vista_nombre", "ia")
        self.setStyleSheet(f"background:{SILVER_100};")
        self._worker = None
        self._build_ui()
        self._cargar_ia()

    def _build_ui(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(f"background:{SILVER_100};")

        inner = QWidget()
        inner.setStyleSheet(f"background:{SILVER_100};")
        root = QVBoxLayout(inner)
        root.setContentsMargins(32, 24, 32, 32)
        root.setSpacing(20)

        lbl_t = QLabel(tr("Inteligencia artificial"))
        lbl_t.setStyleSheet(
            f"color:{SLATE_700}; font-size:18px; font-weight:700; "
            f"background:transparent; border:none;"
        )
        root.addWidget(lbl_t)

        root.addWidget(self._card_ia())
        root.addStretch()
        # Referenciamos el root layout para que callers externos puedan
        # extender la vista con cards adicionales vía `agregar_seccion()`.
        self._root_layout = root

        scroll.setWidget(inner)
        main = QVBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.addWidget(scroll)

    def agregar_seccion(self, widget: QWidget) -> None:
        """Inserta un widget al final del scroll de Configuración IA (antes
        del stretch). Usado para anexar cards relacionadas con IA que viven
        en otros archivos (e.g. Asistente Tuxia desde ConfiguracionView)."""
        if not hasattr(self, '_root_layout'):
            return
        # Insertar antes del último item (que es el addStretch).
        self._root_layout.insertWidget(
            self._root_layout.count() - 1, widget
        )

    # ── Card IA ───────────────────────────────────────────────────────────

    def _card_ia(self) -> QFrame:
        from utils.theme import apply_shadow
        card = QFrame()
        card.setObjectName("iaCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(_CARD_SS)
        apply_shadow(card, 'sm')
        vl = QVBoxLayout(card)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(12)

        lbl = QLabel(tr("Proveedor de IA"))
        lbl.setStyleSheet(_SEC_SS)
        vl.addWidget(lbl)
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep)

        nota = QLabel(tr(
            "La IA es opcional y funciona con la cuenta que tú elijas: sirve "
            "para conversar con Tuxia, revisar el proyecto, sugerir partidas y "
            "redactar especificaciones técnicas.<br><br>"
            "<b>Cómo empezar:</b> 1) elige un proveedor — <b>Groq</b>, <b>Gemini</b> y "
            "<b>OpenRouter</b> tienen plan gratuito; <b>Ollama</b> corre en tu "
            "PC sin internet ni clave — · 2) crea tu clave en el enlace que "
            "muestra el panel y pégala · 3) pulsa «Probar conexión» y luego "
            "Guardar. La clave se guarda solo en este equipo."
        ))
        nota.setTextFormat(Qt.RichText)
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        vl.addWidget(nota)

        # ── Selector de proveedor ─────────────────────────────────────
        grid_radio = QGridLayout()
        grid_radio.setHorizontalSpacing(20)
        grid_radio.setVerticalSpacing(6)
        self._bg_prov = QButtonGroup(self)

        self.rb_groq        = QRadioButton(tr("Groq  (gratuito)"))
        self.rb_openrouter  = QRadioButton(tr("OpenRouter  (gratuito)"))
        self.rb_gemini      = QRadioButton(tr("Google Gemini  (gratuito)"))
        self.rb_openai      = QRadioButton("OpenAI  (GPT-4o)")
        self.rb_anthropic   = QRadioButton("Anthropic Claude")
        self.rb_ollama      = QRadioButton(tr("Ollama  (local, sin internet)"))
        self.rb_deepseek    = QRadioButton(tr("DeepSeek  (muy económico)"))
        self.rb_qwen        = QRadioButton("Qwen  (Alibaba)")

        _RB_SS = "font-size:12px; background:transparent; border:none;"
        for rb in (self.rb_groq, self.rb_openrouter, self.rb_gemini,
                   self.rb_openai, self.rb_anthropic, self.rb_ollama,
                   self.rb_deepseek, self.rb_qwen):
            rb.setStyleSheet(_RB_SS)
            self._bg_prov.addButton(rb)

        grid_radio.addWidget(self.rb_groq,       0, 0)
        grid_radio.addWidget(self.rb_openrouter, 0, 1)
        grid_radio.addWidget(self.rb_gemini,     1, 0)
        grid_radio.addWidget(self.rb_openai,     1, 1)
        grid_radio.addWidget(self.rb_anthropic,  2, 0)
        grid_radio.addWidget(self.rb_ollama,     2, 1)
        grid_radio.addWidget(self.rb_deepseek,   3, 0)
        grid_radio.addWidget(self.rb_qwen,       3, 1)
        vl.addLayout(grid_radio)

        # ── Stack de paneles ──────────────────────────────────────────
        self.stack_ia = QStackedWidget()
        self.stack_ia.addWidget(self._panel_groq())        # 0
        self.stack_ia.addWidget(self._panel_anthropic())   # 1
        self.stack_ia.addWidget(self._panel_ollama())      # 2
        self.stack_ia.addWidget(self._panel_openai())      # 3
        self.stack_ia.addWidget(self._panel_gemini())      # 4
        self.stack_ia.addWidget(self._panel_openrouter())  # 5
        self.stack_ia.addWidget(self._panel_deepseek())    # 6
        self.stack_ia.addWidget(self._panel_qwen())        # 7
        vl.addWidget(self.stack_ia)

        self.rb_groq.toggled.connect(lambda on:       on and self.stack_ia.setCurrentIndex(0))
        self.rb_anthropic.toggled.connect(lambda on:  on and self.stack_ia.setCurrentIndex(1))
        self.rb_ollama.toggled.connect(lambda on:     on and self.stack_ia.setCurrentIndex(2))
        self.rb_openai.toggled.connect(lambda on:     on and self.stack_ia.setCurrentIndex(3))
        self.rb_gemini.toggled.connect(lambda on:     on and self.stack_ia.setCurrentIndex(4))
        self.rb_openrouter.toggled.connect(lambda on: on and self.stack_ia.setCurrentIndex(5))
        self.rb_deepseek.toggled.connect(lambda on:   on and self.stack_ia.setCurrentIndex(6))
        self.rb_qwen.toggled.connect(lambda on:       on and self.stack_ia.setCurrentIndex(7))
        self.rb_groq.setChecked(True)

        # ── Botones ───────────────────────────────────────────────────
        sep2 = QFrame(); sep2.setFrameShape(QFrame.HLine)
        sep2.setStyleSheet(f"color:{SILVER_300};")
        vl.addWidget(sep2)

        hl_btns = QHBoxLayout()
        hl_btns.setSpacing(8)

        self.btn_probar = QPushButton(tr("Probar conexión"))
        self.btn_probar.setFixedHeight(34)
        self.btn_probar.setStyleSheet(
            f"QPushButton {{ background:#F0F2F5; color:{SLATE_700}; border:1px solid {SILVER_300};"
            f" border-radius:6px; padding:0 18px; font-size:12px; }}"
            f"QPushButton:hover {{ background:#E8EAED; }}"
        )
        self.btn_probar.clicked.connect(self._probar_ia)
        hl_btns.addWidget(self.btn_probar)

        self.lbl_ia_estado = QLabel("")
        self.lbl_ia_estado.setWordWrap(True)
        self.lbl_ia_estado.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_ia_estado.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.lbl_ia_estado.setStyleSheet(
            f"font-size:11px; color:{SLATE_300}; "
            f"background:transparent; border:none;"
        )
        hl_btns.addWidget(self.lbl_ia_estado)

        hl_btns.addStretch()
        btn_ia_ok = QPushButton(tr("Guardar"))
        btn_ia_ok.setFixedHeight(34)
        btn_ia_ok.setStyleSheet(_BTN_SAVE)
        btn_ia_ok.clicked.connect(self._guardar_ia)
        hl_btns.addWidget(btn_ia_ok)
        vl.addLayout(hl_btns)

        return card

    # ── Helper: botón mostrar/ocultar clave ──────────────────────────────

    def _btn_ojo(self, inp: QLineEdit) -> QPushButton:
        btn = QPushButton("👁")
        btn.setFixedSize(34, 34)
        btn.setCheckable(True)
        btn.setToolTip(tr("Mostrar / ocultar clave"))
        btn.setStyleSheet(
            f"QPushButton {{"
            f"  background:white; color:{SLATE_300};"
            f"  border:1px solid {SILVER_300}; border-radius:6px;"
            f"  font-size:15px; padding:0;"
            f"}}"
            f"QPushButton:hover {{ background:{SILVER_100}; color:{SLATE_700}; }}"
            f"QPushButton:checked {{ background:{SILVER_100}; color:{ORANGE}; border-color:{ORANGE}; }}"
        )
        btn.toggled.connect(
            lambda on: inp.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password)
        )
        return btn

    def _panel_groq(self) -> QWidget:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(8)

        nota = QLabel(tr(
            "Groq ofrece modelos abiertos (GPT-OSS 120B, Qwen…) gratis con límite de tokens/minuto.<br>"
            "Obtén tu clave en  <a href='https://console.groq.com/keys'>console.groq.com/keys</a>"
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        nota.setOpenExternalLinks(True)
        vl.addWidget(nota)

        hl = QHBoxLayout()
        self.inp_groq = QLineEdit()
        self.inp_groq.setEchoMode(QLineEdit.Password)
        self.inp_groq.setPlaceholderText("gsk_xxxxxxxxxxxxxxxxxxxx")
        self.inp_groq.setFixedHeight(34)
        self.inp_groq.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:12px; }}"
        )
        hl.addWidget(self.inp_groq)
        hl.addWidget(self._btn_ojo(self.inp_groq))
        vl.addLayout(hl)
        return w

    def _panel_anthropic(self) -> QWidget:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(8)

        nota = QLabel(tr(
            "Anthropic Claude Haiku: rápido y económico para specs técnicas.<br>"
            "Obtén tu clave en  <a href='https://console.anthropic.com/settings/keys'>console.anthropic.com/settings/keys</a>"
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        nota.setOpenExternalLinks(True)
        vl.addWidget(nota)

        hl = QHBoxLayout()
        self.inp_anthropic = QLineEdit()
        self.inp_anthropic.setEchoMode(QLineEdit.Password)
        self.inp_anthropic.setPlaceholderText("sk-ant-xxxxxxxxxxxxxxxxxxxx")
        self.inp_anthropic.setFixedHeight(34)
        self.inp_anthropic.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:12px; }}"
        )
        hl.addWidget(self.inp_anthropic)
        hl.addWidget(self._btn_ojo(self.inp_anthropic))
        vl.addLayout(hl)
        return w

    def _panel_deepseek(self) -> QWidget:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(8)

        nota = QLabel(tr(
            "DeepSeek V4-Flash: calidad alta a precio MUY bajo (centavos por "
            "millón de tokens; con descuento adicional en horario valle).<br>"
            "Obtén tu clave en  "
            "<a href='https://platform.deepseek.com/api_keys'>platform.deepseek.com</a>"
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        nota.setOpenExternalLinks(True)
        vl.addWidget(nota)

        hl = QHBoxLayout()
        self.inp_deepseek = QLineEdit()
        self.inp_deepseek.setEchoMode(QLineEdit.Password)
        self.inp_deepseek.setPlaceholderText("sk-xxxxxxxxxxxxxxxxxxxx")
        self.inp_deepseek.setFixedHeight(34)
        self.inp_deepseek.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:12px; }}"
        )
        hl.addWidget(self.inp_deepseek)
        hl.addWidget(self._btn_ojo(self.inp_deepseek))
        vl.addLayout(hl)

        form = QFormLayout()
        form.setSpacing(6)
        self.inp_deepseek_modelo = QLineEdit()
        self.inp_deepseek_modelo.setPlaceholderText("deepseek-v4-flash")
        self.inp_deepseek_modelo.setFixedHeight(32)
        self.inp_deepseek_modelo.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:11px; }}"
        )
        form.addRow(tr("Modelo:"), self.inp_deepseek_modelo)
        vl.addLayout(form)

        modelos_nota = QLabel(tr(
            "Modelos: deepseek-v4-flash (recomendado) · deepseek-v4-pro"))
        modelos_nota.setStyleSheet(
            f"font-size:10px; color:{SLATE_300}; "
            f"background:transparent; border:none;"
        )
        vl.addWidget(modelos_nota)
        vl.addStretch()
        return w

    def _panel_qwen(self) -> QWidget:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(8)

        nota = QLabel(tr(
            "Qwen (Alibaba) vía Model Studio INTERNACIONAL — la clave del "
            "endpoint de China no funciona aquí.<br>Obtén tu clave en  "
            "<a href='https://modelstudio.console.alibabacloud.com/'>"
            "modelstudio.console.alibabacloud.com</a>"
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        nota.setOpenExternalLinks(True)
        vl.addWidget(nota)

        hl = QHBoxLayout()
        self.inp_qwen = QLineEdit()
        self.inp_qwen.setEchoMode(QLineEdit.Password)
        self.inp_qwen.setPlaceholderText("sk-xxxxxxxxxxxxxxxxxxxx")
        self.inp_qwen.setFixedHeight(34)
        self.inp_qwen.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:12px; }}"
        )
        hl.addWidget(self.inp_qwen)
        hl.addWidget(self._btn_ojo(self.inp_qwen))
        vl.addLayout(hl)

        form = QFormLayout()
        form.setSpacing(6)
        self.inp_qwen_modelo = QLineEdit()
        self.inp_qwen_modelo.setPlaceholderText("qwen3.6-flash")
        self.inp_qwen_modelo.setFixedHeight(32)
        self.inp_qwen_modelo.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:11px; }}"
        )
        form.addRow(tr("Modelo:"), self.inp_qwen_modelo)
        vl.addLayout(form)

        modelos_nota = QLabel(tr(
            "Modelos: qwen3.6-flash (recomendado) · qwen3.7-plus · qwen3.7-max"))
        modelos_nota.setStyleSheet(
            f"font-size:10px; color:{SLATE_300}; "
            f"background:transparent; border:none;"
        )
        vl.addWidget(modelos_nota)
        vl.addStretch()
        return w

    def _panel_openai(self) -> QWidget:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(8)

        nota = QLabel(tr(
            "GPT-4o-mini: muy buena calidad a bajo costo (~$0.15/millón de tokens).<br>"
            "GPT-4o: máxima calidad, más caro. Obtén tu clave en  "
            "<a href='https://platform.openai.com/api-keys'>platform.openai.com/api-keys</a>"
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        nota.setOpenExternalLinks(True)
        vl.addWidget(nota)

        hl = QHBoxLayout()
        self.inp_openai = QLineEdit()
        self.inp_openai.setEchoMode(QLineEdit.Password)
        self.inp_openai.setPlaceholderText("sk-xxxxxxxxxxxxxxxxxxxx")
        self.inp_openai.setFixedHeight(34)
        self.inp_openai.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:12px; }}"
        )
        hl.addWidget(self.inp_openai)
        hl.addWidget(self._btn_ojo(self.inp_openai))
        vl.addLayout(hl)

        form = QFormLayout()
        form.setSpacing(6)
        self.inp_openai_modelo = QLineEdit()
        self.inp_openai_modelo.setPlaceholderText("gpt-4o-mini")
        self.inp_openai_modelo.setFixedHeight(32)
        self.inp_openai_modelo.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:11px; }}"
        )
        form.addRow(tr("Modelo:"), self.inp_openai_modelo)
        vl.addLayout(form)

        modelos_nota = QLabel(tr("Modelos: gpt-4o-mini (recomendado) · gpt-4o · gpt-4-turbo"))
        modelos_nota.setStyleSheet(
            f"font-size:10px; color:{SLATE_300}; "
            f"background:transparent; border:none;"
        )
        vl.addWidget(modelos_nota)
        return w

    def _panel_gemini(self) -> QWidget:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(8)

        nota = QLabel(tr(
            "Google Gemini 2.5 Flash es gratuito con límites generosos. Si te quedas "
            "corto, activa facturación en Google AI Studio: la misma clave pasa al "
            "plan de pago, sin cambiar nada aquí.<br>"
            "Obtén tu clave en  <a href='https://aistudio.google.com/app/apikey'>aistudio.google.com/app/apikey</a>"
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        nota.setOpenExternalLinks(True)
        vl.addWidget(nota)

        hl = QHBoxLayout()
        self.inp_gemini = QLineEdit()
        self.inp_gemini.setEchoMode(QLineEdit.Password)
        self.inp_gemini.setPlaceholderText("AIzaxxxxxxxxxxxxxxxxxxxx")
        self.inp_gemini.setFixedHeight(34)
        self.inp_gemini.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:12px; }}"
        )
        hl.addWidget(self.inp_gemini)
        hl.addWidget(self._btn_ojo(self.inp_gemini))
        vl.addLayout(hl)

        form = QFormLayout()
        form.setSpacing(6)
        fila_m = QHBoxLayout()
        fila_m.setSpacing(6)
        self.inp_gemini_modelo = _ModeloCombo(GEMINI_MODELOS, GEMINI_MODELO_DEFECTO)
        self.inp_gemini_modelo.setStyleSheet(
            f"QComboBox {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:11px; }}"
        )
        fila_m.addWidget(self.inp_gemini_modelo, 1)
        self.btn_gemini_modelos = QPushButton(tr("Ver modelos de mi cuenta"))
        self.btn_gemini_modelos.setCursor(Qt.PointingHandCursor)
        self.btn_gemini_modelos.setFixedHeight(32)
        self.btn_gemini_modelos.setToolTip(tr(
            "Pregunta a Google qué modelos puede usar tu clave y los pone en la lista."))
        self.btn_gemini_modelos.clicked.connect(self._gemini_ver_modelos)
        fila_m.addWidget(self.btn_gemini_modelos)
        form.addRow(tr("Modelo:"), fila_m)
        vl.addLayout(form)

        self.lbl_gemini_modelos = QLabel(tr(
            "Con «gemini-2.5-flash» basta para casi todo. Puedes escribir otro "
            "modelo a mano, o pulsar «Ver modelos de mi cuenta» tras pegar la clave."
        ))
        self.lbl_gemini_modelos.setWordWrap(True)
        self.lbl_gemini_modelos.setStyleSheet(
            f"font-size:10px; color:{SLATE_300}; "
            f"background:transparent; border:none;"
        )
        vl.addWidget(self.lbl_gemini_modelos)
        return w

    def _gemini_ver_modelos(self):
        api_key = self.inp_gemini.text().strip()
        if not api_key:
            self.lbl_gemini_modelos.setText(tr("Primero pega tu clave de Gemini."))
            return
        self.btn_gemini_modelos.setEnabled(False)
        self.lbl_gemini_modelos.setText(tr("Consultando a Google…"))
        self._worker_gemini = _WorkerModelosGemini(api_key)
        self._worker_gemini.terminado.connect(self._on_gemini_modelos)
        self._worker_gemini.start()

    def _on_gemini_modelos(self, modelos: list, err: str):
        self.btn_gemini_modelos.setEnabled(True)
        if err or not modelos:
            self.lbl_gemini_modelos.setText(
                tr("No se pudo obtener la lista: {err}").format(
                    err=err or tr('la cuenta no devolvió modelos')))
            return
        notas = dict(GEMINI_MODELOS)
        self.inp_gemini_modelo.poner([(m, notas.get(m, '')) for m in modelos])
        self.lbl_gemini_modelos.setText(
            tr("{n} modelos disponibles con tu clave. Los «flash» estables van primero.").format(
                n=len(modelos)))

    def _panel_openrouter(self) -> QWidget:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(8)

        nota = QLabel(tr(
            "OpenRouter da acceso a decenas de modelos con una sola clave, incluyendo modelos gratuitos.<br>"
            "Obtén tu clave en  <a href='https://openrouter.ai/keys'>openrouter.ai/keys</a>"
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        nota.setOpenExternalLinks(True)
        vl.addWidget(nota)

        hl = QHBoxLayout()
        self.inp_openrouter = QLineEdit()
        self.inp_openrouter.setEchoMode(QLineEdit.Password)
        self.inp_openrouter.setPlaceholderText("sk-or-v1-xxxxxxxxxxxxxxxxxxxx")
        self.inp_openrouter.setFixedHeight(34)
        self.inp_openrouter.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:12px; }}"
        )
        hl.addWidget(self.inp_openrouter)
        hl.addWidget(self._btn_ojo(self.inp_openrouter))
        vl.addLayout(hl)

        # Lista de RESPALDO (si «↺ Actualizar lista» no ha corrido aún).
        # Ids verificados en vivo contra openrouter.ai/api/v1/models
        # (2026-08-18) — la anterior estaba entera retirada del catálogo.
        _gratis = tr("{name}  [gratis]")
        _barato = tr("{name}  [pago barato]")
        _pago = tr("{name}  [pago]")
        _OR_MODELOS = [
            ("openai/gpt-oss-20b:free",                 _gratis.format(name="⭐ GPT-OSS 20B")),
            ("z-ai/glm-5.2:free",                       _gratis.format(name="⭐ GLM 5.2")),
            ("nvidia/nemotron-3-super-120b-a12b:free",  _gratis.format(name="Nemotron 3 Super 120B")),
            ("google/gemma-4-31b-it:free",              _gratis.format(name="Gemma 4 31B")),
            ("deepseek/deepseek-v4-flash-0731",         _barato.format(name="DeepSeek V4 Flash")),
            ("qwen/qwen3.7-flash",                      _barato.format(name="Qwen 3.7 Flash")),
            ("google/gemini-3.6-flash",                 _pago.format(name="Gemini 3.6 Flash")),
            ("moonshotai/kimi-k3",                      _pago.format(name="Kimi K3")),
            ("anthropic/claude-sonnet-5",               _pago.format(name="Claude Sonnet 5")),
        ]

        # Popup styling cubierto por `install_global_popup_styles(app)`.
        _COMBO_SS = (
            f"QComboBox {{"
            f"  border:1px solid {SILVER_300}; border-radius:6px;"
            f"  padding:0 10px; font-size:11px; background:white;"
            f"}}"
            f"QComboBox::drop-down {{"
            f"  subcontrol-origin:padding; subcontrol-position:top right;"
            f"  width:26px; border-left:1px solid {SILVER_300};"
            f"  border-top-right-radius:6px; border-bottom-right-radius:6px;"
            f"  background:{SILVER_100};"
            f"}}"
        )

        hl_lbl = QHBoxLayout()
        lbl_mod = QLabel(tr("Modelo:"))
        lbl_mod.setStyleSheet(
            f"font-size:11px; color:{SLATE_500}; "
            f"background:transparent; border:none;"
        )
        hl_lbl.addWidget(lbl_mod)
        hl_lbl.addStretch()
        self.btn_or_refresh = QPushButton("↺  " + tr("Actualizar lista"))
        self.btn_or_refresh.setFixedHeight(24)
        self.btn_or_refresh.setStyleSheet(
            f"QPushButton {{ background:{SILVER_100}; color:{SLATE_500};"
            f" border:1px solid {SILVER_300}; border-radius:4px;"
            f" padding:0 10px; font-size:10px; }}"
            f"QPushButton:hover {{ background:#E8EAED; color:{SLATE_700}; }}"
            f"QPushButton:disabled {{ color:#AAAAAA; }}"
        )
        self.btn_or_refresh.clicked.connect(self._actualizar_modelos_or)
        hl_lbl.addWidget(self.btn_or_refresh)
        vl.addLayout(hl_lbl)

        self.inp_openrouter_modelo = QComboBox()
        self.inp_openrouter_modelo.setEditable(True)
        self.inp_openrouter_modelo.setFixedHeight(34)
        self.inp_openrouter_modelo.setStyleSheet(_COMBO_SS)
        for valor, etiqueta in _OR_MODELOS:
            self.inp_openrouter_modelo.addItem(etiqueta, userData=valor)
        vl.addWidget(self.inp_openrouter_modelo)

        self.lbl_or_modelos = QLabel("")
        self.lbl_or_modelos.setStyleSheet(
            f"font-size:10px; color:{SLATE_300}; "
            f"background:transparent; border:none;"
        )
        vl.addWidget(self.lbl_or_modelos)

        modelos_nota = QLabel(tr(
            "También puede escribir cualquier modelo de "
            "<a href='https://openrouter.ai/models?q=free'>openrouter.ai/models</a>"
        ))
        modelos_nota.setWordWrap(True)
        modelos_nota.setStyleSheet(
            f"font-size:10px; color:{SLATE_300}; "
            f"background:transparent; border:none;"
        )
        modelos_nota.setOpenExternalLinks(True)
        vl.addWidget(modelos_nota)
        return w

    def _panel_ollama(self) -> QWidget:
        w = QWidget()
        vl = QVBoxLayout(w)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(8)

        nota = QLabel(tr(
            "Ollama ejecuta modelos de IA localmente, sin internet ni costo.<br>"
            "Instala Ollama desde  <a href='https://ollama.com'>ollama.com</a>"
            "  y descarga un modelo (ej: <code>ollama pull llama3.2</code>)."
        ))
        nota.setWordWrap(True)
        nota.setStyleSheet(_NOTE_SS)
        nota.setOpenExternalLinks(True)
        vl.addWidget(nota)

        form = QFormLayout()
        form.setSpacing(8)

        self.inp_ollama_url = QLineEdit()
        self.inp_ollama_url.setPlaceholderText("http://localhost:11434")
        self.inp_ollama_url.setFixedHeight(34)
        self.inp_ollama_url.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:12px; }}"
        )
        form.addRow(tr("URL del servidor:"), self.inp_ollama_url)

        self.inp_ollama_modelo = QLineEdit()
        self.inp_ollama_modelo.setPlaceholderText("llama3.2")
        self.inp_ollama_modelo.setFixedHeight(34)
        self.inp_ollama_modelo.setStyleSheet(
            f"QLineEdit {{ border:1px solid {SILVER_300}; border-radius:6px;"
            f" padding:0 10px; font-size:12px; }}"
        )
        form.addRow(tr("Modelo:"), self.inp_ollama_modelo)
        vl.addLayout(form)

        modelos_nota = QLabel(tr(
            "Modelos recomendados: llama3.2 · mistral · phi3 · gemma3\n"
            "Para specs técnicas se recomienda un modelo de 7B parámetros o mayor."
        ))
        modelos_nota.setWordWrap(True)
        modelos_nota.setStyleSheet(
            f"font-size:10px; color:{SLATE_300}; "
            f"background:transparent; border:none;"
        )
        vl.addWidget(modelos_nota)
        return w

    # ── Cargar valores desde DB ───────────────────────────────────────────

    def _cargar_ia(self):
        ia_proveedor   = get_config('ia_proveedor',   '')
        api_key        = get_config('api_key',         '')
        ollama_url     = get_config('ollama_url',      'http://localhost:11434')
        ollama_modelo  = get_config('ollama_modelo',   'llama3.2')
        openai_modelo      = get_config('openai_modelo',      'gpt-4o-mini')
        gemini_modelo      = get_config('gemini_modelo',      GEMINI_MODELO_DEFECTO)
        openrouter_modelo  = get_config('openrouter_modelo',  'openai/gpt-oss-20b:free')
        deepseek_modelo    = get_config('deepseek_modelo',    'deepseek-v4-flash')
        qwen_modelo        = get_config('qwen_modelo',        'qwen3.6-flash')

        self.inp_ollama_url.setText(ollama_url)
        self.inp_ollama_modelo.setText(ollama_modelo)
        self.inp_openai_modelo.setText(openai_modelo)
        self.inp_gemini_modelo.setText(gemini_modelo)
        self.inp_deepseek_modelo.setText(deepseek_modelo)
        self.inp_qwen_modelo.setText(qwen_modelo)
        idx = self.inp_openrouter_modelo.findData(openrouter_modelo)
        if idx >= 0:
            self.inp_openrouter_modelo.setCurrentIndex(idx)
        else:
            self.inp_openrouter_modelo.setCurrentText(openrouter_modelo)

        # Cargar la clave GUARDADA de CADA proveedor en su propio campo, para
        # poder cambiar de proveedor sin volver a escribirla.
        inputs = {
            'groq':       self.inp_groq,
            'anthropic':  self.inp_anthropic,
            'openai':     self.inp_openai,
            'gemini':     self.inp_gemini,
            'openrouter': self.inp_openrouter,
            'deepseek':   self.inp_deepseek,
            'qwen':       self.inp_qwen,
        }
        for prov, inp in inputs.items():
            k = get_config(_API_KEY_CFG[prov], '')
            # Migración del esquema viejo (una sola `api_key`): si este proveedor
            # no tiene clave propia pero era el activo, sembrarla con la legacy.
            if not k and api_key and prov == ia_proveedor:
                k = api_key
            inp.setText(k)

        # Seleccionar el radio del proveedor activo.
        _RBS = {
            'groq': self.rb_groq, 'anthropic': self.rb_anthropic,
            'openai': self.rb_openai, 'gemini': self.rb_gemini,
            'openrouter': self.rb_openrouter, 'ollama': self.rb_ollama,
            'deepseek': self.rb_deepseek, 'qwen': self.rb_qwen,
        }
        if ia_proveedor in _RBS:
            _RBS[ia_proveedor].setChecked(True)
        elif api_key:
            # Sin proveedor guardado: adivinar por el prefijo de la legacy key.
            if   api_key.startswith('gsk_'):     self.rb_groq.setChecked(True);       self.inp_groq.setText(api_key)
            elif api_key.startswith('sk-ant-'):  self.rb_anthropic.setChecked(True);  self.inp_anthropic.setText(api_key)
            elif api_key.startswith('AIza'):     self.rb_gemini.setChecked(True);     self.inp_gemini.setText(api_key)
            elif api_key.startswith('sk-or-'):   self.rb_openrouter.setChecked(True); self.inp_openrouter.setText(api_key)
            elif api_key.startswith('sk-'):      self.rb_openai.setChecked(True);     self.inp_openai.setText(api_key)
            else:                                self.rb_groq.setChecked(True)
        else:
            self.rb_groq.setChecked(True)

    # ── Guardar / probar ──────────────────────────────────────────────────

    def _proveedor_seleccionado(self) -> str:
        if self.rb_groq.isChecked():       return 'groq'
        if self.rb_anthropic.isChecked():  return 'anthropic'
        if self.rb_openai.isChecked():     return 'openai'
        if self.rb_gemini.isChecked():     return 'gemini'
        if self.rb_openrouter.isChecked(): return 'openrouter'
        if self.rb_deepseek.isChecked():   return 'deepseek'
        if self.rb_qwen.isChecked():       return 'qwen'
        return 'ollama'

    def _api_key_actual(self) -> str:
        prov = self._proveedor_seleccionado()
        if prov == 'groq':       return self.inp_groq.text().strip()
        if prov == 'anthropic':  return self.inp_anthropic.text().strip()
        if prov == 'openai':     return self.inp_openai.text().strip()
        if prov == 'gemini':     return self.inp_gemini.text().strip()
        if prov == 'openrouter': return self.inp_openrouter.text().strip()
        if prov == 'deepseek':   return self.inp_deepseek.text().strip()
        if prov == 'qwen':       return self.inp_qwen.text().strip()
        return ''

    def _probar_ia(self):
        self.btn_probar.setEnabled(False)
        self.lbl_ia_estado.setStyleSheet(
            f"font-size:11px; color:{SLATE_300}; "
            f"background:transparent; border:none;"
        )
        self.lbl_ia_estado.setText(tr("Probando conexión…"))

        prov    = self._proveedor_seleccionado()
        api_key = self._api_key_actual()

        self._worker = _WorkerProbar(
            ia_proveedor     = prov,
            api_key          = api_key,
            ollama_url       = self.inp_ollama_url.text().strip()    or 'http://localhost:11434',
            ollama_modelo    = self.inp_ollama_modelo.text().strip()  or 'llama3.2',
            openai_modelo    = self.inp_openai_modelo.text().strip()  or 'gpt-4o-mini',
            gemini_modelo    = self.inp_gemini_modelo.text().strip()  or GEMINI_MODELO_DEFECTO,
            openrouter_modelo= self._openrouter_modelo_id(),
            deepseek_modelo  = self.inp_deepseek_modelo.text().strip() or 'deepseek-v4-flash',
            qwen_modelo      = self.inp_qwen_modelo.text().strip()     or 'qwen3.6-flash',
        )
        self._worker.terminado.connect(self._on_probar_terminado)
        self._worker.start()

    def _on_probar_terminado(self, ok: bool, msg: str, prov: str):
        self.btn_probar.setEnabled(True)
        color = GREEN if ok else RED
        prefix = "✓" if ok else "✗"
        self.lbl_ia_estado.setStyleSheet(
            f"font-size:11px; color:{color}; "
            f"background:transparent; border:none;"
        )
        self.lbl_ia_estado.setText(f"{prefix}  {msg}")

    def _actualizar_modelos_or(self):
        self.btn_or_refresh.setEnabled(False)
        self.btn_or_refresh.setText("↺  " + tr("Cargando…"))
        self.lbl_or_modelos.setText(tr("Consultando openrouter.ai…"))
        api_key = self.inp_openrouter.text().strip()
        self._worker_modelos = _WorkerModelos(api_key)
        self._worker_modelos.terminado.connect(self._on_modelos_or)
        self._worker_modelos.start()

    def _on_modelos_or(self, modelos: list, error: str):
        self.btn_or_refresh.setEnabled(True)
        self.btn_or_refresh.setText("↺  " + tr("Actualizar lista"))
        if error:
            self.lbl_or_modelos.setStyleSheet(
                f"font-size:10px; color:{RED}; "
                f"background:transparent; border:none;"
            )
            self.lbl_or_modelos.setText(tr("Error: {err}").format(err=error))
            return

        modelo_actual = self._openrouter_modelo_id()
        self.inp_openrouter_modelo.clear()

        n_gratis = 0
        for mid, name, es_gratis, price_in, price_out in modelos:
            if es_gratis:
                etiqueta = "⭐ " + tr("{name}  [gratis]").format(name=name)
                n_gratis += 1
            else:
                costo = price_in * 1_000_000
                etiqueta = tr("{name}  [${costo:.2f}/M tokens]").format(name=name, costo=costo)
            self.inp_openrouter_modelo.addItem(etiqueta, userData=mid)

        idx = self.inp_openrouter_modelo.findData(modelo_actual)
        if idx >= 0:
            self.inp_openrouter_modelo.setCurrentIndex(idx)
        else:
            self.inp_openrouter_modelo.setCurrentText(modelo_actual)

        n_total = len(modelos)
        self.lbl_or_modelos.setStyleSheet(
            f"font-size:10px; color:{GREEN}; "
            f"background:transparent; border:none;"
        )
        self.lbl_or_modelos.setText(
            "✓  " + tr("{n_total} modelos cargados  ·  {n_gratis} gratuitos").format(
                n_total=n_total, n_gratis=n_gratis)
        )

    def _openrouter_modelo_id(self) -> str:
        data = self.inp_openrouter_modelo.currentData()
        if data:
            return data
        return self.inp_openrouter_modelo.currentText().strip() or 'google/gemini-2.0-flash-exp:free'

    def _guardar_ia(self):
        prov    = self._proveedor_seleccionado()
        api_key = self._api_key_actual()

        # Guardar la clave de CADA proveedor en su propio campo → persisten
        # aunque cambies de proveedor (si se acaban los tokens de Groq, cambias
        # a Gemini y su clave ya quedó guardada).
        set_config('api_key_groq',       self.inp_groq.text().strip())
        set_config('api_key_anthropic',  self.inp_anthropic.text().strip())
        set_config('api_key_openai',     self.inp_openai.text().strip())
        set_config('api_key_gemini',     self.inp_gemini.text().strip())
        set_config('api_key_openrouter', self.inp_openrouter.text().strip())
        set_config('api_key_deepseek',   self.inp_deepseek.text().strip())
        set_config('api_key_qwen',       self.inp_qwen.text().strip())

        set_config('ia_proveedor',    prov)
        set_config('api_key',         api_key)   # clave del proveedor ACTIVO (la lee el runtime)
        set_config('ollama_url',      self.inp_ollama_url.text().strip()    or 'http://localhost:11434')
        set_config('ollama_modelo',   self.inp_ollama_modelo.text().strip() or 'llama3.2')
        set_config('openai_modelo',     self.inp_openai_modelo.text().strip()     or 'gpt-4o-mini')
        set_config('gemini_modelo',     self.inp_gemini_modelo.text().strip()     or GEMINI_MODELO_DEFECTO)
        set_config('openrouter_modelo', self._openrouter_modelo_id())
        set_config('deepseek_modelo',   self.inp_deepseek_modelo.text().strip() or 'deepseek-v4-flash')
        set_config('qwen_modelo',       self.inp_qwen_modelo.text().strip()     or 'qwen3.6-flash')

        self.lbl_ia_estado.setStyleSheet(
            f"font-size:11px; color:{GREEN}; "
            f"background:transparent; border:none;"
        )
        self.lbl_ia_estado.setText(
            "✓  " + tr("Guardado. Cada proveedor recuerda su clave — cambia de "
                       "proveedor y guarda para usarlo.")
        )
