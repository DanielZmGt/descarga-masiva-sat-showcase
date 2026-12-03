<?php
/**
 * Puente entre el orquestador de Python y phpcfdi/sat-ws-descarga-masiva.
 *
 * Recibe UNA petición JSON por STDIN y responde UNA respuesta JSON por STDOUT.
 * La contraseña de la FIEL viaja por STDIN a propósito: como argumento de línea
 * de comandos quedaría visible para cualquiera que liste los procesos.
 *
 * Los paquetes descargados NO se devuelven dentro del JSON (serían decenas de MB
 * en base64); se escriben a un archivo temporal y se devuelve la ruta.
 */

declare(strict_types=1);

use PhpCfdi\SatWsDescargaMasiva\RequestBuilder\FielRequestBuilder\Fiel;
use PhpCfdi\SatWsDescargaMasiva\RequestBuilder\FielRequestBuilder\FielRequestBuilder;
use PhpCfdi\SatWsDescargaMasiva\Service;
use PhpCfdi\SatWsDescargaMasiva\Services\Query\QueryParameters;
use PhpCfdi\SatWsDescargaMasiva\Shared\DateTimePeriod;
use PhpCfdi\SatWsDescargaMasiva\Shared\DocumentStatus;
use PhpCfdi\SatWsDescargaMasiva\Shared\DownloadType;
use PhpCfdi\SatWsDescargaMasiva\Shared\RequestType;
use PhpCfdi\SatWsDescargaMasiva\Shared\ServiceEndpoints;
use PhpCfdi\SatWsDescargaMasiva\Shared\ServiceType;
use GuzzleHttp\Client as GuzzleClient;
use PhpCfdi\SatWsDescargaMasiva\WebClient\Exceptions\WebClientException;
use PhpCfdi\SatWsDescargaMasiva\WebClient\GuzzleWebClient;

require __DIR__ . '/vendor/autoload.php';

/** Responde y termina. */
function responder(array $datos): never
{
    echo json_encode($datos, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit(0);
}

function fallar(string $mensaje, string $tipo = 'ErrorMotor'): never
{
    responder(['ok' => false, 'tipo' => $tipo, 'error' => $mensaje]);
}

try {
    $crudo = stream_get_contents(STDIN);
    if ('' === trim((string) $crudo)) {
        fallar('no se recibió petición por STDIN');
    }
    $pet = json_decode($crudo, true, 32, JSON_THROW_ON_ERROR);

    $accion = $pet['accion'] ?? '';
    $cer = $pet['cer'] ?? '';
    $key = $pet['key'] ?? '';
    $password = $pet['password'] ?? '';

    if (! is_file($cer) || ! is_file($key)) {
        fallar("no se encontró el certificado o la llave: {$cer} / {$key}");
    }

    $fiel = Fiel::create(file_get_contents($cer), file_get_contents($key), $password);
    if (! $fiel->isValid()) {
        fallar('la FIEL no es válida (certificado vencido, par incorrecto o contraseña errónea)',
            'ErrorFiel');
    }

    $servicio = ($pet['servicio'] ?? 'cfdi') === 'retencion'
        ? ServiceEndpoints::retenciones()
        : ServiceEndpoints::cfdi();

    // El paquete de CA lo manda Python (certifi). Sin esto, cURL no puede validar el
    // certificado del SAT y phpcfdi lo reporta como un engañoso "HTTP 500" con cuerpo
    // vacío, porque convierte cualquier fallo de conexión en una respuesta 500.
    $configGuzzle = [];
    if (! empty($pet['ca']) && is_file($pet['ca'])) {
        $configGuzzle['verify'] = $pet['ca'];
    }
    $webClient = new GuzzleWebClient(new GuzzleClient($configGuzzle));

    $service = new Service(new FielRequestBuilder($fiel), $webClient, null, $servicio);

    if ('solicitar' === $accion) {
        $tipoServicio = ($pet['servicio'] ?? 'cfdi') === 'retencion'
            ? ServiceType::retenciones()
            : ServiceType::cfdi();
        $direccion = ($pet['direccion'] ?? 'emitidas') === 'recibidas'
            ? DownloadType::received()
            : DownloadType::issued();
        $tipoInfo = ($pet['tipo_info'] ?? 'metadata') === 'xml'
            ? RequestType::xml()
            : RequestType::metadata();
        $estado = match ($pet['estado'] ?? 'Todos') {
            'Vigente' => DocumentStatus::active(),
            'Cancelado' => DocumentStatus::cancelled(),
            default => DocumentStatus::undefined(),
        };

        $periodo = DateTimePeriod::createFromValues($pet['inicio'], $pet['fin']);
        $params = QueryParameters::create($periodo, $direccion, $tipoInfo, $tipoServicio)
            ->withDocumentStatus($estado);

        $res = $service->query($params);
        responder([
            'ok' => true,
            'cod' => (string) $res->getStatus()->getCode(),
            'mensaje' => $res->getStatus()->getMessage(),
            'folio' => $res->getRequestId(),
        ]);
    }

    if ('verificar' === $accion) {
        $res = $service->verify((string) ($pet['folio'] ?? ''));
        responder([
            'ok' => true,
            'cod' => (string) $res->getStatus()->getCode(),
            'mensaje' => $res->getStatus()->getMessage(),
            // getEntryIndex(): 1..6 en StatusRequest, 5000/5002/5003/5004/5005 en CodeRequest
            'estado' => $res->getStatusRequest()->getEntryIndex(),
            'cod_solicitud' => (string) $res->getCodeRequest()->getEntryIndex(),
            'num_cfdis' => $res->getNumberCfdis(),
            'paquetes' => $res->getPackagesIds(),
        ]);
    }

    if ('descargar' === $accion) {
        $res = $service->download((string) ($pet['paquete'] ?? ''));
        $contenido = $res->getPackageContent();
        $ruta = '';
        if ('' !== $contenido) {
            $ruta = (string) tempnam(sys_get_temp_dir(), 'dsat');
            file_put_contents($ruta, $contenido);
        }
        responder([
            'ok' => true,
            'cod' => (string) $res->getStatus()->getCode(),
            'mensaje' => $res->getStatus()->getMessage(),
            'ruta' => $ruta,            // vacío = paquete sin contenido
            'bytes' => strlen($contenido),
        ]);
    }

    fallar("acción desconocida: {$accion}");
} catch (WebClientException $e) {
    // Sin el cuerpo de la respuesta, un 500 del SAT no dice absolutamente nada.
    $resp = $e->getResponse();
    fallar(sprintf(
        '%s: %s | HTTP %d | cuerpo: %s',
        get_class($e),
        $e->getMessage(),
        $resp->getStatusCode(),
        substr(trim($resp->getBody()), 0, 1200)
    ), 'ErrorMotor');
} catch (Throwable $e) {
    fallar(get_class($e) . ': ' . $e->getMessage(), 'ErrorMotor');
}
