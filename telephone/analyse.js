// Analyse d'une photo, en arrière-plan (plusieurs à la fois)
import { lireInfos, dessiner, decoupeJpeg } from "./lecture.js";
import { mesurer } from "./mesures.js";

export async function choisirImage(raw, jpg, coteMin) {
  // Plus petite image assez grande pour l'usage (coteMin), ou la plus grande (0)
  let r = null, infos = null, images = [];
  if (raw) try { ({ infos, images } = await lireInfos(raw)) } catch (e) { if (!jpg) throw e }
  if (images.length) r = (coteMin && images.findLast(i => Math.max(i.w, i.h) >= coteMin)) || images[0];
  if (jpg) {
    const j = await lireInfos(jpg);
    if (!r || (r.w * r.h < j.infos.w * j.infos.h && (!coteMin || Math.max(r.w, r.h) < coteMin)))
      return { blob: jpg, infos: infos || j.infos, orientation: j.infos.orientation, w: j.infos.w, h: j.infos.h, infosJpg: j.infos };
    return { blob: decoupeJpeg(raw, r), infos, orientation: infos.orientation, w: r.w, h: r.h, infosJpg: j.infos };
  }
  if (!r) throw new Error("aucune image lisible dans ce RAW");
  return { blob: decoupeJpeg(raw, r), infos, orientation: infos.orientation, w: r.w, h: r.h };
}

if (typeof document === "undefined") onmessage = async ({ data: d }) => {
  try {
    const raw = d.raw && (d.raw.getFile ? await d.raw.getFile() : d.raw), jpg = d.jpg && (d.jpg.getFile ? await d.jpg.getFile() : d.jpg);
    const s = await choisirImage(raw, jpg, 1200), c = await dessiner(s.blob, s.orientation, 0, 1200, s.w, s.h);
    const m = mesurer(c.getContext("2d").getImageData(0, 0, c.width, c.height));
    const f = Math.min(1, 480 / Math.max(c.width, c.height)), v = new OffscreenCanvas(Math.round(c.width * f), Math.round(c.height * f)), x = v.getContext("2d");
    x.imageSmoothingQuality = "high"; x.drawImage(c, 0, 0, v.width, v.height);
    const mini = await v.convertToBlob({ type: "image/jpeg", quality: 0.82 }), { posDates, ...infos } = s.infos;
    const f0 = raw || jpg, z = f0.size, bouts = new Blob([f0.slice(0, 65536), f0.slice(z >> 1, (z >> 1) + 65536), f0.slice(Math.max(0, z - 65536)), String(z)]);
    const empreinte = [...new Uint8Array(await crypto.subtle.digest("SHA-256", await bouts.arrayBuffer()))].map(b => b.toString(16).padStart(2, "0")).join("");
    postMessage({ n: d.n, r: { empreinte, infos, m, w: c.width, h: c.height, pixels: (s.infos.w || s.w || c.width) * (s.infos.h || s.h || c.height),
      poids: (raw || jpg).size, poidsRaw: raw?.size, poidsJpg: jpg?.size, modifRaw: raw?.lastModified, modifJpg: jpg?.lastModified }, mini });
  } catch (e) { postMessage({ n: d.n, erreur: String(e.message || e) }) }
};
