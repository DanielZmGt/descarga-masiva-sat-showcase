from descargasat.engine.conciliador import conciliar


def test_completo():
    c = conciliar({"A", "B"}, {"A", "B"})
    assert c.completo and c.faltantes == ()


def test_faltantes():
    c = conciliar({"A", "B", "C"}, {"A"})
    assert set(c.faltantes) == {"B", "C"} and not c.completo


def test_cancelado_sin_xml_no_es_faltante():
    c = conciliar({"A", "B"}, {"A"}, no_disponibles={"B"})
    assert c.completo
    assert c.no_disponibles == ("B",)
