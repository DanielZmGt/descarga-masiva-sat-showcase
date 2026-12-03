"""Excepciones del SAT e interpretación de la respuesta de verificación."""
from __future__ import annotations

from descargasat.dominio import ResultadoEstado

EST_ACEPTADA = 1
EST_EN_PROCESO = 2
EST_TERMINADA = 3
EST_ERROR = 4
EST_RECHAZADA = 5
EST_VENCIDA = 6
# No es un estado del SAT: lo escribimos nosotros para marcar un folio retomado que
# ya no servía, y que no se vuelva a elegir como pendiente.
EST_DESCARTADA = -1


class ErrorSAT(Exception):
    pass


class SolicitudesAgotadas(ErrorSAT):  # 5002
    pass


class TopeMaximo(ErrorSAT):  # 5003
    pass


class SinInformacion(ErrorSAT):  # 5004
    pass


class SolicitudRechazada(ErrorSAT):  # EstadoSolicitud 4/5/6
    pass


class ErrorTransitorioSAT(ErrorSAT):
    """Fallo del lado del SAT (p. ej. CodEstatus=404 'Error no controlado').

    No es un rechazo de negocio sino un tropiezo del servicio, casi siempre
    pasajero: el orquestador lo reintenta. Es hermana de SolicitudesAgotadas y
    TopeMaximo, no ancestro, para que esos códigos sigan propagando al instante.
    """


def _int(v, defecto=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return defecto


def interpretar(resp: dict) -> ResultadoEstado:
    paquetes = resp.get("IdsPaquetes") or ()
    return ResultadoEstado(
        estado=_int(resp.get("EstadoSolicitud")),
        cod=str(resp.get("CodigoEstadoSolicitud") or resp.get("CodEstatus") or ""),
        num_cfdis=_int(resp.get("NumeroCFDIs")),
        paquetes=tuple(paquetes),
        mensaje=resp.get("Mensaje"),
    )
