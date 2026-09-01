# Servir le site depuis la boîte — plan de bascule

*Rédigé le 2026-08-31. Répond au §7 de `docs/collection-plan.md` : la collection
serait consultable sur fly.io avec un jour de retard et modifiable seulement à la
maison. Ce document supprime la question au lieu de la gérer.*

Objectif : **le site tourne sur la boîte, contre la base vivante, joignable depuis
n'importe où, sans ouvrir un seul port sur la box.**

---

## 1. La réponse courte : un tunnel sortant

Un agent tourne sur la boîte et ouvre une connexion **sortante** vers un réseau qui,
lui, est joignable publiquement. Ce réseau publie `https://<nom d'hôte>` et pousse le
trafic dans ce tunnel. Rien n'écoute côté box, il n'y a pas de redirection de port à
faire, pas d'IP fixe à avoir, et ça marche derrière un CGNAT.

Deux implémentations, **toutes les deux gratuites** — `cloudflared` (Cloudflare Tunnel)
et `tailscale funnel`. Le mécanisme, les conséquences et tout le reste de ce document
leur sont communs ; elles ne diffèrent que sur le nom d'hôte et ce qu'il y a devant. Le
choix est au **§5**, et la conclusion y est : Funnel pour démarrer, à zéro euro et sans
attendre.

Trois conséquences qui vont au-delà de « c'est joignable » :

- **L'IP de la maison n'est jamais publiée.** Le site répond depuis l'edge du
  fournisseur. Ça compte ici plus qu'ailleurs : cette IP est celle du fleet, et elle a
  déjà été bannie deux fois par des marchands
  (`docs/parallelism-and-throttling.md`). Un port ouvert sur la box l'aurait exposée à
  un scan ; le tunnel non.
- **Le back tape directement sur `state/history.db`.** Plus de miroir, plus de décalage
  de 24 h. Le badge « périmée » à 48 h et la fenêtre de comparaison de `/boutiques`
  redeviennent vrais au lieu d'être vrais à un jour près.
- **`/admin` peut enfin être monté sur le seul hôte qui existe.** C'est ce qui rend la
  collection éditable depuis le téléphone, en boutique, ce qui était tout l'enjeu du §7.

---

## 2. Le seul vrai changement de code — et il n'est pas optionnel

> **Fait le 2026-08-31.** `WEB_ADMIN_DISCORD_IDS` est en place, avec ses tests et
> le refus de démarrer décrit plus bas. Ce qui suit décrit pourquoi, et reste la
> référence : la section est conservée telle quelle plutôt que réécrite au passé,
> parce que c'est le raisonnement qui justifie de ne jamais laisser la liste vide
> sur un hôte public. Il n'y a plus de code à écrire pour basculer.

**`web/auth.py:admin_guard` autorise aujourd'hui *n'importe quel membre du serveur
Discord* à écrire.**

```python
viewer = current_user(request)
if viewer is None:
    raise HTTPException(status_code=401, ...)
return Admin(name=viewer.label, source="discord")
```

C'était juste tant que `/admin` n'écrivait que de la curation, sur une boîte en LAN, et
que l'hôte public servait un miroir en lecture seule où le routeur n'était même pas
monté. Les trois prémisses tombent en même temps : l'hôte public *devient* la boîte, le
routeur *est* monté, et derrière il y a désormais un relevé d'achats.

**Il faut séparer « qui peut lire » de « qui peut écrire ».** La gate d'entrée reste
l'appartenance au serveur Discord ; l'écriture passe sur une liste blanche
d'identifiants :

```
WEB_ADMIN_DISCORD_IDS=123456789012345678
```

Quatre points de conception, tous dans l'idiome du fichier :

- **La liste porte sur l'`id` Discord, jamais sur le pseudo.** `Viewer` transporte déjà
  les deux ; le snowflake est stable, le pseudo change quand son propriétaire veut.
- **Vide = comportement actuel** (tout membre du serveur), pour que la boîte en LAN et
  les tests existants ne bougent pas.
- **Mais `WEB_REQUIRE_AUTH=1` + `WEB_ADMIN_ENABLED=1` + liste vide ⇒ refus de démarrer**
  (`AuthMisconfigured`), exactement comme `WEB_BASE_URL` et `WEB_SESSION_SECRET`
  manquants aujourd'hui. C'est le motif que le fichier applique déjà : un déploiement
  public à moitié configuré doit échouer bruyamment, pas servir en silence.
- **`admin_guard` reste le seul endroit à toucher.** C'est la couture qui a été écrite
  pour ça — le commentaire du module dit qu'ajouter Discord devait être « un changement
  dans ce fichier et nulle part ailleurs ». Le deuxième palier suit la même règle.

C'est ~20 lignes plus des tests. **C'est le seul code que la bascule exige.**

---

## 3. Ce qui est déjà fait et ne bouge pas

Le reste de l'authentification n'a besoin de rien, et c'est la bonne nouvelle du
dossier :

- La gate est **un middleware qui refuse tout ce qui n'est pas dans `OPEN_PATHS`**
  (login, callback, logout, `/sante`). Elle échoue *fermée* par construction : une route
  ajoutée demain est protégée parce qu'elle est sur cette app, pas parce que quelqu'un y
  a pensé.
- `WEB_REQUIRE_AUTH=1` transforme déjà un secret manquant en refus de démarrer.
- Le cookie de session est marqué `Secure` dès que `WEB_BASE_URL` est en `https://`, et
  `WEB_REQUIRE_AUTH` exige `WEB_BASE_URL`.
- `_external_base` privilégie `WEB_BASE_URL` sur les en-têtes `X-Forwarded-*` — donc
  derrière Cloudflare, l'URI de redirection OAuth ne dépend d'aucun en-tête qu'un client
  pourrait fabriquer.

**Et surtout : ce dispositif est déjà exposé publiquement aujourd'hui**, sur
`prix-tcg.fly.dev`, avec `WEB_REQUIRE_AUTH=1`. La bascule ne fait pas passer le site de
privé à public — il l'est déjà. Elle change *quelle machine* est derrière, et elle ajoute
l'écriture. D'où le §2, et rien d'autre.

---

## 4. L'architecture

```
navigateur
    │  https://prix.<domaine>
    ▼
Cloudflare edge            TLS, WAF, rate-limit, cache statique
    │  tunnel QUIC sortant (443/7844), établi par la boîte
    ▼
cloudflared (systemd, sur la boîte)
    │  http://127.0.0.1:8321
    ▼
uvicorn — web/app.py       gate Discord + admin_guard
    │
    ├── state/history.db      lecture seule (file:…?mode=ro), vivante
    └── state/collection.db   lecture/écriture, via admin_guard
```

Aucune connexion entrante n'est acceptée par la box. Le tunnel est monté **par**
`cloudflared` vers Cloudflare, et Cloudflare y répond.

**En route A (§5), les deux premières boîtes changent** et le reste est identique : le
relais Tailscale remplace l'edge Cloudflare, `tailscaled` remplace `cloudflared`, et il
n'y a ni WAF ni cache. Une différence de fond dans le schéma : le relais Tailscale est un
proxy **TCP** — le TLS n'est pas terminé chez lui mais par `tailscaled` sur la boîte,
donc rien entre le navigateur et la maison ne voit les pages en clair. Cloudflare, lui,
termine le TLS à son edge.

---

## 5. Le prérequis qui n'est pas du code : un nom d'hôte stable

C'est le seul endroit de ce plan où de l'argent pourrait apparaître, et la réponse est
qu'il n'a pas à en apparaître : **il existe deux routes entièrement gratuites**. Elles ne
se valent pas — elles n'ont simplement pas le même défaut.

Ce dont on a besoin est précis : un nom d'hôte **stable**, en `https`, avec un certificat
valide. Stable parce qu'il doit correspondre **octet pour octet** à l'URI de redirection
enregistrée dans l'application Discord ; c'est ce qui disqualifie d'entrée les URL
éphémères (les *quick tunnels* `trycloudflare.com`, utiles pour tester une heure et rien
d'autre).

### Route A — Tailscale Funnel : gratuit, tout de suite, aucun domaine

`tailscale funnel 8321 on` publie le service sur `https://<machine>.<tailnet>.ts.net`,
joignable par n'importe qui **sans client Tailscale côté visiteur** — c'est ce qui
distingue *Funnel* de Tailscale tout court, et ce qui en fait une réponse à la demande
plutôt qu'un VPN de plus. Aucun port ouvert, certificat Let's Encrypt fourni, disponible
sur le plan gratuit (Personal : 6 utilisateurs, appareils illimités).

**L'avantage auquel on ne pense pas : le TLS se termine sur la boîte, pas chez
l'hébergeur.** Le relais Tailscale est un proxy TCP qui transporte la connexion chiffrée
jusqu'à `tailscaled`, qui la déchiffre localement. Cloudflare, lui, termine le TLS à son
edge et voit donc le contenu des pages en clair. Pour un site qui va afficher ce qu'on a
payé et ce qu'on possède, c'est une différence réelle — modeste, mais dans le bon sens,
et c'est exactement l'argument qui avait fait recommander Tailscale au §7 de
`collection-plan.md`.

Ce qu'on accepte en échange :

- **le nom d'hôte n'est pas le sien** — `prix.tail1a2b3.ts.net`, avec un nom de tailnet
  généré aléatoirement. Stable, mais moche, et non transférable ailleurs ;
- **aucun WAF ni rate-limit devant** — il n'y a que la gate applicative. Voir plus bas
  pourquoi ça compte moins qu'il n'y paraît ici ;
- **une limite de bande passante non documentée et non configurable.** C'est le vrai
  risque : on ne peut pas savoir à l'avance si on la touchera. Pour des pages HTML et un
  `chart.umd.js` de 200 ko mis en cache, c'est très improbable — mais si ça arrive, le
  repli est la route B ;
- ports 443 / 8443 / 10000 seulement. Sans objet ici, on en veut un.

### Route B — un domaine `.eu.org` gratuit + le tunnel Cloudflare

`nic.eu.org` distribue depuis 1996 des sous-domaines **gratuits et sans expiration**, et
— c'est le point qui compte — on peut y déclarer des enregistrements NS, donc **déléguer
la zone à Cloudflare**. Tout le plan écrit ici fonctionne alors tel quel, à zéro euro :
WAF, rate-limit, cache edge, et un nom qu'on garde.

Ce qu'on accepte en échange : **l'attente**. Les demandes sont validées à la main par des
bénévoles, ce qui prend de quelques jours à quelques semaines, et peut être refusé si le
dossier est bâclé. Et le TLS est terminé par Cloudflare (voir route A).

### Ce qui n'est plus une option

- **Freenom** (`.tk`, `.ml`, `.ga`, `.cf`) — le registre gratuit historique. Fermé en
  2024 après le procès de Meta pour son rôle dans le phishing, revenu depuis en
  **payant**. Ne pas y aller.
- **ngrok gratuit** — donne désormais un domaine statique, mais interpose une **page
  d'avertissement** sur tout le trafic navigateur HTML (un clic, un cookie de 7 jours) et
  plafonne à 1 Go/mois. Un écran anti-phishing devant son propre site, tous les huit
  jours, sur son téléphone : non.
- **Un VPS « always free »** (Oracle, GCP) en reverse-proxy WireGuard. Gratuit et
  fonctionnel, mais c'est une deuxième machine à tenir à jour — précisément ce que ce
  plan cherche à éliminer.

### Recommandation

**Route A pour démarrer.** Zéro euro, zéro attente, ~15 minutes, et le TLS ne quitte pas
la maison. L'absence de rate-limit edge coûte peu ici : il n'y a pas de mot de passe à
brute-forcer — la connexion est une redirection OAuth vers Discord — donc ce qu'un WAF
protégerait, c'est essentiellement contre un déni de service, dont la conséquence sur un
site personnel est « le site rame ce soir ».

**Route B si** le nom d'hôte moche devient gênant, si la limite de bande passante se
manifeste, ou simplement pour avoir un domaine à soi. Les deux routes ne diffèrent que
par les §6 et §7 ; tout le reste du document est commun. Et rien n'empêche de lancer la
demande `.eu.org` le premier jour et de vivre sur Funnel en attendant la réponse — c'est
d'ailleurs la meilleure façon de faire, l'attente devenant gratuite.

En prime, route A ou B, installer Tailscale sur la boîte donne aussi l'accès SSH privé
depuis le téléphone, ce qui est confortable indépendamment du site.

---

## 6. La mise en place

```bash
# 1. cloudflared sur la boîte (Debian)
curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg \
  | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' \
  | sudo tee /etc/apt/sources.list.d/cloudflared.list
sudo apt update && sudo apt install cloudflared

# 2. lier le compte (ouvre un navigateur, choisir la zone)
cloudflared tunnel login

# 3. créer le tunnel et son enregistrement DNS
cloudflared tunnel create prix-tcg
cloudflared tunnel route dns prix-tcg prix.<domaine>
```

`~/.cloudflared/config.yml` :

```yaml
tunnel: prix-tcg
credentials-file: /home/alex/.cloudflared/<uuid>.json

ingress:
  - hostname: prix.<domaine>
    service: http://127.0.0.1:8321
  # Obligatoire : cloudflared refuse de démarrer sans règle de repli.
  - service: http_status:404
```

Puis en service :

```bash
sudo cloudflared service install     # unité système, démarre au boot
sudo systemctl status cloudflared
```

**Une unité *système* ici, contrairement au site.** `prix-tcg.service` est une unité
*user* parce qu'elle a besoin du venv et du `$HOME` de cron, et qu'elle ne doit jamais
tourner en root contre une base que cron possède. `cloudflared` n'a aucun de ces
besoins : il ne touche pas au dépôt, il parle à `127.0.0.1:8321`. En unité système il
démarre au boot sans dépendre de `loginctl enable-linger`, ce qui est un point de panne
en moins sur le chemin « la maison a redémarré ».

### Variante route A — Tailscale Funnel

Nettement plus court, et c'est son intérêt :

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up                 # ouvre un navigateur, lie le compte
sudo tailscale set --hostname=prix

# Funnel doit être autorisé dans la policy du tailnet (console admin,
# nodeAttrs → "funnel") avant que la commande suivante réussisse.
sudo tailscale funnel --bg 8321
sudo tailscale funnel status      # donne l'URL publique exacte
```

`tailscaled` s'installe en unité système et démarre au boot tout seul — même raisonnement
que `cloudflared` ci-dessus, sans avoir à le configurer. L'URL rendue par
`funnel status` est ce qui va dans `WEB_BASE_URL` et dans l'application Discord.

---

## 7. Le durcissement

Dans l'ordre d'importance :

- **Lier uvicorn à la boucle locale.** Le tunnel devient le seul chemin. Dans
  `~/.config/systemd/user/prix-tcg.service` :
  `ExecStart=… -m web --host 127.0.0.1 --port 8321`. Le défaut de `web/__main__.py`
  reste `0.0.0.0` — c'est le bon défaut pour `python -m web` en développement, et le
  changer surprendrait ; c'est l'unité qui décide, et son commentaire dit pourquoi.
- **`WEB_BASE_URL=https://prix.<domaine>`** dans `.env`, et **la même URL en Redirect
  dans l'application Discord** (`<WEB_BASE_URL>/connexion/discord`), octet pour octet.
  Garder l'ancienne entrée fly.io le temps de la bascule, la retirer après.
- **`WEB_REQUIRE_AUTH=1`** sur la boîte. Aujourd'hui c'est fly.io qui le porte ; après la
  bascule c'est la boîte qui est publique, donc c'est la boîte qui doit refuser de
  démarrer sans secrets.
- **`WEB_SESSION_SECRET`** : une vraie clé (`python -c "import secrets;
  print(secrets.token_urlsafe(32))"`), pas celle du `.env.example`.
- **Le credential du tunnel est un secret.** Route B : `~/.cloudflared/<uuid>.json` donne
  à qui l'a le droit de se présenter comme ce tunnel. Route A : c'est la clé de nœud
  Tailscale, dans `/var/lib/tailscale`. Mode 600, jamais dans git — même réflexe que
  `.env`.
- **Une règle de rate-limit à l'edge — route B seulement.** Le plan gratuit Cloudflare en
  propose une ; la mettre sur `/connexion*` plutôt que sur tout le site, puisque c'est le
  seul chemin non authentifié qui fait du travail. (Vérifier les limites du plan gratuit
  au moment de la poser, elles bougent.) En route A il n'y a pas d'équivalent : voir §5
  pour pourquoi ça coûte peu ici.
- **`/sante` reste ouvert et devient le seul chemin public non authentifié.** C'est
  voulu — il répond une constante, et il permet à un moniteur externe gratuit de dire
  que la maison est tombée. Sans fly.io, plus rien ne surveille : c'est le moment de
  brancher ça.

---

## 8. Ce que la bascule supprime

Un allègement net, et c'est un argument en soi :

| Retiré | Pourquoi |
|---|---|
| `Dockerfile`, `fly.toml` | plus d'image à construire |
| `scripts/deploy-to-fly.sh` | plus de miroir à mettre en scène |
| le cron 04:00 (`--backup` + `flyctl deploy`) | le site lit la base vivante |
| `deploy/` (gitignoré) | idem |
| la moitié fly.io de `tests/test_web_deploy.py` | les tests `WEB_ADMIN_ENABLED` restent |
| `docs/web.md` → « Deploying the site », « The mirror… », « What a daily mirror means » | remplacés par ce document |
| dans `CLAUDE.md` : tout le paragraphe « le site tourne à deux endroits » | il n'en reste qu'un |

Ce qui **reste** : `prix-tcg-reload.path`, qui surveille `.git/refs/heads/main` et
redémarre le service. Il devient toute la chaîne de déploiement — la dernière étape de
la boucle standard (`git pull --ff-only` sur main) est désormais littéralement le
déploiement.

---

## 9. Ce qu'on perd, et ce qu'on fait avec

Honnêtement, il y a trois pertes :

- **La boîte devient un point de panne unique.** Aujourd'hui, si la boîte tombe, le
  miroir fly.io répond encore avec des prix de la veille. Après, tout tombe ensemble.
  *Mitigation* : un moniteur externe sur `/sante` (§7). Et accepter que ce soit un site
  personnel : une coupure de box est une soirée sans graphiques, pas un incident.
- **La bande passante montante de la maison est dans le chemin.** Non-problème mesuré :
  les pages sont du HTML, l'actif le plus lourd est `chart.umd.js` à 200 ko, servi une
  fois puis mis en cache par l'edge.
- **Une machine du LAN devient joignable depuis internet**, fût-ce par un seul port
  applicatif. C'est le vrai changement de posture. Il est borné par : un seul hostname,
  un seul service, `127.0.0.1` en écoute, la gate qui refuse tout hors `OPEN_PATHS`, et
  le §2 qui limite l'écriture à un identifiant.

À l'inverse, on gagne l'IP maison masquée (§1), la fin du décalage de 24 h, la fin d'une
chaîne de déploiement entière, et le §7 de la collection réglé.

---

## 10. Faut-il ajouter Cloudflare Access par-dessus ? (route B)

**Recommandation : non, pas au début** — et la question ne se pose pas du tout en route
A, où il n'y a pas d'edge où poser une politique.

Cloudflare Access (Zero Trust, gratuit jusqu'à 50 utilisateurs) mettrait une
authentification *à l'edge*, de sorte qu'une requête non authentifiée n'atteindrait
jamais la boîte. C'est une vraie défense en profondeur : elle couvrirait un bug dans le
middleware de `web/auth.py`.

Mais Discord n'est pas un fournisseur d'identité natif d'Access — l'y brancher demande un
Worker qui enveloppe l'OAuth Discord dans de l'OIDC. On ajouterait donc une deuxième
brique d'authentification, un deuxième écran de connexion et un Worker à maintenir, pour
dupliquer une source d'identité qu'on a déjà.

**Deux raisons d'y revenir**, et alors la bonne porte est le *one-time PIN* d'Access
(un code par e-mail, aucun IdP, aucun Worker) :

1. si le site se met à porter des données dont la fuite coûterait vraiment cher ;
2. si un jour la gate applicative doit être contournée pour du débogage — Access permet
   de refuser à l'edge sans toucher à l'app.

---

## 11. Les alternatives écartées

- **Ouvrir un port + DNS dynamique.** Exactement ce qui est refusé dans la demande, et à
  raison : ça publie l'IP de la maison — celle du fleet — et ça met la box sur toutes les
  listes de scan.
- **Tailscale *privé*** (sans Funnel) — la recommandation initiale du §7 de
  `collection-plan.md`. Écartée parce qu'elle oblige à installer un client sur chaque
  appareil qui consulte le site, ce qui est exactement la « question de connexion à la
  maison » que la demande veut supprimer. *Funnel* n'a pas ce défaut et est devenu la
  route A du §5.
- **Un petit VPS en reverse-proxy** (WireGuard + nginx), y compris sur un palier « always
  free ». Marche, et coûte une deuxième machine à administrer et à mettre à jour — ce que
  ce plan cherche justement à supprimer.
- **Garder fly.io en proxy vers la boîte.** Ajoute un saut et une facture pour ne rien
  résoudre : il faudrait *quand même* un tunnel pour joindre la maison.

---

## 12. La séquence de bascule

Chaque étape laisse un site qui marche ; à aucun moment il n'y a de trou.
**Bascule terminée le 2026-09-01** — le site public est
`https://prix.taile65c14.ts.net`, servi par la boîte via Tailscale Funnel.

1. ~~**Choisir la route** (§5)~~ — **route A** (Funnel), pour n'attendre aucun délai.
2. ~~**`admin_guard` + liste blanche** (§2)~~ — **fait** (2026-08-31), et
   `WEB_ADMIN_DISCORD_IDS` est renseigné dans le `.env` de la boîte.
3. ~~**Monter le tunnel à côté de fly.io**~~ — **fait**. Deux pièges rencontrés, tous
   deux notés dans `docs/web.md` → *Two ways to think it works when it does not* :
   tester depuis le tailnet ne prouve rien (MagicDNS résout vers le `100.x`), et le
   *client secret* OAuth2 se confond avec le *bot token* — collé à sa place, l'étape
   d'autorisation réussit et seul l'échange de jeton répond `401`.
   Ordre corrigé au passage : le `.env` et l'écoute sur `127.0.0.1` doivent précéder
   l'ouverture du Funnel, sans quoi la base de prix est publiée sans authentification.
4. ~~**Vérifier sur le nouveau nom**~~ — connexion Discord, `/`, `/admin/lignes`,
   `/admin/sets`, `/sante` : vus en 200 dans le journal, et les sondes de l'internet
   public sont bien renvoyées en 303 vers la page de connexion. Restent à confirmer à
   la main : un `POST` de correction, `/boutiques`, `/p/{id}`, et le refus après
   déconnexion.
5. **Basculer les favoris**, laisser tourner quelques jours.
6. ~~**Retirer fly.io**~~ — **fait** : l'application est détruite et les fichiers du §8
   sont supprimés du dépôt. Deux précisions par rapport à ce qui était prévu ici :
   il n'y avait **aucune ligne de cron 04:00 à retirer** (`crontab -l` ne contient que
   le scrape `*/5` et la sauvegarde `17 4`), donc le miroir n'était déjà plus rafraîchi ;
   et `WEB_ADMIN_ENABLED` / `HISTORY_DB_PATH` sont **conservés** bien que plus personne
   ne les règle — c'est le seul garde-fou contre une perte de données silencieuse, et ce
   qui fait que 403 et 404 sur `/admin` répondent à deux questions différentes.
   Reste à faire : retirer l'ancienne URI de redirection dans l'application Discord.
7. **Un moniteur externe sur `/sante`.** Nouveau, et pas dans le plan d'origine :
   fly.io était la deuxième chose qui aurait montré que le site était tombé. Il n'y a
   plus rien qui surveille la boîte, et `/sante` est ouvert exactement pour ça.
8. ~~**Phase A de la collection**~~ — **faite le 2026-09-01**
   (`docs/collection-plan.md` §8, mode d'emploi dans `docs/collection.md`).

---

## 13. Coût

| | avant | route A (Funnel) | route B (`.eu.org` + CF) | route B (domaine acheté) |
|---|---|---|---|---|
| fly.io | ~0 € (machine suspendue) | — | — | — |
| nom d'hôte | — | 0 € | 0 € | ~10 €/an |
| tunnel + DNS | — | 0 € | 0 € | 0 € |
| électricité | la boîte tourne déjà | inchangé | inchangé | inchangé |
| **total** | | **0 €** | **0 €** | **~10 €/an** |

**Les deux premières colonnes sont gratuites**, et gratuites pour de bon — pas un palier
d'essai. Le seul délai est celui de la validation `.eu.org` en route B, et Funnel permet
de ne pas l'attendre.

Dans tous les cas : une chaîne de déploiement en moins, une base de données à jour à la
minute au lieu de la veille, et la collection éditable depuis le téléphone.
