"""Read only public game fields. No credentials or API responses in state."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.request
from datetime import datetime

ROOT = Path("HD2-Galatic_war-Map/data/translated")
STATE = Path("data/news_probe.json")


def get(path, lang="zh-Hans"):
    request = urllib.request.Request("https://api.live.prod.thehelldiversgame.com/api/" + path,
        headers={"Accept-Language": lang, "Accept": "application/json",
                 "User-Agent": "HD2-Page/news", "X-Super-Client": "HD2-Page",
                 "X-Super-Contact": "https://github.com/Jerry114514/Jerry114514.github.io"})
    with urllib.request.urlopen(request, timeout=6) as response:
        return json.load(response)


def plain(value):
    return re.sub(r"<[^>]+>", "", value or "").strip()


def brief(setting):
    return setting.get("overrideBrief") or setting.get("taskDescription") or ""


def live(fetch=get):
    war = int(fetch("WarSeason/current/WarID")["id"])
    status = fetch(f"WarSeason/{war}/Status")
    cursor = max(0, status["time"] - 14 * 86400)
    feed = f"NewsFeed/{war}?fromTimestamp={cursor}&maxEntries=100"
    orders = f"v2/Assignment/War/{war}"
    news = fetch(feed)
    en = {n["id"]: n["message"] for n in fetch(feed, "en-US")}
    zh = fetch(orders)
    english = {a["id32"]: a["setting"] for a in fetch(orders, "en-US")} if zh else {}
    return {
        "war_id": war,
        "dispatches": [dict(id=n["id"], type=n.get("type", 0),
                            published_war_seconds=n["published"], raw_message=n["message"],
                            original=plain(en.get(n["id"]) or n["message"])) for n in news],
        "assignments": [dict(id32=a["id32"], title=plain(a["setting"].get("overrideTitle")),
                             raw_message=brief(a["setting"]),
                             original=plain(brief(english.get(a["id32"], {})) or brief(a["setting"])),
                             tasks=a["setting"].get("tasks") or []) for a in zh],
        "global_events": [dict(event_id=e["eventId"], id32=e["id32"], title=plain(e["title"]),
                               message=e["message"], message_id32=e.get("messageId32"),
                               assignment_id32=e.get("assignmentId32"),
                               expires_at_war_seconds=e.get("expireTime")) for e in status["globalEvents"]]
    }


def digest(doc):
    def rows(key, fields):
        return [[r[k] for k in fields.split()] for r in doc[key]]
    view = [doc["war_id"],
            sorted(rows("dispatches", "id type published_war_seconds raw_message original"),
                   key=lambda r: (r[2], r[0]), reverse=True)[:10],
            rows("assignments", "id32 title raw_message original tasks"),
            sorted(rows("global_events", "event_id id32 title message message_id32 assignment_id32 expires_at_war_seconds"),
                   key=lambda r: (r[0], r[1]))]
    return hashlib.sha256(json.dumps(view, sort_keys=True).encode()).hexdigest()


def plan(current, published, state, now):
    key = digest(current)
    if published and digest(published) == key:
        age = now - datetime.fromisoformat(published["retrieved_at"]).timestamp()
        if not published.get("ai_pending") and age < 8 * 3600:
            return False, {}
    # A receipt is not a publication. Retry until the published snapshot acknowledges it.
    same = state.get("key") == key
    attempts = state["attempts"] if same else 0
    if same and now < state["next"]:
        return False, state
    delay = (30, 60, 120, 240, 360)[min(attempts, 4)]
    return True, dict(key=key, attempts=attempts + 1, next=now + delay * 60)


def tick(state, now, published, probe=live):
    slot = now // 900
    if slot <= state.get("slot", -1):
        return False, state
    send, retry = plan(probe(), published, state.get("retry", {}), now)
    sent = [t for t in state.get("sent", []) if t > now - 86400]
    if send and len(sent) >= 16:
        print("::warning::News dispatch budget reached. Private fallback still active.")
        return False, dict(slot=slot, sent=sent, retry=state.get("retry", {}))
    if send:
        sent.append(now)
    return send, dict(slot=slot, sent=sent, retry=retry)


def refresh_progress(data, snapshot):
    # Only transfer counts when the live order and exact task definitions agree.
    live_order = data.get("assignments") or {}
    major = data.get("major_order") or {}
    tasks = major.get("tasks") or {}
    order = (snapshot.get("assignments") or [{}])[0]
    oid = live_order.get("id")
    if oid is None or any(str(x.get("id32")) != str(oid) for x in (major, tasks, order)):
        return False
    counts = live_order.get("progress") or []
    rows = tasks.get("items") or []
    if (not counts or live_order.get("tasks") != order.get("tasks")
            or len(counts) != len(rows) or len(rows) != len(order["tasks"])
            or any(row.get("index") != i for i, row in enumerate(rows))
            or any(type(n) not in (int, float) for n in counts)):
        return False
    for row, count in zip(rows, counts):
        row["progress"] = count
    return True


def main():
    if os.getenv("FORCE_TRANSLATE_SYNC") == "true":
        send = True
    else:
        path = ROOT / "official_texts.json"
        published = json.loads(path.read_bytes()) if path.exists() else None
        state = json.loads(STATE.read_bytes()) if STATE.exists() else {}
        send, updated = tick(state, int(time.time()), published)
        if updated != state:
            STATE.parent.mkdir(exist_ok=True)
            STATE.write_text(json.dumps(updated) + "\n", encoding="utf-8")
    if send:
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("send=true", file=out)


if __name__ == "__main__":
    if sys.argv[1:] == ["progress"]:
        path = ROOT.parents[1] / "data.json"
        data = json.loads(path.read_bytes())
        if refresh_progress(data, json.loads((ROOT / "official_texts.json").read_bytes())):
            temp = path.with_suffix(".progress.tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            temp.replace(path)
    else:
        main()
