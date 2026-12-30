"use strict";
// 연결이 없을 때도 화면과 저장된 샘플 결과를 볼 수 있게 한다. 연결되면 항상 새로 받는다.
// 사용자가 입력하거나 올린 내용은 POST로만 오가므로 여기에 남지 않는다.
const CACHE = "lease-review-3";
const FILES = ["manifest.webmanifest", "icon.svg", "icon-192.png", "pretendard-regular.woff2", "pretendard-bold.woff2", "guide-a.webp", "guide-b.webp"].map(path => new URL(path, registration.scope).pathname);
// 로그인해야 받을 수 있는 것은 미리 받지 않고, 한 번 본 뒤에 둔다
const SEEN = ["./", "api/samples", "api/eval"].map(path => new URL(path, registration.scope).pathname);
const RECORDED = new URL("api/recorded/", registration.scope).pathname;

addEventListener("install", event => event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(FILES)).then(() => skipWaiting())));
addEventListener("activate", event => event.waitUntil(caches.keys()
  // 같은 주소를 쓰는 다른 앱의 저장 내용은 건드리지 않는다
  .then(keys => Promise.all(keys.filter(key => key.startsWith("lease-review-") && key !== CACHE).map(key => caches.delete(key))))
  .then(() => clients.claim())));
addEventListener("fetch", event => {
  const {request} = event, url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== location.origin || !(FILES.includes(url.pathname) || SEEN.includes(url.pathname) || url.pathname.startsWith(RECORDED))) return;
  event.respondWith(fetch(request).then(response => {
    if (response.ok && !response.redirected) { const copy = response.clone(); event.waitUntil(caches.open(CACHE).then(cache => cache.put(url.pathname, copy))); }
    return response;
  }).catch(async () => await (await caches.open(CACHE)).match(url.pathname) ?? Response.error()));
});
