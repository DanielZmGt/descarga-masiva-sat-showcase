from datetime import datetime
import pytest

from descargasat.storage import db
from descargasat.storage.repositorio import Repositorio
from descargasat.dominio import Servicio, Direccion, TipoInfo, Periodo


@pytest.fixture
def repo(tmp_path):
    con = db.conectar(tmp_path / "d.sqlite")
    db.crear_esquema(con)
    return Repositorio(con)


def periodo_enero():
    return Periodo(datetime(2024, 1, 1), datetime(2024, 1, 31, 23, 59, 59))


def fila(uuid, fecha="2024-01-10T10:00:00", estatus="Vigente"):
    return {"uuid": uuid, "rfc_emisor": "AAA010101AAA", "nombre_emisor": "X",
            "rfc_receptor": "BBB020202BBB", "nombre_receptor": "Y",
            "fecha_emision": fecha, "fecha_certificacion": fecha,
            "monto": "100.00", "efecto": "I", "estatus": estatus,
            "fecha_cancelacion": ""}


def test_insertar_metadata_y_esperados(repo):
    repo.guardar_fiel("RFC", "Razon", "c.cer", "k.key", 0, None)
    n = repo.insertar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS,
                               [fila("U1"), fila("U2")])
    assert n == 2
    esp = repo.esperados("RFC", Servicio.CFDI, Direccion.EMITIDAS, periodo_enero())
    assert esp == {"U1", "U2"}
    assert repo.contar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS, periodo_enero()) == 2


def test_marcar_xml_presente_y_conciliacion(repo):
    repo.guardar_fiel("RFC", "Razon", "c.cer", "k.key", 0, None)
    repo.insertar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS,
                           [fila("U1"), fila("U2"), fila("U3", estatus="Cancelado")])
    tid = repo.crear_trabajo("RFC", periodo_enero(), "Todos")
    sid = repo.crear_solicitud(tid, Servicio.CFDI, Direccion.EMITIDAS, TipoInfo.XML, periodo_enero())
    pid = repo.crear_paquete(sid, "PKG1", "ruta.zip", 1)
    repo.marcar_xml_presente("RFC", Direccion.EMITIDAS, ["U1"], pid)

    obt = repo.obtenidos("RFC", Servicio.CFDI, Direccion.EMITIDAS, periodo_enero())
    assert obt == {"U1"}


def test_insercion_idempotente_por_lotes(repo):
    repo.guardar_fiel("RFC", "Razon", "c.cer", "k.key", 0, None)
    filas = [fila(f"U{i}") for i in range(12000)]
    repo.insertar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS, filas)
    repo.insertar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS, filas)  # repetido
    assert repo.contar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS, periodo_enero()) == 12000


def test_formato_real_sat_fecha_con_espacio_y_estatus_numerico(repo):
    # Formato REAL del SAT: FechaEmision con espacio y en el día inicial; Estatus "1"/"0".
    repo.guardar_fiel("RFC", "R", "c.cer", "k.key", 0, None)
    repo.insertar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS, [
        fila("UX", fecha="2024-01-01 00:30:00", estatus="1"),   # frontera inferior
        fila("UY", fecha="2024-01-31 23:00:00", estatus="0"),   # frontera superior
    ])
    # Ambos deben contarse pese al separador espacio en las fronteras del periodo
    assert repo.contar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS, periodo_enero()) == 2
    # Estatus 1/0 normalizado a Vigente/Cancelado
    estatus = {r[0]: r[1] for r in repo.con.execute(
        "SELECT uuid, estatus FROM comprobante WHERE rfc_cuenta='RFC'")}
    assert estatus["UX"] == "Vigente" and estatus["UY"] == "Cancelado"


def test_cancelado_se_marca_no_disponible_para_xml(repo):
    # El SAT no entrega XML de cancelados: deben quedar como "no disponible",
    # no como faltantes en la conciliación.
    repo.guardar_fiel("RFC", "R", "c.cer", "k.key", 0, None)
    repo.insertar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS, [
        fila("UV", estatus="1"),   # vigente
        fila("UC", estatus="0"),   # cancelado
    ])
    no_disp = repo.cancelados_sin_xml("RFC", Servicio.CFDI, Direccion.EMITIDAS, periodo_enero())
    assert no_disp == {"UC"}


def _sembrar(repo):
    repo.guardar_fiel("RFC", "R", "c", "k", 0, None)
    # U1 vigente con XML (Íntegro); U2 vigente sin XML (Falta XML); U3 cancelado
    repo.insertar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS, [
        fila("U1", estatus="1"), fila("U2", estatus="1"), fila("U3", estatus="0")])
    tid = repo.crear_trabajo("RFC", periodo_enero(), "Todos")
    sid = repo.crear_solicitud(tid, Servicio.CFDI, Direccion.EMITIDAS, TipoInfo.XML, periodo_enero())
    pid = repo.crear_paquete(sid, "P", "p.zip", 1)
    repo.marcar_xml_presente("RFC", Direccion.EMITIDAS, ["U1"], pid)
    return repo


def test_conteos(repo):
    _sembrar(repo)
    c = repo.conteos("RFC")
    assert c["inventariado"] == 3 and c["con_xml"] == 1 and c["paquetes"] == 1


def test_consultar_integridad_y_filtros(repo):
    _sembrar(repo)
    filas, total = repo.consultar_comprobantes("RFC")
    assert total == 3
    integ = {f["uuid"]: f["integridad"] for f in filas}
    assert integ["U1"] == "Íntegro" and integ["U2"] == "Falta XML" and integ["U3"] == "Cancelado"
    # filtro por integridad
    falta, n = repo.consultar_comprobantes("RFC", integridad="Falta XML")
    assert n == 1 and falta[0]["uuid"] == "U2"
    # búsqueda por UUID
    bus, nb = repo.consultar_comprobantes("RFC", busqueda="U3")
    assert nb == 1 and bus[0]["uuid"] == "U3"


def test_iter_comprobantes_devuelve_todo(repo):
    _sembrar(repo)
    filas = list(repo.iter_comprobantes("RFC"))
    assert len(filas) == 3
    assert "integridad" in filas[0].keys()
