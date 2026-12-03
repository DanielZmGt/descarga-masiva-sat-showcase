"""Pruebas del motor PHP y del motor doble.

El subproceso de php.exe se sustituye por una función, así que estas pruebas no
necesitan PHP instalado ni tocan el SAT.
"""
from datetime import datetime

import pytest

from descargasat.dominio import (Servicio, Direccion, TipoInfo, Estado, Periodo,
                                 ResultadoEstado)
from descargasat.sat import errores
from descargasat.sat.cliente_php import ClientePHP, ErrorMotor
from descargasat.sat.motor import MotorDoble


def periodo():
    return Periodo(datetime(2024, 1, 1), datetime(2024, 12, 31, 23, 59, 59))


def cli(respuesta):
    """ClientePHP con el subproceso simulado; devuelve (cliente, peticiones)."""
    peticiones = []

    def falso(pet):
        peticiones.append(pet)
        return respuesta(pet) if callable(respuesta) else respuesta

    c = ClientePHP("c.cer", "k.key", "secreta", php_exe="php.exe", ejecutar=falso)
    return c, peticiones


# ---------- adaptador ----------
def test_solicitar_devuelve_folio_y_manda_los_parametros():
    c, pets = cli({"ok": True, "cod": "5000", "folio": "FOLIO-PHP"})
    folio = c.solicitar(Servicio.CFDI, Direccion.EMITIDAS, periodo(),
                        TipoInfo.METADATA, Estado.TODOS, "RFC")
    assert folio == "FOLIO-PHP"
    p = pets[-1]
    assert p["accion"] == "solicitar"
    assert p["servicio"] == "cfdi" and p["direccion"] == "emitidas"
    assert p["tipo_info"] == "metadata" and p["estado"] == "Todos"
    assert p["inicio"].startswith("2024-01-01")


def test_la_contrasena_va_en_la_peticion_no_en_argumentos():
    """Debe viajar por STDIN: si acabara en argv la vería cualquiera en el administrador de tareas."""
    c, pets = cli({"ok": True, "cod": "5000", "folio": "F"})
    c.solicitar(Servicio.CFDI, Direccion.EMITIDAS, periodo(),
                TipoInfo.METADATA, Estado.TODOS, "RFC")
    assert pets[-1]["password"] == "secreta"


def test_solicitar_5002_es_de_negocio():
    c, _ = cli({"ok": True, "cod": "5002", "mensaje": "agotadas"})
    with pytest.raises(errores.SolicitudesAgotadas):
        c.solicitar(Servicio.CFDI, Direccion.EMITIDAS, periodo(),
                    TipoInfo.METADATA, Estado.TODOS, "RFC")


def test_solicitar_codigo_no_mapeado_es_transitorio():
    """Mismo criterio que el motor de satcfdi: 404 se reintenta, no aborta."""
    c, _ = cli({"ok": True, "cod": "404", "mensaje": "Error no controlado."})
    with pytest.raises(errores.ErrorTransitorioSAT):
        c.solicitar(Servicio.CFDI, Direccion.EMITIDAS, periodo(),
                    TipoInfo.METADATA, Estado.TODOS, "RFC")


def test_verificar_traduce_a_resultado_estado():
    c, _ = cli({"ok": True, "cod": "5000", "cod_solicitud": "5000", "estado": 3,
                "num_cfdis": 42, "paquetes": ["P1", "P2"], "mensaje": "Terminada"})
    r = c.verificar(Servicio.CFDI, "F")
    assert isinstance(r, ResultadoEstado)
    assert r.estado == 3 and r.num_cfdis == 42 and r.paquetes == ("P1", "P2")


def test_descargar_lee_y_borra_el_temporal(tmp_path):
    tmp = tmp_path / "paq.zip"
    tmp.write_bytes(b"ZIPDATA")
    c, _ = cli({"ok": True, "cod": "5000", "ruta": str(tmp), "bytes": 7})
    assert c.descargar(Servicio.CFDI, "P1") == b"ZIPDATA"
    assert not tmp.exists(), "el temporal del motor PHP debió borrarse"


def test_descargar_paquete_vacio():
    c, _ = cli({"ok": True, "cod": "5000", "ruta": "", "bytes": 0})
    assert c.descargar(Servicio.CFDI, "P1") == b""


def test_fallo_del_motor_es_error_motor():
    c, _ = cli({"ok": False, "tipo": "ErrorMotor", "error": "vendor/autoload.php no existe"})
    with pytest.raises(ErrorMotor):
        c.verificar(Servicio.CFDI, "F")


def test_fiel_invalida_no_es_error_motor():
    """Una FIEL mala es permanente: no debe provocar failover ni reintentos."""
    c, _ = cli({"ok": False, "tipo": "ErrorFiel", "error": "contraseña errónea"})
    with pytest.raises(errores.ErrorSAT) as exc:
        c.verificar(Servicio.CFDI, "F")
    assert not isinstance(exc.value, ErrorMotor)


# ---------- motor doble ----------
class Espia:
    def __init__(self, nombre, falla=None):
        self.nombre = nombre
        self.falla = falla
        self.llamadas = []

    def _quizas_fallar(self, op):
        self.llamadas.append(op)
        if self.falla is not None:
            raise self.falla

    def solicitar(self, *a, **k):
        self._quizas_fallar("solicitar")
        return f"FOLIO-{self.nombre}"

    def verificar(self, servicio, folio):
        self._quizas_fallar("verificar")
        return ResultadoEstado(estado=3, cod="5000", num_cfdis=1, paquetes=())

    def descargar(self, servicio, pid):
        self._quizas_fallar("descargar")
        return b"ZIP-" + self.nombre.encode()


def test_verificar_cae_al_respaldo():
    m = MotorDoble(Espia("A", falla=ErrorMotor("php murió")), Espia("B"))
    assert m.verificar(Servicio.CFDI, "F").estado == 3
    assert m.respaldo.llamadas == ["verificar"]


def test_descargar_cae_al_respaldo():
    m = MotorDoble(Espia("A", falla=TimeoutError("timeout")), Espia("B"))
    assert m.descargar(Servicio.CFDI, "P") == b"ZIP-B"


def test_solicitar_cae_al_respaldo_solo_si_no_llego_al_sat():
    """ErrorMotor = la petición nunca salió; ahí sí es seguro repetir."""
    m = MotorDoble(Espia("A", falla=ErrorMotor("no se encontró php")), Espia("B"))
    assert m.solicitar(Servicio.CFDI, Direccion.EMITIDAS, periodo(),
                       TipoInfo.METADATA, Estado.TODOS, "RFC") == "FOLIO-B"


def test_solicitar_NO_cae_al_respaldo_si_el_sat_ya_respondio():
    """El SAT contestó: repetir con el otro motor podría dejar dos solicitudes pedidas."""
    respaldo = Espia("B")
    m = MotorDoble(Espia("A", falla=errores.ErrorTransitorioSAT("CodEstatus=404")), respaldo)
    with pytest.raises(errores.ErrorTransitorioSAT):
        m.solicitar(Servicio.CFDI, Direccion.EMITIDAS, periodo(),
                    TipoInfo.METADATA, Estado.TODOS, "RFC")
    assert respaldo.llamadas == [], "no debió tocar el respaldo: se gastaría cuota"


def test_errores_de_negocio_nunca_hacen_failover():
    """5002/5003 darían la misma respuesta en el otro motor, gastando cuota de más."""
    for falla in (errores.SolicitudesAgotadas("5002"), errores.TopeMaximo("5003"),
                  errores.SolicitudRechazada("rechazada")):
        respaldo = Espia("B")
        m = MotorDoble(Espia("A", falla=falla), respaldo)
        with pytest.raises(type(falla)):
            m.verificar(Servicio.CFDI, "F")
        assert respaldo.llamadas == [], f"{type(falla).__name__} no debe caer al respaldo"


def test_sin_respaldo_propaga():
    m = MotorDoble(Espia("A", falla=ErrorMotor("x")), None)
    with pytest.raises(ErrorMotor):
        m.verificar(Servicio.CFDI, "F")


def test_avisa_del_cambio_de_motor():
    eventos = []
    m = MotorDoble(Espia("A", falla=ErrorMotor("php murió")), Espia("B"),
                   emitir=lambda e: eventos.append(e))
    m.verificar(Servicio.CFDI, "F")
    assert any("satcfdi" in e.mensaje and "phpcfdi" in e.mensaje for e in eventos)
