# ADR 0009 — Modelo de acceso a Zona 3: dispositivo, persona y consulta

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Afecta a:** `portal-zona3`, módulos `auth`, `audit`, `policy`; `infrastructure/nginx`

## Contexto

Zona 3 es **la única superficie expuesta** del sistema y a la vez la que habla con el
laboratorio. Es donde el perito valida y firma, es decir, donde se produce la única
escritura con efecto jurídico de todo el laboratorio.

Lo que hay hoy no está mal, pero está incompleto y sin modelo escrito:

- MFA por **TOTP** ([`auth-service`](../../services/core/auth-service/app/main.py)).
- VPN, WAF y TLS mencionados en la documentación de zonas, sin decidir qué hace cada uno.
- `MAX_CONCURRENT_SESSIONS = 3` **declarado y nunca usado**.
- La auditoría registra acciones del perito, pero **no registra desde qué dispositivo**.
- No existe registro de dispositivos: nadie puede responder "¿cuántos equipos tiene
  activos este usuario?".
- Se incorporan **abogados internos** como usuarios, y no hay rol para ellos.

Y hay una pregunta mal planteada que conviene enterrar antes de decidir: *"¿VPN u otra
cosa?"*. Una VPN es **transporte**. Te da acceso a la red y a partir de ahí el atacante
está dentro del segmento. No dice quién eres en cada petición ni si el equipo desde el
que te conectas merece confianza. Tratarla como la barrera de seguridad es el error.

## Decisión

Cinco capas independientes. Ninguna es suficiente sola, y ninguna capa protege contra el
fallo de sí misma — por eso son cinco y no una.

### Capa 0 — Puesto de trabajo gestionado

El acceso se hace desde estaciones administradas por la organización: cifrado de disco,
EDR, sin almacenamiento extraíble, parcheadas. **No hay acceso desde equipo personal.**

Un perito consultando resultados periciales desde su portátil particular es difícil de
defender en contrainterrogatorio, y ninguna capa posterior arregla eso.

### Capa 1 — WireGuard: el túnel autentica el EQUIPO, no a la persona

**El portal no es alcanzable desde internet.** Punto. El túnel no es la barrera de
seguridad: es lo que reduce la superficie a cero para todo el que no esté dentro.

WireGuard y no OpenVPN/IPsec: unas 4.000 líneas auditables y criptografía moderna sin
negociación de cifrados heredados. En un sistema que hay que poder explicar ante un juez,
que el componente se lea entero vale por sí mismo.

**No existe "contraseña de VPN".** En el alta del equipo se genera un par de claves cuya
privada queda respaldada por TPM o en la ranura PIV del token físico, y su pública se
registra en el gateway. El túnel lo levanta el servicio del sistema **antes** de que el
usuario abra la aplicación.

El orden es parte de la decisión: **el túnel sube antes del ingreso, nunca después**. Si
el ingreso ocurriera primero, el portal tendría que ser alcanzable desde internet para
atenderlo, y se pierde el motivo entero de tener túnel.

Consecuencia buscada: el usuario teclea **un solo ingreso** — usuario, contraseña y toque
de llave. No es una concesión a la comodidad; es que la autenticación de máquina y la de
persona son preguntas distintas y se responden por separado.

### Capa 2 — mTLS en nginx

Certificado de cliente por dispositivo, verificado con `ssl_verify_client on`. nginx ya
termina TLS, así que **no se añade ningún componente nuevo** — que en on-premise y
air-gap es un criterio de peso.

Ata la sesión a un equipo concreto en la capa de aplicación, de forma independiente de la
capa 1. Un token robado no sirve desde otra máquina.

### Capa 3 — WebAuthn/FIDO2 sustituye a TOTP

**TOTP es phishable.** Quien ponga un proxy delante del ingreso captura el código y lo usa
dentro de su ventana de validez. Con `valid_window=1` esa ventana son ~90 segundos, y
además hoy el mismo código puede reutilizarse dentro de ella.

WebAuthn ata la credencial al origen criptográficamente: **el phishing deja de funcionar
por construcción**, no por atención del usuario. Para un sistema donde entrar habilita a
firmar conclusiones periciales, la diferencia es de categoría, no de grado.

Una YubiKey 5 cubre las capas 2 y 3 con un solo dispositivo: PIV para el certificado de
cliente, FIDO2 para la credencial WebAuthn.

TOTP se conserva **solo** como método de respaldo para recuperación, con procedimiento
presencial y registro en el log. No como método ordinario.

### Capa 4 — Reautenticación para firmar

Entrar al portal y **validar una alerta** no pueden costar lo mismo. `validarAlerta` pide
un toque nuevo de la llave.

Así la firma queda atada a una presencia física verificada **en ese momento**, y no a una
sesión abierta cuarenta minutos antes en un equipo que quedó desbloqueado.

## Registro de dispositivos

Todo dispositivo está **dado de alta explícitamente** y atado a un usuario. Colección
`dispositivos`, que se diseña en detalle en `docs/modelo-datos.md` (Bloque 5):

| Campo | Para qué |
|---|---|
| `usuario_id` | Dueño del dispositivo |
| `dispositivo_id` | Huella del certificado de cliente / clave pública WireGuard |
| `alias` | Nombre legible: "portátil laboratorio 03" |
| `alta_en`, `alta_por` | Quién autorizó el alta y cuándo |
| `ultimo_visto`, `ultima_ip` | Detección de equipos abandonados |
| `estado` | `activo` \| `revocado` |
| `baja_en`, `baja_por`, `motivo` | La baja también es un acto auditado |

Reglas:

- **Tope de dispositivos activos por usuario**, configurable, por defecto **2**. Superarlo
  no da un error genérico: exige dar de baja uno.
- **Toda sesión queda atada a un `dispositivo_id`**, y el claim viaja en el token.
- **`MAX_CONCURRENT_SESSIONS` pasa a usarse de verdad.** Sesión y dispositivo son cosas
  distintas: el dispositivo es un alta de larga vida, la sesión es transitoria. Se limitan
  las dos.
- **La baja es obligatoria y ejecutable.** Cuando alguien deja el equipo o lo pierde, se
  revoca la clave del dispositivo, no solo el usuario — si no, el portátil perdido sigue
  siendo un equipo de confianza dentro de la red. Es lo que más se olvida, así que va con
  procedimiento escrito y comando propio.
- El usuario **ve sus propios dispositivos activos** en el portal. Un equipo que él no
  reconoce es la señal más temprana de compromiso, y el único que puede darla es él.

## Auditoría: también se registra lo que se consulta

En un laboratorio forense, **quién miró qué es parte de la cadena de custodia**, no
telemetría de producto. Si mañana se cuestiona una filtración, el registro tiene que poder
responderlo.

- **Se auditan las lecturas, no solo las escrituras.** Listar casos, abrir alertas,
  consultar el grafo. El portal ya lo hace parcialmente (`LIST_CASES`, `VIEW_ALERTS`,
  `VIEW_GRAPH`); se completa y se hace obligatorio.
- **Todo evento lleva `dispositivo_id`** además de actor y rol. Sin él, "el usuario X
  consultó el caso Y" no dice desde dónde, que es justo lo que hace falta cuando el
  usuario niega haberlo hecho.
- **Se auditan los accesos denegados** con el mismo detalle que los concedidos. Diez
  intentos rechazados contra expedientes ajenos es la señal, y solo existe si se registra.
- **Se registra la referencia, nunca el contenido.** Se anota *qué* alerta se consultó, no
  el texto de la alerta. Volcar el contenido al log duplicaría evidencia en un almacén
  distinto, con otro control de acceso y otro ciclo de retención — y crearía una segunda
  copia de la prueba que habría que custodiar aparte.
- El log es **append-only y encadenado por hash**, como ya valida `make audit-verify`.

## Roles

Los abogados son **internos**, así que entran por el mismo modelo de dispositivo y
credencial. Se añade el rol `abogado` con una capacidad menos, y es la que importa:

| Rol | Consulta | **Valida y firma** |
|---|---|---|
| `perito_senior` | Sí | **Sí** |
| `supervisor` | Sí | **Sí** |
| `perito_junior` | Sí | No |
| `auditor` | Sí | No |
| `abogado` | Sí | **No** |

**La firma pericial es del perito.** El abogado consulta y construye la estrategia
jurídica; no convierte una alerta en hallazgo. Es la regla de human-in-the-loop aplicada a
quién es ese humano: no basta con que haya una persona, tiene que ser la persona con
competencia técnica para sostener el dictamen.

## Alternativas descartadas

**ZTNA comercial (Cloudflare Access, Zscaler y similares).** Buenos productos, y resuelven
esto de fábrica. Descartados porque meten a un tercero en el camino de datos periciales y
dependen de su nube. En un laboratorio cuyo argumento central es el aislamiento, eso se
descarta solo.

**Un proxy de identidad adicional (Pomerium, Teleport, oauth2-proxy).** Aportan cuando hay
muchas aplicaciones heterogéneas que proteger. Aquí hay una, y nginx más el módulo `auth`
ya cubren el trabajo. Un componente más en air-gap es coste operativo permanente:
certificados, actualizaciones, sellado, respaldo.

**La VPN como única barrera.** Es lo que se hace por defecto y es insuficiente: da acceso
de red, no autorización por petición, y no dice nada del equipo ni de la persona en cada
consulta.

**Solo TOTP, sin WebAuthn.** Más barato —ya está implementado y no exige comprar tokens—
pero deja en pie el phishing contra la puerta que habilita a firmar. El coste de las
llaves físicas es despreciable frente a un dictamen impugnado.

**Sin túnel, publicando el portal con WAF y mTLS.** Defendible sobre el papel: mTLS ya
filtra a quien no tiene certificado. Se descarta porque deja el portal descubierto ante
cualquier fallo de implementación en TLS o en nginx, y aquí el coste de equivocarse es
evidencia de casos de corrupción.

## Consecuencias

- **Un solo ingreso para el usuario**, con dos barreras independientes debajo. La
  usabilidad mejora *y* la seguridad también, que no es lo habitual.
- El sistema puede responder **"¿cuántos equipos tiene activos este usuario y desde cuál
  consultó qué?"**, que hoy no puede.
- **Aparece gestión de ciclo de vida de dispositivos**: alta, inventario, baja, y el
  procedimiento humano alrededor. Es trabajo real y recurrente, no una función.
- **Hay que comprar llaves físicas** y tener repuestos, más un procedimiento de
  recuperación presencial para cuando alguien pierda la suya. Ese procedimiento es la
  puerta trasera más probable del sistema: se diseña con dos personas, nunca una.
- **Más volumen de auditoría**, porque se registran también las lecturas. Hay que
  dimensionar retención y almacenamiento WORM en consecuencia.
- **Reautenticar para firmar añade fricción justo en la acción más frecuente del perito.**
  Es deliberado y hay que sostenerlo cuando se pida quitarlo.
- El módulo `policy` gana un cliente claro: estas reglas de rol y dispositivo son
  exactamente lo que le toca decidir, en vez de estar repartidas por los handlers.

## Pendiente de confirmación jurídica

La validación del perito es hoy **una entrada en el log**: "el usuario X pulsó validar".
Eso acredita que alguien con su sesión lo hizo — no que fuera él, y no impide que lo
niegue después.

En Colombia, la Ley 527 de 1999 y su desarrollo distinguen *firma electrónica* de *firma
digital* certificada por una entidad acreditada, y no tienen la misma fuerza probatoria.
**Esto no lo decide ingeniería.** Hay que preguntarle a quien lleve la parte jurídica cuál
exige el uso previsto, y hacerlo **antes** de construir el flujo de firma.

Si la respuesta es que hace falta firma digital certificada, cambia el diseño: la firma se
produce con una clave del token del perito **sobre el contenido concreto de la alerta**, y
lo que se guarda es esa firma verificable — no un registro que dice que alguien pulsó un
botón.
