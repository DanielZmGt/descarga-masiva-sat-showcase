"""Particionado recursivo de un periodo según un conteo y un límite."""
from __future__ import annotations

from typing import Callable

from descargasat.dominio import Periodo


def particionar(periodo: Periodo, contar: Callable[[Periodo], int],
                limite: int) -> list[tuple[Periodo, int]]:
    n = contar(periodo)
    if n <= limite:
        return [(periodo, n)]
    subs = periodo.subdividir()
    if subs == [periodo]:  # indivisible
        return [(periodo, n)]
    resultado: list[tuple[Periodo, int]] = []
    for sub in subs:
        resultado.extend(particionar(sub, contar, limite))
    return resultado
