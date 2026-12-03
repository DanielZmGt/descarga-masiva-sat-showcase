import io
import zipfile
from pathlib import Path

from descargasat.storage import archivos
from descargasat.dominio import Servicio, Direccion

META = (
    "Uuid~RfcEmisor~NombreEmisor~RfcReceptor~NombreReceptor~RfcPac~"
    "FechaEmision~FechaCertificacionSat~Monto~EfectoComprobante~Estatus~FechaCancelacion\n"
    "11111111-1111-1111-1111-111111111111~AAA010101AAA~EMISOR SA~BBB020202BBB~RECEPTOR SA~"
    "PAC900909PAC~2024-01-15T10:00:00~2024-01-15T10:05:00~1160.00~I~Vigente~\n"
)


def test_parse_metadata():
    filas = archivos.parse_metadata(META)
    assert len(filas) == 1
    f = filas[0]
    assert f["uuid"] == "11111111-1111-1111-1111-111111111111"
    assert f["rfc_emisor"] == "AAA010101AAA"
    assert f["monto"] == "1160.00"
    assert f["efecto"] == "I"
    assert f["estatus"] == "Vigente"


def _zip_con(nombres):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in nombres:
            z.writestr(n, "<cfdi/>")
    return buf.getvalue()


def test_uuids_en_zip_normaliza_mayusculas():
    b = _zip_con(["abc00000-0000-0000-0000-000000000001.xml"])
    assert archivos.uuids_en_zip(b) == ["ABC00000-0000-0000-0000-000000000001"]


def test_txt_de_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("meta.txt", "hola~mundo")
    assert archivos.txt_de_zip(buf.getvalue()) == "hola~mundo"


def test_ruta_y_guardar(tmp_path):
    d = archivos.ruta_paquetes(tmp_path, "AAA010101AAA", 2024, 1,
                               Servicio.CFDI, Direccion.EMITIDAS)
    assert d.parts[-4:] == ("01", "cfdi", "emitidas", "_paquetes")
    ruta = archivos.guardar_zip(d, "PKG1", b"datos")
    assert ruta.exists() and ruta.read_bytes() == b"datos"


def test_zip_vacio_o_invalido_es_tolerante():
    # Paquetes vacíos (None->b"") o corruptos no deben reventar
    assert archivos.txt_de_zip(b"") == ""
    assert archivos.uuids_en_zip(b"") == []
    assert archivos.txt_de_zip(b"no soy un zip") == ""
    assert archivos.uuids_en_zip(b"no soy un zip") == []


def test_parse_metadata_retenciones():
    # Encabezado con el formato real de metadata de RETENCIONES; filas ficticias.
    # Columnas distintas a CFDI: MontoTotalOperacion (no Monto), EstadoComprobante (no Estatus).
    cab = ("Uuid~RfcEmisor~NombreEmisor~RfcReceptor~NombreReceptor~RfcPac~"
           "FechaEmision~FechaCertificacionSat~MontoTotalOperacion~MontoTotalRetenido~"
           "EstadoComprobante~FechaCancelacion")
    vigente = (cab + "\n"
        "AAAAAAAA-0000-4000-8000-000000000001~AAA010101AAA~EMISOR SA~XAXX010101000~RECEPTOR SA~"
        "PAC900909PAC~2026-02-24 11:34:57~2026-02-26 08:55:34~1234.56~0~1~\n")
    cancelado = (cab + "\n"
        "AAAAAAAA-0000-4000-8000-000000000002~BBB020202BBB~OTRO EMISOR SA~XAXX010101000~RECEPTOR SA~"
        "PAC900909PAC~2026-02-11 20:32:58~2026-02-12 01:53:55~9876.54~0~0~0001-01-01 00:00:00\n")
    fv = archivos.parse_metadata(vigente)[0]
    assert fv["uuid"] == "AAAAAAAA-0000-4000-8000-000000000001"
    assert fv["monto"] == "1234.56"     # mapeado desde MontoTotalOperacion
    assert fv["estatus"] == "1"           # mapeado desde EstadoComprobante (Vigente)
    fc = archivos.parse_metadata(cancelado)[0]
    assert fc["estatus"] == "0"           # Cancelado (al insertar se marca Cancelado)
