# =============================================================================
# Lab Forense Digital — Comandos de operación (Kubernetes + Kustomize)
# =============================================================================

.DEFAULT_GOAL := help
SHELL := /bin/bash

KUBECTL     := kubectl
KUSTOMIZE   := kubectl kustomize
OVERLAY_DEV := k8s/overlays/dev
OVERLAY_PROD:= k8s/overlays/prod
NS_ZONA1    := lab-zona1
NS_ZONA3    := lab-zona3
NS_INFRA    := lab-infra
NS_MONITOR  := lab-monitoring

.PHONY: deps-lock deps-sync deps-export deps-tree
.PHONY: openapi openapi-check
.PHONY: test
.PHONY: fronteras secretos secretos-head cobertura test-integracion
.PHONY: migrar-mongo migrar-verificar
.PHONY: zona0-up zona0-down zona0-status recoleccion-extraer \
        recoleccion-vectorizar recoleccion-exportar recoleccion-verificar

.PHONY: help init-secrets tls-gen vault-init vault-unseal vault-status \
        zona1-up zona1-down zona1-status zona1-restart \
        zona3-up zona3-down zona3-status \
        logs-zona1 logs-zona3 \
        rotate-keys integrity-check backup transfer-results \
        test-security audit-verify \
        dev-up dev-down cluster-info gpu-status

help:
	@echo ""
	@echo "  Lab Forense Digital — Kubernetes"
	@echo "  ================================="
	@echo ""
	@echo "  Dependencias (uv + lockfile):"
	@echo "    make deps-sync        Instala el entorno tal como lo fija uv.lock"
	@echo "    make deps-lock        Regenera uv.lock (REQUIERE RED - fuera de Zona 1)"
	@echo "    make deps-export      Regenera los requirements*.txt desde el lock"
	@echo "    make deps-tree        Arbol de dependencias resueltas"
	@echo ""
	@echo "  Contrato con el frontend:"
	@echo "    make openapi          Genera contracts/*.openapi.json (contrato unico)"
	@echo "    make openapi-check    Falla si el contrato guardado no coincide con el codigo"
	@echo ""
	@echo "  Pruebas:"
	@echo "    make fronteras        Verifica que ningun modulo importe a otro"
	@echo "    make cobertura        Suite + cobertura de las rutas criticas"
	@echo "    make test-integracion Pruebas con Mongo real (necesita Docker)"
	@echo "    make secretos         Escanea secretos en TODO el historico"
	@echo "    make test             Ejecuta la suite (pytest)"
	@echo ""
	@echo "  Zona 0 - Recoleccion (UNICA zona con internet):"
	@echo "    make zona0-up         Despliega la recoleccion"
	@echo "    make zona0-down       Elimina recursos de Zona 0"
	@echo "    make zona0-status     Estado de pods en lab-zona0"
	@echo "    make recoleccion-extraer      Extraccion manual (FASE=N FUENTE=x)"
	@echo "    make recoleccion-vectorizar   Vectoriza pendientes"
	@echo "    make recoleccion-exportar     Empaqueta corpus 0->2 (DESTINO= ETIQUETA=)"
	@echo "    make recoleccion-verificar    Verifica un paquete en Zona 2 (PAQUETE=)"
	@echo ""
	@echo "  Migracion de datos:"
	@echo "    make migrar-mongo       SQLite -> MongoDB (idempotente, reanudable)"
	@echo "    make migrar-verificar   Solo verifica conteos e integridad"
	@echo ""
	@echo "  Setup inicial:"
	@echo "    make tls-gen          Genera PKI completa (CA + certs por servicio)"
	@echo "    make init-secrets     Genera secretos y los carga en Vault"
	@echo "    make vault-init       Inicializa Vault (solo primera vez)"
	@echo "    make vault-unseal     Desella Vault tras reinicio"
	@echo "    make vault-status     Estado de Vault (sellado/activo)"
	@echo ""
	@echo "  Producción:"
	@echo "    make zona1-up         Despliega todos los servicios de Zona 1"
	@echo "    make zona1-down       Elimina recursos de Zona 1"
	@echo "    make zona1-status     Estado de pods en lab-zona1"
	@echo "    make zona1-restart    Reinicia todos los deployments de Zona 1"
	@echo "    make zona3-up         Despliega servidor del perito (Zona 3)"
	@echo "    make zona3-down       Elimina recursos de Zona 3"
	@echo "    make zona3-status     Estado de pods en lab-zona3"
	@echo ""
	@echo "  Desarrollo:"
	@echo "    make dev-up           Despliega overlay dev (recursos reducidos, sin GPU)"
	@echo "    make dev-down         Elimina overlay dev"
	@echo ""
	@echo "  Logs y diagnóstico:"
	@echo "    make logs-zona1       Logs en tiempo real — todos los pods Zona 1"
	@echo "    make logs-zona3       Logs en tiempo real — todos los pods Zona 3"
	@echo "    make cluster-info     Resumen del cluster (nodos, namespaces, quotas)"
	@echo "    make gpu-status       GPUs disponibles y asignadas"
	@echo ""
	@echo "  Seguridad y mantenimiento:"
	@echo "    make rotate-keys      Rotación de claves Transit en Vault"
	@echo "    make integrity-check  Verifica hashes SHA-256 + SHA3-256 de toda evidencia"
	@echo "    make audit-verify     Valida cadena de hashes del log WORM"
	@echo "    make backup           Sincroniza NAS 1 → NAS 2 (air-gap)"
	@echo "    make transfer-results Empaqueta resultados cifrados AES-256-GCM para Zona 3"
	@echo "    make test-security    Suite de pruebas de seguridad"
	@echo ""

# ── DEPENDENCIAS ───────────────────────────────────────────────────────────────────
# uv.lock es la fuente de verdad de las dependencias (ADR 0008). Los
# requirements*.txt se GENERAN desde el lock; no se editan a mano.

# Sobrescribible: en maquinas donde uv no esta en el PATH, `make deps-sync UV="python -m uv"`.
UV ?= uv

deps-lock:
	@echo "[DEPS] Regenerando uv.lock..."
	@echo "[DEPS] AVISO: requiere red. Este comando NO se ejecuta dentro de Zona 1."
	@$(UV) lock
	@echo ""
	@echo "[DEPS] Revisa el diff de uv.lock antes de commitear: un cambio no"
	@echo "[DEPS] explicado en el arbol de dependencias es exactamente lo que"
	@echo "[DEPS] hay que mirar con lupa en un sistema probatorio."

deps-sync:
	@echo "[DEPS] Instalando entorno desde uv.lock (sin re-resolver)..."
	@$(UV) sync --frozen --all-groups

deps-export: shared/requirements-base.txt

# El fichero conserva su papel historico -los requirements.txt de cada servicio
# lo encadenan con `-r`- pero pasa a derivarse del lock en lugar de ser una
# fuente de verdad paralela que se desincroniza.
#
# Se exporta SIN hashes a proposito: pip exige que si un requirement lleva hash,
# TODOS lo lleven, y los requirements.txt de servicio que lo encadenan no los
# tienen. Los hashes entran cuando los Dockerfile migren a `uv sync` directo
# (Bloque 7); hasta entonces la garantia de integridad vive en uv.lock.
shared/requirements-base.txt: uv.lock pyproject.toml
	@echo "[DEPS] Exportando dependencias base desde el lock..."
	@printf '%s\n' \
		'# GENERADO POR `make deps-export` - NO EDITAR A MANO.' \
		'# La fuente de verdad es pyproject.toml + uv.lock (ver ADR 0008).' \
		'# Cualquier cambio hecho aqui se pierde en la siguiente exportacion.' \
		'' > $@.tmp
	@$(UV) export --no-emit-project --no-default-groups --no-hashes >> $@.tmp
	@mv $@.tmp $@
	@echo "[DEPS] shared/requirements-base.txt regenerado."

deps-tree:
	@$(UV) tree

# ── CONTRATO CON EL FRONTEND ────────────────────────────────────────────────
# contracts/*.openapi.json es el UNICO contrato con el repositorio del frontend
# (ADR 0005). Se versiona: su diff es lo que revisa quien cambia la API.

PYTHON ?= python

openapi:
	@$(PYTHON) scripts/export-openapi.py --all

# Para CI: no escribe, solo comprueba. Si un endpoint cambio y nadie regenero el
# contrato, el frontend estaria generando su cliente contra una API que ya no
# existe. Mejor que falle aqui.
openapi-check:
	@$(PYTHON) scripts/export-openapi.py --all --check

# ── PRUEBAS ──────────────────────────────────────────────────────────────────────────

test:
	@$(UV) run --group dev python -m pytest tests/ -q

# Sostiene la promesa del ADR 0004: sin esto, los modulos se enredan en seis meses
# y `make split-repo` deja de ser viable.
fronteras:
	@$(PYTHON) scripts/verificar-fronteras.py

# Cobertura EXIGENTE solo donde el fallo es de custodia. Un umbral global alto
# obligaria a escribir pruebas de relleno sobre codigo que no las merece:
# treinta pruebas que prueban lo que importa valen mas que trescientas que
# prueban getters.
cobertura:
	@$(UV) run --group dev python -m pytest tests -q -m "not integracion" --cov --cov-report=term-missing
	@$(UV) run --group dev python -m coverage report 		--include="shared/crypto/*,shared/datos/*,modules/transversal/boveda/*" --fail-under=90

test-integracion:
	@$(UV) run --group dev --group integracion python -m pytest tests/integracion -q -m integracion

# Sobre TODO el historico, no solo HEAD: un secreto borrado sigue en los objetos
# de git y sigue siendo recuperable por cualquiera que clone.
secretos:
	@$(PYTHON) scripts/escanear-secretos.py

secretos-head:
	@$(PYTHON) scripts/escanear-secretos.py --solo-head

# ── ZONA 0: RECOLECCION ──────────────────────────────────────────────────────
# Namespace y despliegue SEPARADOS de Zona 1 a proposito: `make zona1-up` no
# debe poder levantar nada que tenga salida a internet.

NS_ZONA0    := lab-zona0
RECOLECCION := services/recoleccion

zona0-up:
	@echo "[ZONA0] Desplegando recoleccion (UNICA zona con salida a internet)..."
	@$(KUBECTL) apply -k k8s/zona0
	@$(KUBECTL) wait --for=condition=Ready pod \
		-l app=recoleccion -n $(NS_ZONA0) --timeout=180s
	@echo "[ZONA0] Recoleccion desplegada."

zona0-down:
	@echo "[ZONA0] Eliminando recursos de Zona 0..."
	@$(KUBECTL) delete -k k8s/zona0 --ignore-not-found=true

zona0-status:
	@echo "[ZONA0] Pods:"
	@$(KUBECTL) get pods -n $(NS_ZONA0) -o wide
	@echo ""
	@echo "[ZONA0] NetworkPolicies (la unica zona autorizada a salir a internet):"
	@$(KUBECTL) get networkpolicies -n $(NS_ZONA0)

logs-zona0:
	@$(KUBECTL) logs -n $(NS_ZONA0) -l zone=zona0 -f --max-log-requests=10

# ── OPERACION DE RECOLECCION ────────────────────────────────────────────────
# Sustituyen a los scripts sueltos y a los .bat/.ps1 de la maquina de
# desarrollo. Criterio en services/recoleccion/README.md.

recoleccion-extraer:
	@cd $(RECOLECCION) && $(PYTHON) scripts/extraccion_completa.py \
		$(if $(FASE),--fase $(FASE)) $(if $(FUENTE),--fuente $(FUENTE))

recoleccion-vectorizar:
	@cd $(RECOLECCION) && $(PYTHON) scripts/vectorizar.py \
		$(if $(FUENTE),--fuente $(FUENTE)) $(if $(REGISTROS),--registros $(REGISTROS))

# ── FRONTERA 0 -> 2 ────────────────────────────────────────────────────────────
# Punto de custodia, no un scp.

recoleccion-exportar:
ifndef DESTINO
	$(error Indica DESTINO=/mnt/traslado)
endif
ifndef ETIQUETA
	$(error Indica ETIQUETA=corpus-AAAA-MM-DD. Identifica el paquete en el registro de custodia)
endif
	@echo "[0->2] Empaquetando corpus con manifiesto y SHA-256 por archivo..."
	@cd $(RECOLECCION) && $(PYTHON) scripts/exportar_corpus.py \
		--destino $(DESTINO) --etiqueta $(ETIQUETA) $(if $(FUENTE),--fuente $(FUENTE))

recoleccion-verificar:
ifndef PAQUETE
	$(error Indica PAQUETE=/mnt/traslado/corpus-AAAA-MM-DD)
endif
	@echo "[0->2] Verificando integridad antes de sacar de cuarentena..."
	@cd $(RECOLECCION) && $(PYTHON) scripts/exportar_corpus.py --verificar $(PAQUETE)

# ── MIGRACION DE DATOS ─────────────────────────────────────────────────────
# Idempotente y reanudable: sobre ~14M de registros, un proceso que haya que
# reiniciar desde cero ante cualquier corte no es utilizable.

migrar-mongo:
	@echo "[MIGRACION] SQLite -> MongoDB. Reanuda desde el progreso guardado."
	@$(PYTHON) scripts/migrar-sqlite-a-mongo.py $(if $(SQLITE),--sqlite $(SQLITE)) $(if $(SOLO),--solo $(SOLO))

migrar-verificar:
	@echo "[MIGRACION] Verificando conteos e integridad..."
	@$(PYTHON) scripts/migrar-sqlite-a-mongo.py $(if $(SQLITE),--sqlite $(SQLITE)) --solo-verificar

# ── SETUP INICIAL ─────────────────────────────────────────────────────────────

tls-gen:
	@echo "[TLS] Generando PKI del laboratorio..."
	@bash scripts/tls-gen.sh

init-secrets:
	@echo "[SECRETS] Generando secretos y cargando en Vault..."
	@bash scripts/init-secrets.sh

vault-init:
	@echo "[VAULT] Inicializando Vault — guarda las unseal keys en lugar FÍSICAMENTE seguro"
	@$(KUBECTL) exec -n $(NS_ZONA1) vault-0 -- vault operator init \
		-key-shares=5 \
		-key-threshold=3 \
		-format=json | tee vault-init-output.json
	@echo ""
	@echo "[VAULT] CRÍTICO: Guarda vault-init-output.json en lugar seguro y elimínalo del disco"

vault-unseal:
	@echo "[VAULT] Desellando Vault (necesitas 3 de 5 unseal keys)..."
	@bash scripts/vault-unseal.sh

vault-status:
	@echo "[VAULT] Estado de Vault:"
	@$(KUBECTL) exec -n $(NS_ZONA1) vault-0 -- vault status

# ── PRODUCCIÓN: ZONA 1 ────────────────────────────────────────────────────────

zona1-up:
	@echo "[ZONA1] Desplegando servicios de laboratorio (prod)..."
	@$(KUBECTL) apply -k $(OVERLAY_PROD)
	@echo "[ZONA1] Esperando que pods críticos estén Ready..."
	@$(KUBECTL) wait --for=condition=Ready pod \
		-l app=vault -n $(NS_ZONA1) --timeout=120s
	@$(KUBECTL) wait --for=condition=Ready pod \
		-l app=postgres -n $(NS_ZONA1) --timeout=120s
	@$(KUBECTL) wait --for=condition=Ready pod \
		-l app=auth-service -n $(NS_ZONA1) --timeout=120s
	@echo "[ZONA1] Laboratorio desplegado."

zona1-down:
	@echo "[ZONA1] Eliminando recursos de Zona 1..."
	@$(KUBECTL) delete -k $(OVERLAY_PROD) --ignore-not-found=true

zona1-status:
	@echo "[ZONA1] Pods:"
	@$(KUBECTL) get pods -n $(NS_ZONA1) -o wide
	@echo ""
	@echo "[ZONA1] Servicios:"
	@$(KUBECTL) get svc -n $(NS_ZONA1)
	@echo ""
	@echo "[ZONA1] ResourceQuota:"
	@$(KUBECTL) describe resourcequota -n $(NS_ZONA1)

zona1-restart:
	@echo "[ZONA1] Reiniciando todos los deployments..."
	@$(KUBECTL) rollout restart deployment -n $(NS_ZONA1)
	@$(KUBECTL) rollout status deployment -n $(NS_ZONA1) --timeout=300s

logs-zona1:
	@$(KUBECTL) logs -n $(NS_ZONA1) -l zone=zona1 -f --max-log-requests=20

# ── PRODUCCIÓN: ZONA 3 ────────────────────────────────────────────────────────

zona3-up:
	@echo "[ZONA3] Desplegando servidor del perito..."
	@$(KUBECTL) apply -k k8s/zona3
	@$(KUBECTL) wait --for=condition=Ready pod \
		-l app=auth-zona3 -n $(NS_ZONA3) --timeout=120s
	@echo "[ZONA3] Servidor del perito desplegado."

zona3-down:
	@echo "[ZONA3] Eliminando recursos de Zona 3..."
	@$(KUBECTL) delete -k k8s/zona3 --ignore-not-found=true

zona3-status:
	@echo "[ZONA3] Pods:"
	@$(KUBECTL) get pods -n $(NS_ZONA3) -o wide
	@echo ""
	@echo "[ZONA3] Servicios:"
	@$(KUBECTL) get svc -n $(NS_ZONA3)

logs-zona3:
	@$(KUBECTL) logs -n $(NS_ZONA3) -l zone=zona3 -f --max-log-requests=10

# ── DESARROLLO ────────────────────────────────────────────────────────────────

dev-up:
	@echo "[DEV] Desplegando overlay de desarrollo (sin GPU, recursos reducidos)..."
	@$(KUBECTL) apply -k $(OVERLAY_DEV)

dev-down:
	@echo "[DEV] Eliminando overlay de desarrollo..."
	@$(KUBECTL) delete -k $(OVERLAY_DEV) --ignore-not-found=true

# ── DIAGNÓSTICO ───────────────────────────────────────────────────────────────

cluster-info:
	@echo "[CLUSTER] Nodos:"
	@$(KUBECTL) get nodes -o wide
	@echo ""
	@echo "[CLUSTER] Namespaces:"
	@$(KUBECTL) get namespaces
	@echo ""
	@echo "[CLUSTER] PVCs:"
	@$(KUBECTL) get pvc -A
	@echo ""
	@echo "[CLUSTER] NetworkPolicies:"
	@$(KUBECTL) get networkpolicies -A

gpu-status:
	@echo "[GPU] Capacidad y asignación de GPUs (L40S × 8 total):"
	@$(KUBECTL) get nodes -o custom-columns=\
		"NODE:.metadata.name,\
		GPU_CAPACITY:.status.capacity.nvidia\.com/gpu,\
		GPU_ALLOCATABLE:.status.allocatable.nvidia\.com/gpu"
	@echo ""
	@echo "[GPU] Pods con GPU asignada:"
	@$(KUBECTL) get pods -A -o custom-columns=\
		"NS:.metadata.namespace,POD:.metadata.name,\
		GPU:.spec.containers[0].resources.requests.nvidia\.com/gpu" \
		| grep -v "<none>"

# ── SEGURIDAD ─────────────────────────────────────────────────────────────────

rotate-keys:
	@echo "[SECURITY] Rotando claves Transit en Vault — programar ventana de mantenimiento"
	@$(KUBECTL) exec -n $(NS_ZONA1) vault-0 -- \
		vault write -f transit/keys/evidence-key/rotate
	@$(KUBECTL) exec -n $(NS_ZONA1) vault-0 -- \
		vault write -f transit/keys/results-key/rotate
	@echo "[SECURITY] Claves rotadas. Versiones anteriores siguen descifrando hasta rewrap."

integrity-check:
	@echo "[INTEGRITY] Verificando hashes SHA-256 + SHA3-256 de toda evidencia..."
	@bash scripts/verify-integrity.sh

audit-verify:
	@echo "[AUDIT] Validando cadena de hashes WORM (log SHA3-256)..."
	@$(KUBECTL) exec -n $(NS_ZONA1) \
		$(shell $(KUBECTL) get pod -n $(NS_ZONA1) -l app=audit-service \
			-o jsonpath='{.items[0].metadata.name}') \
		-- curl -sk https://localhost:8001/audit/verify | jq .

backup:
	@echo "[BACKUP] Sincronizando NAS 1 → NAS 2 (air-gap)..."
	@bash scripts/backup-nas.sh

transfer-results:
	@echo "[TRANSFER] Empaquetando resultados cifrados AES-256-GCM para Zona 3..."
	@bash scripts/transfer-results.sh

test-security:
	@echo "[SECURITY TEST] Ejecutando suite de pruebas..."
	@echo "  → Verificando NetworkPolicies (Zona1 ↔ Zona3 bloqueadas)..."
	@bash scripts/test-security.sh
	@echo "  → Verificando que no hay Kubernetes Secrets con credenciales..."
	@$(KUBECTL) get secrets -A -o json | \
		python3 -c "import sys,json,base64; \
		[print('WARN:', s['metadata']['namespace'], s['metadata']['name']) \
		for s in json.load(sys.stdin)['items'] \
		if s.get('type') != 'kubernetes.io/tls' \
		and s['metadata'].get('name','').startswith('lab-')]"
