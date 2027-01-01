# -*- coding: utf-8 -*-
"""Detect semantic HD2 API changes in a stateless CI job.

The upstream "Galactic Wide Web" bot compares its in-memory current snapshot
against the previous refresh. GitHub Actions starts a fresh process each time,
so this script persists only the fields needed for the same comparison:

* official GalacticWarEffects definitions, keyed by effect id;
* each planet's active effect-id set;
* a monotonic cursor for active warStatus.globalEvents.

The baseline advances only after a complete v2 snapshot and the live effect
endpoint have both been read successfully. A first run creates the baseline
without emitting a burst of false "new" notices.
"""

from __future__ import annotations

import argparse
import html
import io
import json
import os
import re
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any


if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_BASELINE = os.path.join(BASE_DIR, "data", "api_changes_baseline.json")
DEFAULT_DATA = os.path.join(BASE_DIR, "HD2-Galatic_war-Map", "data.json")
DEFAULT_LATEST_REPORT = os.path.join(BASE_DIR, "data", "api_changes_latest.md")
EFFECT_META_FILE = os.path.join(
    BASE_DIR, "HD2-Galatic_war-Map", "tables", "galactic_effects.json"
)
EFFECT_CN_FILE = os.path.join(
    BASE_DIR, "HD2-Galatic_war-Map", "tables", "effect_id_cn.json"
)
STARMAP_FILE = os.path.join(BASE_DIR, "HD2-Galatic_war-Map", "tables", "starmap.json")

WAR_ID = 801
OFFICIAL_API = "https://api.live.prod.thehelldiversgame.com"
EFFECTS_URL = f"{OFFICIAL_API}/api/WarSeason/GalacticWarEffects"
COMPANION_LIVE = "https://helldiverscompanion.com/api/hell-divers-2-api/get-api-data-live"
HEADERS = {
    "User-Agent": "HD2-DataSync/1.0 (api-content-watch)",
    "Accept": "application/json",
    "X-Super-Client": "Jerry114514",
    "X-Super-Contact": "https://jerry114514.github.io/",
    "Accept-Language": "en-US",
}
COMPANION_HEADERS = {
    "User-Agent": "HD2-DataSync/1.0 (api-content-watch)",
    "Accept": "application/json",
}

# Minimal fallbacks for checkouts predating the shared catalogue.
DEFAULT_TYPES = {"40": "参战部队投入", "71": "银河地图标记", "—": "历史条目（API 无类型）"}


class EffectCatalog(dict):
    """Display data only. Never merged into monitored definitions."""

    def __init__(self, details: dict, info: dict):
        super().__init__(details)
        self.types = {**DEFAULT_TYPES, **info.get("type_names_cn", {})}
        self.history = {str(i) for i in info.get("historical_ids", [1184, 1185])}
        self.status = info.get("status_by_id", {})


@dataclass
class ChangeSet:
    new_effects: list[str] = field(default_factory=list)
    removed_effects: list[str] = field(default_factory=list)
    removed_effect_defs: dict[str, dict[str, Any]] = field(default_factory=dict)
    changed_effects: list[tuple[str, dict[str, Any], dict[str, Any]]] = field(
        default_factory=list
    )
    planet_effects_added: dict[str, list[int]] = field(default_factory=dict)
    planet_effects_removed: dict[str, list[int]] = field(default_factory=dict)
    new_global_events: list[dict[str, Any]] = field(default_factory=list)
    global_events_initial: bool = False

    @property
    def count(self) -> int:
        return (
            len(self.new_effects)
            + len(self.removed_effects)
            + len(self.changed_effects)
            + sum(len(v) for v in self.planet_effects_added.values())
            + sum(len(v) for v in self.planet_effects_removed.values())
            + len(self.new_global_events)
        )

    @property
    def has_changes(self) -> bool:
        return self.count > 0


def _load_json(path: str, default: Any = None) -> Any:
    try:
        with io.open(path, encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError:
        return default


def _write_json_atomic(path: str, value: Any) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=1, sort_keys=True)
        stream.write("\n")
    os.replace(tmp, path)


def _write_text(path: str, value: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(value)


def fetch_json(url: str, headers: dict[str, str], timeout: int = 30) -> Any:
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _effect_id(value: Any) -> str:
    if isinstance(value, bool):
        raise ValueError("boolean is not a valid effect id")
    try:
        return str(int(value))
    except (TypeError, ValueError):
        text = str(value or "").strip()
        if not text:
            raise ValueError("effect id is missing")
        return text


def _canonical_effect(row: dict[str, Any], effect_id: str) -> dict[str, Any]:
    """Canonicalize numeric wire encodings only. Keep unknown API fields and array order."""
    result = dict(row)
    if "galacticEffectId" in result:
        if _effect_id(result.pop("galacticEffectId")) != effect_id:
            raise ValueError(f"conflicting GalacticWarEffect identifiers for {effect_id}")
    result["id"] = int(effect_id) if effect_id.isdecimal() else effect_id

    def numeric(value: Any) -> Any:
        return int(value) if isinstance(value, str) and re.fullmatch(r"-?\d+", value) else value

    if "effectType" in result:
        result["effectType"] = numeric(result["effectType"])
    for key in ("values", "valueTypes"):
        if isinstance(result.get(key), list):
            result[key] = [numeric(value) for value in result[key]]
    return result


def normalize_effects(payload: Any) -> dict[str, dict[str, Any]]:
    """Return stable effect definitions keyed by id."""
    if isinstance(payload, dict):
        rows = payload.get("effects")
        if isinstance(rows, dict):
            rows = list(rows.values())
    else:
        rows = payload
    if not isinstance(rows, list):
        raise ValueError("GalacticWarEffects response is not a list")

    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        effect_id = _effect_id(row.get("id", row.get("galacticEffectId")))
        row = _canonical_effect(row, effect_id)
        if effect_id in out and out[effect_id] != row:
            raise ValueError(f"conflicting duplicate GalacticWarEffect id {effect_id}")
        out[effect_id] = {str(k): v for k, v in sorted(row.items())}
    if not out:
        raise ValueError("GalacticWarEffects response is empty")
    return out


def normalize_planet_effects(
    data: Any,
) -> tuple[dict[str, list[int]], dict[str, str]]:
    """Return planet effect-id sets and display names from the site snapshot."""
    if not isinstance(data, dict) or not isinstance(data.get("planets"), list):
        raise ValueError("data.json has no planets list")

    effects_by_planet: dict[str, list[int]] = {}
    names: dict[str, str] = {}
    for planet in data["planets"]:
        if not isinstance(planet, dict) or planet.get("index") is None:
            continue
        if not isinstance(planet.get("activeEffects"), list):
            continue
        try:
            planet_id = str(int(planet["index"]))
        except (TypeError, ValueError):
            continue
        values = set()
        for value in planet["activeEffects"]:
            try:
                values.add(int(value))
            except (TypeError, ValueError):
                continue
        effects_by_planet[planet_id] = sorted(values)
        names[planet_id] = str(planet.get("name") or f"PLANET_{planet_id}")

    if not effects_by_planet:
        raise ValueError("data.json has no usable planet activeEffects fields")
    return effects_by_planet, names


def _int_or_default(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _plain_block(value: Any, limit: int = 2400) -> str:
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    text = html.unescape(text).replace("\r\n", "\n").replace("\r", "\n").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def normalize_global_events(
    payload: Any,
) -> tuple[list[dict[str, Any]], int, int]:
    """Normalize active warStatus.globalEvents entries.

    Returns eligible and ineligible rows together so the cursor advances past
    major-order briefing events that should not be announced twice. The caller
    filters eligibility when effects definitions are available.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("warStatus"), dict):
        raise ValueError("companion response has no warStatus object")
    war_status = payload["warStatus"]
    rows = war_status.get("globalEvents")
    if not isinstance(rows, list):
        raise ValueError("warStatus.globalEvents is not a list")

    war_time = _int_or_default(war_status.get("time"))
    by_id: dict[int, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        event_id = _int_or_default(row.get("eventId"), -1)
        if event_id < 0:
            continue
        expire_time = _int_or_default(row.get("expireTime"))
        by_id[event_id] = {
            "event_id": event_id,
            "id32": _int_or_default(row.get("id32")),
            "title": _plain_block(row.get("title"), 240),
            "message": _plain_block(row.get("message")),
            "flag": _int_or_default(row.get("flag")),
            "assignment_id": _int_or_default(row.get("assignmentId32")),
            "effect_ids": sorted(
                {
                    _int_or_default(value, -1)
                    for value in row.get("effectIds") or []
                }
                - {-1}
            ),
            "planet_indices": sorted(
                {
                    _int_or_default(value, -1)
                    for value in row.get("planetIndices") or []
                }
                - {-1}
            ),
            "remaining_seconds": (
                max(0, expire_time - war_time) if expire_time and war_time else None
            ),
        }
    normalized = [by_id[event_id] for event_id in sorted(by_id)]
    return normalized, max(by_id, default=0), war_time


def eligible_global_events(
    events: list[dict[str, Any]],
    effects: dict[str, dict[str, Any]],
    after_event_id: int,
) -> list[dict[str, Any]]:
    """Apply the same noise filters as Galactic Wide Web's global-event cog."""
    out = []
    for event in events:
        if event["event_id"] <= after_event_id:
            continue
        title = str(event.get("title") or "")
        if event.get("assignment_id") or "BRIEFING" in title.upper():
            continue
        if not (
            title
            or event.get("message")
            or event.get("effect_ids")
            or event.get("planet_indices")
        ):
            continue
        if not event.get("planet_indices"):
            effect_types = {
                _int_or_default((effects.get(str(effect_id)) or {}).get("effectType"), -1)
                for effect_id in event.get("effect_ids") or []
            }
            # A global combatant-force event without a planet is a detached
            # briefing fragment; GWW intentionally skips it.
            if 40 in effect_types:
                continue
        out.append(event)
    return out


def _sort_ids(ids: set[str] | list[str]) -> list[str]:
    def key(value: str) -> tuple[int, Any]:
        try:
            return (0, int(value))
        except ValueError:
            return (1, value)

    return sorted((str(value) for value in ids), key=key)


def diff_snapshots(
    baseline: dict[str, Any],
    effects: dict[str, dict[str, Any]],
    planet_effects: dict[str, list[int]],
) -> ChangeSet:
    """Compare normalized snapshots. This function performs no I/O."""
    previous_effects = baseline.get("effects") or {}
    previous_planets = baseline.get("planet_effects") or {}

    old_ids = set(previous_effects)
    new_ids = set(effects)
    common_ids = old_ids & new_ids
    changes = ChangeSet(
        new_effects=_sort_ids(new_ids - old_ids),
        removed_effects=_sort_ids(old_ids - new_ids),
        removed_effect_defs={
            effect_id: previous_effects[effect_id]
            for effect_id in old_ids - new_ids
        },
    )
    for effect_id in _sort_ids(common_ids):
        before = _canonical_effect(previous_effects[effect_id], effect_id)
        after = _canonical_effect(effects[effect_id], effect_id)
        if before != after:
            changes.changed_effects.append((effect_id, before, after))

    # Only compare planets seen in both snapshots. Otherwise the first run after
    # adding a baseline category looks like every effect on every planet is new.
    for planet_id in sorted(set(previous_planets) & set(planet_effects), key=int):
        old = {int(value) for value in previous_planets[planet_id]}
        new = {int(value) for value in planet_effects[planet_id]}
        added = sorted(new - old)
        removed = sorted(old - new)
        if added:
            changes.planet_effects_added[planet_id] = added
        if removed:
            changes.planet_effects_removed[planet_id] = removed
    return changes


def _load_effect_meta() -> EffectCatalog:
    details = _load_json(EFFECT_META_FILE, {})
    table = _load_json(os.path.join(os.path.dirname(EFFECT_META_FILE), "effect_values.json"), {})
    if not isinstance(table, dict):
        table = {}
    catalog = EffectCatalog(details if isinstance(details, dict) else {}, table.get("_meta", {}))
    # Reference hashes identify translated equipment. Never use them as live values.
    for key, row in table.get("effects", {}).items():
        item = catalog.setdefault(key, {})
        if isinstance(item, dict) and isinstance(row, dict):
            item["_reference"] = row
    return catalog


def _load_effect_cn() -> dict[str, str]:
    """effect_id → 中文短名（tables/effect_id_cn.json，站内对照表）。"""
    value = _load_json(EFFECT_CN_FILE, {})
    if not isinstance(value, dict):
        return {}
    return {str(key): str(text) for key, text in value.items() if text}


def _load_planet_cn() -> dict[str, str]:
    """英文星球名（大写）→ 中文名（tables/starmap.json 的 cn 字段）。"""
    starmap = _load_json(STARMAP_FILE, {})
    planets = starmap.get("planets") if isinstance(starmap, dict) else None
    if not isinstance(planets, dict):
        return {}
    out: dict[str, str] = {}
    for name, info in planets.items():
        if isinstance(info, dict) and info.get("cn"):
            out[str(name).upper()] = str(info["cn"])
    return out


def _clean_inline(value: Any, limit: int = 180) -> str:
    text = " ".join(str(value or "").replace("`", "'").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _effect_detail(item: dict[str, Any], effect: dict[str, Any], kind: int) -> str:
    values = effect.get("values")
    values = values if isinstance(values, list) else []
    first, second = (values + [None, None])[:2]
    if kind == 77:
        if type(first) is not int:
            return ""
        precision = 2 if first % 100 == 0 else 4
        percent = f"{first / 10000:+.{precision}f}"
        return f"星球抵抗度调整：每小时回复星球血量 {first:+,}；理论抵抗度 {percent}%/小时。"

    detail = next((text for key in ("template_cn", "description_cn", "description")
                   if (text := _clean_inline(item.get(key))) and text != "—"), "")
    ref = item.get("_reference", {})
    expected = ref.get("v") or []
    if ref and ref.get("t", kind) != kind:
        return ""
    if kind in (32, 36, 72, 83) and expected and first != expected[0]:
        return ""
    if kind == 72 and "生成调整：" in detail:
        if type(second) is not int:
            return ""
        return detail.split("生成调整：")[0] + f"生成调整：{second - 100:+,}%。"
    if not item.get("template_cn") and kind in (21, 23, 36, 56, 73):
        # On older checkouts, suppress stale pre-rendered numbers after a change.
        if expected and expected != values and re.search(r"\d+(?=秒|%)", detail):
            return ""

    def replace(match: re.Match) -> str:
        use_first = match.group() == "#V_ONE" or (
            match.group() == "[动态值]" and kind not in (21, 36, 56, 73)
        )
        number = first if use_first else second
        index = 0 if use_first else 1
        value_types = effect.get("valueTypes") or ref.get("vt") or []
        if len(value_types) > index and value_types[index] not in (1, 2):
            return "[动态值]"
        if use_first and kind in (32, 36, 72, 83):
            return "[动态值]"
        if type(number) is not int or not number:
            return "[动态值]"
        if len(expected) > index and expected[index] * number < 0:
            return "[动态值]"
        return str(abs(number))

    return re.sub(r"#V_ONE|#V_TWO|#AMOUNT|\[动态值\]", replace, detail)


# Same ordered links as planet-card-effects.js: Eagle rearm, then ammo pickups.
_GLOOM_LINKS = {"1313": ("1314",), "1315": ("1316", "1317"), "1318": ("1320", "1319")}


def _gloom_detail(effect_id: str, detail: str, effects: dict[str, dict[str, Any]]) -> str:
    """Resolve compound percentages only from compatible rows in the same snapshot."""
    slots = (("重新装弹时间延长", 23, [2, 0], 1), ("弹药数量减少", 56, [2, 1], -1))
    for key, (phrase, kind, types, sign) in zip(_GLOOM_LINKS[effect_id], slots):
        row = effects.get(key) or {}
        values = row.get("values")
        amount = "[动态值]"
        if (row.get("id", int(key)) == int(key) and row.get("effectType") == kind
                and row.get("valueTypes") == types and isinstance(values, list)
                and len(values) == 2 and all(type(n) is int for n in values)
                and values[0] * sign > 0):
            amount = str(abs(values[0]))
        detail = re.sub(phrase + r"\d+%", phrase + amount + "%", detail)
    return detail


def effect_label(
    effect_id: str,
    effect: dict[str, Any] | None,
    meta: dict[str, Any],
    effect_cn: dict[str, str] | None = None,
    *, effects: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Resolve display metadata without changing the monitored definition."""
    effect = effect or {}
    kind = _int_or_default(effect.get("effectType"), -1)
    item = meta.get(effect_id)
    item = item if isinstance(item, dict) else {}
    types = meta.types if isinstance(meta, EffectCatalog) else DEFAULT_TYPES
    history = meta.history if isinstance(meta, EffectCatalog) else {"1184", "1185"}
    status = meta.status.get(effect_id) if isinstance(meta, EffectCatalog) else None
    fallback = f"效果 #{effect_id}" if "_reference" in item or status else "未知银河效果"
    name = next((text for value in ((effect_cn or {}).get(effect_id),
                                    item.get("name_cn"), item.get("name"))
                 if (text := _clean_inline(value)) and text != "—"), fallback)
    detail = _effect_detail(item, effect, kind)
    if effect_id in _GLOOM_LINKS:
        detail = _gloom_detail(effect_id, detail, effects or {})
    label = name
    if detail and detail != name:
        label = detail if detail.startswith(name + "：") else f"{name}：{detail}"
    if status in ("待补充", "仅英文"):
        label += f"（{status}）"
    elif not status and name == fallback and "_reference" in item:
        label += "（待补充）"
    if kind >= 0:
        return f"{label} · 类型 {kind}（{types.get(str(kind), '未识别类型')}）"
    if effect_id in history:
        return f"{label} · {types['—']}"
    return label


def planet_display(
    planet_id: str, planet_names: dict[str, str], planet_cn: dict[str, str]
) -> str:
    """星球显示名：优先 starmap 中文名，缺表时保留英文名。"""
    raw = planet_names.get(planet_id)
    if not raw:
        return f"未知星球（{planet_id}）"
    return planet_cn.get(str(raw).upper(), raw)


def _effect_line(
    effect_id: str,
    effects: dict[str, dict[str, Any]],
    meta: dict[str, Any],
    effect_cn: dict[str, str] | None = None,
) -> str:
    return (
        f"- `{effect_id}` — "
        f"{effect_label(effect_id, effects.get(effect_id), meta, effect_cn, effects=effects)}"
    )


def _format_remaining(seconds: int | None) -> str:
    if seconds is None:
        return "未知"
    minutes = max(0, seconds // 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分钟"
    return f"{minutes} 分钟"


def beijing_time(checked_at: str) -> str:
    """把 UTC 时间戳（`YYYY-MM-DDTHH:MM:SSZ`）换算成北京时间（UTC+8）。

    报告头部同时给出 UTC 与北京时间，方便国内维护者直接对照；
    解析失败时返回「未知」，不猜测。
    """
    try:
        stamp = datetime.strptime(checked_at, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except (TypeError, ValueError):
        return "未知"
    return stamp.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def render_report(
    changes: ChangeSet,
    effects: dict[str, dict[str, Any]],
    planet_names: dict[str, str],
    meta: dict[str, Any],
    checked_at: str,
    warnings: list[str],
    initial: bool = False,
    effect_cn: dict[str, str] | None = None,
    planet_cn: dict[str, str] | None = None,
) -> str:
    effect_cn = effect_cn or {}
    planet_cn = planet_cn or {}
    detail_count = sum(
        isinstance(item, dict) and any(item.get(k) not in (None, "", "—")
                                       for k in ("description_cn", "description"))
        for item in meta.values()
    )
    lines = [
        "# HD2 API 内容变更",
        "",
        f"- 检测时间（UTC）：{checked_at}",
        f"- 检测时间（UTC+8，北京时间）：{beijing_time(checked_at)}",
        f"- 当前银河效果定义：{len(effects)} 条",
        f"- 本地 EffectID 对照表：短名 {len(effect_cn)} 条 · 详情 {detail_count} 条",
        "",
    ]
    if initial:
        lines.extend(
            [
                "首次建立基线，未生成变更通知；下一次运行开始做增量比较。",
                "",
            ]
        )
    elif not changes.has_changes:
        lines.extend(["本次未检测到新增、移除或定义变更。", ""])

    if changes.new_effects:
        lines.extend(["## 新增的银河效果 ✅", ""])
        lines.extend(
            _effect_line(effect_id, effects, meta, effect_cn)
            for effect_id in changes.new_effects
        )
        lines.append("")

    # A removed definition belongs to the previous snapshot, including its links.
    previous = effects
    if changes.removed_effect_defs:
        previous = {**effects, **changes.removed_effect_defs}
        previous.update((key, before) for key, before, _ in changes.changed_effects)
        for key in changes.new_effects:
            previous.pop(key, None)
    if changes.removed_effects:
        lines.extend(["## 移除的银河效果 ❌", ""])
        lines.extend(
            _effect_line(effect_id, previous, meta, effect_cn)
            for effect_id in changes.removed_effects
        )
        lines.append("")

    if changes.changed_effects:
        lines.extend(["## 定义变更的银河效果 🔄", ""])
        for effect_id, before, after in changes.changed_effects:
            fields = sorted(
                key
                for key in set(before) | set(after)
                if before.get(key) != after.get(key)
            )
            lines.append(
                f"- `{effect_id}` — "
                f"{effect_label(effect_id, after, meta, effect_cn, effects=effects)}"
            )
            for name in fields:
                left = _clean_inline(json.dumps(before.get(name), ensure_ascii=False))
                right = _clean_inline(json.dumps(after.get(name), ensure_ascii=False))
                lines.append(f"  - `{name}`: `{left}` → `{right}`")
        lines.append("")

    if changes.new_global_events:
        lines.extend(["## 全局事件 📣", ""])
        if changes.global_events_initial:
            lines.extend(
                [
                    "首次启用全局事件侦测；以下为当前仍活跃且此前未跟踪的事件。",
                    "",
                ]
            )
        for event in changes.new_global_events:
            event_id = event["event_id"]
            title = event.get("title") or "未命名事件"
            lines.extend([f"### `{event_id}` · {title}", ""])
            event_meta = [f"剩余 {_format_remaining(event.get('remaining_seconds'))}"]
            if event.get("flag"):
                event_meta.append(f"flag {event['flag']}")
            lines.append("- " + " · ".join(event_meta))
            if event.get("message"):
                quoted = event["message"].replace("\n", "\n> ")
                lines.extend(["", f"> {quoted}"])
            if event.get("effect_ids"):
                lines.extend(["", "**关联效果**", ""])
                lines.extend(
                    _effect_line(str(effect_id), effects, meta, effect_cn)
                    for effect_id in event["effect_ids"]
                )
            if event.get("planet_indices"):
                planets = [
                    planet_display(str(index), planet_names, planet_cn)
                    for index in event["planet_indices"]
                ]
                lines.extend(["", "**涉及星球**：" + "、".join(planets)])
            lines.append("")

    planet_ids = sorted(
        set(changes.planet_effects_added) | set(changes.planet_effects_removed),
        key=int,
    )
    for planet_id in planet_ids:
        lines.extend(
            [
                f"## 变更：{planet_display(planet_id, planet_names, planet_cn)}",
                "",
            ]
        )
        if planet_id in changes.planet_effects_added:
            lines.extend(["### 新增的星球效果 ✅", ""])
            lines.extend(
                _effect_line(effect_id, effects, meta, effect_cn)
                for effect_id in map(str, changes.planet_effects_added[planet_id])
            )
            lines.append("")
        if planet_id in changes.planet_effects_removed:
            lines.extend(["### 移除的星球效果 ❌", ""])
            lines.extend(
                _effect_line(effect_id, previous if effect_id in changes.removed_effect_defs else effects,
                             meta, effect_cn)
                for effect_id in map(str, changes.planet_effects_removed[planet_id])
            )
            lines.append("")

    if warnings:
        lines.extend(["## ⚠️ 侦测告警", ""])
        lines.extend(f"- {warning}" for warning in warnings)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _write_github_output(path: str | None, values: dict[str, Any]) -> None:
    if not path:
        return
    with io.open(path, "a", encoding="utf-8", newline="\n") as stream:
        for key, value in values.items():
            text = str(value).lower() if isinstance(value, bool) else str(value)
            stream.write(f"{key}={text}\n")


def publication_mode(
    changes: ChangeSet, status: str, force: bool = False
) -> dict[str, bool]:
    """Decide whether this run edits Issue #60 and whether it appends a comment.

    Normal runs only publish real semantic changes. A healthy forced report may
    refresh the permanent issue body after the local EffectID catalogue changes
    even when the upstream API did not; it must not add a noisy "no changes"
    comment. Degraded runs never publish a partial/stale report as authoritative.
    """
    healthy = status == "ok"
    return {
        "publish_issue": healthy and (changes.has_changes or force),
        "append_comment": healthy and changes.has_changes,
    }


def _data_is_fresh(data: dict[str, Any], max_age_hours: float) -> bool:
    raw = data.get("fetchedAt")
    if not isinstance(raw, str):
        return False
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return False
        age = (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds()
        return -600 <= age <= max_age_hours * 3600
    except (TypeError, ValueError, OverflowError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", default=DEFAULT_BASELINE)
    parser.add_argument("--data", default=DEFAULT_DATA)
    parser.add_argument("--report", default="")
    parser.add_argument(
        "--latest-report",
        default=DEFAULT_LATEST_REPORT,
        help="仅在有变化时写出的仓库内报告",
    )
    parser.add_argument("--github-output", default="")
    parser.add_argument("--max-data-age-hours", type=float, default=2.0)
    parser.add_argument(
        "--init",
        action="store_true",
        help="强制把当前完整快照写成新基线，不发送变更",
    )
    parser.add_argument(
        "--force-latest-report",
        action="store_true",
        help="即使本次没有变化，也写出 --latest-report（用于手动 CI 取证）",
    )
    args = parser.parse_args()

    warnings: list[str] = []
    checked_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    effect_cn = _load_effect_cn()
    planet_cn = _load_planet_cn()

    effects: dict[str, dict[str, Any]] | None = None
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            effects = normalize_effects(fetch_json(EFFECTS_URL, HEADERS))
            break
        except Exception as exc:  # Network and malformed payloads share the fallback.
            last_error = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    if effects is None:
        warnings.append(
            f"GalacticWarEffects 获取失败，效果定义基线保持不变："
            f"{type(last_error).__name__}: {last_error}"
        )

    global_events: list[dict[str, Any]] | None = None
    global_event_max_id = 0
    last_global_error: Exception | None = None
    for attempt in range(3):
        try:
            companion = fetch_json(COMPANION_LIVE, COMPANION_HEADERS)
            global_events, global_event_max_id, _war_time = normalize_global_events(
                companion
            )
            break
        except Exception as exc:
            last_global_error = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    if global_events is None:
        warnings.append(
            "全局事件获取失败，global_event_id 基线保持不变："
            f"{type(last_global_error).__name__}: {last_global_error}"
        )

    data = _load_json(args.data, {})
    if not isinstance(data, dict):
        data = {}
        warnings.append("data.json 无法解析为对象，本轮跳过星球效果比较")
    if data and not _data_is_fresh(data, args.max_data_age_hours):
        warnings.append(
            f"data.json 的 fetchedAt 缺失、过旧或晚于当前时间，"
            f"本轮跳过星球效果比较（阈值 {args.max_data_age_hours:g} 小时）"
        )
        data = {}

    planet_effects: dict[str, list[int]] | None = None
    planet_names: dict[str, str] = {}
    if data:
        try:
            planet_effects, planet_names = normalize_planet_effects(data)
        except Exception as exc:
            warnings.append(f"data.json 星球效果无法比较：{type(exc).__name__}: {exc}")

    baseline_value = _load_json(args.baseline, {})
    if not isinstance(baseline_value, dict):
        warnings.append("已有基线不是对象，将重新建立基线")
        baseline_value = {}
    baseline = baseline_value or {}
    baseline_ready = bool(
        baseline.get("effects") and baseline.get("planet_effects")
    )

    effects_ok = effects is not None
    planets_ok = planet_effects is not None
    global_events_ok = global_events is not None
    initial = args.init or not baseline_ready
    if initial and not (effects_ok and planets_ok and global_events_ok):
        warnings.append("首次基线需要效果定义、星球快照和全局事件同时可用；本轮未写基线")
        changes = ChangeSet()
        report = render_report(
            changes,
            effects or {},
            planet_names,
            _load_effect_meta(),
            checked_at,
            warnings,
            initial=True,
            effect_cn=effect_cn,
            planet_cn=planet_cn,
        )
        if args.report:
            _write_text(args.report, report)
        if args.force_latest_report:
            _write_text(args.latest_report, report)
        _write_github_output(
            args.github_output,
            {
                "has_changes": False,
                "change_count": 0,
                "status": "degraded",
                "publish_issue": False,
                "append_comment": False,
            },
        )
        print(report, end="")
        return 0

    if initial:
        changes = ChangeSet()
        new_baseline = {
            "_meta": {
                "version": 2,
                "war_id": WAR_ID,
                "updated_at": checked_at,
                "source": EFFECTS_URL,
            },
            "effects": effects,
            "planet_effects": planet_effects,
            "global_event_id": global_event_max_id,
        }
        _write_json_atomic(args.baseline, new_baseline)
    else:
        comparable_effects = effects if effects_ok else baseline.get("effects") or {}
        comparable_planets = (
            planet_effects
            if planets_ok
            else baseline.get("planet_effects") or {}
        )
        changes = diff_snapshots(
            baseline,
            comparable_effects,
            comparable_planets,
        )
        has_global_cursor = isinstance(baseline.get("global_event_id"), int)
        previous_global_event_id = (
            baseline["global_event_id"] if has_global_cursor else 0
        )
        baseline_dirty = False
        if global_events_ok:
            if not has_global_cursor:
                changes.global_events_initial = True
                after_global_event_id = 0
            else:
                after_global_event_id = previous_global_event_id
            changes.new_global_events = eligible_global_events(
                global_events,
                comparable_effects,
                after_global_event_id,
            )
            next_global_event_id = max(
                previous_global_event_id,
                global_event_max_id,
            )
            if not has_global_cursor or next_global_event_id != previous_global_event_id:
                baseline["global_event_id"] = next_global_event_id
                baseline_dirty = True
        # Do not let a failed source advance its half of the baseline.
        if effects_ok:
            baseline["effects"] = effects
        if planets_ok:
            baseline["planet_effects"] = planet_effects
        if changes.has_changes or baseline_dirty:
            baseline.setdefault("_meta", {})
            baseline["_meta"].update(
                {
                    "version": 2,
                    "war_id": WAR_ID,
                    "updated_at": checked_at,
                    "source": EFFECTS_URL,
                }
            )
            _write_json_atomic(args.baseline, baseline)

    report_effects = effects or baseline.get("effects") or {}
    report = render_report(
        changes,
        report_effects,
        planet_names,
        _load_effect_meta(),
        checked_at,
        warnings,
        initial=initial,
        effect_cn=effect_cn,
        planet_cn=planet_cn,
    )
    if args.report:
        _write_text(args.report, report)
    if changes.has_changes or args.force_latest_report:
        _write_text(args.latest_report, report)

    status = (
        "ok"
        if effects_ok and planets_ok and global_events_ok
        else "degraded"
    )
    publication = publication_mode(
        changes, status, force=args.force_latest_report
    )
    _write_github_output(
        args.github_output,
        {
            "has_changes": changes.has_changes,
            "change_count": changes.count,
            "status": status,
            **publication,
        },
    )
    print(report, end="")
    print(
        f"SUMMARY has_changes={str(changes.has_changes).lower()} "
        f"count={changes.count} status={status}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
