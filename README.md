# Tri Photos

Aide au tri des photos d'une sortie (montagne, voyage…), **100 % locale et gratuite** :
aucune photo n'est envoyée sur internet par l'appli, et ça marche hors connexion une fois installé.

- Importe la carte SD, repère les photos **floues, noires ou cramées sans espoir** (en lisant les vraies données du capteur RAW)
- Regroupe les **rafales et photos similaires**, propose les **meilleures** (IA locale : note esthétique + variété des scènes)
- Diaporama en pleine qualité pour valider en quelques touches : **S** meilleure · **G** garder · **X** supprimer
- **Retoucher** (touche **E**) : exposition, contraste, hautes lumières, ombres, blancs, noirs, température, teinte, vibrance, saturation, clarté, netteté, redresser et rogner (formats 16:9, 4:5, 1:1…), développés depuis le RAW ; bouton « Récupérer le cramé » et zones perdues en rouge ; copie JPEG pleine résolution dans `_TRI\retouches`
- **Photos similaires** : bandeau dans la visionneuse et touches **↑ ↓** pour comparer les doublons
- Photos couchées **redressées automatiquement** quand l'appareil n'a pas noté l'orientation, et boutons ⟲ ⟳ (touche **P**)
- **Sélection multiple** (clic, Maj+clic, tout un moment) puis **Envoyer sur Google Photos** : un dossier avec seulement ces photos, et Google Photos s'ouvre pour les y glisser
- Export : meilleures en **RAW original + JPEG retouché**, fonds d'écran PC et téléphone, Instagram, et un dossier prêt pour **Google Photos** avec seulement les photos gardées
- Lit les RAW Nikon (NEF), Canon, Sony, Fuji, Olympus, Panasonic, DNG, et les JPEG, PNG, WebP et HEIC
- **Depuis Google Photos** : tu choisis des photos dans la fenêtre de Google, tu fais un premier tri sur des versions réduites, et seules celles que tu gardes sont téléchargées en pleine taille
- **Export Google Photos** : lit les archives Google Takeout sans les décompresser et range les photos par album ; repère aussi les captures d'écran et les copies de moins bonne qualité
- **Dates** : repère les séries mal datées (horloge repartie à l'an 2000 quand la batterie est vide, date dans le futur, plein jour en pleine nuit) et les recale d'un coup, d'après une heure que tu connais ou les photos du téléphone
- **Carte** des photos : GPS du téléphone, lieu estimé pour l'appareil photo d'après les photos prises au même moment, ou placé à la main
- **Amélioration IA** en pleine taille : « ✨ Améliorer les meilleures » repère celles qui ont du grain ou un léger flou (anciens téléphones) et propose une version corrigée ; tu compares avant/après (touche **I**) et tu gardes ou refuses. L'original n'est jamais modifié
- **Fonds d'écran** téléphone et PC : meilleures photos rognées à la taille de l'écran, grain et léger flou corrigés par une IA locale (Real-ESRGAN)

## Installer (Windows, sans droits administrateur)

1. Ouvre **PowerShell** (touche Windows, tape `PowerShell`, Entrée).
2. Colle cette ligne, puis Entrée :

```powershell
irm https://raw.githubusercontent.com/camilbounader/tri-photos/main/installer.ps1 | iex
```

3. Attends la fin (10 à 20 min la première fois, surtout pour l'IA). Une icône **Tri Photos** apparaît sur le bureau.

L'installation se fait avec internet ; ensuite l'appli fonctionne hors connexion.
Si l'IA n'a pas pu s'installer, l'accueil de l'appli propose un bouton **Installer l'IA** pour réessayer (le détail est noté dans `%LOCALAPPDATA%\TriPhotos\installation_ia.log`).
Avec une carte graphique NVIDIA, l'IA utilise la carte (rapide) ; sinon le processeur (plus lent, mais ça marche).
Relancer la même ligne répare ou réinstalle l'appli.

## Utiliser

- Double-clic sur l'icône **Tri Photos** : l'appli s'ouvre dans le navigateur. La petite fenêtre noire réduite dans la barre des tâches doit rester ouverte pendant le tri.
- Insère la carte SD : elle est détectée, clique sur **Importer et trier**. Ou choisis un dossier déjà copié. Tu peux aussi glisser un dossier sur l'icône.
- Tes décisions sont enregistrées au fur et à mesure : tu peux reprendre plus tard depuis l'accueil.
- **Exporter** crée, dans `_TRI\export` à côté des photos : `meilleures`, les formats, `a_envoyer_google_photos` (à glisser sur photos.google.com) et la liste des photos à supprimer. Rien n'est jamais effacé automatiquement.
- **Trier depuis le téléphone** : le calcul reste sur le PC, le téléphone (même Wi-Fi ou partage de connexion) sert d'écran de tri.
- **Réglages** : sévérité du tri, variété de la sélection, retouche, formats. Pour avoir les mêmes réglages sur deux PC, choisis un dossier Google Drive partagé comme « dossier de partage des réglages ».

Les mises à jour s'installent toutes seules au lancement quand il y a internet.

## Trier un album directement depuis Google Photos

Accueil, **Depuis Google Photos…** : la page explique l'accès Google à créer (une seule fois), puis les étapes.

- L'accès est en lecture, limité aux photos que tu choisis. Le fichier d'accès et la connexion restent dans `%LOCALAPPDATA%\TriPhotos`.
- Google retire la **position GPS** des fichiers téléchargés ainsi. Pour garder le lieu, ou pour toute la bibliothèque, passe par Takeout. Ne remplace pas tes originaux en ligne par ces fichiers.
- Si Google donne un JPEG à la place d'un RAW, ou une photo plus petite qu'annoncé, l'appli le signale.
- Les suppressions en ligne se font à la main, avec une recherche par nom de fichier.

## Trier Google Photos et faire des fonds d'écran

1. Sur [takeout.google.com](https://takeout.google.com), exporte Google Photos en `.zip` et télécharge toutes les archives dans un même dossier, sans les décompresser.
2. Accueil, **Export Google Photos…** : choisis ce dossier. Les albums sont copiés dans `Albums Google Photos`, à côté des archives (prévois autant de place libre que la taille de l'export). Si une archive manque, ajoute-la et relance : ce qui est fait n'est pas refait.
3. Ouvre chaque album et valide les suggestions.
4. **Fonds d'écran** : règle tes écrans, choisis les albums, puis « Créer ». « Retirer » range un fond dans `Écartés`.
5. **Suppressions** : un lien direct vers chaque photo à supprimer en ligne, à faire à la main (Google ne permet pas aux applis de supprimer).

## Corriger les dates et voir la carte

1. Accueil, **Dates** : les albums avec un problème sont en haut. Clique sur « Corriger ».
2. Si l'album contient aussi des photos de téléphone, « Chercher » compare les paysages et propose l'heure. Sinon, choisis une photo dont tu connais l'heure et donne-la : les écarts entre photos étant justes, toute la série suit.
3. Regarde le résultat, puis « Appliquer ». « Revenir à la date de l'appareil » annule.
4. Exporte ou envoie : les **copies** portent la bonne date, donc Google Photos les classe au bon endroit. L'image n'est pas recompressée et tes originaux ne changent pas.
5. Accueil, **Carte** : clique sur une vignette pour valider un lieu estimé ou replacer des photos. Un lieu validé est écrit dans les JPEG retouchés, pas dans les copies des originaux.

Le fond de carte a besoin d'internet : le serveur de cartes (OpenStreetMap ou IGN) voit la zone affichée, jamais tes photos.

## Version téléphone (Android, Chrome)

Dossier `telephone/` : une appli web installable, indépendante de l'appli PC. Tout le calcul se fait sur le téléphone, hors connexion après la première ouverture.

- Ouvre une **carte SD** (adaptateur USB) ou un **album du téléphone**, RAW Nikon compris (elle utilise la grande image JPEG rangée dans le RAW, pas les données du capteur)
- **Trie un album Google Photos avant de le télécharger** : photos cochées dans la fenêtre de Google, tri sur versions réduites, seules les photos gardées sont téléchargées. Demande internet et un client Google « Application Web » (`CLIENT` dans `telephone/google.js`, adresse de retour `https://camilbounader.github.io/tri-photos/telephone/`). Si Google refuse la lecture directe, les images passent par `/api/photos-google` du dépôt nebuleuse, qui ne garde rien
- Ouvre un **album Google Photos déjà téléchargé** : dans Chrome, photos.google.com, l'album, ⋮, « Tout télécharger », puis choisis le fichier `.zip` dans l'appli (lu sans être décompressé)
- Ou des photos choisies une par une, par paquets de 100 (limite d'Android) qui s'ajoutent au même tri
- Propose les ratées, les semblables et les meilleures avec les règles de l'appli PC, sans CLIP ni note esthétique
- Copie les photos gardées, corrige la date des copies si l'appareil est revenu à l'an 2000, supprime **seulement** les photos validées (définitif, sans corbeille)
- Retouche, recadre à la taille de l'écran et améliore par IA (Real-ESRGAN) ; l'original n'est jamais modifié
- Sur iPhone : photos choisies une par une, copies à télécharger ou partager, pas de suppression

Après un changement dans `telephone/`, lance `python3 outils/version_telephone.py` : c'est ce qui met à jour les téléphones.

## Tests

`python -m unittest discover tests`

## Désinstaller

Supprime le dossier `%LOCALAPPDATA%\TriPhotos` et l'icône du bureau. Tes photos et leurs dossiers `_TRI` ne sont pas touchés.
