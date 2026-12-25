# -*- coding: utf-8 -*-
"""网站数据抓取脚本 v2（GitHub Actions 定时运行）

数据源三级回退（与 HD2-Bot 插件逻辑一致）：
  1. 官方 API（api.live.prod.thehelldiversgame.com，X-Super-Client 头）
  2. 社区 companion（helldiverscompanion.com live 聚合）
  3. helldivers2.dev（浏览器可直连）

统一输出为网站兼容格式（owner=字符串阵营名、sector=字符串名、
published=ISO 时间、planet 含 name/currentOwner/maxHealth 等）：
  { "fetchedAt", "source", "war", "planets", "campaigns", "assignments", "dispatches" }
"""
import json
import hashlib
import os
import re
import sys
import time
import tempfile
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timedelta

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Optional root override; default remains the repository containing this script.
SITE_ROOT = os.path.abspath(os.environ.get("HD2_SITE_ROOT") or os.path.join(os.path.dirname(__file__), ".."))

def write_json_atomic(dest, value):
    """Readers see either the previous complete snapshot or the new complete snapshot."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=".snapshot-", suffix=".json", dir=os.path.dirname(dest))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=1)
        os.replace(temp, dest)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def normalize_regions(obj):
    """Join runtime status and static mechanics by identity, never array position."""
    info = {(r.get("planetIndex"), r.get("regionIndex")): r
            for r in (obj.get("warInfo") or {}).get("planetRegions") or []}
    regions = {}
    for r in (obj.get("warStatus") or {}).get("planetRegions") or []:
        pi, ri = r.get("planetIndex"), r.get("regionIndex")
        if pi is None or ri is None:
            continue
        meta = info.get((pi, ri), {})
        regions.setdefault(pi, []).append({
            "regionIndex": ri, "owner": norm_owner(r.get("owner")),
            "health": r.get("health"), "players": r.get("players", 0),
            "isAvailable": r.get("isAvailable"), "availabilityFactor": r.get("availabilityFactor"),
            "maxHealth": meta.get("maxHealth"), "damageMultiplier": meta.get("damageMultiplier"),
            "flags": meta.get("flags"), "regionSize": meta.get("regionSize"),
        })
    for rows in regions.values():
        rows.sort(key=lambda row: row["regionIndex"])
    return regions

OFFICIAL_API = "https://api.live.prod.thehelldiversgame.com"
COMPANION_LIVE = "https://helldiverscompanion.com/api/hell-divers-2-api/get-api-data-live"
EXTENDED_API_URL = "https://cdn.helldiverscompanion.com/live/extendedApiInformation/2days.json"
HD2DEV = "https://api.helldivers2.dev/api/v1"
WAR_ID = 801

HEADERS_OFFICIAL = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AstrBot-HD2-Plugin/1.0",
    "Accept": "application/json",
    "X-Super-Client": "Jerry114514",
    "X-Super-Contact": "Kar98kyj@qq.com",
    "Accept-Language": "en-US",
}
HEADERS_HD2DEV = {
    "User-Agent": "Mozilla/5.0 AstrBot-HD2-Plugin/1.0",
    "Accept": "application/json",
    "X-Super-Client": "hd2-site",
    "X-Super-Contact": "https://github.com/Jerry114514",
}

# 数字 owner -> 阵营名（官方/companion 通用）
OWNER_MAP = {0: "Humans", 1: "Humans", 2: "Terminids", 3: "Automaton", 4: "Illuminate"}
# 官方 sector 数字 -> 名称（fallback，实际用 hd2dev 覆盖）
SECTOR_ID = {
    0: "Sol", 1: "Barnard", 2: "Tau Ceti", 3: "Pictor", 4: "Titania", 5: "Canopus",
    6: "Kessel", 7: "Yezub", 8: "Angels Venture", 9: "Crux", 10: "Ursa Major",
    11: "Kronos", 12: "Draco", 13: "Rictus", 14: "Aurora", 15: "Jin Xi",
    16: "Fenrir", 17: "Meridian", 18: "Valdis", 19: "Farsight", 20: "Gacrux",
}

# ---- 星球名兜底：本地对照表 ----
# 为什么不只用 hd2dev：hd2dev 是社区中转，会整段失败（Actions 上实测过），
# 而星球名此前**只**从它那里回填。一旦失败，273 颗星球全部退化成 PLANET_<index>，
# 连锁后果是 assets/planet-icons/index.json 按真实名索引 → 全部查不到 →
# 地图上所有星球图标消失（2026-09 实际发生的事故）。
# planet_index.json 是 index -> 英文名的稳定对照表（随 sync-tables 每日同步），
# 用它兜底可以保证「名字永远不会丢」。
_TABLES_DIR = os.path.join(SITE_ROOT, "HD2-Galatic_war-Map", "tables")


def _load_name_by_index():
    """读取 tables/planet_index.json，返回 {index:int -> 英文名}；读不到返回 {}。"""
    try:
        p = os.path.join(_TABLES_DIR, "planet_index.json")
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
        out = {}
        for k, v in raw.items():
            try:
                if isinstance(v, str) and v.strip():
                    out[int(k)] = v.strip()
            except (TypeError, ValueError):
                continue
        print(f"  [OK] 本地星球名对照表 planet_index.json（{len(out)} 条）")
        return out
    except Exception as e:
        print(f"  [FAIL] 本地星球名对照表: {type(e).__name__}: {e}")
        return {}


NAME_BY_INDEX = _load_name_by_index()


def name_of_index(idx, fallback):
    """优先本地对照表，其次传入的（可能是 hd2dev 的）名字。"""
    n = NAME_BY_INDEX.get(idx)
    return n if n else fallback


def _load_biome_by_name():
    """读取 tables/planet_biomes.json，返回 {星球英文名(大写) -> biome 名}；读不到返回 {}。

    背景同 planet_index.json：biome 只由 hd2dev 提供，它偶发失败（限流）时 273 颗星球的
    biome 会**全部**退化成空字符串，前端所有环境图一起消失（2026-09 实际发生）。
    本表随仓库提交，失败时按星球名兜底，避免单个上游抖动导致环境图全灭。"""
    try:
        p = os.path.join(_TABLES_DIR, "planet_biomes.json")
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
        out = {str(k).strip().upper(): str(v).strip() for k, v in raw.items() if v}
        print(f"  [OK] 本地 biome 对照表 planet_biomes.json（{len(out)} 条）")
        return out
    except Exception as e:
        print(f"  [FAIL] 本地 biome 对照表: {type(e).__name__}: {e}")
        return {}


BIOME_BY_NAME = _load_biome_by_name()


def fetch_json(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def try_fetch(label, fn):
    try:
        data = fn()
        print(f"  [OK] {label}")
        return data
    except Exception as e:
        print(f"  [FAIL] {label}: {type(e).__name__}: {e}")
        return None


def norm_owner(v):
    """owner: 数字/字符串 -> 阵营字符串"""
    if isinstance(v, int):
        return OWNER_MAP.get(v, "Unknown")
    if isinstance(v, str):
        if v.isdigit():
            return OWNER_MAP.get(int(v), "Unknown")
        return v
    return "Unknown"


def norm_time(v):
    """published: epoch 秒/毫秒 或 ISO -> ISO 字符串"""
    if isinstance(v, (int, float)):
        try:
            n = int(v)
            # 毫秒（13 位）或秒（10 位）
            if n > 10_000_000_000:
                n = n // 1000
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(n))
        except Exception:
            return ""
    return v or ""


def now_cn() -> str:
    """当前时间（UTC+8，Asia/Hong_Kong），格式 ISO 带时区"""
    try:
        from datetime import datetime, timezone, timedelta
        return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%dT%H:%M:%S+08:00")
    except Exception:
        return time.strftime("%Y-%m-%dT%H:%M:%S+08:00")


SNAPSHOT_FILE = os.path.join(SITE_ROOT, "scripts", ".data_snapshot.json")
MAXH_CACHE_FILE = os.path.join(SITE_ROOT, "scripts", ".maxhealth_cache.json")


def _load_maxh_cache() -> dict:
    """读取 maxHealth 缓存（hd2dev 成功时写入，失败时兜底）"""
    try:
        if os.path.exists(MAXH_CACHE_FILE):
            with open(MAXH_CACHE_FILE, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_maxh_cache(mapping: dict) -> None:
    """保存 maxHealth 缓存：{index: maxHealth}"""
    try:
        with open(MAXH_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(mapping, f, ensure_ascii=False)
    except Exception:
        pass


def _load_snapshot() -> dict:
    """读取上次成功抓取快照（MO 空时兜底）"""
    try:
        if os.path.exists(SNAPSHOT_FILE):
            with open(SNAPSHOT_FILE, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_snapshot(data: dict) -> None:
    """保存本次成功抓取快照（assignments/dss/campaigns + 星球效果）。"""
    try:
        active_effects = {}
        for planet in data.get("planets") or []:
            index = planet.get("index")
            if index is None or not isinstance(planet.get("activeEffects"), list):
                continue
            active_effects[str(index)] = list(planet["activeEffects"])
        snap = {
            "savedAt": now_cn(),
            "savedAtUnix": time.time(),
            "assignments": data.get("assignments"),
            "dss": data.get("dss"),
            "campaigns": data.get("campaigns"),
            "activeEffects": active_effects,
        }
        with open(SNAPSHOT_FILE, "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False)
    except Exception:
        pass


def apply_active_effects_fallback(planets: list, snapshot: dict) -> int:
    """Restore all active effects only when a source returned a globally empty set.

    Partial non-empty snapshots are trusted so legitimate per-planet removals
    are not masked. The fallback exists for the upstream/parser failure mode
    where every planet appears to have lost every effect at once.
    """
    if sum(len(p.get("activeEffects") or []) for p in planets) != 0:
        return 0

    saved = snapshot.get("activeEffects") if isinstance(snapshot, dict) else {}
    if not isinstance(saved, dict) or not saved:
        return 0

    restored = 0
    for planet in planets:
        index = planet.get("index")
        if index is None:
            continue
        ids = saved.get(str(index), saved.get(index))
        if isinstance(ids, list) and ids:
            planet["activeEffects"] = list(ids)
            restored += len(ids)
    return restored


# ---------------- 官方源 ----------------
def normalize_dss(station, war_time, client_time_ms, source):
    """Preserve funding progress, resource identity and the actual snapshot clock separately."""
    actions = []
    for action in station.get("tacticalActions") or []:
        costs = [{"itemMixId": cost.get("itemMixId"), "target": cost.get("targetValue"),
                  "current": cost.get("currentValue"), "deltaPerSec": cost.get("deltaPerSecond"),
                  "maxDonation": cost.get("maxDonationAmount"),
                  "maxDonationPeriodSec": cost.get("maxDonationPeriodSeconds")}
                 for cost in action.get("cost") or []]
        actions.append({"id32": action.get("id32"), "name": action.get("name"),
                        "strategicDescription": action.get("strategicDescription"),
                        "status": action.get("status"),
                        "expireAtWarTime": action.get("statusExpireAtWarTimeSeconds"),
                        "effectIds": action.get("effectIds") or [],
                        "activeEffectIds": action.get("activeEffectIds") or [], "cost": costs})
    return {"id32": station.get("id32"), "planetIndex": station.get("planetIndex"),
            "activeEffectIds": station.get("activeEffectIds") or [],
            "electionEnd": norm_time(station.get("currentElectionEndWarTime")),
            "electionEndWarTime": station.get("currentElectionEndWarTime"),
            "clientTimeMs": client_time_ms, "currentWarTime": war_time,
            "tacticalActions": actions, "flags": station.get("flags"),
            "donationUpdatedAtMs": client_time_ms, "donationSource": source}


def restore_dss_actions(current, previous):
    """A new station/war clock must not make an old donation snapshot look fresh."""
    result = dict(current)
    result["tacticalActions"] = previous["tacticalActions"]
    result["donationUpdatedAtMs"] = previous.get("donationUpdatedAtMs", previous.get("clientTimeMs"))
    result["donationSource"] = "snapshot"
    return result


def normalize_assignment(raw, clock=None, war_now=None):
    """Normalize one assignment while retaining every order channel."""
    if not isinstance(raw, dict):
        return None
    setting = raw.get("setting") or {}
    out = {
        "id": raw.get("id32") or raw.get("id"),
        "briefing": setting.get("overrideBrief") or raw.get("briefing") or "",
        "title": setting.get("overrideTitle") or raw.get("title") or "MAJOR ORDER",
        "tasks": setting.get("tasks") or raw.get("tasks") or [],
        "progress": raw.get("progress") or [],
        "expiration": norm_time(raw.get("expiration")),
    }
    if raw.get("startTime") is not None:
        out["startTime"] = raw["startTime"]
    if raw.get("expiresIn") is not None:
        out["expiresIn"] = raw["expiresIn"]
    if setting.get("reward") is not None:
        out["reward"] = setting["reward"]
    if setting.get("rewards") is not None:
        out["rewards"] = setting["rewards"]
    if clock is not None and war_now is not None and raw.get("startTime") is not None:
        out["startedAt"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ",
            time.gmtime(float(clock) + float(raw["startTime"]) - float(war_now)),
        )
    if clock is not None and raw.get("expiresIn") is not None:
        out["deadline"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ",
            time.gmtime(float(clock) + float(raw["expiresIn"])),
        )
    return out


def fetch_official():
    st = fetch_json(f"{OFFICIAL_API}/api/WarSeason/{WAR_ID}/Status", HEADERS_OFFICIAL, 20)
    wi = fetch_json(f"{OFFICIAL_API}/api/WarSeason/{WAR_ID}/WarInfo", HEADERS_OFFICIAL, 20)
    ass = fetch_json(f"{OFFICIAL_API}/api/v2/Assignment/War/{WAR_ID}", HEADERS_OFFICIAL, 20)
    stats = fetch_json(f"{OFFICIAL_API}/api/Stats/War/{WAR_ID}/Summary", HEADERS_OFFICIAL, 20)
    news = fetch_json(f"{OFFICIAL_API}/api/NewsFeed/{WAR_ID}?maxEntries=30", HEADERS_OFFICIAL, 20)

    info_by_idx = {p.get("index"): p for p in (wi.get("planetInfos") or [])}
    ps_by_idx = {p.get("index"): p for p in (st.get("planetStatus") or [])}

    planets = []
    # 行动变量索引：planet index -> [galacticEffectId]
    effects_by_planet = {}
    for ef in (st.get("planetActiveEffects") or []):
        # Status uses `index`; keep `planetIndex` as compatibility for older
        # responses. Using only planetIndex silently produced an empty map.
        pi = ef.get("index", ef.get("planetIndex"))
        gid = ef.get("galacticEffectId")
        if pi is not None and gid is not None:
            lst = effects_by_planet.setdefault(pi, [])
            if gid not in lst:  # 去重：官方数据偶发同星球重复效果
                lst.append(gid)
    for idx in sorted(set(info_by_idx) | set(ps_by_idx)):
        info = info_by_idx.get(idx, {})
        ps = ps_by_idx.get(idx, {})
        max_h = ps.get("maxHealth", 0) or 1
        regen = ps.get("regenPerSecond") or 0
        resistance = round(regen * 3600 / max_h * 100, 2) if max_h else 0
        planets.append({
            "index": idx,
            "name": info.get("name") or f"PLANET_{idx}",
            "sector": info.get("sector") if isinstance(info.get("sector"), str) else SECTOR_ID.get(info.get("sector"), ""),
            "currentOwner": norm_owner(ps.get("owner")),
            "health": ps.get("health", 0),
            "maxHealth": max_h,
            "players": ps.get("players", 0),
            "attacking": bool(ps.get("attacking")),
            "resistance": resistance,
            "activeEffects": effects_by_planet.get(idx, []),
        })

    campaigns = []
    for c in (st.get("campaigns") or []):
        pi = c.get("planetIndex")
        info = info_by_idx.get(pi, {})
        ps = ps_by_idx.get(pi, {})
        campaigns.append({
            "id": c.get("id"),
            "faction": norm_owner(c.get("faction") if c.get("faction") else ps.get("owner")),
            "type": c.get("type", 0),
            # 官方 type 语义：0=解放战，1/4=防御战
            "campaignType": "defense" if c.get("type") in (1, 4, "1", "4", "defense") else "liberation",
            "count": c.get("campaignId"),
            "planet": {
                "index": pi,
                "name": info.get("name") or f"PLANET_{pi}",
                "sector": info.get("sector") if isinstance(info.get("sector"), str) else SECTOR_ID.get(info.get("sector"), ""),
                "currentOwner": norm_owner(ps.get("owner")),
            },
        })
    for ev in (st.get("planetEvents") or []):
        pi = ev.get("planetIndex")
        info = info_by_idx.get(pi, {})
        ps = ps_by_idx.get(pi, {})
        max_h = ev.get("maxHealth") or ps.get("maxHealth") or 0
        cur_h = ev.get("health") or ps.get("health") or 0
        # 入侵等级：maxHealth / 50000（四舍五入）
        invasion_level = round(max_h / 50000) if max_h else None
        war_now = st.get("time") or 0
        s_t = ev.get("startTime") or 0
        e_t = ev.get("expireTime") or 0
        # 防守方进度 = (总血量 - 剩余血量) / 总血量 × 100%（已造成伤害占比，独立）
        defenders_prog = round(max(0, min(1, (max_h - cur_h) / max_h)) * 100, 2) if max_h else None
        # 进攻方固定速率 = 100 / 总时长小时（游戏机制：总时长确定进攻速率，如 48h → 2.083%/h）
        total_h = (e_t - s_t) / 3600 if (e_t and s_t and e_t > s_t) else 0
        attacker_rate_fixed = round(100 / total_h, 3) if total_h > 0 else None
        # 进攻方进度 = 固定速率 × 已历经时间（独立计算，非互补）
        if attacker_rate_fixed is not None and s_t and war_now and (war_now - s_t) > 0:
            elapsed_h = (war_now - s_t) / 3600
            attackers_prog = round(min(100, attacker_rate_fixed * elapsed_h), 2)
        else:
            attackers_prog = None
        remain_s = max(0, e_t - war_now) if (war_now and e_t) else None
        campaigns.append({
            "id": ev.get("id") or ev.get("eventId"),
            "faction": norm_owner(ev.get("race") if ev.get("race") is not None else ev.get("faction")),
            "type": "defense",
            "eventType": ev.get("eventType", 1),
            "campaignType": "defense",
            "attackersProgress": attackers_prog,
            "defendersProgress": defenders_prog,
            "attackersRate": attacker_rate_fixed,
            "startTime": s_t,
            "remainingTime": remain_s,
            "invasionLevel": invasion_level,
            "count": 0,
            "planet": {
                "index": pi,
                "name": info.get("name") or f"PLANET_{pi}",
                "sector": info.get("sector") if isinstance(info.get("sector"), str) else SECTOR_ID.get(info.get("sector"), ""),
                "currentOwner": norm_owner(ps.get("owner")),
            },
        })

    # 去重：同一星球可能同时出现在 campaigns 与 planetEvents（官方双来源）
    # 优先保留 defense 版（含双进度/剩余时间数据）；解放战保留 campaigns 数字版
    seen_planet = {}
    for c in campaigns:
        pi = c.get("planet", {}).get("index")
        if pi is None:
            continue
        is_defense = c.get("type") == "defense" or c.get("eventType") is not None
        if pi not in seen_planet:
            seen_planet[pi] = c
        else:
            exist = seen_planet[pi]
            exist_is_defense = exist.get("type") == "defense" or exist.get("eventType") is not None
            # 新条目是 defense 且现有不是 -> 覆盖（保留双进度）
            if is_defense and not exist_is_defense:
                seen_planet[pi] = c
            # 两个都是 defense -> 保留 eventType 非 None 的（官方版信息全）
            elif is_defense and exist_is_defense:
                if c.get("eventType") is not None and exist.get("eventType") is None:
                    seen_planet[pi] = c
    campaigns = list(seen_planet.values())

    raw_assignments = ass if isinstance(ass, list) else ([ass] if isinstance(ass, dict) else [])
    assignments_all = [
        item for item in (
            normalize_assignment(a, time.time(), st.get("time"))
            for a in raw_assignments if isinstance(a, dict)
        ) if item
    ]
    assignment = assignments_all[0] if assignments_all else None

    war = {"time": st.get("time") or 0}
    if stats:
        war["statistics"] = {"playerCount": (stats.get("statistics") or {}).get("playerCount", 0),
                             "missionsWon": 0, "missionsLost": 0}
        war["started"] = stats.get("started")
        war["ended"] = stats.get("ended")

    dispatches = [{"id": n.get("id"), "published": norm_time(n.get("published")),
                   "type": n.get("type"), "message": n.get("message")} for n in (news or [])]

    # DSS 空间站（官方 Status.spaceStations）
    dss = None
    ss_list = st.get("spaceStations") or []
    if ss_list:
        s0 = ss_list[0]
        dss = {
            "id32": s0.get("id32"),
            "planetIndex": s0.get("planetIndex"),
            "activeEffectIds": s0.get("activeEffectIds") or [],
            "electionEnd": norm_time(s0.get("currentElectionEndWarTime")),
            "electionEndWarTime": s0.get("currentElectionEndWarTime"),
            # warTime 换算基准（与 companion 分支一致）：抓取时刻真实时间(ms) + 当前 warTime
            "clientTimeMs": int(time.time() * 1000),
            "currentWarTime": st.get("time") or 0,
            "tacticalActions": [],
            "donationUpdatedAtMs": None,
            "donationSource": "unavailable",
            "flags": s0.get("flags"),
        }
        # Status owns station-wide effects; detail owns action costs.
        sid = s0.get("id32")
        if sid is not None:
            detail = try_fetch("官方 DSS", lambda: fetch_json(
                f"{OFFICIAL_API}/api/SpaceStation/{WAR_ID}/{sid}", HEADERS_OFFICIAL, 20))
            if detail and detail.get("tacticalActions"):
                dss = normalize_dss(detail, st.get("time") or 0, int(time.time() * 1000), "official")
                dss["activeEffectIds"] = dss["activeEffectIds"] or (s0.get("activeEffectIds") or [])

    return {"war": war, "planets": planets, "campaigns": campaigns,
            "assignments": assignment, "assignments_all": assignments_all,
            "dispatches": dispatches, "dss": dss,
            "planet_events": st.get("planetEvents") or []}


def _episode_list(obj):
    """官方 Episode 接口返回 {"episodes": [...]}；兼容裸 list / 其它单 list 容器。"""
    if isinstance(obj, list):
        return [e for e in obj if isinstance(e, dict)]
    if isinstance(obj, dict):
        for key in ("episodes", "Episodes", "data"):
            value = obj.get(key)
            if isinstance(value, list):
                return [e for e in value if isinstance(e, dict)]
        for value in obj.values():
            if isinstance(value, list):
                return [e for e in value if isinstance(e, dict)]
    return []


def fetch_official_episodes():
    """官方战役（Episode）API：GET /api/Episode/801/。

    战役选择的权威来源：按 startWarTime 取最新、status==0 为进行中。
    封面图 id 在 bannerImageId32，各阶段简报图在 phases[].introMediaId32。
    注意：该接口强制要求 Accept-Language，缺失会 400（HEADERS_OFFICIAL 已带）。
    """
    obj = fetch_json(f"{OFFICIAL_API}/api/Episode/{WAR_ID}/", HEADERS_OFFICIAL, 25)
    return _episode_list(obj)


# ---------------- companion 源 ----------------
def _clean_war_stats(raw):
    """warStats 清洗：galaxy_stats 原样；planets_stats 过滤 planetIndex<0 的哨兵假数据"""
    if not isinstance(raw, dict):
        return {}
    out = {}
    gs = raw.get("galaxy_stats")
    if isinstance(gs, dict):
        out["galaxy_stats"] = gs
    plist = raw.get("planets_stats") or []
    if isinstance(plist, list):
        out["planets_stats"] = [x for x in plist if isinstance(x, dict) and (x.get("planetIndex") or 0) >= 0]
    return out


def fetch_companion():
    obj = fetch_json(COMPANION_LIVE, {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AstrBot-HD2-Plugin/1.0",
        "Accept": "application/json",
    }, 25)
    ws = obj.get("warStatus") or {}
    ps_list = ws.get("planetStatus") or []

    # 行动变量索引：planetIndex -> [galacticEffectId]（companion planetActiveEffects 字段为 index）
    comp_effects = {}
    for ef in (ws.get("planetActiveEffects") or []):
        pi = ef.get("index") if ef.get("index") is not None else ef.get("planetIndex")
        gid = ef.get("galacticEffectId")
        if pi is not None and gid is not None:
            lst = comp_effects.setdefault(pi, [])
            if gid not in lst:  # 去重：companion 偶发同星球重复效果（如 HEZE BAY 1375）
                lst.append(gid)

    comp_regions = normalize_regions(obj)

    planets = []
    for ps in ps_list:
        planets.append({
            "index": ps.get("index"),
            "name": f"PLANET_{ps.get('index')}",
            "sector": "",
            "currentOwner": norm_owner(ps.get("owner")),
            "health": ps.get("health", 0),
            "maxHealth": 0,  # companion 无 maxHealth，合并阶段用 hd2dev 补
            "players": ps.get("players", 0),
            "attacking": bool(ps.get("attacking")),
            "activeEffects": comp_effects.get(ps.get("index"), []),
            "regenPerSecond": ps.get("regenPerSecond") or 0,
            "position": ps.get("position") or {"x": 0, "y": 0},
            "regions": comp_regions.get(ps.get("index"), []),
        })

    campaigns = []
    for c in (ws.get("campaigns") or []):
        pi = c.get("planetIndex")
        ps = next((p for p in ps_list if p.get("index") == pi), {})
        campaigns.append({
            "id": c.get("id"),
            "faction": norm_owner(c.get("race") or ps.get("owner")),
            "type": c.get("type", 0),
            "count": c.get("count"),
            "planet": {"index": pi, "name": f"PLANET_{pi}", "sector": "",
                       "currentOwner": norm_owner(ps.get("owner"))},
        })
    for ev in (ws.get("planetEvents") or []):
        pi = ev.get("planetIndex")
        max_h = ev.get("maxHealth") or 0
        cur_h = ev.get("health") or 0
        invasion_level = round(max_h / 50000) if max_h else None
        war_now = ws.get("time") or comp.get("timeSinceStart") or 0
        s_t = ev.get("startTime") or 0
        e_t = ev.get("expireTime") or 0
        # 防守方进度 = (总血量 - 剩余血量) / 总血量 × 100%（已造成伤害占比，独立）
        defenders_prog = round(max(0, min(1, (max_h - cur_h) / max_h)) * 100, 2) if max_h else None
        # 进攻方固定速率 = 100 / 总时长小时
        total_h = (e_t - s_t) / 3600 if (e_t and s_t and e_t > s_t) else 0
        attacker_rate_fixed = round(100 / total_h, 3) if total_h > 0 else None
        # 进攻方进度 = 固定速率 × 已历经时间
        if attacker_rate_fixed is not None and s_t and war_now and (war_now - s_t) > 0:
            elapsed_h = (war_now - s_t) / 3600
            attackers_prog = round(min(100, attacker_rate_fixed * elapsed_h), 2)
        else:
            attackers_prog = None
        remain_s = max(0, e_t - war_now) if (war_now and e_t) else None
        campaigns.append({
            "id": ev.get("id") or ev.get("eventId"),
            "faction": norm_owner(ev.get("race")),
            "type": "defense",
            "eventType": ev.get("eventType", 1),
            "campaignType": "defense",
            "attackersProgress": attackers_prog,
            "defendersProgress": defenders_prog,
            "attackersRate": attacker_rate_fixed,
            "startTime": s_t,
            "remainingTime": remain_s,
            "invasionLevel": invasion_level,
            "count": 0,
            "planet": {"index": pi, "name": f"PLANET_{pi}", "sector": "", "currentOwner": "Humans"},
        })

    mos = obj.get("majorOrders") or []
    # Companion provides an independent UTC anchor, including during hd2dev outages.
    clock = (obj.get("clientTime") or int(time.time() * 1000)) / 1000
    assignments_all = [
        item for item in (
            normalize_assignment(m, clock, ws.get("time"))
            for m in mos if isinstance(m, dict)
        ) if item
    ]
    assignment = assignments_all[0] if assignments_all else None

    war = {"statistics": {"playerCount": (ws.get("statistics") or {}).get("playerCount", 0),
                          "missionsWon": 0, "missionsLost": 0}}

    dispatches = []
    for n in sorted((obj.get("news") or []), key=lambda x: x.get("id", 0), reverse=True)[:30]:
        # 保留原始 warTime（秒），由 main() 用 clientTime/warStatus.time 换算真实时间
        dispatches.append({"id": n.get("id"), "published": n.get("published"),
                           "type": n.get("type"), "message": n.get("message")})

    # DSS 空间站（companion spaceStations，含 tacticalActions 捐献数据）
    dss = None
    ss_list = obj.get("spaceStations") or []
    if ss_list:
        s0 = ss_list[0]
        dss = normalize_dss(s0, (obj.get("warStatus") or {}).get("time") or 0,
                            obj.get("clientTime"), "companion")

    return {"war": war, "planets": planets, "campaigns": campaigns,
            "assignments": assignment, "assignments_all": assignments_all,
            "dispatches": dispatches, "dss": dss,
            "war_stats": _clean_war_stats(obj.get("warStats")),
            "planet_events": ws.get("planetEvents") or [],
            "planet_attacks": ws.get("planetAttacks") or [],
            # 「进行中的战役」原始素材：episodes 为战役（含三阶段/奖励/简报），
            # episodesStatus 给出每个战役当前推进到哪一阶段（2026-09-20 新增）
            "episodes": obj.get("episodes") or [],
            "episodesStatus": obj.get("episodesStatus") or [],
            "_clientTimeMs": obj.get("clientTime"),
            "_currentWarTime": (obj.get("warStatus") or {}).get("time") or 0}


# ---------------- 「进行中的战役」源 ----------------
# 上游：companion live API 的 episodes / episodesStatus（helldiverscompanion.com/#overview
# 的 ACTIVE CAMPAIGN 区块用的就是这两个字段）。
# 中文层：HD2-Galatic_war-Map/data/campaign_zh.json（按 id32 覆盖，缺失回退英文）。
CAMPAIGN_ZH_PATH = os.path.abspath(os.path.join(
    SITE_ROOT, "HD2-Galatic_war-Map", "data", "campaign_zh.json"))

_TAG_RE = re.compile(r"<[^>]*>")
_PHASE_STATUS_FALLBACK = {0: ("in_progress", "进行中"), 2: ("success", "成功"), 3: ("failure", "失败")}
# 阵营中文名一律走站内口径（terms.json / factions.json）：Illuminate = 光能者。
# 2026-09-23 修正：此前这里写的是上游用的「光能族」，与站内统一口径不一致
# （战役文本走中文层时看不出来，一旦 campaign_zh.json 缺键就会回退到这个兜底并露出旧译名）。
_RACE_FALLBACK = {1: ("Humans", "超级地球"), 2: ("Terminids", "终结族"),
                  3: ("Automaton", "机器人"), 4: ("Illuminate", "光能者")}


def _plain(text):
    """剥离 <i=1> 之类富文本标记与首尾空白（上游剧情文本内嵌强调标记）。"""
    if not isinstance(text, str):
        return ""
    return _TAG_RE.sub("", text.replace("\r\n", "\n")).strip()


def _load_campaign_zh():
    """读中文化层；缺失/损坏时返回空字典（全英文兜底，绝不抛错）。"""
    try:
        with open(CAMPAIGN_ZH_PATH, encoding="utf-8") as f:
            obj = json.load(f)
        if isinstance(obj, dict):
            return obj
    except Exception as e:
        print(f"  [CAMPAIGN] 中文化层读取失败（按英文渲染）: {e}")
    return {}


# ---------------- 战役奖励类型表（自动提取，见 scripts/fetch_reward_types.py）----------------
# 背景（2026-10-13）：上游 episodes[].rewards 只有 {mixId, amount}，**没有明文**；类型明文在
# companion 前端 bundle 的奖励分类函数里。以前每出一场新战役都要人工去 hdcpn 看一眼、再手写进
# campaign_zh.json 的 reward_types（私密仓 campaign_translator.py 也会提醒「需人工补」）。
# 现在由 scripts/fetch_reward_types.py 自动提取成 data/reward_types.json，人工层仍可覆盖。
_AUTO_REWARD_TYPES = None


def _reward_types_path():
    return os.path.join(SITE_ROOT, "HD2-Galatic_war-Map", "data", "reward_types.json")


def _auto_reward_types():
    """自动类型表；读不到就返回空表（走中性兜底，绝不抛错）。"""
    global _AUTO_REWARD_TYPES
    if _AUTO_REWARD_TYPES is None:
        _AUTO_REWARD_TYPES = {}
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import fetch_reward_types
            _AUTO_REWARD_TYPES = fetch_reward_types.load_table(_reward_types_path())
        except Exception as e:              # noqa: BLE001
            print(f"  [REWARD] 自动类型表不可用（走中性兜底）: {e}")
    return _AUTO_REWARD_TYPES


def _ensure_reward_types(companion):
    """本场战役出现「表里没有的 mixId」时，才去抓一次上游分类表（每场新战役至多一次）。

    平常 mixId 都在表里 → 零开销；抓取/解析失败一律吞掉，继续用旧表，不影响本次数据抓取。
    """
    global _AUTO_REWARD_TYPES
    try:
        needed = set()
        for ep in ((companion or {}).get("episodes") or []):
            rewards = list(ep.get("rewards") or [])
            for ph in (ep.get("phases") or []):
                rewards += list(ph.get("rewards") or [])
            for r in rewards:
                if isinstance(r, dict) and r.get("mixId") is not None:
                    needed.add(str(r.get("mixId")))
        missing = sorted(m for m in needed if m not in _auto_reward_types())
        if not missing:
            return
        print(f"  [REWARD] 未登记的奖励 mixId：{', '.join(missing)} → 刷新类型表")
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import fetch_reward_types
        try:
            payload = fetch_reward_types.refresh(out_path=_reward_types_path())
        except Exception as bundle_error:   # noqa: BLE001 - 官方目录可独立补全
            print(f"  [WARN] Companion 奖励表刷新失败，改用官方目录补全: {bundle_error}")
            payload = fetch_reward_types.refresh_from_progression(out_path=_reward_types_path())
        _AUTO_REWARD_TYPES = payload.get("types") or {}
        still = [m for m in missing if m not in _AUTO_REWARD_TYPES]
        print("  [REWARD] 刷新完成：%d 条；仍未登记：%s"
              % (len(_AUTO_REWARD_TYPES), "、".join(still) if still else "无"))
    except Exception as e:                  # noqa: BLE001
        print(f"  [REWARD] 类型表刷新失败（不影响本次抓取，继续用旧表）: {e}")


def _zh_by_id_or_title(zh_map, id_value, title):
    """按 `<id32>` 取中文覆盖；**id32 缺失时按 `title:<大写英文标题>` 兜底**。

    2026-09-23 新增。背景：上游（companion live API）在新战役刚上线的那段时间里，
    `episodes[].id32` / `phases[].id32` 可能**还没填**（2026-09-22 实测线上 `active_campaign.id`
    为空，见交接文档 §18.5）——而中文化层是按 id32 索引的，于是**中文明明写了却匹配不上**，
    页面继续显示英文，且**没有任何报错**（静默失败）。

    因此约定：中文化层除 `<id32>` 外，还可以用 `"title:<英文标题大写>"` 作为键；
    取用时先按 id32、再按标题兜底。调用方把 `id_missing` 一起写进 data.json，便于发现上游异常。
    """
    if id_value:
        hit = zh_map.get(str(id_value))
        if isinstance(hit, dict) and hit:
            return hit
    if title:
        hit = zh_map.get("title:" + str(title).strip().upper())
        if isinstance(hit, dict):
            return hit
    return {}


def _reward_of(entry, zh):
    """{mixId, amount} -> 带中英文名/图标类型的奖励对象。

    icon_img：中文化层给的**本地**图标路径（assets/campaign/reward_*.svg）。
    来源说明（2026-09 实测）：companion 的奖励图标不是位图，而是前端 bundle 内嵌的
    压缩图标库，运行时渲染成内联 <svg viewBox="0 0 1000 1000">；站点无图标位图可下载，
    故把该内联 SVG 的矢量路径原样落成本地文件（见 data/campaign_zh.json 的 _assets）。

    detail：可选的"具体是什么"补充名（如战略配备 → TD-110 “风暴漩涡”坦克），
    只由中文化层提供；没有就不渲染。

    ⚠ 类型判定纪律（§19.26-B「猜出来的字段要能一眼看出是猜的」）：**不要在这里按 mixId 猜类型**
    （上一轮把 8 个 mixId 一律当披风，7 条是错的）。取值优先级：
      ① 人工层 data/campaign_zh.json 的 reward_types —— 最高优先，可覆盖类型、可给 detail；
      ② 自动表 data/reward_types.json —— scripts/fetch_reward_types.py 从 companion 前端的奖励
         分类函数提取（2026-10-13 起自动化，替代「人工去 hdcpn 查一眼再手写」）；
      ③ 都没有 → 中性兜底 "REWARD"/"reward"（照常渲染，只是没有具体类型）。
    """
    if not isinstance(entry, dict):
        return None
    mix = str(entry.get("mixId") or "")
    auto = _auto_reward_types().get(mix) or {}
    manual = (zh.get("reward_types") or {}).get(mix) or {}
    meta = dict(auto)
    meta.update(manual)                     # 人工层优先（可只覆盖其中某几个字段）
    is_medal = mix == "897894480"
    return {
        "mix_id": entry.get("mixId"),
        "amount": entry.get("amount"),
        "name": meta.get("en") or ("WARBOND MEDAL" if is_medal else "REWARD"),
        "name_cn": meta.get("cn") or "",
        "icon": meta.get("icon") or ("medal" if is_medal else "reward"),
        "icon_img": meta.get("img") or "",
        "detail": meta.get("detail") or "",
    }


# ---------------- 战役横幅位图（companion /news/*.webp） ----------------
# 观察到的真实来源（2026-09，浏览器实测 https://helldiverscompanion.com/#overview）：
#   前端 chunk /_app/immutable/chunks/BHaiyHk-.js 内有
#     jn = e => `/news/${e}`;  L1 = (e,t) => ({path: jn(`${e}.webp`), wh:[700,340], id:t});
#     const nd = { frv4: L1("frv4", 2434584678), ... }   // 图标/媒体 id32 -> 文件名 表
#     Episode.get imgPath() { return Jz(this.imgId32, this.description) }
#     function Jz(e,t,...){ const n = rq(e); return n && n.path ? n.path : Vve(t,...) }
#   → episodes[i].bannerImageId32 就是这张表的 key，图片是
#     https://helldiverscompanion.com/news/<name>.webp（真实 WebP 位图，700x340，无需鉴权、
#     无防盗链，普通 <img> 即可加载）。上一轮猜的 banners/ media/ episodes/ get-media/{id}
#     都不存在，真正的目录是 /news/，且文件名不含 id。
EPISODE_BANNERS = {
    2778882223: "spores3",
    3308135205: "_01",
    3666514729: "spores6",
    38259617: "_04",
    1952482038: "illuminate10",
    2264673665: "bot_incincorps1",
    2530725422: "jet_brigade1",
    1349763257: "dss1",
    4024343520: "dss_airfield1",
    902643576: "dss_preserve1",
    470094048: "science1",
    1198839326: "dss_logistics1",
    3849380460: "dss_construction1",
    2400860295: "dss_construction2",
    3477535960: "dss_construction3",
    3057205290: "dss_forge1",
    2550271868: "dss_powerplant1",
    1224667321: "invasion1",
    3250458894: "victory4",
    2999528160: "black_hole2",
    314671852: "black_hole3",
    3024757915: "celebrate1",
    3196897494: "voteless2",
    588255265: "terminid7",
    730080255: "failure2",
    2014380623: "automaton5",
    3875001043: "failure1",
    437626041: "terminid8",
    4051409761: "galaxy4",
    698792826: "terminid6",
    3243691207: "_08",
    3321013810: "frv2",
    2434584678: "frv4",
    2065591116: "victory5",
    2191545679: "seaf2",
    2700419116: "city2",
    2661455078: "_13",
    392750462: "_15",
    2123263516: "_16",
    1022346996: "_17",
    1518478703: "illuminate8",
    449184453: "colony6",
    237605203: "automaton6",
    3723673498: "automaton7",
    2035168874: "illuminate11",
    2293052143: "auto_industry2",
    1995161973: "sacrifice7",
    12654750: "cyberstan_battle2",
    2034038928: "cyberstan_battle3",
    3788957615: "cyberstan_battle6",
    1116085162: "cyberstan_battle7",
    3331885362: "cyborgs10",
    2276764853: "terminid9",
    3449236101: "illuminate9",
    2641230219: "seaf7",
    2277640158: "colony1",
    3101181502: "eagle3",
    3671491677: "automaton11",
    4096660593: "hiveworld6",
    2570040395: "voteless3",
    631742485: "voteless1",
    3987638634: "spores7",
    1877161200: "tcsplus1",
    414672191: "tcsplus2",
    3196750041: "tcsplus3",
    234544790: "tcsplus4",
    3679443502: "ass_ball1",
    3830242320: "_burning1",
    3715374339: "tcsplus5",
    389427183: "tcsplus6",
    4011611607: "ill_rift6",
    2359781831: "ill_rift1",
    1446086358: "ill_rift2",
    2005640682: "victory6",
    1683375211: "tcsplus7",
    1005171692: "sporeburst5",
    # 2026-09-25 新增：「装甲雄鹰」战役横幅。id 来自 companion live API 的
    # episodes[].bannerImageId32 = 13912390，文件名取自同一张前端表
    # （chunk c218d6d7d3b8daac.js：`...,sporeburst5:E1("sporeburst5",1005171692),bastion3:E1("bastion3",13912390)}`）
    # → https://helldiverscompanion.com/news/bastion3.webp（752x348 WebP，实测 20668 字节）。
    13912390: "bastion3",
}

CAMPAIGN_BANNER_BASE = "https://helldiverscompanion.com/news"
CAMPAIGN_ASSET_SUBDIR = "assets/campaign"
CAMPAIGN_ASSET_DIR = os.path.abspath(os.path.join(
    SITE_ROOT, "HD2-Galatic_war-Map",
    "assets", "campaign"))
LOCAL_CAMPAIGN_MANIFEST = os.path.join(CAMPAIGN_ASSET_DIR, "local.json")

# 未收录的战役图按媒体 id32 随站发布。旧快照可能只有 ID，首页也读这份表。
# 「坚决之盾」三章原图来自 https://truthenforcers.com/campaigns/resolute-shield
# 对照 https://helldivers.wiki.gg/wiki/Campaigns#Resolute_Shield 核验顺序。
try:
    with open(LOCAL_CAMPAIGN_MANIFEST, encoding="utf-8") as f:
        _local_manifest = json.load(f)
    LOCAL_CAMPAIGN_BANNERS = {}
    LOCAL_CAMPAIGN_EXTS = {}
    for _key, _value in _local_manifest.items():
        if not str(_key).isdigit():
            continue
        _meta = {"name": _value, "ext": "webp"} if isinstance(_value, str) else _value
        _name = _meta.get("name") if isinstance(_meta, dict) else None
        _ext = str(_meta.get("ext") or "webp").lower() if isinstance(_meta, dict) else "webp"
        if re.fullmatch(r"[A-Za-z0-9_-]+", str(_name or "")) and _ext in ("webp", "png", "jpg", "jpeg"):
            LOCAL_CAMPAIGN_BANNERS[int(_key)] = _name
            LOCAL_CAMPAIGN_EXTS[int(_key)] = _ext
except (OSError, ValueError, TypeError, AttributeError) as e:
    print(f"  [WARN] 读取本地战役插画表失败: {e}")
    LOCAL_CAMPAIGN_BANNERS = {}
    LOCAL_CAMPAIGN_EXTS = {}

# ---------------- companion 前端媒体表（自动发现；脚本地址随每次发布变化） ----------------
# companion 的 SvelteKit 构建每次发布都会改 chunk 名，所以不能只靠硬编码的
# EPISODE_BANNERS：新战役「RESOLUTE SHIELD」的 banner id 497070483 就没进表，
# 只能回退渐变。这里在抓取时从站点自动定位媒体表（entry -> chunks，含
# `wh:[700,340]` 的那个 chunk，表项形如 spores3:Us(`spores3`,2778882223)），
# 解析 id32 -> /news/<name>.webp，并把结果缓存进仓库：命中缓存时零网络；
# 只有出现「表里没有的媒体 id」且缓存超过 TTL 才重新发现。
COMPANION_HOME = "https://helldiverscompanion.com/"
MEDIA_TABLE_CACHE = os.path.abspath(os.path.join(
    SITE_ROOT, "HD2-Galatic_war-Map", "data", "companion_media_table.json"))
MEDIA_TABLE_TTL = 3600

_MEDIA_TABLE = None
_MEDIA_TABLE_CHECKED = 0
_MEDIA_TABLE_LOADED = False
_MEDIA_TABLE_REFRESH_TRIED = False
_MEDIA_WARNED = set()

_JS_REF_RE = re.compile(
    r"""["'`]((?:https?://[^"'`\s]+/)?(?:\.{0,2}/)?(?:_app/immutable/)?(?:entry|chunks|nodes)/[A-Za-z0-9._-]+\.js)["'`]""")
_MEDIA_ENTRY_RE = re.compile(
    r"""([A-Za-z0-9_$]+):\s*([A-Za-z0-9_$]+)\(\s*[`"']([^`"']+)[`"']\s*,\s*(\d{4,})\s*\)""")


def _fetch_text(url, timeout=25):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
        "Accept": "text/html,application/javascript,*/*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


CAMPAIGN_WIKI_API = "https://helldivers.wiki.gg/api.php"
CAMPAIGN_WIKI_PAGE = "Campaigns"


def _wiki_api(params, timeout=30):
    """Read-only MediaWiki API (public; no login or inventory token)."""
    query = urllib.parse.urlencode({**params, "format": "json", "formatversion": "2"})
    req = urllib.request.Request(CAMPAIGN_WIKI_API + "?" + query, headers={
        "User-Agent": "HD2-TruthMinistry/1.0 (campaign media fallback)",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        doc = json.load(resp)
    if not isinstance(doc, dict) or doc.get("error"):
        raise ValueError("MediaWiki API error: %s" % ((doc or {}).get("error") if isinstance(doc, dict) else doc))
    return doc


def _wiki_key(text):
    return re.sub(r"[^a-z0-9]+", " ", _plain(text).lower()).strip()


def _wiki_file(raw):
    value = re.sub(r"<!--[\s\S]*?-->", "", str(raw or "")).split("\n", 1)[0].strip()
    link = re.match(r"^\[\[([^\]|]+)", value)
    if link:
        value = link.group(1).strip()
    value = re.sub(r"^(?:\[\[)?(?:File|Image):", "", value, flags=re.I).replace("_", " ").strip()
    return value if re.search(r"\.(?:png|jpe?g|webp)$", value, re.I) else None


def parse_wiki_campaign_images(wikitext, campaign_title, phase_titles):
    """Extract file names from a Campaigns-page section (pure parser, unit-testable)."""
    heading = re.compile(r"^(={2,6})\s*([^=\n][^\n]*?)\s*\1\s*$", re.M)
    marks = list(heading.finditer(wikitext))
    section = ""
    for index, mark in enumerate(marks):
        if _wiki_key(mark.group(2)) != _wiki_key(campaign_title):
            continue
        level = len(mark.group(1))
        end = len(wikitext)
        for following in marks[index + 1:]:
            if len(following.group(1)) <= level:
                end = following.start()
                break
        section = wikitext[mark.end():end]
        break
    if not section:
        return {}
    banner_field = re.search(r"^\s*\|\s*banner_image\s*=\s*(.+?)\s*$", section, re.M | re.I)
    result = {"banner": _wiki_file(banner_field.group(1) if banner_field else "")}
    names = list(re.finditer(r"^\s*\|\s*name\s*=\s*(.+?)\s*$", section, re.M | re.I))
    phases = {}
    for position, match in enumerate(names):
        end = names[position + 1].start() if position + 1 < len(names) else len(section)
        block = section[match.end():end]
        image = re.search(r"^\s*\|\s*image\s*=\s*(.+?)\s*$", block, re.M | re.I)
        filename = _wiki_file(image.group(1) if image else "")
        if not filename:
            continue
        phase_key = _wiki_key(match.group(1))
        for wanted in phase_titles or []:
            if phase_key == _wiki_key(wanted):
                phases[wanted] = filename
    result["phases"] = phases
    return result


def resolve_wiki_campaign_images(episode, missing_ids=None, timeout=30):
    """Resolve missing Episode media IDs through the public wiki.gg MediaWiki API.

    Official Episode/companion responses only expose opaque id32 values. When a
    new campaign reaches the game API before Companion ships its frontend map,
    Campaigns-page wikitext + imageinfo provide the same header asset. Results
    retain their real URL/MIME and are cached as local files by the caller.
    """
    episode = episode if isinstance(episode, dict) else {}
    campaign_title = _plain(episode.get("title"))
    phases = [p for p in (episode.get("phases") or []) if isinstance(p, dict)]
    phase_titles = [_plain(p.get("introTitle")) for p in phases if _plain(p.get("introTitle"))]
    if not campaign_title:
        return {}
    page = _wiki_api({
        "action": "parse", "page": CAMPAIGN_WIKI_PAGE,
        "prop": "wikitext", "formatversion": "2",
    }, timeout=timeout)
    wikitext = ((page.get("parse") or {}).get("wikitext")) or ""
    files = parse_wiki_campaign_images(wikitext, campaign_title, phase_titles)
    wanted_pairs = []
    banner_id = episode.get("bannerImageId32")
    if banner_id and files.get("banner"):
        wanted_pairs.append((banner_id, files["banner"]))
    for phase in phases:
        filename = (files.get("phases") or {}).get(_plain(phase.get("introTitle")))
        media_id = phase.get("introMediaId32")
        if media_id and filename:
            wanted_pairs.append((media_id, filename))
    wanted = {int(media_id) for media_id, _name in wanted_pairs if str(media_id).isdigit()}
    if missing_ids is not None:
        wanted &= {int(x) for x in missing_ids if str(x).isdigit()}
    wanted_pairs = [(media_id, name) for media_id, name in wanted_pairs
                    if str(media_id).isdigit() and int(media_id) in wanted]
    if not wanted_pairs:
        return {}
    filenames = list(dict.fromkeys(name for _media_id, name in wanted_pairs))
    info = _wiki_api({
        "action": "query", "titles": "|".join("File:" + name for name in filenames),
        "prop": "imageinfo", "iiprop": "url|size|mime", "formatversion": "2",
    }, timeout=timeout)
    by_name = {}
    for row in ((info.get("query") or {}).get("pages") or []):
        details = (row.get("imageinfo") or [None])[0]
        if not isinstance(details, dict) or not details.get("url"):
            continue
        mime = str(details.get("mime") or "").lower()
        ext = {"image/webp": "webp", "image/png": "png",
               "image/jpeg": "jpg", "image/jpg": "jpg"}.get(mime)
        if not ext:
            ext = (re.search(r"\.(webp|png|jpe?g)(?:\?|$)", details["url"], re.I) or [None, None])[1]
        if not ext:
            continue
        key = re.sub(r"\s+", " ", re.sub(r"^File:", "", row.get("title", ""), flags=re.I)).replace("_", " ").strip().lower()
        by_name[key] = (details["url"], "jpg" if ext.lower() in ("jpg", "jpeg") else ext.lower())
    result = {}
    for media_id, filename in wanted_pairs:
        found = by_name.get(filename.replace("_", " ").lower())
        if not found:
            continue
        url, ext = found
        digest = hashlib.sha1(filename.lower().encode("utf-8")).hexdigest()[:6]
        stem = re.sub(r"[^a-z0-9]+", "_", filename.rsplit(".", 1)[0].lower()).strip("_")[:44]
        name = ("wiki_%s_%s" % (stem, digest)).strip("_")
        result[int(media_id)] = {
            "name": name, "path": None, "url": url, "media_id": int(media_id),
            "ext": ext, "local": False, "remember_local": True,
            "source": "helldivers.wiki.gg MediaWiki API",
        }
    return result


def _script_refs(base_url, text):
    """从 HTML/JS 文本里提取 companion 的 entry/chunks/nodes 脚本 URL。"""
    refs = []
    for match in _JS_REF_RE.finditer(text):
        url = urllib.parse.urljoin(base_url, match.group(1))
        if "/_app/immutable/" not in url or not url.endswith(".js"):
            continue
        if url not in refs:
            refs.append(url)
    return refs


def parse_companion_media_table(text):
    """解析 companion chunk 里的 (name, id32) 媒体表；不是媒体表返回 {}。

    表项形如 `spores3:Us(`spores3`,2778882223)`，name 可能是反引号/引号字符串。
    只有出现 wh:[700,340] 的 chunk 才含这张表，避免误匹配其它 (name, number) 调用。
    """
    if "wh:[700,340]" not in text and "wh:[700, 340]" not in text:
        return {}
    ids = {}
    for match in _MEDIA_ENTRY_RE.finditer(text):
        try:
            media_id = int(match.group(4))
        except ValueError:
            continue
        if media_id > 0:
            ids.setdefault(media_id, match.group(3))
    return ids


def discover_companion_media_table(timeout=25, max_scripts=24, max_bytes=24 * 1024 * 1024):
    """从 companion 站点自动发现媒体表，返回 (ids, source_url)。

    SvelteKit 结构：首页内联 import entry/start.js 与 entry/app.js；app.js 的
    __vite__mapDeps 列出 ../chunks/*.js，含媒体表的 chunk 必然带 `wh:[700,340]`。
    抓不到返回 ({}, "")，不影响主流程（前端回退阵营渐变）。
    """
    home = _fetch_text(COMPANION_HOME, timeout)
    queue = _script_refs(COMPANION_HOME, home)
    seen = set()
    ids = {}
    source = ""
    scanned = 0
    total = 0
    while queue and scanned < max_scripts and total < max_bytes:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            text = _fetch_text(url, timeout)
        except Exception as e:
            print(f"  [WARN] 媒体表脚本抓取失败 {url.rsplit('/', 1)[-1]}: "
                  f"{type(e).__name__}: {e}")
            continue
        scanned += 1
        total += len(text)
        found = parse_companion_media_table(text)
        if found:
            ids.update(found)
            source = url
            print(f"  [MEDIA] 在 {url.rsplit('/', 1)[-1]} 发现 {len(found)} 条战役媒体映射")
            break
        for ref in _script_refs(url, text):
            if ref not in seen:
                queue.append(ref)
    return ids, source


def _load_media_table():
    global _MEDIA_TABLE, _MEDIA_TABLE_CHECKED, _MEDIA_TABLE_LOADED
    if _MEDIA_TABLE_LOADED:
        return
    _MEDIA_TABLE_LOADED = True
    try:
        with open(MEDIA_TABLE_CACHE, encoding="utf-8") as f:
            cached = json.load(f)
        raw_ids = cached.get("ids") if isinstance(cached, dict) else None
        _MEDIA_TABLE = {int(k): str(v) for k, v in (raw_ids or {}).items()
                        if str(k).isdigit() and v}
        _MEDIA_TABLE_CHECKED = int(cached.get("checked_at") or 0)
    except Exception:
        _MEDIA_TABLE = {}
        _MEDIA_TABLE_CHECKED = 0


def _media_name(media_id):
    """动态媒体表查询（只读内存/缓存，不联网）。"""
    _load_media_table()
    try:
        return (_MEDIA_TABLE or {}).get(int(media_id))
    except (TypeError, ValueError):
        return None


def _ensure_media_table_for(media_ids):
    """遇到表里没有的媒体 id 时触发一次自动发现（每进程最多一次，TTL 内不重复抓）。"""
    global _MEDIA_TABLE, _MEDIA_TABLE_CHECKED, _MEDIA_TABLE_REFRESH_TRIED
    _load_media_table()
    wanted = []
    for media_id in media_ids or []:
        try:
            key = int(media_id)
        except (TypeError, ValueError):
            continue
        if key > 0 and key not in wanted:
            wanted.append(key)
    missing = [key for key in wanted
               if key not in EPISODE_BANNERS and key not in LOCAL_CAMPAIGN_BANNERS
               and key not in (_MEDIA_TABLE or {})]
    if not missing:
        return
    if _MEDIA_TABLE_REFRESH_TRIED:
        return
    now = int(time.time())
    if _MEDIA_TABLE_CHECKED and now - _MEDIA_TABLE_CHECKED < MEDIA_TABLE_TTL:
        print(f"  [MEDIA] 媒体 id {missing} 未收录；缓存 {now - _MEDIA_TABLE_CHECKED}s 前刚刷新，稍后再试")
        return
    _MEDIA_TABLE_REFRESH_TRIED = True
    print(f"  [MEDIA] 媒体 id {missing} 未收录，尝试从 companion 前端自动发现媒体表…")
    found, source = {}, ""
    try:
        found, source = discover_companion_media_table()
    except Exception as e:
        print(f"  [WARN] 媒体表自动发现失败: {type(e).__name__}: {e}")
    merged = dict(_MEDIA_TABLE or {})
    added = 0
    for key, name in found.items():
        if key not in merged:
            merged[key] = name
            added += 1
    _MEDIA_TABLE = merged
    _MEDIA_TABLE_CHECKED = now
    try:
        write_json_atomic(MEDIA_TABLE_CACHE, {
            "checked_at": now,
            "source": source,
            "count": len(merged),
            "ids": {str(k): v for k, v in sorted(merged.items())},
        })
    except Exception as e:
        print(f"  [WARN] 媒体表缓存写入失败: {type(e).__name__}: {e}")
    print(f"  [MEDIA] 媒体表刷新完成：新增 {added} 条，共 {len(merged)} 条")


# 位图魔数（校验下载结果真的是图片，防 Cloudflare 拦截页/HTML 错误页落盘）
_IMG_MAGIC = ((b"\x89PNG\r\n\x1a\n", "png"), (b"RIFF", "webp"),
              (b"\xff\xd8\xff", "jpeg"), (b"GIF8", "gif"), (b"<svg", "svg"), (b"<?xml", "svg"))


def _image_kind(blob):
    for magic, kind in _IMG_MAGIC:
        if blob.startswith(magic):
            return kind
    return ""


def _remember_local_campaign_banner(media_id, name, ext):
    """Persist an auto-discovered wiki image so subsequent fetches stay offline."""
    try:
        with open(LOCAL_CAMPAIGN_MANIFEST, encoding="utf-8") as handle:
            manifest = json.load(handle)
        if not isinstance(manifest, dict):
            manifest = {}
    except Exception:
        manifest = {}
    manifest[str(int(media_id))] = {"name": name, "ext": ext}
    write_json_atomic(LOCAL_CAMPAIGN_MANIFEST, manifest)
    LOCAL_CAMPAIGN_BANNERS[int(media_id)] = name
    LOCAL_CAMPAIGN_EXTS[int(media_id)] = ext


def campaign_banner_of(media_id, warn=True):
    """media id32 -> {"name","path","url"}；未收录返回 None（前端回退阵营渐变）。

    查找：EPISODE_BANNERS（硬编码已知）→ LOCAL_CAMPAIGN_BANNERS（随仓库提交或
    wiki API 自动缓存）→ 动态 companion 媒体表 → 调用方的 wiki API 兜底。
    """
    try:
        key = int(media_id)
    except (TypeError, ValueError):
        return None
    name = EPISODE_BANNERS.get(key)
    if name:
        return {"name": name, "path": f"/news/{name}.webp",
                "url": f"{CAMPAIGN_BANNER_BASE}/{name}.webp"}
    name = LOCAL_CAMPAIGN_BANNERS.get(key)
    if name:
        return {"name": name, "path": None, "url": None, "local": True,
                "ext": LOCAL_CAMPAIGN_EXTS.get(key, "webp"), "media_id": key}
    name = _media_name(key)
    if name:
        return {"name": name, "path": f"/news/{name}.webp",
                "url": f"{CAMPAIGN_BANNER_BASE}/{name}.webp",
                "ext": "webp", "media_id": key}
    if warn and key and key not in _MEDIA_WARNED:
        _MEDIA_WARNED.add(key)
        print(f"  [WARN] 战役媒体 id {key} 未收录（companion 动态表/静态表/本地表都没有），前端回退阵营渐变")
    return None


def download_campaign_banner(banner, retries=3, delay=2.0, timeout=25):
    """把横幅位图本地化到 assets/campaign/banner_<name>.<ext>，返回可写进 data.json 的
    相对路径；失败返回 None（前端自动回退上游 URL，再回退阵营渐变，绝不留破图）。

    为什么本地化：companion 走 Cloudflare 会限流，站内既有的星球图标/环境图/英雄图也
    一律本地化。串行 + 间隔 + 重试 + 魔数校验，避免半个 HTML 拦截页被当成图片。
    """
    if not banner:
        return None
    name = banner["name"]
    ext = str(banner.get("ext") or "webp").lower()
    fname = f"banner_{name}.{ext}"
    rel = f"{CAMPAIGN_ASSET_SUBDIR}/{fname}"
    dest = os.path.join(CAMPAIGN_ASSET_DIR, fname)
    try:
        if os.path.exists(dest):
            with open(dest, "rb") as f:
                if _image_kind(f.read(16)):
                    if banner.get("remember_local") and banner.get("media_id"):
                        _remember_local_campaign_banner(banner["media_id"], name, ext)
                    return rel
    except Exception:
        pass
    if not banner.get("url"):
        # 本地内置图（LOCAL_CAMPAIGN_BANNERS）：没有上游可下，文件缺失就只能回退渐变。
        print(f"  [WARN] 本地战役插画缺失或不是图片: {rel}"
              f"（应随仓库提交到 {CAMPAIGN_ASSET_SUBDIR}/）")
        return None
    req = urllib.request.Request(banner["url"], headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
        "Referer": "https://helldiverscompanion.com/",
    })
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                blob = resp.read()
            kind = _image_kind(blob)
            if not kind or len(blob) < 1024:
                raise ValueError(f"非图片响应（{len(blob)} 字节, magic={blob[:8]!r}）")
            os.makedirs(CAMPAIGN_ASSET_DIR, exist_ok=True)
            with open(dest, "wb") as f:
                f.write(blob)
            if banner.get("remember_local") and banner.get("media_id"):
                _remember_local_campaign_banner(banner["media_id"], name, ext)
            print(f"  [OK] 战役横幅本地化 {rel}（{kind}, {len(blob)} 字节）")
            return rel
        except Exception as e:
            print(f"  [WARN] 战役横幅下载 {attempt}/{retries} 失败: {type(e).__name__}: {e}")
            if attempt < retries:
                time.sleep(delay * attempt)     # 串行 + 递增间隔，别把上游打限流
    print(f"  [FAIL] 战役横幅本地化失败（前端将回退上游 {banner['url']} → 阵营渐变）")
    return None


def build_active_campaign(companion, zh=None, official_episodes=None):
    """组装「进行中的战役」。官方 Episode API 优先，companion live 作为回退。

    - 战役：优先 status==0（进行中）；没有则退回 startWarTime 最新的一场
    - 当前阶段：episodesStatus.latestPhaseId32 命中优先，否则最后一个 status==0 的阶段
    - 阶段状态：0=进行中（黄）/ 2=成功（绿）/ 3=失败（红），与 companion 站点一致
    - 图片：先用 bannerImageId32/阶段 introMediaId32 触发 companion 前端媒体表自动发现
    """
    official_eps = [e for e in (official_episodes or [])
                    if isinstance(e, dict) and e.get("title")]
    companion = companion if isinstance(companion, dict) else {}
    raw_eps = official_eps or [e for e in (companion.get("episodes") or [])
                               if isinstance(e, dict) and e.get("title")]
    if not raw_eps:
        return None

    zh = zh if isinstance(zh, dict) else {}
    zh_eps = zh.get("episodes") or {}
    zh_status = zh.get("status") or {}
    zh_fac = zh.get("factions") or {}

    running = [e for e in raw_eps if e.get("status") == 0]
    pool = running or raw_eps
    ep = sorted(pool, key=lambda e: e.get("startWarTime") or 0)[-1]

    media_ids = [ep.get("bannerImageId32")]
    media_ids += [p.get("introMediaId32") for p in (ep.get("phases") or [])
                  if isinstance(p, dict)]
    try:
        _ensure_media_table_for(media_ids)
    except Exception as e:
        print(f"  [WARN] 战役媒体表自动发现失败: {type(e).__name__}: {e}")

    # Companion's frontend usually knows a new media id shortly after release, but
    # game APIs can ship first. Fill only still-missing ids from wiki.gg's public
    # MediaWiki API; the downloaded image is then cached in local.json + assets/.
    missing_media = [int(key) for key in media_ids
                     if str(key).isdigit() and not campaign_banner_of(key, warn=False)]
    wiki_art = {}
    if missing_media:
        try:
            wiki_art = resolve_wiki_campaign_images(ep, missing_media)
            if wiki_art:
                print("  [MEDIA] wiki.gg MediaWiki API 补齐 %d 个新战役媒体 id：%s"
                      % (len(wiki_art), ", ".join(str(k) for k in sorted(wiki_art))))
        except Exception as e:
            print(f"  [WARN] wiki.gg 战役媒体 API 兜底失败: {type(e).__name__}: {e}")
    wiki_used = [False]

    def campaign_art(media_id):
        banner = campaign_banner_of(media_id, warn=False)
        if banner:
            return banner
        try:
            fallback = dict(wiki_art.get(int(media_id)) or {})
        except (TypeError, ValueError):
            fallback = {}
        if fallback:
            wiki_used[0] = True
            return fallback
        if media_id and media_id not in _MEDIA_WARNED:
            _MEDIA_WARNED.add(media_id)
            print(f"  [WARN] 战役媒体 id {media_id} 未收录（companion、本地表与 wiki API 都没有），前端回退阵营渐变")
        return None

    latest_phase = None
    for s in (companion.get("episodesStatus") or []):
        if isinstance(s, dict) and s.get("episodeId32") == ep.get("id32"):
            latest_phase = s.get("latestPhaseId32")
            break

    zh_ep = _zh_by_id_or_title(zh_eps, ep.get("id32"), _plain(ep.get("title")))
    zh_phases = zh_ep.get("phases") or {}

    phases = []
    for p in (ep.get("phases") or []):
        if not isinstance(p, dict) or not p.get("introTitle"):
            continue
        st = p.get("status")
        sm = zh_status.get(str(st)) or {}
        fb_key, fb_cn = _PHASE_STATUS_FALLBACK.get(st, ("unknown", "未知"))
        key = sm.get("key") or fb_key
        zph = _zh_by_id_or_title(zh_phases, p.get("id32"), _plain(p.get("introTitle")))
        p_img = campaign_art(p.get("introMediaId32"))
        p_img_local = download_campaign_banner(p_img)
        phases.append({
            "id": p.get("id32"),
            "title": _plain(p.get("introTitle")),
            "title_cn": zph.get("title") or "",
            "briefing": _plain(p.get("introMessage")),
            "briefing_cn": zph.get("briefing") or "",
            "outcome": _plain(p.get("outroTitle")),
            "status": st,
            "status_key": key,
            "status_cn": sm.get("cn") or fb_cn,
            "reward": _reward_of((p.get("rewards") or [None])[0], zh),
            # 阶段插画（introMediaId32 与横幅同一张 id32->/news/*.webp 表）：
            # 每个阶段的位图都本地化，三章报告墙不依赖外链。
            "intro_image_id": p.get("introMediaId32"),
            "intro_image": (p_img or {}).get("url"),
            "intro_image_local": ("./" + p_img_local) if p_img_local else None,
        })
    if not phases:
        return None

    cur_idx = None
    if latest_phase is not None:
        for i, ph in enumerate(phases):
            if ph["id"] == latest_phase:
                cur_idx = i
                break
    if cur_idx is None:
        pending = [i for i, ph in enumerate(phases) if ph["status"] == 0]
        cur_idx = pending[-1] if pending else len(phases) - 1
    cur = phases[cur_idx]

    race = ep.get("race")
    fb_race_en, fb_race_cn = _RACE_FALLBACK.get(race, ("", ""))
    race_name = (zh_fac.get(str(race)) or {}).get("en") or fb_race_en
    race_cn = (zh_fac.get(str(race)) or {}).get("cn") or fb_race_cn

    # 横幅：bannerImageId32 -> companion 图标表 -> /news/<name>.webp，并本地化到 assets/campaign/
    banner = campaign_art(ep.get("bannerImageId32"))
    banner_local = download_campaign_banner(banner)

    return {
        "available": True,
        "id": ep.get("id32"),
        # 上游 id32 缺失时置真（中文化层此时只能按 title:<标题> 兜底命中，见 _zh_by_id_or_title）
        "id_missing": not bool(ep.get("id32")),
        "title": _plain(ep.get("title")),
        "title_cn": zh_ep.get("title") or "",
        "label": "ACTIVE CAMPAIGN",
        "label_cn": "进行中的战役",
        "description": _plain(ep.get("description") or ep.get("introMessage")),
        "description_cn": zh_ep.get("description") or "",
        "race": race,
        "race_name": race_name,
        "race_cn": race_cn,
        "status": ep.get("status"),
        # 战役场数：running=当前进行中(status==0)的场数（整体状态判定用）；
        # total=episodes 全量场数（companion 会保留历史战役，仅参考信息）。
        # 用户规则：running<=3 且该战役有进行中阶段 -> 整体「进行中」；否则比胜负阶段数。
        "episodes_running": len(running),
        "episodes_total": len(raw_eps),
        "phase_count": len(phases),
        "current_phase_index": cur_idx,
        "current_phase_id": cur.get("id"),
        "phases": phases,
        "briefing": cur.get("briefing") or "",
        "briefing_cn": cur.get("briefing_cn") or "",
        "reward": _reward_of((ep.get("rewards") or [None])[0], zh),
        # 横幅回退：当前阶段 introMediaId32 → 战役 bannerImageId32（二者共用
        # /news/*.webp 表）→ 阵营渐变。阶段插画与游戏内当前简报直接对应；
        # 新战役的 banner ID 还可能暂时不在 companion 前端映射里。
        "banner_image_id": ep.get("bannerImageId32"),
        "banner_image": (banner or {}).get("url"),
        "banner_image_path": (banner or {}).get("path"),
        # data.json 与 index.html 同在 HD2-Galatic_war-Map/ 下，故用 "./assets/..." 相对路径
        "banner_image_local": ("./" + banner_local) if banner_local else None,
        "source": (("官方 Episode API · companion 媒体表自动发现" if official_eps
                    else "helldiverscompanion.com live API · episodes")
                   + (" · wiki.gg 媒体 API 兜底" if wiki_used[0] else "")),
        "computed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


# ---------------- helldivers2.dev 源 ----------------
def fetch_player_records():
    """Fetch one statistics frame series for distribution, impact and trend."""
    try:
        obj = fetch_json(EXTENDED_API_URL, {"User-Agent": "Mozilla/5.0"}, 25)
        return [{"timestamp": row.get("timestampUtc"), "totalPlayers": row.get("totalPlayerCount") or 0,
                 "factions": {"Humans": row.get("playerCountHumans") or 0,
                              "Terminids": row.get("playerCountTerminids") or 0,
                              "Automatons": row.get("playerCountAutomatons") or 0,
                              "Illuminate": row.get("playerCountIlluminate") or 0},
                 "impactMultiplier": row.get("impactMultiplier") or 0}
                for row in obj.get("data", [])]
    except Exception as e:
        print(f"  [FAIL] 玩家统计（保留已有帧）: {type(e).__name__}: {e}")
        return []


def merge_player_history(previous, records, limit=288):
    """Backfill all fetched frames without rewinding newer local statistics."""
    merged = {}
    invalid = 0
    for row in [*previous.get("history", []), *records]:
        if not isinstance(row, dict):
            invalid += 1
            continue
        try:
            value = row.get("timestamp")
            if not isinstance(value, str):
                raise ValueError("timestamp must be a string")
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                raise ValueError("timestamp must include its timezone")
        except (TypeError, ValueError):
            invalid += 1
            continue
        merged[stamp] = {**row, "totalPlayers": row.get("totalPlayers") or 0,
                         "impactMultiplier": row.get("impactMultiplier") or 0}
    if invalid:
        print(f"  [HISTORY] 跳过 {invalid} 条时间戳缺失、格式无效或未标时区的统计帧")
    return {"history": [merged[stamp] for stamp in sorted(merged)[-limit:]], "maxRecords": limit}


def distribution_from_record(record):
    factions = record.get("factions") or {}
    return {"total": record.get("totalPlayers") or 0, "humans": factions.get("Humans") or 0,
            "terminids": factions.get("Terminids") or 0, "automatons": factions.get("Automatons") or 0,
            "illuminate": factions.get("Illuminate") or 0, "updatedAt": record["timestamp"]}


def biome_name_of(planet: dict) -> str:
    """取星球的 biome 名（hd2dev 返回 {"name":..., "description":...} 结构）。
    官方源只给 planetBiomeId32 数字 ID、无法直接用人读名，故 biome 一律以 hd2dev 为准。
    缺少时返回空串，前端自行回退。"""
    b = (planet or {}).get("biome")
    if isinstance(b, dict):
        return (b.get("name") or "").strip()
    if isinstance(b, str):          # 兼容将来可能改成纯字符串
        return b.strip()
    return ""


def report_environment_profiles(planets):
    """复用本轮已取到的星球资料，给静态战报保留生态与环境，不额外请求 API。"""
    profiles = {}
    for planet in planets:
        index = planet.get("index")
        if not isinstance(index, int):
            continue
        hazards = planet.get("hazards")
        names = [h.get("name") if isinstance(h, dict) else h for h in hazards] if isinstance(hazards, list) else None
        profiles[str(index)] = {"biome": biome_name_of(planet),
                                "hazards": [name for name in names if isinstance(name, str) and name] if names is not None else None}
    return profiles


def fetch_hd2dev():
    war = fetch_json(f"{HD2DEV}/war", HEADERS_HD2DEV, 25)
    planets = fetch_json(f"{HD2DEV}/planets", HEADERS_HD2DEV, 25)
    campaigns = fetch_json(f"{HD2DEV}/campaigns", HEADERS_HD2DEV, 25)
    assignments = fetch_json(f"{HD2DEV}/assignments", HEADERS_HD2DEV, 25)
    dispatches = fetch_json(f"{HD2DEV}/dispatches", HEADERS_HD2DEV, 25)
    # biome 提取成扁平字符串，随 planets 一起进入后续合并（见 main 的 planet 构造）
    for p in (planets or []):
        p["_biomeName"] = biome_name_of(p)
    # 只保留最新 30 条（网站展示 20）
    dispatches = sorted(dispatches, key=lambda x: x.get("id", 0), reverse=True)[:30]

    raw_assignments = assignments if isinstance(assignments, list) else []
    assignments_all = [
        item for item in (
            normalize_assignment(a, time.time(), (war or {}).get("time"))
            for a in raw_assignments if isinstance(a, dict)
        ) if item
    ]
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for item in assignments_all:
        if not item.get("deadline") and item.get("expiration"):
            item["deadline"] = norm_time(item["expiration"])
        item["serverTime"] = now_iso
    assignment = assignments_all[0] if assignments_all else None

    return {"war": war, "planets": planets, "campaigns": campaigns,
            "assignments": assignment, "assignments_all": assignments_all,
            "dispatches": dispatches, "dss": None}


def build_ownership_history(previous, current, history=None):
    """Record observed ownership transitions, retaining a rolling 48-hour window.

    A first observation is a baseline, not a capture. Times are observation
    bounds, not the exact moment a planet changed hands.
    """
    def owners(snapshot):
        return {str(p["index"]): p["currentOwner"] for p in snapshot.get("planets", [])
                if isinstance(p.get("index"), int)
                and p.get("currentOwner") in OWNER_MAP.values() and p["currentOwner"] != "Unknown"}

    stamp = current["fetchedAt"]
    now = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    cutoff = now - timedelta(hours=48)
    if history:
        baseline = history["lastSnapshot"]
        if now <= datetime.fromisoformat(baseline["fetchedAt"].replace("Z", "+00:00")):
            return history
        events = list(history["events"])
        start = history["startedAt"]
    else:
        baseline = {"fetchedAt": previous.get("fetchedAt", stamp), "owners": owners(previous)}
        events = []
        start = baseline["fetchedAt"]
    current_owners = owners(current)
    if datetime.fromisoformat(baseline["fetchedAt"].replace("Z", "+00:00")) < now:
        for index, owner in current_owners.items():
            old = baseline["owners"].get(index)
            if old is not None and old != owner:
                events.append({"planetIndex": int(index), "fromOwner": old, "toOwner": owner,
                               "previousSeenAt": baseline["fetchedAt"], "detectedAt": stamp})
    events = [event for event in events
              if datetime.fromisoformat(event["detectedAt"].replace("Z", "+00:00")) >= cutoff]
    return {"startedAt": start, "updatedAt": stamp, "events": events,
            "lastSnapshot": {"fetchedAt": stamp, "owners": current_owners}}


def build_defense_history(history, official, stamp):
    """Observe defense victories without treating missing/late API data as wins."""
    if official is None:
        return history
    now = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    war_time = (official.get("war") or {}).get("time")
    if not isinstance(war_time, (int, float)):
        return history
    previous = history.get("defenseSnapshot")
    if previous and (war_time <= previous["warTime"] or
                     now <= datetime.fromisoformat(previous["fetchedAt"].replace("Z", "+00:00"))):
        return history
    owners = {str(p["index"]): p.get("currentOwner") for p in official.get("planets") or []}
    events = {str(e["id"]): e for e in official.get("planet_events") or []
              if e.get("eventType") == 1 and e.get("id") is not None
              and isinstance(e.get("planetIndex"), int)}
    old_events = {str(e["id"]): e for e in (previous or {}).get("events", [])}
    victories = [e for e in history.get("defenseEvents", [])
                 if datetime.fromisoformat(e["detectedAt"].replace("Z", "+00:00")) >= now - timedelta(hours=48)]
    known = {(e["eventId"], e["startTime"]) for e in victories}
    for key, event in {**old_events, **events}.items():
        index = event["planetIndex"]
        if owners.get(str(index)) != "Humans":
            continue
        health = event.get("health")
        old_health = old_events.get(key, {}).get("health")
        already_cleared = isinstance(old_health, (int, float)) and old_health <= 0
        cleared = key in events and not already_cleared and isinstance(health, (int, float)) and health <= 0
        # A vanished event before its deadline, while the planet stays human,
        # records an observed successful defense (including a successful gambit).
        ended_early = (key not in events and not already_cleared and previous["owners"].get(str(index)) == "Humans"
                       and isinstance(event.get("expireTime"), (int, float))
                       and previous["warTime"] < war_time < event["expireTime"])
        identity = (event["id"], event.get("startTime"))
        if identity not in known and (cleared or ended_early):
            victories.append({"eventId": event["id"], "startTime": event.get("startTime"),
                              "planetIndex": index, "attacker": norm_owner(event.get("race")),
                              "previousSeenAt": (previous or {}).get("fetchedAt", stamp),
                              "detectedAt": stamp, "evidence": "health_zero" if cleared else "ended_early"})
            known.add(identity)
    return {**history, "defenseStartedAt": history.get("defenseStartedAt", stamp),
            "defenseUpdatedAt": stamp, "defenseEvents": victories,
            "defenseSnapshot": {"fetchedAt": stamp, "warTime": war_time,
                                "events": list(events.values()), "owners": owners}}


def load_ownership_baseline(path):
    """A damaged old snapshot must not prevent fetching its replacement."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as stream:
            snapshot = json.load(stream)
        if not isinstance(snapshot, dict):
            raise ValueError("snapshot root must be an object")
        return snapshot
    except (OSError, ValueError) as error:
        print(f"  [OWNERSHIP] 旧 data.json 读取失败（跳过归属基线）: {error}")
        return {}


# ---------------- 合并 ----------------
def main():
    out_path = os.path.abspath(os.path.join(SITE_ROOT, "HD2-Galatic_war-Map", "data.json"))
    # Keep the prior observations before replacing the live snapshot.
    previous = load_ownership_baseline(out_path)
    ownership_history = previous.get("ownership_history")
    seed_path = os.path.join(SITE_ROOT, "HD2-Galatic_war-Map", "data", "history", "ownership_seed.json")
    if ownership_history is None and os.path.exists(seed_path):
        with open(seed_path, encoding="utf-8") as stream:
            ownership_history = json.load(stream)

    print("=== 抓取官方源 ===")
    official = try_fetch("官方 API", fetch_official)
    print("=== 抓取 companion ===")
    companion = try_fetch("companion", fetch_companion)
    print("=== 抓取 helldivers2.dev ===")
    hd2dev = try_fetch("helldivers2.dev", fetch_hd2dev)
    # Companion's clientTime is its observation in Unix milliseconds. Missing clocks
    # in older responses retain the existing fetch-time fallback.
    companion_ms = (companion or {}).get("_clientTimeMs")
    companion_stamp = None
    if isinstance(companion_ms, (int, float)) and companion_ms > 0:
        companion_stamp = norm_time(companion_ms)
        now = time.time()
        observed = companion_ms / 1000
        try:
            prior = datetime.fromisoformat(previous["fetchedAt"].replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError, TypeError, AttributeError, OSError, OverflowError):
            prior = None
        replay = not official and prior is not None and observed < prior <= now + 300
        if not now - 3600 <= observed <= now + 300 or replay:
            print("  [WARN] companion 快照过期、未来或早于已发布的战况，跳过")
            companion = None
            if not official and not hd2dev and isinstance(previous.get("planets"), list):
                return
    print("=== 抓取玩家分布 ===")
    hist_path = os.path.join(os.path.dirname(out_path), "data", "history", "player_distribution.json")
    player_history = {"history": []}
    if os.path.exists(hist_path):
        try:
            with open(hist_path, encoding="utf-8") as stream:
                player_history = json.load(stream)
        except (OSError, ValueError) as error:
            print(f"  [HISTORY] 旧趋势读取失败，使用统计帧重建: {error}")
    records = fetch_player_records()
    # An older downloaded history file must not erase the last successful live frame.
    old_stats = previous.get("player_distribution")
    if old_stats and old_stats.get("updatedAt") and previous.get("impactMultiplier") is not None:
        records = [{"timestamp": old_stats["updatedAt"], "totalPlayers": old_stats["total"],
                    "factions": {"Humans": old_stats.get("humans", 0), "Terminids": old_stats.get("terminids", 0),
                                 "Automatons": old_stats.get("automatons", 0), "Illuminate": old_stats.get("illuminate", 0)},
                    "impactMultiplier": previous["impactMultiplier"]}, *records]
    player_history = merge_player_history(player_history, records)
    latest_stats = player_history["history"][-1] if player_history["history"] else None
    player_dist = distribution_from_record(latest_stats) if latest_stats else None

    base = official or companion or hd2dev
    if base is None:
        print("[FATAL] 所有数据源失败")
        sys.exit(1)

    # 玩家数/行动变量：companion 数据最全，始终覆盖；resistance 用 companion regen + hd2dev maxHealth 统一算
    if companion and companion.get("planets"):
        comp_by_idx = {p.get("index"): p for p in companion["planets"]}
        for p in base.get("planets") or []:
            cp = comp_by_idx.get(p.get("index"))
            if cp:
                if cp.get("players"):
                    p["players"] = cp["players"]
                if cp.get("activeEffects"):
                    p["activeEffects"] = cp["activeEffects"]
                if cp.get("position"):
                    p["position"] = cp["position"]
                # 下属区域（城市/超大型工厂）的运行时状态：只有 companion 有
                if cp.get("regions"):
                    p["regions"] = cp["regions"]
                p["_regen"] = cp.get("regenPerSecond") or 0

    # 用 hd2dev 的星球名/sector/maxHealth 统一覆盖（hd2dev sector 为社区维护、与对照表一致）
    # 星球名另有本地 planet_index.json 兜底：hd2dev 失败也不会退化成 PLANET_<index>
    hd2dev_map = {}
    if hd2dev and hd2dev.get("planets"):
        hd2dev_map = {p.get("index"): p for p in hd2dev["planets"]}
        for p in base.get("planets") or []:
            h = hd2dev_map.get(p.get("index"))
            if h:
                if not p.get("name") or p["name"].startswith("PLANET_"):
                    p["name"] = h.get("name", p["name"])
                # sector 始终用 hd2dev（官方 sector 数字 id 不可靠）
                p["sector"] = h.get("sector", p.get("sector", ""))
                # maxHealth：官方为相对值(1) 不可用，hd2dev 绝对值覆盖（缺失/<=1000 时）
                if not p.get("maxHealth") or p.get("maxHealth", 0) < 1000:
                    p["maxHealth"] = h.get("maxHealth", 0) or p.get("maxHealth", 0)

    # 名字兜底（无条件执行）：凡是仍是 PLANET_<index> 的，用本地对照表补齐
    fixed = 0
    for p in base.get("planets") or []:
        nm = p.get("name")
        if (not nm) or str(nm).startswith("PLANET_"):
            idx = p.get("index")
            if isinstance(idx, int):
                n = name_of_index(idx, None)
                if n:
                    p["name"] = n
                    fixed += 1
    if fixed:
        print(f"  [OK] 本地对照表补回 {fixed} 个星球名（hd2dev 未提供时兜底）")

    # biome（环境/生物群系）：官方源只有 planetBiomeId32 数字 ID，取不到人读名；
    # hd2dev 直接给 {"name": "Desert Cliffs", ...}，故一律以 hd2dev 为准。
    # 前端据此选环境图（assets/biomes/，映射见该目录 index.json）。
    biome_n = 0
    biome_fb = 0
    for p in base.get("planets") or []:
        h = hd2dev_map.get(p.get("index"))
        bn = biome_name_of(h) if h else ""
        if not bn:                                  # hd2dev 失败/缺字段 → 本地表按星球名兜底
            bn = BIOME_BY_NAME.get(str(p.get("name") or "").strip().upper(), "")
            if bn:
                biome_fb += 1
        if bn:
            p["biome"] = bn
            biome_n += 1
        else:
            p.setdefault("biome", "")
    if hd2dev_map:
        try:
            write_json_atomic(os.path.join(SITE_ROOT, "HD2-Galatic_war-Map", "data", "planet_environment.json"),
                              {"fetchedAt": now_cn(), "source": f"{HD2DEV}/planets",
                               "planets": report_environment_profiles(hd2dev_map.values())})
        except OSError as error:
            print(f"  [WARN] 战报环境缓存未更新，保留已有文件：{error}")
    if biome_n:
        extra = f"（其中 {biome_fb} 颗来自本地对照表兜底）" if biome_fb else ""
        print(f"  [OK] biome 字段补全 {biome_n} 颗星球{extra}")
    else:
        print("  [WARN] biome 未取到（hd2dev 失败，且本地对照表也没命中）—— 前端将回退无环境图")

    # campaigns 星球名/sector 用 hd2dev 补（独立循环），同样套用本地兜底
    for c in base.get("campaigns") or []:
        cp = c.get("planet") or {}
        h = hd2dev_map.get(cp.get("index"))
        if h:
            if not cp.get("name") or str(cp.get("name")).startswith("PLANET_"):
                cp["name"] = h.get("name", cp.get("name"))
            cp["sector"] = h.get("sector", cp.get("sector", ""))
        if (not cp.get("name")) or str(cp.get("name")).startswith("PLANET_"):
            idx = cp.get("index")
            if isinstance(idx, int):
                n = name_of_index(idx, None)
                if n:
                    cp["name"] = n

    # maxHealth：hd2dev 成功时更新缓存；失败/缺失时用缓存兜底（避免满血 bug）
    maxh_cache = _load_maxh_cache()
    maxh_updated = False
    for p in base.get("planets") or []:
        mh = p.get("maxHealth") or 0
        if mh >= 1000:
            maxh_cache[str(p.get("index"))] = mh
            maxh_updated = True
    if maxh_updated:
        _save_maxh_cache(maxh_cache)

    # 统一计算 resistance：regenPerSecond * 3600 / maxHealth * 100
    # 官方 maxHealth 无/相对值(1)；companion 无 maxHealth；hd2dev 失败时用缓存，最后才用 health 推断
    for p in base.get("planets") or []:
        regen = p.pop("_regen", None) or 0
        max_h = p.get("maxHealth") or 0
        if max_h < 1000:
            # 优先 hd2dev 已覆盖值 -> 缓存 -> health 推断（仅最后手段）
            cached = maxh_cache.get(str(p.get("index"))) or 0
            max_h = cached if cached >= 1000 else (p.get("health") or 0)
            p["maxHealth"] = max_h
        p["resistance"] = round(regen * 3600 / max_h * 100, 2) if max_h else 0

    # 玩家数：companion 各星球求和（官方 Stats 无 playerCount）
    total_players = 0
    if companion:
        total_players = sum((p.get("players") or 0) for p in (companion.get("planets") or []))
    elif hd2dev:
        total_players = (hd2dev.get("war") or {}).get("statistics", {}).get("playerCount", 0) or 0
    if base.get("war"):
        base["war"].setdefault("statistics", {})
        base["war"]["statistics"]["playerCount"] = total_players

    # 重要指令：companion（社区源）优先 -> 官方 -> hd2dev -> 快照兜底（用户指定社区源）
    community_order = (companion or {}).get("assignments")
    official_order = (official or {}).get("assignments") or {}
    community_tick = (companion or {}).get("_currentWarTime")
    official_tick = ((official or {}).get("war") or {}).get("time")
    new_start = official_order.get("startTime")
    # Arrowhead startTime and both warStatus.time values use the same war clock.
    # If the community observation predates this new order, it cannot describe it.
    if (community_order and official_order.get("id") is not None
            and str(community_order.get("id")) != str(official_order["id"])
            and all(isinstance(v, (int, float)) for v in (community_tick, new_start, official_tick))
            and 0 < community_tick < new_start <= official_tick):
        community_order = None
    if community_order:
        base["assignments"] = community_order
        base["assignments_all"] = companion.get("assignments_all") or [community_order]
    elif official and official.get("assignments"):
        base["assignments"] = official["assignments"]
        base["assignments_all"] = official.get("assignments_all") or [official["assignments"]]
    elif hd2dev and hd2dev.get("assignments"):
        base["assignments"] = hd2dev["assignments"]
        base["assignments_all"] = hd2dev.get("assignments_all") or [hd2dev["assignments"]]
    else:
        # 全部为空：用上次成功快照（MO 切换间隙保护）
        snap = _load_snapshot()
        if snap and snap.get("assignments"):
            base["assignments"] = snap["assignments"]
            base["assignments_all"] = snap.get("assignments_all") or [snap["assignments"]]
            print("  [FALLBACK] 重要指令使用上次成功快照")

    # 从 hd2dev 补 deadline 和 serverTime（必须在 assignments 覆盖逻辑之后，否则被覆盖清空）
    if hd2dev and hd2dev.get("assignments") and hd2dev["assignments"].get("deadline"):
        hd = hd2dev["assignments"]
        matches = [
            ass for ass in (base.get("assignments_all") or [])
            if isinstance(ass, dict) and str(ass.get("id")) == str(hd.get("id"))
        ]
        if base.get("assignments") and str(base["assignments"].get("id")) == str(hd.get("id")):
            matches.append(base["assignments"])
        for ass in matches:
            ass["deadline"] = hd["deadline"]
            ass["serverTime"] = hd.get("serverTime")
        if matches:
            print(f"  [OK] deadline: {hd['deadline']}")

    # activeEffects 快照兜底：只有“全局突然归零”才恢复，避免把上游/解析
    # 故障传播成数十个星球的批量移除；局部变化仍以本次返回为准。
    restored_effects = apply_active_effects_fallback(
        base.get("planets") or [],
        _load_snapshot(),
    )
    if restored_effects:
        print(f"  [FALLBACK] activeEffects 全局为空，从上次成功快照恢复 {restored_effects} 条")

    _save_snapshot(base)

    # 资讯：companion 优先（数据最新，含 hd2dev 未同步的新条目）
    # companion 的 published 是游戏内 warTime 秒，用 clientTimeMs + currentWarTime 基准换算真实时间
    if companion and companion.get("dispatches"):
        _client_ms = companion.get("_clientTimeMs") or (int(time.time()) * 1000)
        _war_now = companion.get("_currentWarTime") or 0
        for dp in companion["dispatches"]:
            _pub = dp.get("published")
            if isinstance(_pub, (int, float)) and _war_now:
                # warTime -> 真实毫秒 -> ISO
                _real = int(_client_ms) + (int(_pub) - int(_war_now)) * 1000
                dp["published"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(_real / 1000))
            else:
                dp["published"] = ""
        base["dispatches"] = companion["dispatches"]
    elif hd2dev and hd2dev.get("dispatches"):
        base["dispatches"] = hd2dev["dispatches"]

    # DSS：官方 detail（含资源身份和捐献数据）优先 -> companion -> 快照兜底
    # 若 companion 失败但快照已有 tacticalActions，则保留旧 tacticalActions，避免进度条丢失
    snap = _load_snapshot()
    prev_tac = (snap.get("dss") or {}).get("tacticalActions")
    if official and official.get("dss") and official["dss"].get("tacticalActions"):
        base["dss"] = official["dss"]
    elif companion and companion.get("dss") and companion["dss"].get("tacticalActions"):
        base["dss"] = companion["dss"]
    elif official and official.get("dss"):
        base["dss"] = official["dss"]
        if prev_tac and not base["dss"].get("tacticalActions"):
            base["dss"] = restore_dss_actions(base["dss"], snap["dss"])
            print("  [DSS] 保留上次 tacticalActions（companion 失败）")
    elif companion and companion.get("dss"):
        base["dss"] = companion["dss"]
        if prev_tac and not base["dss"].get("tacticalActions"):
            base["dss"] = restore_dss_actions(base["dss"], snap["dss"])
            print("  [DSS] 保留上次 tacticalActions（companion 无数据）")
    else:
        if snap and snap.get("dss"):
            base["dss"] = restore_dss_actions(snap["dss"], snap["dss"])
            print("  [FALLBACK] DSS 使用上次成功快照")
        else:
            base["dss"] = None

    # 防守方实时速率：两次抓取 defendersProgress 差值（进攻方速率已为固定值，不覆盖）
    prev_snap = _load_snapshot()
    prev_camps = {c.get("planet", {}).get("index"): c for c in (prev_snap.get("campaigns") or [])}
    now_ts = time.time()
    prev_ts = prev_snap.get("savedAtUnix") or 0
    for c in base.get("campaigns") or []:
        if c.get("type") == "defense" or c.get("eventType") == 1:
            pi = c.get("planet", {}).get("index")
            prev = prev_camps.get(pi) or {}
            def_ = c.get("defendersProgress")
            pdef = prev.get("defendersProgress")
            # 防守方速率：两次抓取差值（可为负，防守方掉血）
            if def_ is not None and pdef is not None and prev_ts and (now_ts - prev_ts) > 0 and abs(def_ - pdef) > 0.01:
                c["defendersRate"] = round((def_ - pdef) / ((now_ts - prev_ts) / 3600), 3)
            else:
                c["defendersRate"] = None

    # 侦察战（Recon）识别：campaign type=1 且星球无 PlanetEvent（event=null）→ 侦察战
    # 数据源：hd2dev statistics（missionsWon/missionsLost/missionTime/击杀/阵亡）
    recon_stats = {}
    hd2_stats_map = {}
    if hd2dev and hd2dev.get("planets"):
        hd2_stats_map = {p.get("index"): (p.get("statistics") or {}) for p in hd2dev["planets"]}
    for c in base.get("campaigns") or []:
        pi = c.get("planet", {}).get("index")
        # type=1 且该星球无 event（PlanetEvent 为 null）→ 侦察战
        if c.get("type") == 1 and c.get("eventType") is None and pi is not None:
            c["campaignType"] = "recon"
            stats = hd2_stats_map.get(pi) or {}
            won = stats.get("missionsWon")
            lost = stats.get("missionsLost")
            total = (won + lost) if (won is not None and lost is not None) else None
            dur_s = stats.get("missionTime") or 0
            dur_h = dur_s / 3600 if dur_s else None
            kills = (stats.get("terminidKills") or 0) + (stats.get("automatonKills") or 0) + (stats.get("illuminateKills") or 0)
            deaths = stats.get("deaths") or stats.get("helldiversDeaths") or 0
            recon_stats[str(pi)] = {
                "healthImpact": None,  # 侦察战不参与解放进度
                "successPerHour": round(won / dur_h, 2) if (won is not None and dur_h) else None,
                "failPerHour": round(lost / dur_h, 2) if (lost is not None and dur_h) else None,
                "enemiesPerHour": round(kills / dur_h, 2) if dur_h else None,
                "deathsPerHour": round(deaths / dur_h, 2) if dur_h else None,
                "successRate": round(won / total * 100, 4) if (total and won is not None) else None,
                "failRate": round(lost / total * 100, 4) if (total and lost is not None) else None,
            }

    result = {"fetchedAt": companion_stamp if base is companion and companion_stamp else now_cn(),
              "source": "official" if official else ("companion" if companion else "helldivers2.dev"),
              "player_distribution": player_dist,
              "recon_stats": recon_stats,
              "impactMultiplier": None,
              "war_stats": (companion or {}).get("war_stats") or {},
              "planet_events": (companion or {}).get("planet_events") or [],
              "planet_attacks": (companion or {}).get("planet_attacks") or [],
              **base}

    # One frame series supplies all three views, including missing intermediate frames.
    if latest_stats:
        write_json_atomic(hist_path, player_history)
        result["impactMultiplier"] = latest_stats["impactMultiplier"]
        print(f"  [HISTORY] 最新统计: {latest_stats['timestamp']} total={latest_stats['totalPlayers']} "
              f"impact={latest_stats['impactMultiplier']} · 本次合并 {len(records)} 帧")
    else:
        print("  [HISTORY] 无可用玩家统计帧")

    # 「进行中的战役」：官方 Episode API 优先（status==0 那场），companion episodes 回退；
    # 中文层来自 HD2-Galatic_war-Map/data/campaign_zh.json
    try:
        official_episodes = None
        try:
            official_episodes = fetch_official_episodes()
            print(f"  [CAMPAIGN] 官方 Episode API: {len(official_episodes)} 场")
        except Exception as e:
            print(f"  [WARN] 官方 Episode API 失败（回退 companion episodes）: "
                  f"{type(e).__name__}: {e}")
        _ensure_reward_types(companion or {"episodes": official_episodes or []})
        camp = build_active_campaign(companion, _load_campaign_zh(), official_episodes)
        if camp:
            cur = camp["phases"][camp["current_phase_index"]]
            result["active_campaign"] = camp
            print(f"  [CAMPAIGN] {camp['title']} · 阶段 {camp['current_phase_index'] + 1}/{camp['phase_count']}"
                  f"「{cur['title']}」({cur['status_cn']}) · 奖励 {camp['reward']['name'] if camp['reward'] else '—'}")
        else:
            print("  [CAMPAIGN] 本次拿不到战役数据（保留 data.json 旧值）")
    except Exception as e:
        print(f"  [CAMPAIGN] 组装失败（保留 data.json 旧值）: {e}")

    # 解耦：翻译字段（news/major_order）由 HD2Web-Trans 单一写入，此处保留旧值不被覆盖
    try:
        if os.path.exists(out_path):
            with open(out_path, encoding="utf-8") as f:
                old = json.load(f)
            for k in ("news", "strategic"):
                if k in old:
                    result[k] = old[k]
            assignment = result.get("assignments") or {}
            major = old.get("major_order") if isinstance(old.get("major_order"), dict) else {}
            # 翻译和战况独立轮转。旧格式无 ID 时只接受原文完全匹配的简报。
            order_id, translated_id = assignment.get("id"), major.get("id32")
            same_id = order_id is not None and translated_id is not None and str(order_id) == str(translated_id)
            same_brief = translated_id is None and assignment.get("briefing") and assignment["briefing"] == major.get("brief")
            if same_id or same_brief:
                result["major_order"] = major.copy()
                tasks = major.get("tasks")
                if (isinstance(tasks, dict) and tasks.get("id32") is not None and order_id is not None
                        and str(tasks["id32"]) != str(order_id)):
                    result["major_order"].pop("tasks")
            # 战役：本次没拿到就沿用旧值；拿到了以新值（上面已写入 result）为准
            if "active_campaign" not in result and "active_campaign" in old:
                result["active_campaign"] = old["active_campaign"]
                print("  [CAMPAIGN] 沿用上次成功抓取的战役数据")
    except Exception:
        pass

    history = build_ownership_history(previous, result, ownership_history)
    # Preserve the independent official defense baseline across ownership refreshes.
    history.update({k: v for k, v in (ownership_history or {}).items() if k.startswith("defense")})
    result["ownership_history"] = build_defense_history(history, official, result["fetchedAt"])
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    write_json_atomic(out_path, result)
    print("\n已写出: HD2-Galatic_war-Map/data.json")
    print(f"planets={len(result.get('planets') or [])} campaigns={len(result.get('campaigns') or [])} dispatches={len(result.get('dispatches') or [])}")


if __name__ == "__main__":
    main()
