# HashiCorp Vault — Configuración del laboratorio forense
# Gestión centralizada de secretos, claves de cifrado y PKI.

ui = false  # sin UI web en producción

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = 0
  tls_cert_file = "/tls/vault.crt"
  tls_key_file  = "/tls/vault.key"
  tls_min_version = "tls13"

  # Solo aceptar conexiones de la red interna del laboratorio
  x_forwarded_for_authorized_addrs = "172.20.0.0/16"
}

# Backend de almacenamiento en filesystem local (cifrado por Vault)
storage "file" {
  path = "/vault/data"
}

# Auto-unseal con Transit (en producción usar HSM o Vault Enterprise)
# seal "transit" {
#   address         = "https://external-vault:8200"
#   token           = "..."
#   disable_renewal = "false"
#   key_name        = "lab-unseal-key"
#   mount_path      = "transit/"
# }

# Telemetría interna
telemetry {
  prometheus_retention_time = "30s"
  disable_hostname          = true
}

api_addr     = "https://vault:8200"
cluster_addr = "https://vault:8201"

# Límites de tasa
max_lease_ttl     = "87600h"   # 10 años máximo
default_lease_ttl = "720h"     # 30 días por defecto
