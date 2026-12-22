"""Collects power outage schedules for the regions of «Де світло» and writes one JSON file per region.

The schedules come from the operators' own sites and channels, read by the open library ua_outages
(https://github.com/fastiuk/ukraine-energy-monitor, MIT licence). This script only turns its result into
the file format the app already reads (the one of the open project outage-data-ua):

    {"regionId", "lastUpdated", "lastUpdateStatus": {"ok"}, "attention": {"text"},
     "fact": {"today": <midnight>, "update": "dd.mm.yyyy HH:MM",
              "data": {"<unix time of midnight in Kyiv>": {"GPV1.1": {"1": "yes" | "no" | "first" | ..., ... "24"}}}}}

When every source of a region fails, the previous file is kept with "ok": false, so the app shows the last schedule
and says it may be out of date.

Usage: python collect.py OUT_DIR
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from ua_outages import KYIV, Fetcher, now_kyiv
from ua_outages.http import new_session
from ua_outages.models import EMERGENCY
from ua_outages.providers.base import AddressSource, NotApplied
from ua_outages.registry import operator
from ua_outages.providers import mykolaiv as _mykolaiv

# Mykolaivoblenergo added the status POSSIBLE_OUTAGE («Відключення можливе», light yellow on off.energy.mk.ua) in 12.2026.
# The library does not know it yet and drops every group of the day, so the region showed no schedule at all.
# It is a possible outage, like PROBABLY_OFF: the third field of an Outage, "maybe".
_mykolaiv.TYPES.setdefault("POSSIBLE_OUTAGE", True)

USER_AGENT = "de-svitlo-collector/1.0 (+https://github.com/Redsnow09/blacksea-apps)"

#: The app's region id → the library's operator ids. The five regions the app had first stay on outage-data-ua.
REGIONS: dict[str, tuple[str, ...]] = {
    "lviv": ("lviv-oe",),
    "mykolaiv": ("mykolaiv-oe",),
    "ivano-frankivsk": ("prykarpattia-oe",),
    "rivne": ("rivne-oe",),
    "cherkasy": ("cherkasy-oe",),
    "kharkiv": ("kharkiv-oe",),
    "kirovohrad": ("kirovohrad-oe",),
    "khmelnytskyi": ("khmelnytskyi-oe",),
    "chernihiv": ("chernihiv-oe",),
    "sumy": ("sumy-oe",),
    "volyn": ("volyn-oe",),
    "zakarpattia": ("zakarpattia-oe",),
    "zhytomyr": ("zhytomyr-oe",),
}
# Chernivtsi and Zaporizhzhia: their sites answer only Ukrainian connections, so the app reads them on the phone.

# GitHub's runners are abroad: sites that answer only Ukrainian connections are left to the phone.
ABROAD = os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("UKRAINE_NETWORK") != "1"

NOT_APPLIED = "Графіки погодинних відключень зараз не застосовуються."

ON, OFF, MAYBE = 0, 1, 2
HOUR = {(ON, ON): "yes", (OFF, OFF): "no", (OFF, ON): "first", (ON, OFF): "second",
        (MAYBE, ON): "mfirst", (ON, MAYBE): "msecond", (MAYBE, MAYBE): "maybe",
        (OFF, MAYBE): "no", (MAYBE, OFF): "no"}


def midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), KYIV)


def slots(day: date, outages) -> list[int]:
    """48 half-hours of the day: a half-hour is off when an outage covers at least 15 minutes of it."""
    start = midnight(day)
    cells = [ON] * 48
    for o in outages:
        a, b = o.start.astimezone(UTC), o.end.astimezone(UTC)
        for i in range(48):
            s = (start + timedelta(minutes=30 * i)).astimezone(UTC)
            e = s + timedelta(minutes=30)
            covered = (min(b, e) - max(a, s)).total_seconds()
            if covered >= 15 * 60:
                cells[i] = MAYBE if o.possible and cells[i] != OFF else OFF
    return cells


def hours(cells: list[int]) -> dict[str, str]:
    return {str(h + 1): HOUR[(cells[2 * h], cells[2 * h + 1])] for h in range(24)}


def group_key(g: str) -> str:
    return "GPV" + g


async def read_operator(session, op_id: str):
    """(schedules by day, operator) from the first source that works, or (None, error text)."""
    op = operator(op_id)
    errors = []
    for src in op.sources:
        if isinstance(src, AddressSource):
            errors.append(f"{src.name}: by address only")
            continue
        if ABROAD and src.ukraine_only:
            errors.append(f"{src.name}: Ukraine only")
            continue
        try:
            got = await src.fetch(Fetcher(session, src.hosts, user_agent=USER_AGENT), now_kyiv())
            return got, op
        except NotApplied:
            return "not-applied", op
        except Exception as err:  # noqa: BLE001 - try the next source
            errors.append(f"{src.name}: {type(err).__name__}: {err}"[:300])
    return None, "; ".join(errors) or "no sources"


def build(region: str, results, previous: dict | None) -> dict:
    now = datetime.now(UTC)
    ok = [r for r in results if r[0] is not None]
    if not ok:
        doc = previous or {"regionId": region, "fact": {"data": {}}}
        doc["lastUpdateStatus"] = {"ok": False, "message": results[0][1] if results else "no sources",
                                   "at": now.isoformat().replace("+00:00", "Z")}
        return doc
    data: dict[str, dict] = {}
    notes: list[str] = []
    update = None
    image = None
    today = now_kyiv().date()
    groups_all: list[str] = []
    for _, op in ok:
        groups_all += [group_key(g) for g in op.groups if group_key(g) not in groups_all]
    for schedules, op in ok:
        if schedules == "not-applied":
            notes.append(NOT_APPLIED)
            continue
        for day, sch in sorted(schedules.items()):
            if day < today - timedelta(days=1) or day > today + timedelta(days=2):
                continue
            key = str(int(midnight(day).timestamp()))
            groups = data.setdefault(key, {})
            for g, outages in sch.groups.items():
                groups[group_key(g)] = hours(slots(day, outages))
            for g, text in sch.unknown.items():
                if text == EMERGENCY and day == today:
                    notes.append(EMERGENCY)
            notes += [n for n in sch.notes if day == today]
            if day == today and sch.image_url and not sch.groups:
                image = sch.image_url
            if day == today and sch.updated_at:
                update = sch.updated_at.astimezone(KYIV).strftime("%d.%m.%Y %H:%M")
    data = {k: v for k, v in data.items() if v}
    attention = "\n".join(dict.fromkeys(n.strip() for n in notes if n and n.strip()))[:800]
    doc = {
        "regionId": region,
        "lastUpdated": now.isoformat().replace("+00:00", "Z"),
        "fact": {"data": data, "today": int(midnight(today).timestamp()), **({"update": update} if update else {})},
        "lastUpdateStatus": {"ok": True, "at": now.isoformat().replace("+00:00", "Z")},
        "groups": groups_all,
        **({"image": image} if image else {}),
        "source": "ua_outages (github.com/fastiuk/ukraine-energy-monitor, MIT)",
    }
    if attention:
        doc["attention"] = {"text": attention}
    return doc


def oud_alive(out: Path) -> str:
    """outage-data-ua rewrites a region's file only when its schedule changes, so the app cannot tell an unchanged schedule
    from a stopped project. _oud.json says when that project last published anything; the app trusts its files while it does."""
    import urllib.request
    req = urllib.request.Request("https://api.github.com/repos/uapowerguardkit/outage-data-ua/commits?per_page=1",
                                 headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json",
                                          **({"Authorization": "Bearer " + os.environ["GH_TOKEN"]} if os.environ.get("GH_TOKEN") else {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            last = json.load(r)[0]["commit"]["committer"]["date"]
    except Exception as e:  # keep the previous file: the app then sees an older time and warns in time
        return f"| _oud | FAIL | | {e} |"
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    (out / "_oud.json").write_text(json.dumps({"lastCommit": last, "checked": now}), encoding="utf-8")
    return f"| _oud | ok | last commit {last} | |"


async def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    report = []
    async with new_session() as session:
        jobs = {r: [read_operator(session, o) for o in ops] for r, ops in REGIONS.items()}
        flat = await asyncio.gather(*(j for js in jobs.values() for j in js))
    i = 0
    for region, ops in REGIONS.items():
        results = flat[i:i + len(ops)]
        i += len(ops)
        path = out / f"{region}.json"
        previous = None
        if path.exists():
            try:
                previous = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                previous = None
        doc = build(region, results, previous)
        path.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        days = {k: len(v) for k, v in doc.get("fact", {}).get("data", {}).items()}
        report.append(f"| {region} | {'ok' if doc['lastUpdateStatus']['ok'] else 'FAIL'} | {days} | "
                      f"{doc['lastUpdateStatus'].get('message', '')} |")
    report.append(oud_alive(out))
    table = "| region | status | groups per day | error |\n|---|---|---|---|\n" + "\n".join(report)
    print(table)
    if p := os.environ.get("GITHUB_STEP_SUMMARY"):
        Path(p).write_text(table + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1] if len(sys.argv) > 1 else "regions"))))
