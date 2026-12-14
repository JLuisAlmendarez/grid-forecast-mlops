# Atajos para iniciar y apagar los servicios. `make` sin nada muestra la lista.

SHELL := bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help

# Credenciales del AKS dentro del repo (git las ignora), para no tocar tu ~/.kube/config.
export KUBECONFIG := $(CURDIR)/.kube/aks

AKS_GROUP := rg-gridforecast-aks-dev-wcus
AKS_NAME  := aks-gridforecast-dev-wcus
REGION    ?= ERCO

# Lanza el workflow tofu-aks y espera a que termine; falla si el workflow falla.
define run_workflow
url="$$(gh workflow run tofu-aks.yml --ref main -f action=$(1) | grep -o 'https://[^ ]*')"; \
echo "$$url"; \
gh run watch "$${url##*/}" --exit-status --interval 15 >/dev/null
endef

.PHONY: help
help: ## Muestra esta lista
	@awk 'BEGIN {FS = ":.*## "} /^##@/ {printf "\n%s\n", substr($$0, 5)} /^[a-z-]+:.*## / {printf "  make %-10s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

##@ En tu máquina (gratis)

.PHONY: redis job api drift stop test train experiments test-infra
redis: ## Inicia Redis en Docker
	@docker start grid-redis >/dev/null 2>&1 || docker run -d --name grid-redis -p 6379:6379 redis:8-alpine >/dev/null
	@echo "Redis listo en localhost:6379"

job: redis ## Calcula las features de las 5 regiones y las escribe en Redis
	uv run --env-file .env feature-job

models/champion.onnx models/reference.parquet &:
	MLFLOW_TRACKING_URI="$$(./infra/mlflow-uri.sh)" uv run python -m training.champion models

api: redis models/champion.onnx ## Corre la API en http://localhost:8000/docs (antes: make job)
	MODEL_PATH=models/champion.onnx uv run --env-file .env api

drift: redis models/reference.parquet ## Mide el drift de las features; el reporte queda en OFFLINE_URI
	REFERENCE_PATH=models/reference.parquet uv run --env-file .env drift-job

stop: ## Detiene Redis
	@docker stop grid-redis >/dev/null 2>&1 && echo "Redis detenido" || echo "Redis no estaba corriendo"

test: ## Corre las pruebas, pyright y ruff
	uv run pytest
	uv run pyright
	uv run ruff check

train: ## Corre el pipeline de DVC: solo lo que cambió, y sube los resultados
	uvx --from 'dvc[azure]==3.67.1' dvc repro
	uvx --from 'dvc[azure]==3.67.1' dvc push

experiments: ## Compara varios modelos y los registra en MLflow (NAMES="lineal 31-hojas" para algunos)
	MLFLOW_TRACKING_URI="$$(./infra/mlflow-uri.sh)" uv run python -W ignore -m training.search $(NAMES)

test-infra: ## Prueba la infraestructura (Azure simulado), tflint y los manifiestos
	tofu -chdir=infra/terraform/base test
	tofu -chdir=infra/terraform/aks-ephemeral test
	docker run --rm -v "$(CURDIR)":/data --entrypoint sh ghcr.io/terraform-linters/tflint:v0.66.0 \
	  -c 'tflint --init >/dev/null && tflint --recursive --config /data/.tflint.hcl'
	./k8s/validate.sh

##@ En Azure (el clúster cobra unos 0.26 USD por hora)

.PHONY: up down status features predict alerts load-test kube grafana argocd
up: ## Enciende el AKS con todo instalado (unos 10 minutos)
	@$(call run_workflow,up)
	@$(MAKE) --no-print-directory status
	@echo "Está cobrando. Apágalo con: make down"

down: ## Destruye el AKS (unos 5 minutos)
	@$(call run_workflow,down)
	@$(MAKE) --no-print-directory status

status: ## Dice si el AKS está encendido y qué tiene instalado
	@if [[ "$$(az group exists --name $(AKS_GROUP))" == true ]]; then \
	  echo "AKS: ENCENDIDO"; \
	  $(MAKE) --no-print-directory kube && kubectl -n argocd get applications; \
	else \
	  echo "AKS: apagado"; \
	fi

features: kube ## Muestra las features de una región en el AKS (REGION=ERCO)
	@kubectl -n apps get cronjob,job,pod
	@kubectl -n apps exec redis-0 -- redis-cli --no-auth-warning HGETALL features:region:$(REGION)

predict: ## Pide una predicción a la API pública del AKS (REGION=ERCO)
	@curl -sk --fail-with-body https://gridforecast-dev.westcentralus.cloudapp.azure.com/predict/$(REGION); echo

alerts: kube ## Muestra las alertas activas de la aplicación
	@kubectl get --raw /api/v1/namespaces/monitoring/services/http:kube-prometheus-stack-prometheus:9090/proxy/api/v1/alerts \
	  | jq -r '[.data.alerts[] | select(.annotations.summary and (.labels.alertname | test("^(Features|Latencia|Drift)")))] | if . == [] then "Sin alertas" else .[] | "\(.state)\t\(.labels.alertname)\t\(.annotations.summary)" end'

load-test: kube ## Prueba de carga con k6 (6 minutos); muestra cómo escala el HPA
	@kubectl -n apps delete job load-test --ignore-not-found
	@kubectl apply -k k8s/load-test
	@kubectl -n apps get hpa api --watch & watcher=$$!; trap 'kill $$watcher 2>/dev/null' EXIT; \
	  state=""; until [[ "$$state" =~ Complete|Failed ]]; do \
	    sleep 5; state="$$(kubectl -n apps get job load-test -o jsonpath='{.status.conditions[*].type}')"; \
	  done; \
	  kubectl -n apps logs job/load-test; \
	  [[ "$$state" =~ Complete ]]

kube: ## Baja las credenciales del AKS
	@mkdir -p "$(dir $(KUBECONFIG))"
	@az aks get-credentials --resource-group $(AKS_GROUP) --name $(AKS_NAME) \
	  --file "$(KUBECONFIG)" --overwrite-existing --only-show-errors

grafana: ## Muestra la dirección y el acceso de Grafana
	@echo "https://gridforecast-dev.westcentralus.cloudapp.azure.com/grafana"
	@echo "El navegador avisa porque el certificado es autofirmado; puedes continuar."
	@echo "usuario: admin"
	@echo "contraseña: $$(sed -n 's/^GRAFANA_ADMIN_PASSWORD=//p' .env)"

argocd: kube ## Abre Argo CD en http://localhost:8080
	@echo "http://localhost:8080  (Ctrl+C para cerrar)"
	@echo "usuario: admin"
	@echo "contraseña: $$(kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d)"
	@kubectl -n argocd port-forward service/argocd-server 8080:80 >/dev/null
