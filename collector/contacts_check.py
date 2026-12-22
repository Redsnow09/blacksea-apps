"""Weekly check of contacts/contacts.json, the contacts the app «Лампочка» downloads (Contacts.kt keeps the app's own copy
when a downloaded one is damaged, so a bad edit is caught here first).

1. Shape: the same rules as Contacts.valid in the app (phones digits only, bots letters/digits/_, https links, real mail).
2. Alive: every link answers (404/410 or a name that does not exist is dead; a refusal or timeout from abroad is only
   noted: many operators' sites answer only Ukrainian connections); every Telegram bot exists; every mail domain has MX.
Phones and Viber accounts cannot be checked automatically.
Writes contacts_problems.md (empty when all is well); the workflow opens or closes one issue from it.
"""
from __future__ import annotations

import json
import re
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path

KEYS = {"n", "free", "city", "mob", "mail", "ap", "web", "chat", "tg", "vb", "form"}
PHONE, BOT = re.compile(r"\d{3,12}"), re.compile(r"[A-Za-z0-9_]{3,64}")
MAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,120}\.[A-Za-z]{2,12}")
UA = {"User-Agent": "Mozilla/5.0 (Lampochka contacts check)"}


def shape(ops: dict) -> list[str]:
    bad = []
    if len(ops) < 20:
        bad.append(f"в файле только {len(ops)} регионов")
    for r, m in ops.items():
        if set(m) - KEYS:
            bad.append(f"{r}: неизвестные поля {sorted(set(m) - KEYS)}")
        if not str(m.get("n", "")).strip():
            bad.append(f"{r}: нет названия")
        for k in ("free", "city"):
            if k in m and not PHONE.fullmatch(str(m[k])):
                bad.append(f"{r}: номер {k} «{m[k]}» не из цифр")
        for x in m.get("mob", []):
            if not PHONE.fullmatch(str(x)):
                bad.append(f"{r}: мобильный «{x}» не из цифр")
        for k in ("tg", "vb"):
            if k in m and not BOT.fullmatch(str(m[k])):
                bad.append(f"{r}: имя бота {k} «{m[k]}» неверное")
        if "mail" in m and not MAIL.fullmatch(str(m["mail"])):
            bad.append(f"{r}: почта «{m['mail']}» неверная")
        for k in ("ap", "web", "chat", "form"):
            if k in m and not str(m[k]).startswith("https://"):
                bad.append(f"{r}: ссылка {k} не https")
        if not any(k in m for k in ("free", "city", "mob", "tg", "vb", "web")):
            bad.append(f"{r}: нет ни одного способа связи")
    return bad


def link(url: str) -> tuple[str, str]:
    """('ok'|'dead'|'unknown', detail)."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
            return "ok", str(r.status)
    except urllib.error.HTTPError as e:
        return ("dead" if e.code in (404, 410) else "unknown"), f"HTTP {e.code}"
    except urllib.error.URLError as e:
        if isinstance(e.reason, socket.gaierror):
            return "dead", "такого адреса нет"
        return "unknown", str(e.reason)[:80]
    except Exception as e:  # noqa: BLE001
        return "unknown", type(e).__name__


def bot(name: str) -> bool | None:
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://t.me/{name}", headers=UA), timeout=20) as r:
            page = r.read(200_000).decode("utf-8", "replace")
        return "tgme_page_title" in page
    except Exception:  # noqa: BLE001
        return None


def mx(domain: str) -> bool | None:
    """False only when the domain does not exist (asked of two resolvers); a hiccup is never a dead address."""
    answers = []
    for url in (f"https://dns.google/resolve?name={domain}&type=MX", f"https://cloudflare-dns.com/dns-query?name={domain}&type=MX"):
        try:
            req = urllib.request.Request(url, headers={**UA, "Accept": "application/dns-json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.load(r)
            if d.get("Status") == 0 and d.get("Answer"):
                return True
            answers.append(d.get("Status"))
        except Exception:  # noqa: BLE001
            answers.append(None)
    return False if answers == [3, 3] else None


def main(path: Path, out: Path) -> int:
    ops = json.loads(path.read_text(encoding="utf-8"))["ops"]
    problems = [f"- формат: {b}" for b in shape(ops)]
    notes = []
    for r, m in ops.items():
        for k in ("web", "form", "ap", "chat"):
            if k in m:
                state, detail = link(m[k])
                if state == "dead":
                    problems.append(f"- **{m['n']}**: ссылка не работает ({detail}): {m[k]}")
                elif state == "unknown":
                    notes.append(f"- {m['n']}: {m[k]} — {detail}")
        if "tg" in m and bot(m["tg"]) is False:
            problems.append(f"- **{m['n']}**: Telegram-бота @{m['tg']} больше нет")
        if "mail" in m and mx(m["mail"].split("@")[1]) is False:
            problems.append(f"- **{m['n']}**: почта {m['mail']} — у домена нет почтового сервера")
    body = "\n".join(problems)
    if problems and notes:
        body += "\n\nНе проверить из-за рубежа (не ошибка):\n" + "\n".join(notes)
    out.write_text(body + ("\n" if body else ""), encoding="utf-8")
    print(body or "все контакты в порядке", "\n\nне проверить:", len(notes))
    for n in notes:
        print(n)
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
