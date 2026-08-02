# Política de Vault para servicios internos de Zona 1

# Lectura de secretos propios del servicio
path "secret/data/lab-services/{{identity.entity.aliases.auth_approle_xxxx.metadata.service_name}}/*" {
  capabilities = ["read"]
}

# Cifrado/descifrado con Transit (AES-256)
path "transit/encrypt/evidence-key" {
  capabilities = ["update"]
}
path "transit/decrypt/evidence-key" {
  capabilities = ["update"]
}

# Generación de claves de datos (data encryption keys)
path "transit/datakey/plaintext/evidence-key" {
  capabilities = ["update"]
}

# PKI — emitir certificados de servicio
path "pki/issue/lab-services" {
  capabilities = ["update"]
}

# Renovar el propio token
path "auth/token/renew-self" {
  capabilities = ["update"]
}

# Ver el estado de Vault
path "sys/health" {
  capabilities = ["read"]
}
