"""Checks the published schedules every run and says which regions are in trouble, so a person hears of it in time.

Trouble: our collector could not read a region for 30 minutes (3 hours for FLAKY ones); outage-data-ua (the source of five regions) published nothing
for 40 minutes; a region has no schedule for today for 3 hours (with no picture of it either). A problem counts from when
it was first seen (kept in _health.json), so a short hiccup does not raise an alarm.
Writes problems.md into the current folder (empty when all is well) for the workflow, which opens or closes a GitHub issue from it.

Usage: python health.py OUT_DIR   (OUT_DIR = the regions folder that is about to be published)
"""
from __future__ import annotations

import json
import sys
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    KYIV = ZoneInfo("Europe/Kyiv")
except Exception:  # noqa: BLE001  (Windows without tzdata: winter time is enough for a local try)
    from datetime import timezone
    KYIV = timezone(timedelta(hours=2))
OUD = "https://raw.githubusercontent.com/uapowerguardkit/outage-data-ua/main/data/{}.json"
OUD_REGIONS = ("kyiv", "kyiv-region", "dnipro", "odesa", "poltava")
#: Read by the phone itself (their sites answer only Ukrainian connections): the collector keeps only a placeholder.
PHONE_ONLY = ("chernivtsi", "zaporizhzhia")
NAMES = {"kyiv": "Київ", "kyiv-region": "Київська", "dnipro": "Дніпропетровська", "odesa": "Одеська", "poltava": "Полтавська",
         "lviv": "Львівська", "mykolaiv": "Миколаївська", "ivano-frankivsk": "Івано-Франківська", "rivne": "Рівненська",
         "cherkasy": "Черкаська", "kharkiv": "Харківська", "kirovohrad": "Кіровоградська", "khmelnytskyi": "Хмельницька",
         "chernihiv": "Чернігівська", "sumy": "Сумська", "volyn": "Волинська", "zakarpattia": "Закарпатська", "zhytomyr": "Житомирська"}
WAIT = {"fail": timedelta(minutes=30), "oud": timedelta(minutes=40), "empty": timedelta(hours=3)}
#: Sites that often time out from abroad, where this collector runs; the app (1.3+) reads them itself meanwhile.
FLAKY = {"zhytomyr": timedelta(hours=3)}


def ts(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def check(doc: dict, now: datetime) -> list[tuple[str, str]]:
    found = []
    st = doc.get("lastUpdateStatus") or {}
    if st.get("ok") is False:
        found.append(("fail", f"не читается: {str(st.get('message', ''))[:200]}"))
    midnight = int(datetime.combine(now.astimezone(KYIV).date(), datetime.min.time(), KYIV).timestamp())
    data = (doc.get("fact") or {}).get("data") or {}
    if str(midnight) not in data and not doc.get("image"):
        found.append(("empty", "нет графика на сегодня"))
    return found


def main(out: Path) -> int:
    now = datetime.now(UTC)
    prev = {}
    try:
        prev = json.loads((out / "_health.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    seen: dict[str, dict] = {}
    for f in sorted(out.glob("*.json")):
        if f.name.startswith("_") or f.stem in PHONE_ONLY:
            continue
        for kind, text in check(json.loads(f.read_text(encoding="utf-8")), now):
            seen[f"{f.stem}:{kind}"] = {"text": text}
    for r in OUD_REGIONS:
        try:
            with urllib.request.urlopen(urllib.request.Request(OUD.format(r), headers={"User-Agent": "de-svitlo-health"}), timeout=20) as resp:
                doc = json.load(resp)
            for kind, text in check(doc, now):
                if kind == "empty":
                    seen[f"{r}:empty"] = {"text": text + " (outage-data-ua)"}
        except Exception as e:  # noqa: BLE001
            seen[f"{r}:fail"] = {"text": f"файл outage-data-ua не скачался: {e}"}
    try:
        alive = ts(json.loads((out / "_oud.json").read_text(encoding="utf-8")).get("lastCommit"))
        if alive and now - alive > WAIT["oud"]:
            seen["outage-data-ua:oud"] = {"text": f"не публикует данные с {alive.astimezone(KYIV):%d.%m %H:%M}"}
    except (OSError, ValueError):
        pass
    health = {}
    lines = []
    for key, v in seen.items():
        since = ts((prev.get(key) or {}).get("since")) or now
        health[key] = {"text": v["text"], "since": since.isoformat()}
        region, kind = key.split(":")
        if kind == "oud" or now - since >= (FLAKY.get(region, WAIT[kind]) if kind == "fail" else WAIT[kind]):
            lines.append(f"- **{NAMES.get(region, region)}** — {v['text']} (с {since.astimezone(KYIV):%d.%m %H:%M} по Киеву)")
    (out / "_health.json").write_text(json.dumps(health, ensure_ascii=False, indent=1), encoding="utf-8")
    Path("problems.md").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print("\n".join(lines) or "все области в порядке")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
