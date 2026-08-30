# Servir le site depuis la boîte — plan de bascule

*Rédigé le 2026-08-31. Répond au §7 de `docs/collection-plan.md` : la collection
serait consultable sur fly.io avec un jour de retard et modifiable seulement à la
maison. Ce document supprime la question au lieu de la gérer.*

Objectif : **le site tourne sur la boîte, contre la base vivante, joignable depuis
n'importe où, sans ouvrir un seul port sur la box.**

---

## 1. La réponse courte : un tunnel Cloudflare

`cloudflared` tourne sur la boîte et ouvre une connexion **sortante** vers le réseau
Cloudflare. Cloudflare publie `https://prix.<domaine>` sur son edge et pousse le trafic
dans ce tunnel. Rien n'écoute côté box, il n'y a pas de redirection de port à faire, pas
d'IP fixe à avoir, et ça marche derrière un CGNAT.

Trois conséquences qui vont au-delà de « c'est joignable » :

- **L'IP de la maison n'est jamais publiée.** Le site répond depuis l'edge Cloudflare.
  Ça compte ici plus qu'ailleurs : cette IP est celle du fleet, et elle a déjà été
  bannie deux fois par des marchands (`docs/parallelism-and-throttling.md`). Un port
  ouvert sur la box l'aurait exposée à un scan ; le tunnel non.
- **Le back tape directement sur `state/history.db`.** Plus de miroir, plus de décalage
  de 24 h. Le badge « périmée » à 48 h et la fenêtre de comparaison de `/boutiques`
  redeviennent vrais au lieu d'être vrais à un jour près.
- **`/admin` peut enfin être monté sur le seul hôte qui existe.** C'est ce qui rend la
  collection éditable depuis le téléphone, en boutique, ce qui était tout l'enjeu du §7.

---

## 2. Le seul vrai changement de code — et il n'est pas optionnel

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

---

## 5. Le prérequis qui n'est pas du code : un nom de domaine

Un tunnel **nommé** avec un hostname stable exige un domaine dont les serveurs de noms
sont chez Cloudflare. C'est la seule dépendance externe de tout ce plan.

- Coût : ~10 €/an chez à peu près n'importe quel registrar, ou directement chez
  Cloudflare Registrar (au prix coûtant).
- Les *quick tunnels* (`cloudflared tunnel --url …`, URL en `trycloudflare.com`) ne
  demandent pas de domaine mais donnent une URL **éphémère**, qui change à chaque
  redémarrage. Utile pour tester une heure, inutilisable pour une URL qu'on met en
  favori et qui doit correspondre, octet pour octet, à l'URI de redirection enregistrée
  dans l'application Discord.

Le sous-domaine n'a pas besoin d'être devinable (`p7x.<domaine>` marche aussi bien que
`prix.<domaine>`), mais il ne faut pas compter là-dessus comme sécurité : les certificats
sont publiés dans les logs de *Certificate Transparency*.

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
- **Le token du tunnel est un secret.** `~/.cloudflared/<uuid>.json` donne à qui l'a le
  droit de se présenter comme ce tunnel. Mode 600, jamais dans git — à ajouter au même
  réflexe que `.env`.
- **Une règle de rate-limit à l'edge.** Le plan gratuit en propose une ; la mettre sur
  `/connexion*` plutôt que sur tout le site, puisque c'est le seul chemin non
  authentifié qui fait du travail. (Vérifier les limites du plan gratuit au moment de la
  poser, elles bougent.)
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

## 10. Faut-il ajouter Cloudflare Access par-dessus ?

**Recommandation : non, pas au début.**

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
- **Tailscale Funnel.** Publie un service du tailnet sur un nom `*.ts.net`, sans domaine
  ni port ouvert. Techniquement viable, mais le nom d'hôte n'est pas le sien, les limites
  d'usage sont plus floues, et il n'y a ni WAF ni rate-limit devant. Le Tailscale *privé*
  (ma recommandation initiale au §7 de `collection-plan.md`) reste par ailleurs une bonne
  idée pour l'administration SSH de la boîte — mais il oblige à installer un client sur
  chaque appareil, ce qui est précisément la « question de connexion à la maison » que la
  demande veut supprimer.
- **Un petit VPS en reverse-proxy** (WireGuard + nginx). Marche, et coûte une machine à
  administrer, à mettre à jour et à payer. Le tunnel fait la même chose pour zéro.
- **Garder fly.io en proxy vers la boîte.** Ajoute un saut et une facture pour ne rien
  résoudre : il faudrait *quand même* un tunnel pour joindre la maison.

---

## 12. La séquence de bascule

Chaque étape laisse un site qui marche ; à aucun moment il n'y a de trou.

1. **Domaine** chez Cloudflare (le seul délai incompressible : propagation des NS).
2. **`admin_guard` + liste blanche** (§2) — une PR, avec ses tests, mergée avant que
   quoi que ce soit ne soit exposé.
3. **Monter le tunnel à côté de fly.io.** Les deux servent en parallèle ; ajouter la
   nouvelle URI de redirection dans l'application Discord sans retirer l'ancienne.
4. **Vérifier sur le nouveau nom** : connexion Discord, `/`, `/p/{id}`, `/boutiques`,
   `/admin/verifier`, un `POST` de correction, `/sante`. Et vérifier que le refus marche
   — se déconnecter, recharger, obtenir la page de connexion.
5. **Basculer les favoris**, laisser tourner quelques jours.
6. **Retirer fly.io** : `flyctl apps destroy prix-tcg`, supprimer les fichiers du §8,
   retirer la ligne de cron 04:00, retirer l'ancienne URI de redirection Discord, mettre
   à jour `CLAUDE.md` et `docs/web.md`.
7. **Phase A de la collection** (`docs/collection-plan.md`), qui n'a plus de question
   d'hébergement ouverte devant elle.

---

## 13. Coût

| | avant | après |
|---|---|---|
| fly.io | ~0 € (machine suspendue) | — |
| domaine | — | ~10 €/an |
| Cloudflare Tunnel + DNS | — | 0 € |
| électricité | la boîte tourne déjà | inchangé |

Environ **10 € par an**, contre une chaîne de déploiement en moins, une base de données
à jour à la minute, et la collection éditable depuis le téléphone.
