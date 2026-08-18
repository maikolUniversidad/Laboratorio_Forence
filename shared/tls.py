"""
Confianza TLS entre servicios del laboratorio.

Existe por un patrón que apareció tres veces en tres sitios distintos del
repositorio, y que es el mismo defecto cada vez: **un control de seguridad que se
desactiva solo cuando falta una variable de configuración**.

    # agent-runtime, knowledge-service — 8 ficheros
    TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False

    # ingestion-service, sin variable siquiera
    async with httpx.AsyncClient(verify=False) as client:
        resp = await client.post(f"{AUTH_SERVICE_URL}/auth/verify", ...)

    # auth-service, ya corregido: sin clave publica, aceptaba cualquier firma
    payload = jwt.decode(body.token, options={"verify_signature": False})

El disparador nunca era una decisión: era una variable ausente o un fichero que
no estaba. Y como los manifiestos de Zona 1 apuntan a `https://` en todas partes,
esto no era teórico — la PKI del laboratorio (`make tls-gen`, CA propia y
certificado por servicio) estaba siendo decorativa en el despliegue real.

Por qué importa dentro de un air-gap, que es la objeción evidente: el air-gap
protege del exterior, no de un atacante que ya tiene un punto de apoyo dentro.
Sin verificación, quien esté en la red de Zona 1 puede suplantar a
`auth-service`, y todos los demás servicios creerán el resultado de verificación
de identidad que devuelva. De ahí a comprometer el laboratorio entero no hay
ningún paso más.

**La regla:** configuración ausente nunca degrada a "sin verificar". O hay
confianza declarada, o la llamada falla.
"""
from __future__ import annotations

import os
from pathlib import Path

VARIABLE = "TLS_CA_BUNDLE"


def verificacion_tls(url: str) -> str | bool:
    """
    Qué pasar como `verify=` a httpx para hablar con `url`.

    - `https://` → ruta del bundle de la CA interna. Si no está configurada o no
      existe, **lanza**. No hay valor de respaldo: ese valor de respaldo era el
      defecto.
    - `http://` → `True`, que httpx ignora en texto plano. No se exige bundle
      para una URL que no lo usa, así que un entorno de desarrollo con servicios
      en HTTP levanta sin PKI. Lo que no puede pasar es que una URL HTTPS se
      atienda sin verificar.

    Se recibe la URL y no se lee una constante global a propósito: así la
    exigencia recae sobre la llamada concreta, y no hay un `TLS_VERIFY` de
    módulo que alguien pueda dejar en `False` una vez y propagar a todo.
    """
    if not url.lower().startswith("https://"):
        return True

    ruta = os.getenv(VARIABLE, "").strip()
    if not ruta:
        raise RuntimeError(
            f"{VARIABLE} no esta definida y se intenta hablar HTTPS con {url}. "
            f"El laboratorio tiene CA propia (make tls-gen): declara la ruta del "
            f"bundle. No hay modo 'sin verificar' -era exactamente el defecto que "
            f"este modulo existe para impedir."
        )

    if not Path(ruta).exists():
        raise RuntimeError(
            f"{VARIABLE}={ruta} no existe. Si el sidecar de Vault todavia no "
            f"inyecto el bundle, la llamada debe fallar y reintentarse, no "
            f"seguir sin verificar."
        )

    return ruta
