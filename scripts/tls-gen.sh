#!/bin/bash
# =============================================================================
# Genera la PKI completa del laboratorio:
# CA raíz → CA intermedia → certificados por servicio
# TLS 1.3 mínimo. RSA-4096 para CA, ECDSA P-384 para servicios.
# =============================================================================
set -euo pipefail

TLS_DIR="./infrastructure/tls"
ZONA3_TLS_DIR="./infrastructure/tls/zona3"
DAYS_CA=3650       # 10 años para la CA
DAYS_SERVICE=365   # 1 año para servicios (rotar anualmente)

mkdir -p "$TLS_DIR" "$ZONA3_TLS_DIR"
chmod 700 "$TLS_DIR" "$ZONA3_TLS_DIR"

echo "[TLS] Generando CA raíz del laboratorio (RSA-4096)..."
openssl genrsa -aes256 -out "$TLS_DIR/ca.key" 4096
openssl req -new -x509 -days $DAYS_CA \
    -key "$TLS_DIR/ca.key" \
    -out "$TLS_DIR/ca.crt" \
    -subj "/C=CO/ST=Bogota/O=LabForenseDigital/CN=Lab-Forense-CA"

echo "[TLS] Generando certificados por servicio (ECDSA P-384)..."

SERVICES_ZONA1=(
    "vault"
    "postgres"
    "redis"
    "minio"
    "kafka"
    "qdrant"
    "neo4j"
    "auth-service"
    "audit-service"
    "policy-engine"
    "atlas-orchestrator"
    "agent-runtime"
    "memory-service"
    "knowledge-service"
    "ingestion-service"
    "normalization-service"
    "enrichment-service"
    "correlation-service"
    "alert-service"
    "report-service"
    "forensic-digital-service"
    "secop-service"
    "multi-case-service"
    "prometheus"
    "grafana"
)

for svc in "${SERVICES_ZONA1[@]}"; do
    echo "  [TLS] Generando cert para: $svc"
    openssl ecparam -name secp384r1 -genkey -noout -out "$TLS_DIR/$svc.key"
    chmod 600 "$TLS_DIR/$svc.key"
    openssl req -new -key "$TLS_DIR/$svc.key" \
        -out "$TLS_DIR/$svc.csr" \
        -subj "/C=CO/O=LabForenseDigital/CN=$svc"
    openssl x509 -req -days $DAYS_SERVICE \
        -in "$TLS_DIR/$svc.csr" \
        -CA "$TLS_DIR/ca.crt" \
        -CAkey "$TLS_DIR/ca.key" \
        -CAcreateserial \
        -out "$TLS_DIR/$svc.crt" \
        -extensions v3_req \
        -extfile <(printf "[v3_req]\nsubjectAltName=DNS:%s,DNS:localhost,IP:127.0.0.1" "$svc")
    # Crear copia estándar (algunos servicios buscan service.crt)
    cp "$TLS_DIR/$svc.crt" "$TLS_DIR/service.crt" 2>/dev/null || true
    cp "$TLS_DIR/$svc.key" "$TLS_DIR/service.key" 2>/dev/null || true
    rm "$TLS_DIR/$svc.csr"
done

echo "[TLS] Generando certificados para Zona 3..."
SERVICES_ZONA3=("nginx" "auth-zona3" "case-portal-api" "alert-viewer-api" "report-api" "audit-zona3")
for svc in "${SERVICES_ZONA3[@]}"; do
    echo "  [TLS] Zona 3: $svc"
    openssl ecparam -name secp384r1 -genkey -noout -out "$ZONA3_TLS_DIR/$svc.key"
    chmod 600 "$ZONA3_TLS_DIR/$svc.key"
    openssl req -new -key "$ZONA3_TLS_DIR/$svc.key" \
        -out "$ZONA3_TLS_DIR/$svc.csr" \
        -subj "/C=CO/O=LabForenseDigital/CN=$svc.zona3"
    openssl x509 -req -days $DAYS_SERVICE \
        -in "$ZONA3_TLS_DIR/$svc.csr" \
        -CA "$TLS_DIR/ca.crt" \
        -CAkey "$TLS_DIR/ca.key" \
        -CAcreateserial \
        -out "$ZONA3_TLS_DIR/$svc.crt" \
        -extfile <(printf "[ext]\nsubjectAltName=DNS:%s,DNS:localhost" "$svc")
    rm "$ZONA3_TLS_DIR/$svc.csr"
done

echo "[TLS] Generando par RSA-4096 para JWT..."
openssl genrsa -out "$TLS_DIR/jwt_private.pem" 4096
openssl rsa -in "$TLS_DIR/jwt_private.pem" -pubout -out "$TLS_DIR/jwt_public.pem"
chmod 600 "$TLS_DIR/jwt_private.pem"

echo "[TLS] PKI completa generada en $TLS_DIR"
echo "[!] IMPORTANTE: Guardar ca.key en lugar físico seguro (no en el servidor)."
