// 게이트봇 앱: 화면·데이터는 항상 최신 우선(네트워크), 오프라인이면 마지막으로 받은 것.
// 거래소 실시간 가격(api.gateio.ws)은 캐시하지 않는다.
const CACHE = "gatebot-v1";
const SHELL = ["./", "manifest.webmanifest", "icon-192.png", "icon-512.png", "apple-touch-icon.png", "favicon.png"];
self.addEventListener("install", e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith("gatebot-") && k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim())));
self.addEventListener("fetch", e => {
  if (e.request.method !== "GET") return;
  const url = new URL(e.request.url);
  const own = url.origin === location.origin && url.pathname.startsWith(new URL(self.registration.scope).pathname);
  const raw = url.hostname === "raw.githubusercontent.com";
  const cdn = url.hostname === "cdnjs.cloudflare.com" || url.hostname.endsWith("fonts.googleapis.com") || url.hostname.endsWith("fonts.gstatic.com");
  if (!own && !raw && !cdn) return;
  if (own && url.pathname.includes("/kr/")) return; // 국내주식 페이지는 자체 앱
  const key = (own || raw) ? url.origin + url.pathname : e.request;
  if (cdn) { // 버전 고정 라이브러리·폰트: 캐시 우선
    e.respondWith(caches.match(key).then(hit => hit || fetch(e.request).then(r => {
      if (r.ok || r.type === "opaque") { const c = r.clone(); caches.open(CACHE).then(x => x.put(key, c)); }
      return r;
    })));
    return;
  }
  e.respondWith(fetch(e.request, { cache: "no-store" }).then(r => {
    if (r.ok) { const c = r.clone(); caches.open(CACHE).then(x => x.put(key, c)); }
    return r;
  }).catch(() => caches.match(key).then(hit => hit || caches.match("./"))));
});
