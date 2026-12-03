"""Motor alterno: cliente del SAT apoyado en phpcfdi/sat-ws-descarga-masiva.

Cumple la misma interfaz que ClienteSAT (solicitar/verificar/descargar), así que
el orquestador no distingue cuál de los dos motores está usando.

Cada llamada lanza php.exe con php/puente.php, le manda la petición en JSON por
STDIN y lee la respuesta por STDOUT. La contraseña de la FIEL va por STDIN a
propósito: como argumento sería visible en la lista de procesos.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from descargasat.dominio import (Servicio, Direccion, TipoInfo, Estado,
                                 Periodo, ResultadoEstado)
from descargasat.sat import errores

log = logging.getLogger("descargasat.motor.php")

# Margen amplio: el SAT puede tardar en responder y un paquete pesa decenas de MB.
TIEMPO_LIMITE_S = 600


class ErrorMotor(errores.ErrorSAT):
    """El motor no pudo siquiera hablar con el SAT (php ausente, puente roto, JSON ilegible).

    Se distingue de los errores del SAT porque significa que la petición NUNCA
    llegó: por eso es la única condición bajo la cual conviene reintentar un
    `solicitar` con el otro motor sin arriesgar una solicitud duplicada.
    """


def _raiz_php() -> Path:
    """Carpeta con puente.php y vendor/, dentro del .exe o del repo."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", ".")) / "php"
    return Path(__file__).resolve().parents[2] / "php"


def ruta_php_exe() -> str | None:
    """Intérprete de PHP a usar, o None si no hay ninguno disponible."""
    if os.environ.get("DESCARGASAT_PHP"):
        return os.environ["DESCARGASAT_PHP"]
    empacado = _raiz_php() / "runtime" / "php.exe"
    if empacado.is_file():
        return str(empacado)
    return shutil.which("php")


def disponible() -> bool:
    """¿Se puede usar el motor PHP en esta instalación?"""
    return bool(ruta_php_exe()) and (_raiz_php() / "puente.php").is_file()


class ClientePHP:
    def __init__(self, cer_path: str, key_path: str, password: str,
                 php_exe: str | None = None, ejecutar=None):
        self.cer = str(cer_path)
        self.key = str(key_path)
        self._password = password
        self.php = php_exe or ruta_php_exe()
        self._ejecutar = ejecutar or self._ejecutar_subproceso
        if not self.php:
            raise ErrorMotor("no se encontró php.exe para el motor PHP")

    # ---- transporte ----
    def _ejecutar_subproceso(self, peticion: dict) -> dict:
        puente = _raiz_php() / "puente.php"
        if not puente.is_file():
            raise ErrorMotor(f"falta el puente PHP: {puente}")
        try:
            proc = subprocess.run(
                [self.php, str(puente)],
                input=json.dumps(peticion).encode("utf-8"),
                capture_output=True, timeout=TIEMPO_LIMITE_S,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise ErrorMotor(f"el motor PHP no respondió en {TIEMPO_LIMITE_S}s") from exc
        except OSError as exc:
            raise ErrorMotor(f"no se pudo ejecutar php: {exc}") from exc

        salida = proc.stdout.decode("utf-8", "replace").strip()
        if not salida:
            err = proc.stderr.decode("utf-8", "replace").strip()[:500]
            raise ErrorMotor(f"el motor PHP no devolvió nada (código {proc.returncode}): {err}")
        try:
            return json.loads(salida)
        except json.JSONDecodeError as exc:
            raise ErrorMotor(f"respuesta ilegible del motor PHP: {salida[:300]}") from exc

    @staticmethod
    def _paquete_ca() -> str:
        """Ruta al paquete de CA que usa Python, para que PHP valide igual el TLS del SAT.

        Sin esto, cURL en un PHP portable no trae CA configurada, falla el handshake
        con el SAT y phpcfdi lo disfraza de "HTTP 500" con cuerpo vacío.
        """
        try:
            import certifi
            return certifi.where()
        except Exception:      # pragma: no cover - certifi viene con requests
            return ""

    def _llamar(self, peticion: dict) -> dict:
        peticion.update(cer=self.cer, key=self.key, password=self._password,
                        ca=self._paquete_ca())
        resp = self._ejecutar(peticion)
        if not resp.get("ok"):
            mensaje = resp.get("error", "error desconocido del motor PHP")
            if resp.get("tipo") == "ErrorFiel":
                raise errores.ErrorSAT(mensaje)     # permanente: no tiene caso reintentar
            raise ErrorMotor(mensaje)
        return resp

    # ---- misma interfaz que ClienteSAT ----
    def solicitar(self, servicio: Servicio, direccion: Direccion, periodo: Periodo,
                  tipo_info: TipoInfo, estado: Estado, rfc: str) -> str:
        # phpcfdi toma el RFC propio de la FIEL; `rfc` se recibe por simetría de interfaz.
        resp = self._llamar({
            "accion": "solicitar",
            "servicio": servicio.value,
            "direccion": direccion.value,
            "tipo_info": tipo_info.value,
            "estado": estado.value,
            "inicio": periodo.inicio.isoformat(sep="T"),
            "fin": periodo.fin.isoformat(sep="T"),
        })
        cod = str(resp.get("cod", ""))
        if cod in ("5000", ""):
            return resp["folio"]
        msg = resp.get("mensaje")
        # Mismo criterio que ClienteSAT: 5002/5003 son de negocio, el resto reintentable.
        if cod == "5002":
            raise errores.SolicitudesAgotadas(f"5002: {msg}")
        if cod == "5003":
            raise errores.TopeMaximo(f"5003: {msg}")
        raise errores.ErrorTransitorioSAT(f"Solicitud rechazada (CodEstatus={cod}): {msg}")

    def verificar(self, servicio: Servicio, folio: str) -> ResultadoEstado:
        resp = self._llamar({"accion": "verificar", "servicio": servicio.value,
                             "folio": folio})
        return ResultadoEstado(
            estado=int(resp.get("estado") or 0),
            cod=str(resp.get("cod_solicitud") or resp.get("cod") or ""),
            num_cfdis=int(resp.get("num_cfdis") or 0),
            paquetes=tuple(resp.get("paquetes") or ()),
            mensaje=resp.get("mensaje"),
        )

    def descargar(self, servicio: Servicio, id_paquete: str) -> bytes:
        resp = self._llamar({"accion": "descargar", "servicio": servicio.value,
                             "paquete": id_paquete})
        ruta = resp.get("ruta") or ""
        if not ruta:
            return b""      # paquete sin contenido (0 registros)
        archivo = Path(ruta)
        try:
            return archivo.read_bytes()
        finally:
            try:
                archivo.unlink()
            except OSError:
                log.warning("no se pudo borrar el temporal del motor PHP: %s", ruta)
