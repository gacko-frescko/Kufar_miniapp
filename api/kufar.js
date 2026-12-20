import https from "node:https";

const HEADERS = {
  "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
  Accept: "application/json",
  "Accept-Language": "ru",
  Origin: "https://www.kufar.by",
  Referer: "https://www.kufar.by/",
};

const REGIONS = { 1: "Брест", 2: "Гомель", 3: "Гродно", 4: "Могилев", 5: "Минская область", 6: "Витебск", 7: "Минск" };

function getJsonOnce(url) {
  return new Promise(function (resolve, reject) {
    const req = https.get(url, { headers: HEADERS, timeout: 15000 }, function (res) {
      let buf = "";
      res.on("data", function (d) { buf += d; });
      res.on("end", function () {
        let json = null;
        try { json = JSON.parse(buf); } catch (e) { json = null; }
        resolve({ status: res.statusCode || 0, json: json });
      });
    });
    req.on("timeout", function () { req.destroy(new Error("timeout 15s")); });
    req.on("error", reject);
  });
}

async function getJson(url) {
  let last;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const result = await getJsonOnce(url);
      if (![429, 500, 502, 503, 504].includes(result.status) || attempt === 2) return result;
      last = new Error("HTTP " + result.status);
    } catch (err) {
      last = err;
      if (attempt === 2) throw err;
    }
    await new Promise(function (resolve) { setTimeout(resolve, 500 * Math.pow(2, attempt)); });
  }
  throw last || new Error("Kufar request failed");
}

function candidates(query, size, extra) {
  // Do not send a whitespace query: Kufar treats it as a literal text search
  // and returns zero results. Omitting query allows category-only/catalogue browse.
  const base = Object.assign({ lang: "ru", size: String(size) }, extra || {});
  if (query && String(query).trim()) base.query = String(query).trim();
  base.cur = "BYR";
  base.sort = "lst.d";
  base.cursor = "";
  const endpoint = "https://cre-api.kufar.by/ads-search/v1/engine/v1/search/rendered-paginated";
  return [endpoint + "?" + new URLSearchParams(base)];
}

async function tryFetch(url) {
  const r = await getJson(url);
  if (r.status !== 200) return { status: r.status, error: "HTTP " + r.status };
  if (!r.json) return { status: r.status, error: "ответ не JSON" };
  const ads = Array.isArray(r.json.ads) ? r.json.ads : (Array.isArray(r.json.items) ? r.json.items : null);
  if (!ads) return { status: r.status, error: "в ответе нет массива ads/items" };
  const rawTotal = r.json.total != null ? r.json.total :
    (r.json.pagination && r.json.pagination.total != null ? r.json.pagination.total : null);
  const total = Number(rawTotal);
  if (rawTotal == null || !isFinite(total) || total < 0)
    return { status: r.status, error: "в ответе нет достоверного total", adsCount: ads.length };
  return { status: 200, total: total, ads: ads };
}

function adRegionName(ad) {
  const params = ad.ad_parameters || [];
  for (let i = 0; i < params.length; i++) {
    const p = params[i];
    if (p && p.p === "region") return String(p.vl || p.v || "");
  }
  return ad.region || ad.area || "";
}

function normalizeAd(ad) {
  const id = ad.ad_id || ad.list_id || ad.id;
  const images = ad.images || [];
  let image = null;
  if (images.length) {
    const first = images[0];
    const url = typeof first === "string" ? first : (first.url || first.path);
    if (typeof url === "string" && url.indexOf("http") === 0) image = url;
  }
  const rawPrice = ad.price_byn || ad.price || 0;
  return {
    id: String(id),
    subject: ad.subject || ad.title || "Объявление",
    price: Number(rawPrice) / 100,
    region: adRegionName(ad),
    url: "https://www.kufar.by/item/" + id,
    image: image,
  };
}

async function run(query, size, extra) {
  const tried = [];
  const urls = candidates(query, size, extra);
  for (let i = 0; i < urls.length; i++) {
    try {
      const r = await tryFetch(urls[i]);
      tried.push({ url: urls[i], status: r.status, total: r.total, error: r.error });
      if (r.status === 200) return { ok: true, total: r.total, ads: r.ads, tried: tried };
    } catch (err) {
      tried.push({ url: urls[i], status: 0, error: String((err && err.message) || err) });
    }
  }
  return { ok: false, total: 0, ads: [], tried: tried };
}

export default async function handler(req, res) {
  res.setHeader("Cache-Control", "s-maxage=60, stale-while-revalidate=120");
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  const q = (req.query && req.query.q ? String(req.query.q) : "").slice(0, 200);
  const mode = req.query && req.query.mode ? String(req.query.mode) : "count";

  const extra = {};
  const pf = parseFloat(req.query && req.query.price_from);
  const pt = parseFloat(req.query && req.query.price_to);
  if (isFinite(pf) || isFinite(pt)) {
    const lo = isFinite(pf) ? Math.round(pf * 100) : 0;
    const hi = isFinite(pt) ? Math.round(pt * 100) : 1000000000;
    extra.prc = "r:" + lo + "," + hi;
  }
  const rgn = req.query && req.query.rgn ? String(req.query.rgn).replace(/\D/g, "") : "";
  if (rgn) extra.rgn = rgn;
  const cat = req.query && req.query.cat ? String(req.query.cat).replace(/\D/g, "") : "";
  if (cat) extra.cat = cat;

  let result;
  try {
    result = await run(q, mode === "preview" ? 8 : 1, extra);
  } catch (err) {
    res.status(200).json({ ok: false, total: 0, ads: [], tried: [], error: String((err && err.message) || err) });
    return;
  }
  if (mode === "diag") {
    res.status(200).json({ ok: result.ok, tried: result.tried });
    return;
  }
  if (mode === "preview") {
    let ads = result.ads.map(normalizeAd);
    ads = ads.filter(function (a) {
      if (isFinite(pf) && a.price < pf) return false;
      if (isFinite(pt) && a.price > pt) return false;
      if (rgn && REGIONS[Number(rgn)] && a.region.toLowerCase().indexOf(REGIONS[Number(rgn)].toLowerCase()) === -1) return false;
      return true;
    });
    res.status(200).json({ ok: result.ok, total: result.total, ads: ads, error: result.ok ? undefined : "все попытки не удались" });
    return;
  }
  res.status(200).json({ ok: result.ok, total: result.total, error: result.ok ? undefined : "все попытки не удались" });
}
