# Política de Vault para servicios de Zona 3 (servidor del perito)
# Acceso más restringido — solo claves de cifrado de resultados

# Solo lectura de secretos de Zona 3
path "secret/data/zona3/*" {
  capabilities = ["read"]
}

# Solo puede descifrar resultados (no cifrar evidencia nueva)
path "transit/decrypt/results-key" {
  capabilities = ["update"]
}

# PKI — certificados para Zona 3
path "pki/issue/zona3-services" {
  capabilities = ["update"]
}

path "auth/token/renew-self" {
  capabilities = ["update"]
}
