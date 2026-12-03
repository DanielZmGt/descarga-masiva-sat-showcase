"""Orquestador del pipeline de descarga (metadata -> XML -> conciliación)."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from descargasat import config
from descargasat.dominio import (EspecTrabajo, Periodo, Servicio, Direccion,
                                 TipoInfo, Estado, EventoProgreso, Conciliacion,
                                 enumerar_lotes)
from descargasat.engine.particionador import particionar
from descargasat.engine.conciliador import conciliar
from descargasat.sat import errores
from descargasat.storage import archivos

log = logging.getLogger("descargasat.orquestador")

# Fallos transitorios: vale la pena reintentarlos. Son los de red más los
# tropiezos del propio SAT (ErrorTransitorioSAT: códigos no clasificados como
# 404 'Error no controlado'). NO incluye los errores de negocio del SAT
# (SolicitudesAgotadas 5002, TopeMaximo 5003, rechazos) ni la cancelación.
_TRANSITORIOS: tuple[type[BaseException], ...] = (ConnectionError, TimeoutError, OSError,
                                                  errores.ErrorTransitorioSAT)
try:
    import requests as _requests
    _TRANSITORIOS += (_requests.exceptions.RequestException,)
except Exception:  # pragma: no cover - requests siempre está por satcfdi
    pass


class CanceladoError(Exception):
    pass


class Orquestador:
    def __init__(self, cliente, repo, raiz, emitir=lambda e: None, dormir=time.sleep):
        self.cli = cliente
        self.repo = repo
        self.raiz = Path(raiz)
        self.emitir = emitir
        self.dormir = dormir
        self.cancelado = False

    # ---- API pública ----
    def ejecutar(self, espec: EspecTrabajo) -> int:
        trabajo_id = self.repo.crear_trabajo(espec.rfc, espec.periodo, espec.estado.value)
        con_faltantes = False
        for servicio in espec.servicios:
            for direccion in espec.direcciones:
                self._fase(f"Inventario {servicio.value}/{direccion.value}")
                self._metadata(trabajo_id, espec, servicio, direccion, espec.periodo)
                self._fase(f"Descarga XML {servicio.value}/{direccion.value}")
                self._xml(trabajo_id, espec, servicio, direccion, espec.periodo)
                c = self.conciliacion_periodo(espec.rfc, servicio, direccion, espec.periodo)
                if not c.completo:
                    con_faltantes = True
        self.repo.cerrar_trabajo(trabajo_id, "con_faltantes" if con_faltantes else "terminado")
        return trabajo_id

    def ejecutar_en_lotes(self, espec: EspecTrabajo) -> int:
        ultimo = None
        for lote in enumerar_lotes(espec.periodo, espec.granularidad):
            self._fase(f"===== Lote {lote.inicio.date()} .. {lote.fin.date()} =====")
            ultimo = self.ejecutar(EspecTrabajo(
                rfc=espec.rfc, periodo=lote, servicios=espec.servicios,
                direcciones=espec.direcciones, estado=espec.estado))
        return ultimo

    def verificar(self, espec: EspecTrabajo) -> int:
        """Re-consulta SOLO la metadata (idempotente) para reconfirmar el inventario."""
        trabajo_id = self.repo.crear_trabajo(espec.rfc, espec.periodo, espec.estado.value)
        for servicio in espec.servicios:
            for direccion in espec.direcciones:
                self._fase(f"Verificando {servicio.value}/{direccion.value}")
                self._metadata(trabajo_id, espec, servicio, direccion, espec.periodo)
        self.repo.cerrar_trabajo(trabajo_id, "verificado")
        return trabajo_id

    def conciliacion_periodo(self, rfc, servicio, direccion, periodo) -> Conciliacion:
        return conciliar(
            self.repo.esperados(rfc, servicio, direccion, periodo),
            self.repo.obtenidos(rfc, servicio, direccion, periodo),
            self.repo.cancelados_sin_xml(rfc, servicio, direccion, periodo),
        )

    # ---- pasos ----
    def _metadata(self, trabajo_id, espec, servicio, direccion, periodo: Periodo):
        self._chk_cancel()
        pedir = lambda: self.cli.solicitar(          # noqa: E731 — se pasa como callable
            servicio, direccion, periodo, TipoInfo.METADATA, espec.estado, espec.rfc)
        try:
            sid, folio, res = self._folio_y_resultado(
                trabajo_id, espec, servicio, direccion, TipoInfo.METADATA, periodo,
                pedir, estado_solicitado=espec.estado.value)
        except errores.SolicitudesAgotadas:
            subs = periodo.subdividir()
            if subs == [periodo]:
                raise
            for sub in subs:
                self._metadata(trabajo_id, espec, servicio, direccion, sub)
            return
        self.repo.actualizar_solicitud(sid, folio, res.estado, res.cod, res.mensaje, res.num_cfdis)
        if res.cod == "5004":
            return
        if res.num_cfdis >= config.LIMITE_METADATA:  # posible truncamiento -> subdividir
            subs = periodo.subdividir()
            if subs != [periodo]:
                for sub in subs:
                    self._metadata(trabajo_id, espec, servicio, direccion, sub)
                return
        for pid in res.paquetes:
            zip_bytes = self._reintentar("descargar paquete metadata",
                                         lambda pid=pid: self.cli.descargar(servicio, pid))
            if not zip_bytes:
                continue   # paquete vacío (0 registros)
            filas = archivos.parse_metadata(archivos.txt_de_zip(zip_bytes))
            self.repo.insertar_metadata(espec.rfc, servicio, direccion, filas)

    def _xml(self, trabajo_id, espec, servicio, direccion, periodo: Periodo):
        contar = lambda p: self.repo.contar_metadata(espec.rfc, servicio, direccion, p)
        for sub, _n in particionar(periodo, contar, config.LIMITE_XML):
            self._xml_sub(trabajo_id, espec, servicio, direccion, sub)

    def _xml_sub(self, trabajo_id, espec, servicio, direccion, periodo: Periodo):
        self._chk_cancel()
        # Omitir si este periodo ya está completo: evita re-descargar y el error 5002.
        ya = self.conciliacion_periodo(espec.rfc, servicio, direccion, periodo)
        if ya.completo:
            self.emitir(EventoProgreso(fase="xml", mensaje=(
                f"{servicio.value}/{direccion.value} "
                f"{periodo.inicio.date()}..{periodo.fin.date()}: sin pendientes, omitido")))
            return
        # El SAT NO permite XML de cancelados: los XML siempre se piden como Vigentes.
        pedir = lambda: self.cli.solicitar(          # noqa: E731 — se pasa como callable
            servicio, direccion, periodo, TipoInfo.XML, Estado.VIGENTE, espec.rfc)
        try:
            # Sin filtrar por estado del trabajo: los XML siempre se piden Vigente.
            sid, folio, res = self._folio_y_resultado(
                trabajo_id, espec, servicio, direccion, TipoInfo.XML, periodo, pedir)
        except errores.SolicitudesAgotadas:
            subs = periodo.subdividir()
            if subs == [periodo]:
                raise
            for sub in subs:
                self._xml_sub(trabajo_id, espec, servicio, direccion, sub)
            return
        self.repo.actualizar_solicitud(sid, folio, res.estado, res.cod, res.mensaje, res.num_cfdis)
        if res.cod == "5004":
            return
        for pid in res.paquetes:
            zip_bytes = self._reintentar("descargar paquete XML",
                                         lambda pid=pid: self.cli.descargar(servicio, pid))
            if not zip_bytes:
                continue   # paquete vacío
            uuids = archivos.uuids_en_zip(zip_bytes)
            dir_pkg = archivos.ruta_paquetes(self.raiz, espec.rfc, periodo.inicio.year,
                                             periodo.inicio.month, servicio, direccion)
            ruta = archivos.guardar_zip(dir_pkg, pid, zip_bytes)
            paquete_id = self.repo.crear_paquete(sid, pid, str(ruta), len(uuids))
            self.repo.marcar_xml_presente(espec.rfc, direccion, uuids, paquete_id)

    def _solicitar_o_retomar(self, trabajo_id, espec, servicio, direccion, tipo_info,
                             periodo: Periodo, pedir, estado_solicitado=None):
        """Devuelve (solicitud_id, folio, retomado).

        Si quedó un folio que el SAT ya aceptó, se retoma: pedirlo de nuevo gastaría
        otra solicitud de la cuota "de por vida" para obtener exactamente lo mismo.
        """
        pend = self.repo.solicitud_pendiente(
            espec.rfc, servicio, direccion, tipo_info, periodo,
            config.REUSO_FOLIO_H, estado_solicitado)
        if pend is not None:
            folio = pend["folio_sat"]
            log.info("retomando folio %s (solicitud %s) de %s %s/%s %s..%s",
                     folio, pend["id"], tipo_info.value, servicio.value, direccion.value,
                     periodo.inicio.date(), periodo.fin.date())
            self.emitir(EventoProgreso(fase="trabajo", mensaje=(
                f"retomando folio {str(folio)[:8]} de {tipo_info.value} "
                f"{servicio.value}/{direccion.value} "
                f"{periodo.inicio.date()}..{periodo.fin.date()}: no se pide de nuevo")))
            return pend["id"], folio, True

        sid = self.repo.crear_solicitud(trabajo_id, servicio, direccion, tipo_info, periodo)
        folio = self._reintentar(f"solicitar {tipo_info.value}", pedir)
        self.repo.actualizar_solicitud(sid, folio_sat=folio)   # persiste el folio al instante
        return sid, folio, False

    def _folio_y_resultado(self, trabajo_id, espec, servicio, direccion, tipo_info,
                           periodo: Periodo, pedir, estado_solicitado=None):
        """(solicitud_id, folio, ResultadoEstado), retomando folio pendiente si existe."""
        sid, folio, retomado = self._solicitar_o_retomar(
            trabajo_id, espec, servicio, direccion, tipo_info, periodo, pedir,
            estado_solicitado)
        try:
            return sid, folio, self._poll(servicio, folio)
        except (errores.SolicitudRechazada, errores.ErrorTransitorioSAT) as exc:
            if not retomado:
                raise
            # El folio guardado ya no sirve (vencido o rechazado). Se marca para no
            # volver a elegirlo y se pide uno nuevo, en vez de abortar el trabajo.
            log.warning("folio retomado %s inservible (%s); se pide de nuevo", folio, exc)
            self.repo.actualizar_solicitud(sid, estado_sat=errores.EST_DESCARTADA,
                                           cod_estatus="descartada", mensaje=str(exc))
            self.emitir(EventoProgreso(fase="trabajo", mensaje=(
                f"el folio {str(folio)[:8]} ya no sirve ({type(exc).__name__}); "
                f"se pide de nuevo al SAT")))
            sid = self.repo.crear_solicitud(trabajo_id, servicio, direccion, tipo_info, periodo)
            folio = self._reintentar(f"solicitar {tipo_info.value}", pedir)
            self.repo.actualizar_solicitud(sid, folio_sat=folio)
            return sid, folio, self._poll(servicio, folio)

    def _reloj(self):
        return time.monotonic()

    def _espera_verificacion(self, transcurrido_s) -> int:
        """Segundos a esperar antes de la siguiente verificación.

        Crece con la antigüedad de la solicitud. El SAT pide expresamente no
        saturar el servicio con consultas repetidas, y preguntar cada 30 s
        durante horas no entera de nada antes: el trabajo pesado corre de su
        lado sin importar cuánto preguntemos.
        """
        for limite, espera in config.ESCALA_VERIFICACION:
            if transcurrido_s < limite:
                return espera
        return config.ESPERA_VERIFICACION_MAX_S

    def _poll(self, servicio, folio):
        inicio = self._reloj()
        desconocidos = 0   # verificaciones seguidas con un estado que no reconocemos
        while True:
            self._chk_cancel()
            res = self._reintentar("verificar solicitud",
                                   lambda: self.cli.verificar(servicio, folio))
            if res.cod == "5002":
                raise errores.SolicitudesAgotadas(folio)
            if res.cod == "5003":
                raise errores.TopeMaximo(folio)
            if res.estado == errores.EST_TERMINADA or res.cod == "5004":
                return res
            if res.estado in (errores.EST_ERROR, errores.EST_RECHAZADA, errores.EST_VENCIDA):
                raise errores.SolicitudRechazada(f"folio={folio} estado={res.estado}")
            # Aquí solo quedan aceptada/en proceso. Otra cosa (p. ej. estado 0 de un
            # CodEstatus=404) es un fallo del SAT: acotarlo o el bucle nunca termina.
            if res.estado in (errores.EST_ACEPTADA, errores.EST_EN_PROCESO):
                desconocidos = 0
            else:
                desconocidos += 1
                if desconocidos > config.REINTENTOS_MAX:
                    raise errores.ErrorTransitorioSAT(
                        f"folio={folio}: el SAT devolvió estado={res.estado} "
                        f"cod={res.cod} en {desconocidos} verificaciones seguidas")
            seg = int(self._reloj() - inicio)
            espera = self._espera_verificacion(seg)
            self.emitir(EventoProgreso(fase="espera", mensaje=(
                f"esperando al SAT… {str(folio)[:8]} "
                f"{seg // 60}:{seg % 60:02d} (estado {res.estado}); "
                f"siguiente consulta en {espera}s")))
            self.dormir(espera)

    def _reintentar(self, descripcion, fn):
        """Ejecuta fn() reintentando SOLO ante fallos de red transitorios.

        Reintenta ante fallos de red y ante tropiezos del SAT
        (errores.ErrorTransitorioSAT). Los errores de negocio del SAT
        (5002/5003/rechazos) y la cancelación del usuario propagan de inmediato.
        """
        intento = 0
        while True:
            self._chk_cancel()
            try:
                return fn()
            except _TRANSITORIOS as exc:
                intento += 1
                # Distinguir la causa: decir 'fallo de red' cuando el problema es
                # del SAT manda a diagnosticar la conexión, que está bien.
                causa = ("el SAT respondió con un error temporal"
                         if isinstance(exc, errores.ErrorTransitorioSAT)
                         else f"fallo de red ({type(exc).__name__})")
                if intento > config.REINTENTOS_MAX:
                    log.error("%s: %s, definitivo tras %d intentos: %r",
                              descripcion, causa, config.REINTENTOS_MAX, exc)
                    raise
                espera = config.REINTENTO_ESPERA_S * intento   # backoff lineal
                log.warning("%s: %s, reintento %d/%d en %ds",
                            descripcion, causa, intento, config.REINTENTOS_MAX, espera)
                self.emitir(EventoProgreso(fase="reintento", mensaje=(
                    f"{descripcion}: {causa}; "
                    f"reintento {intento}/{config.REINTENTOS_MAX} en {espera}s")))
                self.dormir(espera)

    def _chk_cancel(self):
        if self.cancelado:
            raise CanceladoError()

    def _fase(self, mensaje):
        self.emitir(EventoProgreso(fase="trabajo", mensaje=mensaje))
