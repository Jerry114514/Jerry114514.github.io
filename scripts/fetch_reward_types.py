#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""战役奖励 mixId → 类型明文/图标：**自动提取**，替代「人工去 hdcpn 查一眼再手写」。

背景（2026-10-13 用户提出）：
  companion 的 `episodes[].rewards` / `phases[].rewards` 只有 `{mixId, amount}`，**没有任何明文**。
  站内此前靠人工：出新战役 → 去 hdcpn 看这奖励算什么 → 手写进
  `HD2-Galatic_war-Map/data/campaign_zh.json` 的 `reward_types`；私密仓 campaign_translator.py
  还会打印「未登记的奖励 mixId（前端会没有中文名，需人工补 reward_types）」提醒。

  但这些分类本来就有一张**机器可读**的表：companion 前端 bundle 里的奖励解析函数
  （首次人工核对于 2026-09-25，见 campaign_zh.json 的 `_reward_types_doc`）。本脚本把它自动提取成
  `HD2-Galatic_war-Map/data/reward_types.json`，于是新战役不再需要人工补表。

提取口径（用**结构锚点**，不依赖压缩后的变量名 —— 换构建不会失效）：
  1. 定位奖励解析函数：`=e=>{const t=<idMap>[e];return t||(`，其后第一个分支是 `text:"Cape"`；
  2. 顺链读 `<var>.includes(e)?{id:e,text:"<类型>",icBuild:"<构建串>",icon:"<图标键>"}`
     —— 链的顺序就是 companion 的判定顺序（Cape / Body Armor / Helmet / Primary / Sidearm /
     Throwable / Stratagem / Pattern），最后是 `text:"Item"` 兜底；
  3. 每个 `<var>=[...]` 数字数组 = 该类型的 mixId 全集；
  4. 货币类（勋章/征用单/样本/超级点券）不在数组里，是对象字面量
     `{id:<n>,text:"Warbond Medal",icBuild:"…",icon:"currency.medal"}`，单独扫一遍；
  5. 都不命中 = companion 的 Item 兜底 → 本表不落条目，交给调用方走中性兜底。

  6. Companion 前端发布有滞后，新奖励 mixId 可能尚未进它的数组。此时读取 Arrowhead
     官方只读目录 `GET /api/Progression/items`：目录行只有 itemId/mixId/category，
     没有明文；先用已分类的旧条目学习“progressionCategory → 奖励类型”（只采用至少
     命中 3 条且零分歧的纯类别，如 category 10/11 = Stratagem、4 = Pattern），再把
     同一纯类别里的新 mixId 补进表。混合类别（护甲/披风/头盔、各种货币）不猜。

失败纪律：抓不到 / 解析不出 → 抛异常，**不写文件**（保持上一版表）；
  调用方（scripts/fetch_site_data.py）捕获后继续用旧表 + 中性兜底，绝不阻断 5 分钟的数据抓取。

用法：
  python scripts/fetch_reward_types.py                 # 抓上游 → 写 data/reward_types.json
  python scripts/fetch_reward_types.py --chunk x.js    # 用本地已存的 bundle 片段（离线/测试）
  python scripts/fetch_reward_types.py --check         # 只比对，不写：与提交版不一致时退出码 1
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import defaultdict

SITE_ROOT = os.path.abspath(
    os.environ.get("HD2_SITE_ROOT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
)
DEFAULT_OUT = os.path.join(SITE_ROOT, "HD2-Galatic_war-Map", "data", "reward_types.json")
SITE_BASE = "https://helldiverscompanion.com"
UA = "Mozilla/5.0 (compatible; jerry114514-site-bot/1.0)"
OFFICIAL_PROGRESSION_ITEMS = (
    "https://api.live.prod.thehelldiversgame.com/api/Progression/items"
)

# 类型明文 → 站内中文。沿用 terms.json / campaign_zh.json 既有译法，不新造词；
# 这套明文是 companion 的**闭集**（9 个分类 + 6 个货币），新增值会在这里暴露出来。
REWARD_CN = {
    "Cape": "披风",
    "Body Armor": "护甲",
    "Helmet": "头盔",
    "Primary": "主武器",
    "Sidearm": "副武器",
    "Throwable": "投掷物",
    "Stratagem": "战略配备",
    "Pattern": "涂装",
    "Item": "物品",
    "Warbond Medal": "战争债券勋章",
    "Requisition Slip": "征用单",
    "Common Sample": "普通样本",
    "Rare Sample": "稀有样本",
    "Super Sample": "超级样本",
    "Super Credit": "超级点券",
}

# companion 图标键 → 本地图标（assets/campaign/）。
# ⚠ 没有真实矢量的类型一律用中性占位图，不拿披风/勋章冒充（campaign_zh.json._assets 的纪律）。
ICON_FILE = {
    "currency.item_cape2": "reward_cape.svg",
    "currency.item_stratagem": "reward_stratagem.svg",
    "currency.medal": "reward_medal.svg",
}
DEFAULT_ICON_FILE = "reward_item.svg"
ICON_REL_DIR = "./assets/campaign"

# 站内 index.html 的 CAMP_REWARD_KINDS / validate_wiki_data.py 的 NON_PATH_ICON_ENUMS 只认这 4 个枚举
ICON_ENUM = {"Cape": "cape", "Stratagem": "stratagem", "Warbond Medal": "medal"}
DEFAULT_ICON_ENUM = "item"

# ---- 结构锚点（换构建不失效）------------------------------------------------
_ENTRY_RE = re.compile(r"immutable/(entry/[A-Za-z0-9_.\-]+\.js)")
# chunk 互相引用的写法不止一种：`from"./chunks/x.js"`、`import("./chunks/x.js")`、
# 清单数组里的裸字符串 `"./chunks/x.js"` —— 一律按「出现 chunks/<name>.js」匹配，
# 多抓几个 404 无害，漏了就找不到（2026-10-13 实测：只认 import" 时只能扫到 3 个）。
_CHUNK_IMPORT_RE = re.compile(r"(?:\./|\.\./|immutable/)chunks/([A-Za-z0-9_\-]+\.js)")
_Q = r"[\"'`]"
# 2026-12 实测 companion 换了压缩写法：
#   旧：yg=e=>{const t=nhe[e];return t||(Qde.includes(e)?{text:"Cape",...})
#   新：Hl=e=>Xne[e]||(Wne.includes(e)?{text:`Cape`,...})
# 函数头与字符串引号都反向依赖过各一次，所以两种形态同时兼容。
_FN_MARK = "=e=>"
_CAPE_MARK = "text:Cape"
_ITEM_MARK = "text:Item"
_FN_HEAD_RE = re.compile(
    r"=e=>\{?(?:(?:const [\w$]+=)?[\w$]+\[e\];return [\w$]+\|\||[\w$]+\[e\]\|\|)\("
)
_CAPE_RE = re.compile(r"text\s*:\s*%sCape%s" % (_Q, _Q))
_ITEM_RE = re.compile(r"text\s*:\s*%sItem%s" % (_Q, _Q))
_BRANCH_RE = re.compile(
    r"([\w$]+)\.includes\(e\)\?\{id:e,text\s*:\s*%s([^\"'`]+)%s,"
    r"icBuild\s*:\s*%s([^\"'`]*)%s,icon\s*:\s*%s([^\"'`]+)%s"
    % (_Q, _Q, _Q, _Q, _Q, _Q)
)
_CATALOG_RE = re.compile(
    r"\{id:(\d{5,}),text\s*:\s*%s([^\"'`]+)%s,icBuild\s*:\s*%s([^\"'`]*)%s,"
    r"icon\s*:\s*%s([^\"'`]+)%s" % (_Q, _Q, _Q, _Q, _Q, _Q)
)
_ENUM_CURRENCY_RE = re.compile(r"(\d{5,})\s*:\s*[\w$]+\.(\w+)")
# 新版把旧 catalog 对象压成 enum，再以 Xne={id:Vl.EnumName} 查表。icBuild 是图标
# 构建串；只有这六种货币是闭集，未知 enum 留给调用方走 Item 中性兜底。
_CURRENCY_ENUMS = {
    "WarbondMedal": ("Warbond Medal", "currency.medal",
                     "currency.medal|#ccc566|&040303a3|0.8|0,2"),
    "RequisitionSlip": ("Requisition Slip", "currency.reqslip",
                        "currency.reqslip|#ffff60|0.72|0,2.4"),
    "CommonSample": ("Common Sample", "currency.sample_common",
                     "currency.sample_common|#51ff98|0.75"),
    "RareSample": ("Rare Sample", "currency.sample_rare",
                   "currency.sample_rare|#ff8c34|0.75"),
    "SuperSample": ("Super Sample", "currency.sample_super",
                    "currency.sample_super|#ff67ce|0.75|0,2"),
    "SuperCredit": ("Super Credit", "currency.supercredit",
                    "currency.supercredit|#7df6ff|0.72|0,3"),
}


def _get(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def fetch_progression_items(url: str = OFFICIAL_PROGRESSION_ITEMS,
                            timeout: int = 45, tries: int = 3) -> list[dict]:
    """Read Arrowhead's public progression catalogue (no account/inventory access)."""
    last = None
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "application/json",
                "Accept-Language": "en-US",
                "X-Super-Client": "HD2-TruthMinistry/1.0",
                "X-Super-Contact": "https://github.com/Jerry114514",
            })
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.load(resp)
            if not isinstance(payload, list) or not payload:
                raise ValueError("官方 progression items 必须是非空数组")
            return payload
        except Exception as error:              # noqa: BLE001 - 重试后由调用方保守处理
            last = error
            if attempt < tries:
                time.sleep(attempt)
    raise last


def augment_from_progression(types: dict[str, dict], items: list[dict],
                             log=print) -> dict:
    """Fill only high-confidence, previously unseen mix IDs from official categories.

    Companion's own classification stays authoritative for every ID it knows. The
    official catalogue is used solely to extend coverage when Companion lags a
    game update. A category is learnable only when >=3 known reward IDs map to it
    unanimously; this deliberately refuses ambiguous categories such as 1/3/15/18.
    """
    votes: dict[int, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for row in items:
        if not isinstance(row, dict):
            continue
        item_id = row.get("itemId")
        category = row.get("progressionCategory")
        if not isinstance(item_id, int) or not isinstance(category, int):
            continue
        known = types.get(str(item_id))
        if not isinstance(known, dict) or not known.get("en"):
            continue
        votes[category][known["en"]].append(known)

    learned = {}
    for category, by_type in votes.items():
        support = sum(len(rows) for rows in by_type.values())
        if support >= 3 and len(by_type) == 1:
            name, rows = next(iter(by_type.items()))
            learned[category] = (name, rows[0], support)

    added = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        item_id = row.get("itemId")
        category = row.get("progressionCategory")
        if not isinstance(item_id, int) or str(item_id) in types or str(item_id) in added:
            continue
        rule = learned.get(category)
        if not rule:
            continue
        name, sample, _support = rule
        added[str(item_id)] = {
            "en": sample.get("en") or name,
            "cn": sample.get("cn") or REWARD_CN.get(name, ""),
            "icon": sample.get("icon") or ICON_ENUM.get(name, DEFAULT_ICON_ENUM),
            "img": sample.get("img") or "%s/%s" % (
                ICON_REL_DIR, ICON_FILE.get("", DEFAULT_ICON_FILE)),
            "source": "arrowhead_progression_category",
            "progressionCategory": category,
        }
    types.update(added)
    if learned:
        log("  官方 Progression/items：高置信类别 %s；补入 %d 个新奖励 ID"
            % (", ".join("%d→%s" % (key, rule[0]) for key, rule in sorted(learned.items())),
               len(added)))
    return {
        "url": OFFICIAL_PROGRESSION_ITEMS,
        "learned_categories": {str(k): {"type": v[0], "support": v[2]}
                               for k, v in sorted(learned.items())},
        "added": len(added),
    }


def looks_like_reward_module(text: str) -> bool:
    head = _FN_HEAD_RE.search(text)
    return bool(head) and bool(_CAPE_RE.search(text, head.end()))


def discover_chunk_text(base: str = SITE_BASE, max_files: int = 60,
                        max_bytes: int = 80 * 1024 * 1024, log=print) -> tuple[str, str]:
    """顺着 SvelteKit 的入口 chunk 找含奖励分类表的那个 chunk（chunk 名带内容哈希，不能写死）。

    返回 (chunk 文件名, 文本)。找不到就抛异常 —— 调用方据此保留旧表。
    """
    html = _get(base + "/")
    entries = sorted(set(_ENTRY_RE.findall(html)))
    if not entries:
        raise RuntimeError("companion 首页里没找到 entry chunk（前端结构变了？）")

    pending: list[str] = []
    for entry in entries[:4]:
        try:
            text = _get("%s/_app/immutable/%s" % (base, entry))
        except Exception as e:              # noqa: BLE001 - 单个入口失败不影响其它入口
            log("  [skip] %s: %s" % (entry, e))
            continue
        if looks_like_reward_module(text):
            return os.path.basename(entry), text
        pending.extend(_CHUNK_IMPORT_RE.findall(text))

    seen: set[str] = set()
    total = 0
    while pending and len(seen) < max_files and total < max_bytes:
        name = pending.pop(0)
        if name in seen:
            continue
        seen.add(name)
        try:
            text = _get("%s/_app/immutable/chunks/%s" % (base, name))
        except Exception:                   # noqa: BLE001
            continue
        total += len(text)
        if looks_like_reward_module(text):
            log("  命中奖励分类 chunk：%s（已扫 %d 个 / %.1f MB）" % (name, len(seen), total / 1048576))
            return name, text
        pending.extend(n for n in _CHUNK_IMPORT_RE.findall(text) if n not in seen)

    raise RuntimeError("扫了 %d 个 chunk 仍没找到奖励分类模块（前端结构变了？）" % len(seen))


def parse_bundle(text: str) -> dict[str, dict]:
    """bundle 文本 → {mixId: {en, cn, icon, img, icBuild}}。结构不对就抛异常。"""
    table: dict[str, dict] = {}

    def add(mix_id, en, icon_key, ic_build):
        mix_id = str(mix_id)
        if mix_id in table:
            return                          # 先命中的优先（货币目录先扫，与前端一致）
        table[mix_id] = {
            "en": en,
            "cn": REWARD_CN.get(en, ""),
            "icon": ICON_ENUM.get(en, DEFAULT_ICON_ENUM),
            "img": "%s/%s" % (ICON_REL_DIR, ICON_FILE.get(icon_key, DEFAULT_ICON_FILE)),
            "icBuild": ic_build,
        }

    # 4) 货币目录（勋章/征用单/样本/超级点券）。旧构建是内联 catalog 对象，
    #    新构建把它压成 enum 映射，两种都要识别。
    for m in _CATALOG_RE.finditer(text):
        add(m.group(1), m.group(2), m.group(4), m.group(3))

    # 1) 定位解析函数与其兜底分支。
    #    ⚠ 先找**函数开头**（正则够特异），再在它之后找分支锚点 —— 反过来写会被
    #      "注释里也写了 text:\"Cape\"" 的文本骗到（回归用例里就有这种注释）。
    head = _FN_HEAD_RE.search(text)
    if not head:
        raise RuntimeError("bundle 里没有奖励解析函数锚点 %s（前端结构变了？）" % _FN_MARK)
    fn_at = head.start()
    cape = _CAPE_RE.search(text, head.end())
    if not cape:
        raise RuntimeError("bundle 里没有 %s 锚点（奖励分支结构变了？）" % _CAPE_MARK)
    item = _ITEM_RE.search(text, cape.end())
    if not item:
        raise RuntimeError("bundle 里没有兜底分支 %s" % _ITEM_MARK)
    cape_at, item_at = cape.start(), item.start()

    # 新版 enum 货币映射：函数头引用 <idMap>[e]，向左找同名对象声明。
    between = text[fn_at:cape_at]
    map_ref = re.search(r"(?:const [\w$]+=)?([\w$]+)\[e\]", between)
    if map_ref:
        map_name = map_ref.group(1)
        holders = list(re.finditer(
            r"(?<![\w$])%s\s*=\s*\{" % re.escape(map_name), text[:fn_at]))
        if holders:
            start = holders[-1].end()
            end = text.find("}", start)
            if end > start:
                for enum in _ENUM_CURRENCY_RE.finditer(text[start:end]):
                    known = _CURRENCY_ENUMS.get(enum.group(2))
                    if known:
                        add(enum.group(1), known[0], known[1], known[2])

    # 2)+3) 逐分支取「类型明文 + 该类型的 id 数组」
    segment = text[fn_at:item_at + 400]
    branch_count = 0
    for m in _BRANCH_RE.finditer(segment):
        var, en, ic_build, icon_key = m.group(1), m.group(2), m.group(3), m.group(4)
        # 变量可能在逗号声明列表里（`,Jde=[…]`）也可能被单独 `const Kde=[…]` 声明 →
        # 只要求「左边不是标识符字符」，别把前导分隔符写死。
        arr = re.search(r"(?<![\w$])%s=\[([\d,]+)\]" % re.escape(var), text)
        if not arr:
            raise RuntimeError("分支 %s（%s）对应的 id 数组没找到" % (var, en))
        for mix_id in arr.group(1).split(","):
            if mix_id:
                add(mix_id, en, icon_key, ic_build)
        branch_count += 1

    if branch_count < 5 or len(table) < 100:
        raise RuntimeError("分支/条目数异常（%d 分支 / %d 条），疑似解析到半截表" % (branch_count, len(table)))
    return table


def _write_atomic(dest: str, payload: dict) -> None:
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=".reward-", suffix=".json", dir=os.path.dirname(dest))
    try:
        # ⚠ newline="\n"：Windows 的文本模式会把 \n 写成 \r\n，而校验器（IMG/CR 检查）与
        #   CI（Linux）都按 LF 口径 —— 显式锁 LF，避免"本机跑一次就把整份文件变成 CRLF"。
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=1)
            stream.write("\n")
        os.replace(temp, dest)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def build_table(chunk_name: str, chunk_text: str) -> dict:
    types = parse_bundle(chunk_text)
    return {
        "_meta": {
            "desc": "战役奖励 mixId → 类型明文/图标。**自动生成，勿手改**（改也下次刷新会覆盖）："
                    "跑 python scripts/fetch_reward_types.py 重新生成。",
            "source": "%s 前端 bundle 的奖励解析函数（结构锚点提取，见脚本头部说明）" % SITE_BASE,
            "method": "scripts/fetch_reward_types.py",
            "chunk": chunk_name,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "count": len(types),
            "override": "人工补充/覆盖走 HD2-Galatic_war-Map/data/campaign_zh.json 的 reward_types"
                        "（优先级更高，可额外给 detail 说明「具体是哪件装备」——上游没有这个信息）",
        },
        "types": dict(sorted(types.items())),
    }


def load_table(path: str = DEFAULT_OUT) -> dict:
    """给 fetch_site_data.py 用：读不到就返回空表（调用方走中性兜底）。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        types = data.get("types")
        return types if isinstance(types, dict) else {}
    except Exception:                       # noqa: BLE001 - 表缺失/损坏都不该影响抓取
        return {}


def refresh(out_path: str = DEFAULT_OUT, chunk_path: str | None = None,
            base: str = SITE_BASE, progression_items: list[dict] | None = None,
            fetch_progression: bool = True, log=print) -> dict:
    """抓取并写出新表（原子替换）。失败抛异常且不动文件。"""
    if chunk_path:
        with open(chunk_path, encoding="utf-8", errors="replace") as f:
            chunk_name, chunk_text = os.path.basename(chunk_path), f.read()
        log("  读本地 chunk：%s" % chunk_name)
    else:
        log("  抓 companion 前端 bundle …")
        chunk_name, chunk_text = discover_chunk_text(base=base, log=log)
    payload = build_table(chunk_name, chunk_text)
    if progression_items is None and fetch_progression:
        try:
            progression_items = fetch_progression_items()
        except Exception as error:          # noqa: BLE001 - bundle 表仍可独立使用
            log("  [WARN] 官方 Progression/items 不可用，保留 Companion 表: %s" % error)
    if isinstance(progression_items, list):
        info = augment_from_progression(payload["types"], progression_items, log=log)
        payload["_meta"]["progression"] = info
        payload["_meta"]["source"] += " + Arrowhead 官方 Progression/items（仅补全高置信类别）"
        payload["_meta"]["count"] = len(payload["types"])
    _write_atomic(out_path, payload)
    return payload


def refresh_from_progression(out_path: str = DEFAULT_OUT, log=print) -> dict:
    """Last-resort refresh when Companion's obfuscated bundle cannot be parsed.

    Keeps the checked-in classification table intact and augments only new,
    unambiguous official catalogue IDs. If the public official API also fails,
    this raises and the caller continues with the previous table + neutral UI.
    """
    try:
        with open(out_path, encoding="utf-8") as stream:
            old = json.load(stream)
    except Exception as error:             # noqa: BLE001
        raise RuntimeError("没有可保留的旧奖励表: %s" % error) from error
    types = old.get("types") if isinstance(old, dict) else None
    if not isinstance(types, dict) or not types:
        raise RuntimeError("旧奖励表为空，无法独立补全")
    types = {key: dict(value) for key, value in types.items() if isinstance(value, dict)}
    items = fetch_progression_items()
    info = augment_from_progression(types, items, log=log)
    meta = dict(old.get("_meta") or {})
    meta["source"] = "已留存的 Companion 奖励表 + Arrowhead 官方 Progression/items（bundle 解析失败时的独立补全）"
    meta["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    meta["count"] = len(types)
    meta["progression"] = info
    payload = {"_meta": meta, "types": dict(sorted(types.items()))}
    _write_atomic(out_path, payload)
    log("  [WARN] Companion bundle 不可用，已用旧表 + 官方 Progression/items 补全 %d 条" % info["added"])
    return payload


def main() -> int:
    ap = argparse.ArgumentParser(description="提取 companion 的战役奖励分类表")
    ap.add_argument("--out", default=DEFAULT_OUT, help="输出路径（默认 HD2-Galatic_war-Map/data/reward_types.json）")
    ap.add_argument("--chunk", help="改用本地已存的 bundle 文本（离线/测试用）")
    ap.add_argument("--base", default=SITE_BASE, help="companion 站点前缀")
    ap.add_argument("--check", action="store_true", help="只比对：与提交版不一致则退出码 1（不写文件）")
    args = ap.parse_args()

    if args.check:
        payload = build_table("(check)", open(args.chunk, encoding="utf-8", errors="replace").read()
                              if args.chunk else discover_chunk_text(base=args.base)[1])
        new_types = payload["types"]
        old_types = load_table(args.out)
        added = sorted(set(new_types) - set(old_types))
        removed = sorted(set(old_types) - set(new_types))
        changed = sorted(k for k in set(new_types) & set(old_types)
                         if new_types[k].get("en") != old_types[k].get("en"))
        print("上游 %d 条 / 本地 %d 条；新增 %d、消失 %d、类型变化 %d"
              % (len(new_types), len(old_types), len(added), len(removed), len(changed)))
        for k in (added + changed)[:20]:
            print("  + %s -> %s" % (k, new_types[k].get("en")))
        return 1 if (added or changed) else 0

    payload = refresh(out_path=args.out, chunk_path=args.chunk, base=args.base)
    types = payload["types"]
    counts: dict[str, int] = {}
    for v in types.values():
        counts[v["en"]] = counts.get(v["en"], 0) + 1
    print("已写出 %s：%d 条" % (os.path.relpath(args.out, SITE_ROOT), len(types)))
    for name, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print("  %-16s %d" % (name, n))
    unknown = sorted({v["en"] for v in types.values() if not v["cn"]})
    if unknown:
        print("⚠ 出现 REWARD_CN 里没有的新类型明文（请补译法）：%s" % "、".join(unknown))
    return 0


if __name__ == "__main__":
    sys.exit(main())
