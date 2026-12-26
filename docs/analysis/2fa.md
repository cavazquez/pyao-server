# Segundo factor para cuentas de juego de PyAO

Estudio del [issue #331](https://github.com/cavazquez/pyao-server/issues/331) · 26 de diciembre de 2026 · Servidor `daaf4e2` y cliente Godot `4c0e825`.

**Decisión propuesta — viable con condiciones.** Empezar con contraseña y códigos temporales
TOTP de una aplicación autenticadora. Ofrecerlo a los jugadores y exigirlo para toda cuenta con
`is_gm=1`, incluida la administración. El despliegue depende de transporte cifrado con identidad
verificada, custodia de claves fuera de Redis, una recuperación ensayada y pruebas con dos
clientes. Este estudio deja las cuentas, el protocolo y las distribuciones sin cambios.

El riesgo principal es que una recuperación, una restauración o una conexión alternativa
conceda acceso con la sola contraseña. El costo esperado más visible para el jugador es
buscar el código. La verificación local medida tardó menos de 0,005 ms en el percentil 95.
El almacenamiento durable y una ida y vuelta de red adicional importan más para la latencia.

## Qué existe y dónde intervenir

| Recorrido actual comprobado | Cambio propuesto |
| --- | --- |
| [Alta](../../src/command_handlers/create_account_handler.py) con correo, hash y personaje. La cuenta nace [sin permisos GM](../../src/repositories/account_creation.py). El [ingreso automático](../../src/command_handlers/create_account_finalization_handler.py) reutiliza [TaskLogin](../../src/tasks/player/task_login.py). | Centralizar ambos ingresos en la misma decisión de política. Ofrecer activar 2FA en Seguridad tras el alta normal. Requerir inscripción verificada antes de promover una cuenta a GM. |
| [Login](../../src/command_handlers/login_handler.py) aplica [límites](../../src/security/auth_limits.py), [autenticación y admisión](../../src/services/player/authentication_service.py) y [verificación Argon2id](../../src/utils/password_utils.py). Comprueba mapa y [reserva Redis](../../src/security/session_lease.py) por cuenta. Luego configura sesión, [envía Logged](../../src/command_handlers/login_initialization_handler.py), incorpora al jugador y llama a `mark_authenticated`. | Intercalar el desafío después de verificar contraseña y admisión, antes de reservar la sesión. Retrasar sólo `mark_authenticated` dejaría al cliente entrar al juego. Reservar y completar una única vez tras validar todos los factores. |
| [Cambio de contraseña](../../src/tasks/task_change_password.py) exige sesión y capacidad `PASSWORD_CHANGE`. El [servicio](../../src/services/password_change.py) verifica la clave actual y realiza un reemplazo condicional con recibo. | Exigir un código fresco para el cambio en cuentas protegidas. Conservar la consulta idempotente del resultado sin volver a consumir un código. Revocar las sesiones al cambiar la clave. |
| En el flujo revisado no hay recuperación autónoma de contraseña. La [validación del correo](../../src/command_handlers/create_account_validation_handler.py) comprueba el formato básico. [`/APASS`](../../src/services/classic_chat/admin_accounts.py) copia un hash entre cuentas y revoca sesiones. | Mantener el correo como dato sin verificar. Impedir la copia hacia o desde cuentas protegidas o privilegiadas. Ninguna operación de GM puede desactivar 2FA, leer semillas o validar la identidad basándose en ese correo. |
| [El chat administrativo](../../src/services/classic_chat/service.py) consulta `is_gm`. El [repositorio](../../src/repositories/account_repository.py) puede cambiar el rol. | Exigir rol vigente y sesión con segundo factor para privilegios. Invalidar sesiones y desafíos ante cualquier cambio de rol. Antes de exigir la política, inscribir a los GM actuales por un procedimiento supervisado por el operador. Un GM pendiente queda fuera del mundo. |

## Alternativas para servidores autohospedados

| Opción | Beneficio y experiencia | Dependencias, costo y decisión |
| --- | --- | --- |
| TOTP | Funciona con el teléfono desconectado. El usuario transcribe seis cifras. Persiste el riesgo de suplantación en tiempo real. | Sin facturación por envío. Exige reloj sincronizado, cifrado de semillas y asistencia ante pérdida. Primera opción por cobertura de plataformas. |
| Passkeys con WebAuthn y verificación de usuario | Resistencia a la suplantación por vinculación al dominio. El servidor conserva la clave pública, identificador y metadatos de la credencial. | Exige dominio estable, HTTPS, validar origen, desafío y RP ID. En web se puede evaluar el puente JavaScript de Godot. Escritorio requiere integración por plataforma o navegador externo con retorno seguro. Mayor costo de soporte para servidores por IP o dominio variable. Segunda fase, priorizando GM. |
| Correo, SMS o aprobación por notificación | Pueden resultar familiares. El correo puede compartir contraseña y los SMS dependen del control del número. | Correo verificado y entregabilidad, o proveedor telefónico con costos y privacidad, o aplicación y servicio de notificaciones. Descartados como factor y como recuperación automática. |

La evaluación sigue la [comparación de métodos y recuperación de OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Multifactor_Authentication_Cheat_Sheet.html),
las [limitaciones de OTP indicadas por NIST](https://pages.nist.gov/800-63-4/sp800-63b.html)
y los [requisitos de origen de WebAuthn](https://cheatsheetseries.owasp.org/cheatsheets/Passkey_Security_Cheat_Sheet.html).
[JavaScriptBridge de Godot](https://docs.godotengine.org/en/stable/classes/class_javascriptbridge.html)
sólo está disponible en exportaciones web. Si el operador exige resistencia a la suplantación,
deberá priorizar WebAuthn antes de habilitar cuentas administrativas remotas.

## Del transporte a la sesión

1. **Conexión segura.** Exigir TLS directo con certificado y nombre válidos para TCP. En navegador,
   exigir HTTPS y [WSS binario](../../src/network/websocket_transport.py) con orígenes explícitos.
   El proxy TLS sólo puede entregar el flujo a un puerto dedicado en loopback. En el despliegue
   protegido, deshabilitar el ingreso plano para todas las cuentas antes de recibir credenciales.
   Nunca reintentar en texto plano. Conservar el límite inicial de 30 s de [configuración](../../config/server.toml).
2. **Contraseña válida.** Capturar el identificador interno, la versión de credenciales y el rol que
   corresponden a la contraseña verificada. Leer la política del servidor en ambos caminos de login.
   Una cuenta común sin factor pasa a la reserva habitual. Para una protegida, guardar únicamente
   en memoria de esa conexión un desafío aleatorio de 128 bits, propósito, identificador, versión,
   vencimiento monotónico e intentos. Descartar la contraseña. Mantener vacíos los datos de sesión
   del personaje y `is_authenticated=false`.
3. **Segundo factor pendiente.** En [el servidor](../../src/server.py), extender la validación por
   estado y el plazo de recepción. Dar 120 s desde el desafío, sin renovarlo al reintentar o enviar
   `PING`. Admitir sólo respuesta, cancelación, `PING` y `QUIT`. Bloquear un segundo login, alta,
   dados, chat, capacidades y acciones de mundo, incluso si llegaron en el mismo lote. Limitar el
   número global de conexiones pendientes. Cancelación, desconexión, reinicio o vencimiento
   descartan el desafío. Una reconexión empieza desde cero.
4. **Verificación y reserva.** Volver a comprobar identidad, versión, rol, admisión y bloqueos.
   Consumir el paso TOTP y adquirir `session:{user_id}:owner` de forma condicional en la misma
   transacción. Extender [ClientConnection](../../src/network/client_connection.py) para adoptar
   esa reserva sin adquirirla dos veces. Conservar su token privado, renovación y TTL de 90 s.
   Esperar durabilidad y comprobar propiedad y versión antes de publicar. Si hay conflicto, error
   o desconexión, conservar el consumo confirmado, liberar sólo la reserva propia y cerrar.
   La recuperación sigue el circuito restringido descrito más abajo.
5. **Ingreso completo.** Recién entonces ejecutar `_complete_login`, enviar `Logged`, estadísticas,
   posición e inventario y hacer visible al jugador. Un segundo cliente pendiente jamás ocupa
   el lugar del titular ni interrumpe su sesión por el mero hecho de conocer la contraseña.

### Contrato de red propuesto

El [contrato](../../src/network/protocol/contract.json) y sus [casos de prueba](../../src/network/protocol/fixtures.json)
coinciden byte por byte con los del directorio `protocol/` del cliente revisado. Versionar ambos
juntos y asignar identificadores libres en ese contrato. Mantener el formato binario común
con enteros little-endian y cadenas `str16` de longitud en bytes. La [negociación de capacidades](../../src/tasks/task_capabilities.py)
actual se ejecuta **después** de `Logged`. Usar mensajes previos explícitos y versionados.
Un cliente sin soporte recibe un error de actualización y se cierra la conexión si el factor es obligatorio.

| Mensaje nuevo | Dirección y campos mínimos |
| --- | --- |
| `AUTH_CHALLENGE` | Servidor a cliente. Versión, ID aleatorio de 16 bytes, propósito, métodos habilitados y segundos restantes. |
| `AUTH_PROOF` | Cliente a servidor. Versión, ID, método y código ASCII, exactamente 6 dígitos para TOTP o 32 caracteres hexadecimales para respaldo. Sin nombre de cuenta. |
| `AUTH_CANCEL` | Cliente a servidor. Versión e ID. |
| `AUTH_RESULT` | Servidor a cliente. Estado acotado, reintento permitido y espera. Nunca incluir el valor recibido. El éxito del desafío por sí solo no cambia de escena. |
| `FACTOR_BEGIN`, `FACTOR_SETUP`, `FACTOR_CONFIRM` y `FACTOR_BACKUP` | Gestión autenticada o reinscripción restringida. Operación e ID, datos de configuración, prueba y emisión única de respaldos. El QR y la clave se muestran sólo durante el alta del factor. |

Validar longitud, versión, estado y propósito antes de procesar. Limitar los mensajes al máximo
actual de 4096 bytes. Rechazar campos sobrantes. Probar fragmentación y concatenación en
ambos transportes. Los errores iniciales deben conservar el mismo mensaje para cuenta
inexistente y contraseña incorrecta. Tras validar la contraseña se puede indicar código inválido,
tiempo agotado o demora para reintentar, sin revelar cuál de los controles internos falló.

## Alta del factor, pérdida del teléfono y revocación

- **Inscripción voluntaria.** Tras revalidar la contraseña en Seguridad, generar una semilla
  aleatoria independiente de 20 bytes. Mantenerla pendiente por hasta cinco minutos, ligada a
  la operación y conexión. Mostrar el emisor con nombre del servidor y la cuenta, QR local de
  la URI `otpauth` y clave Base32 para entrada manual. Exigir un primer código correcto y marcar
  su paso como consumido. El cierre antes de confirmar descarta el alta. Para GM existentes,
  verificar la identidad con el operador por un canal previamente acordado y requerir además
  autorización de inscripción de un uso, con vencimiento. La contraseña sola nunca habilita
  el primer registro de un administrador.
- **Respaldo.** Generar diez códigos aleatorios independientes de 128 bits. Mostrar una vez al
  confirmar y pedir que se guarden por separado del teléfono. Almacenar sólo verificadores
  Argon2id con sal por código e identificador público para elegir un único verificador.
  Transmitir ese identificador aparte del código aleatorio. Usar el grupo acotado de
  [trabajadores de contraseñas](../../src/security/password_executor.py). Si la conexión se corta
  tras confirmar, la app ya funciona y permite regenerar el lote completo invalidando el anterior.
- **Pérdida.** Contraseña y un respaldo válido permiten únicamente reinscribir el factor.
  Consumir el respaldo, invalidar el dispositivo y revocar sesiones en una transacción durable.
  Marcar `recovery_required` hasta confirmar otra semilla y rotar el lote. Si se interrumpe,
  exigir otro respaldo. Para GM se agrega la verificación del operador. Sin respaldos ni
  dispositivo, o si también falta la contraseña, mantener la cuenta bloqueada hasta verificación
  independiente documentada. Si no existe evidencia previa suficiente, denegar la recuperación.
  Nunca aceptar acceso por correo, datos del personaje o una decisión unilateral de un GM.
- **Cambio y baja.** Pedir contraseña y un TOTP nuevo, ligado a la acción y consumido al
  autorizarla. Conservar el factor vigente hasta confirmar el reemplazo. Impedir la baja a GM.
  Tras una modificación de credenciales o permisos incrementar la versión, invalidar desafíos,
  retirar la reserva y desconectar sesiones. En varios procesos, propagar la revocación y
  verificar la versión antes de operaciones sensibles y al renovar la reserva. Exigir un login
  completo posterior. Registrar y comunicar al titular cada cambio por un canal verificado
  cuando exista, además del historial dentro de Seguridad.

### Persistencia y controles

- Mantener `account:{username}:data` y sumar una versión de credenciales y estado explícito del
  factor. Migrar las cuentas existentes de forma idempotente. Vincular `auth:{user_id}:factor`
  a esa versión con estado, algoritmo, semilla cifrada, identificador de clave, nonce, último paso
  aceptado y verificadores de respaldo pendientes. Ante datos faltantes o versiones incompatibles
  bloquear la cuenta protegida. Rechazar arranques con un esquema anterior tras la migración.
- Incorporar una dependencia fijada y auditada de `cryptography` para [TOTP y aprovisionamiento](https://cryptography.io/en/stable/hazmat/primitives/twofactor/)
  y [cifrado autenticado AES-GCM](https://cryptography.io/en/stable/hazmat/primitives/aead/).
  Autenticar también servidor, usuario, versión del factor y propósito. Usar un nonce de 96 bits
  único por clave. Leer las claves maestras versionadas desde un secreto del servicio con
  permisos mínimos, separado de Redis, del Snap y del repositorio. Rotar volviendo a cifrar
  progresivamente y conservar las claves necesarias para restauraciones autorizadas. Verificar
  disponibilidad de paquetes en Python 3.14, incluida la variante sin GIL y ARM64.
- Aplicar [RFC 6238](https://datatracker.ietf.org/doc/html/rfc6238) con pasos de 30 s y reloj UTC
  sincronizado. Probar interoperabilidad del perfil de seis dígitos con aplicaciones reales.
  Tolerar hasta un paso anterior o posterior y exigir un paso estrictamente mayor al registrado,
  incluso tras una reconexión. Una deriva mayor requiere corregir el reloj. Para operaciones
  consecutivas indicar que se debe esperar el siguiente código.
- Conservar los límites actuales por conexión, cuenta e IP durante la contraseña. Para TOTP y
  respaldos, proponer tres intentos por desafío y presupuestos adicionales compartidos en Redis
  de cinco por cuenta y treinta por origen en cinco minutos, con TTL y memoria acotada. Contar
  antes de verificar, también entre reconexiones. Limitar por origen real sólo si el proxy es de
  confianza. Evitar bloqueos indefinidos y revisar falsos positivos bajo NAT.
- Aplicar [transacciones condicionales de Redis](https://redis.io/docs/latest/develop/using-commands/transactions/)
  sobre estado de cuenta, factor, versión y reserva. Volver a leer ante conflicto con reintentos
  limitados. Confirmar con [la barrera AOF](../../src/utils/durability.py) antes de anunciar éxito.
  Una respuesta perdida no habilita reutilizar el código ni repetir una mutación a ciegas.
- Cifrar las copias de Redis y custodiar las claves de recuperación por separado. En un reinicio
  normal conservar consumos durables y descartar desafíos. Restaurar una copia antigua fuera de
  servicio, revocar sesiones y respaldos y cotejar con un registro externo de cambios de seguridad
  sin secretos. Una copia antigua podría revivir factores revocados o quitar protecciones recientes.
  Ante dudas sobre la vigencia, bloquear las cuentas afectadas y exigir reinscripción supervisada
  antes de reabrir. Si se perdió la clave, nunca convertir un error de descifrado en ingreso libre.
- Auditar resultado, hora, tipo de operación e ID interno. Excluir contraseñas, correos, códigos,
  QR, semillas, tokens y cuerpos de paquetes de logs, volcados, recibos y métricas. Retirar el
  registro actual del correo en el alta y distinguir en logs la primera validación del login completo.

## Integración en Godot

Cambiar `screens/login_screen.gd` y `screens/character_creation_screen.gd` para compartir un
panel de desafío. Hoy `ErrorMsg` cierra el login y `Logged` dispara la transición. Procesar los
reintentos dentro del panel. Actualizar `engine/autoload/game_protocol.gd`,
`engine/autoload/client_interface.gd` y `network/packet_framer.gd`. El tiempo de conexión de
10 s del cliente es distinto del plazo para introducir el código.

| Entorno | Integración y comprobación exigida |
| --- | --- |
| Linux y Snap | TLS con CA del sistema o archivo elegido accesible bajo confinamiento. Probar instalación limpia, rechazo de CA inaccesible, teclado y QR a distintas escalas. |
| Windows | Usar el preset actual Windows Desktop. Probar certificado, escalado y navegación sin ratón. Una eventual versión de Microsoft Store necesita repetir el ensayo dentro del paquete. No hay preset específico de Store en el cliente revisado. |
| macOS | Probar la exportación real con pantalla Retina, foco al volver desde la app autenticadora, teclado y certificado inválido. |
| Web | WSS obligatorio con confianza del navegador. Probar origen rechazado, pestaña en segundo plano, expiración y recarga. Excluir secretos de `common/web_preferences.gd`, almacenamiento local, URL y caché. |

Generar el QR localmente con una biblioteca revisada o una matriz compacta enviada por el servidor.
Evitar servicios remotos y archivos temporales. Ofrecer la clave manual sin depender de cámara,
un campo accesible que conserve ceros iniciales, pegado explícito, foco visible, lector de pantalla,
tiempo restante en texto y Cancelar. Limpiar el formulario y liberar la textura al salir. Excluir
datos de factor de perfiles, historial de chat, capturas automáticas y registros de pruebas.
La evaluación de plataformas es de diseño y lectura de código. Faltan los ensayos de interfaz.

## Costo técnico medido y criterio de aceptación

Ensayo local aislado en Linux x86-64, Ryzen 5 9600X, con `perf_counter_ns` y percentiles por
rango superior. Datos sintéticos, un cliente sin contención y sin modificar las dependencias del juego.

| Medición parcial | Muestras válidas | p50 | p95 | p99 |
| --- | ---: | ---: | ---: | ---: |
| Descifrar semilla y verificar código del paso actual | 10.000 | 3,015 µs | 4,409 µs | 5,760 µs |
| Leer estado, consumir un paso y esperar persistencia local | 200 | 2,216 ms | 2,535 ms | 3,381 ms |

Para reproducir el primer ensayo, usar Python 3.14.4 y `cryptography` 46.0.5. Preparar una única
semilla aleatoria de 20 bytes cifrada con AES-GCM de 256 bits y un código válido de seis dígitos
para tiempo Unix fijo 1800000000. Cronometrar descifrado, creación de TOTP con SHA-1 y período
30 s y `verify`. Descartar 100 iteraciones de calentamiento. La reutilización de datos sintéticos
aísla el costo de la biblioteca y excluye el control de consumo.

Para el segundo, usar Python 3.14.0 sin GIL, cliente Redis 8.2.0, [RedisSandbox](../../src/operations/redis_sandbox.py)
descartable en Docker por loopback y Redis 8.10.2 con [appendfsync always](../../redis/redis.conf).
Preparar fuera de cada medición un hash distinto con paso, versión y 64 bytes ficticios.
Cronometrar `WATCH`, `HGETALL`, `MULTI`, `HSET` del nuevo paso, `EXEC` y `require_durable`.
Descartar las primeras 20 repeticiones. El contenedor y volumen de prueba se retiraron al terminar.

**Estimación para un login exitoso** con TOTP ya activo y sin reintento — una ida y vuelta
adicional más lectura de política, validación y confirmación durable. Con un viaje de red de
40 ms y unos 3 ms de procesamiento adicional se presupuestarían unos 43 ms extra. Es una
hipótesis para planificar. Las mediciones parciales excluyen interfaz, red del jugador, verificación
de pasos adyacentes, contención, reserva conjunta, controles adicionales y recuperación con Argon2id.

En la implementación, extender `measure_login` de `screens/game_screen.gd` para marcar envío
del login, panel visible, envío de cada respuesta y recepción de `Logged`. Usar un reloj monotónico
local. Restar del total sólo la suma de intervalos entre panel visible y envío de respuesta y
reportarla aparte como tiempo humano. Medir en el servidor verificación, espera de Redis y
reserva sin mezclar relojes. Comparar con y sin factor mediante [el benchmark](../../tools/benchmark.py),
que usa también un `PING` tras las primeras estadísticas para confirmar el fin del ingreso.
Ejecutar 100 ingresos por variante y transporte, publicando p50, p95, p99 y errores. Objetivo
propuesto para el incremento p95 en reposo con Redis local y respuesta automática al primer
intento, un viaje de red más 20 ms. Confirmar que una pausa humana de 10 s no infla esa métrica.

## Pruebas propuestas para la fase de implementación

| Caso reproducible en entorno descartable | Resultado esperado |
| --- | --- |
| Fijar reloj y probar pasos −2, −1, 0, +1, +2 con cuentas independientes. Repetir el paso aceptado tras reconectar. | Sólo la ventana de ±1 es válida. Un paso consumido o anterior queda rechazado. |
| Avanzar el reloj monotónico a 121 s, cancelar, reiniciar y enviar el ID anterior en otra conexión. | Ningún desafío vencido o ajeno permite entrar. No hay jugador ni reserva pendiente. |
| Enviar tres respuestas inválidas y reabrir conexiones hasta consumir el presupuesto de cuenta. Avanzar cinco minutos. | Termina el desafío, persiste el límite compartido y se recupera el acceso al caducar la ventana. |
| Sincronizar dos clientes con una barrera. Presentar el mismo TOTP a la vez y repetir con un único respaldo. | Un consumo por prueba. Como máximo una sesión y un jugador con TOTP. Un solo proceso de reinscripción sin acceso al mundo con respaldo. |
| Intercalar alta, acciones de mundo y capacidades durante el desafío. Dividir y concatenar tramas en TLS y WSS. | Sólo se aceptan mensajes de la fase correcta. Cero `Logged`, estadísticas, chat o apariciones antes del éxito. |
| Cambiar contraseña, rol o bloqueo durante el desafío. Simular caída tras `EXEC` o fallo de AOF y restaurar una copia anterior. | Cero acceso con versión anterior, consumos ambiguos o respaldo restaurado. Sesión previa revocada y fallo seguro ante clave ausente. |
| Recorrer alta, cambio, pérdida y baja con secretos sintéticos identificables. Revisar logs, preferencias y recibos. | Un GM no puede quedar sin factor. No quedan secretos en esos destinos. |

## Trabajo posterior propuesto

Estimación en jornadas de una persona, incluyendo pruebas unitarias de cada cambio. Son
propuestas de issues para una fase posterior. La estimación excluye publicar en tiendas y
desarrollar passkeys.

| Orden | Repositorio y entrega verificable | Jornadas |
| --- | --- | ---: |
| 1 | Servidor. Definir política y migración idempotente con bloqueo de GM pendientes. | 2–3 |
| 2 | Servidor. Versionar contrato, mensajes, límites y vectores de prueba. | 1–2 |
| 3 | Servidor. Cifrar semillas y ensayar rotación y restauración en Redis aislado. | 2–4 |
| 4 | Servidor. Incorporar estado previo al login en alta, TCP con TLS y WSS. | 2–3 |
| 5 | Servidor. Validar TOTP, limitar reintentos y consumir el paso junto con la reserva. | 2–4 |
| 6 | Servidor. Confirmar inscripción, sustitución y baja con reautenticación. | 2–3 |
| 7 | Servidor. Emitir respaldos y probar reinscripción tras pérdida. | 2–3 |
| 8 | Servidor. Revocar sesiones ante cambios de clave o rol y restringir `/APASS`. | 1–2 |
| 9 | Cliente. Sincronizar contrato y validar la lectura de mensajes nuevos. | 1–2 |
| 10 | Cliente. Compartir panel de desafío y cancelación entre alta e ingreso. | 2–3 |
| 11 | Cliente. Implementar Seguridad, QR, clave manual y respaldo sin persistir secretos. | 3–5 |
| 12 | Ambos. Ejecutar las pruebas de concurrencia, fallos de almacenamiento y recuperación. | 2–3 |
| 13 | Cliente. Verificar accesibilidad y privacidad en Linux/Snap, Windows, macOS y web. | 2–4 |
| 14 | Ambos. Instrumentar y comparar latencias automáticas y humanas en TLS y WSS. | 1–2 |

**Total orientativo de 25 a 43 jornadas.** Tras acordar el contrato, el cliente puede avanzar
en paralelo. Antes de abrir el piloto deben pasar las pruebas de revocación, restauración y
concurrencia. Posponer la activación si el operador carece de custodia de claves o de un proceso
de recuperación verificable.
