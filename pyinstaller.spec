# pyinstaller.spec — construye DescargaSAT.exe
# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], ["satcfdi", "keyring.backends.Windows"]
for paquete in ("satcfdi", "ttkbootstrap"):
    d, b, h = collect_all(paquete)
    datas += d; binaries += b; hiddenimports += h

a = Analysis(["descargasat/gui/app.py"], pathex=[], binaries=binaries,
             datas=datas, hiddenimports=hiddenimports)

# Motor alterno phpcfdi: intérprete recortado + librería + puente. php/vendor y
# php/runtime NO están versionados (se reconstruyen; ver php/LEEME.md), así que
# se empaquetan solo si existen. Sin ellos el .exe funciona igual, nada más que
# sin motor de respaldo: fabrica.crear_cliente lo detecta con
# cliente_php.disponible() y se queda con satcfdi.
import os as _os

_php_partes = ("php/runtime", "php/vendor", "php/puente.php")
if all(_os.path.exists(p) for p in _php_partes):
    a.datas += Tree("php/runtime", prefix="php/runtime")
    a.datas += Tree("php/vendor", prefix="php/vendor")
    a.datas += [("php/puente.php", "php/puente.php", "DATA")]
else:
    print("AVISO: no se empaqueta el motor PHP; falta " +
          ", ".join(p for p in _php_partes if not _os.path.exists(p)) +
          ". El .exe quedará solo con satcfdi (ver php/LEEME.md).")

pyz = PYZ(a.pure)
# runtime_tmpdir: onefile se descomprime aquí en vez de %TEMP%. En %TEMP% el
# limpiador de disco (o el antivirus) puede borrar archivos del bundle CON LA APP
# CORRIENDO: pasó el 2026-08-05, se llevó certifi/cacert.pem a media descarga y
# tiró el trabajo con "Could not find a suitable TLS CA certificate bundle".
exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="DescargaSAT",
          console=False, onefile=True,
          runtime_tmpdir="%LOCALAPPDATA%\\DescargaSAT\\runtime")
