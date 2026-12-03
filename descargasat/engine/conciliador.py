"""Conciliación de UUID esperados contra obtenidos."""
from __future__ import annotations

from descargasat.dominio import Conciliacion


def conciliar(esperados, obtenidos, no_disponibles=frozenset()) -> Conciliacion:
    esperados = set(esperados)
    obtenidos = set(obtenidos)
    no_disp = set(no_disponibles)
    faltantes = esperados - obtenidos - no_disp
    no_disp_efectivos = (esperados & no_disp) - obtenidos
    return Conciliacion(
        esperados=len(esperados),
        obtenidos=len(obtenidos & esperados),
        faltantes=tuple(sorted(faltantes)),
        no_disponibles=tuple(sorted(no_disp_efectivos)),
    )
