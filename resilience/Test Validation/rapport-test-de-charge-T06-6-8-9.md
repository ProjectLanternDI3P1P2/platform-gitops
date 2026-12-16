# Rapport du test de charge (T06.6, T06.8, T06.9)

Date : 16 décembre 2026, environ 12h03 à 12h16 (heure de Paris)
Script : `resilience/load-test/lantern-load.js` (k6)

## 1. Conditions du test

| Élément | Valeur |
|---|---|
| Outil | k6 v2.4.0, lancé depuis un PC extérieur au cluster, via `https://groupe7.diiage.org` |
| Durée | 13 min 03 s |
| Montée en charge | paliers de 10, 25, 50, 100 puis 150 joueurs virtuels (30 s de montée et 2 min de plateau par palier) |
| Parcours d'un joueur | login Keycloak, classes de héros, création et lecture d'un donjon, carte du donjon, négociation du hub de combat, classement connecté, classement public |
| Comptes | 20 comptes de test (`loadtest001` à `loadtest020`), partagés par les joueurs virtuels |
| Plateforme | 2 pods au minimum et 4 au maximum par API et par frontend (HPA, CPU 70 %), Traefik de 3 à 6 pods |

Ce que le test ne couvre pas :

- Le combat en temps réel passe par SignalR (WebSocket) et n'est pas simulé : seule la négociation du hub est testée.
- Les frontends ne sont pas appelés, et `rewards` n'est pas dans le parcours.
- Le login utilise le mode « Direct access grants » (mot de passe), pas le parcours navigateur avec PKCE.
- Les créations de donjon passent directement par l'API dungeon, sans passer par Player.

## 2. Temps de réponse et erreurs (T06.8)

| Mesure | Valeur |
|---|---|
| Itérations (parcours complets) | 11 205 |
| Requêtes HTTP | 89 640 (114 par seconde en moyenne) |
| Taux d'erreur | 0,00 % (0 sur 89 640) |
| Vérifications (checks) | 100 845 réussies sur 100 845 |

Temps de réponse, toutes routes confondues :

| p50 | p90 | p95 | p99 | maximum |
|---|---|---|---|---|
| 45 ms | 98 ms | 141 ms | 300 ms | 3,11 s |

Temps de réponse par route :

| Route | p50 | p95 | p99 | maximum |
|---|---|---|---|---|
| Login Keycloak | 96 ms | 372 ms | 858 ms | 3,11 s |
| Création d'un donjon | 66 ms | 128 ms | 227 ms | 1,32 s |
| Classement connecté | 37 ms | 101 ms | 138 ms | 1,19 s |
| Classement public | 35 ms | 96 ms | 134 ms | 1,11 s |

### Comparaison avec les objectifs

Les objectifs ci-dessous sont les seuils par défaut du script. **Ils doivent être remplacés par les objectifs validés par l'équipe.**

| Objectif | Seuil | Résultat | Atteint |
|---|---|---|---|
| Taux d'erreur | moins de 1 % | 0,00 % | oui |
| Temps de réponse global p95 | moins de 500 ms | 141 ms | oui |
| Temps de réponse global p99 | moins de 1 500 ms | 300 ms | oui |
| Login p95 | moins de 800 ms | 372 ms | oui |
| Création de donjon p95 | moins de 800 ms | 128 ms | oui |
| Classement connecté p95 | moins de 500 ms | 101 ms | oui |
| Classement public p95 | moins de 300 ms | 96 ms | oui |

Le login est la route la plus lente (p99 de 858 ms, maximum de 3,11 s). Keycloak a atteint 765m de CPU pour une limite de 900m (voir section 4).

## 3. Nombre de pods au fil du temps (T06.8)

Changements du nombre de pods observés par les HPA (relevé toutes les 10 secondes) :

| Heure | Service | Pods |
|---|---|---|
| 12:02:39 | dungeon-api, leaderboard-api, Traefik | 2, 2 et 3 (situation de départ) |
| 12:03:52 | dungeon-api | 3 |
| 12:04:13 | dungeon-api | 4 (maximum) |
| 12:11:29 | leaderboard-api | 3 |
| 12:12:00 | leaderboard-api | 4 (maximum) |
| 12:14:04 | Traefik | 4 |
| 12:14:56 | Traefik | 5 (maximum : 6) |

Maximum atteint par service : dungeon-api 4 sur 4, leaderboard-api 4 sur 4, Traefik 5 sur 6, et 2 (le minimum) pour combat-api, player-api, rewards-api, frontend-game et frontend-public.

- `dungeon-api` est monté au maximum dès les premières minutes, pendant le premier palier. La request CPU de 100m rend le seuil de 70 % très bas (70m), ce qui déclenche l'autoscaling très tôt.
- La descente après le test a été constatée à 12h26 : `dungeon-api` et `leaderboard-api` étaient revenus à 2 pods et Traefik à 3 (leurs minimums). L'heure exacte des réductions n'a pas été relevée (le suivi a été arrêté juste après la fin du test).

### Charge reçue par Traefik

Le graphe Grafana ci-dessous (requête `sum(rate({namespace="kube-system", service="traefik"}[1m]))`) montre les cinq paliers, avec un pic d'environ 270 lignes de log par seconde.

![Lignes de log Traefik par seconde pendant le test](grafana-traefik-test-charge.png)

## 4. CPU et mémoire (pour T06.1)

Pics observés sur un conteneur pendant le test (maximum de tous les pods, relevé toutes les 30 secondes) :

| Service | CPU maximum | Mémoire maximum |
|---|---|---|
| dungeon-api | 436m | 223Mi |
| leaderboard-api | 240m | 175Mi |
| Keycloak | 765m | 579Mi |
| Traefik | 356m | 105Mi |
| player-api | 58m | 180Mi |
| combat-api | 40m | 164Mi |
| frontend-game | 22m | 70Mi |
| rewards-api | 10m | 134Mi |
| frontend-public | 3m | 63Mi |

Les services `combat`, `player`, `rewards` et les frontends n'ont été que très peu ou pas sollicités : leurs valeurs ne sont pas représentatives. Voir `requests-limits-proposes-T06-1.md` pour les valeurs proposées.

## 5. PostgreSQL pendant le test (T06.9)

`max_connections` vaut 200. Toutes les API et Keycloak utilisent le même primaire (`postgres-1`).

| Mesure | Valeur |
|---|---|
| Connexions totales, maximum observé | 89 sur 200 (45 %) |

Maximum observé par compte :

| Compte | Connexions | Pods |
|---|---|---|
| keycloak | 25 | 2 |
| leaderboard | 24 | 4 (au maximum) |
| dungeon | 20 | 4 (au maximum) |
| player | 5 | 2 |
| combat | 2 | 2 |
| reward | 2 | 2 |
| postgres (administration) | 3 | |
| streaming_replica | 2 | |

Les 89 connexions du total comprennent aussi les processus internes de PostgreSQL ; les maxima par compte ne sont pas simultanés.

Pour `dungeon-api` et `leaderboard-api`, cela fait environ 5 à 6 connexions par pod, pour une limite de 10 par pod.

**Estimation** (non mesurée) : si les 5 API montaient toutes à 4 pods avec la même utilisation, on atteindrait environ 5 × 4 × 6 = 120 connexions, plus 25 pour Keycloak, soit environ 150 sur 200.

### Est-ce que PostgreSQL a limité le test ?

**Rien n'indique que PostgreSQL ait limité ce test** : 0 % d'erreurs, des temps de réponse stables et des connexions à 45 % du maximum.

Cette conclusion est partielle. Les quatre éléments demandés par la tâche n'ont pas tous été mesurés :

| Élément demandé | État |
|---|---|
| Connexions actives contre `max_connections` | mesuré (89 sur 200) |
| CPU et mémoire du primaire | non mesurés |
| Requêtes lentes | non mesurées |
| Verrous en attente | non mesurés |

### Actions

1. Au prochain test, relever aussi `kubectl top pod -n database` toutes les 30 secondes et `SELECT count(*) FROM pg_locks WHERE NOT granted;` toutes les 10 secondes, et activer `log_min_duration_statement` pour repérer les requêtes lentes.
2. Fixer la taille du pool de connexions de Keycloak (variable `KC_DB_POOL_MAX_SIZE`) : elle n'est pas configurée aujourd'hui.
3. Décider avec l'équipe s'il faut réduire `Maximum Pool Size` (10 aujourd'hui, 5 à 6 connexions utilisées par pod), ou mettre PgBouncer devant le primaire. Voir `_docs/technical/hpa-and-postgres-connections.md`.
4. Refaire le test avec un parcours plus complet (combat en WebSocket, `rewards`, `player`) avant de conclure sur la marge réelle.

## 6. Conclusion

La plateforme a tenu 150 joueurs virtuels sans erreur, avec un temps de réponse p95 de 141 ms. L'autoscaling a réagi aux trois services les plus chargés. Les points à surveiller sont Keycloak (proche de sa limite CPU) et les requests CPU trop basses de `dungeon-api` et `leaderboard-api`, qui les font monter au maximum de pods très vite.

## 7. Nettoyage à faire après le test

- Décocher « Direct access grants » sur le client `lantern-public` (realm `lantern`).
- Supprimer les comptes `loadtest001` à `loadtest020`.
- Voir avec l'équipe s'il faut effacer les joueurs et les donjons créés dans la base `lantern`.
