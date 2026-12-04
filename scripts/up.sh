#!/usr/bin/env bash
# make up CLIENT=<client> [ENV=dev|tst|prd] [STEPS=...] [PLAN=1] [YES=1]
#
# Runs several deploy steps in order with one command and stops at the first failure.
# Each step is the same make target you would run by hand, so single-step commands
# (make apply STACK=..., make bundle-deploy, ...) keep working as before.
#
# Steps, in their fixed order:
#   10        make apply STACK=10-azure       (runbook step 7)
#   20        make apply STACK=20-databricks  (runbook step 9)
#   bundle    make bundle-deploy              (runbook step 10)
#   run       make bundle-run                 (runbook step 10)
#   ingest    make ingest-e2e                 (dlt into bronze + checks; skipped without ingestion.yaml)
#   silver    make silver                     (the client's dbt project: dbt build; skipped without clients/<c>/transforms)
#   genie     make genie-space                (runbook step 11)
#   automate  make automate-setup             (optional, needs automate.enabled)
#   30        make apply STACK=30-gateway     (optional, Path B)
#
# STEPS picks which ones (default: 10-genie). Separate with spaces or commas; a range
# "a-b" means every step from a to b in the order above. Steps always run in that
# order, whatever order you type them in.
#   STEPS=10-genie   STEPS=10,20   STEPS="20 bundle run"   STEPS=bundle-genie   STEPS=all
#
# PLAN=1  plan the Terraform stacks only; nothing changes in the cloud, other steps are skipped.
#         A stack that reads an earlier one (20 reads 10) can only be planned once that one is applied.
# YES=1   apply each stack plan without asking. Default: show the plan, then ask y/N per stack.
set -euo pipefail

CLIENT=${1:?usage: up.sh <client>}
STEPS_IN=${STEPS:-10-genie}
PLAN_ONLY=${PLAN:-}
ASSUME_YES=${YES:-}
MAKE_CMD=${MAKE:-make}
TARGET=${TARGET:-dev}
ENV_NAME=${ENV:-}
E="${ENV_NAME:+ ENV=$ENV_NAME}"   # shown in the hints below
if [ "$ENV_NAME" = "prd" ] && [ -n "$ASSUME_YES" ] && [ -z "${CI:-}" ]; then
  echo "YES=1 is refused for ENV=prd outside CI: review each prd plan (or let the pipeline apply it)." >&2
  exit 2
fi

ORDER="10 20 bundle run ingest silver genie automate 30"

pos() { # position of a step in ORDER, or nothing
  local i=0 s
  for s in $ORDER; do i=$((i + 1)); [ "$s" = "$1" ] && { echo $i; return; }; done
  return 0
}

fail_usage() {
  echo "Unknown step '$1'. Steps: $ORDER (ranges like 10-genie, or 'all')." >&2
  exit 2
}

# Turn STEPS into a set of positions.
WANT=" "
for tok in $(echo "$STEPS_IN" | tr ',' ' '); do
  if [ "$tok" = "all" ]; then
    tok="10-30"
  fi
  case "$tok" in
    *-*)
      a=$(pos "${tok%%-*}"); b=$(pos "${tok#*-}")
      [ -n "$a" ] || fail_usage "${tok%%-*}"
      [ -n "$b" ] || fail_usage "${tok#*-}"
      [ "$a" -le "$b" ] || { echo "Range '$tok' runs backwards. Steps go: $ORDER." >&2; exit 2; }
      i=$a; while [ $i -le $b ]; do WANT="$WANT$i "; i=$((i + 1)); done ;;
    *)
      p=$(pos "$tok"); [ -n "$p" ] || fail_usage "$tok"
      WANT="$WANT$p " ;;
  esac
done

RUN=""
i=0
for s in $ORDER; do
  i=$((i + 1))
  case "$WANT" in *" $i "*) RUN="$RUN $s" ;; esac
done
RUN=${RUN# }
[ -n "$RUN" ] || { echo "No steps selected." >&2; exit 2; }

stack_of() {
  case "$1" in 10) echo 10-azure ;; 20) echo 20-databricks ;; 30) echo 30-gateway ;; esac
}

confirm() { # $1 = question. YES=1 answers yes; no terminal answers no.
  [ -n "$ASSUME_YES" ] && return 0
  local ans=""
  if { : < /dev/tty; } 2>/dev/null; then
    printf '%s [y/N] ' "$1" > /dev/tty
    read -r ans < /dev/tty || ans=""
  else
    echo "$1 No terminal to ask on; stopping. Use YES=1 to apply without asking." >&2
    return 1
  fi
  case "$ans" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

DONE=""
CURRENT=""
remaining() { # the steps from CURRENT onwards, as a STEPS= value
  local out="" on="" s
  for s in $RUN; do [ "$s" = "$CURRENT" ] && on=1; [ -n "$on" ] && out="$out,$s"; done
  echo "${out#,}"
}
on_exit() {
  local rc=$?
  [ $rc -eq 0 ] && return
  echo ""
  echo "Stopped at step '$CURRENT'.${DONE:+ Done:$DONE.}"
  echo "Fix it, then go on with: make up CLIENT=$CLIENT$E STEPS=$(remaining)${PLAN_ONLY:+ PLAN=1}"
}
trap on_exit EXIT

if [ -n "$PLAN_ONLY" ]; then
  echo "Plan only for $CLIENT${ENV_NAME:+ ($ENV_NAME)} (nothing is applied): $RUN"
else
  echo "Deploying $CLIENT${ENV_NAME:+ ($ENV_NAME)}, in order: $RUN"
fi

for s in $RUN; do
  CURRENT=$s
  stack=$(stack_of "$s")
  echo ""
  echo "==== step $s${stack:+ ($stack)}"

  if [ -z "$stack" ] && [ -n "$PLAN_ONLY" ]; then
    echo "Skipped: not a Terraform stack, nothing to plan."
    continue
  fi

  case "$s" in
    10|20|30)
      if [ "$s" = 20 ] && [ -z "$PLAN_ONLY" ]; then
        echo "First deploy? Do runbook step 8 (activate the Databricks account, set databricks.account_id) before this one."
      fi
      $MAKE_CMD plan CLIENT="$CLIENT" STACK="$stack"
      if [ -z "$PLAN_ONLY" ]; then
        if confirm "Apply this plan to $stack?"; then
          terraform -chdir=infra/stacks/"$stack" apply -input=false "$stack.tfplan"
        else
          echo "Not applied."; exit 1
        fi
      fi ;;
    bundle)   $MAKE_CMD bundle-deploy  CLIENT="$CLIENT" TARGET="$TARGET" ;;
    run)      $MAKE_CMD bundle-run     CLIENT="$CLIENT" TARGET="$TARGET" ;;
    ingest)   $MAKE_CMD ingest-e2e     CLIENT="$CLIENT" TARGET="$TARGET" ;;
    silver)   $MAKE_CMD silver         CLIENT="$CLIENT" TARGET="$TARGET" ;;
    genie)    $MAKE_CMD genie-space    CLIENT="$CLIENT" ;;
    automate) $MAKE_CMD automate-setup CLIENT="$CLIENT" TARGET="$TARGET" ;;
  esac
  DONE="$DONE $s"
done

echo ""
echo "All done for $CLIENT:$DONE."
