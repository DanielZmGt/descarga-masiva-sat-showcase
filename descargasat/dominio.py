"""Tipos del dominio: enums, periodo, especificación de trabajo y resultados."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum


class Servicio(str, Enum):
    CFDI = "cfdi"
    RETENCION = "retencion"


class Direccion(str, Enum):
    EMITIDAS = "emitidas"
    RECIBIDAS = "recibidas"


class TipoInfo(str, Enum):
    METADATA = "metadata"
    XML = "xml"


class Estado(str, Enum):
    VIGENTE = "Vigente"
    CANCELADO = "Cancelado"
    TODOS = "Todos"


def _fin_de_anio(anio: int) -> datetime:
    return datetime(anio, 12, 31, 23, 59, 59)


def _ultimo_dia_mes(anio: int, mes: int) -> int:
    if mes == 12:
        siguiente = datetime(anio + 1, 1, 1)
    else:
        siguiente = datetime(anio, mes + 1, 1)
    return (siguiente - timedelta(days=1)).day


@dataclass(frozen=True)
class Periodo:
    inicio: datetime
    fin: datetime

    def __post_init__(self) -> None:
        if self.fin <= self.inicio:
            raise ValueError(f"Periodo inválido: fin ({self.fin}) <= inicio ({self.inicio})")

    @property
    def dias(self) -> int:
        return (self.fin - self.inicio).days

    def subdividir(self) -> list["Periodo"]:
        ini, fin = self.inicio, self.fin
        # Por año
        if fin.year > ini.year:
            cortes: list[Periodo] = []
            actual = ini
            anio = ini.year
            while anio < fin.year:
                corte = _fin_de_anio(anio)
                cortes.append(Periodo(actual, corte))
                actual = datetime(anio + 1, 1, 1)
                anio += 1
            cortes.append(Periodo(actual, fin))
            return cortes
        # Mismo año, por mes
        if fin.month > ini.month:
            cortes = []
            actual = ini
            mes = ini.month
            while mes < fin.month:
                ud = _ultimo_dia_mes(ini.year, mes)
                corte = datetime(ini.year, mes, ud, 23, 59, 59)
                cortes.append(Periodo(actual, corte))
                actual = datetime(ini.year, mes + 1, 1)
                mes += 1
            cortes.append(Periodo(actual, fin))
            return cortes
        # Mismo mes, por día
        if fin.day > ini.day:
            cortes = []
            actual = ini
            dia = ini.day
            while dia < fin.day:
                corte = datetime(ini.year, ini.month, dia, 23, 59, 59)
                cortes.append(Periodo(actual, corte))
                actual = datetime(ini.year, ini.month, dia + 1)
                dia += 1
            cortes.append(Periodo(actual, fin))
            return cortes
        # Mismo día, por hora
        if fin.hour > ini.hour:
            cortes = []
            actual = ini
            hora = ini.hour
            while hora < fin.hour:
                corte = datetime(ini.year, ini.month, ini.day, hora, 59, 59)
                cortes.append(Periodo(actual, corte))
                actual = datetime(ini.year, ini.month, ini.day, hora + 1, 0, 0)
                hora += 1
            cortes.append(Periodo(actual, fin))
            return cortes
        # Indivisible
        return [self]


@dataclass(frozen=True)
class EspecTrabajo:
    rfc: str
    periodo: Periodo
    servicios: tuple[Servicio, ...] = (Servicio.CFDI, Servicio.RETENCION)
    direcciones: tuple[Direccion, ...] = (Direccion.EMITIDAS, Direccion.RECIBIDAS)
    estado: Estado = Estado.TODOS
    granularidad: str | None = None


@dataclass(frozen=True)
class ResultadoEstado:
    estado: int            # EstadoSolicitud 1..6
    cod: str               # CodigoEstadoSolicitud, p.ej. "5000"
    num_cfdis: int
    paquetes: tuple[str, ...]
    mensaje: str | None = None


@dataclass(frozen=True)
class EventoProgreso:
    fase: str
    mensaje: str
    actual: int = 0
    total: int = 0
    detalle: str = ""   # texto largo opcional (p. ej. traceback completo de un error)


@dataclass(frozen=True)
class Conciliacion:
    esperados: int
    obtenidos: int
    faltantes: tuple[str, ...]
    no_disponibles: tuple[str, ...]

    @property
    def completo(self) -> bool:
        return len(self.faltantes) == 0


def _avanza(dt: datetime, gran: str) -> datetime:
    if gran == "anio":
        return datetime(dt.year + 1, 1, 1)
    if gran == "mes":
        return datetime(dt.year + (1 if dt.month == 12 else 0),
                        1 if dt.month == 12 else dt.month + 1, 1)
    base = datetime(dt.year, dt.month, dt.day)
    if gran == "semana":
        return base + timedelta(days=7)
    if gran == "dia":
        return base + timedelta(days=1)
    raise ValueError(f"granularidad inválida: {gran}")


def enumerar_lotes(periodo: "Periodo", granularidad: str | None) -> list["Periodo"]:
    if granularidad is None:
        return [periodo]
    lotes: list[Periodo] = []
    cur = periodo.inicio
    while cur < periodo.fin:
        sig = _avanza(cur, granularidad)
        fin_lote = min(sig - timedelta(seconds=1), periodo.fin)
        if fin_lote <= cur:
            fin_lote = periodo.fin
        lotes.append(Periodo(cur, fin_lote))
        cur = sig
    return lotes
