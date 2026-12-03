"""Motor doble: un cliente primario y otro de respaldo.

Cumple la misma interfaz que ClienteSAT/ClientePHP, así que el orquestador no
sabe que hay dos motores detrás.

REGLA CENTRAL — no todas las operaciones pueden caer al respaldo por igual:

* `verificar` y `descargar` son idempotentes y no consumen cuota: ante cualquier
  fallo técnico se reintentan con el otro motor sin riesgo.
* `solicitar` SÍ consume una solicitud de la cuota "de por vida". Solo se cae al
  respaldo cuando el motor ni siquiera pudo hablar con el SAT (ErrorMotor), o
  sea cuando es seguro que no se creó ninguna solicitud. Si el SAT ya respondió
  —aunque sea con un error— reintentar con el otro motor podría dejar dos
  solicitudes pedidas para lo mismo.

Los errores de negocio del SAT (5002 SolicitudesAgotadas, 5003 TopeMaximo,
rechazos) nunca disparan failover: el otro motor recibiría exactamente la misma
respuesta y solo se habría gastado más cuota.
"""
from __future__ import annotations

import logging

from descargasat.dominio import EventoProgreso
from descargasat.sat import errores
from descargasat.sat.cliente_php import ErrorMotor

log = logging.getLogger("descargasat.motor")

# Fallos técnicos que justifican intentar con el otro motor en operaciones
# idempotentes. NO incluye los errores de negocio del SAT.
_TECNICOS: tuple[type[BaseException], ...] = (ErrorMotor, ConnectionError,
                                              TimeoutError, OSError,
                                              errores.ErrorTransitorioSAT)
try:
    import requests as _requests
    _TECNICOS += (_requests.exceptions.RequestException,)
except Exception:  # pragma: no cover - requests siempre está por satcfdi
    pass


class MotorDoble:
    def __init__(self, primario, respaldo, nombre_primario="satcfdi",
                 nombre_respaldo="phpcfdi", emitir=lambda e: None):
        self.primario = primario
        self.respaldo = respaldo
        self.nombre_primario = nombre_primario
        self.nombre_respaldo = nombre_respaldo
        self.emitir = emitir

    def _avisar(self, operacion, exc):
        log.warning("motor %s falló en %s (%s); se intenta con %s",
                    self.nombre_primario, operacion, exc, self.nombre_respaldo)
        self.emitir(EventoProgreso(fase="reintento", mensaje=(
            f"el motor {self.nombre_primario} falló en {operacion} "
            f"({type(exc).__name__}); se intenta con {self.nombre_respaldo}")))

    def _con_respaldo(self, operacion, llamar):
        """Para operaciones idempotentes: cualquier fallo técnico cae al respaldo."""
        try:
            return llamar(self.primario)
        except _TECNICOS as exc:
            if self.respaldo is None:
                raise
            self._avisar(operacion, exc)
            return llamar(self.respaldo)

    # ---- interfaz de cliente ----
    def solicitar(self, servicio, direccion, periodo, tipo_info, estado, rfc):
        try:
            return self.primario.solicitar(servicio, direccion, periodo, tipo_info,
                                           estado, rfc)
        except ErrorMotor as exc:
            # El motor no llegó al SAT: no hay solicitud creada, es seguro repetir.
            if self.respaldo is None:
                raise
            self._avisar("solicitar", exc)
            return self.respaldo.solicitar(servicio, direccion, periodo, tipo_info,
                                           estado, rfc)

    def verificar(self, servicio, folio):
        return self._con_respaldo("verificar", lambda c: c.verificar(servicio, folio))

    def descargar(self, servicio, id_paquete):
        return self._con_respaldo("descargar", lambda c: c.descargar(servicio, id_paquete))
