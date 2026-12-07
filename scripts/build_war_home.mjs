// 在发布目录中覆盖这些静态文件。源模板和各子站使用的原始 API 保持独立。
import { createHash, randomUUID } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import "../HD2-Galatic_war-Map/js/rich-text.js";

const folder = "HD2-Galatic_war-Map";
const source = fileURLToPath(new URL("../" + folder + "/", import.meta.url));
const { escapeHtml, toHtml } = globalThis.HD2Rich;
const digest = text => createHash("sha256").update(text).digest("hex");
const readJson = async file => JSON.parse(await readFile(file, "utf8"));

async function optionalJson(file) {
  try { return await readJson(file); }
  catch (e) { if (e.code === "ENOENT") return null; throw e; }
}

async function writeOutput(root, file, value) {
  const name = path.join(root, file);
  await mkdir(path.dirname(name), { recursive: true });
  const tmp = name + "." + randomUUID() + ".tmp";
  await writeFile(tmp, value);
  await rename(tmp, name);
}

function replaceSection(html, name, content) {
  const tag = "<!--home:" + name + "-->";
  const closing = "<!--/home:" + name + "-->";
  const start = html.indexOf(tag);
  const end = html.indexOf(closing, start + tag.length);
  if (start < 0 || end < 0 || html.indexOf(tag, start + tag.length) >= 0) {
    throw new Error("发布模板标记异常：" + name);
  }
  return html.slice(0, start) + content + html.slice(end + closing.length);
}

function initialOrder(snapshot) {
  const a = snapshot.assignments;
  if (a?.__err || !Array.isArray(a?.tasks)) {
    return '<div class="empty">📡 暂无重要指令数据，等待超级地球最高指挥部下达指令中...</div>';
  }
  if (!a.tasks.length) return '<div class="empty">当前无重要指令，去前线休息吧，公民。</div>';
  const brief = snapshot.major_order?.translated_brief || a.briefing || a.description || "（无简报）";
  return '<p class="mo-brief">' + toHtml(brief) + "</p>";
}

async function build(overlay, input) {
  if (!overlay) throw new Error("用法：node scripts/build_war_home.mjs <发布覆盖目录> [快照所在的子站目录]");
  const output = path.resolve(overlay, folder);
  if (output === path.resolve(source) || output === path.resolve(input)) throw new Error("发布目录与输入目录重复");
  const snapshot = await readJson(path.join(input, "data.json"));
  const stamp = new Date(snapshot.fetchedAt);
  if (!snapshot.fetchedAt || !Number.isFinite(stamp.getTime())) throw new Error("快照缺少有效的抓取时间");
  let html = await readFile(path.join(source, "index.html"), "utf8");
  const app = /<!--home:app-->\s*<script>([\s\S]*?)<\/script>\s*<!--\/home:app-->/.exec(html);
  if (!app) throw new Error("主程序需要单一经典脚本标记");
  const js = app[1];
  const jsPath = "js/home-app." + digest(js) + ".js";
  html = replaceSection(html, "app", '<script defer src="./' + jsPath + '"></script>');
  const cnTime = stamp.toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
  html = replaceSection(html, "time", '<time datetime="' + escapeHtml(stamp.toISOString()) + '">快照 ' + escapeHtml(cnTime) + "（北京时间）</time>");
  const players = snapshot.war?.__err ? null : snapshot.war?.statistics?.playerCount;
  html = replaceSection(html, "players", Number.isSafeInteger(players) && players >= 0 ? players.toLocaleString("zh-CN") : "—");
  html = replaceSection(html, "order", initialOrder(snapshot));

  const recent = path.join(input, "data", "recent");
  const index = await optionalJson(path.join(recent, "index.json"));
  if (index && Number.isFinite(Date.parse(index.generatedAt)) && Array.isArray(index.planets)) {
    const names = index.planets.filter(Number.isSafeInteger).map(i => "planet_" + i + ".json");
    names.push("planet_regions.json", "assignments.json");
    const files = {};
    for (const name of names) {
      const entry = await optionalJson(path.join(recent, name));
      if (Array.isArray(entry?.data)) files[name] = entry;
    }
    const pack = JSON.stringify({ schema: 1, generatedAt: index.generatedAt, files });
    index.homeBundle = "home-frames." + digest(pack) + ".json";
    await writeOutput(output, "data/recent/" + index.homeBundle, pack);
  }
  // 先落地不可变资源，再替换引用它们的清单和 HTML。
  await writeOutput(output, jsPath, js);
  await writeOutput(output, "data/recent/index.json", JSON.stringify(index));
  await writeOutput(output, "index.html", html);
  console.log("已生成战况主页，快照", snapshot.fetchedAt);
}

await build(process.argv[2], process.argv[3] || source);
