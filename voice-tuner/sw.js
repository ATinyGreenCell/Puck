/* The tuner's service worker has one job: to hand the page its own files with the two headers that make it
   "cross-origin isolated", on hosts that can't send them (GitHub Pages, a plain file server). Isolated, the
   speech model may use more than one thread, which is twice as fast. It keeps nothing and changes nothing else. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.cache === "only-if-cached" && request.mode !== "same-origin") return;
  event.respondWith(fetch(request).then((response) => {
    if (response.status === 0) return response;          // another host's, unreadable: as it is
    const headers = new Headers(response.headers);
    headers.set("Cross-Origin-Opener-Policy", "same-origin");
    headers.set("Cross-Origin-Embedder-Policy", "require-corp");
    headers.set("Cross-Origin-Resource-Policy", "cross-origin");
    return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
  }));
});
