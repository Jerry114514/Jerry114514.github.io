"use strict";
/* 实时数据默认每次取新；静态表可显式沿用服务器的 HTTP 缓存期限。 */
window.HD2Source = {
  async json(url, cache = "no-store") {
    const r = await fetch(url, { cache });
    if (!r.ok) throw new Error("HTTP " + r.status + " on " + url);
    return r.json();
  },
  async jsonSoft(url, cache) {
    try {
      return await window.HD2Source.json(url, cache);
    } catch (_) {
      return null;
    }
  },
};
