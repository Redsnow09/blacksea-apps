"""Tells phones about a changed schedule at once, through Firebase Cloud Messaging (free).

Compares every region's file with what was announced last (_push.json) and sends the new schedule of each changed group to the
topic "<region>_<group>", and a changed operator's notice to "r_<region>". The message holds the schedule itself: 24 letters a day.
Nobody's phone or address is known here: a phone subscribes to topics itself. The five regions of outage-data-ua are read here
through the GitHub API, which, unlike raw.githubusercontent.com, does not serve a five-minute-old copy.

Needs FCM_KEY (the JSON key of the Firebase service account, a repository secret); without it only the state is kept.
A failed message is sent again on the next run. The first run announces nothing.

Usage: python push.py OUT_DIR
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

OUD_REGIONS = ("kyiv", "kyiv-region", "dnipro", "odesa", "poltava")
OUD = "https://api.github.com/repos/uapowerguardkit/outage-data-ua/contents/data/{}.json"
LETTER = {"yes": "y", "no": "n", "first": "f", "second": "s", "maybe": "m", "mfirst": "F", "msecond": "S"}


def view(doc: dict, now: float) -> dict:
    """{"t": when read (ms), "g": {group: {midnight: 24 letters}}, "a": notice} for today and later."""
    groups: dict[str, dict[str, str]] = {}
    for midnight, by_group in sorted(((doc.get("fact") or {}).get("data") or {}).items()):
        if int(midnight) + 25 * 3600 < now:
            continue
        for g, hours in by_group.items():
            code = "".join(LETTER.get(str(hours.get(str(h))), "?") for h in range(1, 25))
            if "?" not in code:
                groups.setdefault(g, {})[midnight] = code
    t = int(datetime.fromisoformat(doc["lastUpdated"].replace("Z", "+00:00")).timestamp() * 1000)
    return {"t": t, "g": groups, "a": ((doc.get("attention") or {}).get("text") or "").strip()}


def digest(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def changes(region: str, new: dict, old: dict) -> list[tuple[str, dict, dict]]:
    """(topic, message data, what to remember once it is sent)."""
    out = []
    for g, days in new["g"].items():
        before = (old.get("g") or {}).get(g, {})
        if any(before.get(d) != code for d, code in days.items()):
            out.append((f"{region}_{g}", {"r": region, "g": g, "t": str(new["t"]), "d": ",".join(f"{d}={c}" for d, c in days.items())}, {"g": {g: days}}))
    if new["a"] and digest(new["a"]) != old.get("a"):
        out.append((f"r_{region}", {"r": region, "t": str(new["t"]), "a": new["a"][:1200]}, {"a": digest(new["a"])}))
    return out


def token(key: dict) -> str:
    b = lambda x: base64.urlsafe_b64encode(x).rstrip(b"=")
    now = int(time.time())
    body = b(b'{"alg":"RS256","typ":"JWT"}') + b"." + b(json.dumps({
        "iss": key["client_email"], "scope": "https://www.googleapis.com/auth/firebase.messaging",
        "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 900}).encode())
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
        f.write(key["private_key"])
    try:
        sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", f.name], input=body, capture_output=True, check=True).stdout
    finally:
        os.unlink(f.name)
    data = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": (body + b"." + b(sig)).decode()}).encode()
    with urllib.request.urlopen("https://oauth2.googleapis.com/token", data=data, timeout=20) as r:
        return json.load(r)["access_token"]


def send(project: str, auth: str, topic: str, data: dict) -> str:
    """'' when sent, else the error."""
    msg = {"message": {"topic": topic, "data": data, "android": {"priority": "HIGH", "ttl": "10800s", "collapse_key": topic[:60]}}}
    req = urllib.request.Request(f"https://fcm.googleapis.com/v1/projects/{project}/messages:send", data=json.dumps(msg).encode(),
                                 headers={"Authorization": f"Bearer {auth}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20):
            return ""
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code} {e.read()[:200]!r}"
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}"


def oud(region: str) -> dict | None:
    h = {"Accept": "application/vnd.github.raw+json", "User-Agent": "de-svitlo-push"}
    if t := os.environ.get("GH_TOKEN"):
        h["Authorization"] = f"Bearer {t}"
    try:
        with urllib.request.urlopen(urllib.request.Request(OUD.format(region), headers=h), timeout=20) as r:
            return json.load(r)
    except Exception as e:  # noqa: BLE001
        print(f"{region}: outage-data-ua not read: {type(e).__name__}")
        return None


def main(out: Path) -> int:
    f = out / "_push.json"
    try:
        state = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    docs = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in out.glob("*.json") if not p.name.startswith("_")}
    with cf.ThreadPoolExecutor(5) as pool:
        docs.update({r: d for r, d in zip(OUD_REGIONS, pool.map(oud, OUD_REGIONS)) if d})
    todo, now = [], time.time()
    for region, doc in docs.items():
        if (doc.get("lastUpdateStatus") or {}).get("ok") is False or not doc.get("lastUpdated"):
            continue
        new = view(doc, now)
        if region not in state:
            state[region] = {"g": new["g"], "a": digest(new["a"]) if new["a"] else ""}
            continue
        old = state[region]
        old["g"] = {g: {d: c for d, c in days.items() if int(d) + 25 * 3600 >= now} for g, days in (old.get("g") or {}).items()}
        if not new["a"]:
            old["a"] = ""
        todo += [(region, *c) for c in changes(region, new, old)]
    key = os.environ.get("FCM_KEY", "").strip()
    if todo and key:
        k = json.loads(key)
        auth = token(k)
        with cf.ThreadPoolExecutor(10) as pool:
            results = list(pool.map(lambda x: send(k["project_id"], auth, x[1], x[2]), todo))
    else:
        results = [""] * len(todo)
    for (region, topic, _, seen), err in zip(todo, results):
        print(f"{topic}: {err or ('sent' if key else 'changed (no FCM_KEY)')}")
        if not err:
            state[region]["g"].update(seen.get("g", {}))
            state[region]["a"] = seen.get("a", state[region].get("a", ""))
    f.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"push: {len(todo)} changes, {sum(1 for e in results if e)} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
