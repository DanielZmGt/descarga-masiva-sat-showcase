"""Conexión SQLite en modo WAL y creación del esquema."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from descargasat import config

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS fiel (
    rfc TEXT PRIMARY KEY,
    razon_social TEXT,
    cer_path TEXT NOT NULL,
    key_path TEXT NOT NULL,
    guarda_password INTEGER NOT NULL DEFAULT 0,
    certificado_vigencia TEXT,
    creado_en TEXT DEFAULT (datetime('now')),
    actualizado_en TEXT
);

CREATE TABLE IF NOT EXISTS trabajo (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rfc TEXT NOT NULL REFERENCES fiel(rfc),
    fecha_inicio TEXT NOT NULL,
    fecha_fin TEXT NOT NULL,
    estado_solicitado TEXT NOT NULL DEFAULT 'Todos',
    estado TEXT NOT NULL DEFAULT 'en_proceso',
    creado_en TEXT DEFAULT (datetime('now')),
    terminado_en TEXT
);

CREATE TABLE IF NOT EXISTS solicitud (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trabajo_id INTEGER NOT NULL REFERENCES trabajo(id),
    servicio TEXT NOT NULL,
    direccion TEXT NOT NULL,
    tipo_info TEXT NOT NULL,
    fecha_inicio TEXT NOT NULL,
    fecha_fin TEXT NOT NULL,
    folio_sat TEXT,
    estado_sat INTEGER,
    cod_estatus TEXT,
    mensaje TEXT,
    num_cfdis_reportado INTEGER,
    creado_en TEXT DEFAULT (datetime('now')),
    verificado_en TEXT
);

CREATE TABLE IF NOT EXISTS paquete (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    solicitud_id INTEGER NOT NULL REFERENCES solicitud(id),
    id_paquete_sat TEXT NOT NULL,
    ruta_archivo TEXT NOT NULL,
    num_cfdis INTEGER,
    descargado_en TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS comprobante (
    uuid TEXT NOT NULL,
    rfc_cuenta TEXT NOT NULL,
    direccion TEXT NOT NULL,
    servicio TEXT NOT NULL,
    rfc_emisor TEXT,
    nombre_emisor TEXT,
    rfc_receptor TEXT,
    nombre_receptor TEXT,
    fecha_emision TEXT,
    fecha_certificacion TEXT,
    monto TEXT,
    efecto TEXT,
    estatus TEXT,
    fecha_cancelacion TEXT,
    en_metadata INTEGER NOT NULL DEFAULT 0,
    xml_presente INTEGER NOT NULL DEFAULT 0,
    xml_no_disponible INTEGER NOT NULL DEFAULT 0,
    paquete_xml_id INTEGER REFERENCES paquete(id),
    nombre_en_zip TEXT,
    ruta_extraido TEXT,
    PRIMARY KEY (uuid, rfc_cuenta, direccion)
);
CREATE INDEX IF NOT EXISTS ix_comprobante_periodo
    ON comprobante (rfc_cuenta, servicio, direccion, fecha_emision);

CREATE TABLE IF NOT EXISTS verificacion (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rfc TEXT NOT NULL,
    fecha_inicio TEXT NOT NULL,
    fecha_fin TEXT NOT NULL,
    ejecutado_en TEXT DEFAULT (datetime('now')),
    total_esperado INTEGER,
    total_descargado INTEGER,
    total_faltante INTEGER,
    integridad_ok INTEGER,
    ruta_reporte TEXT
);
"""


def conectar(ruta: str | Path, solo_lectura: bool = False) -> sqlite3.Connection:
    ruta = str(ruta)
    if solo_lectura:
        con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=10)
    else:
        con = sqlite3.connect(ruta, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute(f"PRAGMA busy_timeout={config.BUSY_TIMEOUT_MS}")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def crear_esquema(con: sqlite3.Connection) -> None:
    con.executescript(_ESQUEMA)
    con.commit()
