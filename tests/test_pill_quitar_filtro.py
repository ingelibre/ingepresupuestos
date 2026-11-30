"""La «×» de un filtro del Inicio lo quita; el resto de la pill abre el menú."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
import PySide6.QtWidgets as qw
from PySide6.QtWidgets import QApplication

from views.dashboard_view import _PillDropdown

app = QApplication.instance() or QApplication([])


def _pill(monkeypatch):
    abiertos = []

    class _Menu(qw.QMenu):          # el menú real bloquearía la prueba
        def exec(self, *a):
            abiertos.append(1)
    monkeypatch.setattr(qw, 'QMenu', _Menu)
    p = _PillDropdown('Estado', [('En elaboración', 'elaboracion')])
    p.resize(160, 32)
    p.show()
    p._select('elaboracion', 1)
    cambios = []
    p.option_changed.connect(lambda: cambios.append(p.currentData()))
    return p, abiertos, cambios


def test_clic_en_la_x_quita_el_filtro(monkeypatch):
    p, abiertos, cambios = _pill(monkeypatch)
    QTest.mouseClick(p, Qt.LeftButton, pos=QPoint(p.width() - 10, 16))
    assert cambios == [''] and abiertos == []
    assert '×' not in p.text()


def test_clic_en_el_texto_abre_el_menu(monkeypatch):
    p, abiertos, cambios = _pill(monkeypatch)
    QTest.mouseClick(p, Qt.LeftButton, pos=QPoint(20, 16))
    assert abiertos == [1] and cambios == []
    assert p.currentData() == 'elaboracion'


def test_sin_filtro_la_punta_abre_el_menu(monkeypatch):
    p, abiertos, _ = _pill(monkeypatch)
    p._select(None, 0)
    QTest.mouseClick(p, Qt.LeftButton, pos=QPoint(p.width() - 10, 16))
    assert abiertos == [1]


def test_con_teclado_abre_el_menu(monkeypatch):
    p, abiertos, cambios = _pill(monkeypatch)
    p.click()
    assert abiertos == [1] and cambios == []
