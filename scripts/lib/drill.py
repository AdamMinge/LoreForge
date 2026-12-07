"""Backup/restore drill client (P0-08 T3). Standard library only; run with ``python3 -I``.

  drill.py seed  <origin> <ca.pem> <gm-email> <gm-password-file> <state.json>
  drill.py views <origin> <ca.pem> <state.json> <views.json>
  drill.py compare <before.json> <after.json>

``seed`` builds a realistic campaign through the public API, as real clients do:
- the GM, plus players Ada and Ben in campaign A, Olga, who belongs only to campaign B,
  and Cyd, whose membership in campaign A was revoked (her session stays valid);
- lore with GM secrets, one entry edited twice (history);
- a publication with an image targeted at Ada only, and one for all players;
- server dice rolls and an encounter with a mechanical event.
It records each actor's session (cookie and CSRF token) in the state file (mode 600).

``views`` records what each actor is *authorized* to see: status and body of every read
route, plus the SHA-256 of image bytes fetched through the authorized routes. ``compare``
prints one PASS/FAIL line per view and exits non-zero on any difference.
"""

import hashlib
import http.client
import json
import socket
import ssl
import struct
import sys
import uuid
import zlib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

API = "/api/v1"
SECRET = "DRILL-GM-SECRET"


class Client:
    """One browser-like session over HTTPS to ``origin``, dialled at 127.0.0.1."""

    def __init__(self, origin: str, ca: str, cookie: str = "", csrf: str = "") -> None:
        parts = urlsplit(origin)
        self.origin, self.host, self.port = origin, parts.hostname or "", parts.port or 443
        self.context = ssl.create_default_context(cafile=ca)
        self.cookie, self.csrf = cookie, csrf

    def request(
        self, method: str, path: str, body: Any = None, *, raw: bytes | None = None,
        content_type: str = "application/json",
    ) -> tuple[int, bytes]:
        host, port, context = self.host, self.port, self.context

        class Local(http.client.HTTPSConnection):
            def connect(self) -> None:  # resolve the test name locally, verify it normally
                sock = socket.create_connection(("127.0.0.1", port), timeout=30)
                self.sock = context.wrap_socket(sock, server_hostname=host)

        connection = Local(host, port, context=context, timeout=30)
        headers = {"Accept": "application/json"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if method != "GET":
            headers.update({"Origin": self.origin, "Operation-Id": str(uuid.uuid4())})
            if self.csrf:
                headers["X-CSRF-Token"] = self.csrf
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
        if data is not None:
            headers["Content-Type"] = content_type
        connection.request(method, API + path, body=data, headers=headers)
        response = connection.getresponse()
        payload = response.read()
        for name, value in response.getheaders():
            if name.lower() == "set-cookie" and "lf_session=" in value:
                self.cookie = value.split(";", 1)[0]
        connection.close()
        return response.status, payload

    def ok(self, method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        status, payload = self.request(method, path, body, **kwargs)
        if status >= 300:
            raise SystemExit(f"{method} {path}: {status} {payload[:300]!r}")
        return json.loads(payload) if payload else None


def png(width: int, height: int, seed: int) -> bytes:
    """A small, valid RGB PNG with deterministic content."""
    rows = b"".join(
        b"\x00" + bytes((x * 37 + y * 11 + seed) % 256 for x in range(width * 3))
        for y in range(height)
    )

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data) & 0xFFFFFFFF
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _login(origin: str, ca: str, email: str, password: str) -> Client:
    client = Client(origin, ca)
    client.csrf = client.ok("POST", "/auth/login", {"email": email, "password": password})["csrf_token"]
    return client


def _join(origin: str, ca: str, token: str, name: str) -> Client:
    client = Client(origin, ca)
    account = {"email": f"{name.lower()}@example.test", "password": f"drill-{name}-pw-1234",
               "display_name": name}
    client.csrf = client.ok("POST", "/invitations/redeem", {"token": token, "new_account": account})[
        "csrf_token"
    ]
    return client


def seed(origin: str, ca: str, email: str, password_file: str, state_path: str) -> None:
    gm = _login(origin, ca, email, Path(password_file).read_text().strip())
    a = gm.ok("POST", "/campaigns", {"name": "Drill Campaign", "gm_notes": f"{SECRET} notes"})["id"]
    b = gm.ok("POST", "/campaigns", {"name": "Other Campaign"})["id"]
    players = {}
    for campaign, name in ((a, "Ada"), (a, "Ben"), (b, "Olga"), (a, "Cyd")):
        token = gm.ok("POST", f"/campaigns/{campaign}/invitations", {})["token"]
        players[name] = _join(origin, ca, token, name)
    members = {m["display_name"]: m["membership_id"] for m in gm.ok("GET", f"/campaigns/{a}/members")}
    gm.ok("POST", f"/campaigns/{a}/members/{members['Cyd']}/revoke")

    mill = gm.ok("POST", f"/campaigns/{a}/lore", {
        "title": "Old Mill", "summary": "A ruined mill", "body": "Avoid it at night",
        "gm_secret": f"{SECRET} vampire lair"})
    for revision, summary in ((1, "A ruined mill by the river"), (2, "A burnt mill by the river")):
        gm.ok("PATCH", f"/campaigns/{a}/lore/{mill['id']}",
              {"expected_revision": revision, "summary": summary})
    ferry = gm.ok("POST", f"/campaigns/{a}/lore", {
        "title": "Ferry Toll", "summary": "Two coins per crossing", "gm_secret": f"{SECRET} smugglers"})
    gm.ok("POST", f"/campaigns/{a}/lore", {"title": "Hidden Shrine", "gm_secret": f"{SECRET} unpublished"})
    image = gm.ok("POST", f"/campaigns/{a}/assets?label=Mill%20sketch",
                  raw=png(24, 16, 7), content_type="image/png")
    gm.ok("POST", f"/campaigns/{a}/publications", {
        "source_id": mill["id"], "expected_source_revision": 3, "fields": ["summary", "body"],
        "audience": "selected", "membership_ids": [members["Ada"]], "asset_id": image["id"]})
    gm.ok("POST", f"/campaigns/{a}/publications", {
        "source_id": ferry["id"], "expected_source_revision": 1, "fields": ["summary"],
        "audience": "all_players", "membership_ids": [], "asset_id": None})

    gm.ok("POST", f"/campaigns/{a}/rolls", {"expression": "2d6+1"})
    players["Ada"].ok("POST", f"/campaigns/{a}/rolls", {"expression": "1d20+3"})
    encounter = gm.ok("POST", f"/campaigns/{a}/encounters", {"name": "Mill ambush", "participants": [
        {"name": "Ghoul", "hp_max": 22}, {"name": "Ada's ranger", "hp_max": 18}]})
    ghoul = encounter["participants"][0]["id"]
    gm.ok("POST", f"/campaigns/{a}/encounters/{encounter['id']}/commands", {
        "expected_revision": encounter["revision"],
        "command": {"type": "damage", "participant_id": ghoul, "amount": 5}})

    state = {
        "campaign_a": a, "campaign_b": b, "encounter": encounter["id"], "mill": mill["id"],
        "asset": image["id"],
        "actors": {name: {"cookie": c.cookie, "csrf": c.csrf}
                   for name, c in (("GM", gm), *players.items())},
    }
    Path(state_path).touch(mode=0o600)
    Path(state_path).write_text(json.dumps(state, indent=2))


def _routes(state: dict[str, Any]) -> list[str]:
    a, b = state["campaign_a"], state["campaign_b"]
    return [
        "/me", "/campaigns", f"/campaigns/{a}", f"/campaigns/{b}", f"/campaigns/{a}/members",
        f"/campaigns/{a}/lore", f"/campaigns/{a}/lore/{state['mill']}/revisions",
        f"/campaigns/{a}/publications", f"/campaigns/{a}/assets", f"/campaigns/{a}/feed",
        f"/campaigns/{a}/handouts/search?q=mill", f"/campaigns/{a}/rolls",
        f"/campaigns/{a}/encounters/{state['encounter']}",
        f"/campaigns/{a}/encounters/{state['encounter']}/events",
        f"/campaigns/{a}/invitations",
    ]


def views(origin: str, ca: str, state_path: str, out: str) -> None:
    state = json.loads(Path(state_path).read_text())
    recorded: dict[str, Any] = {}
    for name, session in state["actors"].items():
        client = Client(origin, ca, session["cookie"], session["csrf"])
        for route in _routes(state):
            status, body = client.request("GET", route)
            if status < 400:
                recorded[f"{name} GET {route}"] = {"status": status, "body": body.decode()}
            else:  # refusals carry a fresh request_id: compare the status and the code
                code = json.loads(body)["error"]["code"]
                recorded[f"{name} GET {route}"] = {"status": status, "code": code}
        a = state["campaign_a"]
        binaries = [f"/campaigns/{a}/assets/{state['asset']}/content"]
        status, feed = client.request("GET", f"/campaigns/{a}/feed")
        if status == 200:
            for handout in json.loads(feed)["handouts"]:
                if handout["has_asset"]:
                    binaries.append(f"/campaigns/{a}/handouts/{handout['id']}/asset")
        for route in binaries:
            status, body = client.request("GET", route)
            digest = hashlib.sha256(body).hexdigest() if status == 200 else None
            recorded[f"{name} BYTES {route}"] = {"status": status, "sha256": digest}
    Path(out).write_text(json.dumps(recorded, indent=1, sort_keys=True))


def compare(before_path: str, after_path: str) -> int:
    before = json.loads(Path(before_path).read_text())
    after = json.loads(Path(after_path).read_text())
    failures = 0
    for key in sorted(set(before) | set(after)):
        if before.get(key) == after.get(key):
            continue
        failures += 1
        print(f"FAIL  view differs after restore: {key}")
    allowed = sum(1 for v in before.values() if v.get("status") == 200)
    denied = len(before) - allowed
    print(f"{'PASS' if failures == 0 else 'FAIL'}  {len(before)} authorized views identical "
          f"({allowed} allowed, {denied} refused) for GM, Ada, Ben, Olga and revoked Cyd")
    leaks = [k for k, v in before.items() if not k.startswith("GM ") and SECRET in v.get("body", "")]
    print(f"{'PASS' if not leaks else 'FAIL'}  no player view contains a GM secret ({len(leaks)})")
    return 1 if failures or leaks else 0


def main() -> int:
    command, *args = sys.argv[1:]
    if command == "seed":
        seed(*args)
    elif command == "views":
        views(*args)
    elif command == "compare":
        return compare(*args)
    else:
        raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
