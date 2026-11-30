# SPDX-License-Identifier: GPL-3.0-or-later
"""Rótulos de exportación ligados al tema de informes en español de España."""
from core import temas


def es_espana(pid):
    tema = temas.activo(pid)
    return tema is not None and tema.ref == "informes-es/informes-es"


def rotulo(pid, original, espana):
    """Sólo cambia textos de presentación, nunca datos de un proyecto."""
    return espana if es_espana(pid) else original


def idioma_word(pid):
    return "es-ES" if es_espana(pid) else "es-PE"
