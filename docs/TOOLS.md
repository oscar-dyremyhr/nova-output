# Tools and accounts needed to deploy

Whoever runs the deploy (Nova, or a client who deploys themselves) needs the tools below
on one machine. People who only **use** Nova need nothing installed: a browser and Claude,
ChatGPT or Teams.

Check everything at once from the repo folder:

```bash
make doctor
```

It prints one line per tool (ok / FAIL / warn), checks the minimum versions and whether
you are signed in to Azure, and exits non-zero if something required is missing.

## What you need

| Tool | Minimum | Used for |
|---|---|---|
| git | 2.30 | Cloning this repo, committing the client's `config.yaml` |
| make | 3.81 | Every step (`make preview`, `make apply`, …) |
| bash | 3.2 | `bootstrap/bootstrap.sh`, `scripts/doctor.sh` |
| Terraform | 1.9 | Stacks 00-30 |
| Azure CLI (`az`) | 2.60 | Sign-in for Terraform and the bootstrap script |
| Databricks CLI (`databricks`) | 0.250 **(verify minimum for bundles with serverless environments)** | `make bundle-deploy`, `bundle-run`, `automate-setup` |
| jq | 1.6 | Bootstrap script |
| Python | 3.10 | `make genie-space` |
| Python packages `databricks-sdk`, `pyyaml` | latest | `make genie-space` |
| Python 3.10–3.14 + `ui/onboard/requirements.txt` | latest | `make onboard` (local onboarding app) |
| Python 3.10–3.14 + `bundle/src/ingest/dlt/requirements-dashboard.txt` | dlt 1.32 has no build for 3.15 yet | `make ingest-demo`, `make ingest-dashboard`. Use a venv and pass it: `make ... PYTHON=~/.venvs/nova-ingest/bin/python` |

## macOS

1. **Homebrew** first, if `brew` is not found (https://brew.sh):

   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   # The installer prints two lines to add brew to your PATH. On Apple silicon they are:
   echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile
   eval "$(/opt/homebrew/bin/brew shellenv)"
   ```

2. **Tools.** Terraform and the Databricks CLI come from their makers' taps, not from
   Homebrew core (Terraform left core after its licence change):

   ```bash
   brew install git jq azure-cli
   brew tap hashicorp/tap
   brew tap databricks/tap
   brew install hashicorp/tap/terraform databricks/tap/databricks
   ```

   If brew refuses a tap and asks you to trust it, run `brew trust hashicorp/tap` and
   `brew trust databricks/tap`, then install again (seen on a Mac 2026-11-18).
   `make` and `bash` come with the Xcode command line tools (`xcode-select --install`).

3. **Python packages:**

   ```bash
   python3 -m pip install --user databricks-sdk pyyaml
   ```

   If pip says "externally-managed-environment", use a virtual environment instead:
   `python3 -m venv ~/.venvs/nova && source ~/.venvs/nova/bin/activate && pip install databricks-sdk pyyaml`
   (activate it again in each new terminal before `make genie-space`).

## Windows

The Makefile and scripts use bash, so run them in **WSL** (Windows Subsystem for Linux)
and follow the Linux steps inside it:

```powershell
wsl --install -d Ubuntu      # in an admin PowerShell, then restart and open "Ubuntu"
```

Native Windows without WSL is not supported. You can install the tools with winget
(`Microsoft.AzureCLI`, `Hashicorp.Terraform`, `Databricks.DatabricksCLI`, `jqlang.jq`,
`Python.Python.3.12`, `Git.Git`), but you would still need bash and make (for example Git
Bash + `ezwinports.make`) **(verify; not tested)**.

## Linux (Ubuntu / Debian, also inside WSL)

```bash
sudo apt-get update && sudo apt-get install -y git make jq curl gpg lsb-release python3 python3-venv

# Azure CLI
curl -sL https://aka.ms/InstallAzureCLIDeb | sudo bash

# Terraform (HashiCorp apt repo)
wget -O- https://apt.releases.hashicorp.com/gpg | sudo gpg --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
echo "deb [signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(lsb_release -cs) main" \
  | sudo tee /etc/apt/sources.list.d/hashicorp.list
sudo apt-get update && sudo apt-get install -y terraform

# Databricks CLI
curl -fsSL https://raw.githubusercontent.com/databricks/setup-cli/main/install.sh | sudo sh

# Python packages (newer Ubuntu/Debian need a virtual environment)
python3 -m venv ~/.venvs/nova && source ~/.venvs/nova/bin/activate && pip install databricks-sdk pyyaml
```

Other distributions: same tools, from https://learn.microsoft.com/cli/azure/install-azure-cli,
https://developer.hashicorp.com/terraform/install and https://docs.databricks.com/dev-tools/cli/install.html.

## Accounts and roles (not installable)

Tools are half of it. The person running the deploy also needs these. Details and why:
[CLIENT_PREREQUISITES.md](CLIENT_PREREQUISITES.md).

| What | Needed from | Notes |
|---|---|---|
| Azure subscription, **Pay-As-You-Go** (or EA/MCA) with a payment method | Bootstrap | A Free Trial without a card fails at `make budget` (401) and has low quotas. |
| **Owner** on the subscription | Bootstrap, stack 10 | Creates resources and role assignments. |
| **Global Administrator** in Entra ID | Stack 10 | App registrations, groups, admin consent. |
| **Databricks account admin** | Stack 20 | First Global Admin to sign in at https://accounts.azuredatabricks.net. |
| **Metastore admin** | Stack 20 | Account console > Catalog > metastore > Configuration. Needed for storage credentials, external locations and system-schema grants. |
| SSH key or HTTPS access to this repo on GitHub | Clone | `git clone git@github.com:oscar-dyremyhr/nova-platform.git` |

Sign in before `make bootstrap`:

```bash
az login --tenant <tenant-id>
az account set --subscription <subscription-id>
```
