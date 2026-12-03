# Descarga Masiva SAT — bulk CFDI download with a completeness guarantee

## What it is

A Windows desktop tool that downloads every CFDI and withholding (Retenciones) record a taxpayer has at Mexico's tax authority (SAT), issued and received, using the taxpayer's e.firma (FIEL) against SAT's bulk-download web service (Descarga Masiva v1.5). Getting "everything" from that service is harder than it sounds: requests are capped (200,000 XML / 1,000,000 metadata rows per request), each period has a lifetime request quota, cancelled invoices have metadata but no XML, and the service is slow and sometimes fails in odd ways. The tool therefore downloads the metadata first as an exact inventory, splits date ranges automatically to stay under the limits, downloads the XML packages, keeps the original ZIPs indexed instead of extracting hundreds of thousands of files, and reconciles expected against obtained UUIDs into an Excel completeness report. The verification can be re-run at any time to prove nothing is missing. It is the first step of a tax-refund workflow, where that proof matters.

## My role

I'm the sole developer: requirements, design, implementation, tests and packaging, delivered as a single `.exe` for a non-technical user.

## Tech stack

- **Python 3.11**, `satcfdi` (SAT web service client), `ttkbootstrap` / Tkinter (GUI), `openpyxl` (Excel reports), `keyring` (Windows DPAPI credential storage)
- **SQLite** in WAL mode as the index and job state
- **PHP 8.2 + phpcfdi/sat-ws-descarga-masiva** as a second, fallback SAT engine behind a JSON-over-STDIN bridge
- **PyInstaller** one-file build; **pytest** (94 tests in the full suite; the 54 included here run without PHP, SAT access or a GUI)

## Architecture

```mermaid
flowchart TD
    GUI[Tkinter GUI<br/>gui/descarga_view.py] -->|EspecTrabajo| W[Worker thread<br/>engine/worker.py]
    W -->|progress events via queue| GUI
    W --> O[Orchestrator<br/>engine/orquestador.py]
    O -->|1. metadata per service x direction| C
    O -->|2. XML per partition| C
    O -->|count per period| P[Partitioner<br/>engine/particionador.py]
    P -->|Periodo.subdividir<br/>year > month > day > hour| P
    O --> R[(SQLite WAL<br/>storage/repositorio.py)]
    O --> F[Original SAT ZIPs<br/>RFC/year/month/service/direction]
    O -->|3. expected vs obtained| K[Reconciliation<br/>engine/conciliador.py]
    K --> X[Excel report<br/>report/excel.py]
    C{Client factory<br/>sat/fabrica.py} --> M[MotorDoble<br/>sat/motor.py]
    M -->|primary| S1[satcfdi<br/>sat/cliente.py]
    M -->|fallback| S2[PHP bridge<br/>sat/cliente_php.py + php/puente.php]
    S1 --> SAT[(SAT web service)]
    S2 --> SAT
```

Each request goes through SAT's four steps (authenticate, request, poll for status, download packages). The orchestrator runs them for every service (CFDI, Retenciones) and direction (issued, received), metadata first, then XML, then reconciliation.

## Notable problems solved

1. **Proving completeness, not just downloading.** Metadata is stored first as the list of expected UUIDs; each XML package marks its UUIDs as present; `conciliar` compares the two. Cancelled invoices are reported as "not available" instead of "missing", because SAT never serves their XML. See `engine/conciliador.py`, `storage/repositorio.py` (`esperados`, `obtenidos`, `cancelados_sin_xml`) and `report/excel.py`.
2. **Staying under SAT's per-request limits automatically.** `particionar` counts the local inventory for a period and, if it exceeds the XML limit, recursively splits it with `Periodo.subdividir` (year, then month, day, hour) until each piece fits; a metadata response at the 1M cap or a quota error (5002) triggers the same split. See `engine/particionador.py`, `dominio.py` and `tests/test_particionador.py`.
3. **Not wasting the lifetime request quota.** Every accepted request ID is written to SQLite the moment SAT returns it. If the app closes mid-wait, the next run resumes that request (up to 72 h, matching how long SAT keeps packages) instead of asking again, and periods that already reconcile are skipped. A resumed request that turns out expired is marked as discarded and requested once more. See `_solicitar_o_retomar` and `_folio_y_resultado` in `engine/orquestador.py`, with tests in `tests/test_orquestador.py`.
4. **Retrying the right failures.** Network errors and unclassified SAT faults are retried with linear backoff; business errors (5002 quota exhausted, 5003 cap reached, rejections) propagate immediately. Polling backs off as a request ages (30 s up to 5 min), as SAT asks clients to, and an unknown status repeated too many times is treated as a fault so the loop always ends. See `_reintentar` and `_poll`.
5. **A fallback engine without duplicate requests.** `MotorDoble` puts satcfdi in front and the PHP library behind it. Status checks and downloads are idempotent and fail over on any technical error; a new request fails over only if the first engine never reached SAT, so a single request can't be created twice. The FIEL password travels to PHP over STDIN, never on the command line, and the bridge is given Python's CA bundle because portable PHP has none (and the library reports that as a misleading HTTP 500). See `sat/motor.py`, `sat/cliente_php.py`, `php/puente.php`, `php/LEEME.md` and `tests/test_motor_php.py`.
6. **Large inventories on a desktop.** SQLite runs in WAL mode with the writer connection created inside the worker thread, metadata is inserted in batches of 5,000 with idempotent upserts, SAT's inconsistent date and status formats are normalised before range queries, and packages stay as the original ZIPs, indexed by UUID. See `storage/`.
7. **Credential handling.** The FIEL files are only referenced by path, never copied or committed (`.gitignore`), and the key password is optionally stored through `keyring`, which uses Windows DPAPI. See `credentials/`.
8. **Packaging for a non-technical user.** One `.exe` built by `pyinstaller.spec`; the one-file bundle unpacks under `%LOCALAPPDATA%` instead of `%TEMP%` after a disk cleaner deleted the TLS certificate bundle from `%TEMP%` mid-download; the PHP engine is bundled only when present.

## What's in this excerpt / what's left out

Included: the domain model, orchestrator, partitioner, reconciliation, both SAT clients and the failover engine, the PHP bridge, SQLite schema and repository, the Excel report, credential handling, the main download screen, the PyInstaller spec, and a selection of tests.

Left out: the remaining GUI screens and application shell (`gui/app.py`, which the `.spec` points to, is not included), folder-audit and CSV export modules, the remaining tests, internal design and planning documents, and all taxpayer data. Tax IDs in the tests are SAT's published placeholder values or obvious fakes; no e.firma files, certificates, passwords or real CFDI data are included.

---

## Resumen en español

**Descarga Masiva SAT** es una aplicación de escritorio para Windows que descarga del SAT toda la metadata y los XML (CFDI y Retenciones, emitidos y recibidos) de un contribuyente con su e.firma, usando el Servicio Web de Descarga Masiva. Lo importante no es solo descargar, sino demostrar que no falta nada: primero baja la metadata como inventario exacto, divide los periodos de forma automática para respetar los límites del SAT (200 mil XML / 1 millón de registros de metadata por solicitud), descarga los paquetes XML conservando los ZIP originales y concilia los UUID esperados contra los obtenidos en un reporte de Excel que se puede volver a generar en cualquier momento.

Soy el único desarrollador: requerimientos, diseño, implementación, pruebas y empaquetado en un solo `.exe`.

Puntos destacados: conciliación que distingue faltantes de cancelados sin XML; particionado recursivo por año, mes, día y hora; cuidado de la cuota de solicitudes del SAT retomando folios pendientes; reintentos solo ante fallos transitorios, nunca ante errores de negocio (5002, 5003); un segundo motor en PHP (phpcfdi) como respaldo, sin riesgo de duplicar solicitudes; SQLite en modo WAL; y la contraseña de la FIEL guardada con DPAPI de Windows.

Este extracto incluye el núcleo del sistema y una parte de las pruebas. Se omiten las demás pantallas, documentos internos y todo dato de contribuyentes: los RFC de las pruebas son valores genéricos o ficticios.

---

Curated excerpt of a private codebase, shared for portfolio review. © Daniel Zamudio. All rights reserved.
