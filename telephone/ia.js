// Amélioration par IA sur le téléphone, hors connexion : Real-ESRGAN « general x4 v3 » (licence BSD-3), comme sur le PC
import * as ort from "./ort/ort.webgpu.min.mjs";
import { gris, nettete, activite, grain, reduire, flouter } from "./mesures.js";

ort.env.wasm.wasmPaths = new URL("./ort/", import.meta.url).href;
ort.env.wasm.numThreads = self.crossOriginIsolated ? Math.min(4, Math.max(1, (navigator.hardwareConcurrency || 4) - 2)) : 1;
ort.env.logLevel = "error";
const TUILE = 192, MARGE = 16, COEUR = TUILE - 2 * MARGE;
let session, moteur, arret = 0;
async function preparer() {
  if (session) return;
  const m = new Uint8Array(await (await fetch(new URL("./modeles/realesr-general-x4v3.onnx", import.meta.url))).arrayBuffer());
  // Tuile d'essai : si la puce graphique est trop lente, bloquée ou donne une image fausse, on passe au processeur
  const T = TUILE * TUILE, essai = async ep => {
    const s = await ort.InferenceSession.create(m, { executionProviders: [ep] }), e = Float32Array.from({ length: 3 * T }, (_, i) => .2 + .6 * (i % TUILE) / TUILE);
    const { y } = await s.run({ x: new ort.Tensor("float32", e, [1, 3, TUILE, TUILE]) }); let d = 0;
    for (let i = 0; i < y.data.length; i += 97) d = Math.max(d, Math.abs(y.data[i] - (.2 + .6 * (i % (4 * TUILE)) / (4 * TUILE))));
    if (!(d < .15)) throw new Error("résultat faux"); return s;
  };
  try { if (!await navigator.gpu?.requestAdapter()) throw 0; session = await Promise.race([essai("webgpu"), new Promise((_, ko) => setTimeout(ko, 15000))]); moteur = "puce graphique" }
  catch { session = await essai("wasm"); moteur = "processeur" }
}
const lire = c => c.getContext("2d", { willReadFrequently: true });
const bilineaire = (s, w, h, W, H) => (x, y) => {
  const a = Math.min(w - 1, Math.max(0, (x + .5) * w / W - .5)), b = Math.min(h - 1, Math.max(0, (y + .5) * h / H - .5)), i = Math.floor(a), j = Math.floor(b), u = a - i, v = b - j, i1 = Math.min(w - 1, i + 1), j1 = Math.min(h - 1, j + 1);
  return (s[j * w + i] * (1 - u) + s[j * w + i1] * u) * (1 - v) + (s[j1 * w + i] * (1 - u) + s[j1 * w + i1] * u) * v;
};

onmessage = async ({ data: d }) => {
  if (d.arret) { arret = d.arret; return }
  try {
    const { n, image, W, H } = d, dessine = (w, h) => { const c = new OffscreenCanvas(w, h), x = lire(c); x.imageSmoothingQuality = "high"; x.drawImage(image, 0, 0, w, h); return x.getImageData(0, 0, w, h) };
    const agr = W / image.width, base = dessine(W, H), g = gris(base.data, W, H), act = activite(g, W, H), gr = grain(act, W, H);
    const k = Math.min(1, 1200 / Math.max(W, H)), wa = Math.round(W * k), ha = Math.round(H * k), borne = v => Math.min(1, Math.max(0, v));
    const flou = borne((23 - nettete(k < 1 ? reduire(g, W, H, wa, ha) : g, wa, ha)) / 7), bruit = borne((gr - 2.3) / 3.5), ag = borne((agr - 1.05) / .6);
    const raisons = [["grain", bruit], ["léger flou", flou], ["agrandissement", ag]].filter(x => x[1] > .15).map(x => x[0]), besoin = Math.max(flou, bruit, ag);
    postMessage({ n, etape: "Préparation de l'IA…" }); await preparer();
    // L'IA repart d'une image deux fois plus petite (le grain et le flou y ont presque disparu) et recrée le détail
    const e = agr > 1.05 && !raisons.includes("léger flou") && moteur === "puce graphique" ? 1 : 2, w = Math.ceil(W / e), h = Math.ceil(H / e), pt = dessine(w, h).data;
    const sortie = new ImageData(W, H), s = sortie.data, nx = Math.ceil(w / COEUR), ny = Math.ceil(h / COEUR), ent = new Float32Array(3 * TUILE * TUILE), S = TUILE * 4, r = 4 / e, debut = performance.now();
    const pli = (v, m) => { while (v < 0 || v >= m) v = v < 0 ? -v : 2 * m - 2 - v; return v };
    for (let t = 0; t < nx * ny; t++) {
      if (arret === n) { postMessage({ n, annule: true }); return }
      const x0 = (t % nx) * COEUR - MARGE, y0 = Math.floor(t / nx) * COEUR - MARGE;
      for (let y = 0; y < TUILE; y++) for (let x = 0; x < TUILE; x++) { const i = (pli(y0 + y, h) * w + pli(x0 + x, w)) * 4, o = y * TUILE + x; for (let c = 0; c < 3; c++) ent[c * TUILE * TUILE + o] = pt[i + c] / 255 }
      const { y: res } = await session.run({ x: new ort.Tensor("float32", ent, [1, 3, TUILE, TUILE]) }), v = res.data;
      const X0 = (x0 + MARGE) * e, Y0 = (y0 + MARGE) * e, X1 = Math.min(W, X0 + COEUR * e), Y1 = Math.min(H, Y0 + COEUR * e);
      for (let y = Y0; y < Y1; y++) for (let x = X0; x < X1; x++) {
        const o = (y * W + x) * 4, a = (MARGE * e + x - X0) * r, b = (MARGE * e + y - Y0) * r;
        for (let c = 0; c < 3; c++) { let q = 0; for (let j = 0; j < r; j++) for (let i = 0; i < r; i++) q += v[c * S * S + (b + j) * S + a + i]; s[o + c] = Math.round(q / (r * r) * 255) }
        s[o + 3] = 255;
      }
      res.dispose?.();
      postMessage({ n, fait: t + 1, total: nx * ny, reste: (performance.now() - debut) / (t + 1) * (nx * ny - t - 1) / 1000, moteur });
      await new Promise(z => setTimeout(z)); // laisse arriver une annulation
    }
    // Couleurs d'origine conservées, et textures laissées telles quelles quand il n'y a que du grain
    const pw = Math.max(2, Math.round(W / 8)), ph = Math.max(2, Math.round(H / 8)), ecart = [0, 1, 2].map(c => {
      const q = new Float32Array(W * H); for (let i = 0; i < q.length; i++) q[i] = base.data[i * 4 + c] - s[i * 4 + c];
      return bilineaire(flouter(reduire(q, W, H, pw, ph), pw, ph, 1.5), pw, ph, W, H);
    });
    const seul = raisons.length === 1 && raisons[0] === "grain", lisse = seul ? bilineaire(flouter(reduire(act, W, H, pw, ph), pw, ph, 1), pw, ph, W, H) : null;
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) { const o = (y * W + x) * 4; for (let c = 0; c < 3; c++) s[o + c] += ecart[c](x, y); if (lisse) s[o + 3] = 255 * Math.min(1, Math.max(.25, 2.5 * gr / (lisse(x, y) + 1e-3))) }
    const versImage = i => createImageBitmap(i), bi = await versImage(sortie), bb = await versImage(base);
    postMessage({ n, fini: true, ia: bi, base: bb, raisons, moteur, force: raisons.length ? Math.min(1, .7 * (.5 + .7 * besoin)) : .4, secondes: (performance.now() - debut) / 1000 }, [bi, bb]);
  } catch (x) { postMessage({ n: d.n, erreur: String(x.message || x) }) }
};
