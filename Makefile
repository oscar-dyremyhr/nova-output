# Nova platform: one command per step. CLIENT is a folder under clients/ holding config.yaml.
# ENV=dev|tst|prd picks clients/<client>/env/<env>.yaml when the client has environments (docs/ENVIRONMENTS.md).
#   make handover  CLIENT=oscar-sbx [OUT=dir]           # build a repo to hand to the client (HANDOVER.md)
#   make doctor                                        # check every tool and its version (docs/TOOLS.md)
#   make onboard                                       # local app: new client from the template, review YAML, PR + deploy steps
#   make preview   CLIENT=oscar-sbx                    # check config + show all names (no cloud)
#   make bootstrap CLIENT=oscar-sbx                    # state storage in the client's subscription
#   make budget    CLIENT=oscar-sbx                    # cost alerts first (optional: stack 10 creates the same budgets)
#   make up        CLIENT=oscar-sbx [STEPS=10-genie] [PLAN=1] [YES=1]  # several steps in one go (below)
#   make apply     CLIENT=oscar-sbx STACK=10-azure
#   make apply     CLIENT=oscar-sbx STACK=20-databricks
#   make bundle-deploy CLIENT=oscar-sbx && make bundle-run CLIENT=oscar-sbx
#   make genie-space   CLIENT=oscar-sbx
#   make automate-setup CLIENT=oscar-sbx               # optional Ask → Automate add-on
#   make apply     CLIENT=oscar-sbx STACK=30-gateway   # optional (Path B)
#   make park      CLIENT=oscar-sbx                    # remove the gateway, pause job schedules
#   make ingest-demo   [LANDING=direct|adls]           # mocked dlt ingestion on your machine (no cloud)
#   make ingest-demo-sources [LANDING=direct|adls]     # files, SFTP, SharePoint, HubSpot, Salesforce + schedules, all mocked
#   make ingest-check    CLIENT=oscar-sbx              # check clients/<c>/ingestion.yaml, show schedules (no cloud)
#   make ingest-discover CLIENT=oscar-sbx              # read the source catalogs in Databricks, load nothing
#   make ingest-run      CLIENT=oscar-sbx [ONLY=glob] [SCHEDULE=name]  # load now
#   make ingest-e2e      CLIENT=oscar-sbx [ONLY=glob]  # load the e2e tables, check bronze (also a make up step)
#   make ingest-local    CLIENT=oscar-sbx [ONLY=glob] [MODE=e2e]  # runs_on: local sources, read here, loaded to bronze via the SQL warehouse
#   make ingest-dashboard CLIENT=oscar-sbx             # local Streamlit view of runs + bronze (ingestion.dashboard: true)
#   make scaffold  CLIENT=oscar-sbx [ONLY=glob] [DRY=1] [RESET=glob]  # draft silver (dbt) from bronze into clients/<c>/transforms
#   make silver    CLIENT=oscar-sbx                    # run the client's dbt project (nova-silver job; also a make up step)
#   make scaffold-demo                                 # mocked: ingest demo -> scaffold -> dbt build on DuckDB (no cloud)

CLIENT ?= frontstage
ENV    ?=
STACK  ?= 10-azure
STACKS := 10-azure 20-databricks 30-gateway
# Bundle target: dev = personal development mode; tst/prd environments deploy in production mode.
TARGET ?= $(if $(filter tst prd,$(ENV)),prod,dev)
TF      = terraform -chdir=infra/stacks/$(STACK)
# Two layouts (docs/ENVIRONMENTS.md):
# - here, many clients: clients/<c>/config.yaml, overlays clients/<c>/env/<env>.yaml, state
#   settings in clients/<c>/state/<env>/ (a client without env/ keeps them next to config.yaml);
# - a client's own repo (make handover), one client at the root: platform.yaml, and per
#   environment environments/<env>/ with platform.yaml (overlay), backend.hcl, state.tfvars.json.
ifneq ($(wildcard $(CURDIR)/platform.yaml),)
LAYOUT   = single
CDIR     = $(CURDIR)
CONFIG   = $(CDIR)/platform.yaml
ENV_FILE = $(if $(ENV),$(CDIR)/environments/$(ENV)/platform.yaml)
SDIR     = $(CDIR)/environments/$(ENV)
ENV_LIST = $(patsubst $(CDIR)/environments/%/platform.yaml,%,$(wildcard $(CDIR)/environments/*/platform.yaml))
else
LAYOUT   = clients
CDIR     = $(CURDIR)/clients/$(CLIENT)
CONFIG   = $(CDIR)/config.yaml
ENV_FILE = $(if $(ENV),$(CDIR)/env/$(ENV).yaml)
SDIR     = $(if $(ENV),$(CDIR)/state/$(ENV),$(CDIR))
ENV_LIST = $(patsubst $(CDIR)/env/%.yaml,%,$(wildcard $(CDIR)/env/*.yaml))
endif
CFG_VARS = -var=config_file=$(CONFIG) $(if $(ENV),-var=env_file=$(ENV_FILE))
VARS    = $(CFG_VARS) $(if $(filter-out 10-azure,$(STACK)),-var-file=$(SDIR)/state.tfvars.json)
# Targets that work on the whole client folder, so need no ENV=.
NO_ENV_GOALS = handover ingest-check envs
# Settings read by make itself: the env file first, so its value wins (head -1).
CFG_CAT  = cat $(ENV_FILE) $(CONFIG) 2>/dev/null

# Bundle values come from Terraform outputs of stack 20 and from config.yaml.
DBX_OUT = terraform -chdir=$(CURDIR)/infra/stacks/20-databricks output -raw
PLATFORM = $(or $(shell $(CFG_CAT) | sed -nE '/^platform:/,/^[^[:space:]]/s/^[[:space:]]+type:[[:space:]]*"?([a-z]+)"?.*/\1/p' | head -1),databricks)
ALERT   = $(shell $(CFG_CAT) | sed -nE 's/^[[:space:]]*owner_email:[[:space:]]*"?([^"[:space:]]+)"?.*/\1/p' | head -1)
BUNDLE_VARS = --var catalog=$$($(DBX_OUT) catalog_name) --var warehouse_id=$$($(DBX_OUT) warehouse_id) --var alert_email=$(ALERT) \
  --var automate_catalog=$$($(DBX_OUT) automate_catalog 2>/dev/null || true) \
  --var ingest_secret_scope=$$($(DBX_OUT) ingest_secret_scope 2>/dev/null || true) \
  --var ingest_landing_path=$$($(DBX_OUT) ingest_landing_path 2>/dev/null || true) \
  --var platform=$(PLATFORM) --var silver_schema=$(SILVER_SCHEMA)

# Ingestion (dlt): the client's tables file (ingestion.tables_file) and where the bundle picks it up.
INGEST_NAME = $(or $(shell $(CFG_CAT) | sed -nE 's/^[[:space:]]*tables_file:[[:space:]]*"?([^"[:space:]]+)"?.*/\1/p' | head -1),ingestion.yaml)
INGEST_FILE = $(CDIR)/$(INGEST_NAME)
INGEST_DIR  = bundle/src/ingest/dlt
ONLY       ?=
SCHEDULE   ?=
LANDING    ?= direct
PYTHON     ?= python3   # e.g. PYTHON=~/.venvs/nova-ingest/bin/python when python3 is too new for dlt
# Silver (dbt): the client's transforms folder (silver.transforms_dir) and where the bundle picks it up.
SILVER_NAME = $(or $(shell $(CFG_CAT) | sed -nE 's/^[[:space:]]*transforms_dir:[[:space:]]*"?([^"[:space:]]+)"?.*/\1/p' | head -1),transforms)
SILVER_SRC  = $(CDIR)/$(SILVER_NAME)
SILVER_SCHEMA = $(or $(shell $(CFG_CAT) | sed -nE '/^silver:/,/^[^[:space:]\#]/s/^[[:space:]]+schema:[[:space:]]*"?([a-z0-9_]+)"?.*/\1/p' | head -1),silver)
SILVER_DIR  = bundle/src/silver
SILVER_COPY = bundle/src/silver/transforms
DRY        ?=
RESET      ?=
DASHBOARD   = $(shell $(CFG_CAT) | sed -nE '/^ingestion:/,/^[^[:space:]\#]/s/^[[:space:]]+dashboard:[[:space:]]*(true|false).*/\1/p' | head -1)

.PHONY: help doctor onboard handover check-client envs cfg-vars preview bootstrap init plan apply budget output park destroy fmt validate bundle-deploy bundle-run automate-setup genie-space ingest-sync ingest-check ingest-demo ingest-demo-sources ingest-discover ingest-run ingest-e2e ingest-local ingest-dashboard ingest-dashboard-demo silver-sync scaffold scaffold-demo silver up

help:
	@awk '/^[^#]/{exit} {print}' Makefile

doctor:
	@bash scripts/doctor.sh

# Onboarding app (Streamlit) on 127.0.0.1: create a client from clients/_template, review the
# YAML, then open a PR and run the steps below one by one with a live log (docs/ONBOARD_APP.md).
# Needs: pip install -r ui/onboard/requirements.txt. PYTHON is passed on to every step.
onboard:
	@[ -f ui/onboard/app.py ] || { echo "The onboarding app is not in this repo."; exit 1; }
	$(PYTHON) -m streamlit run ui/onboard/app.py --server.address 127.0.0.1 --server.headless false \
	  --client.toolbarMode minimal --browser.gatherUsageStats false

# Self-contained repo for one client (their config, stacks, bundle, docs). OUT defaults to ../<client>-nova-platform.
handover: check-client
	@bash scripts/handover.sh $(CLIENT) $(OUT)

check-client:
	@test -n "$(CLIENT)" || (echo "Set CLIENT=<folder under clients/>"; exit 1)
	@test -f "$(CONFIG)" || (echo "Missing $(CONFIG). Copy clients/_template first."; exit 1)
	@if [ -n "$(ENV)" ]; then test -f "$(ENV_FILE)" || { echo "Missing $(ENV_FILE). Environments: $(ENV_LIST)"; exit 1; }; \
	elif [ -n "$(ENV_LIST)" ] && [ -n "$(filter-out $(NO_ENV_GOALS),$(or $(MAKECMDGOALS),help))" ]; then echo "$(CLIENT) has several environments: add ENV=<$(subst $() ,|,$(strip $(ENV_LIST)))>"; exit 1; fi

# For the pipeline (.github/workflows): the client's environments, and the Terraform -var flags.
envs: check-client
	@echo $(ENV_LIST)

cfg-vars: check-client
	@echo $(CFG_VARS)

preview: check-client
	@terraform -chdir=infra/stacks/00-preview init -input=false >/dev/null
	@terraform -chdir=infra/stacks/00-preview apply -input=false -auto-approve $(CFG_VARS) | sed -n '/^Outputs:/,$$p'

bootstrap: check-client
	@test -x bootstrap/bootstrap.sh || { echo "State storage is already set up for every environment (environments/<env>/backend.hcl). Infrastructure changes go through the pipeline: docs/CICD.md."; exit 1; }
	./bootstrap/bootstrap.sh $(CLIENT) $(ENV)

init: check-client
	$(TF) init -reconfigure -backend-config=$(SDIR)/backend.hcl -backend-config=key=$(STACK).tfstate

plan: init
	$(TF) plan $(VARS) -out=$(STACK).tfplan

apply: plan
	$(TF) apply $(STACK).tfplan

# Cost alerts before anything that costs money (resource group + cost-control module only).
budget: check-client
	$(MAKE) init CLIENT=$(CLIENT) STACK=10-azure
	terraform -chdir=infra/stacks/10-azure apply $(CFG_VARS) \
	  -target=module.foundation.azurerm_resource_group.this -target=module.cost_control \
	  || (echo ""; \
	      echo "Hint: '401 Unauthorized' on a budget usually means Cost Management is not ready for this"; \
	      echo "subscription yet (new or Free Trial). Upgrade to Pay-As-You-Go, open Cost Management once"; \
	      echo "in the portal, run 'az login' again and retry, or wait a few hours (up to 48h). To go on"; \
	      echo "now, set cost.subscription_budget: 0 in config.yaml. See docs/ONBOARDING.md, Troubleshooting."; \
	      exit 1)

# Several steps in order, stopping at the first failure (scripts/up.sh). Steps:
# 10 20 bundle run ingest silver genie automate 30. STEPS=10-genie (default), 10,20, "bundle run", all.
# PLAN=1 plans the stacks only. Each stack plan is shown and asked y/N unless YES=1.
up: check-client
	@ENV="$(ENV)" STEPS="$(STEPS)" PLAN="$(PLAN)" YES="$(YES)" TARGET="$(TARGET)" MAKE="$(MAKE)" bash scripts/up.sh $(CLIENT)

output: init
	$(TF) output

# Cheapest "paused" state that keeps data and setup: gateway removed, schedules paused.
park: check-client ingest-sync silver-sync
	$(MAKE) destroy CLIENT=$(CLIENT) STACK=30-gateway
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle deploy -t $(TARGET) $(BUNDLE_VARS) --var schedule_status=PAUSED

destroy: init
	@echo "This deletes the client's Nova resources in $(STACK). Ctrl-C within 5 s to stop."; sleep 5
	$(TF) destroy $(VARS)

fmt:
	terraform fmt -recursive infra

validate:
	@for s in 00-preview $(STACKS); do echo "== $$s"; terraform -chdir=infra/stacks/$$s init -backend=false -input=false >/dev/null && terraform -chdir=infra/stacks/$$s validate || exit 1; done

bundle-deploy: check-client ingest-sync silver-sync
	$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle deploy -t $(TARGET) $(BUNDLE_VARS)

bundle-run: check-client
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle run -t $(TARGET) nova_nightly $(BUNDLE_VARS)

# Ask → Automate (only if automate.enabled): create the _nova bookkeeping tables.
automate-setup: check-client
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle run -t $(TARGET) nova_automate_setup $(BUNDLE_VARS)

genie-space: check-client
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) $(PYTHON) scripts/genie_space.py \
	  --config bundle/genie/space.yaml \
	  --catalog $$($(DBX_OUT) catalog_name) \
	  --warehouse-id $$($(DBX_OUT) warehouse_id) \
	  --users-group "$$(terraform -chdir=$(CURDIR)/infra/stacks/20-databricks output -json group_names | $(PYTHON) -c 'import json,sys;print(json.load(sys.stdin)["users"])')"

# ── Ingestion with dlt (docs/INGESTION.md) ─────────────────────────────────────
# Check the client's tables file, copy it into the bundle (git-ignored there) and render
# one scheduled job per schedule in it (bundle/resources/nova_ingest_schedules.job.yml,
# git-ignored too). No file: clear any stale copies, so nova-ingest loads nothing.
INGEST_JOBS = bundle/resources/nova_ingest_schedules.job.yml
ingest-sync: check-client
	@mkdir -p $(INGEST_DIR)/tables
	@if [ -f "$(INGEST_FILE)" ]; then \
	  $(PYTHON) $(INGEST_DIR)/ingest_config.py "$(INGEST_FILE)" && cp "$(INGEST_FILE)" $(INGEST_DIR)/tables/ingestion.yaml && \
	  $(PYTHON) $(INGEST_DIR)/schedule_jobs.py "$(INGEST_FILE)" bundle/resources/nova_ingest.job.yml $(INGEST_JOBS); \
	else \
	  rm -f $(INGEST_DIR)/tables/ingestion.yaml $(INGEST_JOBS); echo "No $(INGEST_FILE): nova-ingest has nothing to load."; \
	fi

ingest-check: check-client
	$(PYTHON) $(INGEST_DIR)/ingest_config.py "$(INGEST_FILE)"

# Mocked end-to-end run on your machine: SQLite "ERP" + mock public API -> DuckDB.
# Needs: pip install -r bundle/src/ingest/dlt/requirements-local.txt
ingest-demo:
	$(PYTHON) $(INGEST_DIR)/mock/demo.py --landing $(LANDING)

# Every other source type on your machine, all mocked: a folder of files, SFTP, SharePoint
# (mock Graph), HubSpot and Salesforce (presets), plus schedules. Needs requirements-local.txt.
ingest-demo-sources:
	$(PYTHON) $(INGEST_DIR)/mock/demo_sources.py --landing $(LANDING)

# Local dashboard (Streamlit) over what nova-ingest loaded: run status, history, per-table
# columns, batches and a sample. On your machine only, with your own login; reads through the
# client's warehouse. Needs: pip install -r bundle/src/ingest/dlt/requirements-dashboard.txt
ingest-dashboard: check-client
	@[ "$(DASHBOARD)" = "true" ] || { echo "The dashboard is off for $(CLIENT): set ingestion.dashboard: true in $(CONFIG)."; exit 1; }
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	$(PYTHON) -m streamlit run $(INGEST_DIR)/dashboard.py --server.headless false --client.toolbarMode minimal --browser.gatherUsageStats false -- --tables-file "$(INGEST_FILE)" --platform $(PLATFORM) \
	  --host $$($(DBX_OUT) workspace_url) --warehouse-id $$($(DBX_OUT) warehouse_id) --catalog $$($(DBX_OUT) catalog_name)

# The same dashboard over the mocked demo (run make ingest-demo first). No cloud.
ingest-dashboard-demo:
	$(PYTHON) -m streamlit run $(INGEST_DIR)/dashboard.py --server.headless false --client.toolbarMode minimal --browser.gatherUsageStats false -- --tables-file $(INGEST_DIR)/mock/.demo/ingestion.yaml --platform duckdb --duckdb-file $(INGEST_DIR)/mock/.demo/lake.duckdb

ingest-discover: check-client
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle run -t $(TARGET) nova_ingest $(BUNDLE_VARS) --params "mode=discover,only=$(ONLY)"

ingest-run: check-client
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle run -t $(TARGET) nova_ingest $(BUNDLE_VARS) --params "mode=load,only=$(ONLY),schedule=$(SCHEDULE)"

# End to end into bronze: load the tables in e2e.only (ingestion.yaml), then check each
# has rows and every metadata column. Fails if not. No tables file: nothing to do.
ingest-e2e: check-client
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	@if [ ! -f "$(INGEST_FILE)" ]; then echo "No $(INGEST_FILE): ingestion is off, skipping."; exit 0; fi; \
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle run -t $(TARGET) nova_ingest $(BUNDLE_VARS) --params "mode=e2e,only=$(ONLY)"

# Local runner: the sources with runs_on: local (a database only this machine reaches), read
# here and loaded straight to bronze through the SQL warehouse (az login + DATABRICKS_HOST).
# Secrets come from NOVA_SECRET_<NAME> environment variables.
MODE ?= load
ingest-local: check-client
	@[ -f "$(INGEST_FILE)" ] || { echo "No $(INGEST_FILE)."; exit 1; }
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	cd $(INGEST_DIR) && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) $(PYTHON) run.py --runner local --platform databricks \
	  --tables-file "$(INGEST_FILE)" --catalog $$($(DBX_OUT) catalog_name) --warehouse-id $$($(DBX_OUT) warehouse_id) \
	  --mode $(MODE) --only "$(ONLY)"

# ── Silver layer with dbt (docs/SILVER.md) ─────────────────────────────────────
# Copy the client's dbt project into the bundle (git-ignored there). No project yet:
# an empty one, so nova-silver has nothing to do instead of failing.
silver-sync: check-client
	@rm -rf bundle/src/silver/transforms && mkdir -p $(SILVER_COPY)
	@if [ -f "$(SILVER_SRC)/dbt_project.yml" ]; then \
	  (cd "$(SILVER_SRC)" && tar cf - --exclude=./target --exclude=./logs --exclude=./dbt_packages --exclude=./.nova --exclude=./profiles .) | (cd $(SILVER_COPY) && tar xf -); \
	else \
	  cp $(SILVER_DIR)/empty_project/dbt_project.yml $(SILVER_COPY)/; echo "No $(SILVER_SRC): nova-silver has nothing to run (make scaffold drafts it)."; \
	fi

# Draft (or refresh) the silver dbt project from what is in bronze. Reads the client's
# bronze + ops through the warehouse with your own login; writes only files in
# clients/<client>/<transforms_dir>/. Never overwrites a file you changed.
# Needs: pip install -r bundle/src/silver/requirements-local.txt
scaffold: check-client
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	$(PYTHON) $(SILVER_DIR)/scaffold.py --out "$(SILVER_SRC)" --tables-file "$(INGEST_FILE)" --platform $(PLATFORM) \
	  --host $$($(DBX_OUT) workspace_url) --warehouse-id $$($(DBX_OUT) warehouse_id) --catalog $$($(DBX_OUT) catalog_name) \
	  --only "$(ONLY)" --reset "$(RESET)" $(if $(DRY),--dry-run)

# Run the client's dbt project in their workspace (dbt build: models, snapshots, tests).
# Also the silver step of make up. No project: nothing to do.
silver: check-client
	@$(MAKE) init CLIENT=$(CLIENT) STACK=20-databricks >/dev/null
	@if [ ! -f "$(SILVER_SRC)/dbt_project.yml" ]; then echo "No $(SILVER_SRC)/dbt_project.yml: no silver layer yet (make scaffold), skipping."; exit 0; fi; \
	cd bundle && DATABRICKS_HOST=$$($(DBX_OUT) workspace_url) databricks bundle run -t $(TARGET) nova_silver $(BUNDLE_VARS)

# Mocked: the ingestion demo, then scaffold + dbt build on DuckDB, edits kept on redraft. No cloud.
# Needs: pip install -r bundle/src/ingest/dlt/requirements-local.txt -r bundle/src/silver/requirements-local.txt
scaffold-demo:
	$(PYTHON) $(SILVER_DIR)/mock/demo.py
