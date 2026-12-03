from datetime import datetime
from descargasat.dominio import Periodo
from descargasat.engine.particionador import particionar


def anio(y):
    return Periodo(datetime(y, 1, 1), datetime(y, 12, 31, 23, 59, 59))


def test_sin_division_si_cabe():
    res = particionar(anio(2024), contar=lambda p: 10, limite=100)
    assert res == [(anio(2024), 10)]


def test_divide_hasta_caber():
    def contar(p):
        return 50 if p.inicio.year == p.fin.year else 5000
    p = Periodo(datetime(2022, 1, 1), datetime(2024, 12, 31, 23, 59, 59))
    res = particionar(p, contar, limite=100)
    assert len(res) == 3
    assert all(n <= 100 for _, n in res)


def test_indivisible_se_acepta_aunque_exceda():
    chico = Periodo(datetime(2024, 5, 1, 10, 0, 0), datetime(2024, 5, 1, 10, 0, 1))
    res = particionar(chico, contar=lambda p: 999, limite=100)
    assert res == [(chico, 999)]
