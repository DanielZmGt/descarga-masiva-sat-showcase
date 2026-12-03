"""Hilo trabajador que ejecuta el orquestador y publica progreso en una cola."""
from __future__ import annotations

import logging
import queue
import threading
import traceback
from typing import Callable

from descargasat.dominio import EspecTrabajo, EventoProgreso
from descargasat.engine.orquestador import CanceladoError

log = logging.getLogger("descargasat.worker")


class TrabajadorDescarga(threading.Thread):
    def __init__(self, crear_orquestador: "Callable[[], object]", espec: EspecTrabajo,
                 cola: "queue.Queue", metodo: str = "ejecutar"):
        super().__init__(daemon=True)
        self._crear = crear_orquestador
        self.espec = espec
        self.cola = cola
        self.metodo = metodo
        self.orq = None
        self._cancelar = False

    def cancelar(self) -> None:
        self._cancelar = True
        if self.orq is not None:
            self.orq.cancelado = True

    def run(self) -> None:
        try:
            # La conexión SQLite escritora se crea AQUÍ (en este hilo), no en la GUI.
            self.orq = self._crear()
            self.orq.emitir = lambda e: self.cola.put(e)
            if self._cancelar:
                self.orq.cancelado = True
            log.info("Trabajo iniciado: %s %s", self.metodo, self.espec.rfc)
            resultado = getattr(self.orq, self.metodo)(self.espec)
            log.info("Trabajo terminado: resultado=%s", resultado)
            self.cola.put(EventoProgreso(fase="fin", mensaje=str(resultado)))
        except CanceladoError:
            log.info("Trabajo cancelado por el usuario")
            self.cola.put(EventoProgreso(fase="fin", mensaje="Descarga cancelada"))
        except Exception as exc:  # noqa: BLE001 — se reporta a la GUI y al log
            tb = traceback.format_exc()
            log.error("Trabajo abortado por error: %s\n%s", exc, tb)
            self.cola.put(EventoProgreso(
                fase="error", mensaje=f"{type(exc).__name__}: {exc}", detalle=tb))
