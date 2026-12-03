"""Construcción del cliente del SAT según el motor elegido."""
from __future__ import annotations

import logging

from descargasat.credentials import cifrado
from descargasat.sat import cliente_php
from descargasat.sat.cliente import ClienteSAT
from descargasat.sat.motor import MotorDoble

log = logging.getLogger("descargasat.motor")

# Etiqueta visible -> modo interno
MOTORES = {
    "Automático (satcfdi, respaldo PHP)": "auto",
    "Solo satcfdi": "satcfdi",
    "Solo phpcfdi (PHP)": "php",
}
MOTOR_POR_DEFECTO = "Automático (satcfdi, respaldo PHP)"


def _cliente_php(repo, rfc, password):
    fila = repo.obtener_fiel(rfc)
    if fila is None:
        raise KeyError(f"FIEL no registrada: {rfc}")
    pw = password or cifrado.obtener_password(rfc)
    if not pw:
        raise ValueError("Se requiere la contraseña de la llave privada")
    return cliente_php.ClientePHP(fila["cer_path"], fila["key_path"], pw)


def crear_cliente(modo, repo, rfc, signer, password=None, emitir=lambda e: None):
    """Devuelve el cliente a usar. `modo`: 'auto' | 'satcfdi' | 'php'."""
    if modo == "php":
        return _cliente_php(repo, rfc, password)

    sat = ClienteSAT(signer)
    if modo == "satcfdi":
        return sat

    # Automático: satcfdi al frente y PHP de respaldo, si está disponible.
    if not cliente_php.disponible():
        log.info("motor PHP no disponible; se usa solo satcfdi")
        return sat
    try:
        return MotorDoble(sat, _cliente_php(repo, rfc, password), emitir=emitir)
    except Exception as exc:  # noqa: BLE001 — sin respaldo se sigue con satcfdi
        log.warning("no se pudo preparar el motor PHP de respaldo: %s", exc)
        return sat
