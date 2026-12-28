# TrackNet Dispatcher GPS

Aplicación de escritorio para procesar logs con el parser del repositorio,
guardar el resultado en `ResultadosApi/`, enviarlo al API REST y conservar cada
intento y su respuesta en PostgreSQL.

## Requisitos

- Python 3.11 o superior.
- PostgreSQL local accesible desde la máquina.
- Tkinter (incluido en la mayoría de las instalaciones oficiales de Python).

## Instalación

Desde la carpeta del proyecto, en PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edita `.env` y configura `TRACKNET_API_KEY`, la conexión PostgreSQL y
`SFTP_PASSWORD` con las credenciales entregadas por tus administradores.
Configura también `SQLSERVER_SERVER` y `SQLSERVER_DATABASE=TrackMe`; para
`SQLSERVER_SERVER` usa solo el host; configura el puerto en `SQLSERVER_PORT`
(por defecto `1433`). Para autenticación SQL, completa `SQLSERVER_USERNAME` y
`SQLSERVER_PASSWORD`, o déjalos vacíos para usar autenticación de Windows.
Debe estar instalado el
driver ODBC indicado en `SQLSERVER_DRIVER`. No compartas las claves ni las
guardes en el repositorio. Crea la base PostgreSQL antes de
iniciar la aplicación, por ejemplo con `createdb tracknet` o desde `psql`. El
Dispatcher crea las tablas al conectarse; `schema.sql` también contiene el DDL
para una instalación manual.

Al procesar cada posición con `TurnoTeoricoId`, TrackNet consulta
`TrackMe.dbo.TurnoTeorico` y sus relaciones con `DiagramaServicio` y `Linea`.
Envía el `DiagramaServicioId` como `viaje.viaje_id` y `idLinea` como
`viaje.ruta_id`, y `Linea.Descripcion` como `viaje.ruta_nombre`. El `LegajoConductor`
del evento busca `Conductor.Legajo` para crear `conductor_nombre` como
`Apellido Nombre`; `conductor_cedula` se envía como `0000000000`. Si un turno o
conductor indicado en el log no existe en SQL Server, el procesamiento se
detiene y muestra el error en lugar de enviar datos incorrectos.

## Ejecución

```powershell
python main.py
```

La ventana se ajusta inicialmente al 95 % del tamaño de la pantalla; el panel
de logs adapta su ancho al redimensionarla. Usa las barras horizontales de las
tablas si las columnas no caben en la ventana.

El Dashboard lista recursivamente los `.log` de la ruta SFTP configurada.
Selecciona uno o varios archivos (Ctrl/Shift) y pulsa **Iniciar seguimiento**.
Los archivos seleccionados se vigilan en conjunto. Mientras el seguimiento
está activo, puedes actualizar la lista, seleccionar más logs y pulsar
**Agregar seleccionados**; se incorporan al mismo seguimiento.

Para iniciar el seguimiento diario, selecciona un archivo dentro de una carpeta
`YYYYMMDD` y pulsa **Seguimiento diario + envío automático**. El proceso
comienza en esa fecha y procesa carpetas hasta la fecha actual; no incluye
carpetas con fechas futuras. Al cambiar la fecha, amplía automáticamente el
límite e incorpora el nuevo día. Cada vez que inicia el seguimiento diario,
comienza cada `GestorTrackMe_Sistema*.log` desde su última línea completa,
incluso si existe un cursor guardado; así evita cargar el historial anterior.
Durante esa sesión conserva los cursores para continuar leyendo líneas nuevas
y enviar sus posiciones. Déjalo activo para que continúe al cambiar el día;
**Detener** espera a que terminen las solicitudes HTTP que ya estén en curso.
Durante la sesión, los cursores se guardan en PostgreSQL para continuar en cada
sondeo. Si se cierra la aplicación o se detiene y se inicia de nuevo el
seguimiento diario, cada archivo se posiciona otra vez en su última línea
completa. Para procesar el historial desde el inicio de un archivo, detén el
seguimiento, selecciona ese archivo, deja vacío **Línea inicial** (equivale a
línea 1) y pulsa **Reprocesar desde línea**.

Los archivos diarios se procesan concurrentemente: hasta cuatro workers
trabajan en paralelo, cada uno con su propia conexión SFTP. Si hay más de
cuatro archivos, los restantes se atienden en grupos; el orden se conserva
dentro de cada archivo, aunque las posiciones de archivos distintos pueden
enviarse al API al mismo tiempo y no tienen un orden global garantizado. Un
error en un archivo no detiene los demás.

Un rechazo o error definitivo queda guardado en el historial para reintento y
el seguimiento continúa con las demás posiciones; los errores temporales usan
los reintentos configurados. Los registros ya guardados para la misma ruta y
posición no se duplican. Una última línea incompleta se procesa cuando termine
con salto de línea.

En el seguimiento SFTP normal, cuando se agrega un log sin cursor guardado,
TrackNet busca desde el final la última línea completa e inicia allí, sin
recorrer el historial completo. Si ya tiene cursor, reanuda desde allí para no
saltar líneas pendientes. El byte y número de línea procesados se persisten en
PostgreSQL.
Cada posición detectada queda lista para envío manual o automático.
**Enviar posiciones seleccionadas** inicia los POST solo después de que el
usuario lo indique. Usa **Detener** para parar el sondeo.
En **Posiciones procesadas**, selecciona varias filas con Ctrl/Shift (o Ctrl+A)
para enviar solo las posiciones elegidas.
**Activar envío automático** envía las posiciones pendientes y las nuevas que
se detecten, una por una y en el orden en que aparecen; el mismo botón detiene
el modo automático al terminar la solicitud HTTP en curso. Los controles
laterales se pueden recorrer con su barra vertical.
Si el API no confirma una posición después de los reintentos, el envío
automático continúa con las siguientes; el intento fallido queda guardado en
el historial y se puede reenviar con **Reintentar envío seleccionado**.
Cuando termina el intento de envío de una posición, se quita de la lista y los
contadores de detectados y procesados bajan solo por las posiciones enviadas;
las demás permanecen disponibles.

Si el monitor informa que no hay líneas nuevas y el cursor está al final, detén
el seguimiento, selecciona esos logs y usa **Reprocesar desde línea**.
Después de confirmar, reinicia los cursores y comienza a leer desde la línea
indicada, incluida (línea 1 si el campo temporal **Línea inicial** queda vacío).
Esta acción crea registros nuevos para las posiciones leídas y puede permitir
reenvíos; no elimina los registros anteriores. Las líneas anteriores se leen
para restaurar el estado del parser, pero no se vuelven a registrar como
posiciones.
La pestaña **Seguimiento SFTP**, junto a **Posiciones procesadas**, muestra
las últimas 500 líneas completas leídas, su archivo remoto, número y estado.
Con doble clic se ve el contenido completo de la línea.

SFTP no ofrece notificaciones de cambios en este flujo, así que los archivos
seleccionados se consultan cada 3 segundos por defecto. El intervalo se cambia
con `SFTP_POLL_INTERVAL_SECONDS`. La pestaña **Posiciones procesadas** acumula
todas las posiciones detectadas durante el seguimiento actual, no solo la
última. Con doble clic muestra todos los campos JSON de cada posición. Los
errores parciales pueden reintentarse desde el historial.
El seguimiento y la comunicación HTTP ocurren fuera del hilo visual; la
ventana sigue respondiendo.

Los eventos `54` del log alimentan `pasajeros_a_bordo` con
`CantidadPasajeros`. Según la asignación indicada, `PasajerosSuben` se guarda
como `subidas` de la puerta delantera y `PasajerosBajan` como `bajadas` de la
posterior; el log no distingue conteos por puerta, así que esta distribución
es una asignación de aplicación. El campo `paneles` contiene el panel frontal
configurado como una lista; `paneles[0].texto` contiene el nombre multimedia
(`FileName`) del evento 57, asociado a la siguiente posición GPS, o `null`
cuando no existe. La tabla de posiciones muestra ese valor en la columna
**Texto**. Los contadores también se muestran en la tabla de posiciones y,
tras confirmación API, se conservan en columnas locales para auditoría.

El parser existente en este repositorio se llama
`parse_gestor_trackme.py` (con “r” después de `gesto`); no existe un archivo con
el nombre `parse_gesto_trackme.py` indicado en el requerimiento. Se invoca con
`--esquema posiciones`, y el resultado se guarda como
`ResultadosApi/GestorTrackMe_Sistema_1_Terminal_100000104_posiciones.json`.
El `envio_id` se deriva del nombre del log, retirando el sufijo `_index_0`
cuando está presente.

## Payload y confirmación de la API

El POST conserva el sobre `{ "envio_id": ..., "posiciones": [...] }` y los
campos de cada posición, incluyendo `pasajeros_a_bordo`, `puertas` y `paneles`
como lista. Cada posición incluye su propia lista `alertas`. Si no se detecta
una alerta, la lista conserva un objeto con `giro_izquierda: null` y
`giro_derecha: null` para mostrar que esos datos no existen en el log; ese
objeto solo es un marcador de campos ausentes, no un giro detectado. Los
archivos históricos con `paneles` como objeto se normalizan a una lista de un
elemento antes del envío.
Los contadores de subidas y bajadas se transmiten dentro de los objetos de
`puertas`, no como campos adicionales de la posición. Se usa el endpoint
`https://tracktotal.com:8111/api/tracknet/datos`; la aplicación valida el
resultado funcional de forma estricta (`ok` debe ser el booleano `true`) y
además requiere un estado HTTP 2xx. Un HTTP 200 con `ok: false`, ausente o de
otro tipo no cuenta como confirmado.

No se encontró documentación OpenAPI del endpoint y una consulta GET al recurso
responde HTTP 405. El cliente se apoya en el sobre/campos del JSON de
posiciones disponible en el repositorio.
El Dispatcher conserva ese sobre, pero realiza un POST independiente por cada
posición: cada payload contiene el mismo `envio_id` y un arreglo `posiciones`
con un solo elemento. Un rechazo o error de una posición no detiene los envíos
posteriores; las posiciones fallidas quedan disponibles para reintento manual.
Antes de habilitar envíos productivos, confirma con el propietario del API que
ese JSON es el contrato POST vigente. No se envía un payload real durante las
pruebas locales.

Los reintentos automáticos se configuran con `API_RETRIES` y
`API_RETRY_DELAY_SECONDS` (reintenta timeouts/errores de conexión, respuestas
HTTP 408/429/5xx y respuestas no-JSON o sin `ok` booleano). Los rechazos
`ok: false` quedan
registrados y pueden reintentarse manualmente desde el historial. El reintento
solo incluye las posiciones fallidas o confirmadas cuya escritura local quedó
pendiente. Cada intento de una posición reutiliza exactamente su payload y el
mismo `envio_id`; la deduplicación en el servidor depende de que el API respete
ese identificador.

## Configuración

Variables principales en `.env`:

| Variable | Descripción |
| --- | --- |
| `TRACKNET_API_ENDPOINT` | Endpoint POST |
| `TRACKNET_API_KEY` | Valor enviado en el header `X-Api-Key` |
| `API_TIMEOUT_SECONDS` | Timeout HTTP en segundos |
| `API_RETRIES` | Reintentos automáticos adicionales |
| `API_RETRY_DELAY_SECONDS` | Pausa entre intentos |
| `RESULTS_DIR` | Carpeta para el JSON generado |
| `PARSER_PATH` | Ruta al parser existente |
| `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` | Conexión PostgreSQL |
| `PGSSLMODE` | Modo SSL de PostgreSQL |
| `SFTP_HOST`, `SFTP_PORT`, `SFTP_USERNAME`, `SFTP_PASSWORD` | Acceso al servidor SFTP |
| `SFTP_HOST_KEY_SHA256` | Huella SHA-256 del host, si no está en `known_hosts` |
| `SFTP_ROOT` | Ruta remota que contiene los logs y carpetas diarias |
| `SFTP_POLL_INTERVAL_SECONDS` | Intervalo de sondeo en segundos |

La API key y las contraseñas se leen del entorno o `.env`; no se guardan en el
código ni se escriben en los logs. En la primera conexión, TrackNet muestra la
huella SSH del servidor y solicita confirmación. Compárala con la que muestra
WinSCP o con la confirmada por el administrador antes de aceptarla. La clave
aceptada se guarda en `%APPDATA%\TrackNet\sftp_known_hosts`; los cambios de
clave posteriores se rechazan. Para despliegues sin confirmación interactiva,
configura `SFTP_HOST_KEY_SHA256` con una huella verificada. Los eventos de
diagnóstico se escriben en `logs/dispatcher.log`.

## Auditoría

- `dispatcher_runs`: archivo de origen, fechas, conteos, estado y errores.
- `dispatcher_api_attempts`: payload JSONB y respuesta JSON/texto completa por
  intento, índice de posición, endpoint, hora, HTTP, valor `ok` y error. Un
  intento corresponde a un único POST de una posición.
- `dispatcher_positions`: una fila por posición, con cada campo GPS en su
  propia columna; los campos de `viaje` se guardan como `viaje_*`. `puertas` y
  `paneles` se guardan en JSONB; el payload de API requiere `paneles` como
  arreglo.
  Esta tabla solo recibe filas si la API responde HTTP 2xx y `ok` booleano
  `true`.
- `dispatcher_sftp_cursors`: byte, número de línea y estado del parser por log
  remoto seleccionado.
- `dispatcher_sftp_events`: relación idempotente entre una línea de posición
  remota y su registro listo para envío.

El payload y las respuestas de cada intento se conservan para auditoría,
incluidos rechazos y errores. Las posiciones se insertan después de la
confirmación funcional, en una transacción independiente.
Cada posición confirmada se inserta en una transacción independiente y tiene
clave `(processing_id, position_index)`, por lo que los reintentos de
almacenamiento no duplican las filas GPS. El historial marca como `partial`
una ejecución con una mezcla de posiciones confirmadas y fallidas.

## Pruebas

```powershell
python -m unittest discover -s tests -v
```