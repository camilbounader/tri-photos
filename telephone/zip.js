// Lecture d'une archive .zip sans la décompresser : chaque photo n'est lue que quand on en a besoin.
// Sert aux albums téléchargés depuis Google Photos (« Tout télécharger » ou Takeout).
const vueDe = async (b, o, n) => new DataView(await b.slice(o, o + n).arrayBuffer());
const long = (v, o) => Number(v.getBigUint64(o, true));
const abimee = nom => new Error(`${nom} n'est pas une archive .zip complète. Attends la fin du téléchargement, ou télécharge-la à nouveau.`);

export async function ouvrirZip(f) {
  const z = Math.min(f.size, 65557 + 20), fin = await vueDe(f, f.size - z, z);
  let p = z - 22; while (p >= 0 && fin.getUint32(p, true) !== 0x06054b50) p--;
  if (p < 0) throw abimee(f.name);
  let nb = fin.getUint16(p + 10, true), poids = fin.getUint32(p + 12, true), debut = fin.getUint32(p + 16, true);
  if (p >= 20 && fin.getUint32(p - 20, true) === 0x07064b50) { // plus de 4 Go ou de 65 535 fichiers
    const g = await vueDe(f, long(fin, p - 12), 56); if (g.byteLength < 56 || g.getUint32(0, true) !== 0x06064b50) throw abimee(f.name);
    nb = long(g, 32); poids = long(g, 40); debut = long(g, 48);
  }
  if (debut + poids > f.size) throw abimee(f.name);
  const d = await vueDe(f, debut, poids), r = []; let o = 0;
  for (let i = 0; i < nb; i++) {
    if (o + 46 > d.byteLength || d.getUint32(o, true) !== 0x02014b50) throw abimee(f.name);
    const bits = d.getUint16(o + 8, true), methode = d.getUint16(o + 10, true), h = d.getUint16(o + 12, true), j = d.getUint16(o + 14, true);
    const ln = d.getUint16(o + 28, true), lx = d.getUint16(o + 30, true), lc = d.getUint16(o + 32, true);
    let serre = d.getUint32(o + 20, true), size = d.getUint32(o + 24, true), pos = d.getUint32(o + 42, true);
    const complet = new TextDecoder(bits & 0x800 ? "utf-8" : "latin1").decode(new Uint8Array(d.buffer, o + 46, ln));
    for (let x = o + 46 + ln, fx = x + lx; x + 4 <= fx; x += 4 + d.getUint16(x + 2, true)) if (d.getUint16(x, true) === 1) {
      let y = x + 4; if (size === 0xffffffff) { size = long(d, y); y += 8 } if (serre === 0xffffffff) { serre = long(d, y); y += 8 } if (pos === 0xffffffff) pos = long(d, y);
    }
    o += 46 + ln + lx + lc;
    if (complet.endsWith("/")) continue;
    const c = complet.lastIndexOf("/") + 1, nom = complet.slice(c), lastModified = new Date((j >> 9) + 1980, (j >> 5 & 15) - 1, j & 31, h >> 11, h >> 5 & 63, (h & 31) * 2).getTime();
    r.push({ nom, chemin: complet.slice(0, c), f: { size, lastModified, getFile: async () => {
      if (bits & 1 || (methode !== 0 && methode !== 8)) throw new Error(`${nom} ne peut pas être lu dans l'archive`);
      const l = await vueDe(f, pos, 30); if (l.byteLength < 30 || l.getUint32(0, true) !== 0x04034b50) throw abimee(f.name);
      const a = pos + 30 + l.getUint16(26, true) + l.getUint16(28, true); let b = f.slice(a, a + serre);
      if (methode === 8) b = await new Response(b.stream().pipeThrough(new DecompressionStream("deflate-raw"))).blob();
      if (b.size !== size) throw abimee(f.name);
      return new File([b], nom, { lastModified });
    } } });
  }
  return r;
}

// Plusieurs archives d'un même album. Deux photos différentes du même nom sont gardées toutes les deux.
export async function ouvrirZips(fs) {
  const vus = new Map(), r = [];
  for (const f of fs) for (const e of await ouvrirZip(f)) {
    const k = e.chemin + e.nom; if (vus.get(k) === e.f.size) continue;
    if (vus.has(k)) e.chemin = f.name + "/" + e.chemin; else vus.set(k, e.f.size);
    r.push(e);
  }
  return r;
}
