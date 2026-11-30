# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari
# This file is part of IngePresupuestos — https://ingepresupuestos.com
# Software libre bajo la GNU GPL v3 o posterior. Ver el archivo LICENSE.
"""Factor de salario real (FSR) de México (issue #76). Cálculo puro, sin BD.

Metodología del Reglamento de la LOPSRM, arts. 190 y 191, tal como la mandó
un usuario de México con un ejemplo numérico que este módulo reproduce al
centavo (`tests/test_cuadrillas_fsr.py`):

    Tp  = días del año + aguinaldo + vacaciones × prima vacacional
    Tl  = días del año − descansos − festivos − otros no laborados − vacaciones
    SBC = min(Sn × Tp / días del año, tope × UMA)
    cuota diaria = cuota fija EM × UMA + excedente EM × max(SBC − 3 UMA, 0)
                   + SBC × (resto de las tasas patronales, CEAV por tramo)
    Ps  = cuota diaria × días del año / (Sn × Tp)
    FSR = (1 + Ps) × Tp / Tl            Sr = Sn × FSR

Es una estimación anualizada con prestaciones mínimas, no una liquidación
SUA. Los parámetros de fábrica son los de 2026 y la prima de riesgo es una
ilustrativa: cada empresa pone la de su registro patronal.

Segundo método, «incidencias» (Sergio, Argentina, 30-11-2026): una lista
de cargas sociales en % sobre el salario por tiempo efectivamente trabajado,
que se SUMAN: FSR = 1 + Σ %/100 (la planilla UOCRA del CCT 76/75 da 235,64 %,
FSR 2,3564). Sirve para cualquier país que lo calcule así; la de fábrica es
la de Sergio (`INCIDENCIAS_UOCRA`) y cada empresa pone las suyas.

Supuestos que salen de la hoja del usuario y no del reglamento (ver el
informe de la #76): la cuota anual es la diaria por los días del año; la
tasa CEAV se elige por SBC/UMA con límites superiores inclusivos, salvo SBC
igual al salario mínimo (3.150 %); un SBC menor que el mínimo no se calcula.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

from utils.i18n import N_, tr

# CEAV patronal 2026 (DOF 16/12/2020, transitorio segundo): (hasta veces
# la UMA, tasa). El último tramo llega al tope de cotización.
CEAV_2026 = ((1.5, 0.03676), (2.0, 0.04851), (2.5, 0.05556), (3.0, 0.06026),
             (3.5, 0.06361), (4.0, 0.06613), (25.0, 0.07513))

# Ramos del IMSS e INFONAVIT que van sobre el SBC: (clave, nombre).
RAMOS_SBC = (
    ('prestaciones_dinero', N_("Prestaciones en dinero")),
    ('gastos_medicos', N_("Gastos médicos pensionados")),
    ('invalidez_vida', N_("Invalidez y vida")),
    ('guarderias', N_("Guarderías")),
    ('riesgo_trabajo', N_("Riesgo de trabajo")),
    ('retiro', N_("Retiro")),
    ('infonavit', N_("INFONAVIT")),
)


# Cargas sociales sobre la mano de obra de la construcción en Argentina
# (CCT UOCRA 76/75), tal como las mandó Sergio el 30-11-2026: (concepto, %).
# El 100 % del salario por tiempo efectivamente trabajado es la base y no va
# en la lista.
INCIDENCIAS_UOCRA = (
    (N_("Asistencia perfecta"), 18.00),
    (N_("Salarios pagados por tiempo no trabajado"), 16.14),
    (N_("Asignación por vestimenta"), 3.63),
    (N_("Sueldo anual complementario (SAC)"), 11.41),
    (N_("Fondo de cese laboral e indemnización por fallecimiento"), 16.82),
    (N_("Contribuciones patronales y seguro de vida colectivo obligatorio"), 40.17),
    (N_("A.R.T. Aseguradora de Riesgos del Trabajo"), 9.47),
    (N_("Viáticos"), 20.00),
)

METODO_MX = 'mx'
METODO_INCIDENCIAS = 'incidencias'


@dataclass
class ParametrosFSR:
    """Lo que entra en el FSR y es igual para todas las categorías de un
    proyecto. Tasas en fracción (0.02 = 2 %)."""
    dias_anio: float = 365
    aguinaldo: float = 15            # LFT art. 87
    vacaciones: float = 12           # LFT art. 76, primer año
    prima_vacacional: float = 0.25   # LFT art. 80
    descansos: float = 52
    festivos: float = 7              # sin traslape con descansos
    otros_no_laborados: float = 5    # pagados y no trabajados
    uma: float = 117.31              # INEGI, desde febrero de 2026
    salario_minimo: float = 315.04   # zona general 2026
    tope_sbc_uma: float = 25
    cuota_fija_em: float = 0.204     # sobre la UMA
    excedente_em: float = 0.011      # sobre SBC − 3 UMA
    excedente_em_desde_uma: float = 3
    prestaciones_dinero: float = 0.007
    gastos_medicos: float = 0.0105
    invalidez_vida: float = 0.0175
    guarderias: float = 0.01
    riesgo_trabajo: float = 0.0758875   # ilustrativa: poner la propia
    retiro: float = 0.02
    infonavit: float = 0.05
    ceav_un_sm: float = 0.0315          # SBC igual a un salario mínimo
    ceav: list = field(default_factory=lambda: [list(t) for t in CEAV_2026])
    metodo: str = METODO_MX
    # [[concepto, %]] del método «incidencias»; % en puntos (18.0 = 18 %).
    incidencias: list = field(default_factory=lambda: [
        [n, v] for n, v in INCIDENCIAS_UOCRA])

    def a_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def de_dict(cls, datos: dict | None) -> 'ParametrosFSR':
        """Lo que falta o no es número queda con el valor de fábrica."""
        p = cls()
        for f in fields(cls):
            v = (datos or {}).get(f.name)
            if f.name == 'metodo':
                if v in (METODO_MX, METODO_INCIDENCIAS):
                    p.metodo = v
                continue
            if f.name == 'incidencias':
                try:
                    p.incidencias = [[str(n), float(x)] for n, x in v]
                except (TypeError, ValueError):
                    pass
                continue
            if f.name == 'ceav':
                try:
                    tramos = [[float(a), float(b)] for a, b in v]
                except (TypeError, ValueError):
                    continue
                if tramos:
                    p.ceav = sorted(tramos)
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                setattr(p, f.name, float(v))
        return p


def dias_pagados(p: ParametrosFSR) -> float:
    """Tp: días calendario más aguinaldo y prima vacacional en días."""
    return p.dias_anio + p.aguinaldo + p.vacaciones * p.prima_vacacional


def dias_laborados(p: ParametrosFSR) -> float:
    """Tl: días efectivos de trabajo."""
    return (p.dias_anio - p.descansos - p.festivos - p.otros_no_laborados
            - p.vacaciones)


def tasa_ceav(sbc: float, p: ParametrosFSR) -> float:
    """Tasa patronal de cesantía y vejez para ese SBC. ValueError si no hay
    tramo que la cubra: no se calcula con una tasa inventada."""
    if abs(sbc - p.salario_minimo) < 1e-7:
        return p.ceav_un_sm
    veces = round(sbc / p.uma, 10)
    for hasta, tasa in p.ceav:
        if veces <= hasta:
            if not 0 < tasa <= 1:
                break
            return tasa
    raise ValueError(tr("No hay una tasa de cesantía y vejez (CEAV) para un SBC "
                        "de {v} veces la UMA.").format(v=f"{veces:.4f}"))


def total_incidencias(p: ParametrosFSR) -> float:
    """Σ de las cargas sociales en % (sin el 100 % de la base)."""
    return sum(x for _n, x in p.incidencias)


def validar(p: ParametrosFSR):
    if p.metodo == METODO_INCIDENCIAS:
        if any(x < 0 for _n, x in p.incidencias):
            raise ValueError(tr("Los porcentajes de las cargas sociales no pueden "
                                "ser negativos."))
        return
    if p.dias_anio <= 0:
        raise ValueError(tr("Los días del año deben ser mayores que cero."))
    if min(p.aguinaldo, p.vacaciones, p.prima_vacacional, p.descansos,
           p.festivos, p.otros_no_laborados) < 0:
        raise ValueError(tr("Los días y la prima vacacional no pueden ser negativos."))
    if dias_laborados(p) <= 0:
        raise ValueError(tr("Los días laborados (Tl) deben ser mayores que cero: "
                            "revise vacaciones y días no laborados."))
    if p.uma <= 0 or p.salario_minimo <= 0:
        raise ValueError(tr("La UMA y el salario mínimo deben ser mayores que cero."))


def calcular(salario_nominal: float, p: ParametrosFSR | None = None) -> dict:
    """El FSR de un salario nominal diario, con su desglose.

    Devuelve {tp, tl, sbc, cuotas: [(nombre, importe diario)], cuota_diaria,
    cuota_anual, ps, tasa_ceav, fsr, salario_real}. Sin redondear: el redondeo
    es de quien presenta. ValueError con el motivo si no se puede calcular."""
    p = p or ParametrosFSR()
    validar(p)
    sn = float(salario_nominal or 0)
    if sn <= 0:
        raise ValueError(tr("El salario nominal debe ser mayor que cero."))
    if p.metodo == METODO_INCIDENCIAS:
        return calcular_incidencias(sn, p)
    tp, tl = dias_pagados(p), dias_laborados(p)
    sbc = min(sn * tp / p.dias_anio, p.tope_sbc_uma * p.uma)
    if sbc < p.salario_minimo:
        raise ValueError(tr("El SBC ({sbc}) es menor que el salario mínimo ({sm}).").format(
            sbc=f"{sbc:.2f}", sm=f"{p.salario_minimo:.2f}"))
    ceav = tasa_ceav(sbc, p)
    cuotas = [
        (N_("Enfermedades y maternidad, cuota fija"), p.uma * p.cuota_fija_em),
        (N_("Enfermedades y maternidad, excedente"),
         max(sbc - p.excedente_em_desde_uma * p.uma, 0) * p.excedente_em),
    ]
    for clave, nombre in RAMOS_SBC:
        cuotas.append((nombre, sbc * getattr(p, clave)))
        if clave == 'retiro':
            cuotas.append((N_("Cesantía y vejez"), sbc * ceav))
    diaria = sum(v for _n, v in cuotas)
    anual = diaria * p.dias_anio
    ps = anual / (sn * tp)
    fsr = (1 + ps) * tp / tl
    return {'tp': tp, 'tl': tl, 'sbc': sbc, 'cuotas': cuotas,
            'cuota_diaria': diaria, 'cuota_anual': anual, 'ps': ps,
            'tasa_ceav': ceav, 'fsr': fsr, 'salario_real': sn * fsr}


def calcular_incidencias(sn: float, p: ParametrosFSR) -> dict:
    """Método «incidencias»: FSR = 1 + Σ %/100. Devuelve {metodo, cargas:
    [(concepto, %, importe)], total_pct (con la base de 100), fsr,
    salario_real}."""
    cargas = [(n, x, sn * x / 100) for n, x in p.incidencias]
    total = 100 + total_incidencias(p)
    fsr = total / 100
    return {'metodo': METODO_INCIDENCIAS, 'cargas': cargas, 'total_pct': total,
            'fsr': fsr, 'salario_real': sn * fsr}


def salario_real(salario_nominal: float, p: ParametrosFSR | None = None,
                 fsr_manual: float | None = None) -> tuple[float, float]:
    """(FSR, salario real). Con `fsr_manual` manda ese valor (modalidad
    manual: el usuario lo trae calculado de otra parte)."""
    sn = float(salario_nominal or 0)
    if fsr_manual is not None:
        if fsr_manual <= 0:
            raise ValueError(tr("El FSR manual debe ser mayor que cero."))
        if sn < 0:
            raise ValueError(tr("El salario nominal no puede ser negativo."))
        return float(fsr_manual), sn * float(fsr_manual)
    r = calcular(sn, p)
    return r['fsr'], r['salario_real']


def costo_cuadrilla(miembros) -> float:
    """Costo de la cuadrilla por jornada: Σ cantidad × salario real.
    `miembros` = [(cantidad, salario real)]. Sin redondear."""
    total = 0.0
    for cant, sr in miembros:
        if (cant or 0) < 0 or (sr or 0) < 0:
            raise ValueError(tr("Las cantidades y los salarios de la cuadrilla no "
                                "pueden ser negativos."))
        total += (cant or 0) * (sr or 0)
    return total
