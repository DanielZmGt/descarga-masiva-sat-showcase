"""Acceso a datos (DAO) sobre la conexión SQLite."""
from __future__ import annotations

import sqlite3

from descargasat import config
from descargasat.dominio import Servicio, Direccion, TipoInfo, Periodo


def _iso(dt) -> str:
    return dt.isoformat(sep="T")


def _norm_fecha(v):
    # El SAT entrega FechaEmision con separador espacio ("2026-03-26 07:56:17");
    # se normaliza a ISO con "T" para que las comparaciones BETWEEN sean correctas.
    if v and len(v) > 10 and v[10] == " ":
        return v[:10] + "T" + v[11:]
    return v or None


def _norm_estatus(v):
    # En la metadata del SAT, Estatus viene como "1" (Vigente) / "0" (Cancelado).
    return {"1": "Vigente", "0": "Cancelado"}.get((v or "").strip(), v)


class Repositorio:
    def __init__(self, con: sqlite3.Connection):
        self.con = con

    # --- FIEL ---
    def guardar_fiel(self, rfc, razon_social, cer_path, key_path,
                     guarda_password, certificado_vigencia) -> None:
        self.con.execute(
            """INSERT INTO fiel (rfc, razon_social, cer_path, key_path,
                   guarda_password, certificado_vigencia, actualizado_en)
               VALUES (?,?,?,?,?,?, datetime('now'))
               ON CONFLICT(rfc) DO UPDATE SET
                   razon_social=excluded.razon_social, cer_path=excluded.cer_path,
                   key_path=excluded.key_path, guarda_password=excluded.guarda_password,
                   certificado_vigencia=excluded.certificado_vigencia,
                   actualizado_en=datetime('now')""",
            (rfc, razon_social, cer_path, key_path, int(guarda_password),
             certificado_vigencia))
        self.con.commit()

    def listar_fiel(self) -> list[sqlite3.Row]:
        return self.con.execute("SELECT * FROM fiel ORDER BY rfc").fetchall()

    def obtener_fiel(self, rfc) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM fiel WHERE rfc=?", (rfc,)).fetchone()

    # --- TRABAJO / SOLICITUD / PAQUETE ---
    def crear_trabajo(self, rfc, periodo: Periodo, estado_solicitado) -> int:
        cur = self.con.execute(
            """INSERT INTO trabajo (rfc, fecha_inicio, fecha_fin, estado_solicitado)
               VALUES (?,?,?,?)""",
            (rfc, _iso(periodo.inicio), _iso(periodo.fin), estado_solicitado))
        self.con.commit()
        return cur.lastrowid

    def cerrar_trabajo(self, trabajo_id, estado) -> None:
        self.con.execute(
            "UPDATE trabajo SET estado=?, terminado_en=datetime('now') WHERE id=?",
            (estado, trabajo_id))
        self.con.commit()

    def crear_solicitud(self, trabajo_id, servicio: Servicio, direccion: Direccion,
                        tipo_info: TipoInfo, periodo: Periodo) -> int:
        cur = self.con.execute(
            """INSERT INTO solicitud (trabajo_id, servicio, direccion, tipo_info,
                   fecha_inicio, fecha_fin) VALUES (?,?,?,?,?,?)""",
            (trabajo_id, servicio.value, direccion.value, tipo_info.value,
             _iso(periodo.inicio), _iso(periodo.fin)))
        self.con.commit()
        return cur.lastrowid

    def actualizar_solicitud(self, solicitud_id, folio_sat=None, estado_sat=None,
                             cod_estatus=None, mensaje=None, num_cfdis_reportado=None) -> None:
        self.con.execute(
            """UPDATE solicitud SET folio_sat=COALESCE(?,folio_sat),
                   estado_sat=?, cod_estatus=?, mensaje=?,
                   num_cfdis_reportado=?, verificado_en=datetime('now')
               WHERE id=?""",
            (folio_sat, estado_sat, cod_estatus, mensaje, num_cfdis_reportado, solicitud_id))
        self.con.commit()

    def solicitud_pendiente(self, rfc, servicio: Servicio, direccion: Direccion,
                            tipo_info: TipoInfo, periodo: Periodo, horas_max: int,
                            estado_solicitado: str | None = None) -> sqlite3.Row | None:
        """Folio ya aceptado por el SAT que quedó sin terminar y aún vale la pena retomar.

        Pendiente = tiene folio pero nunca se le escribió estado_sat, es decir, la app
        se cerró (o falló) mientras esperaba. Se acota por antigüedad porque el SAT
        conserva los paquetes un tiempo limitado.
        """
        sql = """SELECT s.* FROM solicitud s JOIN trabajo t ON t.id = s.trabajo_id
                 WHERE t.rfc=? AND s.servicio=? AND s.direccion=? AND s.tipo_info=?
                   AND s.fecha_inicio=? AND s.fecha_fin=?
                   AND s.folio_sat IS NOT NULL AND s.estado_sat IS NULL
                   AND s.creado_en >= datetime('now', ?)"""
        params = [rfc, servicio.value, direccion.value, tipo_info.value,
                  _iso(periodo.inicio), _iso(periodo.fin), f"-{int(horas_max)} hours"]
        if estado_solicitado is not None:
            # Un folio pedido como Vigente no sirve si ahora se piden Todos.
            sql += " AND t.estado_solicitado=?"
            params.append(estado_solicitado)
        sql += " ORDER BY s.id DESC LIMIT 1"
        return self.con.execute(sql, params).fetchone()

    def solicitudes_en_vuelo(self, rfc, horas_max: int) -> list[sqlite3.Row]:
        """Solicitudes del RFC que el SAT aceptó y que siguen sin cerrar.

        El SAT pide mandar una solicitud a la vez y esperar su respuesta antes
        de generar otra; esto permite avisar cuando ya hay alguna en proceso.
        """
        return self.con.execute(
            """SELECT s.*, t.estado_solicitado FROM solicitud s
               JOIN trabajo t ON t.id = s.trabajo_id
               WHERE t.rfc=? AND s.folio_sat IS NOT NULL AND s.estado_sat IS NULL
                 AND s.creado_en >= datetime('now', ?)
               ORDER BY s.creado_en""",
            (rfc, f"-{int(horas_max)} hours")).fetchall()

    def crear_paquete(self, solicitud_id, id_paquete_sat, ruta_archivo, num_cfdis) -> int:
        cur = self.con.execute(
            """INSERT INTO paquete (solicitud_id, id_paquete_sat, ruta_archivo, num_cfdis)
               VALUES (?,?,?,?)""",
            (solicitud_id, id_paquete_sat, ruta_archivo, num_cfdis))
        self.con.commit()
        return cur.lastrowid

    # --- COMPROBANTES (inventario) ---
    def insertar_metadata(self, rfc, servicio: Servicio, direccion: Direccion,
                          filas: list[dict]) -> int:
        sql = """INSERT INTO comprobante (uuid, rfc_cuenta, direccion, servicio,
                     rfc_emisor, nombre_emisor, rfc_receptor, nombre_receptor,
                     fecha_emision, fecha_certificacion, monto, efecto, estatus,
                     fecha_cancelacion, en_metadata, xml_no_disponible)
                 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)
                 ON CONFLICT(uuid, rfc_cuenta, direccion) DO UPDATE SET
                     en_metadata=1, estatus=excluded.estatus,
                     fecha_cancelacion=excluded.fecha_cancelacion,
                     xml_no_disponible=excluded.xml_no_disponible"""
        total = 0
        for i in range(0, len(filas), config.LOTE_INSERCION):
            lote = filas[i:i + config.LOTE_INSERCION]
            self.con.executemany(sql, [
                (f["uuid"].upper(), rfc, direccion.value, servicio.value,
                 f.get("rfc_emisor"), f.get("nombre_emisor"), f.get("rfc_receptor"),
                 f.get("nombre_receptor"), _norm_fecha(f.get("fecha_emision")),
                 _norm_fecha(f.get("fecha_certificacion")), f.get("monto"), f.get("efecto"),
                 _norm_estatus(f.get("estatus")), _norm_fecha(f.get("fecha_cancelacion")),
                 1 if _norm_estatus(f.get("estatus")) == "Cancelado" else 0)
                for f in lote])
            self.con.commit()
            total += len(lote)
        return total

    def marcar_xml_presente(self, rfc, direccion: Direccion, uuids: list[str],
                            paquete_xml_id: int) -> None:
        self.con.executemany(
            """UPDATE comprobante SET xml_presente=1, paquete_xml_id=?,
                   nombre_en_zip=? WHERE uuid=? AND rfc_cuenta=? AND direccion=?""",
            [(paquete_xml_id, f"{u}.xml", u.upper(), rfc, direccion.value) for u in uuids])
        self.con.commit()

    # --- consultas para particionar/conciliar ---
    def _rango(self, rfc, servicio, direccion, periodo: Periodo):
        return (rfc, servicio.value, direccion.value,
                _iso(periodo.inicio), _iso(periodo.fin))

    def contar_metadata(self, rfc, servicio, direccion, periodo: Periodo) -> int:
        return self.con.execute(
            """SELECT COUNT(*) FROM comprobante
               WHERE rfc_cuenta=? AND servicio=? AND direccion=? AND en_metadata=1
                 AND fecha_emision BETWEEN ? AND ?""",
            self._rango(rfc, servicio, direccion, periodo)).fetchone()[0]

    def esperados(self, rfc, servicio, direccion, periodo: Periodo) -> set[str]:
        rows = self.con.execute(
            """SELECT uuid FROM comprobante
               WHERE rfc_cuenta=? AND servicio=? AND direccion=? AND en_metadata=1
                 AND fecha_emision BETWEEN ? AND ?""",
            self._rango(rfc, servicio, direccion, periodo)).fetchall()
        return {r[0] for r in rows}

    def obtenidos(self, rfc, servicio, direccion, periodo: Periodo) -> set[str]:
        rows = self.con.execute(
            """SELECT uuid FROM comprobante
               WHERE rfc_cuenta=? AND servicio=? AND direccion=? AND xml_presente=1
                 AND fecha_emision BETWEEN ? AND ?""",
            self._rango(rfc, servicio, direccion, periodo)).fetchall()
        return {r[0] for r in rows}

    def cancelados_sin_xml(self, rfc, servicio, direccion, periodo: Periodo) -> set[str]:
        rows = self.con.execute(
            """SELECT uuid FROM comprobante
               WHERE rfc_cuenta=? AND servicio=? AND direccion=? AND xml_no_disponible=1
                 AND fecha_emision BETWEEN ? AND ?""",
            self._rango(rfc, servicio, direccion, periodo)).fetchall()
        return {r[0] for r in rows}

    def registrar_verificacion(self, rfc, periodo: Periodo, esperado, descargado,
                               faltante, integridad_ok, ruta_reporte) -> int:
        cur = self.con.execute(
            """INSERT INTO verificacion (rfc, fecha_inicio, fecha_fin, total_esperado,
                   total_descargado, total_faltante, integridad_ok, ruta_reporte)
               VALUES (?,?,?,?,?,?,?,?)""",
            (rfc, _iso(periodo.inicio), _iso(periodo.fin), esperado, descargado,
             faltante, int(integridad_ok), ruta_reporte))
        self.con.commit()
        return cur.lastrowid

    # --- CONTEOS Y CONSULTAS ---
    _SQL_INTEGRIDAD = (
        "CASE WHEN xml_presente=1 THEN 'Íntegro' "
        "WHEN xml_no_disponible=1 OR estatus='Cancelado' THEN 'Cancelado' "
        "WHEN en_metadata=1 THEN 'Falta XML' ELSE 'Falta Meta' END")

    def conteos(self, rfc) -> dict:
        q = self.con.execute
        inv = q("SELECT COUNT(*) FROM comprobante WHERE rfc_cuenta=?", (rfc,)).fetchone()[0]
        cx = q("SELECT COUNT(*) FROM comprobante WHERE rfc_cuenta=? AND xml_presente=1",
               (rfc,)).fetchone()[0]
        pq = q("SELECT COUNT(DISTINCT paquete_xml_id) FROM comprobante "
               "WHERE rfc_cuenta=? AND paquete_xml_id IS NOT NULL", (rfc,)).fetchone()[0]
        return {"inventariado": inv, "con_xml": cx, "paquetes": pq}

    def _filtro_comprobantes(self, rfc, flujo, integridad, busqueda):
        where = ["rfc_cuenta=?"]
        params = [rfc]
        if flujo in ("emitidas", "recibidas"):
            where.append("direccion=?"); params.append(flujo)
        if integridad:
            where.append(f"{self._SQL_INTEGRIDAD}=?"); params.append(integridad)
        if busqueda:
            where.append("(uuid LIKE ? OR rfc_emisor LIKE ? OR rfc_receptor LIKE ?)")
            like = f"%{busqueda.upper()}%"
            params += [like, like, like]
        return " AND ".join(where), params

    def consultar_comprobantes(self, rfc, flujo=None, integridad=None,
                               busqueda=None, limite=1000):
        cond, params = self._filtro_comprobantes(rfc, flujo, integridad, busqueda)
        total = self.con.execute(
            f"SELECT COUNT(*) FROM comprobante WHERE {cond}", params).fetchone()[0]
        filas = self.con.execute(
            f"SELECT uuid, servicio, direccion, rfc_emisor, nombre_emisor, rfc_receptor, "
            f"nombre_receptor, fecha_emision, monto, estatus, {self._SQL_INTEGRIDAD} AS integridad "
            f"FROM comprobante WHERE {cond} ORDER BY fecha_emision LIMIT ?",
            params + [limite]).fetchall()
        return filas, total

    def iter_comprobantes(self, rfc, flujo=None, integridad=None, busqueda=None):
        cond, params = self._filtro_comprobantes(rfc, flujo, integridad, busqueda)
        cur = self.con.execute(
            f"SELECT uuid, servicio, direccion, rfc_emisor, nombre_emisor, rfc_receptor, "
            f"nombre_receptor, fecha_emision, monto, estatus, {self._SQL_INTEGRIDAD} AS integridad "
            f"FROM comprobante WHERE {cond} ORDER BY fecha_emision", params)
        for row in cur:
            yield row
