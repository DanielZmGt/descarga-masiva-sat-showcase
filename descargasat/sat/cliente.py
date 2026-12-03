"""Envoltura delgada del cliente de descarga masiva de satcfdi."""
from __future__ import annotations

import base64

from satcfdi.pacs.sat import SAT

from descargasat.dominio import (Servicio, Direccion, TipoInfo, Estado,
                                 Periodo, ResultadoEstado)
from descargasat.sat import errores


def _tipo_solicitud(tipo_info: TipoInfo) -> str:
    return "CFDI" if tipo_info is TipoInfo.XML else "Metadata"


class ClienteSAT:
    def __init__(self, signer):
        self.sat = SAT(signer=signer)

    def _metodo_solicitud(self, servicio: Servicio, direccion: Direccion):
        # Nombres REALES verificados en la satcfdi instalada (emitted con doble 't').
        nombres = {
            (Servicio.CFDI, Direccion.EMITIDAS): "recover_comprobante_emitted_request",
            (Servicio.CFDI, Direccion.RECIBIDAS): "recover_comprobante_received_request",
            (Servicio.RETENCION, Direccion.EMITIDAS): "recover_retencion_emitted_request",
            (Servicio.RETENCION, Direccion.RECIBIDAS): "recover_retencion_received_request",
        }
        return getattr(self.sat, nombres[(servicio, direccion)])

    def solicitar(self, servicio: Servicio, direccion: Direccion, periodo: Periodo,
                  tipo_info: TipoInfo, estado: Estado, rfc: str) -> str:
        kw = dict(
            fecha_inicial=periodo.inicio,
            fecha_final=periodo.fin,
            tipo_solicitud=_tipo_solicitud(tipo_info),
            estado_comprobante=estado.value,
        )
        if direccion is Direccion.EMITIDAS:
            kw["rfc_emisor"] = rfc
        else:
            kw["rfc_receptor"] = rfc
        resp = self._metodo_solicitud(servicio, direccion)(**kw)
        cod = str(resp.get("CodEstatus", ""))
        if cod in ("5000", ""):
            return resp["IdSolicitud"]
        msg = resp.get("Mensaje")
        if cod == "5002":   # se agotaron las solicitudes de por vida para este periodo
            raise errores.SolicitudesAgotadas(f"5002: {msg}")
        if cod == "5003":   # tope máximo
            raise errores.TopeMaximo(f"5003: {msg}")
        # Cualquier otro código es un fallo no clasificado del SAT: reintentable.
        raise errores.ErrorTransitorioSAT(f"Solicitud rechazada (CodEstatus={cod}): {msg}")

    def verificar(self, servicio: Servicio, id_solicitud: str) -> ResultadoEstado:
        fn = (self.sat.recover_comprobante_status if servicio is Servicio.CFDI
              else self.sat.recover_retencion_status)
        return errores.interpretar(fn(id_solicitud))

    def descargar(self, servicio: Servicio, id_paquete: str) -> bytes:
        fn = (self.sat.recover_comprobante_download if servicio is Servicio.CFDI
              else self.sat.recover_retencion_download)
        _resp, contenido = fn(id_paquete)
        if not contenido:          # paquete vacío (p. ej. 0 registros) -> sin contenido
            return b""
        if isinstance(contenido, bytes):
            return contenido
        return base64.b64decode(contenido)
