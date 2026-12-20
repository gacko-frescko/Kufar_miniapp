// api/kufar.js — серверный прокси к публичному search-api Куфара.
// Живёт в репо мини-аппа; Vercel сам поднимает его как /api/kufar.
// CommonJS + global fetch (Node 18+ на Vercel по умолчанию).

const API = "https://api.kufar.by/search-api/v2/search/rendered-paginated";
const HEADERS = {
  "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
  Accept: "application/json",
  "Accept-Language": "ru",
};

async function fetchKufar(query, size) {
  if (typeof fetch !== "function") throw new Error("runtime without fetch");
  const base = { lang: "ru", size: String(size), query: query || " " };
  let res = await fetch(API + "?" + new URLSearchParams(Object.assign({}, base, { sort: "lst.d" })), { headers: HEADERS });
  if (res.status === 400) {
    res = await fetch(API + "?" + new URLSearchParams(base), { headers: HEADERS });
  }
  if (!res.ok) throw new Error("kufar " + res.status);
  return res.json();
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

module.exports = async function handler(req, res) {
  res.setHeader("Cache-Control", "s-maxage=60, stale-while-revalidate=120");
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  const query = (req.query && req.query.q ? String(req.query.q) : "").slice(0, 200);
  const mode = req.query && req.query.mode ? String(req.query.mode) : "count";
  try {
    if (mode === "preview") {
      const data = await fetchKufar(query, 8);
      const ads = (data.ads || data.items || []).map(normalizeAd);
      res.status(200).json({ ok: true, total: Number(data.total || ads.length), ads: ads });
    } else {
      const data = await fetchKufar(query, 1);
      res.status(200).json({ ok: true, total: Number(data.total || 0) });
    }
  } catch (err) {
    res.status(200).json({ ok: false, error: String((err && err.message) || err) });
  }
};
