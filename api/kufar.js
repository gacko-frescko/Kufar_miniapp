// api/kufar.js — серверный прокси к публичному search-api Куфара (ESM).
// Перебирает варианты запроса, пока один не ответит 200; отдаёт total/ads и отчёт.
// Ходит через node:https, поэтому не зависит от наличия global fetch в рантайме.
import https from "node:https";

const HEADERS = {
  "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
  Accept: "application/json",
  "Accept-Language": "ru",
  Origin: "https://www.kufar.by",
  Referer: "https://www.kufar.by/",
};

function getJson(url) {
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

function candidates(query, size) {
  const base = { lang: "ru", size: String(size), query: query || " " };
  const hosts = [
    "https://api.kufar.by/search-api/v2/search/rendered-paginated",
    "https://www.kufar.by/l/api/search-api/v2/search/rendered-paginated",
  ];
  const variants = [
    Object.assign({}, base, { sort: "lst.d" }),
    Object.assign({}, base),
    Object.assign({}, base, { sort: "lst.d", cursor: "*" }),
  ];
  const out = [];
  hosts.forEach(function (host) {
    variants.forEach(function (params) {
      out.push(host + "?" + new URLSearchParams(params));
    });
  });
  return out;
}

async function tryFetch(url) {
  const r = await getJson(url);
  if (r.status !== 200) return { status: r.status, error: "HTTP " + r.status };
  if (!r.json) return { status: r.status, error: "ответ не JSON" };
  const ads = r.json.ads || r.json.items || [];
  const rawTotal = r.json.total != null ? r.json.total : (r.json.pagination && r.json.pagination.total != null ? r.json.pagination.total : ads.length);
  const total = Number(rawTotal);
  if (!isFinite(total)) return { status: r.status, error: "нет total в ответе" };
  return { status: 200, total: total, ads: ads };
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
    region: ad.region || ad.area || "",
    url: "https://www.kufar.by/item/" + id,
    image: image,
  };
}

async function run(query, size) {
  const tried = [];
  const urls = candidates(query, size);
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
  let result;
  try {
    result = await run(q, mode === "preview" ? 8 : 1);
  } catch (err) {
    res.status(200).json({ ok: false, total: 0, ads: [], tried: [], error: String((err && err.message) || err) });
    return;
  }
  if (mode === "diag") {
    res.status(200).json({ ok: result.ok, tried: result.tried });
    return;
  }
  if (mode === "preview") {
    res.status(200).json({ ok: result.ok, total: result.total, ads: result.ads.map(normalizeAd), error: result.ok ? undefined : "все попытки не удались" });
    return;
  }
  res.status(200).json({ ok: result.ok, total: result.total, error: result.ok ? undefined : "все попытки не удались" });
}
