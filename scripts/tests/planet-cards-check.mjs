// 主页星球卡：行动变量图标层 + 统一折叠区 的静态回归检查。
// 跑法：node scripts/tests/planet-cards-check.mjs
//
// 覆盖的是**能离线验证的行为**：徽标去重/排序/短标签/名额溢出、图标映射与
// galaxy-map-v2.html 的一致性、主页专属补充图标的素材存在性与 DSS 映射对齐、
// 统一折叠区（一次展开同时给城市列表与星球详情）、收起提示的开放判据、
// 高度测量只扣一次折叠体、主页接线与样式存在性、index.html 内联脚本语法。
// 真实浏览器里的悬停/点击/触屏表现需人工查验（协调端会复制本地站做浏览器验收），
// 本文件不冒充浏览器验证。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const site = f => path.join(root, "HD2-Galatic_war-Map", f);

const window = {};
new Function("window", fs.readFileSync(site("js/planet-card-effects.js"), "utf8"))(window);
const FX = window.HD2PlanetCardEffects;

const html = fs.readFileSync(site("index.html"), "utf8").replace(/\r\n/g, "\n");
const css = fs.readFileSync(site("css/home.css"), "utf8").replace(/\r\n/g, "\n");
const mapSrc = fs.readFileSync(site("galaxy-map-v2.html"), "utf8").replace(/\r\n/g, "\n");

let checks = 0;
function check(name, fn) {
  fn();
  checks++;
  console.log("PASS " + name);
}
function segment(start, end) {
  const a = html.indexOf(start);
  const b = html.indexOf(end, a + start.length);
  assert.ok(a >= 0, "index.html 缺少片段：" + start);
  assert.ok(b > a, "index.html 缺少结束标记：" + end);
  return html.slice(a, b);
}

check("生态新旧名称均指向同一张本地图，西斯缺少生态字段时仍有图", () => {
  const biomes = JSON.parse(fs.readFileSync(site("assets/biomes/index.json"), "utf8"));
  const fallback = JSON.parse(fs.readFileSync(site("tables/planet_biomes.json"), "utf8"));
  assert.equal(biomes["Autumn Forest"], biomes["Deciduous Autumn Forest"]);
  assert.equal(biomes["Void Forest"], biomes["Void Source Forest"]);
  assert.equal(biomes[fallback.SEASSE], "Rift_active_landscape.png");
  for (const key of new Set(["Autumn Forest", "Void Forest", ...Object.values(fallback)])) {
    assert.ok(biomes[key] && fs.existsSync(site("assets/biomes/" + biomes[key])), key);
  }
});

// ---- 词条 → 徽标 ----------------------------------------------------------
const BOTNET_CN = "机器人网络中队";
const BOTNET_DESC =
  "机器人网络中队正在这颗星球上威胁理应属于超级地球的领空。" +
  "自动扫射机压制绝地潜兵的移动，而围攻巡洋舰负责释放轨道轰炸，" +
  "其唯一目的就是破坏民主的光荣进军。";
const vars = {
  1202: { cn: "喷气旅", desc: "低空协同突进。", cat: "机器人特殊单位" },
  1203: { cn: "喷气旅", desc: "低空协同突进。", cat: "机器人特殊单位" },
  1435: { cn: BOTNET_CN, desc: BOTNET_DESC, cat: "机器人特殊单位" },
  1436: { cn: BOTNET_CN, desc: BOTNET_DESC, cat: "机器人特殊单位" },
  1437: { cn: "武器试验", desc: "“飞鹰”凝固汽油弹空袭战略配备可供所有绝地潜兵使用。", cat: "" },
  1438: { cn: "武器试验", desc: "AX/FLAM-75“热狗”战略配备可供所有绝地潜兵使用。", cat: "" },
  1439: { cn: "武器试验", desc: "[占位模板：未解析战备]战略配备可供所有绝地潜兵使用。", cat: "" },
  1440: { cn: "武器试验", desc: "[占位模板：未解析战备]战略配备可供所有绝地潜兵使用。", cat: "" },
  1243: { cn: "掠食变种", desc: "极强攻击性。", cat: "终结族变种" },
  1188: { cn: "重度“阴霾”笼罩", desc: "厚阴霾遮住了这个世界。", cat: "深域惧像" },
  1193: { cn: "“阴霾”边界", desc: "位于阴霾星际墙边界。", cat: "深域惧像" },
  1314: { cn: "缺少飞行员", desc: "重新装填时间增加 20%。", cat: "作战限制" },
  1236: { cn: "平民监控与安全中心", desc: "真理部在此分析公民数据。", cat: "设施与场所" },
  9001: { cn: "重复效果", desc: "第一条。", cat: "设施与场所" },
  9002: { cn: "重复效果", desc: "第二条。", cat: "设施与场所" },
  9003: { cn: "另一个效果", desc: "第三条。", cat: "设施与场所" },
};

check("同图标变种合并成一条（1202/1203 只留喷气旅）", () => {
  const plan = FX.effectBadges([1202, 1203, 1243], { vars });
  assert.deepEqual(plan.shown.map(f => f.cn), ["喷气旅", "掠食变种"]);
  assert.equal(plan.total, 2);
});

check("无专用图标的同名效果合并、不同名保留", () => {
  const plan = FX.effectBadges([9001, 9002, 9003], { vars });
  assert.deepEqual(plan.shown.map(f => f.cn), ["重复效果", "另一个效果"]);
  assert.equal(plan.total, 2);
  assert.equal(plan.shown[0].desc, "第一条。\n\n第二条。");
});

check("机器人网络中队 1435/1436 同名合并并保留完整中文说明", () => {
  const plan = FX.effectBadges([1435, 1436], { vars });
  assert.equal(plan.total, 1);
  assert.deepEqual(plan.shown.map(f => ({ cn: f.cn, desc: f.desc })), [
    { cn: BOTNET_CN, desc: BOTNET_DESC },
  ]);
  const out = FX.effectsHtml([1435, 1436], { vars });
  assert.equal((out.match(/<button type="button" class="pc-fx-i/g) || []).length, 1);
  assert.ok(out.includes(`data-fx-cn="${BOTNET_CN}"`));
  assert.ok(out.includes(`data-fx-desc="${BOTNET_DESC}"`));
});

check("多条武器试验同名但内容不同时合并说明，完全相同的占位仍去重", () => {
  const resolved = FX.effectBadges([1437, 1438], { vars });
  assert.equal(resolved.total, 1);
  assert.equal(resolved.shown[0].cn, "武器试验");
  assert.ok(resolved.shown[0].desc.includes("凝固汽油弹空袭"));
  assert.ok(resolved.shown[0].desc.includes("热狗"));

  const templates = FX.effectBadges([1439, 1440], { vars });
  assert.equal(templates.total, 1);
  assert.equal(templates.shown[0].desc.match(/占位模板/g).length, 1);
});

check("真实 2026-12-28 表能合并同名效果且保留两种秃鹫配备", () => {
  const actualNames = JSON.parse(fs.readFileSync(site("tables/effect_id_cn.json"), "utf8"));
  const actualDetails = JSON.parse(fs.readFileSync(site("tables/galactic_effects.json"), "utf8"));
  const actualVariables = JSON.parse(fs.readFileSync(site("tables/hd2_variables.json"), "utf8"));
  const actualVars = {};
  for (const category of actualVariables.categories) {
    for (const entry of category.entries || []) {
      for (const id of entry.effect_ids || []) {
        actualVars[id] = { cn: entry.cn, desc: entry.desc, cat: category.name };
      }
    }
  }
  const table = JSON.parse(fs.readFileSync(site("tables/effect_values.json"), "utf8"));
  const ctx = { ...FX.effectCatalog(table), vars: actualVars, names: actualNames, details: actualDetails };
  const adjustments = FX.effectBadges([1356, 1358, 1429], ctx);
  assert.equal(adjustments.total, 1);
  assert.equal(adjustments.shown[0].cn, "敌方生成调整");
  for (const detail of ["巨型者", "蹂躏者", "食腐虫"]) {
    assert.ok(adjustments.shown[0].desc.includes(detail), adjustments.shown[0].desc);
  }

  const flag = FX.effectBadges([1331], ctx).shown[0];
  assert.equal(flag.cn, "武器试验");
  assert.ok(flag.desc.includes("唯一真旗"));
  assert.ok(!flag.desc.includes("1247082912"));

  const buzzard = FX.effectBadges([1439, 1440, 1441], ctx);
  assert.equal(buzzard.total, 2);
  const strike = buzzard.shown.find(f => f.cn === "武器试验");
  assert.ok(strike.desc.includes("迷你核打击") && strike.desc.includes("凝固汽油弹火力网"));
  assert.ok(buzzard.shown.some(f => f.desc.includes("配置为减少90秒")));
  assert.doesNotMatch(JSON.stringify(buzzard.shown), /2257364273|1402882285|4294006725|占位模板|#V_ONE/);
});

check("主页详情面板仍按中文名和中文说明去重", () => {
  const details = segment("const effGroups = {};", "const chipCls");
  assert.ok(details.includes("(effGroups[cn] = effGroups[cn] || []).push(id);"));
  assert.ok(details.includes("infoOf(id,"));
  assert.ok(details.includes("new Set(descriptions.filter(Boolean))"));
});

check("共享目录覆盖现役及历史，动态数值保留方向并隔离哈希", () => {
  const read = key => JSON.parse(fs.readFileSync(site("tables/" + key + ".json"), "utf8"));
  const table = read("effect_values");
  const ctx = { ...FX.effectCatalog(table), names: read("effect_id_cn"), details: read("galactic_effects") };
  const ids = [...Object.keys(ctx.values).map(Number), ...ctx.historical];
  assert.equal(new Set(ids).size, 324);
  assert.deepEqual([...ctx.historical], [1184, 1185]);
  for (const id of ids) {
    const f = FX.infoOf(id, ctx);
    assert.ok(f.typeName && f.status && f.cn, String(id));
    assert.doesNotMatch(f.desc, /#V_ONE|#V_TWO|#AMOUNT/);
    if (ctx.historical.has(id)) assert.equal(f.type, "—");
  }
  for (const [id, expected] of [[1219, "-1.00%"], [1220, "+2.00%"], [1222, "+1.00%"], [1255, "+4.00%"],
      [1144, "[动态值]"], [113, "2个"], [1182, "缩短90秒"], [114, "减少10%"]]) {
    assert.ok(FX.infoOf(id, ctx).desc.includes(expected), String(id));
  }
  const changed = { _meta: { updated_at: "2027-01-01T00:00:00Z" }, effects: {
    1220: { id: 1220, effectType: 77, valueTypes: [1, 0], values: [-35000, 0] },
    1439: { id: 1439, effectType: 32, valueTypes: [4, 1], values: [987654321, 3] },
    1441: { id: 1441, effectType: 36, valueTypes: [4, 1], values: [4294006725, -75] },
  }};
  const next = { ...ctx, ...FX.effectCatalog(table, changed) };
  assert.match(FX.infoOf(1220, next).desc, /-3.50%/);
  assert.match(FX.infoOf(1441, next).desc, /减少75秒/);
  assert.doesNotMatch(FX.infoOf(1439, next).desc, /987654321|迷你核/);
  assert.equal(table.effects[1220].v[0], 20000);
});

check("威胁类图标排在无图标效果之前，数据顺序在档内保持", () => {
  const plan = FX.effectBadges([1188, 1202, 1314], { vars });
  assert.deepEqual(plan.shown.map(f => f.cn), ["喷气旅", "重度“阴霾”笼罩", "缺少飞行员"]);
});

check("图标徽标带可读名称、完整说明、图标路径与映射色", () => {
  const out = FX.effectsHtml([1202], { vars });
  assert.match(out, /<button type="button" class="pc-fx-i"/);
  assert.match(out, /data-fx-icon="jet_brigade\.svg"/);
  assert.match(out, /style="color:#D6806D"/);
  assert.match(out, /data-fx-cn="喷气旅"/);
  assert.match(out, /data-fx-desc="低空协同突进。"/);
  assert.match(out, /aria-label="喷气旅：低空协同突进。"/);
  assert.doesNotMatch(out, /onclick=/);   // 不做内联事件，CSS/JS 分离
});

check("没有专用图标的效果有短标签，完整名称仍在无损失处保留", () => {
  const out = FX.effectsHtml([1236], { vars });
  assert.match(out, /class="pc-fx-i pc-fx-txt"/);
  const label = out.match(/<span class="pc-fx-lbl" aria-hidden="true">([^<]+)<\/span>/)[1];
  assert.ok(label.length <= 6, "短标签过长：" + label);
  assert.ok(label.endsWith("…"));
  assert.match(out, /data-fx-cn="平民监控与安全中心"/);
  assert.match(out, /aria-label="平民监控与安全中心：真理部在此分析公民数据。"/);
});

check("未知效果 id 也有通用标记与说明兜底", () => {
  const plan = FX.effectBadges([9999], { vars });
  assert.equal(plan.shown[0].cn, "效果 #9999");
  const out = FX.effectsHtml([9999], { vars });
  assert.match(out, /pc-fx-txt/);
  assert.match(out, /效果 #9999/);
});

check("作战限制（负面）带警示样式标记", () => {
  const out = FX.effectsHtml([1314], { vars });
  assert.match(out, /pc-fx-neg/);
  assert.match(out, /data-fx-cat="作战限制"/);
});

check("超出名额收进 +N，剩余条目名称与说明不丢", () => {
  const ids = [9001, 9003, 9004, 9005, 9006, 9007, 9008, 9009];
  const ctxVars = { ...vars };
  for (const id of [9004, 9005, 9006, 9007, 9008, 9009]) {
    ctxVars[id] = { cn: "效果" + id, desc: "说明" + id, cat: "设施与场所" };
  }
  const plan = FX.effectBadges(ids, { vars: ctxVars });
  assert.equal(plan.shown.length, FX.ICON_MAX);
  assert.equal(plan.more.length, 2);
  const out = FX.effectsHtml(ids, { vars: ctxVars });
  assert.match(out, /pc-fx-more/);
  assert.match(out, />\+2<\/button>/);
  assert.match(out, /效果9008：说明9008/);
  assert.match(out, /效果9009：说明9009/);
});

check("没有词条时图标层整体不渲染（不占版面）", () => {
  assert.equal(FX.effectsHtml([], { vars }), "");
  assert.equal(FX.effectsHtml(null), "");
});

// ---- 主页专属补充图标 -----------------------------------------------------
check("补充表：素材文件存在、只追加不覆盖共享表", () => {
  const icons = new Set(fs.readdirSync(site("assets/effect-icons")));
  const shared = new Set(Object.keys(FX.EFFECT_ICON));
  const extra = FX.HOME_EXTRA_ICON || {};
  // 每条都要有「素材文件名 ↔ 效果」的确切对应，逐条钉住以免日后漂移
  const expected = { 1232: "factory_hub.png", 1234: "center_of_science.png", 1395: "tcs.png" };
  assert.deepEqual(Object.keys(extra).sort(), Object.keys(expected).sort());
  for (const [id, file] of Object.entries(expected)) {
    assert.equal(extra[id].icon, file, "补充图标映射不一致：" + id);
    assert.ok(icons.has(file), "补充图标缺少本地素材：" + file);
    assert.ok(!shared.has(id), "补充表不得覆盖星图共享项：" + id);
    assert.ok(extra[id].cn, "补充项必须有中文名：" + id);
  }
});

check("补充图标按 tier 2 排在威胁之后，同图标仍去重", () => {
  const plan = FX.effectBadges([1395, 1202, 1232, 1400, 1401], { vars });
  const icons = plan.shown.map(f => f.icon);
  assert.equal(icons[0], "jet_brigade.svg", "tier 1 威胁必须排最前");
  assert.equal(icons.filter(i => i === "seaf.svg").length, 1, "1400/1401 同图标只留一个");
  const out = FX.effectsHtml([1232], { vars });
  assert.match(out, /data-fx-icon="factory_hub\.png"/);
  assert.match(out, /data-fx-cn="工厂枢纽"/);
  const tcs = FX.effectsHtml([1395], { vars });
  assert.match(tcs, /data-fx-icon="tcs\.png"/);
  assert.match(tcs, /data-fx-cn="终结族遏制体系\+"/);
  // 没有确切素材的仍走短文字标签（不得凭空造图标）
  const gloom = FX.effectsHtml([1188, 1193, 1314], { vars });
  assert.doesNotMatch(gloom, /data-fx-icon/);
  assert.match(gloom, /pc-fx-txt/);
});

// ---- 统一折叠区 ----------------------------------------------------------
check("折叠区只有一套开合：一次展开同时给出城市列表与星球详情", () => {
  const out = FX.cardSectionHtml({
    index: 228, count: 3, hint: "城市 / 超大型工厂",
    summary: "已开放 1 / 3 · 阿瓦隆城 41.20%",
    label: "城市与星球详情（区域 3）",
    docHref: "./planet.html?idx=228",
    rowsHtml: '<div class="pc-rg-wrap">城市A</div>',
    detailHtml: '<div class="planet-detail">详情D</div>',
  });
  assert.equal((out.match(/class="pc-sec-body"/g) || []).length, 1, "整卡只能有一个折叠体");
  assert.equal((out.match(/<button/g) || []).length, 1, "整卡只能有一个开合按钮");
  const body = out.match(/<div class="pc-sec-body" id="([^"]+)" hidden>/);
  assert.ok(body, "折叠体必须默认 hidden");
  assert.ok(out.includes('aria-controls="' + body[1] + '"'), "aria-controls 必须指向折叠体");
  assert.match(out, /aria-expanded="false"/);
  assert.match(out, /data-exp-label="城市与星球详情（区域 3）"/);
  assert.match(out, /<b>3<\/b>/);
  assert.match(out, /城市 \/ 超大型工厂/);
  assert.match(out, /class="pc-rg-doc" href="\.\/planet\.html\?idx=228"/);
  assert.match(out, /class="pc-sec-hint"[^>]*>已开放 1 \/ 3 · 阿瓦隆城 41\.20%</);
  const tail = out.slice(out.indexOf('class="pc-sec-body"'));
  assert.ok(tail.includes('<div class="pc-rg-wrap">城市A</div>'), "城市列表必须落在折叠体内");
  assert.ok(tail.includes('<div class="planet-detail">详情D</div>'), "星球详情必须落在同一个折叠体内");
});

check("没有区域的星球用同一个入口（只放详情，不留空行）", () => {
  const out = FX.cardSectionHtml({ index: 7, count: 0, detailHtml: '<div class="planet-detail">D</div>' });
  assert.match(out, /class="pc-sec-toggle"/);
  assert.match(out, /aria-expanded="false"/);
  assert.match(out, /📋 详情/);
  assert.doesNotMatch(out, /pc-rg-list/, "没有区域数据时不留空行容器");
  assert.doesNotMatch(out, /pc-sec-hint/, "没有提示文案时不输出空提示");
  assert.match(out, /<div class="planet-detail-wrap"><div class="planet-detail">D<\/div><\/div>/);
});

check("同一星球多处渲染：id 不重复、原始索引不进属性", () => {
  const a = FX.cardSectionHtml({ index: '22"8<', count: 1, rowsHtml: "" });
  const b = FX.cardSectionHtml({ index: '22"8<', count: 1, rowsHtml: "" });
  const idA = a.match(/id="(pc-sec-[^"]+)"/)[1];
  const idB = b.match(/id="(pc-sec-[^"]+)"/)[1];
  assert.match(idA, /^pc-sec-228-\d+$/);
  assert.notEqual(idA, idB, "重复星球不能生成重复 DOM id");
  assert.ok(!a.includes('22"8'), "原始索引不得原样进入属性");
});

check("收起提示只认 available：人数多/防御中/未知状态都不算开放", () => {
  assert.equal(FX.regionHint([]), "");
  assert.equal(FX.regionHint(null), "");
  assert.equal(
    FX.regionHint([{ name: "甲城", pct: 41.204, available: true }, { name: "乙城", pct: 12, available: false }]),
    "已开放 1 / 2 · 甲城 41.20%"
  );
  assert.equal(FX.regionHint([{ name: "甲城", pct: 99.999, available: true }]), "已开放 1 / 1 · 甲城 100%");
  assert.equal(FX.regionHint([{ name: "甲城", pct: 0, available: false }]), "");
  assert.equal(
    FX.regionHint([{ name: "甲城", pct: 0, available: false }, { name: "乙城", pct: 0, available: null }]),
    ""
  );
  // 状态未知 + 玩家很多 + 星球在防御战 → 仍只能说「未知」，不能说「已开放」或「交战中」
  const unknown = FX.regionHint([{ name: "甲城", pct: 60, available: null, players: 9000, defense: true }]);
  assert.equal(unknown, "");
  assert.doesNotMatch(unknown, /已开放|交战/);
});

// ---- 与星图同源 ----------------------------------------------------------
function jsonLiteral(name) {
  const m = mapSrc.match(new RegExp("const " + name + " = \\{([\\s\\S]*?)\\n\\};"));
  assert.ok(m, "galaxy-map-v2.html 缺少 " + name);
  // 捕获块末尾常常是注释行，必须补换行，否则闭合的 } 会被行注释吃掉
  return new Function("return ({\n" + m[1] + "\n})")();
}

check("EFFECT_ICON 与 galaxy-map-v2.html 逐条一致", () => {
  assert.deepEqual(FX.EFFECT_ICON, jsonLiteral("EFFECT_ICON"));
});

check("EFFECT_COLOR 与 galaxy-map-v2.html 逐条一致", () => {
  assert.deepEqual(FX.EFFECT_COLOR, jsonLiteral("EFFECT_COLOR"));
});

check("腐蚀/毒瘴新变种映射到独立图标并保留中文名称", () => {
  const expected = {
    1430: ["腐蚀变种", "corrosive_strain.svg"],
    1431: ["腐蚀变种", "corrosive_strain.svg"],
    1432: ["毒瘴变种", "toxic_miasma_strain.svg"],
    1433: ["毒瘴变种", "toxic_miasma_strain.svg"],
    1434: ["毒瘴变种", "toxic_miasma_strain.svg"],
  };
  for (const [id, [cn, icon]] of Object.entries(expected)) {
    assert.equal(FX.EFFECT_ICON[id].cn, cn);
    assert.equal(FX.EFFECT_ICON[id].icon, icon);
    assert.ok(fs.existsSync(site("assets/effect-icons/" + icon)));
  }
  const plan = FX.effectBadges([1395, 1430, 1431, 1432, 1433, 1434], { vars });
  assert.deepEqual(plan.shown.map(f => f.cn), ["腐蚀变种", "毒瘴变种", "终结族遏制体系+"]);
});

check("官方简中修正同步到图标映射", () => {
  const expected = {
    1239: "喷气旅孵化厂",
    1303: "爆裂虫族变种",
    1310: "爆裂虫族变种",
    1395: "终结族遏制体系+",
    1400: "超级地球武装部队驻守",
    1401: "超级地球武装部队驻守",
    1402: "无票者变种",
    1403: "无票者变种",
  };
  for (const [id, cn] of Object.entries(expected)) {
    const entry = id === "1395" ? FX.HOME_EXTRA_ICON[id] : FX.EFFECT_ICON[id];
    assert.equal(entry.cn, cn);
  }
  assert.ok(!FX.EFFECT_ICON[1240], "1240 不再错误复用喷气旅标题");
});

check("图标资源版本号与星图 FX_ASSET_VER 同步（共用缓存）", () => {
  const m = mapSrc.match(/const FX_ASSET_VER = "(\d+)"/);
  assert.ok(m);
  assert.equal(FX.ICON_VER, m[1]);
});

// ---- 主页接线 ------------------------------------------------------------
check("卡片模板把图标层放在星球背景图里，且不再输出正文长词条", () => {
  const cardFn = segment("function renderPlanetCard(p, starMap, statusLabel, statusClass)", "// 侦察战 侦察 卡片");
  assert.match(cardFn, /HD2PlanetCardEffects\.effectsHtml\(p\.activeEffects/);
  assert.match(cardFn, /vars: effectCnDescMap/);
  assert.match(cardFn, /names: currentEffectMap/);
  assert.match(cardFn, /const landmark[\s\S]{0,500}?fxHtml/);
  assert.match(cardFn, /\$\{top\}\$\{landmark\}\$\{head\}/, "背景图必须在星球名之前");
  assert.doesNotMatch(cardFn, /pc-traits|pc-trait\b/, "正文不得再输出长词条块");
  assert.doesNotMatch(cardFn, /slice\(0,\s*3\)/, "不得再按 slice(0,3) 截断词条");
});

check("卡片模板只调用一次统一折叠区，不再单独输出详情面板", () => {
  const cardFn = segment("function renderPlanetCard(p, starMap, statusLabel, statusClass)", "// 侦察战 侦察 卡片");
  assert.equal((cardFn.match(/\$\{pcCardSection\(p, starMap, statusLabel\)\}/g) || []).length, 1);
  assert.doesNotMatch(cardFn, /pcRegionsHtml/, "旧的区域折叠入口必须删除");
  assert.doesNotMatch(cardFn, /planet-detail-wrap/, "详情面板必须并进统一折叠体");
});

check("折叠区数据取 HD2Regions.info，提示只喂 available", () => {
  const fn = segment("function pcCardSection(p, starMap, statusLabel)", "// 星球卡片（2026-09-13");
  assert.match(fn, /HD2Regions\.info\(p, k, r, currentData\)/);
  assert.match(fn, /available: info \? info\.available : null/);
  assert.match(fn, /rg\.regionHint\(items\.map\(it => \(\{/);
  assert.match(fn, /name: it\.zh \|\| it\.en, pct: it\.pct, available: it\.available/);
  assert.match(fn, /const detailHtml = planetDetailHtml\(p, starMap, statusLabel\)/);
  assert.match(fn, /rg\.cardSectionHtml\(\{/);
  assert.doesNotMatch(fn, /players/, "玩家数不得参与开放判据");
});

check("高度测量只扣统一折叠体一次（不重复扣除嵌套区域/详情）", () => {
  const fn = segment("function layoutPlanetGrids()", "/* 血条颜色");
  assert.match(fn, /const body = c\.querySelector\("\.pc-sec-body"\)/);
  assert.match(fn, /getBoundingClientRect\(\)\.height - \(body\?\.offsetHeight \|\| 0\)/);
  assert.doesNotMatch(fn, /pc-rg-list/);
  assert.doesNotMatch(fn, /planet-detail-wrap/);
});

check("点击委托：入口/城市提示开合，资料链接与图标浮层不误触", () => {
  const handler = segment('document.addEventListener("click", (e) => {', "/* ==============================================================\n     入侵与邻接");
  const docIdx = handler.indexOf('.closest(".pc-rg-doc")');
  const secIdx = handler.indexOf('.closest(".pc-sec-toggle, .pc-sec-hint")');
  assert.ok(docIdx > 0, "必须有资料链接分支");
  assert.ok(secIdx > docIdx, "资料链接分支必须在折叠切换之前 return");
  assert.ok(handler.indexOf('.closest(".pc-fx-i")') > 0, "图标分支必须存在");
  assert.match(handler, /toggleCardSection\(secHit\.closest\("\.pc-sec"\)\)/);
  assert.match(handler, /toggleCardSection\(card\.querySelector\("\.pc-sec:not\(\.pc-sec-native\)"\)\)/);
  assert.doesNotMatch(handler, /planet-detail-wrap/, "不得再单独切换详情面板");
});

check("开合函数同步 aria-expanded / 文案 / hidden / .open（键盘与读屏一致）", () => {
  assert.match(html, /function setCardSectionOpen\(sect, open\)/);
  assert.match(html, /btn\.setAttribute\("aria-expanded", open \? "true" : "false"\)/);
  assert.match(html, /lbl\.textContent = open \? "收起" : "展开"/);
  assert.match(html, /body\.hidden = !open/);
  assert.match(html, /sect\.classList\.toggle\("open", open\)/);
  assert.match(html, /document\.querySelectorAll\("\.pc-sec\.open"\)/);
  assert.match(html, /function toggleCardSection\(sect\)/);
});

check("主页先加载图标层脚本，再初始化，且是相对路径（静态站可用）", () => {
  const scriptIdx = html.indexOf('<script src="./js/planet-card-effects.js');
  const appIdx = html.indexOf("<!--home:app-->");
  assert.ok(scriptIdx > 0 && appIdx > scriptIdx, "图标层脚本必须在主页主程序之前声明");
  assert.match(html.slice(appIdx), /document\.addEventListener\("DOMContentLoaded", \(\) => \{[^}]*window\.HD2PlanetCardEffects\?\.init\(\)/);
  assert.doesNotMatch(html.slice(scriptIdx, html.indexOf("</script>", scriptIdx) + 9), /localhost|127\.0\.0\.1|http:\/\//);
  // 改过样式与图标脚本 → 两个 ?v= 都必须存在（否则浏览器/静态站会拿旧缓存）
  assert.match(html, /\.\/css\/home\.css\?v=\d/);
  assert.match(html, /\.\/js\/planet-card-effects\.js\?v=\d/);
});

check("样式：图标层绝对定位在图上、折叠体收起、浮层不被卡片裁剪", () => {
  assert.match(css, /\.planet-card \.pc-fx\{[^}]*position:absolute/);
  assert.match(css, /\.planet-card \.pc-fx-i\{[^}]*pointer-events:auto/);
  assert.match(css, /\.planet-card \.pc-sec\{[^}]*margin-top:auto/, "折叠区必须贴卡片底部（同排收起等高）");
  assert.match(css, /\.planet-card \.pc-sec-body\[hidden\]\{display:none\}/);
  assert.match(css, /\.planet-card \.pc-sec-toggle\[aria-expanded="true"\] \.arw\{transform:rotate\(90deg\)\}/);
  assert.match(css, /\.planet-card \.pc-sec-hint\{[^}]*text-overflow:ellipsis/, "收起提示必须单行不换行");
  assert.match(css, /\.pc-fx-tip\{[^}]*position:fixed/);
  assert.match(css, /@media \(max-width:768px\)\{[\s\S]{0,400}\.planet-card \.pc-fx/);
  assert.doesNotMatch(css, /\.pc-traits|\.pc-trait\b/, "长词条样式应随正文一起移除");
  assert.doesNotMatch(css, /\.pc-rg-toggle/, "旧的两段式区域按钮样式必须删除");
});

// ---- 开合状态机（从 index.html 抽出真实实现，用最小 DOM 桩跑一遍）----------------
check("开合状态机：aria/文案/hidden/.open 同步，切另一张卡会收起上一张", () => {
  const start = html.indexOf("  function setCardSectionOpen(sect, open) {");
  const after = html.indexOf("  function toggleCardSection(sect) {");
  assert.ok(start > 0 && after > start, "index.html 缺少开合函数");
  const end = html.indexOf("\n  /* ======================", after);
  assert.ok(end > after);
  const code = html.slice(start, end);

  const el = (props) => {
    const node = {
      _cls: new Set(props.cls || []),
      _attrs: Object.assign({}, props.attrs || {}),
      _children: props.children || [],
      hidden: !!props.hidden,
      textContent: props.text || "",
      classList: {
        contains: (c) => node._cls.has(c),
        add: (c) => node._cls.add(c),
        toggle: (c, on) => { if (on) node._cls.add(c); else node._cls.delete(c); },
      },
      setAttribute: (k, v) => { node._attrs[k] = String(v); },
      getAttribute: (k) => (Object.prototype.hasOwnProperty.call(node._attrs, k) ? node._attrs[k] : null),
      querySelector: (sel) => find(node, sel),
    };
    return node;
  };
  function find(node, sel) {
    const cls = sel.replace(/^\./, "");
    for (const child of node._children) {
      if (child._cls.has(cls)) return child;
      const deep = find(child, sel);
      if (deep) return deep;
    }
    return null;
  }
  function section(label) {
    const lbl = el({ cls: ["lbl"], text: "展开" });
    const btn = el({ cls: ["pc-sec-toggle"], attrs: {
      "aria-expanded": "false", "data-exp-label": label, "aria-label": "展开 · " + label,
    }, children: [lbl] });
    const body = el({ cls: ["pc-sec-body"], hidden: true });
    return el({ cls: ["pc-sec"], children: [el({ cls: ["rhd"], children: [btn] }), body] });
  }
  const s1 = section("星球 A");
  const s2 = section("星球 B");
  const fakeDoc = {
    querySelectorAll: (sel) => (sel === ".pc-sec.open" ? [s1, s2].filter(s => s._cls.has("open")) : []),
  };
  const api = new Function("document", code + "\nreturn { setCardSectionOpen, toggleCardSection };")(fakeDoc);

  const view = (s) => ({
    expanded: s.querySelector(".pc-sec-toggle").getAttribute("aria-expanded"),
    label: s.querySelector(".lbl").textContent,
    hidden: s.querySelector(".pc-sec-body").hidden,
    open: s._cls.has("open"),
  });
  assert.deepEqual(view(s1), { expanded: "false", label: "展开", hidden: true, open: false });

  api.toggleCardSection(s1);
  assert.deepEqual(view(s1), { expanded: "true", label: "收起", hidden: false, open: true });
  assert.match(s1.querySelector(".pc-sec-toggle").getAttribute("aria-label"), /^收起 · 星球 A$/);

  // 同屏只留一张：开另一张时上一张收回，且状态完整还原
  api.toggleCardSection(s2);
  assert.deepEqual(view(s1), { expanded: "false", label: "展开", hidden: true, open: false });
  assert.deepEqual(view(s2), { expanded: "true", label: "收起", hidden: false, open: true });

  // 再点自己 = 统一收起
  api.toggleCardSection(s2);
  assert.deepEqual(view(s2), { expanded: "false", label: "展开", hidden: true, open: false });
});

check("index.html 内联脚本仍可解析", () => {
  for (const m of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
    if (/src=|application\/ld\+json/i.test(m[1])) continue;
    new Function(m[2]);
  }
});

console.log(`${checks} planet-card regression cases passed.`);

// ---- 2026-10-26 效果描述占位符替换（fillEffectTemplate）----
{
  const F = FX.fillEffectTemplate;
  assert.ok(typeof F === "function", "fillEffectTemplate 必须导出");
  const a = F("<i=1>#V_ONE</i>战略配备可供所有绝地潜兵使用。", "ARSENAL AUGMENTATION: RS-422 RAILGUN",
    (en) => en === "RS-422 RAILGUN" ? "RS-422 磁轨枪" : "");
  assert.ok(a.text.includes("RS-422 磁轨枪") && !a.text.includes("#"), "ARSENAL #V_ONE 应替换为配备中文名");
  assert.equal(a.named, true); assert.equal(a.dynamic, false);
  const b = F("The #V_ONE stratagem is available.", "ARSENAL AUGMENTATION: AC-8 AUTOCANNON");
  assert.ok(b.text.includes("AC-8 AUTOCANNON") && !b.text.includes("#"));
  // 数值类·有值：effect_values 行替换（极光湾 #1363：values=[0,30] → 30 秒）
  const c = F("撤离所需时间延长#V_TWO秒。", "PILOT SHORTAGE", null, { t: 21, vt: [3, 1], v: [0, 30] });
  assert.ok(c.text.includes("延长30秒"), "#V_TWO 应替换为 values[1] 绝对值: " + c.text);
  assert.ok(!c.text.includes("#")); assert.equal(c.dynamic, false);
  // 负值（缩短）：1182 values=[0,-90] → 90，方向词模板自带
  const c2 = F("撤离所需时间缩短#V_TWO秒。", "AERIAL DOMINANCE", null, { t: 21, vt: [3, 1], v: [0, -90] });
  assert.ok(c2.text.includes("缩短90秒"), c2.text);
  // #V_ONE 用 values[0]（1370 SLOWER EAGLE REARM：[15,0] → 15%）
  const c3 = F("重新武装的时间减慢#V_ONE%。", "SLOWER EAGLE REARM", null, { t: 23, vt: [1, 0], v: [15, 0] });
  assert.ok(c3.text.includes("15%"), c3.text);
  // #AMOUNT 用 values[1]（87 MORE BATTLEFIELD AMMO：[1,10] → 10%）
  const c4 = F("战场拾取物中将增加#AMOUNT%的弹药。", "MORE BATTLEFIELD AMMO", null, { t: 56, vt: [1, 1], v: [1, 10] });
  assert.ok(c4.text.includes("10%"), c4.text);
  // 数值行缺失 → [动态值]（不猜）
  const c5 = F("撤离所需时间延长#V_TWO秒。", "PILOT SHORTAGE");
  assert.ok(c5.text.includes("[动态值]") && !c5.text.includes("#V_TWO"));
  assert.equal(c5.dynamic, true);
  // 槽位为 0 → 视为实例未定，同样 [动态值]
  const c6 = F("携带弹匣数减少#V_ONE%。", "AMMO SHORTAGE", null, { t: 25, vt: [2, 0], v: [0, 0] });
  assert.ok(c6.text.includes("[动态值]"), c6.text);
  const e = F("绝地潜兵部署时携带弹匣数减少<i=1>#V_ONE%</i>。", "AMMO SHORTAGE");
  assert.ok(e.text.includes("[动态值]") && !e.text.includes("#"));
  // 游戏富文本标签剥离（保留内文）
  const g1 = F("战场拾取物中将<i=1>减少10%</i>的弹药。", "LESS BATTLEFIELD AMMO");
  assert.ok(!g1.text.includes("<"), "富文本标签应剥离: " + g1.text);
  assert.ok(g1.text.includes("减少10%"), g1.text);
  const f0 = F("撤离时间额外延迟 30 秒。", "FLIGHT DELAY");
  assert.equal(f0.text, "撤离时间额外延迟 30 秒。"); assert.equal(f0.dynamic, false);
  const fLiteral = F("医疗包和补给箱中包含[动态值]个额外治疗剂。", "PLENTYFUL STIMS");
  assert.equal(fLiteral.dynamic, true);
  assert.equal(fLiteral.template, false);
  // effectType=32 的 #V_ONE 是战备载荷哈希，未解析时只能是占位模板，不能显示成数字。
  const t1 = F("<i=1>#V_ONE</i>战略配备可供所有绝地潜兵使用。", "WEAPONS EXPERIMENTATION",
    null, { t: 32, vt: [4, 1], v: [2257364273, 0] });
  assert.equal(t1.text, "[占位模板：未解析战备]战略配备可供所有绝地潜兵使用。");
  assert.equal(t1.template, true); assert.equal(t1.dynamic, false);
  assert.ok(!t1.text.includes("2257364273"));
  const t2 = F("The <i=1>#V_ONE</i> stratagem is available.",
    "WEAPONS EXPERIMENTATION");
  assert.equal(t2.text, "The [占位模板：未解析战备] stratagem is available.");
  assert.equal(t2.template, true);
}
console.log("planet-cards-check: fillEffectTemplate assertions passed");
