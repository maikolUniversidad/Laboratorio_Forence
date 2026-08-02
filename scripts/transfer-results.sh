#!/bin/bash
# =============================================================================
# Transfiere resultados de Zona 1 (Laboratorio) a Zona 3 (Perito).
# Flujo air-gap: los resultados se cifran, empaquetan en disco y se
# transportan FÍSICAMENTE. Este script automatiza el cifrado y verificación.
# =============================================================================
set -euo pipefail

CASE_ID="${1:-}"
if [ -z "$CASE_ID" ]; then
    echo "Uso: $0 <case_id>"
    exit 1
fi

RESULTS_SOURCE="/mnt/nas1/results/$CASE_ID"
TRANSFER_DIR="/tmp/transfer_$(date +%Y%m%d_%H%M%S)_$CASE_ID"
OUTPUT_ARCHIVE="$TRANSFER_DIR/results_${CASE_ID}_$(date +%Y%m%d).tar.gz.enc"
MANIFEST="$TRANSFER_DIR/manifest.json"

ENCRYPTION_KEY_FILE="./secrets/transfer-key.bin"

if [ ! -d "$RESULTS_SOURCE" ]; then
    echo "[ERROR] No existen resultados para caso $CASE_ID en $RESULTS_SOURCE"
    exit 1
fi

mkdir -p "$TRANSFER_DIR"

echo "[TRANSFER] Caso: $CASE_ID"
echo "[TRANSFER] Empaquetando resultados..."

# Solo incluir resultados (alertas, grafos, informes) — NUNCA evidencia original
tar czf "$TRANSFER_DIR/results_raw.tar.gz" \
    --exclude="*.evidence" \
    --exclude="*.ufdr" \
    --exclude="*.img" \
    -C "$RESULTS_SOURCE" .

# Hash del archivo antes de cifrar
SHA256_BEFORE=$(sha256sum "$TRANSFER_DIR/results_raw.tar.gz" | cut -d' ' -f1)
SHA3_BEFORE=$(sha3sum -a 256 "$TRANSFER_DIR/results_raw.tar.gz" 2>/dev/null | cut -d' ' -f1 || echo "n/a")

echo "[TRANSFER] Cifrando con AES-256-GCM..."
if [ ! -f "$ENCRYPTION_KEY_FILE" ]; then
    openssl rand -out "$ENCRYPTION_KEY_FILE" 32
    chmod 400 "$ENCRYPTION_KEY_FILE"
fi

openssl enc -aes-256-gcm \
    -kfile "$ENCRYPTION_KEY_FILE" \
    -pbkdf2 -iter 600000 \
    -in "$TRANSFER_DIR/results_raw.tar.gz" \
    -out "$OUTPUT_ARCHIVE"

SHA256_ENCRYPTED=$(sha256sum "$OUTPUT_ARCHIVE" | cut -d' ' -f1)

# Generar manifiesto con hashes para verificación en Zona 3
cat > "$MANIFEST" << EOF
{
  "case_id": "$CASE_ID",
  "transfer_date": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "generated_by": "$(hostname)",
  "archive_filename": "$(basename $OUTPUT_ARCHIVE)",
  "sha256_plaintext": "$SHA256_BEFORE",
  "sha3_256_plaintext": "$SHA3_BEFORE",
  "sha256_encrypted": "$SHA256_ENCRYPTED",
  "encryption": "AES-256-GCM with PBKDF2 (600000 iter)",
  "note": "Verificar hashes en Zona 3 antes de aceptar el disco."
}
EOF

# Limpiar archivo sin cifrar
rm "$TRANSFER_DIR/results_raw.tar.gz"

echo ""
echo "[TRANSFER] ✓ Paquete listo: $OUTPUT_ARCHIVE"
echo "[TRANSFER] ✓ Manifiesto:    $MANIFEST"
echo ""
echo "[TRANSFER] SHA-256 del archivo cifrado: $SHA256_ENCRYPTED"
echo ""
echo "[INSTRUCCIONES FÍSICAS]"
echo "  1. Copiar $TRANSFER_DIR/ a disco externo cifrado (VeraCrypt/BitLocker)"
echo "  2. Copiar también el archivo de clave: $ENCRYPTION_KEY_FILE"
echo "     (la clave viaja por canal separado — no en el mismo disco)"
echo "  3. Transportar físicamente a Zona 3"
echo "  4. Verificar SHA-256 en Zona 3 antes de descifrar"
echo "  5. Registrar la transferencia en el acta de cadena de custodia"
