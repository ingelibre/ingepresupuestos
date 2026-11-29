# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Puente con IngeTrazo contra un servidor que habla su protocolo."""
import json
import os
import socket
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from core import ingetrazo_puente as ip  # noqa: E402

TAKE = {"schema": "inge-takeoff", "version": 1, "source": {"app": "IngeTrazo"},
        "elements": [{"global_id": "A" * 22, "ifc_class": "IfcWall"}]}


class Falso:
    """Como plugins/ai_bridge.py: una línea JSON por petición, exige
    instance_id y document_id salvo en list_documents."""

    def __init__(self, carpeta, inst, takeoff=TAKE):
        self.inst, self.takeoff, self.pedidos = inst, takeoff, []
        self.s = socket.socket()
        self.s.bind(("127.0.0.1", 0))
        self.s.listen(1)
        carpeta.mkdir(exist_ok=True)
        (carpeta / f"{inst}.json").write_text(json.dumps({
            "protocol": 2, "instance_id": inst, "pid": 1, "host": "127.0.0.1",
            "port": self.s.getsockname()[1]}))
        threading.Thread(target=self._servir, daemon=True).start()

    def _servir(self):
        while True:
            try:
                con, _ = self.s.accept()
            except OSError:
                return
            with con, con.makefile("rb") as fh:
                req = json.loads(fh.readline())
                self.pedidos.append(req)
                doc = f"{self.inst}:d1"
                if req["tool"] == "list_documents":
                    res = {"documents": [{"document_id": doc, "name": "Casa.igz",
                                          "instance_id": self.inst}]}
                else:
                    assert req["instance_id"] == self.inst
                    assert req["document_id"] == doc
                    res = (self.takeoff if req["tool"] == "get_takeoff" else
                           {"selected": len(req["args"]["global_ids"])})
                con.sendall((json.dumps({"id": req["id"], "ok": True,
                                         "result": res}) + "\n").encode())


@pytest.fixture
def reg(tmp_path, monkeypatch):
    monkeypatch.setenv("INGETRAZO_AI_REGISTRY", str(tmp_path))
    return tmp_path


def test_trae_y_selecciona(reg):
    f = Falso(reg, "uno")
    assert ip.traer_takeoff() == TAKE
    assert ip.seleccionar_en_ingetrazo(["A", "B"]) == {"selected": 2}
    assert f.pedidos[-1]["args"] == {"global_ids": ["A", "B"]}


def test_sin_ingetrazo_o_muerto(reg):
    with pytest.raises(ip.SinIngeTrazo):
        ip.traer_takeoff()
    f = Falso(reg, "muerto")
    f.s.shutdown(socket.SHUT_RDWR)      # despierta al accept() y deja de escuchar
    f.s.close()
    with pytest.raises(ip.SinIngeTrazo):
        ip.traer_takeoff()


def test_varios_documentos_piden_elegir(reg):
    Falso(reg, "uno")
    Falso(reg, "dos")
    with pytest.raises(ip.VariosDocumentos) as e:
        ip.traer_takeoff()
    assert len(e.value.documentos) == 2
    assert ip.traer_takeoff("dos:d1") == TAKE
    with pytest.raises(ip.ErrorIngeTrazo, match="ya no"):
        ip.traer_takeoff("tres:d1")


@pytest.mark.parametrize("malo", [{"schema": "otro", "version": 1},
                                  {"schema": "inge-takeoff", "version": 2},
                                  {"schema": "inge-takeoff", "version": 1}])
def test_esquema_desconocido_se_rechaza(reg, malo):
    Falso(reg, "uno", malo)
    with pytest.raises(ip.ErrorIngeTrazo):
        ip.traer_takeoff()


def test_el_boton_espera_en_un_hilo_y_abre_el_dialogo(reg, monkeypatch):
    import types
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from views import ingetrazo_traer as it
    Falso(reg, "uno")
    visto = {}
    import views
    doble = types.ModuleType('views.bim_dialog')
    doble.abrir_takeoff = lambda parent, pid, t: visto.update(
        pid=pid, t=t, hilo=threading.current_thread())
    monkeypatch.setitem(sys.modules, 'views.bim_dialog', doble)
    monkeypatch.setattr(views, 'bim_dialog', doble, raising=False)
    it.traer_de_ingetrazo(None, 7)
    assert visto == {"pid": 7, "t": TAKE, "hilo": threading.main_thread()}


@pytest.mark.parametrize("error", [
    "ValueError: unknown tool 'get_takeoff'",
    "TypeError: BridgeTools._tool_select() got an unexpected keyword "
    "argument 'global_ids'"])
def test_un_ingetrazo_sin_el_enlace_lo_dice_claro(reg, monkeypatch, error):
    """Lo que responde la 0.6.3.2, tal cual."""
    class Con:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def settimeout(self, t): pass
        def sendall(self, b): pass
        def makefile(self, m):
            import io
            return io.BytesIO((json.dumps(
                {"id": 1, "ok": False, "error": error}) + "\n").encode())
    monkeypatch.setattr(ip.socket, "create_connection", lambda *a, **k: Con())
    h = "get_takeoff" if "tool" in error.split("'")[0] else "select"
    with pytest.raises(ip.IngeTrazoAntiguo, match="0.6.3.2"):
        ip._pedir({"instance_id": "i", "host": "127.0.0.1", "port": 1}, h, {},
                  "i:d1", 1)


# ── Lo que se vio contra el IngeTrazo 0.6.4.2 real (29-11) ──────────────────

class Guion(Falso):
    """Responde a get_takeoff con los errores de `guion`, en orden, y luego
    con el takeoff; list_documents siempre."""

    def __init__(self, carpeta, inst, guion):
        self.guion = list(guion)
        super().__init__(carpeta, inst)

    def _servir(self):
        while True:
            try:
                con, _ = self.s.accept()
            except OSError:
                return
            with con, con.makefile("rb") as fh:
                req = json.loads(fh.readline())
                self.pedidos.append(req)
                if req["tool"] == "list_documents":
                    r = {"id": 1, "ok": True, "result": {"documents": [
                        {"document_id": f"{self.inst}:d1", "name": "Plaza.igz",
                         "instance_id": self.inst}]}}
                elif self.guion:
                    r = {"id": 1, "ok": False, "error": self.guion.pop(0)}
                else:
                    r = {"id": 1, "ok": True, "result": self.takeoff}
                con.sendall((json.dumps(r) + "\n").encode())


def _registro_viejo(carpeta, inst):
    """Un JSON que dejó un IngeTrazo cerrado de golpe: nadie en ese puerto."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    puerto = s.getsockname()[1]
    s.close()
    (carpeta / f"{inst}.json").write_text(json.dumps({
        "protocol": 2, "instance_id": inst, "pid": 99, "host": "127.0.0.1",
        "port": puerto}))


def test_los_registros_viejos_no_estorban(reg):
    for n in range(9):                  # la laptop tenía 10, uno solo vivo
        _registro_viejo(reg, f"viejo{n}")
    Falso(reg, "vivo")
    import time
    t = time.monotonic()
    assert ip.traer_takeoff() == TAKE
    assert time.monotonic() - t < 2


def test_esperamos_mas_que_ingetrazo(monkeypatch):
    monkeypatch.delenv("INGETRAZO_AI_TIMEOUT", raising=False)
    assert ip.espera_operacion() > 180         # su DEFAULT_CALL_TIMEOUT
    monkeypatch.setenv("INGETRAZO_AI_TIMEOUT", "600")
    assert ip.espera_operacion() > 600
    monkeypatch.setenv("INGETRAZO_AI_TIMEOUT", "basura")
    assert ip.espera_operacion() > 180


def test_un_ingetrazo_ocupado_no_se_confunde_con_cerrado(reg, monkeypatch):
    monkeypatch.setattr(ip, "ESPERA_DESCUBRIR", 0.3)
    s = socket.socket()                 # acepta y nunca contesta
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    (reg / "mudo.json").write_text(json.dumps({
        "protocol": 2, "instance_id": "mudo", "pid": 1, "host": "127.0.0.1",
        "port": s.getsockname()[1]}))
    with pytest.raises(ip.IngeTrazoOcupado, match="ocupado"):
        ip.traer_takeoff()
    s.close()


def test_si_cambia_el_documento_se_vuelve_a_descubrir(reg):
    f = Guion(reg, "uno", ["ValueError: Missing or stale document_id; call "
                           "list_documents."])
    assert ip.traer_takeoff() == TAKE
    assert [p["tool"] for p in f.pedidos] == [
        "list_documents", "get_takeoff", "list_documents", "get_takeoff"]
    # Con un documento elegido por el usuario no se elige otro por él.
    Guion(reg, "dos", ["RuntimeError: Document replacement in progress; call "
                       "list_documents again."])
    with pytest.raises(ip.DocumentoCambiado, match="cambió"):
        ip.traer_takeoff("dos:d1")


@pytest.mark.parametrize("error, texto", [
    ("timed out on the UI thread", "INGETRAZO_AI_TIMEOUT"),
    ("IngeTrazo is still running the previous call", "otra petición")])
def test_los_errores_de_espera_salen_en_castellano(reg, error, texto):
    Guion(reg, "uno", [error])
    with pytest.raises(ip.IngeTrazoOcupado, match=texto):
        ip.traer_takeoff()
