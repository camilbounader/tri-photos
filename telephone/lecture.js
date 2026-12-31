// Lecture des fichiers photo sans tout charger en mémoire : infos de l'appareil (EXIF) et
// grandes images JPEG rangées dans les RAW (NEF Nikon, ARW, CR2, DNG, PEF…).

export const EXT_RAW = new Set(["nef", "nrw", "arw", "cr2", "dng", "pef", "srw", "sr2"]);
export const EXT_IMG = new Set(["jpg", "jpeg", "png", "webp", "heic", "heif"]);
export const extension = nom => (nom.match(/\.([^.]+)$/)?.[1] || "").toLowerCase();
export const racine = nom => nom.replace(/\.[^.]+$/, "");

const BLOC = 1 << 17;
class Lecteur {
  constructor(blob) { this.blob = blob; this.blocs = new Map(); this.taille = blob.size }
  async lire(o, n) {
    if (o < 0 || n < 0 || o + n > this.taille) throw new Error("fichier incomplet");
    const r = new Uint8Array(n);
    for (let b = Math.floor(o / BLOC); b * BLOC < o + n; b++) {
      if (!this.blocs.has(b)) this.blocs.set(b, new Uint8Array(await this.blob.slice(b * BLOC, Math.min(this.taille, (b + 1) * BLOC)).arrayBuffer()));
      const d = b * BLOC, bloc = this.blocs.get(b), de = Math.max(o, d), a = Math.min(o + n, d + bloc.length);
      r.set(bloc.subarray(de - d, a - d), de - o);
    }
    return r;
  }
}

const TAILLES = [0, 1, 1, 2, 4, 8, 1, 1, 2, 4, 8, 4, 8, 4];
async function lireIfd(l, base, pos, le) {
  const n = new DataView((await l.lire(base + pos, 2)).buffer).getUint16(0, le);
  if (n > 500) throw new Error("fichier abîmé");
  const brut = new DataView((await l.lire(base + pos + 2, n * 12)).buffer), tags = new Map();
  for (let i = 0; i < n; i++) {
    const o = i * 12, type = brut.getUint16(o + 2, le), nb = brut.getUint32(o + 4, le), t = TAILLES[type] || 0;
    tags.set(brut.getUint16(o, le), { type, nb, pos: t * nb <= 4 ? pos + 2 + o + 8 : brut.getUint32(o + 8, le) });
  }
  let suivant = 0;
  try { suivant = new DataView((await l.lire(base + pos + 2 + n * 12, 4)).buffer).getUint32(0, le) } catch { /* fin du fichier */ }
  return { tags, suivant };
}
async function valeurs(l, base, t, le, max = 64) {
  if (!t) return null;
  const nb = Math.min(t.nb, max), d = new DataView((await l.lire(base + t.pos, (TAILLES[t.type] || 1) * nb)).buffer);
  if (t.type === 2) return new TextDecoder("latin1").decode(d).replace(/\0.*$/s, "").trim();
  return Array.from({ length: nb }, (_, i) => {
    switch (t.type) {
      case 3: return d.getUint16(i * 2, le);
      case 4: case 13: return d.getUint32(i * 4, le);
      case 5: return d.getUint32(i * 8, le) / (d.getUint32(i * 8 + 4, le) || 1);
      case 9: return d.getInt32(i * 4, le);
      case 10: return d.getInt32(i * 8, le) / (d.getInt32(i * 8 + 4, le) || 1);
      default: return d.getUint8(i);
    }
  });
}

// Dimensions d'un JPEG, et vérification qu'un navigateur saura le lire (pas le format sans perte des RAW)
async function tailleJpeg(l, debut) {
  let o = debut + 2;
  for (let k = 0; k < 200; k++) {
    const e = await l.lire(o, 9);
    if (e[0] !== 0xff) return null;
    const m = e[1];
    if (m === 0xff) { o++; continue }
    if (m >= 0xc0 && m <= 0xcf && m !== 0xc4 && m !== 0xc8 && m !== 0xcc)
      return m <= 0xc2 && e[4] === 8 ? { h: e[5] * 256 + e[6], w: e[7] * 256 + e[8] } : null;
    if (m === 0xda || m === 0xd9) return null;
    o += 2 + e[2] * 256 + e[3];
  }
  return null;
}

const deuxPoints = s => { // « 2026:12:31 10:20:30 », heure de l'appareil
  const m = /^(\d{4}):(\d\d):(\d\d) (\d\d):(\d\d):(\d\d)/.exec(s || "");
  if (!m) return null;
  const d = new Date(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]).getTime();
  return +m[1] > 0 && Number.isFinite(d) ? d : null;
};
export const dateExif = ms => {
  const d = new Date(ms), z = (n, l = 2) => String(n).padStart(l, "0");
  return `${z(d.getFullYear(), 4)}:${z(d.getMonth() + 1)}:${z(d.getDate())} ${z(d.getHours())}:${z(d.getMinutes())}:${z(d.getSeconds())}`;
};

async function lireTiff(l, base, infos, images) {
  const e = await l.lire(base, 8), le = e[0] === 0x49, dv = new DataView(e.buffer);
  if ((e[0] !== 0x49 && e[0] !== 0x4d) || e[0] !== e[1]) throw new Error("format inconnu");
  const aVoir = [dv.getUint32(4, le)], vus = new Set();
  let premier = true;
  while (aVoir.length && vus.size < 20) {
    const pos = aVoir.shift();
    if (!pos || vus.has(pos)) continue;
    vus.add(pos);
    let ifd;
    try { ifd = await lireIfd(l, base, pos, le) } catch (x) { if (premier) throw x; continue }
    const v = (t, max) => valeurs(l, base, ifd.tags.get(t), le, max);
    if (premier) {
      premier = false;
      infos.marque = await v(271) || ""; infos.modele = await v(272) || "";
      infos.orientation = (await v(274))?.[0] || 1;
      const d0 = ifd.tags.get(306);
      if (d0?.type === 2) { infos.date = deuxPoints(await v(306)); if (infos.date) infos.posDates.push(base + d0.pos) }
      const px = (await v(34665))?.[0], pg = (await v(34853))?.[0];
      if (px) try {
        const x = await lireIfd(l, base, px, le), w = t => valeurs(l, base, x.tags.get(t), le);
        for (const t of [36867, 36868]) {
          const s = x.tags.get(t), d = s?.type === 2 ? deuxPoints(await w(t)) : null;
          if (d) { if (t === 36867) infos.date = d; infos.posDates.push(base + s.pos) }
        }
        const sub = await w(37521);
        if (infos.date && /^\d+$/.test(sub || "")) infos.date += Math.round(+("0." + sub) * 1000);
        infos.vitesse = (await w(33434))?.[0] || null; infos.ouverture = (await w(33437))?.[0] || null;
        infos.iso = (await w(34855))?.[0] || null; infos.focale = (await w(37386))?.[0] || null;
        infos.capture = /screenshot/i.test(String.fromCharCode(...([].concat(await w(37510) || [])).filter(c => c > 31 && c < 127)));
      } catch { /* infos de prise de vue illisibles : on garde le reste */ }
      if (pg) try {
        const g = await lireIfd(l, base, pg, le), w = t => valeurs(l, base, g.tags.get(t), le);
        const angle = a => a && a.length === 3 ? a[0] + a[1] / 60 + a[2] / 3600 : null, la = angle(await w(2)), lo = angle(await w(4));
        if (la !== null && lo !== null && (la || lo)) {
          infos.gps = [(await w(1)) === "S" ? -la : la, (await w(3)) === "W" ? -lo : lo];
          const alt = (await w(6))?.[0]; if (alt) infos.gps.push((await w(5))?.[0] === 1 ? -alt : alt);
        }
      } catch { /* pas de lieu */ }
    }
    if (images) {
      for (const p of await v(330) || []) aVoir.push(p);
      if (ifd.suivant) aVoir.push(ifd.suivant);
      const comp = (await v(259))?.[0];
      let o = (await v(513))?.[0], n = (await v(514))?.[0];
      if (!o && (comp === 6 || comp === 7) && ifd.tags.get(273)?.nb === 1) { o = (await v(273))[0]; n = (await v(279))?.[0] }
      if (o && n > 1000 && base + o + n <= l.taille) try {
        const s = await l.lire(base + o, 2), t = s[0] === 0xff && s[1] === 0xd8 ? await tailleJpeg(l, base + o) : null;
        if (t) images.push({ o: base + o, n, ...t });
      } catch { /* aperçu abîmé */ }
    }
  }
}

// Renvoie les infos et, pour un RAW, la liste de ses images JPEG de la plus grande à la plus petite
export async function lireInfos(fichier) {
  const l = new Lecteur(fichier), infos = { date: null, orientation: 1, marque: "", modele: "", iso: null, vitesse: null, ouverture: null, focale: null, gps: null, capture: false, posDates: [] };
  const raw = EXT_RAW.has(extension(fichier.name)), images = [];
  try {
    if (raw) await lireTiff(l, 0, infos, images);
    else {
      const e = await l.lire(0, 2);
      if (e[0] === 0xff && e[1] === 0xd8) {
        let o = 2;
        for (let k = 0; k < 60; k++) {
          const s = await l.lire(o, 10);
          if (s[0] !== 0xff || s[1] === 0xda) break;
          if (s[1] === 0xe1 && String.fromCharCode(...s.slice(4, 8)) === "Exif") { await lireTiff(l, o + 10, infos, null); break }
          o += 2 + s[2] * 256 + s[3];
        }
        const t = await tailleJpeg(l, 0); if (t) { infos.w = t.w; infos.h = t.h }
      }
    }
  } catch (x) { if (raw && !images.length) throw x }
  images.sort((a, b) => b.w * b.h - a.w * a.h);
  if (images[0]) { infos.w = images[0].w; infos.h = images[0].h }
  infos.sansDate = !infos.date;
  if (!infos.date) infos.date = fichier.lastModified;
  if (!(infos.orientation >= 1 && infos.orientation <= 8)) infos.orientation = 1;
  return { infos, images };
}

export const decoupeJpeg = (f, i) => i ? f.slice(i.o, i.o + i.n, "image/jpeg") : f;

// Dessine l'image à l'endroit, réduite à « cote » pixels sur le grand côté (0 = pleine taille)
export async function dessiner(blob, orientation, quarts, cote, largeurConnue, hauteurConnue) {
  const o = { imageOrientation: "none" };
  if (cote && largeurConnue && Math.max(largeurConnue, hauteurConnue) > cote) {
    const f = cote / Math.max(largeurConnue, hauteurConnue);
    o.resizeWidth = Math.max(1, Math.round(largeurConnue * f)); o.resizeHeight = Math.max(1, Math.round(hauteurConnue * f)); o.resizeQuality = "high";
  }
  let bm = await createImageBitmap(blob, o);
  if (cote && Math.max(bm.width, bm.height) > cote) {
    const f = cote / Math.max(bm.width, bm.height), b2 = await createImageBitmap(bm, { resizeWidth: Math.round(bm.width * f), resizeHeight: Math.round(bm.height * f), resizeQuality: "high" });
    bm.close(); bm = b2;
  }
  const w = bm.width, h = bm.height, q = quarts & 3, tourne = (orientation >= 5) !== (q % 2 === 1);
  const c = new OffscreenCanvas(tourne ? h : w, tourne ? w : h), x = c.getContext("2d", { willReadFrequently: cote > 0 && cote <= 1600 });
  x.translate(c.width / 2, c.height / 2); x.rotate(q * Math.PI / 2);
  const m = { 2: [-1, 0, 0, 1], 3: [-1, 0, 0, -1], 4: [1, 0, 0, -1], 5: [0, 1, 1, 0], 6: [0, 1, -1, 0], 7: [0, -1, -1, 0], 8: [0, -1, 1, 0] }[orientation];
  if (m) x.transform(...m, 0, 0);
  x.drawImage(bm, -w / 2, -h / 2); bm.close();
  return c;
}

// ---- Écriture : infos de l'appareil dans les JPEG créés, et date corrigée dans les copies ----
export function ajouterExif(jpeg, p, date) {
  const ascii = s => [...new TextEncoder().encode(s), 0], u16 = v => [v & 255, v >> 8 & 255], u32 = v => [v & 255, v >>> 8 & 255, v >>> 16 & 255, v >>> 24 & 255];
  const frac = (v, d) => [...u32(Math.round(v * d)), ...u32(d)];
  const ifd = (entrees, debut) => { // entrées [tag, type, nombre, octets], triées
    let suite = debut + 2 + entrees.length * 12 + 4; const tete = u16(entrees.length), fin = [];
    for (const [t, type, n, o] of entrees) {
      tete.push(...u16(t), ...u16(type), ...u32(n));
      if (o.length <= 4) tete.push(...o, ...Array(4 - o.length).fill(0));
      else { tete.push(...u32(suite)); const b = o.length % 2 ? [...o, 0] : o; fin.push(...b); suite += b.length }
    }
    return [...tete, 0, 0, 0, 0, ...fin];
  };
  const d = ascii(dateExif(date)), i = p.infos || {}, x = [];
  if (i.vitesse) x.push([33434, 5, 1, i.vitesse < 1 ? [...u32(1000), ...u32(Math.round(1000 / i.vitesse))] : frac(i.vitesse, 1000)]);
  if (i.ouverture) x.push([33437, 5, 1, frac(i.ouverture, 10)]);
  if (i.iso) x.push([34855, 3, 1, u16(Math.min(65535, i.iso))]);
  x.push([36867, 2, 20, d], [36868, 2, 20, d]);
  if (i.focale) x.push([37386, 5, 1, frac(i.focale, 10)]);
  const g = [];
  if (i.gps) {
    const dms = v => { v = Math.abs(v); const a = Math.floor(v), b = Math.floor((v - a) * 60); return [...frac(a, 1), ...frac(b, 1), ...frac(((v - a) * 60 - b) * 60, 1000)] };
    g.push([0, 1, 4, [2, 3, 0, 0]], [1, 2, 2, ascii(i.gps[0] < 0 ? "S" : "N")], [2, 5, 3, dms(i.gps[0])], [3, 2, 2, ascii(i.gps[1] < 0 ? "W" : "E")], [4, 5, 3, dms(i.gps[1])]);
    if (i.gps[2] !== undefined) g.push([5, 1, 1, [i.gps[2] < 0 ? 1 : 0]], [6, 5, 1, frac(Math.abs(i.gps[2]), 100)]);
  }
  const tete0 = (px, pg) => {
    const e = [];
    if (i.marque) { const m = ascii(i.marque); e.push([271, 2, m.length, m]) }
    if (i.modele) { const m = ascii(i.modele); e.push([272, 2, m.length, m]) }
    e.push([274, 3, 1, u16(1)], [306, 2, 20, d], [34665, 4, 1, u32(px)]);
    if (g.length) e.push([34853, 4, 1, u32(pg)]);
    return ifd(e, 8);
  };
  const n0 = tete0(0, 0).length, ex = ifd(x, 8 + n0), pg = 8 + n0 + ex.length;
  const tiff = [0x49, 0x49, 42, 0, 8, 0, 0, 0, ...tete0(8 + n0, pg), ...ex, ...(g.length ? ifd(g, pg) : [])];
  const n = tiff.length + 8;
  // On garde le début du JPEG (deux octets) et on place les infos juste après
  return new Blob([new Uint8Array([0xff, 0xd8, 0xff, 0xe1, n >> 8, n & 255, 0x45, 0x78, 0x69, 0x66, 0, 0, ...tiff]), jpeg.slice(2)], { type: "image/jpeg" });
}

// Copie d'un original avec la bonne date : seuls les caractères de la date changent, l'image est intacte
export function corrigerDates(fichier, positions, date) {
  if (!positions?.length) return fichier;
  const t = new TextEncoder().encode(dateExif(date)), m = []; let o = 0;
  for (const p of [...new Set(positions)].sort((a, b) => a - b)) { m.push(fichier.slice(o, p), t); o = p + t.length }
  return new Blob([...m, fichier.slice(o)], { type: fichier.type });
}
