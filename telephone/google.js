// Google Photos avec le sélecteur officiel (Picker API) : l'appli ne voit que les photos cochées, en lecture seule.
// Tri sur des versions réduites ; seules les photos gardées sont ensuite téléchargées en pleine taille.
import * as base from "./base.js";

export const CLIENT = ""; // identifiant du client Google « Application Web » (public, ce n'est pas un secret). Vide : bouton caché.
const API = "https://photospicker.googleapis.com/v1", PORTEE = "https://www.googleapis.com/auth/photospicker.mediaitems.readonly";
const RELAIS = "https://nebuleuse-theta.vercel.app/api/photos-google"; // dépôt nebuleuse : transmet l'image, ne garde rien
const pause = ms => new Promise(r => setTimeout(r, ms));
const erreur = (message, plus) => Object.assign(new Error(message), plus);
const perdu = () => erreur("L'accès à Google Photos a expiré.", { reconnexion: true, arret: true });
const horsLigne = () => erreur("Google est injoignable. Vérifie ta connexion à internet, puis recommence.", { arret: true });
const expiree = () => erreur("Google a oublié ta sélection. Dans l'album, touche ⋯ puis « Choisir à nouveau dans Google Photos » : ton tri est conservé.", { arret: true });

// ---- Connexion (aller-retour sur la page de Google, accès valable une heure) ----
async function jeton() { const j = await base.lire("divers", "google_jeton"); return j && j.fin > Date.now() ? j.acces : null }
export const connecte = async () => !!await jeton();
export async function connecter(retour) {
  const etat = crypto.randomUUID(); await base.ecrire("divers", [["google_demande", { etat, retour }]]);
  location.href = "https://accounts.google.com/o/oauth2/v2/auth?" + new URLSearchParams({ client_id: CLIENT, redirect_uri: location.origin + location.pathname, response_type: "token", scope: PORTEE, state: etat });
}
// Au retour de Google. Renvoie null, ou la page de l'appli à rouvrir et l'erreur éventuelle.
export async function retourConnexion() {
  const h = new URLSearchParams(location.hash.slice(1)); if (!h.has("state")) return null;
  const d = await base.lire("divers", "google_demande"); await base.ecrire("divers", [["google_demande", undefined]]);
  if (!d || d.etat !== h.get("state")) return { retour: { v: "accueil" }, erreur: "Cette connexion n'est plus valable, recommence." };
  if (!h.get("access_token")) return { retour: d.retour, erreur: h.get("error") === "access_denied" ? "Connexion annulée." : `Google a refusé la connexion (${h.get("error")}).` };
  if (h.has("scope") && !h.get("scope").split(" ").includes(PORTEE)) return { retour: d.retour, erreur: "L'accès à Google Photos n'a pas été coché. Recommence et accepte-le." };
  await base.ecrire("divers", [["google_jeton", { acces: h.get("access_token"), fin: Date.now() + (Number(h.get("expires_in") || 3600) - 120) * 1000 }]]);
  return { retour: d.retour };
}
async function refuse() { await base.ecrire("divers", [["google_jeton", undefined]]); return perdu() }

async function api(chemin, corps) {
  for (let n = 0; ; n++) {
    const j = await jeton(); if (!j) throw perdu();
    let r; try { r = await fetch(API + chemin, { method: corps ? "POST" : "GET", headers: { Authorization: "Bearer " + j, ...(corps ? { "Content-Type": "application/json" } : {}) }, body: corps && JSON.stringify(corps) }) }
    catch { if (n < 2) { await pause(1000 * 2 ** n); continue } throw horsLigne() }
    if (r.ok) return r.json();
    if (r.status === 401) throw await refuse();
    if ((r.status === 429 || r.status >= 500) && n < 3) { await pause(1000 * 2 ** n); continue }
    throw erreur(`Google a répondu : ${(await r.json().catch(() => null))?.error?.message || r.status}`, { statut: r.status, arret: true });
  }
}

// ---- Sélection ----
export async function ouvrirSelection() { const s = await api("/sessions", {}); return { id: s.id, url: s.pickerUri, fin: Date.parse(s.expireTime) || Date.now() + 36e5 } }
export const selectionFinie = async id => !!(await api("/sessions/" + encodeURIComponent(id))).mediaItemsSet;
const listes = new Map(); // sélection -> liens des images, valables 60 minutes chez Google
function lister(session, refaire) {
  const l = listes.get(session); if (l && !refaire && Date.now() - l.t < 50 * 6e4) return l.p;
  const p = (async () => {
    const r = []; let page = "";
    do {
      const d = await api(`/mediaItems?sessionId=${encodeURIComponent(session)}&pageSize=100${page && "&pageToken=" + encodeURIComponent(page)}`).catch(e => { throw [400, 403, 404].includes(e.statut) ? expiree() : e });
      r.push(...d.mediaItems || []); page = d.nextPageToken || "";
    } while (page);
    return r;
  })();
  listes.set(session, { t: Date.now(), p }); p.catch(() => listes.delete(session)); return p;
}
// Photos cochées, dans la forme attendue par l'analyse. L'identifiant reste le même si on recoche la photo plus tard.
export async function photosChoisies(session, extensions) {
  const vus = new Set(), r = [];
  for (const m of await lister(session)) {
    const f = m.mediaFile || {}, i = f.mediaFileMetadata || {}, nom = f.filename || m.id + ".jpg", date = Date.parse(m.createTime) || Date.now(), id = date + "/" + nom;
    if (m.type === "VIDEO" || !/^image\//.test(f.mimeType || "image/") && !extensions.has(nom.split(".").pop().toLowerCase()) || vus.has(id)) continue;
    vus.add(id); const google = { id: m.id, session, w: Number(i.width) || 0, h: Number(i.height) || 0, date, marque: i.cameraMake || "", modele: i.cameraModel || "" };
    r.push({ id, nom: nom.replace(/\.[^.]+$/, ""), dossier: null, raw: null, jpg: { nom }, google, fj: { getFile: () => photo({ google, jpg: { nom } }, 1600) } });
  }
  return r.sort((a, b) => a.google.date - b.google.date);
}

// ---- Images ----
let direct = null; // on essaie d'abord sans relais : Google pourrait l'accepter un jour
async function prendre(url, j) {
  const u = new URL(url); if (u.protocol !== "https:" || !u.hostname.endsWith(".googleusercontent.com")) throw erreur("Lien d'image inattendu.");
  if (direct !== false) try { const r = await fetch(url, { headers: { Authorization: "Bearer " + j } }); direct = true; return r } catch (e) { if (direct || !navigator.onLine) throw e; direct = false }
  return fetch(RELAIS, { method: "POST", headers: { Authorization: "Bearer " + j, "Content-Type": "application/json" }, body: JSON.stringify({ url }) });
}
// cote : grand côté voulu, 0 = pleine taille en JPEG, absent = fichier d'origine
export async function photo(p, cote) {
  const g = p.google, grand = cote || Math.max(g.w, g.h) || 4096, suffixe = cote === undefined ? "=d" : `=w${grand}-h${grand}`; let relire = false, statut = 0;
  for (let n = 0; n < 4; n++) {
    const m = (await lister(g.session, relire)).find(x => x.id === g.id), j = await jeton(); relire = false;
    if (!m) throw erreur("absente de la sélection Google"); if (!j) throw perdu();
    let b;
    try { const r = await prendre(m.mediaFile.baseUrl + suffixe, j); statut = r.status; if (r.ok) b = await r.blob(); else await r.body?.cancel() }
    catch (e) { if (e.message === "Lien d'image inattendu.") throw e; statut = 0 }
    if (b?.size) return new File([b], await vraiNom(p.jpg.nom, b), { type: b.type, lastModified: g.date });
    if (statut === 401) throw await refuse();
    if (statut === 403 || statut === 404 || statut === 410) { if (n) break; relire = true } else await pause(1000 * 2 ** n);
  }
  throw statut ? erreur(`téléchargement refusé par Google (${statut})`) : horsLigne();
}
async function vraiNom(nom, b) { // Google donne parfois un JPEG à la place d'un RAW ou d'un HEIC
  const t = new Uint8Array(await b.slice(0, 12).arrayBuffer()), v = t[0] === 0xff && t[1] === 0xd8 ? "jpg" : t[0] === 0x89 && t[1] === 0x50 ? "png" : t[0] === 0x52 && t[8] === 0x57 ? "webp" : null;
  return !v || new RegExp(`\\.${v === "jpg" ? "jpe?g" : v}$`, "i").test(nom) ? nom : nom.replace(/\.[^.]+$/, "") + "." + v;
}
