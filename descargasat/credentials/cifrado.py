"""Almacenamiento cifrado de contraseñas de la FIEL vía keyring (DPAPI en Windows)."""
import keyring

from descargasat import config


def guardar_password(rfc: str, password: str) -> None:
    keyring.set_password(config.KEYRING_SERVICIO, rfc, password)


def obtener_password(rfc: str) -> str | None:
    return keyring.get_password(config.KEYRING_SERVICIO, rfc)


def borrar_password(rfc: str) -> None:
    try:
        keyring.delete_password(config.KEYRING_SERVICIO, rfc)
    except keyring.errors.PasswordDeleteError:
        pass
