"""
Una configuración TLS ausente falla; nunca degrada a "sin verificar".

Este fichero fija la regla que faltaba y que produjo el mismo defecto en tres
sitios distintos del repositorio:

    TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False   # 8 ficheros de Zona 1
    httpx.AsyncClient(verify=False)                        # ingestion-service
    jwt.decode(token, options={"verify_signature": False}) # auth-service

En los tres casos el disparador era una variable ausente o un fichero que no
estaba —nunca una decisión— y el resultado era un control de seguridad apagado
en silencio.
"""
from __future__ import annotations

import pytest

from shared.tls import verificacion_tls


def test_https_sin_bundle_lanza(monkeypatch):
    """
    El caso central. Antes esto devolvía `False` y la llamada seguía adelante sin
    verificar; los manifiestos de Zona 1 apuntan a https:// en todas partes, así
    que era el camino real de producción.
    """
    monkeypatch.delenv("TLS_CA_BUNDLE", raising=False)
    with pytest.raises(RuntimeError, match="no esta definida"):
        verificacion_tls("https://auth-service.lab-zona1.svc.cluster.local:8000")


def test_https_con_bundle_inexistente_lanza(monkeypatch, tmp_path):
    """
    Si el sidecar de Vault aún no inyectó el bundle, la llamada debe fallar y
    reintentarse. Seguir sin verificar es justo lo que no puede pasar: es la
    misma condición de carrera que abría el bypass del auth-service.
    """
    monkeypatch.setenv("TLS_CA_BUNDLE", str(tmp_path / "no-existe.pem"))
    with pytest.raises(RuntimeError, match="no existe"):
        verificacion_tls("https://audit-service.lab-zona1.svc.cluster.local:8001")


def test_https_con_bundle_valido_devuelve_la_ruta(monkeypatch, tmp_path):
    ca = tmp_path / "ca-interna.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8")
    monkeypatch.setenv("TLS_CA_BUNDLE", str(ca))
    assert verificacion_tls("https://knowledge-service:8103") == str(ca)


def test_http_no_exige_bundle(monkeypatch):
    """
    En texto plano no hay nada que verificar, así que exigir PKI ahí solo
    impediría levantar un entorno de desarrollo sin comprar seguridad alguna.
    Lo que no puede ocurrir es lo inverso: una URL https atendida sin verificar.
    """
    monkeypatch.delenv("TLS_CA_BUNDLE", raising=False)
    assert verificacion_tls("http://auth-service:9000") is True


def test_no_existe_forma_de_desactivar_la_verificacion(monkeypatch):
    """
    Ninguna combinación de entorno puede devolver False para una URL https. Si
    alguien reintroduce una escotilla —"solo para desarrollo"—, este test la
    caza.
    """
    monkeypatch.delenv("TLS_CA_BUNDLE", raising=False)
    for valor in ("false", "False", "0", "none", "off", "", "insecure"):
        monkeypatch.setenv("TLS_CA_BUNDLE", valor)
        try:
            resultado = verificacion_tls("https://interno:8443")
        except RuntimeError:
            continue  # rechazado, que es lo correcto
        assert resultado is not False, f"TLS_CA_BUNDLE={valor!r} desactivo la verificacion"
