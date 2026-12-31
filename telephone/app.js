// Tri Photos sur téléphone. Tout se passe sur l'appareil : aucune photo n'est envoyée.
import * as base from "./base.js";
import { EXT_RAW, EXT_IMG, extension, racine, lireInfos, dessiner, ajouterExif, corrigerDates } from "./lecture.js";
import { choisirImage } from "./analyse.js";
import { trier } from "./tri.js";
import { ouvrirZips } from "./zip.js";
import * as google from "./google.js";
import { Atelier, NEUTRE, reglagesAuto, estNeutre } from "./retouche.js";

const vue = document.getElementById("vue"), dlg = document.getElementById("dlg"), question = document.getElementById("question"), SAF = "showDirectoryPicker" in window;
let album = null, photos = [], fichiers = new Map(), filtre = "jeter", nettoyage = [];

// ---- Outils d'affichage ----
function el(sel, ...enfants) {
  const [t, ...cl] = sel.split("."), e = document.createElement(t || "div"); if (cl.length) e.className = cl.join(" ");
  for (const c of enfants.flat(2)) {
    if (c === null || c === undefined || c === false) continue;
    if (typeof c === "object" && !(c instanceof Node)) for (const [k, v] of Object.entries(c)) { if (k.startsWith("on")) e[k] = v; else if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v === true ? "" : v) }
    else e.append(c);
  }
  return e;
}
const btn = (texte, onclick, cl = "", at = {}) => el("button" + cl, { type: "button", onclick, ...at }, texte);
const mot = (n, s, p = s + "s") => `${n.toLocaleString("fr")} ${n > 1 ? p : s}`;
const taille = o => o > 1e9 ? (o / 1e9).toFixed(1).replace(".", ",") + " Go" : Math.max(1, Math.round(o / 1e6)) + " Mo";
const jour = d => new Date(d).toLocaleDateString("fr", { day: "numeric", month: "long", year: "numeric" });
const heure = d => new Date(d).toLocaleTimeString("fr", { hour: "2-digit", minute: "2-digit" });
let minuteur;
function dire(t, ms = 3200) { const a = document.getElementById("annonce"); a.textContent = t; a.hidden = false; clearTimeout(minuteur); minuteur = setTimeout(() => a.hidden = true, ms) }
function demander(titre, corps, oui, cl = ".fort") {
  return new Promise(ok => {
    let r = false;
    question.replaceChildren(el("h3", titre), ...[].concat(corps).map(c => typeof c === "string" ? el("p.doux", c) : c), el(".pile", btn(oui, () => { r = true; question.close() }, cl), btn("Annuler", () => question.close(), ".nu")));
    question.onclose = () => ok(r); question.showModal();
  });
}
const erreur = e => { if (e?.reconnexion) return reconnecter(); if (e?.name !== "AbortError") { console.error(e); dire(e?.message || String(e), 6000) } };
const essayer = f => async (...a) => { try { return await f(...a) } catch (e) { erreur(e) } };
let veille;
const reveil = async oui => { try { if (oui) veille ||= await navigator.wakeLock?.request("screen"); else { await veille?.release(); veille = null } } catch { veille = null } };

// ---- Navigation (la touche Retour d'Android marche partout) ----
const vues = {};
async function montrer() {
  const s = history.state || { v: "accueil" };
  nettoyage.splice(0).forEach(f => f()); for (const d of [question, dlg]) if (d.open) d.close();
  try {
    if (s.a && album?.id !== s.a) await charger(s.a);
    if (s.a && !album) return aller("accueil", {}, true);
    scrollTo(0, 0); await vues[s.v](s);
  } catch (e) { erreur(e); if (s.v !== "accueil") aller("accueil", {}, true) }
}
function aller(v, p = {}, remplacer) { history[remplacer ? "replaceState" : "pushState"]({ v, ...p }, ""); return montrer() }
addEventListener("popstate", montrer);
const retour = () => history.length > 1 ? history.back() : aller("accueil", {}, true);
const entete = (titre, ...plus) => el(".haut", btn("←", retour, ".rond.nu", { "aria-label": "Retour" }), el("h1", titre), ...plus);

// ---- Photos et décisions ----
const cle = p => [album.id, p.id];
const etat = p => p.decision || (p.suggestion === "doublon" ? "semblable" : p.suggestion);
const suspecte = p => new Date(p.infos.date).getFullYear() < 2005 && !p.infos.sansDate;
const dater = () => photos.forEach(p => p.date = p.infos.date + (suspecte(p) ? album.decalage || 0 : 0));
async function charger(id) {
  album = await base.lire("albums", id) || null; fichiers = new Map(); if (!album) return;
  photos = (await base.tous("photos", id)).sort((a, b) => a.date - b.date || (a.nom < b.nom ? -1 : 1));
}
const garder = p => base.ecrire("photos", [[cle(p), p]]);
async function decider(liste, d) { for (const p of liste) p.decision = d; await base.ecrire("photos", liste.map(p => [cle(p), p])) }
async function permis(h, mode = "readwrite") {
  if (!h?.queryPermission) return true;
  return await h.queryPermission({ mode }) === "granted" || await h.requestPermission({ mode }) === "granted";
}
async function fichier(p, quoi, cote) {
  const s = p[quoi]; if (!s) return null;
  if (p.google) return google.photo(p, cote);
  if (!s.h) {
    if (!fichiers.has(p.id) && album.zips?.length) await rouvrirZips();
    const f = fichiers.get(p.id)?.[quoi];
    if (!f) throw new Error(`Pour ouvrir ces photos en grand, touche ⋯ dans l'album puis « ${album.zip ? "Choisir à nouveau le fichier" : "Choisir à nouveau ces photos"} ».`);
    return f.getFile ? f.getFile() : f;
  }
  try { if (!await permis(album.handle, "read")) throw 0; return await s.h.getFile() }
  catch { throw new Error(`${s.nom} est introuvable. La carte SD est-elle bien branchée ?`) }
}
async function image(p, cote) {
  const raw = await fichier(p, "raw", cote), jpg = await fichier(p, "jpg", cote), s = await choisirImage(raw, jpg, cote);
  return dessiner(s.blob, s.orientation, p.quarts || 0, cote, s.w, s.h);
}
function mini(p) {
  const i = el("img", { alt: "", loading: "lazy", decoding: "async" });
  if (p.quarts) i.style.transform = `rotate(${p.quarts * 90}deg)`;
  observateur.observe(i); i.charge = async () => { const b = await base.lire("minis", cle(p)); if (b) { i.src = URL.createObjectURL(b); i.onload = () => URL.revokeObjectURL(i.src) } };
  return i;
}
const observateur = new IntersectionObserver(l => { for (const e of l) if (e.isIntersecting) { observateur.unobserve(e.target); e.target.charge() } }, { rootMargin: "600px" });
const NOMS = { jeter: "À jeter", garder: "Gardée", meilleure: "Meilleure", semblable: "Semblable" };
const vignette = (p, onclick, at = {}) => el("button.vig", { type: "button", onclick, "data-e": etat(p), "data-s": p.decision ? null : "1", "aria-label": `${p.nom}, ${p.decision ? NOMS[p.decision] : NOMS[etat(p)] + " (proposition)"}`, ...at },
  mini(p), p.decision || p.suggestion !== "garder" ? el("b", NOMS[etat(p)]) : null, p.raw ? el("span.n", "RAW") : null);

// ---- Accueil ----
vues.accueil = async () => {
  album = null;
  const liste = (await base.tous("albums")).sort((a, b) => b.vu - a.vu);
  const nav = navigator.userAgent, samsung = /SamsungBrowser/.test(nav), iphone = /iPhone|iPad/.test(nav);
  vue.replaceChildren(el(".page", el("h1", "Tri Photos"), el("p.doux", { style: "margin:6px 0 20px" }, "Tout se passe sur ton téléphone, même sans internet."),
    !SAF && el(".carte.alerte", el("h3", iphone ? "Sur iPhone, le tri est limité" : "Ouvre cette page dans Chrome"), el("p.petit", { style: "margin:0" }, iphone
      ? "Tu peux trier, retoucher et partager des photos choisies une par une. Apple ne laisse pas une page web supprimer les originaux : l'appli te donnera la liste."
      : (samsung ? "Tu es dans le navigateur de Samsung. " : "") + "Seul Chrome peut lire un dossier ou une carte SD, et supprimer les photos que tu valides.")),
    el(".pile", SAF && btn("Ouvrir une carte SD ou un album", essayer(ouvrirDossier), ".fort.large", { style: "min-height:60px;font-size:18px" }), google.CLIENT && btn("Trier un album Google Photos", () => aller("google"), ".large"), btn(google.CLIENT ? "Ouvrir un album Google déjà téléchargé" : "Ouvrir un album Google Photos entier", () => aideGoogle(), ".large"), btn("Choisir des photos, 100 à la fois", () => choisirFichiers(), SAF ? ".large" : ".fort.large")),
    liste.length ? el("h2", "Mes albums") : null,
    liste.map(a => el(".carte.album", btn([el("b", a.nom), el("span.doux.petit", `${mot(a.nb, "photo")}, ${mot(a.decidees || 0, "décidée")}, ouvert le ${jour(a.vu)}`)], () => aller("album", { a: a.id })),
      btn("✕", essayer(async () => { if (await demander(`Retirer « ${a.nom} » de la liste ?`, "Tes photos restent où elles sont. Seuls le tri et les réglages de cet album sont oubliés.", "Retirer")) { await base.oublierAlbum(a.id); montrer() } }), ".rond.nu", { "aria-label": `Retirer ${a.nom} de la liste` }))),
    el("h2", "Marche à suivre"), el("ol.doux",
      el("li", "Branche la carte SD avec l'adaptateur, ou choisis un album du téléphone. Pour la carte, ouvre le dossier DCIM."),
      el("li", "L'appli propose les photos à jeter et les meilleures. Tu valides, rien n'est supprimé avant."),
      el("li", "Copie les photos gardées sur le téléphone, puis supprime celles que tu as jetées."),
      el("li", "Retouche, recadre et améliore les plus belles. L'original n'est jamais modifié.")),
    el("p.petit.doux", { id: "horsligne" }, etatHorsLigne)));
};
let etatHorsLigne = "Préparation du mode sans internet…";

async function* parcourir(d, chemin = "", prof = 0) {
  for await (const [nom, h] of d.entries()) {
    if (nom.startsWith(".")) continue;
    if (h.kind === "directory") { if (prof < 5 && nom !== "Tri Photos") yield* parcourir(h, chemin + nom + "/", prof + 1) }
    else if (EXT_RAW.has(extension(nom)) || EXT_IMG.has(extension(nom))) yield { nom, h, dossier: d, chemin };
  }
}
function grouper(liste) { // un RAW et son JPEG = une seule photo
  const g = new Map(), tri = [...liste].sort((a, b) => (EXT_RAW.has(extension(b.nom)) - EXT_RAW.has(extension(a.nom))) || (a.chemin + a.nom < b.chemin + b.nom ? -1 : 1));
  for (const f of tri) {
    const raw = EXT_RAW.has(extension(f.nom)), k = f.chemin + racine(f.nom).toLowerCase(), e = g.get(k), jpg = /^jpe?g$/.test(extension(f.nom));
    if (!raw && jpg && e?.raw && !e.jpg) { e.jpg = { nom: f.nom, h: f.h }; e.fj = f.f; continue }
    g.set(e ? f.chemin + f.nom : k, { id: f.chemin + f.nom, nom: racine(f.nom), dossier: f.dossier || null, raw: raw ? { nom: f.nom, h: f.h } : null, jpg: raw ? null : { nom: f.nom, h: f.h }, [raw ? "fr" : "fj"]: f.f });
  }
  return [...g.values()].sort((a, b) => a.id < b.id ? -1 : 1);
}
async function ouvrirDossier() {
  const h = await showDirectoryPicker({ mode: "readwrite", id: "photos" });
  for (const a of await base.tous("albums")) if (a.handle && await a.handle.isSameEntry(h)) { await charger(a.id); return analyser(h) }
  album = { id: crypto.randomUUID(), nom: h.name || "Carte SD", handle: h, cree: Date.now() }; photos = []; fichiers = new Map();
  return analyser(h);
}
// Android limite chaque choix à 100 photos : on en ajoute autant de fois qu'il faut avant de trier.
function choisirFichiers(existant, liste = []) {
  const i = el("input", { type: "file", multiple: true, accept: "image/*,.nef,.nrw,.arw,.cr2,.dng,.pef" });
  i.onchange = essayer(async () => {
    if (!i.files.length) return;
    const vus = new Map(liste.map(f => [f.chemin + f.nom, f.f.size])), connus = new Map(); let deja = 0;
    if (existant) for (const p of photos) for (const [q, t] of [["raw", "poidsRaw"], ["jpg", "poidsJpg"]]) if (p[q]) connus.set(p.id.slice(0, p.id.lastIndexOf("/") + 1) + p[q].nom, p[t]);
    for (const f of i.files) {
      const autre = m => m.has(f.name) && m.get(f.name) !== f.size, chemin = autre(vus) || autre(connus) ? f.size + "/" : ""; // même nom, autre photo
      if (vus.has(chemin + f.name)) { deja++; continue }
      vus.set(chemin + f.name, f.size); liste.push({ nom: f.name, chemin, f });
    }
    choixEnCours(existant, liste, deja);
  });
  i.click();
}
function choixEnCours(existant, liste, deja) {
  if (!history.state?.lot) history.pushState({ v: "accueil", lot: 1 }, "");
  vue.replaceChildren(el(".page", el(".haut", btn("←", retour, ".rond.nu", { "aria-label": "Retour" }), el("h1", mot(liste.length, "photo choisie", "photos choisies"))),
    deja ? el("p.doux", `${mot(deja, "photo était déjà choisie", "photos étaient déjà choisies")} : comptée${deja > 1 ? "s" : ""} une seule fois.`) : null,
    el("p.doux", "Android ne laisse choisir que 100 photos à la fois. S'il t'en manque, ajoute les suivantes, autant de fois que tu veux."),
    el(".pile", btn("Ajouter d'autres photos", () => choisirFichiers(existant, liste), ".large"),
      btn(liste.length > 1 ? `Trier ces ${liste.length} photos` : "Trier cette photo", essayer(async () => {
        if (!existant) { album = { id: crypto.randomUUID(), nom: `Photos du ${jour(Date.now())}`, handle: null, cree: Date.now() }; photos = []; fichiers = new Map() }
        await analyser(null, liste);
      }), ".fort.large"))));
}

// ---- Album Google Photos entier, téléchargé en .zip ----
function aideGoogle() {
  dlg.onclose = null;
  dlg.replaceChildren(el("h3", "Un album Google Photos entier"), el("p.doux", "Google donne tout l'album dans un seul fichier. L'appli le lit tel quel, sans le décompresser."), el("ol.doux",
    el("li", "Ouvre Chrome et tape photos.google.com dans la barre d'adresse. N'utilise pas l'appli Google Photos, elle n'a pas ce bouton."),
    el("li", "Ouvre ton album, touche ⋮ en haut à droite, puis « Tout télécharger ». Si tu ne le vois pas : menu ⋮ de Chrome, « Version pour ordinateur »."),
    el("li", "Attends la fin du téléchargement, en Wi-Fi si l'album est gros. Il faut assez de place libre sur le téléphone."),
    el("li", "Reviens ici et choisis le fichier. Il est dans Téléchargements et finit par .zip.")),
    el(".pile", btn("Choisir le fichier .zip", essayer(async () => { dlg.close(); await choisirZip() }), ".fort.large"), btn("Fermer", () => dlg.close(), ".nu")));
  dlg.showModal();
}
async function choisirZip(existant) {
  let zips = null, fs;
  if (SAF && window.showOpenFilePicker) { zips = await showOpenFilePicker({ multiple: true, id: "zip", startIn: "downloads" }); fs = await Promise.all(zips.map(h => h.getFile())) }
  else fs = await new Promise(ok => { const i = el("input", { type: "file", multiple: true }); i.onchange = () => ok([...i.files]); i.click() });
  if (!fs.length) return;
  const liste = photosDuZip(await ouvrirZips(fs));
  if (!liste.length) throw new Error("Aucune photo dans ce fichier.");
  if (!existant) { album = { id: crypto.randomUUID(), nom: fs[0].name.replace(/\.zip$/i, "").replace(/[-_ ]*\(?\d{1,3}\)?$/, "") || "Album Google Photos", handle: null, cree: Date.now() }; photos = []; fichiers = new Map() }
  album.zip = true; album.zips = zips;
  await analyser(null, liste);
}
const photosDuZip = l => l.filter(e => !e.nom.startsWith(".") && (EXT_RAW.has(extension(e.nom)) || EXT_IMG.has(extension(e.nom))));
let ouverture = null;
function rouvrirZips() { // l'appli a été fermée depuis : on relit l'archive au même endroit
  const a = album, m = fichiers;
  return ouverture ||= (async () => {
    try {
      const fs = []; for (const h of a.zips) { if (!await permis(h, "read")) return; fs.push(await h.getFile()) }
      for (const g of grouper(photosDuZip(await ouvrirZips(fs)))) m.set(g.id, { raw: g.fr, jpg: g.fj });
    } catch (e) { console.error(e) } finally { ouverture = null }
  })();
}

// ---- Album Google Photos trié avant d'être téléchargé ----
async function reconnecter() {
  if (await demander("Se reconnecter à Google ?", "Google ne donne l'accès que pour une heure. Ton tri est conservé.", "Se reconnecter")) await google.connecter(history.state);
}
vues.google = async s => {
  const haut = entete("Google Photos");
  if (!await google.connecte()) return vue.replaceChildren(el(".page", haut, el("p.doux", "L'appli regarde de petites copies de tes photos, te propose les meilleures, puis ne télécharge en grand que celles que tu gardes."),
    el("p.doux", "Elle ne voit que les photos que tu coches, et ne peut rien modifier ni supprimer dans Google Photos. Si Google l'exige, les images passent par ta nébuleuse, qui n'en garde aucune."),
    btn("Se connecter à Google", essayer(() => google.connecter(history.state)), ".fort.large")));
  let fini = false; nettoyage.push(() => fini = true);
  let sel = await base.lire("divers", "google_selection");
  if (!sel || sel.fin < Date.now() + 6e5 || sel.album !== (s.a || null)) { sel = { ...await google.ouvrirSelection(), album: s.a || null, nom: s.a ? album.nom : "" }; await base.ecrire("divers", [["google_selection", sel]]) }
  if (fini) return;
  const nom = el("input.champ", { value: sel.nom, placeholder: "Par exemple : Vacances en Corse", "aria-label": "Nom de l'album" }), txt = el("p.doux", { style: "margin-top:16px" }, "En attente de ton choix. Garde cette page ouverte, le tri partira tout seul.");
  nom.oninput = () => { sel.nom = nom.value.trim(); base.ecrire("divers", [["google_selection", sel]]) };
  vue.replaceChildren(el(".page", haut, s.a ? null : [el("h3", "Nom de l'album"), nom], el("ol.doux",
    el("li", "Ouvre Google Photos avec le bouton ci-dessous."), el("li", "Écris le nom de ton album dans la recherche, puis coche ses photos. Google accepte jusqu'à 2000 photos."), el("li", "Touche « Terminé », puis reviens ici.")),
    el("a.btn.fort.large", { href: sel.url, target: "_blank", rel: "noopener" }, "Ouvrir Google Photos"), txt));
  const regarder = async () => {
    if (fini || document.hidden || regarder.occupe) return; regarder.occupe = true;
    try {
      if (!await google.selectionFinie(sel.id) || fini) return;
      fini = true; txt.textContent = "Lecture de ta sélection…";
      await base.ecrire("divers", [["google_selection", undefined]]);
      const liste = await google.photosChoisies(sel.id, EXT_RAW);
      if (!liste.length) throw new Error("Aucune photo dans ta sélection.");
      if (!s.a) { album = { id: crypto.randomUUID(), nom: sel.nom || `Google Photos du ${jour(Date.now())}`, handle: null, google: true, cree: Date.now() }; photos = []; fichiers = new Map() }
      await analyser(null, liste);
    } catch (e) {
      if (e.statut === 404 || e.statut === 400) { fini = true; await base.ecrire("divers", [["google_selection", undefined]]); return montrer() } // sélection oubliée par Google : une nouvelle
      if (fini || e.reconnexion) { fini = true; erreur(e); if (!e.reconnexion) aller("accueil", {}, true) } else txt.textContent = e.message;
    } finally { regarder.occupe = false }
  };
  const m = setInterval(regarder, 4000); document.addEventListener("visibilitychange", regarder);
  nettoyage.push(() => { clearInterval(m); document.removeEventListener("visibilitychange", regarder) }); regarder();
};

// ---- Analyse ----
async function analyser(dossier, choix) {
  history[history.state?.lot ? "replaceState" : "pushState"]({ v: "accueil" }, ""); // si on revient pendant l'analyse, on retombe sur l'accueil
  let stop = false; nettoyage.splice(0).forEach(f => f()); nettoyage.push(() => stop = true);
  const titre = el("h1", "Lecture du dossier"), txt = el("p.doux", "Recherche des photos…"), barre = el("i"), b = btn("Arrêter ici", () => stop = true);
  vue.replaceChildren(el(".page", el(".haut", titre), txt, el(".barre", barre), b)); b.hidden = true;
  let liste = choix;
  if (!liste) { liste = []; for await (const f of parcourir(dossier)) { liste.push(f); if (liste.length % 50 === 0) { txt.textContent = `${mot(liste.length, "photo trouvée", "photos trouvées")}…`; await new Promise(r => setTimeout(r)); if (stop) return } } }
  let groupes = album.google ? liste : grouper(liste);
  if (!groupes.length) { dire("Aucune photo dans ce dossier. Pour une carte SD, ouvre le dossier DCIM.", 6000); return aller("accueil", {}, true) }
  const lim = album.limite;
  if (!album.google && lim === undefined && !photos.length && groupes.length > 600) album.limite = await new Promise(ok => {
    let r = 300;
    dlg.replaceChildren(el("h3", `${mot(groupes.length, "photo")} dans ce dossier`), el("p.doux", "Pour aller plus vite, commence par les dernières. Les photos sont prises dans l'ordre de leurs noms."),
      el(".pile", [300, 1000].filter(n => n < groupes.length).map(n => btn(`Les ${n} dernières`, () => { r = n; dlg.close() }, n === 300 ? ".fort" : "")), btn("Toutes", () => { r = 0; dlg.close() })));
    dlg.onclose = () => ok(r); dlg.showModal();
  });
  if (album.limite) groupes = groupes.slice(-album.limite);
  // Ce qui est déjà analysé et n'a pas changé n'est pas refait
  const avant = new Map(photos.map(p => [p.id, p])), aFaire = [];
  for (const g of groupes) {
    if (g.google) { const p = avant.get(g.id); p ? Object.assign(p, { google: g.google }) : aFaire.push(g); continue }
    if (choix) fichiers.set(g.id, { raw: g.fr, jpg: g.fj });
    const p = avant.get(g.id); let pareil = !!p && !!p.raw === !!g.raw && !!p.jpg === !!g.jpg;
    if (pareil) for (const [q, t, m] of [["raw", "poidsRaw", "modifRaw"], ["jpg", "poidsJpg", "modifJpg"]]) if (g[q]) { const f = g.raw && q === "raw" ? g.fr || await g.raw.h.getFile() : g.fj || await g.jpg.h.getFile(); pareil &&= f.size === p[t] && (choix || f.lastModified === p[m]) }
    if (pareil) { avant.set(g.id, Object.assign(p, { dossier: g.dossier, raw: g.raw, jpg: g.jpg })) } else aFaire.push(g);
    if (stop) return;
  }
  if (!choix) { const la = new Set(groupes.map(g => g.id)), partis = photos.filter(p => !la.has(p.id)); photos = photos.filter(p => la.has(p.id)); await base.ecrire("photos", partis.map(p => [cle(p), undefined])); await base.ecrire("minis", partis.map(p => [cle(p), undefined])) }
  titre.textContent = "Analyse des photos"; b.hidden = false; reveil(true);
  const ratees = [], debut = Date.now(); let fait = 0, suivant = 0, interrompu = null;
  const maj = () => {
    const r = (Date.now() - debut) / Math.max(1, fait) * (aFaire.length - fait) / 1000;
    txt.textContent = `${fait} sur ${aFaire.length}` + (fait > 5 && r > 5 ? `, encore ${r > 90 ? Math.round(r / 60) + " min" : Math.round(r) + " s"}` : ""); barre.style.width = 100 * fait / Math.max(1, aFaire.length) + "%";
  };
  maj();
  const nb = Math.min(aFaire.length, Math.max(1, Math.min(3, (navigator.hardwareConcurrency || 4) - 1)));
  await Promise.all(Array.from({ length: nb }, async () => {
    let t = new Worker("./analyse.js", { type: "module" });
    while (!stop && suivant < aFaire.length) {
      const g = aFaire[suivant++], { fr, fj, ...p } = g;
      let raw, jpg, rep; // une photo d'archive n'est sortie du .zip qu'à son tour
      try { raw = g.raw && (g.raw.h || (fr.getFile ? await fr.getFile() : fr)); jpg = g.jpg && (g.jpg.h || (fj.getFile ? await fj.getFile() : fj)) } catch (e) { if (e.arret) { if (!stop) { stop = true; interrompu = e } break } rep = { erreur: e.message || "lecture impossible" } }
      rep ||= await new Promise(ok => {
        const m = setTimeout(() => { t.terminate(); t = new Worker("./analyse.js", { type: "module" }); ok({ erreur: "trop long" }) }, 60000);
        t.onmessage = e => { clearTimeout(m); ok(e.data) }; t.onerror = e => { clearTimeout(m); ok({ erreur: e.message || "lecture impossible" }) };
        t.postMessage({ n: p.id, raw, jpg });
      });
      fait++;
      if (rep.erreur) ratees.push(`${(g.raw || g.jpg).nom} : ${rep.erreur}`);
      else {
        if (g.google) { // une version réduite n'a ni la date, ni l'appareil, ni la vraie taille : Google les donne à part
          const o = g.google, i = rep.r.infos; Object.assign(i, { date: o.date, marque: i.marque || o.marque, modele: i.modele || o.modele }); delete i.sansDate;
          if (o.w && o.h) Object.assign(rep.r, { pixels: o.w * o.h }); rep.r.poidsJpg = undefined;
        }
        const a = avant.get(p.id), meme = a && a.infos.date === rep.r.infos.date;
        Object.assign(p, rep.r, { date: rep.r.infos.date }, meme ? { decision: a.decision, quarts: a.quarts, retouche: a.retouche } : {});
        photos = photos.filter(x => x.id !== p.id); photos.push(p); await base.ecrire("minis", [[cle(p), rep.mini]]); await garder(p);
      }
      maj();
    }
    t.terminate();
  }));
  reveil(false);
  if (interrompu && !photos.length) { erreur(interrompu); return aller("accueil", {}, true) }
  if (!photos.length) { dire(ratees[0] ? `Ces photos n'ont pas pu être lues. ${ratees[0]}` : "Aucune photo analysée.", 7000); return aller("accueil", {}, true) }
  titre.textContent = "Choix des meilleures"; txt.textContent = "Encore un instant…"; await new Promise(r => setTimeout(r, 30));
  dater(); photos = trier(photos); album.ratees = ratees; await noterAlbum(); await base.ecrire("photos", photos.map(p => [cle(p), p]));
  if (history.state?.v !== "accueil") return; // l'utilisateur est parti ailleurs
  filtre = !album.google && photos.some(p => etat(p) === "jeter") ? "jeter" : "meilleure";
  await aller("album", { a: album.id }, true);
  if (interrompu) dire(`${mot(aFaire.length - fait, "photo n'a", "photos n'ont")} pas été analysée${aFaire.length - fait > 1 ? "s" : ""}. ${interrompu.message} Pour finir : ⋯ puis « Choisir à nouveau dans Google Photos ».`, 12000);
}
const noterAlbum = () => { album.nb = photos.length; album.decidees = photos.filter(p => p.decision).length; album.vu = Date.now(); return base.ecrire("albums", [[album.id, album]]) };

// ---- Album ----
const FILTRES = [["jeter", "À jeter", p => etat(p) === "jeter"], ["semblable", "Semblables", p => etat(p) === "semblable"], ["meilleure", "Meilleures", p => etat(p) === "meilleure"], ["reste", "Gardées", p => etat(p) === "garder"], ["tout", "Toutes", () => true]];
const filtrees = () => photos.filter(FILTRES.find(f => f[0] === filtre)[2]);
vues.album = async () => {
  await noterAlbum();
  const l = filtrees(), aValider = l.filter(p => !p.decision), jetees = photos.filter(p => p.decision === "jeter"), gardees = photos.filter(p => p.decision !== "jeter"), douteuses = photos.filter(suspecte);
  const AIDE = { jeter: "Floues, noires, captures d'écran et copies de moins bonne qualité. Touche une photo pour vérifier.", semblable: "Photos presque identiques, dont une autre paraît meilleure. Ouvre-les pour comparer.", meilleure: "Les plus réussies d'après la netteté, la lumière et les couleurs. À toi de confirmer.", reste: "Photos correctes, ni jetées ni choisies.", tout: "" };
  const g = el(".grille"); let m = null;
  for (const p of l) {
    if (filtre === "tout" || filtre === "reste") { const t = `${jour(p.date)}, vers ${heure(p.date)}`; if (p.moment !== m) { m = p.moment; g.append(el(".moment", t)) } }
    g.append(vignette(p, () => aller("photo", { a: album.id, p: p.id })));
  }
  vue.replaceChildren(el(".page", entete(album.nom, btn("⋯", menuAlbum, ".rond.nu", { "aria-label": "Autres actions" })),
    douteuses.length && !album.decalage ? el(".carte.alerte", el("h3", `${mot(douteuses.length, "photo datée", "photos datées")} de ${new Date(douteuses[0].infos.date).getFullYear()}`), el("p.petit", "L'appareil a perdu l'heure (batterie vide). Donne la vraie date : elle sera mise dans les copies."), btn("Corriger la date", essayer(corrigerDate))) : null,
    album.ratees?.length ? el(".carte.mal", el("h3", mot(album.ratees.length, "photo illisible", "photos illisibles")), el("p.petit", { style: "margin:0" }, album.ratees.slice(0, 3).join(", ") + (album.ratees.length > 3 ? "…" : "") + ". Elles ne sont jamais proposées à la suppression.")) : null,
    el(".puces", FILTRES.map(([k, n, f]) => btn(`${n} ${photos.filter(f).length}`, () => { filtre = k; montrer() }, "", { "aria-pressed": String(filtre === k) }))),
    AIDE[filtre] ? el("p.doux.petit", AIDE[filtre]) : null,
    l.length ? g : el("p.doux", { style: "padding:30px 0;text-align:center" }, "Aucune photo ici."),
    el(".bas.pile", aValider.length && filtre === "jeter" ? btn(`Tout valider : ${mot(aValider.length, "photo")} à jeter`, essayer(async () => { await decider(aValider, "jeter"); dire("Validé. Rien n'est encore supprimé."); montrer() })) : null,
      aValider.length && filtre === "meilleure" ? btn(`Confirmer ${aValider.length > 1 ? "ces " + aValider.length + " meilleures" : "cette meilleure"}`, essayer(async () => { await decider(aValider, "meilleure"); montrer() })) : null,
      el(".rang", btn(`${album.google ? "Télécharger" : "Copier"} (${(album.google ? photos.filter(p => etat(p) === "meilleure") : gardees).length})`, () => aller("copier", { a: album.id })), btn(`${album.google ? "Jetées" : "Supprimer"} (${jetees.length})`, () => aller("supprimer", { a: album.id }), jetees.length && !album.google ? ".danger" : "", { disabled: !jetees.length })))));
};
function menuAlbum() {
  const b = (t, f) => btn(t, essayer(async () => { dlg.close(); await f() }), ".large");
  dlg.onclose = null;
  dlg.replaceChildren(el("h3", album.nom), el(".pile",
    album.handle ? b("Relire le dossier (nouvelles photos)", async () => { if (await permis(album.handle)) { delete album.ratees; await analyser(album.handle) } }) : album.google ? b("Choisir à nouveau dans Google Photos", () => aller("google", { a: album.id })) : album.zip ? b("Choisir à nouveau le fichier", () => choisirZip(true)) : [b("Ajouter des photos", () => choisirFichiers(true)), b("Choisir à nouveau ces photos", () => choisirFichiers(true))],
    b("Renommer", async () => { const c = el("input.champ", { value: album.nom, "aria-label": "Nom de l'album" }); if (await demander("Nom de l'album", el("p", c), "Enregistrer") && c.value.trim()) { album.nom = c.value.trim(); await noterAlbum(); montrer() } }),
    photos.some(suspecte) ? b("Corriger la date", corrigerDate) : null, btn("Fermer", () => dlg.close(), ".nu")));
  dlg.showModal();
}
async function corrigerDate() {
  const s = photos.filter(suspecte).sort((a, b) => a.infos.date - b.infos.date), p0 = s[0], z = n => String(n).padStart(2, "0"), d = new Date(album.decalage ? p0.infos.date + album.decalage : Date.now());
  const c = el("input.champ", { type: "datetime-local", value: `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`, "aria-label": "Vraie date de la première photo" });
  const im = mini(p0); im.style.cssText += "max-width:100%;max-height:34vh;border-radius:10px;display:block;margin:0 auto 12px"; im.charge();
  if (!await demander("Quand as-tu pris cette photo ?", [im, el("p", c), `C'est la première des ${s.length} photos concernées. Les suivantes sont décalées d'autant.`], "Corriger")) return;
  const t = new Date(c.value).getTime(); if (!Number.isFinite(t)) return dire("Date incomplète.");
  album.decalage = t - p0.infos.date; dater(); photos = trier(photos); await noterAlbum(); await base.ecrire("photos", photos.map(p => [cle(p), p])); dire("Dates corrigées dans l'appli et dans les prochaines copies."); montrer();
}

// ---- Une photo en grand ----
const cache = new Map();
function grande(p) {
  const k = album.id + p.id + (p.quarts || 0); if (!cache.has(k)) { const r = image(p, 2400); cache.set(k, r); r.catch(() => cache.delete(k)); while (cache.size > 4) cache.delete(cache.keys().next().value) }
  return cache.get(k);
}
vues.photo = async s => {
  let l = filtrees(), p = photos.find(x => x.id === s.p); if (!p) return aller("album", { a: album.id }, true);
  if (!l.includes(p)) l = photos;
  l = [...l]; let i = l.indexOf(p), jeton = 0, toile = null, z = 1, x = 0, y = 0, ajuste = 1, pleine = false;
  const nom = el("b"), det = el("span.doux"), scene = el(".scene"), info = el(".info"), bande = el(".bande"), choix = el(".choix");
  const poser = () => { if (!toile) return; const W = toile.width * ajuste * z, H = toile.height * ajuste * z, mx = Math.max(0, (W - scene.clientWidth) / 2), my = Math.max(0, (H - scene.clientHeight) / 2); x = Math.max(-mx, Math.min(mx, x)); y = z === 1 ? 0 : Math.max(-my, Math.min(my, y)); toile.style.transform = `translate(${x - W / 2}px,${y - H / 2}px) scale(${ajuste * z})` };
  const mettre = c => { const v = document.createElement("canvas"); v.width = c.width; v.height = c.height; v.getContext("2d").drawImage(c, 0, 0); toile?.remove(); toile = v; scene.prepend(v); ajuste = Math.min(scene.clientWidth / v.width, scene.clientHeight / v.height); poser() };
  const detail = essayer(async () => { if (pleine) return; pleine = true; const j = jeton, c = await image(p, 0); if (j === jeton && z > 1) mettre(c) });
  async function afficher() {
    const j = ++jeton; p = l[i]; z = 1; x = y = 0; pleine = false; history.replaceState({ ...history.state, p: p.id }, "");
    nom.textContent = p.nom; const f = p.infos;
    det.textContent = [`${i + 1} sur ${l.length}`, `${jour(p.date)} ${heure(p.date)}`, f.vitesse && (f.vitesse < 1 ? `1/${Math.round(1 / f.vitesse)} s` : `${f.vitesse} s`), f.ouverture && `f/${f.ouverture.toFixed(1)}`, f.iso && `ISO ${f.iso}`].filter(Boolean).join(" · ");
    info.replaceChildren(...[...(p.badges || []), ...(p.raisons || [])].map(t => el("span", t)));
    choix.replaceChildren(...[["jeter", "Jeter"], ["garder", "Garder"], ["meilleure", "Meilleure"]].map(([e, t]) => btn(t, () => choisir(e), p.decision === e ? ".oui" : "", { "data-e": e, "aria-pressed": null })));
    const serie = photos.filter(q => q.serie === p.serie || q.id === p.proche); bande.hidden = serie.length < 2;
    bande.replaceChildren(...(serie.length > 1 ? [...serie.map(q => vignette(q, () => { if (!l.includes(q)) l.splice(i + 1, 0, q); i = l.indexOf(q); afficher() }, { "aria-current": String(q === p) })), btn("Garder seulement celle-ci", essayer(async () => { await decider(serie.filter(q => q !== p && q.decision !== "meilleure"), "jeter"); if (p.decision !== "meilleure") await decider([p], "garder"); dire("Les autres sont à jeter. Rien n'est encore supprimé."); afficher() }), "", { style: "flex:none;min-height:58px" })] : []));
    toile?.remove(); toile = null;
    const b = await base.lire("minis", cle(p)); if (b && j === jeton) { const bm = await createImageBitmap(b); if (j === jeton && !toile) { const q = p.quarts & 1, c = new OffscreenCanvas(q ? bm.height : bm.width, q ? bm.width : bm.height), t = c.getContext("2d"); t.translate(c.width / 2, c.height / 2); t.rotate((p.quarts || 0) * Math.PI / 2); t.drawImage(bm, -bm.width / 2, -bm.height / 2); mettre(c) } }
    try { const c = await grande(p); if (j === jeton) mettre(c) } catch (e) { if (j === jeton) erreur(e); return }
    if (j === jeton && l[i + 1]) grande(l[i + 1]).catch(() => {});
  }
  const bouger = d => { if (l[i + d]) { i += d; afficher() } else if (d > 0) dire("C'était la dernière.") };
  const choisir = essayer(async e => { const annule = p.decision === e; await decider([p], annule ? null : e); navigator.vibrate?.(15); if (annule || !l[i + 1]) afficher(); else bouger(1) });
  // Doigts : glisser pour changer de photo, pincer ou toucher deux fois pour zoomer
  const doigts = new Map(); let depart = null, dernierTap = 0;
  const zoomer = (nz, cx, cy) => { nz = Math.max(1, Math.min(nz, 3 / ajuste)); const r = scene.getBoundingClientRect(), ox = cx - r.left - r.width / 2, oy = cy - r.top - r.height / 2; x = ox - (ox - x) * nz / z; y = oy - (oy - y) * nz / z; z = nz; poser(); if (z > 1.3) detail() };
  scene.onpointerdown = e => { scene.setPointerCapture(e.pointerId); doigts.set(e.pointerId, [e.clientX, e.clientY]); if (doigts.size === 1) depart = [e.clientX, e.clientY, e.timeStamp]; else depart = null };
  scene.onpointermove = e => {
    const a = doigts.get(e.pointerId); if (!a) return; const n = [e.clientX, e.clientY];
    if (doigts.size === 2) { const o = [...doigts].find(d => d[0] !== e.pointerId)[1], d0 = Math.hypot(a[0] - o[0], a[1] - o[1]), d1 = Math.hypot(n[0] - o[0], n[1] - o[1]); zoomer(z * d1 / Math.max(10, d0), (n[0] + o[0]) / 2, (n[1] + o[1]) / 2) }
    else if (z > 1) { x += n[0] - a[0]; y += n[1] - a[1]; poser() }
    doigts.set(e.pointerId, n);
  };
  scene.onpointerup = scene.onpointercancel = e => {
    doigts.delete(e.pointerId); if (!depart || e.type === "pointercancel") return; const dx = e.clientX - depart[0], dy = e.clientY - depart[1]; depart = null;
    if (z === 1 && Math.abs(dx) > 45 && Math.abs(dx) > 1.5 * Math.abs(dy)) return bouger(dx < 0 ? 1 : -1);
    if (Math.hypot(dx, dy) < 12) { if (e.timeStamp - dernierTap < 320) { dernierTap = 0; z > 1 ? (z = 1, x = y = 0, poser()) : zoomer(1 / ajuste * Math.max(1, Math.max(p.infos.w || 0, p.infos.h || 0) / Math.max(toile.width, toile.height)) / devicePixelRatio, e.clientX, e.clientY) } else dernierTap = e.timeStamp }
  };
  const touches = e => { const k = { ArrowRight: () => bouger(1), ArrowLeft: () => bouger(-1), x: () => choisir("jeter"), g: () => choisir("garder"), s: () => choisir("meilleure") }[e.key]; if (k && !dlg.open && !question.open) k() };
  addEventListener("keydown", touches); nettoyage.push(() => { removeEventListener("keydown", touches); jeton++ });
  vue.replaceChildren(el(".plein", el("header", btn("←", retour, ".rond.nu", { "aria-label": "Retour" }), el("div", nom, det), btn("⟳", essayer(async () => { p.quarts = ((p.quarts || 0) + 1) % 4; if (p.retouche) p.retouche.crop = null; await garder(p); afficher() }), ".rond.nu", { "aria-label": "Tourner la photo" }), btn("Retoucher", () => aller("retouche", { a: album.id, p: p.id }), "")), scene, el(".pied", bande, choix)));
  scene.append(info); await afficher();
};

// ---- Dossier où l'appli range ses copies ----
async function dossierSortie(...sous) {
  let h = await base.lire("divers", "sortie");
  if (h && !await permis(h)) h = null;
  if (!h) {
    if (!await demander("Où ranger les copies ?", "Une seule fois : choisis par exemple le dossier Pictures du téléphone. L'appli y crée un dossier « Tri Photos ». Ne choisis pas la carte SD.", "Choisir le dossier")) throw new DOMException("", "AbortError");
    h = await showDirectoryPicker({ mode: "readwrite", id: "sortie", startIn: "pictures" });
    if (album?.handle && (await album.handle.isSameEntry(h) || await h.resolve(album.handle).catch(() => null) || await album.handle.resolve(h).catch(() => null)) && h.name !== "Pictures") throw new Error("Choisis un autre dossier que celui que tu es en train de trier.");
    if (h.name !== "Tri Photos") h = await h.getDirectoryHandle("Tri Photos", { create: true });
    await base.ecrire("divers", [["sortie", h]]);
  }
  for (const n of sous) h = await h.getDirectoryHandle(n.replace(/[\\/:*?"<>|]/g, " ").trim() || "Album", { create: true });
  return h;
}
// Écrit sans jamais remplacer un fichier différent, puis vérifie la taille
async function deposer(dossier, nom, blob, remplacer) {
  const ext = nom.match(/\.[^.]+$/)?.[0] || "", r = racine(nom);
  for (let k = 1; k < 200; k++) {
    const n = k === 1 ? nom : `${r} (${k})${ext}`; let h = null;
    try { h = await dossier.getFileHandle(n) } catch (e) { if (e.name !== "NotFoundError") throw e }
    if (h && !remplacer) { const f = await h.getFile(); if (f.size === blob.size && await memes(f, blob)) return { nom: n, deja: true }; continue }
    h ||= await dossier.getFileHandle(n, { create: true });
    try { const w = await h.createWritable(); await w.write(blob); await w.close(); if ((await h.getFile()).size !== blob.size) throw new Error("copie incomplète") }
    catch (e) { if (!remplacer) await dossier.removeEntry(n).catch(() => {}); throw e.name === "QuotaExceededError" ? new Error("Il n'y a plus de place sur le téléphone.") : e }
    return { nom: n };
  }
  throw new Error("trop de fichiers du même nom");
}
async function memes(a, b) {
  for (const o of [0, a.size >> 1, Math.max(0, a.size - 65536)]) { const [u, v] = await Promise.all([a, b].map(async f => new Uint8Array(await f.slice(o, o + 65536).arrayBuffer()))); if (u.some((x, i) => x !== v[i])) return false }
  return true;
}
const telecharger = (blob, nom) => { const a = el("a", { href: URL.createObjectURL(blob), download: nom }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 60000) };

// ---- Copier les photos gardées ----
vues.copier = async () => {
  const gardees = photos.filter(p => p.decision !== "jeter"), best = photos.filter(p => etat(p) === "meilleure"), raws = photos.some(p => p.raw);
  const quoi = el("select.champ", { "aria-label": "Photos à copier" }, el("option", { value: "g" }, `Toutes sauf les jetées (${gardees.length})`), el("option", { value: "m" }, `Seulement les meilleures (${best.length})`)); if (album.google) quoi.value = "m";
  const sorte = el("select.champ", { "aria-label": "Fichiers à copier" }, el("option", { value: "tout" }, "Originaux complets (RAW et JPEG)"), el("option", { value: "jpg" }, "JPEG seulement, moins lourd")), nom = el("input.champ", { value: album.nom, "aria-label": "Nom du dossier" });
  const txt = el("p.doux"), barre = el("i"), bb = el(".barre", barre); bb.hidden = true;
  const go = btn(album.google ? "Télécharger sur le téléphone" : "Copier sur le téléphone", essayer(async () => {
    const dest = await dossierSortie(nom.value.trim() || album.nom), l = quoi.value === "g" ? gardees : best, rates = []; let n = 0, deja = 0, stop = false;
    nettoyage.push(() => stop = true); go.disabled = true; bb.hidden = false; reveil(true);
    for (const [k, p] of l.entries()) {
      if (stop) break;
      txt.textContent = `Copie ${k + 1} sur ${l.length}`; barre.style.width = 100 * k / l.length + "%";
      try {
        const lots = [], raw = await fichier(p, "raw"), jpg = await fichier(p, "jpg"), corrige = async f => suspecte(p) && album.decalage ? corrigerDates(f, (await lireInfos(f)).infos.posDates, p.date) : f;
        if (sorte.value === "tout") { if (raw) lots.push([p.raw.nom, await corrige(raw)]); if (jpg) lots.push([p.google ? jpg.name : p.jpg.nom, await corrige(jpg)]) }
        else if (jpg) lots.push([p.jpg.nom, await corrige(jpg)]);
        else { const c = await dessiner((await choisirImage(raw, null, 0)).blob, p.infos.orientation, p.quarts || 0, 0); lots.push([racine(p.raw.nom) + ".jpg", ajouterExif(await c.convertToBlob({ type: "image/jpeg", quality: .95 }), p, p.date)]) }
        for (const [f, b] of lots) { const r = await deposer(dest, f, b); r.deja ? deja++ : n++ }
        p.copie = Date.now(); await garder(p);
      } catch (e) { rates.push(`${p.nom} : ${e.message}`); if (e.reconnexion) erreur(e); if (e.arret || /plus de place/.test(e.message)) break }
    }
    reveil(false); go.disabled = false; barre.style.width = "100%";
    txt.textContent = `${mot(n, "fichier copié", "fichiers copiés")}${deja ? `, ${deja} déjà là` : ""}${rates.length ? `. ${mot(rates.length, "échec")} : ${rates.slice(0, 3).join(", ")}` : ", taille vérifiée"}. Dossier : Tri Photos / ${dest.name}.`;
  }), ".fort.large");
  vue.replaceChildren(el(".page", entete(album.google ? "Télécharger" : "Copier sur le téléphone"), el("p.doux", album.google ? "Seules ces photos sont téléchargées, en pleine taille. Google retire le lieu de la prise de vue. L'album apparaîtra dans la Galerie." : "Les originaux restent en place. Chaque dossier apparaît comme un album dans la Galerie."),
    el(".pile", quoi, raws ? sorte : null, nom, go), el("br"), bb, txt,
    album.google ? null : el(".carte", el("h3", "Envoyer sur Google Photos"), el("p.petit.doux", { style: "margin:0" }, "Dans Google Photos : ton profil, Paramètres de Google Photos, Sauvegarde, Sauvegarder les dossiers de l'appareil, puis active ce dossier. L'envoi se fera dès que tu auras du réseau."))));
  if (!SAF) { go.disabled = true; txt.textContent = "Ce navigateur ne peut pas écrire dans un dossier. Ouvre une photo, puis Retoucher, pour la partager." }
};

// ---- Supprimer, seulement ce qui a été validé ----
vues.supprimer = async () => {
  const l = photos.filter(p => p.decision === "jeter"), sauves = new Set(), total = () => l.filter(p => !sauves.has(p)), poids = q => q.reduce((s, p) => s + (p.poidsRaw || 0) + (p.poidsJpg || 0), 0);
  const nonCopiees = photos.filter(p => p.decision !== "jeter" && !p.copie).length, g = el(".grille"), txt = el("p.doux"), b = btn("", essayer(supprimer), ".danger.large");
  const maj = () => { const t = total(); b.textContent = t.length ? `Supprimer définitivement ${mot(t.length, "photo")}` : "Rien à supprimer"; b.disabled = !t.length; txt.textContent = `${mot(t.length, "photo")}${album.google ? "" : ", " + taille(poids(t))}. Touche une photo pour la sauver.` };
  for (const p of l) { const v = vignette(p, () => { sauves.has(p) ? sauves.delete(p) : sauves.add(p); const s = sauves.has(p); v.dataset.e = s ? "garder" : "jeter"; v.querySelector("b").textContent = s ? "Sauvée" : "À jeter"; maj() }); g.append(v) }
  async function supprimer() {
    const t = total(); await decider([...sauves], "garder");
    if (!await demander(`Supprimer ${mot(t.length, "photo")} ?`, `${taille(poids(t))} seront libérés. C'est définitif : ces fichiers ne passent pas par la corbeille du téléphone. Ce qui est déjà sur Google Photos y reste.`, "Supprimer définitivement", ".danger")) return montrer();
    if (!await permis(album.handle)) throw new Error("Sans l'autorisation de modifier le dossier, rien n'est supprimé.");
    b.disabled = true; reveil(true); const faites = [], rates = [];
    for (const [k, p] of t.entries()) {
      b.textContent = `Suppression ${k + 1} sur ${t.length}`;
      try {
        // La carte a pu changer depuis le tri : on vérifie que chaque fichier est bien la photo validée
        const src = [["raw", p.poidsRaw], ["jpg", p.poidsJpg]].filter(([q]) => p[q]), vus = [];
        for (const [q, n] of src) { const f = await (await p.dossier.getFileHandle(p[q].nom)).getFile(), { infos } = await lireInfos(f); if (f.size !== n || (q === (p.raw ? "raw" : "jpg") && !p.infos.sansDate && infos.date !== p.infos.date)) throw new Error("fichier différent de celui que tu as trié, laissé en place"); vus.push(p[q].nom) }
        for (const n of vus) await p.dossier.removeEntry(n);
        faites.push(p);
      } catch (e) { rates.push(`${p.nom} : ${e.name === "NotFoundError" ? "introuvable" : e.name === "NoModificationAllowedError" || e.name === "NotAllowedError" ? "protégé, vérifie le petit verrou de la carte SD" : e.message}`) }
    }
    reveil(false); photos = photos.filter(p => !faites.includes(p));
    await base.ecrire("photos", faites.map(p => [cle(p), undefined])); await base.ecrire("minis", faites.map(p => [cle(p), undefined]));
    if (photos.length) await noterAlbum(); else await base.oublierAlbum(album.id);
    const fin = () => photos.length ? retour() : aller("accueil", {}, true);
    if (!rates.length) { dire(`${mot(faites.length, "photo supprimée", "photos supprimées")}, ${taille(poids(faites))} libérés.`); return fin() }
    vue.replaceChildren(el(".page", el("h1", `${faites.length} supprimées, ${rates.length} laissées`), el("p.doux", { style: "margin-top:12px" }, rates.slice(0, 20).join(" · ")), btn("Continuer", fin, ".fort.large")));
  }
  maj();
  vue.replaceChildren(el(".page", entete("Supprimer"), txt,
    nonCopiees && album.handle ? el(".carte.alerte.petit", `${mot(nonCopiees, "photo gardée n'est", "photos gardées ne sont")} pas encore copiée${nonCopiees > 1 ? "s" : ""} depuis cet album. Elles ne seront pas supprimées, seules celles ci-dessous le sont.`) : null,
    album.handle ? null : el(".carte.alerte", el("h3", "À supprimer à la main"), el("p.petit", { style: "margin:0" }, `${album.zip || album.google ? "L'appli ne peut rien effacer dans Google Photos. Supprime là-bas" : "Ces photos ont été choisies une par une : l'appli ne peut pas les effacer. Supprime dans ta galerie"} : ${l.map(p => (p.raw || p.jpg).nom).join(", ")}`)),
    g, album.handle ? el(".bas", b) : null));
};

// ---- Retouche ----
const CURSEURS = { "Lumière": [["ev", "Exposition", -3, 3, .05], ["ct", "Contraste", -100, 100, 1], ["hl", "Clairs", 0, 100, 1], ["om", "Ombres", 0, 100, 1], ["bl", "Blancs", -100, 100, 1], ["nr", "Noirs", -100, 100, 1]],
  "Couleur": [["te", "Chaleur", -100, 100, 1], ["ti", "Teinte", -100, 100, 1], ["vi", "Vibrance", -100, 100, 1], ["sa", "Saturation", -100, 100, 1]], "Détail": [["cl", "Relief", -100, 100, 1], ["ne", "Netteté", 0, 100, 1]] };
function ecran() { const v = [screen.width, screen.height].map(n => Math.round(n * devicePixelRatio)).sort((a, b) => a - b), rond = n => [720, 1080, 1440, 2340, 2400, 3088, 3120].find(r => Math.abs(r - n) <= 4) || n; return innerWidth > 900 ? [1080, 2340] : v.map(rond) }
vues.retouche = async s => {
  const p = photos.find(x => x.id === s.p); if (!p) return retour();
  const FORMATS = [["Libre", null], ["Fond téléphone", ecran()], ["Fond PC", [3840, 2160]], ["4:5", [4, 5]], ["1:1", [1, 1]], ["3:2", [3, 2]], ["2:3", [2, 3]]];
  let r = { ...NEUTRE, ...(p.retouche || {}) }, onglet = "Lumière", atelier, prevu = false, original = false, format = FORMATS.find(f => f[0] === r.format) || FORMATS[0], fini = false;
  const scene = el(".scene"), cur = el(".curseurs"), ong = el(".onglets"), cadre = el(".cadre", ["0% 0%", "100% 0%", "0% 100%", "100% 100%"].map((c, i) => { const [x, y] = c.split(" "); return el("i", { style: `left:${x};top:${y}`, "data-c": i }) })), att = el("p.attente", "Ouverture de la photo…");
  const sauver = () => { p.retouche = estNeutre(r) ? null : { ...r, format: format[0] }; return garder(p) };
  nettoyage.push(() => { fini = true; atelier?.fermer(); if (atelier) sauver().catch(erreur) });
  vue.replaceChildren(el(".plein", el("header", btn("←", retour, ".rond.nu", { "aria-label": "Retour" }), el("div", el("b", p.nom), el("span.doux", "Appui long : voir l'original")), btn("Terminer", () => finir(), ".fort")), scene, el(".pied", ong, cur)));
  scene.append(att);
  const source = await image(p, 0); if (fini) return; atelier = new Atelier(); atelier.charger(source); att.remove(); scene.append(atelier.toile, cadre);
  const enCadre = () => onglet === "Cadre";
  function dessine() {
    prevu = false; if (fini) return; const c = original ? { ...NEUTRE } : r, t = atelier.rendre(c, 1800, !enCadre() && !original), f = Math.min((scene.clientWidth - (enCadre() ? 32 : 0)) / t.width, (scene.clientHeight - (enCadre() ? 32 : 0)) / t.height);
    t.style.transform = `translate(${-t.width * f / 2}px,${-t.height * f / 2}px) scale(${f})`; cadre.hidden = !enCadre() || original;
    if (enCadre()) { const k = r.crop || [0, 0, 1, 1], W = t.width * f, H = t.height * f, X = (scene.clientWidth - W) / 2, Y = (scene.clientHeight - H) / 2; cadre.style.cssText = `left:${X + k[0] * W}px;top:${Y + k[1] * H}px;width:${k[2] * W}px;height:${k[3] * H}px`; cadre.d = [W, H] }
  }
  const redessine = () => { if (!prevu) { prevu = true; requestAnimationFrame(() => { try { dessine() } catch (e) { erreur(e) } }) } };
  const rapport = () => format[1] && format[1][0] / format[1][1];
  const caler = () => { const q = rapport(); if (!q) { r.crop = null; return } const R = atelier.w / atelier.h, w = Math.min(1, q / R), h = Math.min(1, R / q); r.crop = [(1 - w) / 2, (1 - h) / 2, w, h] };
  const ligne = ([k, n, mn, mx, pas]) => { const o = el("output"), i = el("input", { type: "range", min: mn, max: mx, step: pas, value: r[k], "aria-label": n }), m = () => o.textContent = (r[k] > 0 && mn < 0 ? "+" : "") + String(Math.round(r[k] * 100) / 100).replace(".", ","); i.oninput = () => { r[k] = +i.value; m(); redessine() }; i.ondblclick = () => { i.value = r[k] = 0; m(); redessine() }; m(); return el("label.cur", n, i, o) };
  function panneau() {
    ong.replaceChildren(btn("Auto", () => { r = { ...reglagesAuto(p.m.cle), an: r.an, crop: r.crop }; panneau(); redessine() }), ...[...Object.keys(CURSEURS), "Cadre"].map(n => btn(n, () => { onglet = n; panneau(); redessine() }, "", { "aria-pressed": String(n === onglet) })), btn("Remettre à zéro", () => { r = { ...NEUTRE }; format = FORMATS[0]; panneau(); redessine() }));
    if (!enCadre()) return cur.replaceChildren(...CURSEURS[onglet].map(ligne));
    const [ew, eh] = ecran();
    cur.replaceChildren(el(".onglets", FORMATS.map(f => btn(f[0], () => { format = f; caler(); panneau(); redessine() }, "", { "aria-pressed": String(f === format) }))), ligne(["an", "Redresser", -15, 15, .1]),
      el("p.petit.doux", format[0] === "Fond téléphone" ? `Taille exacte de ton écran : ${ew} × ${eh}. Déplace le cadre sur la partie à garder.` : "Déplace le cadre, ou tire ses coins."));
  }
  let g = null;
  cadre.onpointerdown = e => { e.stopPropagation(); cadre.setPointerCapture(e.pointerId); g = { x: e.clientX, y: e.clientY, k: [...(r.crop || [0, 0, 1, 1])], c: e.target.dataset.c } };
  cadre.onpointermove = e => {
    if (!g) return; const [W, H] = cadre.d, dx = (e.clientX - g.x) / W, dy = (e.clientY - g.y) / H, [x, y, w, h] = g.k, b = (v, a, z) => Math.max(a, Math.min(z, v));
    if (g.c === undefined) r.crop = [b(x + dx, 0, 1 - w), b(y + dy, 0, 1 - h), w, h];
    else {
      const dr = g.c & 1, bas = g.c & 2, fx = dr ? x : x + w, fy = bas ? y : y + h, mw = dr ? 1 - fx : fx, mh = bas ? 1 - fy : fy, q = rapport(); // coin opposé fixe
      let nw = b(dr ? w + dx : w - dx, .08, mw), nh = b(bas ? h + dy : h - dy, .08, mh);
      if (q) { const k = q * atelier.h / atelier.w; nw = Math.min(Math.max(nw, nh * k), mw, mh * k); nh = nw / k } // largeur = k × hauteur, en parts de l'image
      r.crop = [dr ? fx : fx - nw, bas ? fy : fy - nh, nw, nh];
    }
    redessine();
  };
  cadre.onpointerup = cadre.onpointercancel = () => g = null;
  let appui; scene.oncontextmenu = e => e.preventDefault();
  scene.onpointerdown = () => { if (!enCadre()) appui = setTimeout(() => { original = true; redessine() }, 220) };
  scene.onpointerup = scene.onpointercancel = () => { clearTimeout(appui); if (original) { original = false; redessine() } };
  const taillee = new ResizeObserver(redessine); taillee.observe(scene); nettoyage.push(() => taillee.disconnect());
  panneau(); redessine();

  // Rendu final : taille exacte pour un fond d'écran, sinon tous les pixels du recadrage
  const finir = essayer(async () => {
    await sauver(); let ouvrier = null, courant = null, ferme = false;
    const fond = /^Fond/.test(format[0]) && r.crop, t = atelier.rendre(r), agr = fond ? format[1][0] / t.width : 1;
    let W = t.width, H = t.height; if (fond) [W, H] = format[1];
    const net = new OffscreenCanvas(W, H), x = net.getContext("2d"); x.imageSmoothingQuality = "high"; x.drawImage(t, 0, 0, W, H);
    const crop = await createImageBitmap(t); redessine();
    const comp = el(".scene", { style: "flex:none;height:46vh;border-radius:12px;background:#000" }), c = el("canvas"), txt = el("p.petit.doux"), barre = el("i"), bb = el(".barre", barre); bb.hidden = true;
    c.width = W; c.height = H; c.getContext("2d").drawImage(net, 0, 0); comp.append(c);
    let ia = null, force = 0, zoom = false, px = .5, py = .5, avant = false;
    const place = () => { const f = zoom ? 1 / devicePixelRatio * 1.5 : Math.min(comp.clientWidth / W, comp.clientHeight / H), dx = zoom ? -W * f * px : -W * f / 2, dy = zoom ? -H * f * py : -H * f / 2; c.style.transform = `translate(${dx}px,${dy}px) scale(${f})` };
    const compose = () => { const k = c.getContext("2d"); k.globalAlpha = 1; k.drawImage(net, 0, 0); if (ia && !avant) { k.globalAlpha = force; k.drawImage(ia, 0, 0); k.globalAlpha = 1 } };
    let dep = null; comp.onpointerdown = e => { dep = [e.clientX, e.clientY, px, py, e.timeStamp]; comp.setPointerCapture(e.pointerId) };
    comp.onpointermove = e => { if (dep && zoom) { const f = 1.5 / devicePixelRatio; px = Math.max(0, Math.min(1, dep[2] - (e.clientX - dep[0]) / W / f)); py = Math.max(0, Math.min(1, dep[3] - (e.clientY - dep[1]) / H / f)); place() } };
    comp.onpointerup = e => { if (dep && Math.hypot(e.clientX - dep[0], e.clientY - dep[1]) < 10 && e.timeStamp - dep[4] < 400) { if (!zoom) { const b = c.getBoundingClientRect(); px = Math.max(0, Math.min(1, (e.clientX - b.left) / b.width)); py = Math.max(0, Math.min(1, (e.clientY - b.top) / b.height)) } zoom = !zoom; place() } dep = null };
    const regle = el("input", { type: "range", min: 0, max: 100, "aria-label": "Force de l'IA" }), lr = el("label.cur", "Force de l'IA", regle, el("span")); lr.hidden = true; regle.oninput = () => { force = regle.value / 100; compose() };
    const voir = btn("Maintenir : avant", null, ""); voir.hidden = true; voir.onpointerdown = () => { avant = true; compose() }; voir.onpointerup = voir.onpointerleave = voir.onpointercancel = () => { if (avant) { avant = false; compose() } };
    const bIa = btn("Améliorer avec l'IA (grain, léger flou)", essayer(async () => {
      if (courant) { ouvrier.postMessage({ arret: courant }); return }
      const f = Math.min(1, Math.sqrt(12e6 / (W * H))); if (f < 1) dire("Photo très grande : l'IA travaille en 12 millions de pixels.");
      const w = Math.round(W * f), h = Math.round(H * f), n = courant = Date.now(); bIa.textContent = "Arrêter l'IA"; bb.hidden = false; reveil(true);
      ouvrier ||= new Worker("./ia.js", { type: "module" }); ouvrier.onerror = e => { txt.textContent = "L'IA n'a pas pu démarrer : " + (e.message || "réessaie"); fin() };
      const fin = () => { courant = null; bb.hidden = true; reveil(false); bIa.textContent = "Relancer l'IA" };
      ouvrier.onmessage = ({ data: d }) => {
        if (d.n !== n || ferme) return;
        if (d.etape) txt.textContent = d.etape;
        if (d.total) { barre.style.width = 100 * d.fait / d.total + "%"; txt.textContent = `Sur le ${d.moteur}`.replace("le puce", "la puce") + ` : encore ${d.reste > 90 ? Math.ceil(d.reste / 60) + " min" : Math.ceil(d.reste) + " s"}` }
        if (d.annule) { txt.textContent = "Arrêté."; fin() }
        if (d.erreur) { txt.textContent = "L'IA n'a pas pu finir : " + d.erreur; fin() }
        if (d.fini) { ia = new OffscreenCanvas(W, H); const k = ia.getContext("2d"); k.imageSmoothingQuality = "high"; k.drawImage(d.ia, 0, 0, W, H); force = d.force; regle.value = force * 100; lr.hidden = voir.hidden = false; fin(); bIa.hidden = true; compose(); txt.textContent = (d.raisons.length ? `Corrigé : ${d.raisons.join(", ")}. ` : "Cette photo paraissait déjà propre, compare bien. ") + "Touche l'image pour voir de près, règle la force ou mets-la à zéro." }
      };
      ouvrier.postMessage({ n, image: crop, W: w, H: h });
    }));
    const suff = fond ? (format[0] === "Fond PC" ? "_fond-PC" : "_fond") : "_retouche", nomF = p.nom + suff + ".jpg", fab = async () => { avant = false; compose(); return ajouterExif(await new Promise(ok => c.toBlob(ok, "image/jpeg", .95)), p, p.date) };
    const bS = btn("Enregistrer une copie", essayer(async () => {
      bS.disabled = true; try {
        const b = await fab();
        if (!SAF) { telecharger(b, nomF); dire("Copie enregistrée dans les téléchargements."); return }
        const d = await dossierSortie(fond ? "Fonds d'écran" + (format[0] === "Fond PC" ? " PC" : "") : "Retouches"), res = await deposer(d, nomF, b);
        dlg.close(); dire(`Enregistrée dans Tri Photos / ${d.name}.`);
        if (p.decision !== "meilleure") await decider([p], "meilleure");
      } finally { bS.disabled = false }
    }), ".fort");
    let pret = null; const bP = btn("Partager", essayer(async () => {
      if (!pret) { const f = new File([await fab()], nomF, { type: "image/jpeg" }); try { await navigator.share({ files: [f] }) } catch (e) { if (e.name !== "NotAllowedError") throw e; pret = f; bP.textContent = "Toucher encore pour partager" } }
      else { const f = pret; pret = null; bP.textContent = "Partager"; await navigator.share({ files: [f] }) }
    })); bP.hidden = !navigator.canShare?.({ files: [new File([""], "a.jpg", { type: "image/jpeg" })] });
    txt.textContent = `${W} × ${H}` + (atelier.reduite ? " (réduite : limite graphique du téléphone)" : "") + (agr > 1.05 ? `. Le recadrage est petit : agrandi ${agr.toFixed(1).replace(".", ",")} fois, l'IA aidera.` : "");
    dlg.replaceChildren(el(".pile", comp, txt, bb, lr, voir, bIa, bS, bP, btn("Revenir à la retouche", () => dlg.close(), ".nu")));
    dlg.onclose = () => { ferme = true; ouvrier?.terminate(); crop.close(); reveil(false) }; dlg.showModal(); place();
  });
};

// ---- Démarrage, mode sans internet et mises à jour ----
const horsLigne = t => { etatHorsLigne = t; const e = document.getElementById("horsligne"); if (e) e.textContent = t };
async function demarrer() {
  navigator.storage?.persist?.().catch(() => {});
  if (!("serviceWorker" in navigator)) return horsLigne("Ce navigateur ne garde pas l'appli pour l'utiliser sans internet.");
  const deja = !!navigator.serviceWorker.controller;
  try {
    const reg = await navigator.serviceWorker.register("sw.js", { updateViaCache: "none" });
    navigator.serviceWorker.onmessage = ({ data: d }) => { if (d.total && !deja) horsLigne(`Téléchargement pour le mode sans internet : ${Math.round(100 * d.fait / d.total)} %. Reste connecté.`) };
    navigator.serviceWorker.oncontrollerchange = () => { if (!deja && (history.state?.v || "accueil") === "accueil" && !document.querySelector(".barre")) location.reload(); else horsLigne("Prête à l'emploi sans internet.") };
    if (deja) {
      horsLigne("Prête à l'emploi sans internet.");
      const neuf = w => w?.addEventListener("statechange", () => { if (w.state === "installed") horsLigne("Nouvelle version prête : elle s'ouvrira au prochain lancement.") });
      reg.addEventListener("updatefound", () => neuf(reg.installing));
    } else (reg.installing || reg.waiting)?.addEventListener("statechange", e => { if (e.target.state === "redundant") horsLigne("Le téléchargement pour le mode sans internet a échoué : rouvre l'appli avec du réseau.") });
  } catch (e) { horsLigne("Le mode sans internet n'a pas pu s'installer : rouvre l'appli avec du réseau."); console.error(e) }
}
if (!history.state) history.replaceState({ v: "accueil" }, "");
(async () => {
  const g = await google.retourConnexion().catch(e => ({ retour: { v: "accueil" }, erreur: e.message }));
  if (g) history.replaceState(g.retour || { v: "accueil" }, "", location.pathname); // retire l'accès de l'adresse
  await montrer(); if (g?.erreur) dire(g.erreur, 6000);
})(); demarrer();
