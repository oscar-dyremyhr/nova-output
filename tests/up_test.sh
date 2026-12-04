#!/usr/bin/env bash
# Checks scripts/up.sh step selection, order and stop-on-failure with stand-ins for make
# and terraform (nothing touches a cloud). Run: bash tests/up_test.sh
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
BIN=$(mktemp -d); trap 'rm -rf "$BIN"' EXIT
cat > "$BIN/fakemake" <<'S'
#!/usr/bin/env bash
echo "MAKE $*"; case "$*" in *"$FAIL_ON"*) [ -n "$FAIL_ON" ] && exit 1 ;; esac; exit 0
S
printf '#!/usr/bin/env bash\necho "TF $*"\n' > "$BIN/terraform"
chmod +x "$BIN"/*
up() { (cd "$ROOT" && PATH="$BIN:$PATH" MAKE=fakemake bash scripts/up.sh demo </dev/null 2>&1); }
ran() { grep -E '^(MAKE|TF) ' | sed -E 's/ CLIENT=demo//; s/ TARGET=dev//' | tr '\n' ';'; }
check() { [ "$2" = "$3" ] && echo "ok   $1" || { echo "FAIL $1"; echo "  want: $3"; echo "  got:  $2"; exit 1; }; }

check "default chain" "$(YES=1 up | ran)" \
  "MAKE plan STACK=10-azure;TF -chdir=infra/stacks/10-azure apply -input=false 10-azure.tfplan;MAKE plan STACK=20-databricks;TF -chdir=infra/stacks/20-databricks apply -input=false 20-databricks.tfplan;MAKE bundle-deploy;MAKE bundle-run;MAKE ingest-e2e;MAKE silver;MAKE genie-space;"
check "plan only" "$(PLAN=1 STEPS=all up | ran)" \
  "MAKE plan STACK=10-azure;MAKE plan STACK=20-databricks;MAKE plan STACK=30-gateway;"
check "order + range" "$(STEPS="genie,bundle-run" up | ran)" "MAKE bundle-deploy;MAKE bundle-run;MAKE genie-space;"
out=$(FAIL_ON=bundle-run STEPS=bundle-genie up || true)
check "stops on failure" "$(echo "$out" | ran)" "MAKE bundle-deploy;MAKE bundle-run;"
echo "$out" | grep -q "STEPS=run,ingest,silver,genie" && echo "ok   resume hint" || { echo "FAIL resume hint"; exit 1; }
out=$(STEPS=10 setsid bash -c "cd '$ROOT' && PATH='$BIN:$PATH' MAKE=fakemake bash scripts/up.sh demo" </dev/null 2>&1 || true)
check "no terminal, no YES: no apply" "$(echo "$out" | ran)" "MAKE plan STACK=10-azure;"
for bad in foo genie-10 10-bar; do
  if STEPS=$bad up >/dev/null; then echo "FAIL bad step '$bad' accepted"; exit 1; else echo "ok   rejects '$bad'"; fi
done
