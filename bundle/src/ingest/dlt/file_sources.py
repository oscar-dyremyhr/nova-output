"""File sources for nova-ingest: folders of CSV / JSON / Parquet / Excel files.

Two source types in ingestion.yaml, one code path:

    filesystem  bucket_url is a plain path (a Unity Catalog volume, /Volumes/<catalog>/<schema>/<volume>/...),
                sftp://host/folder (a partner's SFTP server) or az://container/folder
                (another Azure storage account). fsspec does the listing and reading.
    sharepoint  a SharePoint Online document library, through Microsoft Graph with the
                client's own Entra app registration (client credentials, Sites.Selected).

Each table names a glob (`files: orders/*.csv`) and a format. `load: full` reads every
matching file each run; `load: incremental` (or append) reads each new or changed file
once: the runner keeps {file path: modified time} in dlt's state, which lives in the
destination, so serverless runs continue where they stopped.

Readers: csv and xlsx through pandas (types inferred, or `read.types: text`), parquet
through pyarrow, jsonl and json with the standard library. No client code anywhere.
"""

from __future__ import annotations

import fnmatch
import io
import json
import posixpath
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import quote, unquote, urlparse


@dataclass
class FileRef:
    path: str  # relative to the source root (the state key, and the _source_file value)
    modified: datetime  # UTC
    size: int | None
    fetch: Callable[[], bytes]


def _utc(v: Any) -> datetime:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=timezone.utc)
    if isinstance(v, str):
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    return datetime(1970, 1, 1, tzinfo=timezone.utc)


# ── Listers ────────────────────────────────────────────────────────────────────


class FsLister:
    """Local paths, Unity Catalog volumes, SFTP and Azure storage, through fsspec."""

    def __init__(self, root: str, fs: Any, note: str = "") -> None:
        self.root = root.rstrip("/")
        self.fs = fs
        self.note = note  # e.g. a warning that the SFTP host key is not pinned

    def list(self, pattern: str) -> list[FileRef]:
        found = self.fs.glob(f"{self.root}/{pattern}", detail=True)
        out = []
        for full, info in sorted(found.items()):
            if info.get("type") == "directory":
                continue
            rel = posixpath.relpath(full, self.root) if full.startswith(self.root) else full
            mtime = info.get("mtime", info.get("last_modified", info.get("LastModified")))
            out.append(FileRef(rel, _utc(mtime), info.get("size"), lambda full=full: self.fs.cat_file(full)))
        return out


def _sftp_key(text: str):
    import paramiko

    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return cls.from_private_key(io.StringIO(text))
        except Exception:  # noqa: BLE001
            continue
    raise ValueError("sftp.key_secret: not an OpenSSH/PEM private key (ed25519, ecdsa or rsa)")


def fs_lister(settings: dict[str, Any], secret: Callable[[str], str], base_dir: Path, seed_dir: Callable[[], str]) -> FsLister:
    import fsspec

    if settings.get("seed"):
        return FsLister(seed_dir(), fsspec.filesystem("file"))
    url = str(settings["bucket_url"])
    scheme = url.split("://", 1)[0] if "://" in url else ""
    if scheme in ("", "file"):
        path = Path(url.split("://", 1)[-1])
        path = path if path.is_absolute() else (base_dir / path).resolve()
        return FsLister(str(path), fsspec.filesystem("file"))
    parsed = urlparse(url)
    if scheme == "sftp":
        sftp = settings.get("sftp") or {}
        kw: dict[str, Any] = {"username": sftp["username"], "port": int(sftp.get("port") or parsed.port or 22)}
        if sftp.get("password_secret"):
            kw["password"] = secret(sftp["password_secret"])
        if sftp.get("key_secret"):
            kw["pkey"] = _sftp_key(secret(sftp["key_secret"]))
        kw.update({"look_for_keys": False, "allow_agent": False, "timeout": 30})
        fs = fsspec.filesystem("sftp", host=parsed.hostname, skip_instance_cache=True, **kw)
        note = ""
        server_key = fs.client.get_transport().get_remote_server_key()
        if sftp.get("host_key"):
            want_type, want_b64 = str(sftp["host_key"]).split()[:2]
            if (server_key.get_name(), server_key.get_base64()) != (want_type, want_b64):
                fs.client.close()
                raise ValueError(f"sftp {parsed.hostname}: host key does not match sftp.host_key (refusing to read)")
        else:
            note = (
                f"sftp {parsed.hostname}: host key not pinned; add sftp.host_key: \"{server_key.get_name()} {server_key.get_base64()}\""
            )
        return FsLister(parsed.path or "/", fs, note)
    if scheme in ("az", "abfs", "abfss"):
        az = settings.get("azure") or {}
        kw = {"account_name": az["account_name"]}
        if az.get("sas_token_secret"):
            kw["sas_token"] = secret(az["sas_token_secret"])
        elif az.get("account_key_secret"):
            kw["account_key"] = secret(az["account_key_secret"])
        elif az.get("client_secret_secret"):
            kw.update(tenant_id=az["tenant_id"], client_id=az["client_id"], client_secret=secret(az["client_secret_secret"]))
        else:
            kw["anon"] = False  # DefaultAzureCredential (verify on serverless; prefer a UC volume path)
        fs = fsspec.filesystem("abfs", **kw)
        container = parsed.netloc.split("@")[0]
        return FsLister(f"{container}{parsed.path}".rstrip("/"), fs)
    raise ValueError(f"bucket_url scheme {scheme}:// is not supported")


class SharePointLister:
    """One SharePoint Online document library, through Microsoft Graph (client credentials).

    `files` is "<library>/<folder>/<glob>", e.g. "Shared Documents/Finance/Budget/*.xlsx".
    The glob matches file names in that one folder (not subfolders). (verify) against a
    real tenant: Sites.Selected grant, drive lookup by library name, paging.
    """

    def __init__(self, settings: dict[str, Any], secret: Callable[[str], str]) -> None:
        import requests

        self.http = requests.Session()
        self.graph = str(settings.get("graph_url", "https://graph.microsoft.com/v1.0")).rstrip("/")
        login = str(settings.get("login_url", "https://login.microsoftonline.com")).rstrip("/")
        token = self.http.post(
            f"{login}/{settings['tenant_id']}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": settings["client_id"],
                "client_secret": secret(settings["client_secret_secret"]),
                "scope": "https://graph.microsoft.com/.default",
            },
            timeout=60,
        )
        token.raise_for_status()
        self.http.headers["Authorization"] = f"Bearer {token.json()['access_token']}"
        site = urlparse(settings["site"])
        self.site_id = self._get(f"/sites/{site.hostname}:{site.path.rstrip('/')}")["id"]
        self.drives = self._all(f"/sites/{self.site_id}/drives")
        self.note = ""

    def _get(self, path: str) -> dict[str, Any]:
        r = self.http.get(path if path.startswith("http") else self.graph + path, timeout=120)
        r.raise_for_status()
        return r.json()

    def _all(self, path: str) -> list[dict[str, Any]]:
        out, page = [], self._get(path)
        while True:
            out.extend(page.get("value", []))
            if not page.get("@odata.nextLink"):
                return out
            page = self._get(page["@odata.nextLink"])

    def _drive(self, library: str) -> str:
        for d in self.drives:
            web_name = unquote(str(d.get("webUrl", "")).rstrip("/").rsplit("/", 1)[-1])
            if library.lower() in (str(d.get("name", "")).lower(), web_name.lower()):
                return d["id"]
        names = ", ".join(sorted(str(d.get("name")) for d in self.drives))
        raise ValueError(f"SharePoint library '{library}' not found on the site (libraries: {names})")

    def list(self, pattern: str) -> list[FileRef]:
        library, _, rest = pattern.strip("/").partition("/")
        folder, glob = posixpath.split(rest)
        drive = self._drive(library)
        where = f"/drives/{drive}/root:/{quote(folder)}:/children" if folder else f"/drives/{drive}/root/children"
        out = []
        for item in self._all(where):
            if "file" not in item or not fnmatch.fnmatch(item["name"], glob or "*"):
                continue
            url = item.get("@microsoft.graph.downloadUrl")
            item_id = item["id"]

            def fetch(url=url, item_id=item_id, drive=drive) -> bytes:
                r = self.http.get(url or f"{self.graph}/drives/{drive}/items/{item_id}/content", timeout=300)
                r.raise_for_status()
                return r.content

            path = posixpath.join(library, folder, item["name"])
            out.append(FileRef(path, _utc(item.get("lastModifiedDateTime")), item.get("size"), fetch))
        return sorted(out, key=lambda f: f.path)


def make_lister(src: Any, secret: Callable[[str], str], base_dir: Path, here: Path):
    if src.type == "sharepoint":
        return SharePointLister(src.settings, secret)

    def seed_dir() -> str:
        import importlib
        import sys

        folder = tempfile.mkdtemp(prefix=f"nova_{src.settings['seed']}_")
        sys.path.insert(0, str(here / "mock"))
        importlib.import_module(f"seed_{src.settings['seed']}").seed(folder, **(src.settings.get("seed_options") or {}))
        return folder

    return fs_lister(src.settings, secret, base_dir, seed_dir)


# ── Readers ────────────────────────────────────────────────────────────────────


def _dig(obj: Any, path: str) -> Any:
    for part in [p for p in path.split(".") if p]:
        obj = obj[part]
    return obj


def _frame_rows(df: Any) -> list[dict[str, Any]]:
    df = df.astype(object).where(df.notna(), None)
    return [{str(k): v for k, v in r.items()} for r in df.to_dict("records")]


def read_rows(fmt: str, data: bytes, read: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Rows of one file. read: delimiter, encoding, header, skip_rows, sheet, records, types."""
    text_only = read.get("types") == "text"
    header = 0 if read.get("header", True) else None
    if fmt == "csv":
        import pandas as pd

        df = pd.read_csv(
            io.BytesIO(data),
            sep=read.get("delimiter", ","),
            encoding=read.get("encoding", "utf-8"),
            header=header,
            skiprows=read.get("skip_rows"),
            dtype=str if text_only else None,
            keep_default_na=not text_only,
        )
        yield from _frame_rows(df)
    elif fmt == "xlsx":
        import pandas as pd

        df = pd.read_excel(
            io.BytesIO(data), sheet_name=read.get("sheet", 0), header=header, skiprows=read.get("skip_rows"),
            dtype=str if text_only else None, engine="openpyxl",
        )
        yield from _frame_rows(df)
    elif fmt == "parquet":
        import pyarrow.parquet as pq

        yield from pq.read_table(io.BytesIO(data)).to_pylist()
    elif fmt == "jsonl":
        for line in data.decode(read.get("encoding", "utf-8")).splitlines():
            if line.strip():
                yield json.loads(line)
    elif fmt == "json":
        doc = json.loads(data.decode(read.get("encoding", "utf-8")))
        doc = _dig(doc, read["records"]) if read.get("records") else doc
        yield from (doc if isinstance(doc, list) else [doc])
    else:
        raise ValueError(f"format {fmt} is not supported")
