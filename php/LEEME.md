# Motor alterno: phpcfdi

Segundo motor para hablar con el web service del SAT, basado en
[phpcfdi/sat-ws-descarga-masiva](https://github.com/phpcfdi/sat-ws-descarga-masiva).
Sirve de respaldo cuando satcfdi falla por algo técnico.

`puente.php` recibe UNA petición JSON por STDIN y contesta UNA respuesta JSON por
STDOUT. Del lado de Python lo maneja `descargasat/sat/cliente_php.py`, que cumple
la misma interfaz que `ClienteSAT` (`solicitar`/`verificar`/`descargar`), así que
el orquestador no distingue cuál motor tiene debajo.

La contraseña de la FIEL viaja por STDIN a propósito: como argumento de línea de
comandos la vería cualquiera que liste los procesos.

## Qué NO está versionado

`vendor/`, `runtime/` y `composer.phar` están en .gitignore (28 MB entre
binarios y dependencias de terceros). Sin ellos todo compila igual, solo que el
.exe queda con satcfdi únicamente; el .spec avisa al compilar y
`cliente_php.disponible()` devuelve False.

## Reconstruirlos

```
cd php
curl -sS -o composer-setup.php https://getcomposer.org/installer
php composer-setup.php --install-dir=. --filename=composer.phar
php composer.phar install          # usa composer.lock, versiones exactas
```

El `runtime/` es un PHP portable recortado: `php.exe`, `php8.dll`, las DLL de
OpenSSL/cURL y cinco extensiones. Se armó copiando de un PHP 8.2 portable:

- raíz: `php.exe`, `php8.dll`, `libcrypto-3-x64.dll`, `libssl-3-x64.dll`,
  `nghttp2.dll`, `libssh2.dll`
- `ext/`: `php_openssl.dll`, `php_curl.dll`, `php_mbstring.dll`, `php_zip.dll`,
  `php_fileinfo.dll`
- un `php.ini` que habilite esas cinco

phpcfdi pide `dom`, `json`, `libxml`, `mbstring`, `openssl` y `zip`; las cuatro
primeras salvo mbstring vienen compiladas dentro de `php8.dll`. No necesita
`ext-soap`: arma los sobres SOAP por su cuenta.

Verificar que quedó bien:

```
runtime\php.exe -m
```

## El paquete de CA (importante)

Un PHP portable no trae CA configurada, así que cURL no puede validar el
certificado del SAT. Y phpcfdi lo disfraza feo: su `GuzzleWebClient` convierte
cualquier fallo de conexión en una respuesta vacía con **HTTP 500**, así que
parece que el SAT devolvió un error de servidor cuando en realidad nunca hubo
handshake.

Por eso `cliente_php.py` le manda a `puente.php` la ruta del `cacert.pem` de
certifi (el mismo que usa Python) y el puente configura Guzzle con `verify`.
No desactives esa verificación para "arreglar" un 500: revisa la ruta del CA.
