"""Parseo de metadata, indexado de ZIP y rutas de almacenamiento."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

from descargasat.dominio import Servicio, Direccion

# Mapa de encabezados del SAT -> claves internas
_COLUMNAS = {
    "uuid": "uuid",
    "rfcemisor": "rfc_emisor",
    "nombreemisor": "nombre_emisor",
    "rfcreceptor": "rfc_receptor",
    "nombrereceptor": "nombre_receptor",
    "fechaemision": "fecha_emision",
    "fechacertificacionsat": "fecha_certificacion",
    "monto": "monto",
    "montototaloperacion": "monto",
    "efectocomprobante": "efecto",
    "estatus": "estatus",
    "estadocomprobante": "estatus",
    "fechacancelacion": "fecha_cancelacion",
}


def parse_metadata(texto: str) -> list[dict]:
    lineas = [l for l in texto.replace("\r\n", "\n").split("\n") if l.strip()]
    if not lineas:
        return []
    encabezados = [_COLUMNAS.get(h.strip().lower(), h.strip().lower())
                   for h in lineas[0].split("~")]
    filas: list[dict] = []
    for linea in lineas[1:]:
        valores = linea.split("~")
        fila = {encabezados[i]: valores[i].strip()
                for i in range(min(len(encabezados), len(valores)))}
        if fila.get("uuid"):
            filas.append(fila)
    return filas


def txt_de_zip(zip_bytes: bytes) -> str:
    if not zip_bytes:
        return ""
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
            nombres = [n for n in z.namelist() if n.lower().endswith(".txt")]
            if not nombres:
                return ""
            crudo = z.read(nombres[0])
    except zipfile.BadZipFile:
        return ""
    try:
        return crudo.decode("utf-8")
    except UnicodeDecodeError:
        return crudo.decode("latin-1")


def uuids_en_zip(zip_bytes: bytes) -> list[str]:
    if not zip_bytes:
        return []
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
            nombres = [n for n in z.namelist() if n.lower().endswith(".xml")]
    except zipfile.BadZipFile:
        return []
    return [Path(n).stem.upper() for n in nombres]


def ruta_paquetes(raiz: Path, rfc: str, anio: int, mes: int,
                  servicio: Servicio, direccion: Direccion) -> Path:
    return (Path(raiz) / rfc / f"{anio:04d}" / f"{mes:02d}" /
            servicio.value / direccion.value / "_paquetes")


def guardar_zip(ruta_dir: Path, id_paquete: str, zip_bytes: bytes) -> Path:
    ruta_dir = Path(ruta_dir)
    ruta_dir.mkdir(parents=True, exist_ok=True)
    destino = ruta_dir / f"{id_paquete}.zip"
    destino.write_bytes(zip_bytes)
    return destino
