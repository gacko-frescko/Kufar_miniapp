// Серверный прокси к публичному search-api Куфара.
// Перебирает несколько вариантов запроса, пока один не ответит 200,
// и отдаёт мини-аппу нормализованные total/ads плюс отчёт по попыткам.
const HEADERS = {
  "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
  Accept: "application/json",
  "Accept-Language": "ru",
  Origin: "https://www.kufar.by",
  Referer: "https://www.kufar.by/",
};

function candidates(query, size) {
  const base = { lang: "ru", size: String(size), query: query || " " };
  const hosts = [
    "https://api.kufar.by/search-api/v2/search/rendered-paginated",
    "https://api.kufar.by/search-api/v2/search/rendered-paginated",
    "https://www.kufar.by/l/api/search-api/v2/search/rendered-paginated",
  ];
  const variants = [
    Object.assign({}, base, { sort: "lst.d" }),
    Object.assign({}, base),
    Object.assign({}, base, { sort: "lst.d", cursor: "*" }),
  ];
  const out = [];
  hosts.forEach(function (host, hi) {
    variants.forEach(function (params, vi) {
      if (hi === 2 && vi === 2) return;
      out.push({ url: host + "?" + new URLSearchParams(params), params: params });
    });
  });
  return out;
}

async function tryFetch(url) {
  const res = await fetch(url, { headers: HEADERS });
  if (!res.ok) return { status: res.status, error: "HTTP " + res.status };
  const data = await res.json();
  const ads = data.ads || data.items || [];
  const total = Number(data.total != null ? data.total : (data.pagination && data.pagination.total != null ? data.pagination.total : ads.length));
  if (!isFinite(total)) return { status: res.status, error: "нет total в ответе" };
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
  for (const c of candidates(query, size)) {
    try {
      const r = await tryFetch(c.url);
      tried.push({ url: c.url, status: r.status, total: r.total, error: r.error });
      if (r.status === 200) return { ok: true, total: r.total, ads: r.ads, tried: tried };
    } catch (err) {
      tried.push({ url: c.url, status: 0, error: String((err && err.message) || err) });
    }
  }
  return { ok: false, total: 0, ads: [], tried: tried };
}

module.exports = async function handler(req, res) {
  res.setHeader("Cache-Control", "s-maxage=60, stale-while-revalidate=120");
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  const q = (req.query && req.query.q ? String(req.query.q) : "").slice(0, 200);
  const mode = req.query && req.query.mode ? String(req.query.mode) : "count";
  const result = await run(q, mode === "preview" ? 8 : 1);
  if (mode === "diag") {
    res.status(200).json({ ok: result.ok, tried: result.tried });
    return;
  }
  if (mode === "preview") {
    res.status(200).json({ ok: result.ok, total: result.total, ads: result.ads.map(normalizeAd), error: result.ok ? undefined : "все попытки не удались" });
    return;
  }
  res.status(200).json({ ok: result.ok, total: result.total, error: result.ok ? undefined : "все попытки не удались" });
};
