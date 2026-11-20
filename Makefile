# Nova platform: one command per step. CLIENT is a folder under clients/ holding config.yaml.
#   make handover  CLIENT=oscar-sbx [OUT=dir]           # build a repo to hand to the client (HANDOVER.md)
#   make doctor                                        # check every tool and its version (docs/TOOLS.md)
#   make preview   CLIENT=oscar-sbx                    # check config + show all names (no cloud)
#   make bootstrap CLIENT=oscar-sbx                    # state storage in the client's subscription
#   make budget    CLIENT=oscar-sbx                    # cost alerts first
#   make apply     CLIENT=oscar-sbx STACK=10-azure
#   make apply     CLIENT=oscar-sbx STACK=20-databricks
#   make bundle-deploy CLIENT=oscar-sbx && make bundle-run CLIENT=oscar-sbx
#   make genie-space   CLIENT=oscar-sbx
#   make automate-setup CLIENT=oscar-sbx               # optional Ask → Automate add-on
#   make apply     CLIENT=oscar-sbx STACK=30-gateway   # optional (Path B)
#   make park      CLIENT=oscar-sbx                    # remove the gateway, pause job schedules

CLIENT ?= oscar-sbx
STACK  ?= 10-azure
STACKS := 10-azure 20-databricks 30-gateway
TARGET ?= dev
TF      = terraform -chdir=infra/stacks/$(STACK)
CDIR    = $(CURDIR)/clients/$(CLIENT)
CONFIG  = $(CDIR)/config.yaml
VARS    = -var=config_file=$(CONFIG) $(if $(filter-out 10-azure,$(STACK)),-var-file=$(CDIR)/state.tfvars.json)

# Bundle values come from Terraform outputs of stack 20 and from config.yaml.
DBX_OUT = terraform -chdir=$(CURDIR)/infra/stacks/20-databricks output -raw
ALERT   = $(shell sed -nE 's/^[[:space:]]*owner_email:[[:space:]]*"?([^"[:space:]]+)"?.*/\1/p' $(CONFIG) | head -1)
BUNDLE_VARS = --var catalog=$$($(DBX_OUT) catalog_name) --var warehouse_id=$$($(DBX_OUT) warehouse_id) --var alert_email=$(ALERT) \
  --var automate_catalog=$$($(DBX_OUT) automate_catalog 2>/dev/null || true)

.PHONY: help doctor handover check-client preview bootstrap init plan apply budget output park destroy fmt validate bundle-deploy bundle-run automate-setup genie-space

help:
	@sed -n '1,11p' Makefile

doctor:
	@bash scripts/doctor.sh

# Self-contained repo for one client (their config, stacks, bundle, docs). OUT defaults to ../<client>-nova-platform.
handover: check-client
	@bash scripts/handover.sh $(CLIENT) $(OUT)

check-client:
	@test -n "$(CLIENT)" || (echo "Set CLIENT=<folder under clients/>"; exit 1)
	@test -f "$(CONFIG)" || (echo "Missing $(CONFIG). Copy clients/_template first."; exit 1)

preview: check-client
	@terraform -chdir=infra/stacks/00-preview init -input=false >/dev/null
	@terraform -chdir=infra/stacks/00-preview apply -input=false -auto-approve -var=config_file=$(CONFIG) | sed -n '/^Outputs:/,$$p'

bootstrap: check-client
	./bootstrap/bootstrap.sh $(CLIENT)

init: check-client
	$(TF) init -reconfigure -backend-config=$(CDIR)/backend.hcl -backend-config=key=$(STACK).tfstate

plan: init
	$(TF) plan $(VARS) -out=$(STACK).tfplan

apply: plan
	$(TF) apply $(STACK).tfplan

# Cost alerts before anything that costs money (resource group + cost-control module only).
budget: check-client
	$(MAKE) init CLIENT=$(CLIENT) STACK=10-azure
	terraform -chdir=infra/stacks/10-azure apply -var=config_file=$(CONFIG) \
	  -target=module.foundation.azurerm_resource_group.this -target=module.cost_control \
	  || (echo ""; \
	      echo "Hint: '401 Unauthorized' on a budget usually means Cost Management is not ready for this"; \
	      echo "subscription yet (new or Free Trial). Upgrade to Pay-As-You-Go, open Cost Management once"; \
	      echo "in the portal, run 'az login' again and retry, or wait a few hours (up to 48h). To go on"; \
	      echo "now, set cost.subscription_budget: 0 in config.yaml. See docs/ONBOARDING.md, Troubleshooting."; \
	      exit 1)

output: init
	$(TF) output

# Cheapest "paused" state that keeps data and setup: gateway removed, schedules paused.
park: check-client
	$(MAKE) destroy CLIENT=$(CLIENT) STACK=30-gateway
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle deploy -t $(TARGET) $(BUNDLE_VARS) --var schedule_status=PAUSED

destroy: init
	@echo "This deletes the client's Nova resources in $(STACK). Ctrl-C within 5 s to stop."; sleep 5
	$(TF) destroy $(VARS)

fmt:
	terraform fmt -recursive infra

validate:
	@for s in 00-preview $(STACKS); do echo "== $$s"; terraform -chdir=infra/stacks/$$s init -backend=false -input=false >/dev/null && terraform -chdir=infra/stacks/$$s validate || exit 1; done

bundle-deploy: check-client
	$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle deploy -t $(TARGET) $(BUNDLE_VARS)

bundle-run: check-client
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle run -t $(TARGET) nova_nightly $(BUNDLE_VARS)

# Ask → Automate (only if automate.enabled): create the _nova bookkeeping tables.
automate-setup: check-client
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle run -t $(TARGET) nova_automate_setup $(BUNDLE_VARS)

genie-space: check-client
	DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) python3 scripts/genie_space.py \
	  --config bundle/genie/space.yaml \
	  --catalog $$($(DBX_OUT) catalog_name) \
	  --warehouse-id $$($(DBX_OUT) warehouse_id) \
	  --users-group "$$(terraform -chdir=$(CURDIR)/infra/stacks/20-databricks output -json group_names | python3 -c 'import json,sys;print(json.load(sys.stdin)["users"])')"
