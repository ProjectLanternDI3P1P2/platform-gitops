# HPA des API et du frontend, et connexions PostgreSQL (T06.4)

## 1. Ce qui a été ajouté

| Service | Deployment | HPA | Fichier |
|---|---|---|---|
| combat, dungeon, leaderboard, rewards | `<overlay>-api` (base `_bases/dotnet-api`, préfixe de nom par overlay) | min 2, max 4, CPU 70 % | `apps/_bases/dotnet-api/hpa.yaml` |
| player | `player-api` | min 2, max 4, CPU 70 % | `apps/player/base/hpa.yaml` |
| frontend-game | `frontend-game` | min 2, max 4, CPU 70 % | `apps/frontend-game/base/hpa.yaml` |
| frontend-public | `frontend-public` | min 2, max 4, CPU 70 % | `apps/frontend-public/base/hpa.yaml` |

Traefik avait déjà son HPA (min 3, max 6, CPU 70 %, voir `platform/traefik/k3s/helmchartconfig.yaml`).

Points d'attention :

- **`replicas` a été retiré des Deployments.** L'ApplicationSet utilise `selfHeal: true` :
  avec `replicas: 2` dans Git, Argo CD ramènerait le Deployment à 2 pods à chaque synchronisation
  et se battrait avec l'HPA. Le plancher de 2 pods est garanti par `minReplicas`.
- **Au premier déploiement**, le retrait de `replicas` peut faire passer chaque Deployment à
  1 pod pendant quelques secondes, le temps que l'HPA le remonte à 2. À synchroniser hors pic.
- **Le seuil de 70 % se calcule sur `requests.cpu`** : 100m pour les API (donc 70m), 50m pour les
  frontends (35m). Si les requests changent (T06.2), le seuil de scale-up change avec elles.
- Un HPA affiche `<unknown>` si metrics-server ne répond pas ou si le conteneur n'a pas de request CPU.

## 2. Contrôle de metrics-server et des HPA

```bash
kubectl get apiservice v1beta1.metrics.k8s.io      # AVAILABLE doit valoir True
kubectl top nodes
kubectl top pods -A --containers
kubectl get hpa -A                                 # chaque HPA doit avoir un TARGETS du type 12%/70%
kubectl describe hpa -n combat combat-api          # conditions et événements
```

## 3. Connexions PostgreSQL au maximum de pods

### Constats dans le dépôt

- Une seule instance PostgreSQL (CloudNativePG, 3 instances dont 1 primaire) : tous les services
  passent par `postgres-rw`, donc par le **même primaire** (`apps/database/base/cluster.yaml`).
- `max_connections` = **200**.
- Les 5 API (combat, dungeon, leaderboard, rewards, player) utilisent `Maximum Pool Size=10`.
- **Keycloak utilise le même cluster** (base `keycloak`, `apps/database/base/keycloak-database.yaml`),
  avec 2 pods et aucun paramètre de taille de pool configuré (`platform/keycloak/deployment-keycloak.yaml`).
  Ses connexions comptent donc dans les mêmes 200.
- Les Jobs `database-migrate` ouvrent aussi des connexions à chaque déploiement.

### Calcul

| Poste | Calcul | Connexions max |
|---|---|---|
| 5 API à 4 pods | 5 × 4 × 10 | 200 |
| 5 API pendant un rolling update (5 pods, `maxSurge` 25 % par défaut) | 5 × 5 × 10 | 250 |
| Keycloak | 2 pods × taille de pool Keycloak (valeur par défaut non fixée ici, à vérifier) | à mesurer |
| Réservées par PostgreSQL | `superuser_reserved_connections` (3 par défaut) + opérateur | environ 5 à 10 |

**Verdict : la limite théorique est dépassée dès le seul total des API** (200 pour 200, sans marge,
sans Keycloak, sans rolling update). En pratique Npgsql ouvre les connexions à la demande et ferme
celles qui sont inactives, donc le pire cas est rarement atteint. T06.9 doit mesurer la valeur réelle.

Autre point : le primaire a une limite mémoire de 1 Gi (`shared_buffers` 256 MB). Chaque connexion
active consomme de la mémoire sur le primaire, donc relever `max_connections` n'est pas gratuit.

### Options (décision d'équipe)

1. **Réduire les pools** (changement simple, dans `settings.yaml` de chaque overlay) :
   `Maximum Pool Size=5` donne 5 × 5 × 5 = 125 pour les API au pire. Fixer aussi la taille du pool
   de Keycloak (`KC_DB_POOL_MAX_SIZE`, par exemple 20 par pod). Le total reste proche de 200 :
   à confirmer par la mesure.
2. **Limiter `maxReplicas`** pour les API peu sollicitées (rewards, leaderboard), à décider avec les
   résultats du test de charge.
3. **PgBouncer** (objet `Pooler` de CloudNativePG) devant `postgres-rw` : solution robuste, les pools
   des applications peuvent rester à 10. À valider avant : chaque API fixe `Search Path=<schéma>`
   à la connexion, ce qui peut être ignoré en mode transaction de PgBouncer. Il faudrait fixer le
   `search_path` sur le rôle (`ALTER ROLE ... SET search_path`) ou rester en mode session.

### Vérification en live

Depuis un pod PostgreSQL (le compte `postgres` n'est pas accessible par le réseau,
`enableSuperuserAccess: false`) :

```bash
kubectl exec -n database -it postgres-1 -c postgres -- psql -d lantern -c "SHOW max_connections;"
kubectl exec -n database -it postgres-1 -c postgres -- psql -d lantern -c "SHOW superuser_reserved_connections;"
kubectl exec -n database -it postgres-1 -c postgres -- psql -d lantern -c \
  "SELECT usename, state, count(*) FROM pg_stat_activity GROUP BY 1,2 ORDER BY 3 DESC;"
```

(`postgres-1` peut ne pas être le primaire : `kubectl get cluster -n database postgres` indique le primaire actuel.)
