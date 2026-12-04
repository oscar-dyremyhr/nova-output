"""Local stand-ins for three SaaS APIs, so the presets and the SharePoint source can be
tested with no account anywhere. Fake data only, English, deterministic.

    HubSpot     GET  /crm/v3/objects/<object>?limit&after&properties   (bearer token)
                     -> {results: [{id, properties: {...}}], paging: {next: {after}}}
    Salesforce  POST /services/oauth2/token   (client credentials)
                GET  /services/data/v62.0/query?q=SELECT ... FROM Account [WHERE SystemModstamp > <iso Z> ORDER BY ...]
                     -> {records, done, nextRecordsUrl}; refuses a datetime that is not YYYY-MM-DDThh:mm:ssZ
    SharePoint  POST /login/<tenant>/oauth2/v2.0/token, GET /graph/v1.0/sites/..., /drives/..., /download/...
                     serves the files in a local folder as one document library ("Documents")

    python mock_saas_api.py --port 8766 --sharepoint-folder <folder>
"""

from __future__ import annotations

import argparse
import json
import random
import re
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

TOKEN = "mock-token"
STATE: dict = {"contacts": [], "accounts": [], "sharepoint": None, "port": 0}
_rnd = random.Random(11)
_FIRST = ["Ada", "Ola", "Kari", "Lars", "Ingrid", "Nils", "Sofie", "Emil"]
_LAST = ["Hansen", "Berg", "Lie", "Dahl", "Moen", "Bakke"]
_INDUSTRY = ["Retail", "Energy", "Shipping", "Software", "Seafood"]


def make_contacts(n: int) -> list[dict]:
    return [
        {
            "id": str(1000 + i),
            "properties": {
                "email": f"mock.contact{i}@example.com",
                "firstname": _rnd.choice(_FIRST),
                "lastname": _rnd.choice(_LAST),
                "lifecyclestage": _rnd.choice(["lead", "customer", "opportunity"]),
                "lastmodifieddate": f"2026-10-{1 + i % 28:02d}T10:00:00.000Z",
                "hs_object_id": str(1000 + i),
            },
            "createdAt": "2026-01-01T00:00:00.000Z",
            "updatedAt": f"2026-10-{1 + i % 28:02d}T10:00:00.000Z",
            "archived": False,
        }
        for i in range(n)
    ]


def _sf_time(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000+0000")  # the format Salesforce returns


def make_accounts(n: int, start: datetime = datetime(2026, 9, 1, tzinfo=timezone.utc)) -> list[dict]:
    return [
        {
            "Id": f"001MOCK{i:08d}",
            "Name": f"Mock Nordic Account {i}",
            "Industry": _rnd.choice(_INDUSTRY),
            "BillingCity": _rnd.choice(["Oslo", "Bergen", "Trondheim", "Stockholm"]),
            "SystemModstamp": _sf_time(start + timedelta(hours=i)),
        }
        for i in range(n)
    ]


def touch_accounts(ids: list[int], when: datetime) -> None:
    """Change some accounts (new SystemModstamp), as an edit in Salesforce would."""
    for i in ids:
        STATE["accounts"][i]["Industry"] = "Changed industry"
        STATE["accounts"][i]["SystemModstamp"] = _sf_time(when)


def add_accounts(n: int, when: datetime) -> None:
    start = len(STATE["accounts"])
    for a in make_accounts(n, when):
        a["Id"] = f"001MOCK{start:08d}"
        a["Name"] = f"Mock Nordic Account {start}"
        STATE["accounts"].append(a)
        start += 1


_SOQL = re.compile(r"^SELECT (?P<fields>.+?) FROM (?P<obj>\w+)(?: WHERE (?P<cur>\w+) > (?P<val>\S+) ORDER BY \w+)?$", re.I)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _send(self, code: int, body, ctype: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authed(self) -> bool:
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._send(401, {"error": "missing or wrong bearer token"})
            return False
        return True

    def do_POST(self):  # noqa: N802
        url = urlparse(self.path)
        form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode())
        if url.path in ("/services/oauth2/token",) or url.path.endswith("/oauth2/v2.0/token"):
            if form.get("grant_type") != ["client_credentials"] or form.get("client_secret") != ["mock-client-secret"]:
                return self._send(400, {"error": "invalid_client"})
            return self._send(200, {"access_token": TOKEN, "token_type": "Bearer", "instance_url": f"http://127.0.0.1:{STATE['port']}"})
        self._send(404, {"error": "not found"})

    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path.startswith("/download/"):  # SharePoint pre-authenticated download URL: no token
            return self._send(200, (STATE["sharepoint"] / unquote(url.path[len("/download/"):])).read_bytes(), "application/octet-stream")
        if not self._authed():
            return
        m = re.match(r"^/crm/v3/objects/(\w+)$", url.path)
        if m:
            rows = STATE["contacts"] if m.group(1) == "contacts" else []
            after = int(q.get("after", 0))
            limit = min(int(q.get("limit", 10)), 100)
            props = [p for p in q.get("properties", "").split(",") if p]
            page = [{**r, "properties": {k: v for k, v in r["properties"].items() if not props or k in props or k == "hs_object_id"}}
                    for r in rows[after:after + limit]]
            body = {"results": page}
            if after + limit < len(rows):
                body["paging"] = {"next": {"after": str(after + limit), "link": "..."}}
            return self._send(200, body)
        if url.path.startswith("/services/data/v62.0/query"):
            if url.path != "/services/data/v62.0/query":  # nextRecordsUrl: /services/data/v62.0/query/<locator>-<offset>
                soql, offset = STATE["cursors"][url.path.rsplit("/", 1)[1]]
            else:
                soql, offset = q.get("q", ""), 0
            m = _SOQL.match(soql.strip())
            if not m or m.group("obj") != "Account":
                return self._send(400, [{"errorCode": "MALFORMED_QUERY", "message": soql}])
            rows = STATE["accounts"]
            if m.group("val"):
                val = m.group("val")
                if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", val):
                    return self._send(400, [{"errorCode": "MALFORMED_QUERY", "message": f"bad datetime literal {val}"}])
                since = datetime.fromisoformat(val.replace("Z", "+00:00"))
                rows = sorted(
                    (r for r in rows if datetime.strptime(r["SystemModstamp"], "%Y-%m-%dT%H:%M:%S.000+0000").replace(tzinfo=timezone.utc) > since),
                    key=lambda r: r["SystemModstamp"],
                )
            fields = [f.strip() for f in m.group("fields").split(",")]
            page = [{"attributes": {"type": "Account", "url": f"/services/data/v62.0/sobjects/Account/{r['Id']}"}, **{f: r.get(f) for f in fields}}
                    for r in rows[offset:offset + 50]]
            body = {"totalSize": len(rows), "done": offset + 50 >= len(rows), "records": page}
            if not body["done"]:
                loc = f"01gMOCK-{offset + 50}"
                STATE.setdefault("cursors", {})[loc] = (soql, offset + 50)
                body["nextRecordsUrl"] = f"/services/data/v62.0/query/{loc}"
            return self._send(200, body)
        if url.path.startswith("/graph/v1.0/"):
            return self._graph(url.path[len("/graph/v1.0"):])
        self._send(404, {"error": "not found"})

    def _graph(self, path: str):
        root: Path = STATE["sharepoint"]
        if re.match(r"^/sites/[^/]+:/sites/\w+$", path):
            return self._send(200, {"id": "mock-site-1", "displayName": "Mock Finance"})
        if path == "/sites/mock-site-1/drives":
            return self._send(200, {"value": [{"id": "mock-drive-1", "name": "Documents", "webUrl": "https://mock.sharepoint.com/sites/Finance/Shared%20Documents"}]})
        m = re.match(r"^/drives/mock-drive-1/root(?::/(.*):)?/children$", path)
        if m:
            folder = root / unquote(m.group(1) or "")
            items = []
            for f in sorted(folder.iterdir()):
                rel = f.relative_to(root).as_posix()
                item = {"id": rel, "name": f.name, "lastModifiedDateTime": datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
                if f.is_file():
                    item.update(file={}, size=f.stat().st_size)
                    item["@microsoft.graph.downloadUrl"] = f"http://127.0.0.1:{STATE['port']}/download/{quote(rel)}"
                else:
                    item["folder"] = {}
                items.append(item)
            # two pages, to exercise @odata.nextLink
            if len(items) > 1 and "page2" not in self.path:
                return self._send(200, {"value": items[:1], "@odata.nextLink": f"http://127.0.0.1:{STATE['port']}/graph/v1.0{path}?page2=1"})
            return self._send(200, {"value": items[1:] if "page2" in self.path else items})
        self._send(404, {"error": {"code": "itemNotFound", "message": path}})


def serve(port: int, sharepoint_folder: str | None = None, contacts: int = 230, accounts: int = 120) -> ThreadingHTTPServer:
    STATE.update(port=port, contacts=make_contacts(contacts), accounts=make_accounts(accounts),
                 sharepoint=Path(sharepoint_folder) if sharepoint_folder else None, cursors={})
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8766)
    p.add_argument("--sharepoint-folder", default=None)
    a = p.parse_args()
    serve(a.port, a.sharepoint_folder)
    print(f"Mock HubSpot / Salesforce / SharePoint on http://127.0.0.1:{a.port} (Ctrl-C to stop)")
    threading.Event().wait()
