#!/usr/bin/env python3
"""Create or update the client's Genie space and give the users group access.

(verify) Uses the Genie management REST API (/api/2.0/genie/spaces). The request
shape below follows the public-preview API as understood in Nov 2026; check the
current API reference before relying on it. If it fails, create the space in the
UI (runbook step 7b) using bundle/genie/space.yaml as the checklist.

Auth: the Databricks CLI / SDK default chain (DATABRICKS_HOST + az login works).
Needs: pip install databricks-sdk pyyaml
"""

import argparse
import json
import sys
import uuid

import yaml
from databricks.sdk import WorkspaceClient


def load_config(path: str, catalog: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f.read().replace("${catalog}", catalog))


def serialized_space(cfg: dict) -> str:
    # (verify) field names of serialized_space
    return json.dumps(
        {
            "version": 1,
            "config": {
                "sample_questions": [
                    {"id": uuid.uuid4().hex, "question": [q]} for q in cfg.get("sample_questions", [])
                ]
            },
            "data_sources": {"tables": [{"identifier": t} for t in sorted(cfg["tables"])]},
            "instructions": {
                "text_instructions": [{"id": uuid.uuid4().hex, "content": [cfg.get("instructions", "")]}]
            },
        }
    )


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--config", required=True)
    p.add_argument("--catalog", required=True)
    p.add_argument("--warehouse-id", required=True)
    p.add_argument("--users-group", required=True, help="Group that may ask questions (CAN_RUN).")
    args = p.parse_args()

    cfg = load_config(args.config, args.catalog)
    w = WorkspaceClient()
    api = w.api_client

    # The space points at metric views the bundle creates. Stop early with a clear
    # message instead of the API's "Failed to fetch tables for the agent".
    missing = []
    for t in sorted(cfg["tables"]):
        try:
            w.tables.get(t)
        except Exception:  # NotFound, or no access: both mean "not usable yet"
            missing.append(t)
    if missing:
        print("These tables or metric views do not exist yet (or you cannot see them):", file=sys.stderr)
        for t in missing:
            print(f"  - {t}", file=sys.stderr)
        print(
            "Run the bundle first (runbook step 10):\n"
            "  make bundle-deploy CLIENT=<client>\n"
            "  make bundle-run    CLIENT=<client>\n"
            "then run make genie-space again.",
            file=sys.stderr,
        )
        return 2

    existing = api.do("GET", "/api/2.0/genie/spaces").get("spaces", [])
    match = next((s for s in existing if s.get("title") == cfg["title"]), None)
    body = {
        "title": cfg["title"],
        "description": cfg.get("description", ""),
        "warehouse_id": args.warehouse_id,
        "serialized_space": serialized_space(cfg),
    }

    if match:
        space_id = match["space_id"]
        api.do("PATCH", f"/api/2.0/genie/spaces/{space_id}", body=body)
        print(f"Updated Genie space {space_id}")
    else:
        space_id = api.do("POST", "/api/2.0/genie/spaces", body=body)["space_id"]
        print(f"Created Genie space {space_id}")

    # (verify) permissions object type for Genie spaces
    api.do(
        "PATCH",
        f"/api/2.0/permissions/genie/{space_id}",
        body={"access_control_list": [{"group_name": args.users_group, "permission_level": "CAN_RUN"}]},
    )
    print(f"Granted CAN_RUN to {args.users_group}")
    print(f"Open: {w.config.host}/genie/rooms/{space_id}")
    print(f"MCP URL for Claude / ChatGPT (runbook step 12): {w.config.host}/api/2.0/mcp/genie/{space_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
