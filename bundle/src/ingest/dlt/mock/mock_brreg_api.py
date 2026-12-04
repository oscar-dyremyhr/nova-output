"""A local stand-in for a public REST API, shaped like Brønnøysundregistrene's
Enhetsregisteret (data.brreg.no/enhetsregisteret/api/enheter): HAL-style JSON with
`_embedded.enheter` and a `page` block, page-number paging, and a
`fraRegistreringsdatoEnhetsregisteret` filter that the incremental load uses.

Fake companies only, generated deterministically. The real API is keyless and
public; docs/examples/ingestion-sources.yaml points the same config at it.

    python mock_brreg_api.py --port 8765    # then GET http://127.0.0.1:8765/enhetsregisteret/api/enheter
"""

import argparse
import json
import random
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

_rnd = random.Random(7)
# Field names follow the real API (Norwegian); the fake values are in English.
_FORMER = [("AS", "Private limited company"), ("ENK", "Sole proprietorship"), ("ASA", "Public limited company"), ("NUF", "Norwegian branch of a foreign company")]
_KOMMUNER = [("0301", "OSLO"), ("4601", "BERGEN"), ("5001", "TRONDHEIM"), ("1103", "STAVANGER"), ("5501", "TROMSØ")]
_NACE = [("47.111", "Retail sale in non-specialised stores, mainly food"), ("56.101", "Restaurants and cafés"), ("62.010", "Computer programming")]


def make_enheter(n: int, start: date = date(2025, 1, 2)) -> list[dict]:
    out = []
    for i in range(n):
        kode, besk = _rnd.choice(_FORMER)
        knr, kommune = _rnd.choice(_KOMMUNER)
        nace = _rnd.choice(_NACE)
        out.append(
            {
                "organisasjonsnummer": str(910_000_000 + i * 37),
                "navn": f"MOCK FJORD TRADING {i} {kode}",
                "organisasjonsform": {"kode": kode, "beskrivelse": besk},
                "registreringsdatoEnhetsregisteret": (start + timedelta(days=i // 3)).isoformat(),
                "registrertIMvaregisteret": i % 3 == 0,
                "naeringskode1": {"kode": nace[0], "beskrivelse": nace[1]},
                "antallAnsatte": _rnd.randint(0, 250),
                "forretningsadresse": {"land": "Norway", "landkode": "NO", "postnummer": f"{_rnd.randint(1, 9999):04d}", "kommunenummer": knr, "kommune": kommune, "adresse": [f"{i} Mock Street"]},
                "konkurs": False,
                "underAvvikling": False,
            }
        )
    return out


ENHETER = make_enheter(240)


def add_enheter(n: int) -> None:
    last = date.fromisoformat(ENHETER[-1]["registreringsdatoEnhetsregisteret"])
    more = make_enheter(len(ENHETER) + n, start=date(2025, 1, 2))[len(ENHETER):]
    for k, e in enumerate(more):
        e["registreringsdatoEnhetsregisteret"] = (last + timedelta(days=1 + k // 5)).isoformat()
    ENHETER.extend(more)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path.rstrip("/") != "/enhetsregisteret/api/enheter":
            self.send_error(404)
            return
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        size, page = min(int(q.get("size", 20)), 100), int(q.get("page", 0))
        rows = ENHETER
        if "fraRegistreringsdatoEnhetsregisteret" in q:
            rows = [e for e in rows if e["registreringsdatoEnhetsregisteret"] >= q["fraRegistreringsdatoEnhetsregisteret"]]
        if "kommunenummer" in q:
            rows = [e for e in rows if e["forretningsadresse"]["kommunenummer"] == q["kommunenummer"]]
        total_pages = (len(rows) + size - 1) // size
        chunk = rows[page * size : (page + 1) * size]
        body = {"page": {"size": size, "totalElements": len(rows), "totalPages": total_pages, "number": page}}
        if chunk:
            body["_embedded"] = {"enheter": chunk}  # the real API leaves _embedded out on an empty page
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # quiet
        pass


def serve(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8765)
    a = p.parse_args()
    print(f"Mock Enhetsregisteret on http://127.0.0.1:{a.port}/enhetsregisteret/api/enheter (Ctrl-C to stop)")
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
