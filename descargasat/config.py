"""Constantes de configuración de la aplicación."""

# Límites del web service del SAT (Descarga Masiva v1.5)
LIMITE_XML = 200_000
LIMITE_METADATA = 1_000_000

# Rendimiento / concurrencia
LOTE_INSERCION = 5_000
BUSY_TIMEOUT_MS = 5_000
HILOS_DESCARGA = 4
ESPERA_VERIFICACION_S = 30

# El SAT pide no saturar el servicio con consultas repetidas: la espera entre
# verificaciones crece con el tiempo que lleva la solicitud. Tabla de
# (segundos transcurridos, espera a aplicar); pasado el último tramo se usa
# ESPERA_VERIFICACION_MAX_S. Una solicitud de 3 h pasa de ~360 consultas a ~50.
ESCALA_VERIFICACION = ((120, 30), (600, 60), (1800, 120))
ESPERA_VERIFICACION_MAX_S = 300

# Reintentos ante fallos de red transitorios (no aplican a errores de negocio del SAT)
REINTENTOS_MAX = 4          # intentos adicionales antes de rendirse
REINTENTO_ESPERA_S = 15     # espera base; se multiplica por el número de intento (backoff lineal)

# Horas durante las cuales vale la pena retomar un folio ya aceptado por el SAT en
# vez de gastar otra solicitud de la cuota. El SAT conserva los paquetes ~72 h.
REUSO_FOLIO_H = 72

# Nombre del servicio bajo el cual keyring guarda las contraseñas de las FIEL
KEYRING_SERVICIO = "DescargaSAT/FIEL"
