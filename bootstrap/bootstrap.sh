#!/usr/bin/env bash
# One-time setup per client, run by the client's admin (or Nova with their access)
# BEFORE the first terraform apply:
#   1. checks clients/<client>/config.yaml (no cloud calls),
#   2. checks you are signed in to the right tenant and subscription,
#   3. registers the Azure resource providers Nova uses,
#   4. creates a small resource group + storage account for Terraform state
#      (in the client's own subscription, Entra auth only, versioned),
#   5. writes clients/<client>/backend.hcl and clients/<client>/state.tfvars.json
#      (with environments: clients/<client>/state/<env>/, one state storage per environment).
#
# Usage: ./bootstrap/bootstrap.sh <client-folder> [env]   e.g. ./bootstrap/bootstrap.sh frontstage dev
#        (make bootstrap CLIENT=frontstage ENV=dev). env = a file in clients/<client>/env/.
# Needs: az CLI >= 2.60, terraform >= 1.9, jq.
set -euo pipefail

CLIENT="${1:?usage: bootstrap.sh <client-folder under clients/>}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$ROOT/clients/$CLIENT"
CONFIG="$DIR/config.yaml"
ENV_NAME="${2:-}"
[[ -f "$CONFIG" ]] || { echo "Missing $CONFIG. Copy clients/_template first."; exit 1; }
TFVARS=(-var "config_file=$CONFIG")
OUTDIR="$DIR"
if [[ -n "$ENV_NAME" ]]; then
  ENV_FILE="$DIR/env/$ENV_NAME.yaml"
  [[ -f "$ENV_FILE" ]] || { echo "Missing $ENV_FILE."; exit 1; }
  TFVARS+=(-var "env_file=$ENV_FILE")
  OUTDIR="$DIR/state/$ENV_NAME"
elif [[ -d "$DIR/env" ]]; then
  echo "$CLIENT has several environments (clients/$CLIENT/env/): pass one, e.g. make bootstrap CLIENT=$CLIENT ENV=dev"; exit 1
fi
mkdir -p "$OUTDIR"

echo "==> Checking $CONFIG${ENV_NAME:+ + env/$ENV_NAME.yaml}"
PREVIEW="$ROOT/infra/stacks/00-preview"
terraform -chdir="$PREVIEW" init -input=false >/dev/null
terraform -chdir="$PREVIEW" apply -input=false -auto-approve "${TFVARS[@]}" >/dev/null
B="$(terraform -chdir="$PREVIEW" output -json bootstrap)"
get() { echo "$B" | jq -r ".$1"; }
TENANT_ID="$(get tenant_id)"; SUBSCRIPTION_ID="$(get subscription_id)"; LOCATION="$(get location)"
CLIENT_CODE="$(get client_code)"; ENVIRONMENT="$(get environment)"; PRODUCT="$(get product)"
RG="$(get state_resource_group)"; SKU="$(get state_storage_sku)"; CONTAINER="$(get state_container)"
SOFT_DELETE="$(get state_soft_delete_days)"

echo "==> Checking Azure sign-in"
CURRENT_TENANT="$(az account show --query tenantId -o tsv 2>/dev/null || true)"
if [[ "$CURRENT_TENANT" != "$TENANT_ID" ]]; then
  echo "Signed in to tenant '${CURRENT_TENANT:-none}', need $TENANT_ID. Running az login..."
  az login --tenant "$TENANT_ID" >/dev/null
fi
az account set --subscription "$SUBSCRIPTION_ID"
ME="$(az ad signed-in-user show --query id -o tsv)"
echo "    tenant $TENANT_ID, subscription $SUBSCRIPTION_ID, you are $(az ad signed-in-user show --query userPrincipalName -o tsv)"

echo "==> Registering resource providers (a few minutes the first time)"
PROVIDERS=(Microsoft.App Microsoft.Consumption Microsoft.ContainerRegistry Microsoft.CostManagement
  Microsoft.Databricks Microsoft.EventGrid Microsoft.Insights Microsoft.KeyVault
  Microsoft.ManagedIdentity Microsoft.OperationalInsights Microsoft.Storage)
for p in "${PROVIDERS[@]}"; do az provider register --namespace "$p" >/dev/null; done
for p in "${PROVIDERS[@]}"; do
  until [[ "$(az provider show -n "$p" --query registrationState -o tsv)" == "Registered" ]]; do sleep 10; done
  echo "    $p registered"
done

echo "==> Terraform state storage in $RG"
TAGS=(client="$CLIENT_CODE" environment="$ENVIRONMENT" purpose=terraform-state)
[[ -n "$PRODUCT" ]] && TAGS=(product="$PRODUCT" "${TAGS[@]}")   # naming.product empty = no product tag
az group create -n "$RG" -l "$LOCATION" --tags "${TAGS[@]}" >/dev/null
# Storage account names are global: reuse the one in the RG if it exists.
SA="$(az storage account list -g "$RG" --query '[0].name' -o tsv)"
if [[ -z "$SA" ]]; then
  SA="$(echo "sttf${CLIENT_CODE}${ENVIRONMENT}$(LC_ALL=C tr -dc 'a-z0-9' </dev/urandom | head -c 6)" | cut -c1-24)"
  az storage account create -n "$SA" -g "$RG" -l "$LOCATION" \
    --sku "$SKU" --kind StorageV2 --min-tls-version TLS1_2 \
    --allow-blob-public-access false --allow-shared-key-access false >/dev/null
fi
SA_ID="$(az storage account show -n "$SA" -g "$RG" --query id -o tsv)"
az storage account blob-service-properties update --account-name "$SA" -g "$RG" \
  --enable-versioning true --enable-delete-retention true --delete-retention-days "$SOFT_DELETE" >/dev/null
az role assignment create --assignee-object-id "$ME" --assignee-principal-type User \
  --role "Storage Blob Data Owner" --scope "$SA_ID" >/dev/null 2>&1 || true
echo "    waiting for the role assignment to apply..."
for _ in {1..18}; do
  az storage container create -n "$CONTAINER" --account-name "$SA" --auth-mode login >/dev/null 2>&1 && break
  sleep 10
done
az storage container show -n "$CONTAINER" --account-name "$SA" --auth-mode login >/dev/null

cat > "$OUTDIR/backend.hcl" <<HCL
# Written by bootstrap/bootstrap.sh. Not secret.
tenant_id            = "$TENANT_ID"
subscription_id      = "$SUBSCRIPTION_ID"
resource_group_name  = "$RG"
storage_account_name = "$SA"
container_name       = "$CONTAINER"
use_azuread_auth     = true
HCL

cat > "$OUTDIR/state.tfvars.json" <<JSON
{
  "azure_state": {
    "resource_group_name": "$RG",
    "storage_account_name": "$SA",
    "container_name": "$CONTAINER",
    "key": "10-azure.tfstate"
  }
}
JSON

echo
E="${ENV_NAME:+ ENV=$ENV_NAME}"
echo "Done. Next: make budget CLIENT=$CLIENT$E, then make apply CLIENT=$CLIENT$E STACK=10-azure (docs/ONBOARDING.md)"
