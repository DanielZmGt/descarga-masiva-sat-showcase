"""Generación del reporte de completitud en Excel."""
from __future__ import annotations

from pathlib import Path

import openpyxl

from descargasat.dominio import Servicio, Direccion, Periodo
from descargasat.engine.conciliador import conciliar


def generar_reporte(repo, rfc: str, periodo: Periodo, ruta_xlsx) -> Path:
    wb = openpyxl.Workbook()
    resumen = wb.active
    resumen.title = "Resumen"
    resumen.append(["Servicio", "Dirección", "Esperado", "Descargado",
                    "Faltante", "No disponible", "Completo"])

    hoja_falt = wb.create_sheet("Faltantes")
    hoja_falt.append(["Servicio", "Dirección", "UUID"])

    tot_esp = tot_obt = tot_falt = 0
    for servicio in (Servicio.CFDI, Servicio.RETENCION):
        for direccion in (Direccion.EMITIDAS, Direccion.RECIBIDAS):
            esp = repo.esperados(rfc, servicio, direccion, periodo)
            obt = repo.obtenidos(rfc, servicio, direccion, periodo)
            nod = repo.cancelados_sin_xml(rfc, servicio, direccion, periodo)
            c = conciliar(esp, obt, nod)
            tot_esp += c.esperados; tot_obt += c.obtenidos; tot_falt += len(c.faltantes)
            resumen.append([servicio.value, direccion.value, c.esperados,
                            c.obtenidos, len(c.faltantes), len(c.no_disponibles),
                            "Sí" if c.completo else "NO"])
            for uuid in c.faltantes:
                hoja_falt.append([servicio.value, direccion.value, uuid])

    ruta = Path(ruta_xlsx)
    wb.save(ruta)
    # Bitácora de auditoría: reporte fechado (evidencia para la devolución)
    repo.registrar_verificacion(rfc, periodo, tot_esp, tot_obt, tot_falt,
                                integridad_ok=(tot_falt == 0), ruta_reporte=str(ruta))
    return ruta
