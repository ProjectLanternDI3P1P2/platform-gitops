# Requests et limits proposées (T06.1)

Date : 16 décembre 2026
À relire par l'équipe avant d'appliquer dans les manifests (T06.2).

## Méthode

- **Au repos** : `kubectl top pods -A --containers` relevé à 12h26, une dizaine de minutes après la fin du test, une fois les pods revenus à leur minimum (valeur la plus haute parmi les pods d'un service).
- **En charge** : pic observé pendant le test de charge de 13 minutes (150 joueurs virtuels), relevé toutes les 30 secondes. Voir `rapport-test-de-charge-T06-6-8-9.md`.
- **Règles de calcul** : request CPU proche du p95 observé en charge, request mémoire proche du pic plus 20 %, arrondie, limit mémoire environ 2 fois le pic (une seule mesure, donc de la marge), limit CPU conservée ou relevée si le pic s'en approche.

Les valeurs sont **provisoires** : elles viennent d'un seul test, et les pics ne sont pas des p95.

## Tableau

| Service | Utilisation observée (au repos / pic en charge) | Requests actuelles | Limits actuelles | Requests proposées | Limits proposées |
|---|---|---|---|---|---|
| dungeon-api | 6m, 211Mi / 436m, 223Mi | 100m, 256Mi | 1 CPU, 1Gi | 250m, 320Mi | 1 CPU, 512Mi |
| leaderboard-api | 4m, 143Mi / 240m, 175Mi | 100m, 256Mi | 1 CPU, 1Gi | 200m, 256Mi | 1 CPU, 512Mi |
| Keycloak | 3m, 582Mi / 765m, 579Mi | 250m, 1Gi | 900m, 1536Mi | 500m, 768Mi | 1500m, 1536Mi |
| Traefik | 3m, 96Mi / 356m, 105Mi | 200m, 256Mi | 1 CPU, 1Gi | 250m, 128Mi | 1 CPU, 256Mi |
| combat-api | 4m, 162Mi / 40m, 164Mi | 100m, 256Mi | 1 CPU, 1Gi | inchangé (peu sollicité) | inchangé |
| player-api | 3m, 174Mi / 58m, 180Mi | 100m, 256Mi | aucune CPU, 512Mi | inchangé (peu sollicité) | inchangé |
| rewards-api | 6m, 134Mi / 10m, 134Mi | 100m, 256Mi | 1 CPU, 1Gi | inchangé (non sollicité) | inchangé |
| frontend-game | 1m, 70Mi / 22m, 70Mi | 50m, 128Mi | aucune CPU, 384Mi | inchangé (non sollicité) | inchangé |
| frontend-public | 1m, 63Mi / 3m, 63Mi | 50m, 128Mi | aucune CPU, 384Mi | inchangé (non sollicité) | inchangé |
| PostgreSQL (primaire) | non mesuré | 250m, 512Mi | aucune CPU, 1Gi | à mesurer | à mesurer |

La mémoire change très peu entre le repos et la charge (cas des applications .NET et de Keycloak, qui gardent leur mémoire) : les requests mémoire doivent donc être proches de l'usage au repos, et pas seulement du pic.

## Statut : valeurs retenues et appliquées (T06.2)

L'équipe a relu le tableau le 16/12/2026 et conserve toutes les valeurs proposées. Elles ont été appliquées dans platform-gitops (branche `t06-2-requests-limits`, PR n° : à compléter).

- `dungeon-api` et `leaderboard-api` : nouveau fichier `resources.yaml` dans leur overlay, pour ne pas modifier combat et rewards qui partagent la base `_bases/dotnet-api`.
- Keycloak : `platform/keycloak/deployment-keycloak.yaml`.
- Traefik : `platform/traefik/k3s/helmchartconfig.yaml`.

Vérification faite après le merge, le 16/12/2026 vers 13h25 :

- Argo CD : `dungeon`, `leaderboard`, `keycloak`, `traefik` et `platform` sont `Synced` et `Healthy`.
- `kubectl describe pod` confirme les requests et limits sur dungeon, Keycloak et Traefik. Aucun redémarrage, tous les pods sont `Ready`.
- Les HPA affichent des métriques réelles (par exemple `dungeon-api` 8 %/70 %), sans `<unknown>`.
- Les pods combat, rewards, player et frontends gardent leurs valeurs d'origine.

Le comportement des HPA avec ces nouvelles requests n'a pas été retesté sous charge.

## Points à décider avec l'équipe

1. **Keycloak** : son CPU a atteint 85 % de sa limite (765m sur 900m) et le login est la route la plus lente. Passer la limite CPU à 1500m est proposé.
2. **Limite CPU de `player-api` et des frontends** : ils n'en ont pas aujourd'hui, ce qui évite le throttling. Il faut décider de les laisser ainsi ou d'en ajouter une, et le noter ici.
3. **Lien avec les HPA** : le seuil de 70 % se calcule sur la request CPU. Avec 250m pour `dungeon-api`, le seuil de scale-up passe de 70m à 175m, ce qui évite de monter au maximum de pods dès les premières minutes.
4. **Services peu ou pas testés** (`combat`, `player`, `rewards`, frontends) : à mesurer avec un parcours de test plus complet avant de modifier leurs valeurs.
5. **PostgreSQL** : relever `kubectl top pod -n database` pendant un prochain test.
