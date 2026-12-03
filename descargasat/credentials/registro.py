"""Registro de FIEL y construcción del Signer de satcfdi."""
from __future__ import annotations

from pathlib import Path

from satcfdi.models import Signer

from descargasat.credentials import cifrado


def cargar_signer(cer_path: str, key_path: str, password: str) -> Signer:
    return Signer.load(
        certificate=Path(cer_path).read_bytes(),
        key=Path(key_path).read_bytes(),
        password=password,
    )


def _vigencia(signer) -> str | None:
    # satcfdi.Signer (subclase de Certificate) no expone not_after de forma estable;
    # se intenta de forma defensiva y, si no existe, se guarda None (no crítico).
    for attr in ("not_after", "not_valid_after"):
        valor = getattr(signer, attr, None)
        if valor is not None:
            return valor.isoformat() if hasattr(valor, "isoformat") else str(valor)
    return None


def alta_fiel(repo, cer_path: str, key_path: str, password: str,
              guardar_password: bool) -> str:
    signer = cargar_signer(cer_path, key_path, password)  # valida y obtiene RFC
    rfc = signer.rfc
    repo.guardar_fiel(rfc, getattr(signer, "legal_name", None),
                      cer_path, key_path, int(guardar_password), _vigencia(signer))
    if guardar_password:
        cifrado.guardar_password(rfc, password)
    return rfc


def signer_de_fiel(repo, rfc: str, password: str | None) -> Signer:
    fila = repo.obtener_fiel(rfc)
    if fila is None:
        raise KeyError(f"FIEL no registrada: {rfc}")
    pw = password if password is not None else cifrado.obtener_password(rfc)
    if not pw:
        raise ValueError("Se requiere la contraseña de la llave privada")
    return cargar_signer(fila["cer_path"], fila["key_path"], pw)
