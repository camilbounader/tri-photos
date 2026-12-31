// Mémoire de l'appli sur le téléphone : albums, décisions, vignettes. Rien ne part sur internet.
let bd;
const ouvrir = () => bd ||= new Promise((ok, ko) => {
  const r = indexedDB.open("tri-photos", 1);
  r.onupgradeneeded = () => { for (const s of ["albums", "photos", "minis", "divers"]) r.result.createObjectStore(s) };
  r.onsuccess = () => ok(r.result); r.onerror = () => { bd = null; ko(r.error) };
});
const requete = r => new Promise((ok, ko) => { r.onsuccess = () => ok(r.result); r.onerror = () => ko(r.error) });
const plage = album => IDBKeyRange.bound([album], [album, []]);
export const lire = async (s, k) => requete((await ouvrir()).transaction(s).objectStore(s).get(k));
export const tous = async (s, album) => requete((await ouvrir()).transaction(s).objectStore(s).getAll(album ? plage(album) : undefined));
export async function ecrire(s, paires) { // paires [clé, valeur] ; valeur undefined = effacer
  const t = (await ouvrir()).transaction(s, "readwrite"), o = t.objectStore(s);
  for (const [k, v] of paires) v === undefined ? o.delete(k) : o.put(v, k);
  return new Promise((ok, ko) => { t.oncomplete = () => ok(); t.onerror = t.onabort = () => ko(t.error) });
}
export async function oublierAlbum(id) {
  const t = (await ouvrir()).transaction(["albums", "photos", "minis"], "readwrite");
  t.objectStore("albums").delete(id); t.objectStore("photos").delete(plage(id)); t.objectStore("minis").delete(plage(id));
  return new Promise((ok, ko) => { t.oncomplete = () => ok(); t.onerror = t.onabort = () => ko(t.error) });
}
