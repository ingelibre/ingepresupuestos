# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Puente con un IngeTrazo abierto, sin IA de por medio (solo stdlib).

Habla el mismo protocolo que su MCP (`core/ai_discovery.py` y
`plugins/ai_bridge.py` de IngeTrazo): registro en disco, JSON por líneas en
127.0.0.1, `list_documents` y después la herramienta con `instance_id` y
`document_id`. Los nombres de aquí no importan nada de Qt: se puede llamar
desde un hilo cualquiera.
"""
from __future__ import annotations

import errno
import json
import os
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core.mcp_registro import _casa

PROTOCOLO = 2
ESPERA_DESCUBRIR = 1.5
#: Tope para *conectarse*. En Linux un puerto cerrado de 127.0.0.1 rechaza al
#: instante, pero Windows reintenta el SYN y tarda ~2 s en dar WinError 10061:
#: con 10 registros viejos eran 20 s. Un puente vivo acepta en el kernel (la
#: cola de `listen`) aunque su hilo de UI esté ocupado, así que en localhost
#: 0,3 s sobra; lo que no conecte en ese tiempo se trata como cerrado.
ESPERA_CONEXION = 0.3
#: IngeTrazo corta una llamada a los `INGETRAZO_AI_TIMEOUT` segundos (180 por
#: defecto, `plugins/ai_bridge.py`) y contesta «timed out on the UI thread».
#: Se espera un poco más que él para oír esa respuesta y no un corte mudo.
ESPERA_INGETRAZO = 180.0
MARGEN = 15.0
MAX_RESPUESTA = 256 * 1024 * 1024


def espera_operacion() -> float:
    try:
        t = float(os.environ.get("INGETRAZO_AI_TIMEOUT", ESPERA_INGETRAZO))
    except ValueError:
        t = ESPERA_INGETRAZO
    return (t if t > 0 else ESPERA_INGETRAZO) + MARGEN


SIN_INGETRAZO = ("No hay ningún IngeTrazo abierto con el puente encendido. "
                 "En IngeTrazo: pestaña IA ▸ Puente de IA (MCP) ▸ Iniciar.")


OCUPADO = ("IngeTrazo está abierto pero no contestó a tiempo: puede estar "
           "ocupado (abriendo o guardando un archivo, con un diálogo abierto). "
           "Reintenta en unos segundos.")

ANTIGUO = ("Este IngeTrazo no tiene el enlace con IngePresupuestos: "
           "hace falta una versión posterior a la 0.6.3.2.")


class ErrorIngeTrazo(Exception):
    pass


class SinIngeTrazo(ErrorIngeTrazo):
    pass


class IngeTrazoAntiguo(ErrorIngeTrazo):
    """El puente contesta, pero sin `get_takeoff` o sin `global_ids`."""

    def __init__(self):
        super().__init__(ANTIGUO)


class IngeTrazoOcupado(ErrorIngeTrazo):
    """Un puente registrado aceptó la conexión pero no contestó."""

    def __init__(self, texto=OCUPADO):
        super().__init__(texto)


#: Lo que responde IngeTrazo, en lo que entiende el usuario. Las que dicen
#: «call list_documents» se arreglan solas volviendo a descubrir.
_REDESCUBRIR = ("stale document_id", "Stale instance_id",
                "Document replacement in progress")


class DocumentoCambiado(ErrorIngeTrazo):
    def __init__(self):
        super().__init__("El documento de IngeTrazo cambió (se abrió otro "
                         "archivo o se está abriendo); vuelve a intentarlo.")


def _traducir(error: str) -> ErrorIngeTrazo:
    if any(x in error for x in _REDESCUBRIR):
        return DocumentoCambiado()
    if "timed out on the UI thread" in error:
        return IngeTrazoOcupado(
            "IngeTrazo no terminó a tiempo (el modelo es grande o está "
            "ocupado). Reintenta; si se repite, sube INGETRAZO_AI_TIMEOUT "
            "en el entorno de los dos programas.")
    if "still running the previous call" in error:
        return IngeTrazoOcupado("IngeTrazo está atendiendo otra petición; "
                                "reintenta en unos segundos.")
    if "AI bridge stopped" in error:
        return SinIngeTrazo(SIN_INGETRAZO)
    return ErrorIngeTrazo("IngeTrazo: " + error)


class VariosDocumentos(ErrorIngeTrazo):
    def __init__(self, documentos):
        self.documentos = documentos
        super().__init__(
            "IngeTrazo tiene varios documentos abiertos; elige document_id: "
            + json.dumps([{k: d.get(k) for k in ("document_id", "name")}
                          for d in documentos], ensure_ascii=False))


def carpetas_registro() -> list[Path]:
    forzada = os.environ.get("INGETRAZO_AI_REGISTRY")
    if forzada:
        return [Path(forzada).expanduser()]
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA",
                                   Path.home() / "AppData" / "Local"))
        return [base / "IngeTrazo" / "ai-bridges"]
    if sys.platform == "darwin":
        return [Path.home() / "Library" / "Application Support" / "IngeTrazo"
                / "ai-bridges"]
    casa = _casa()
    out = [casa / ".local" / "state" / "ingetrazo" / "ai-bridges"]
    # IngeTrazo en snap: su $HOME es ~/snap/ingetrazo/<revisión>.
    out.append(casa / "snap" / "ingetrazo" / "current" / ".local" / "state"
               / "ingetrazo" / "ai-bridges")
    return out


def _registros() -> list[dict]:
    out, vistos = [], set()
    for dir_ in carpetas_registro():
        try:
            archivos = sorted(dir_.glob("*.json"))
        except OSError:
            continue
        for a in archivos:
            try:
                r = json.loads(a.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if (isinstance(r, dict) and r.get("protocol") == PROTOCOLO
                    and isinstance(r.get("instance_id"), str)
                    and a.name == r["instance_id"] + ".json"
                    and r.get("host") == "127.0.0.1"
                    and type(r.get("port")) is int and 0 < r["port"] < 65536
                    and r["instance_id"] not in vistos):
                vistos.add(r["instance_id"])
                out.append(r)
    return out


#: Lo que da Windows (WSAE*) cuando del otro lado no hay nadie o se cortó:
#: 10053 abortada, 10054 reiniciada, 10057 no conectado, 10058 cerrado,
#: 10061 rechazada. Python convierte algunos en ConnectionError y otros los
#: deja como OSError a secas (10057), así que se miran también por número.
_WIN_CORTE = {10053, 10054, 10057, 10058, 10061}
_ERRNO_CORTE = {errno.ECONNREFUSED, errno.ECONNRESET, errno.ECONNABORTED,
                errno.ENOTCONN, errno.EPIPE}
_WIN_ESPERA = 10060


def _codigo_win(e: OSError):
    return getattr(e, "winerror", None)


def _es_espera(e: OSError) -> bool:
    return (isinstance(e, TimeoutError)
            or _codigo_win(e) == _WIN_ESPERA or e.errno == errno.ETIMEDOUT)


def _es_corte(e: OSError) -> bool:
    return (isinstance(e, ConnectionError) or _codigo_win(e) in _WIN_CORTE
            or e.errno in _ERRNO_CORTE or e.errno in _WIN_CORTE)


def _pedir(reg: dict, herramienta: str, args: dict,
           document_id: str | None, espera: float) -> dict:
    req = {"id": 1, "tool": herramienta, "args": args,
           "instance_id": reg["instance_id"]}
    if reg.get("token"):
        req["token"] = reg["token"]
    if document_id is not None:
        req["document_id"] = document_id
    try:
        con = socket.create_connection((reg["host"], reg["port"]),
                                       timeout=ESPERA_CONEXION)
    except OSError:
        # Nadie escucha en ese puerto: registro de un IngeTrazo que ya se
        # cerró (o se colgó sin borrarlo). En Windows llega como 10061, como
        # TimeoutError (reintenta el SYN más allá de ESPERA_CONEXION) o
        # como 10057; todo es «no está», nunca «ocupado».
        raise SinIngeTrazo(SIN_INGETRAZO) from None
    try:
        with con:
            con.settimeout(espera)
            con.sendall((json.dumps(req) + "\n").encode())
            with con.makefile("rb") as fh:
                linea = fh.readline(MAX_RESPUESTA)
    except OSError as e:
        # Ya conectados: si no contesta a tiempo está ocupado; si corta la
        # conexión (10053/10054/10057, reset, broken pipe) se cerró.
        if _es_espera(e):
            raise IngeTrazoOcupado() from None
        if _es_corte(e):
            raise SinIngeTrazo(SIN_INGETRAZO) from None
        raise ErrorIngeTrazo(f"IngeTrazo no responde ({e})") from None
    if not linea.endswith(b"\n"):
        raise ErrorIngeTrazo("IngeTrazo cerró la conexión sin responder")
    try:
        resp = json.loads(linea)
    except ValueError:
        raise ErrorIngeTrazo("respuesta ilegible de IngeTrazo") from None
    if not isinstance(resp, dict) or resp.get("id") != 1:
        raise ErrorIngeTrazo("respuesta no válida de IngeTrazo")
    if resp.get("ok") is not True:
        error = str(resp.get("error") or "error")
        if (f"unknown tool {herramienta!r}" in error
                or "unexpected keyword argument 'global_ids'" in error):
            raise IngeTrazoAntiguo()
        raise _traducir(error)
    if not isinstance(resp.get("result"), dict):
        raise ErrorIngeTrazo("respuesta no válida de IngeTrazo")
    return resp["result"]


def documentos(ocupados: list | None = None) -> list[dict]:
    """Documentos abiertos en los IngeTrazo con el puente encendido. Los
    registros que aceptan la conexión pero no contestan van a `ocupados`;
    los que la rechazan son de un IngeTrazo ya cerrado y se ignoran."""
    regs = _registros()

    def sondear(reg):
        try:
            return _pedir(reg, "list_documents", {}, None,
                          ESPERA_DESCUBRIR).get("documents")
        except ErrorIngeTrazo as e:
            return e

    # Se sondean a la vez: los registros viejos se acumulan (la laptop tenía
    # 10) y uno a uno sumaban sus esperas.
    if len(regs) > 1:
        with ThreadPoolExecutor(max_workers=min(len(regs), 16)) as ex:
            respuestas = list(ex.map(sondear, regs))
    else:
        respuestas = [sondear(r) for r in regs]
    out = []
    for reg, docs in zip(regs, respuestas):
        if isinstance(docs, IngeTrazoOcupado):
            if ocupados is not None:
                ocupados.append(reg)
            continue
        if isinstance(docs, ErrorIngeTrazo):
            continue
        for d in docs if isinstance(docs, list) else []:
            if (isinstance(d, dict)
                    and d.get("instance_id") == reg["instance_id"]
                    and str(d.get("document_id", "")).startswith(
                        reg["instance_id"] + ":")):
                out.append(dict(d, _registro=reg))
    return out


def _elegir(document_id: str | None) -> dict:
    ocupados: list = []
    docs = documentos(ocupados)
    if document_id:
        for d in docs:
            if d["document_id"] == document_id:
                return d
        if ocupados:
            raise IngeTrazoOcupado()
        raise ErrorIngeTrazo("ese documento de IngeTrazo ya no está abierto")
    if not docs:
        if ocupados:
            raise IngeTrazoOcupado()
        raise SinIngeTrazo(SIN_INGETRAZO)
    if len(docs) > 1:
        raise VariosDocumentos([{k: v for k, v in d.items()
                                 if k != "_registro"} for d in docs])
    return docs[0]


def _llamar(herramienta: str, args: dict, document_id: str | None) -> dict:
    d = _elegir(document_id)
    try:
        return _pedir(d["_registro"], herramienta, args, d["document_id"],
                      espera_operacion())
    except DocumentoCambiado:
        # Cambió entre list_documents y la llamada (el usuario abrió otro
        # archivo): se vuelve a descubrir UNA vez, sin elegir por él si
        # ahora hay varios ni si había pedido uno concreto.
        if document_id:
            raise
    d = _elegir(None)
    return _pedir(d["_registro"], herramienta, args, d["document_id"],
                  espera_operacion())


def traer_takeoff(document_id: str | None = None) -> dict:
    """El metrado del modelo abierto, como dict «inge-takeoff» v1."""
    r = _llamar("get_takeoff", {}, document_id)
    if "schema" not in r and isinstance(r.get("takeoff"), dict):
        r = r["takeoff"]
    if r.get("schema") != "inge-takeoff" or r.get("version") != 1:
        raise ErrorIngeTrazo(
            "esta versión de IngeTrazo no envía un metrado que se entienda "
            f"(esquema {r.get('schema')!r}, versión {r.get('version')!r})")
    if not isinstance(r.get("elements"), list):
        raise ErrorIngeTrazo("el metrado de IngeTrazo llegó sin elementos")
    return r


def seleccionar_en_ingetrazo(global_ids, document_id: str | None = None) -> dict:
    """Selecciona en IngeTrazo los elementos con esos GlobalId."""
    ids = [str(g) for g in global_ids]
    if not ids:
        raise ErrorIngeTrazo("no hay elementos que mostrar")
    return _llamar("select", {"global_ids": ids}, document_id)
