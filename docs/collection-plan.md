# Collection & investissement — plan

*Rédigé le 2026-08-30, contre la base live : 11 666 annonces, 57 boutiques,
809 produits canoniques, 12 654 observations depuis le 2026-07-20.*

Le fleet répond à « qu'est-ce qui se vend, et à combien ». Ce document planifie
la moitié manquante : **qu'est-ce que j'ai acheté, où est parti l'argent, ce
qui est encore scellé, et combien ça vaut aujourd'hui**.

Rien ici n'est implémenté. C'est la note de conception à relire avant d'écrire
la première ligne, dans la lignée de `docs/curation-plan.md`.

---

## 1. Ce que la brique existante donne déjà gratuitement

Trois choses sont déjà construites et portent tout le projet :

- **`canonical_products` est exactement la notion de « produit » dont une
  collection a besoin.** Un display ME05 FR n'est pas « le display de
  gamesavenue » : c'est *une chose*, avec 28 prix. Un objet possédé qui pointe
  sur un `canonical_id` hérite de tout le tableau de prix sans une seule requête
  nouvelle vers un site.
- **`observations` est déjà l'historique de prix.** « Combien ça vaut » pour du
  scellé se lit dans une table qui se remplit toute seule 288 fois par jour.
- **`queries.canonical_stats` calcule déjà « prix mini »** — le minimum sur les
  membres dont la *dernière* observation est commandable. C'est précisément le
  chiffre de valorisation d'un produit scellé. Voir `CLAUDE.md` → « Les deux
  colonnes de prix sont deux questions différentes ».

Deux limites mesurées, à connaître avant de promettre un graphique :

- **386 des 809 groupes** ont aujourd'hui une observation récente, valorisée et
  commandable. Un objet lié à un des 423 autres n'a pas de prix marché : il
  tombera sur la saisie manuelle. C'est le cas normal pour un produit épuisé —
  donc pour une bonne part de ce qui a de la valeur.
- **L'historique a six semaines et 1,08 observation par annonce** (637 annonces
  seulement en ont plus d'une). Une courbe « valeur du portefeuille dans le
  temps » serait aujourd'hui une droite. La table est bonne, elle est juste
  jeune : construire la courbe maintenant, l'afficher quand elle dit quelque
  chose.

---

## 2. Où vivent les données — `state/collection.db`, un fichier à part

**Décision : une base SQLite distincte, pas de nouvelles tables dans
`history.db`.** Quatre raisons, dans l'ordre de leur poids :

1. **C'est la seule donnée irremplaçable du projet.** `history.db` se
   reconstruit : `--backfill` la ré-amorce depuis `state/*.json`, `--reclassify`
   et `--remap` en réécrivent des pans entiers. Perdre la curation fait mal mais
   est borné. Une collection ne se reconstruit à partir de rien. Valeur
   différente ⇒ sauvegarde différente, et un fichier séparé fait de « copie
   hors-boîte » un `rsync` d'une ligne sur un fichier de quelques centaines de
   ko.
2. ~~**Le miroir fly.io est une copie de `history.db` cuite dans une image
   Docker servie sur l'internet public.**~~ *Caduc au 2026-09-01 : fly.io est
   retiré, il n'y a plus de miroir (§7).* L'argument était que des prix d'achat
   dans ce fichier, c'était un `scripts/deploy-to-fly.sh` qui publiait un relevé
   financier. Il ne tient plus, et il est laissé ici parce que la forme du
   raisonnement survit à l'hôte : dès qu'une copie de `history.db` part
   quelque part, l'exclusion doit être l'absence d'une ligne de copie et pas une
   étape de nettoyage qu'un refactor futur peut oublier silencieusement. Les
   raisons 1, 3 et 4 suffisent de toute façon à garder le fichier séparé.
3. **La connexion d'écriture peut attacher `history.db` en lecture seule**
   (`ATTACH 'file:…history.db?mode=ro' AS h`). Les routes collection deviennent
   alors *structurellement* incapables d'écrire dans la base de prix — le même
   argument que `web/db.py` fait déjà pour les pages de lecture : ce n'est pas
   une promesse, c'est le moteur qui refuse.
4. `--reclassify` réécrit 11 k lignes en lot. On ne met pas des écritures
   comptables dans le fichier qui subit ça.

**Le coût, et il est réel :** les clés étrangères ne traversent pas les bases.
`collection.items.canonical_id` est donc une référence *non contrainte*, résolue
à la lecture par `history.resolve_canonical` — ce que fait déjà chaque lecture
existante à cause des pierres tombales de `merge`, donc rien de neuf. Un
`canonical_id` qui pointe sur un groupe fusionné suit la chaîne ; un groupe qui
disparaîtrait pour de bon laisse l'objet « non lié », état déjà prévu.

Le ladder de migrations est copié sur `scraper/history.py` (`PRAGMA
user_version`, migrations ordonnées, `BEGIN IMMEDIATE`) — même forme, mêmes
pièges connus, aucune invention.

---

## 3. Le modèle

Le besoin exprimé mélange trois objets distincts. Les séparer est 80 % du
travail de conception.

### `orders` — l'argent qui sort

Un achat : date, boutique, ce que la banque a vu.

```
id, placed_on, site, shop_label, external_ref
currency, items_total, shipping, fees, discount, total
total_eur                 -- figé au taux du jour de l'achat
status, note
```

- `site` pointe sur un scraper connu quand la boutique en est un (57
  disponibles) ; `shop_label` couvre Vinted, une bourse, un particulier.
- **`total_eur` est figé à l'achat**, jamais recalculé — exactement la règle de
  `observations.price_eur` : c'est un fait historique, pas une conversion du
  jour. `fx.to_eur` fait déjà le calcul.
- **`items_total + shipping + fees - discount` doit réconcilier avec `total`.**
  Stocker les deux et afficher un avertissement quand ils divergent coûte trois
  lignes et attrape toutes les fautes de frappe.
- `status` : `commandé | payé | expédié | reçu | annulé | remboursé`. Voir §4.2.

### `items` — une unité physique possédée

```
id, order_id (nullable), lot_key
label
canonical_id (nullable), listing_id (nullable)
game, set_code, product_type, language     -- dénormalisés
unit_cost, unit_cost_eur                   -- quote-part de la commande, port inclus
state, acquired_on, opened_on
storage, note
```

- **Une ligne = une unité physique. Pas de colonne `quantity`.** Acheter 4
  displays crée 4 lignes partageant un `lot_key`. L'argument est que les états
  divergent — on en ouvre un, on en vend un, on en garde deux — et que toute
  alternative finit par implémenter une opération de scission de toute façon. Le
  formulaire de saisie prend une quantité et se déplie : on ne tape jamais
  quatre fois.
- **Les quatre champs de classification sont dénormalisés dans l'objet.** Un
  objet non lié à un groupe canonique reste alors filtrable et regroupable
  (« combien j'ai en ME05 »), et un `--remap` qui déplace un groupe ne réécrit
  jamais un enregistrement comptable.
- `state` : `scellé | ouvert | vendu | gradé | offert | perdu`.
- **L'allocation du port** : `unit_cost` = part du `items_total` + quote-part du
  `shipping`/`fees` au prorata du prix. Sans ça, le coût de revient est
  systématiquement sous-évalué, et « ce display m'a coûté 189 € » est faux de
  8 €. Le calcul est fait une fois, à l'enregistrement de la commande, et stocké
  — pas recalculé à la lecture, sinon ajouter une ligne à une vieille commande
  réécrit le passé.

### `valuations` — un prix saisi à la main

```
id, scope ('canonical'|'item'), canonical_id|item_id
source ('cardmarket'|'vente_comparable'|'manuel')
amount, currency, amount_eur, checked_on, url, note
```

- **Par défaut la valorisation s'attache au *produit canonique*, pas à
  l'objet.** On saisit le prix Cardmarket de « display ME05 FR » une fois, et
  les quatre exemplaires possédés en héritent. Le `scope='item'` existe pour les
  exceptions : une boîte abîmée, une carte gradée.
- **La valorisation *marché* (issue des scrapers) n'est jamais stockée.** C'est
  une requête sur `observations`, calculée à la demande — la raison de
  `/boutiques` : un rollup est une seconde copie des règles, qui périme dès la
  prochaine fusion de groupes.
- `checked_on` est obligatoire. Un prix manuel pourrit ; voir §4.6.

### `cards` — les cartes sorties d'un produit

```
id, item_id (le produit qui l'a produite), name, set_code, number,
language, variant, grade, grading_cost, state, cardmarket_url
```

Plus, sur l'ouverture, **une ligne « vrac »** : « le reste : ~190 cartes,
estimé 8 € ». C'est la différence entre un outil utilisé trois semaines et un
outil utilisé trois ans. Saisir 200 cartes à la main après chaque display ne se
fera pas ; saisir les 4 chases et une ligne de vrac, si.

### `sales` — l'argent qui rentre

```
id, item_id|card_id, sold_on, channel, gross, fees, shipping_paid,
net, net_eur, note
```

Sans cette table, le total du portefeuille devient faux le jour de la première
vente. Voir §4.3.

---

## 4. Ce qui manquait à la demande

Douze points, du plus structurant au plus accessoire. Les quatre premiers
changent le schéma ; les rejeter est un choix, les oublier est un bug.

### 4.1 — Le prix boutique n'est pas la valeur de revente

**C'est le point le plus important du document.** Le « prix mini » des scrapers
est un *prix d'achat en boutique* : ce que ça coûterait de le racheter, marge du
détaillant incluse. Ce n'est pas ce qu'on en tirerait en le vendant. Sur du
scellé Pokémon en France, la revente entre particuliers tourne nettement sous
l'étagère.

Un tableau de bord qui additionne des prix boutique et appelle ça « la valeur de
ma collection » flatte le portefeuille de façon systématique — et c'est
exactement l'erreur que fait la plupart des trackers.

**Conséquence de conception : deux colonnes, jamais une.**

| | source | fraîcheur | question à laquelle elle répond |
|---|---|---|---|
| **Coût de remplacement** | scrapers, automatique | toujours à jour | « combien pour le racheter ? » |
| **Valeur de revente** | Cardmarket, saisie manuelle | se dégrade | « combien si je vends ? » |

Le total « ± » (plus-value) se calcule sur la seconde. La première sert à
décider un rachat et à repérer les bonnes affaires sur ce qu'on possède déjà.

### 4.2 — Les précommandes : engagé, pas encore reçu, parfois pas encore débité

Tout ce projet tourne autour de la précommande. Une commande passée en août pour
une sortie de novembre n'est pas dans le même état qu'un colis reçu, et beaucoup
de boutiques françaises ne débitent qu'à l'expédition. Trois questions distinctes
en découlent, et le tableau de bord doit les afficher séparément :

- **dépensé** (débité, reçu ou non),
- **engagé** (commandé, pas encore débité),
- **attendu** (payé, pas encore reçu) — c'est aussi la liste « qu'est-ce que
  j'attends ? », utile toutes les semaines.

Et le corollaire : **annulations et remboursements**. Une précommande annulée
par la boutique est un cas courant, pas un cas limite. Sans les états
`annulé`/`remboursé`, l'argent reste compté comme dépensé pour toujours.

### 4.3 — Les sorties : ventes, échanges, cadeaux

La demande couvre l'argent qui sort et la valeur latente, mais pas l'argent qui
rentre. Il faut :

- **plus-value réalisée** (vente) vs **latente** (ce qu'on détient),
- un échange : sortie et entrée sans mouvement d'argent, coût de revient reporté,
- un cadeau reçu : coût 0, valeur non nulle — sinon il gonfle la performance.

### 4.4 — Le coût de revient à l'ouverture, et « est-ce que ça valait le coup ? »

En ouvrant un display à 200 €, on obtient 200 cartes. Il faut décider ce que
devient le coût de revient. **Recommandation : il ne se ventile pas.** Le
contenant reste l'unité de coût, et les cartes sont son *produit*. La valeur d'un
objet ouvert devient « somme des cartes notables saisies + vrac ».

Ça a l'air d'un détail comptable, et c'est en fait la fonctionnalité que la
demande décrit sans la nommer. « Quel produit m'a donné quelles cartes »
+ « coût du contenant » = **le rapport d'ouverture** : ce display m'a coûté
189 €, il a rendu 240 € de cartes. Répété sur dix displays, ça répond à la vraie
question — *faut-il ouvrir ou garder scellé ?* — avec ses propres données plutôt
qu'avec l'avis d'un forum.

### 4.5 — Les cartes à l'unité n'ont aucune source de prix ici

Aucun scraper ne suit les singles : `sites/japondemande.py` les *exclut*
explicitement. La valorisation carte par carte est donc **100 % manuelle** dans
le périmètre actuel.

Deux conséquences : ne saisir que les cartes notables (§3), et savoir qu'il
existe une porte de sortie plus tard — `pokemontcg.io` (gratuit, données de
cartes Pokémon *et* prix Cardmarket/TCGplayer dans la réponse) et `TCGdex`
couvrent le sujet sans écrire un scraper. À n'évaluer que si la saisie manuelle
devient pénible à l'usage : le schéma `cards` doit juste garder de quoi
accrocher un identifiant externe le jour où la question se pose.

### 4.6 — Un prix manuel pourrit, et c'est ça le vrai travail récurrent

La demande dit « pouvoir mettre à jour facilement à la main ». Le vrai besoin
n'est pas le formulaire — c'est **savoir quoi mettre à jour**. D'où
`checked_on`, un badge « saisi il y a 4 mois » (le motif exact du badge
« périmée » à 48 h qui existe déjà), et surtout une **file de revérification
triée par ancienneté × valeur** : les dix lignes qui bougent le plus le total
d'abord. Vingt minutes par mois au lieu d'un tableau qu'on n'ouvre plus.

### 4.7 — Cardmarket n'a pas d'API grand public

Leur API demande une application enregistrée et un compte adapté ; scraper le
site est contraire à leurs CGU et ils y veillent. **La saisie manuelle est donc
le bon choix, pas un pis-aller.** Ce qu'on peut faire pour la rendre indolore :

- stocker l'URL Cardmarket **au niveau du produit canonique** — un lien à
  retrouver une fois, réutilisé par tous les exemplaires ;
- un champ qui accepte `12,34 €` tel que copié, sans reformatage
  (`deals.parse_price` le lit déjà) ;
- le lien s'ouvre dans un onglet et le formulaire de retour est sur la même page.

### 4.8 — Reprendre l'historique d'achats déjà passés

Le point d'abandon d'un outil comme celui-ci, c'est la saisie initiale. Deux
leviers, tous deux peu coûteux :

- **un import CSV** (l'export de commandes d'une boîte mail, ou un tableur déjà
  tenu) ;
- surtout, **un bouton « ajouter à ma collection » sur `/p/{id}` et
  `/produit/{id}`**. Une grande partie des achats passés vient de boutiques déjà
  scrapées : le nom, l'URL, le prix, le jeu, l'extension et le lien canonique
  sont déjà là. La saisie tombe à : la date et ce qu'on a payé.

### 4.9 — Les autres, plus courts

- **Frais de gradation** : une soumission PSA est un investissement, et une
  carte gradée n'est plus le même produit. `grade` + `grading_cost` sur `cards`.
- **Emplacement de stockage** : un champ texte. Trivial, et il fait gagner du
  temps réel dès 30 boîtes.
- **Concentration par extension** : « tu as 1 400 € sur ME05 ». Une requête,
  une ligne à l'écran, et c'est la seule mesure de risque qui compte pour un
  portefeuille de cartes.
- **Photos / preuve d'achat** : utile pour l'assurance et la revente, **mais pas
  dans SQLite** — quelques mégaoctets de blobs dans un fichier que `--backup` et
  la copie hors-boîte recopient en entier à chaque fois. Chemin de fichier sur le
  disque, ou hors périmètre.
- **Lien avec les salons de bonnes affaires existants** : une alerte pour un
  produit déjà possédé pourrait porter « tu en as 2, payés 189 € ». C'est
  gratuit une fois le lien canonique posé, et ça transforme l'alerte en décision.
  Symétriquement, une *wishlist* de collection peut alimenter `watchlist.json`
  au lieu d'être une seconde liste tenue à la main.

---

## 5. Comment une valeur est calculée, et pourquoi il faut le dire

Pour un objet scellé, la valeur retenue est **le premier échelon disponible** :

1. une valorisation manuelle liée à *cet objet* (boîte abîmée, exemplaire gradé) ;
2. une valorisation Cardmarket liée à son *produit canonique*, si `checked_on`
   est plus récent que N jours ;
3. le **plancher marché** : minimum de `price_eur` sur les membres du groupe dont
   la dernière observation est commandable — `queries.canonical_stats`, déjà
   écrit. C'est un coût de remplacement (§4.1) ;
4. à défaut, le prix d'achat, explicitement signalé comme « non valorisé ».

**Tout total affiché doit dire de quels échelons il est fait :**

> Valeur estimée : 3 480 € — dont 2 100 € Cardmarket (saisi il y a ≤ 30 j),
> 1 210 € au prix boutique, 170 € au prix d'achat faute de mieux.

C'est la règle d'honnêteté de `/boutiques` (« 178 produits comparables sur 732
groupes », imprimé au-dessus du tableau) appliquée à de l'argent. Un chiffre
unique sans provenance est un chiffre auquel on finit par ne plus croire.

---

## 6. Les écrans

Tous écrivent, donc tous vivent derrière `admin_guard`, dans un routeur monté
seulement quand `WEB_ADMIN_ENABLED=1` — c'est-à-dire partout où la base est la
base vivante, ce qui depuis le retrait de fly.io veut dire partout. Le réglage
reste pour un hôte qui n'en lirait qu'une copie. Même quarantaine que `/admin`,
pour la même raison.

| Route | Ce qu'elle répond |
|---|---|
| `/collection` | investi / valeur estimée / ± ; répartition par jeu, par état, par extension ; « engagé » et « attendu » à part |
| `/collection/commandes` | les commandes, par boutique et par période, avec l'alerte de réconciliation |
| `/collection/objets` | l'inventaire, triable par ±, badges « non lié » et « prix périmé » |
| `/collection/objet/{id}` | un objet : coût, échelon de valorisation utilisé, courbe de prix du groupe, lien Cardmarket, et — s'il est ouvert — ce qu'il a rendu |
| `/collection/ouverture/{item_id}` | saisir les cartes sorties + la ligne de vrac |
| `/collection/a-verifier` | la file de revérification (§4.6) — l'écran le plus utile après le tableau de bord |
| `/collection/lier/{item_id}` | rattacher un objet à un groupe canonique |

Rien à inventer côté UI : `/collection/lier` est `/admin/produit/{id}/rattacher`
avec une autre cible (`queries.search_canonicals` fait déjà la recherche), la
courbe réutilise `/api/p/{id}/historique.json` et `chart.umd.js` déjà vendu, la
file de revérification est `/admin/verifier` avec un autre prédicat.

---

## 7. La consultation à distance — tranché : on a changé d'hébergement

*Résolu le 2026-08-31, fait le 2026-09-01. Le plan de bascule est dans
**`docs/hosting-plan.md`** ; l'arrangement en service est dans `docs/web.md` →
**Hosting it on the public internet**.*

Le problème posé ici était que le site tourne à deux endroits et qu'**un seul
peut écrire** : la collection aurait été consultable sur fly.io avec un jour de
retard et modifiable seulement à la maison — soit exactement l'inverse de ce
qu'on veut d'un inventaire qu'on ouvre en boutique, le téléphone à la main.

La réponse retenue ne choisit pas entre les options : elle supprime la
contrainte. **Le site a quitté fly.io et est servi depuis la boîte via un tunnel
sortant** — Tailscale Funnel, sur `https://prix.taile65c14.ts.net` : aucun port
ouvert sur la box, l'IP de la maison jamais publiée. Il n'y a plus qu'un seul
hôte, il lit la base vivante, et `/admin` y est monté. Trois conséquences pour ce
document :

- le miroir disparaît, donc §2 (« le miroir fly.io est une copie servie sur
  l'internet public ») perd son urgence — `state/collection.db` reste malgré
  tout un fichier séparé, pour les trois autres raisons qui y sont données ;
- la valeur affichée n'a plus 24 h de retard ;
- ~~**une condition préalable apparaît**~~ *— faite.* `admin_guard` demandait
  seulement d'être *membre du serveur Discord*, ce qui convient à de la curation
  sur une boîte en LAN et pas à un relevé d'achats sur un hôte public. La liste
  blanche `WEB_ADMIN_DISCORD_IDS` a été livrée avant la bascule (PR #120) et est
  active sur la boîte : la phase A n'a plus de préalable d'hébergement devant
  elle.

---

## 8. Découpage

Chaque phase est une PR sous la boucle standard, testable et utile seule.
Précédées de la bascule d'hébergement (`docs/hosting-plan.md`), dont seule la
liste blanche `admin_guard` est bloquante — faite, comme la bascule elle-même.

- ~~**Phase A — la colonne vertébrale.**~~ **Faite le 2026-09-01.**
  `state/collection.db` + le ladder de migrations, `orders`, `items`,
  `valuations`, l'allocation du port, la valorisation à échelons (§5), le tableau
  de bord, `/collection/objets`, le rattachement, et le bouton « ajouter à ma
  collection » depuis `/p/{id}`. Ni cartes, ni ventes. Le mode d'emploi est dans
  **`docs/collection.md`**. Quatre écarts par rapport à ce qui est écrit ci-dessus,
  tous assumés :
  - **`/collection/objet/{id}` est livré aussi**, bien qu'il figure au §6 et pas
    dans cette liste : c'est là que vit le formulaire d'estimation, sans lequel les
    échelons 1 et 2 de la §5 n'ont jamais rien à lire.
  - **La saisie d'une commande est livrée aussi**, pour la raison symétrique :
    sans elle, `items` reste vide et il n'y a rien à valoriser.
  - **`/collection/lier/{item_id}` s'appelle `/collection/objet/{id}/lier`**, pour
    coller à `/admin/produit/{id}/rattacher` dont il est la copie.
  - **La fenêtre de fraîcheur des §5 et §4.6 est une seule constante** de 30 jours
    (`collection.VALUATION_FRESH`), et un échelon périmé est *indisponible*, pas un
    plancher où la descente s'arrête : une boîte estimée en janvier dont le groupe a
    été revérifié la semaine dernière vaut le chiffre du groupe, pas le prix
    boutique. Le badge, lui, reste — c'est lui la file de revérification.
- ~~**Phase B — les sorties.**~~ **Faite le 2026-09-01.** `sales`, plus-value
  réalisée vs latente, états de commande (§4.2), réconciliation, annulations.
  Trois précisions prises en cours de route :
  - **Une commande annulée sort aussi ses objets**, pas seulement son argent.
    Le §4.2 ne parlait que de l'argent, mais une précommande annulée n'a rien
    livré : laisser ses objets dans l'inventaire faisait afficher un display qui
    n'est jamais arrivé.
  - **Enregistrer une vente écrit l'état `vendu` dans la même transaction**, et
    `vendu` a été retiré du menu déroulant de la fiche objet. Un objet portant
    une vente et un état `scellé` serait compté à la fois comme détenu et comme
    réalisé.
  - **`state_before` est stocké sur la vente.** Sans lui, annuler une vente doit
    deviner l'état d'avant et remet tout à `scellé` — ce qui re-scelle les
    displays qui avaient été ouverts avant d'être revendus.
  - Les **échanges** (§4.3) ne sont pas modélisés ; un **cadeau reçu** l'est déjà,
    sous la forme d'une commande à 0 €.
- ~~**Phase C — les ouvertures.**~~ **Faite le 2026-09-01.** `cards`, la ligne
  de vrac, le rapport d'ouverture (§4.4), et le `card_id` sur `sales` que la
  phase B avait promis à la migration qui crée `cards` — migration 3, qui
  reconstruit aussi `valuations` (le CHECK devait s'élargir à une troisième
  portée, et SQLite ne sait pas modifier un CHECK). Cinq précisions prises en
  cours de route :
  - **Un objet ouvert n'est plus valorisé par les deux échelons « scellés ».**
    Le §5 les énumère sans dire ce qu'ils deviennent après ouverture, et la
    réponse est : ils ne s'appliquent plus. Le prix boutique comme l'estimation
    de groupe portent sur un exemplaire *scellé*, et un display ouvert n'est
    plus ce produit-là. Le tenir au prix scellé rendrait l'ouverture gratuite au
    tableau de bord, ce qui vide de sens le rapport que cette phase livre.
  - **Le prix d'une carte est une ligne de `valuations` (`scope='card'`)**, pas
    une colonne sur `cards`. Le §3 ne donne pas de colonne de prix à `cards` et
    c'est bien vu : une colonne dédiée aurait voulu dire une seconde règle de
    fraîcheur, un second badge et une file de revérification qui doit unir deux
    tables — alors que le §4.6 tient à ce qu'il n'y en ait qu'une.
  - **La ligne de vrac est unique par ouverture**, par index. «&nbsp;Le
    reste&nbsp;» n'admet qu'une réponse ; deux restes s'additionneraient sans
    que personne le voie. C'est aussi le seul endroit où une `quantity` existe —
    une carte notable diverge comme un display (gradée, vendue, gardée), donc
    une ligne par exemplaire, exactement la règle du §3 pour `items`.
  - **Le coût de gradation compte dans l'investi tant que la carte est
    détenue**, et sort au profit du gain de sa propre vente le jour où elle est
    vendue. Le §4.9 dit qu'une soumission est un investissement sans dire où
    l'argent atterrit ; c'est le même trajet que le prix d'achat d'un display,
    et il n'est dépensé qu'une fois.
  - **`/collection/ouverture/{item_id}` s'appelle
    `/collection/objet/{id}/ouverture`**, pour la raison qui avait déjà déplacé
    `lier` en phase A : les écrans qui portent sur un objet vivent sous lui.

  **Un écran du §6 n'appartient à aucune phase du §8** : `/collection/a-verifier`,
  la file de revérification, que le §4.6 appelle pourtant le vrai travail
  récurrent. Tout ce qu'il lui faut existe (la fenêtre, le badge, la date de
  l'estimation périmée) ; il manque la page qui trie par ancienneté × montant.
  C'est la suite évidente, et ce n'était pas la phase C.

**Il n'y a pas de phase D.** Le confort (import CSV, concentration par extension,
gradation, lien avec les salons d'alertes, une source de prix pour les singles)
n'est pas planifié d'avance : ce qui manque vraiment se verra à l'usage, et une
liste écrite aujourd'hui serait une liste de suppositions. Les points §4.5 et
§4.9 restent là comme mémo, pas comme feuille de route.

---

## 9. Sauvegarde

`state/collection.db` est **la seule copie** d'un relevé financier, dans un
répertoire gitignoré. Avant la phase A, pas après :

- ~~une commande `--backup` sur le modèle de `scraper.history --backup`~~ —
  **faite** : `python -m scraper.collection --backup`, qui *appelle*
  `history.backup` sous un autre préfixe de nom plutôt que d'en recopier les
  trois précautions (API de sauvegarde SQLite jamais `cp`, source en lecture
  seule, fichier temporaire vérifié puis renommé). Rétention d'un an contre
  trente jours pour les prix, parce que la panne à laquelle elle doit survivre
  n'est pas une mauvaise saisie mais un disque qui meurt. La ligne de cron est
  dans `docs/collection.md` ;
- une copie **hors de la boîte** — **reste à faire, et c'est celle qui compte.**
  C'est le seul fichier du projet dont la perte ne se rattrape pas, et le dépôt
  GitHub privé ne peut pas jouer ce rôle puisqu'on n'y publie pas de données
  personnelles. Volontairement pas dans le code : la destination ne regarde pas
  ce dépôt.
