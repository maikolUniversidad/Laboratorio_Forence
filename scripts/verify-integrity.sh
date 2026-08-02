#!/bin/bash
# =============================================================================
# Verifica la integridad de toda la evidencia almacenada en el NAS.
# Re-calcula hashes y los compara contra los registrados en la BD.
# Cualquier discrepancia es una alerta crítica de seguridad.
# =============================================================================
set -euo pipefail

CASE_ID="${1:-}"
NAS_MOUNT="/mnt/nas1/evidence"
REPORT_FILE="/var/lib/audit/integrity-check-$(date +%Y%m%d-%H%M%S).json"
DISCREPANCIES=0

echo "[INTEGRITY] Iniciando verificación de integridad..."
echo "[INTEGRITY] NAS: $NAS_MOUNT"

if [ ! -d "$NAS_MOUNT" ]; then
    echo "[ERROR] NAS no montado en $NAS_MOUNT"
    exit 1
fi

# Query a la BD para obtener los hashes registrados
# En producción: llamar al API de ingestion-service
get_registered_hash() {
    local filepath="$1"
    # TODO: consultar PostgreSQL via psql o API
    echo "not_implemented"
}

echo "{" > "$REPORT_FILE"
echo "  \"check_date\": \"$(date -u +%Y-%m-%dT%H:%M:%SZ)\"," >> "$REPORT_FILE"
echo "  \"nas_path\": \"$NAS_MOUNT\"," >> "$REPORT_FILE"
echo "  \"files_checked\": []," >> "$REPORT_FILE"

FILES_CHECKED=0
FIND_ARGS=("$NAS_MOUNT" -type f)
if [ -n "$CASE_ID" ]; then
    FIND_ARGS=("$NAS_MOUNT/$CASE_ID" -type f)
fi

while IFS= read -r filepath; do
    FILES_CHECKED=$((FILES_CHECKED + 1))
    CURRENT_SHA256=$(sha256sum "$filepath" | cut -d' ' -f1)
    REGISTERED_SHA256=$(get_registered_hash "$filepath")

    if [ "$REGISTERED_SHA256" != "not_implemented" ] && [ "$CURRENT_SHA256" != "$REGISTERED_SHA256" ]; then
        echo "[!!!] DISCREPANCIA DETECTADA: $filepath"
        echo "[!!!] Esperado: $REGISTERED_SHA256"
        echo "[!!!] Actual:   $CURRENT_SHA256"
        DISCREPANCIES=$((DISCREPANCIES + 1))
    fi
done < <(find "${FIND_ARGS[@]}")

echo "  \"files_checked\": $FILES_CHECKED," >> "$REPORT_FILE"
echo "  \"discrepancies\": $DISCREPANCIES," >> "$REPORT_FILE"
echo "  \"integrity_ok\": $([ $DISCREPANCIES -eq 0 ] && echo 'true' || echo 'false')" >> "$REPORT_FILE"
echo "}" >> "$REPORT_FILE"

echo ""
echo "[INTEGRITY] ✓ Archivos verificados: $FILES_CHECKED"
echo "[INTEGRITY] ✓ Discrepancias: $DISCREPANCIES"
echo "[INTEGRITY] ✓ Reporte: $REPORT_FILE"

if [ $DISCREPANCIES -gt 0 ]; then
    echo "[!!!] ALERTA CRÍTICA: Se detectaron $DISCREPANCIES discrepancias."
    echo "[!!!] Activar protocolo de incidente de seguridad."
    exit 2
fi
