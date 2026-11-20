#!/usr/bin/env bash
# make doctor: checks every tool the deploy needs, and its version.
# Prints one line per tool and exits 1 if anything required is missing or too old.
# Install instructions: docs/TOOLS.md
set -u

fail=0
ok()   { printf '  \033[32mok\033[0m    %-16s %s\n' "$1" "$2"; }
bad()  { printf '  \033[31mFAIL\033[0m  %-16s %s\n' "$1" "$2"; fail=1; }
warn() { printf '  \033[33mwarn\033[0m  %-16s %s\n' "$1" "$2"; }

# version_ge 1.10.2 1.9 -> true
version_ge() { [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -1)" = "$2" ]; }

check() { # name min_version "command that prints the version number"
  local name=$1 min=$2 cmd=$3 v
  if ! command -v "${cmd%% *}" >/dev/null 2>&1; then
    bad "$name" "not installed (need >= $min). See docs/TOOLS.md"
    return
  fi
  v=$(eval "$cmd" 2>/dev/null | grep -Eo '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -1)
  if [ -z "$v" ]; then
    warn "$name" "installed, version unknown (need >= $min)"
  elif version_ge "$v" "$min"; then
    ok "$name" "$v"
  else
    bad "$name" "$v is too old (need >= $min). See docs/TOOLS.md"
  fi
}

echo "Tools"
check git        2.30   "git --version"
check make       3.81   "make --version"
check terraform  1.9.0  "terraform version"
check az         2.60.0 "az version --query '\"azure-cli\"' -o tsv"
check databricks 0.250.0 "databricks --version"
check jq         1.6    "jq --version"
check python3    3.10   "python3 --version"

echo "Python packages (for make genie-space)"
for mod in databricks.sdk yaml; do
  if python3 -c "import $mod" >/dev/null 2>&1; then
    ok "$mod" "importable"
  else
    bad "$mod" "missing: python3 -m pip install --user databricks-sdk pyyaml"
  fi
done

echo "Sign-in (needed from make bootstrap on)"
if command -v az >/dev/null 2>&1 && acct=$(az account show --query '[tenantId, name]' -o tsv 2>/dev/null); then
  ok "az login" "$(echo "$acct" | tr '\n' ' ')"
else
  warn "az login" "not signed in. Run: az login --tenant <tenant-id>"
fi

echo
if [ "$fail" -ne 0 ]; then
  echo "Some required tools are missing or too old. Install guide: docs/TOOLS.md"
  exit 1
fi
echo "All required tools are in place."
