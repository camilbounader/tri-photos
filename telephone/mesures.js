// Mesures d'une photo réduite à 1200 px : mêmes formules que l'appli PC (analyse.py)

export function gris(px, w, h) {
  const g = new Float32Array(w * h);
  for (let i = 0, j = 0; i < g.length; i++, j += 4) g[i] = (0.299 * px[j] + 0.587 * px[j + 1] + 0.114 * px[j + 2]) / 255;
  return g;
}
export function flouter(s, w, h, sigma) {
  const r = Math.max(1, Math.round(sigma * 4)), k = new Float32Array(2 * r + 1); let t = 0;
  for (let i = -r; i <= r; i++) t += k[i + r] = Math.exp(-i * i / (2 * sigma * sigma));
  for (let i = 0; i < k.length; i++) k[i] /= t;
  const a = new Float32Array(w * h), b = new Float32Array(w * h), miroir = (v, n) => { while (v < 0 || v >= n) v = v < 0 ? -v : 2 * n - 2 - v; return v };
  for (let y = 0; y < h; y++) for (let x = 0, o = y * w; x < w; x++) {
    let v = 0;
    if (x >= r && x < w - r) for (let i = -r; i <= r; i++) v += k[i + r] * s[o + x + i];
    else for (let i = -r; i <= r; i++) v += k[i + r] * s[o + (w > 1 ? miroir(x + i, w) : 0)];
    a[o + x] = v;
  }
  for (let y = 0; y < h; y++) {
    const o = y * w;
    for (let i = -r; i <= r; i++) { const p = (h > 1 ? miroir(y + i, h) : 0) * w, c = k[i + r]; for (let x = 0; x < w; x++) b[o + x] += c * a[p + x] }
  }
  return b;
}
const centile = (t, p) => { // t : Float32Array triée
  if (!t.length) return 0;
  const i = (t.length - 1) * p / 100, a = Math.floor(i); return t[a] + (t[Math.min(a + 1, t.length - 1)] - t[a]) * (i - a);
};

// ~25-35 = net, ~19 = léger flou, <16 = flou (voir l'explication dans analyse.py)
export function nettete(g0, w, h) {
  const g = flouter(g0, w, h, 0.7), res = [];
  for (const [d, e] of [[1, w], [w, 1]]) { // sens de la pente, sens perpendiculaire
    const pentes = [], rapports = [], horiz = d === 1;
    for (let y = 1; y < h - 1; y++) for (let x = 1; x < w - 1; x++) {
      const i = y * w + x;
      let mn = 9, mx = -9;
      const c = horiz ? x : y, n = horiz ? w : h;
      for (let k = Math.max(-4, -c), f = Math.min(4, n - 1 - c); k <= f; k++) { const v = g[i + k * d]; if (v < mn) mn = v; if (v > mx) mx = v }
      const ht = mx - mn;
      if (ht <= 0.05) continue;
      const p = Math.abs(g[i + d - e] + 2 * g[i + d] + g[i + d + e] - g[i - d - e] - 2 * g[i - d] - g[i - d + e]) / 8;
      pentes.push(p); rapports.push(p / (ht + 1e-4));
    }
    if (pentes.length < 200) { res.push([0, 0]); continue }
    const tri = Float32Array.from(pentes).sort(), s = centile(tri, 97);
    res.push([centile(Float32Array.from(rapports.filter((_, i) => pentes[i] >= s)).sort(), 50) * 100, centile(tri, 99)]);
  }
  const [[sx, fx], [sy, fy]] = res;
  if (!fx && !fy) return 0;
  if (fx >= 0.35 * fy && fy >= 0.35 * fx) return Math.min(sx, sy);
  return fx > fy ? sx : sy;
}

// Réduction par moyenne de surface (comme INTER_AREA)
export function reduire(s, w, h, W, H) {
  const poids = (n, N) => Array.from({ length: N }, (_, i) => {
    const a = i * n / N, b = (i + 1) * n / N, l = [];
    for (let k = Math.floor(a); k < Math.min(n, Math.ceil(b - 1e-9)); k++) l.push([k, Math.min(b, k + 1) - Math.max(a, k)]);
    return l;
  }), px = poids(w, W), py = poids(h, H), a = new Float32Array(W * h), r = new Float32Array(W * H), f = W * H / (w * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < W; x++) { let v = 0; for (const [k, p] of px[x]) v += p * s[y * w + k]; a[y * W + x] = v }
  for (let y = 0; y < H; y++) for (const [k, p] of py[y]) for (let x = 0; x < W; x++) r[y * W + x] += p * a[k * W + x] * f;
  return r;
}
const normer = v => { let n = 0; for (const x of v) n += x * x; n = Math.sqrt(n) + 1e-6; return v.map(x => x / n) };

function empreinteVisuelle(g, w, h) {
  const p = reduire(g, w, h, 32, 32), d = [];
  for (let u = 0; u < 8; u++) for (let v = 0; v < 8; v++) {
    let s = 0;
    for (let y = 0; y < 32; y++) for (let x = 0; x < 32; x++) s += p[y * 32 + x] * Math.cos((2 * y + 1) * u * Math.PI / 64) * Math.cos((2 * x + 1) * v * Math.PI / 64);
    d.push(s * (u ? 1 : Math.SQRT1_2) * (v ? 1 : Math.SQRT1_2));
  }
  const t = [...d].sort((a, b) => a - b), m = (t[31] + t[32]) / 2;
  return d.map(x => x > m ? 1 : 0);
}
function couleurs(px) {
  let n = 0, a = 0, a2 = 0, b = 0, b2 = 0;
  for (let i = 0; i < px.length; i += 16) { const rg = px[i] - px[i + 1], yb = 0.5 * (px[i] + px[i + 1]) - px[i + 2]; n++; a += rg; a2 += rg * rg; b += yb; b2 += yb * yb }
  a /= n; b /= n;
  return Math.sqrt(Math.max(0, a2 / n - a * a + b2 / n - b * b)) + 0.3 * Math.sqrt(a * a + b * b);
}
function empreinteSimple(px, g, w, h) {
  const hist = new Float32Array(192); let n = 0;
  for (let i = 0; i < px.length; i += 8) {
    const r = px[i], v = px[i + 1], b = px[i + 2], mx = Math.max(r, v, b), d = mx - Math.min(r, v, b);
    let t = d ? (mx === r ? (v - b) / d : mx === v ? 2 + (b - r) / d : 4 + (r - v) / d) : 0; if (t < 0) t += 6;
    hist[Math.min(11, Math.floor(t * 2)) * 16 + Math.min(3, mx ? Math.floor(d / mx * 255 / 64) : 0) * 4 + (mx >> 6)]++; n++;
  }
  const p = reduire(g, w, h, 12, 12); let m = 0, e = 0;
  for (const x of p) m += x / 144; for (const x of p) e += (x - m) ** 2 / 144; e = Math.sqrt(e) + 1e-6;
  return normer(Float32Array.from([...Array.from(hist, x => Math.sqrt(x / n)), ...Array.from(p, x => (x - m) / e * 0.08)]));
}

export function mesurer({ data: px, width: w, height: h }) {
  const g = gris(px, w, h), n = g.length; let s = 0, s2 = 0, blanc = 0, noir = 0, unis = 0, lg = 0;
  const hist = new Uint32Array(256);
  for (let i = 0; i < n; i++) {
    const v = g[i]; s += v; s2 += v * v; const o = Math.round(v * 255); hist[o]++; if (o >= 250) blanc++; if (o <= 5) noir++;
    if (i > w && Math.abs(v - g[i - 1]) < 1e-6 && Math.abs(v - g[i - w]) < 1e-6) unis++;
    const j = i * 4, L = c => c <= 10.3 ? c / 3294.6 : ((c / 255 + .055) / 1.055) ** 2.4;
    if (i % 16 === 0) lg += Math.log(0.2126 * L(px[j]) + 0.7152 * L(px[j + 1]) + 0.0722 * L(px[j + 2]) + 1e-4);
  }
  let p99 = 255, c = 0; for (; p99 > 0; p99--) { c += hist[p99]; if (c >= n * 0.01) break }
  const lum = s / n, cop = reduire(g, w, h, 48, 48); let mc = 0; for (const x of cop) mc += x / cop.length;
  return {
    nettete: nettete(g, w, h), luminosite: lum, contraste: Math.sqrt(Math.max(0, s2 / n - lum * lum)), p99: p99 / 255, part_blanc: blanc / n, part_noir: noir / n,
    couleurs: couleurs(px), phash: empreinteVisuelle(g, w, h), simple: empreinteSimple(px, g, w, h), copie: normer(cop.map(x => x - mc)),
    unis: unis / n, cle: Math.exp(lg / Math.ceil(n / 16)),
  };
}

// Écart-type du grain dans les zones lisses (0-255), et activité en chaque point (amelioration.py)
export function activite(g, w, h) {
  const r = new Float32Array(w * h), f = Math.sqrt(Math.PI / 2) / 6 * 255;
  for (let y = 1; y < h - 1; y++) for (let x = 1; x < w - 1; x++) {
    const i = y * w + x;
    r[i] = Math.abs(g[i - w - 1] + g[i - w + 1] + g[i + w - 1] + g[i + w + 1] - 2 * (g[i - w] + g[i + w] + g[i - 1] + g[i + 1]) + 4 * g[i]) * f;
  }
  return r;
}
export function grain(act, w, h) {
  const b = [];
  for (let y = 1; y + 16 < h; y += 16) for (let x = 1; x + 16 < w; x += 16) {
    let s = 0; for (let j = 0; j < 16; j++) for (let i = 0; i < 16; i++) s += act[(y + j) * w + x + i];
    b.push(s / 256);
  }
  return b.length < 16 ? 0 : centile(Float32Array.from(b).sort(), 5);
}
