// Garde toute l'appli sur le téléphone. Liste écrite par « python3 outils/version_telephone.py » : à relancer après chaque changement.
const FICHIERS = {
 "analyse.js": "e688b1702cb9b8c7",
 "app.js": "fb52542b1be2f5fe",
 "base.js": "b6e5fe407593bffe",
 "google.js": "31a5ef1b58ff1715",
 "ia.js": "6c2165c0c843449b",
 "icone-192.png": "0078a1523926f7bf",
 "icone-512.png": "4d8e3b6f9bdc4b9c",
 "index.html": "ccb4a596052f718f",
 "lecture.js": "ab79c6c195b78fde",
 "manifest.webmanifest": "3d72aca8e778905f",
 "mesures.js": "0b85ecf5db949c0f",
 "modeles/realesr-general-x4v3.onnx": "3fffb7c98cffcb47",
 "ort/ort-wasm-simd-threaded.asyncify.mjs": "59cf781530e1a16d",
 "ort/ort-wasm-simd-threaded.asyncify.wasm": "ca319e9539cd0f1e",
 "ort/ort.webgpu.min.mjs": "329cd956772397a1",
 "retouche.js": "a85af6dc86aadae6",
 "style.css": "fb354f11aa96a411",
 "tri.js": "98baabf389f79c56",
 "zip.js": "710ff9d9d557f460"
};
const CACHE = "tri-photos-telephone", cle = f => new URL(f + "?v=" + FICHIERS[f], self.registration.scope).href;

self.addEventListener("install", e => e.waitUntil((async () => {
  const c = await caches.open(CACHE), noms = Object.keys(FICHIERS); let fait = 0;
  for (const f of noms) {
    if (!await c.match(cle(f))) {
      const r = await fetch(new URL(f, self.registration.scope), { cache: "no-cache" }); if (!r.ok) throw new Error(f + " : " + r.status);
      const o = await r.arrayBuffer(), h = [...new Uint8Array(await crypto.subtle.digest("SHA-256", o))].map(b => b.toString(16).padStart(2, "0")).join("").slice(0, 16);
      if (h !== FICHIERS[f]) throw new Error(f + " : version différente, on réessaiera"); // mise en ligne en cours
      await c.put(cle(f), new Response(o, { headers: { "Content-Type": r.headers.get("Content-Type") || "" } }));
    }
    fait++; for (const p of await self.clients.matchAll({ includeUncontrolled: true })) p.postMessage({ fait, total: noms.length });
  }
  if (!self.registration.active) await self.skipWaiting(); // première installation seulement : jamais de changement de version en plein tri
})()));
self.addEventListener("activate", e => e.waitUntil((async () => {
  const c = await caches.open(CACHE), utiles = new Set(Object.keys(FICHIERS).map(cle));
  for (const r of await c.keys()) if (!utiles.has(r.url)) await c.delete(r);
  await self.clients.claim();
})()));
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url), portee = new URL(self.registration.scope);
  if (e.request.method !== "GET" || u.origin !== portee.origin || !u.pathname.startsWith(portee.pathname)) return;
  const f = u.pathname.slice(portee.pathname.length) || "index.html"; if (!(f in FICHIERS)) return;
  e.respondWith((async () => {
    const r = await (await caches.open(CACHE)).match(cle(f)) || await fetch(e.request), h = new Headers(r.headers);
    // Isolation demandée par le navigateur pour que l'IA utilise plusieurs cœurs du processeur
    h.set("Cross-Origin-Opener-Policy", "same-origin"); h.set("Cross-Origin-Embedder-Policy", "require-corp"); h.set("Cross-Origin-Resource-Policy", "same-origin");
    return new Response(r.body, { status: r.status, headers: h });
  })());
});
