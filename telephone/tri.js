// Diagnostic, regroupement et sélection : mêmes règles que l'appli PC sans son IA (analyse.py)
export const REGLAGES = { seuil_nettete: 16.5, seuil_noire: 0.025, cramee_apercu: 0.03, cramee_jpeg: 0.25, ecart_serie_s: 90, distance: 22, ecart_moment_min: 45, part: 0.10, min: 10, diversite: 0.6 };
const BASE = 0.70, DOUBLON = 0.92, SERIE = 0.985;
const prod = (a, b) => { let s = 0; for (let i = 0; i < a.length; i++) s += a[i] * b[i]; return s };
const RE_CAPTURE = /screen[ _-]?shot|capture[ _+-]*(d[ _'’]?)?[ _]?[ée]cran|bildschirmfoto/i;
const nb = (x, n = 1) => x.toFixed(n).replace(".", ",");
const pc = x => Math.round(x * 100) + " %";
const mpx = p => p.pixels / 1e6;

function copies(photos) {
  const q = p => [+!!p.raw, +!!p.infos.marque, p.pixels, p.poids], ordre = [...photos].sort((a, b) => { const x = q(a), y = q(b); for (let i = 0; i < 4; i++) if (x[i] !== y[i]) return y[i] - x[i]; return 0 }), vues = new Set();
  for (const a of ordre) {
    if (vues.has(a)) continue; vues.add(a);
    for (const b of ordre) {
      if (vues.has(b)) continue;
      // Deux vues d'une rafale se ressemblent autant que deux copies : il faut une vraie différence de fichier
      const identique = !!a.empreinte && a.empreinte === b.empreinte, reduite = b.pixels < 0.9 * a.pixels, sansOrigine = a.infos.marque && !b.infos.marque && b.pixels <= 1.05 * a.pixels;
      if (!reduite && !sansOrigine && !identique) continue;
      if (Math.abs(Math.log(a.w / a.h / (b.w / b.h))) > 0.02 || prod(a.m.copie, b.m.copie) <= 0.995) continue;
      vues.add(b); b.copieDe = a.id;
      b.copieRaison = identique ? "même fichier" : reduite ? `${nb(mpx(b))} Mpx au lieu de ${nb(mpx(a))}` : "réenregistrée, sans les infos de l'appareil";
    }
  }
}

function diagnostiquer(p) {
  const r = [], b = [], m = p.m, c = REGLAGES;
  if (m.luminosite < c.seuil_noire && m.p99 < 0.10) r.push(["noire", `Photo quasiment noire (luminosité ${pc(m.luminosite)}).`]);
  else {
    if (m.luminosite < 0.15) b.push(p.raw ? "sombre, rattrapable" : "sombre");
    if (m.nettete < c.seuil_nettete) r.push(["floue", `Floue : netteté ${nb(m.nettete)} (en dessous de ${nb(c.seuil_nettete)}). Vérifie en zoomant.`]);
    else if (m.nettete < c.seuil_nettete + 3) b.push("légèrement floue");
  }
  if (m.part_blanc > c.cramee_apercu) {
    // Le capteur n'est pas relu sur le téléphone : une photo RAW très claire n'est jamais proposée à la suppression
    if (p.raw) b.push(m.part_blanc > c.cramee_jpeg ? "très claire, à vérifier" : "hautes lumières, sans doute rattrapables sur le PC");
    else if (m.part_blanc > c.cramee_jpeg) r.push(["cramée", `${pc(m.part_blanc)} de l'image est blanche et il n'y a pas de RAW pour la récupérer.`]);
    else b.push("hautes lumières perdues");
  }
  if (p.infos.capture || RE_CAPTURE.test(p.nom)) r.push(["capture d'écran", "Capture d'écran."]);
  else if (!p.raw && !p.infos.marque && Math.max(p.w, p.h) / Math.min(p.w, p.h) >= 1.7 && m.unis > 0.45) b.push("peut-être une capture d'écran");
  if (p.copieDe) r.push(["doublon moins bon", `Même image qu'une autre, en moins bonne qualité (${p.copieRaison}).`]);
  p.rejets = r.map(x => x[0]); p.raisons = r.map(x => x[1]); p.badges = b;
}
function rang(v) {
  if (v.length <= 1) return v.map(() => 1);
  const o = v.map((_, i) => i).sort((a, b) => v[a] - v[b]), r = []; o.forEach((i, k) => r[i] = k / (v.length - 1)); return r;
}

export function trier(photos) {
  const P = [...photos].sort((a, b) => a.date - b.date || (a.nom < b.nom ? -1 : 1)), N = P.length, c = REGLAGES;
  if (!N) return P;
  for (const p of P) { p.copieDe = null; p.proche = null; p.meilleureSerie = false }
  copies(P); P.forEach(diagnostiquer);
  const series = []; let moment = -1, prec = null;
  for (const p of P) {
    const nouveau = !prec || p.date - prec.date > c.ecart_moment_min * 6e4;
    if (nouveau) moment++;
    let meme = false;
    if (!nouveau && p.date - prec.date <= c.ecart_serie_s * 1000)
      meme = p.m.phash.reduce((s, x, i) => s + (x !== prec.m.phash[i]), 0) <= c.distance || prod(p.m.simple, prec.m.simple) >= SERIE;
    if (!meme) series.push([]);
    series.at(-1).push(p); p.moment = moment; p.serie = series.length - 1; prec = p;
  }
  const rn = rang(P.map(p => Math.log1p(p.m.nettete))), rc = rang(P.map(p => p.m.couleurs)), rk = rang(P.map(p => p.m.contraste));
  P.forEach((p, i) => {
    const pen = Math.max(0, p.m.part_blanc - 0.03) * 4 + Math.max(0, p.m.part_noir - 0.10) * 2, t = 0.6 * rn[i] + 0.4 * (1 - Math.min(1, pen));
    p.note = p.rejets.length ? -1 : Math.round((0.45 * t + 0.35 * rc[i] + 0.20 * rk[i]) * 1000) / 10;
    p.suggestion = p.rejets.length ? "jeter" : "garder"; if (p.copieDe) p.proche = p.copieDe;
    p.nbSerie = series[p.serie].length;
  });
  for (const s of series) {
    const ok = s.filter(p => !p.rejets.length); if (!ok.length) continue;
    const r = rang(ok.map(p => p.m.nettete)), sc = ok.map((p, i) => p.note + 15 * r[i]), top = ok[sc.indexOf(Math.max(...sc))];
    top.meilleureSerie = true;
    for (const p of ok) if (p !== top) { p.suggestion = "doublon"; p.proche = top.id; p.raisons.push(`${s.length} photos se ressemblent : ${top.nom} paraît la meilleure.`) }
    if (s.length > 1) top.raisons.push(`Paraît la meilleure de ${s.length} photos qui se ressemblent.`);
  }
  const cand = P.filter(p => p.meilleureSerie), nombre = Math.min(cand.length, Math.max(c.min, Math.round(c.part * N))), lam = c.diversite, seuil = 1 - (1 - DOUBLON) * (0.5 + lam) / 1.1;
  const etat = new Map(cand.map(p => [p, { s: -Infinity, j: null }])), choisies = new Set();
  const retenir = j => { choisies.add(j); for (const [p, e] of etat) { const s = prod(p.m.simple, j.m.simple); if (s > e.s) { e.s = s; e.j = j } } };
  const parMoment = new Map();
  for (const p of cand) if (!parMoment.has(p.moment) || parMoment.get(p.moment).note < p.note) parMoment.set(p.moment, p);
  for (const p of [...parMoment.values()].sort((a, b) => b.note - a.note).slice(0, nombre)) { retenir(p); p.raisons.push("Meilleure photo de son moment.") }
  let reste = cand.filter(p => !choisies.has(p));
  while (choisies.size < nombre && reste.length) {
    let best = null, val = -1e9; const garde = [];
    for (const p of reste) {
      const { s, j } = etat.get(p), pen = Math.max(0, (s - BASE) / (1 - BASE));
      if (s >= seuil || lam * pen > 0.3) { p.raisons.push(`Scène très proche de ${j.nom}, déjà retenue.`); p.proche = j.id; continue }
      garde.push(p); const v = p.note / 100 - lam * pen; if (v > val) { val = v; best = p }
    }
    if (!best) break;
    retenir(best); reste = garde.filter(p => p !== best);
  }
  for (const p of choisies) p.suggestion = "meilleure";
  return P;
}
