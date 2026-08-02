#!/bin/bash
# =============================================================================
# Genera todos los secretos del laboratorio con entropía criptográfica.
# Los guarda en ./secrets/ (excluido de git).
# En producción, estos secretos deben migrar a Vault.
# =============================================================================
set -euo pipefail

SECRETS_DIR="./secrets"
SECRETS_ZONA3="$SECRETS_DIR/zona3"
mkdir -p "$SECRETS_DIR" "$SECRETS_ZONA3"
chmod 700 "$SECRETS_DIR" "$SECRETS_ZONA3"

gen() {
    # Genera un secreto aleatorio de alta entropía
    openssl rand -base64 48 | tr -d "=+/" | cut -c1-48
}

gen_password() {
    # Contraseña que cumple requisitos estrictos
    local pass
    pass=$(openssl rand -base64 32)
    echo "${pass}!Ax9" | tr -d " \n"
}

echo "[SECRETS] Generando secretos para Zona 1..."

echo "lab_admin" > "$SECRETS_DIR/pg_user.txt"
gen_password > "$SECRETS_DIR/pg_password.txt"

gen_password > "$SECRETS_DIR/redis_password.txt"

echo "lab_minio_root" > "$SECRETS_DIR/minio_root_user.txt"
gen_password > "$SECRETS_DIR/minio_root_password.txt"
gen > "$SECRETS_DIR/minio_kms_key.txt"  # clave KMS para cifrado en reposo

gen_password > "$SECRETS_DIR/kafka_keystore_pass.txt"
gen_password > "$SECRETS_DIR/kafka_truststore_pass.txt"

gen > "$SECRETS_DIR/qdrant_api_key.txt"

# Neo4j auth: usuario/contraseña separados por /
echo "neo4j/$(gen_password)" > "$SECRETS_DIR/neo4j_auth.txt"

gen_password > "$SECRETS_DIR/grafana_password.txt"

echo "[SECRETS] Generando secretos para Zona 3..."
echo "perito_admin" > "$SECRETS_ZONA3/pg_user.txt"
gen_password > "$SECRETS_ZONA3/pg_password.txt"
gen_password > "$SECRETS_ZONA3/redis_password.txt"

# Permisos estrictos — solo el usuario del proceso puede leer
chmod 400 "$SECRETS_DIR"/*.txt
chmod 400 "$SECRETS_ZONA3"/*.txt

echo "[SECRETS] Secretos generados en $SECRETS_DIR"
echo "[!] CRÍTICO: Hacer backup de secrets/ en lugar físico seguro ANTES de continuar."
echo "[!] NUNCA commitear secrets/ al repositorio."
