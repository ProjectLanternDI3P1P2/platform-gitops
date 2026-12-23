# Contrôle de la collecte et de la progression

La [topologie provisionnée](../../platform/rabbitmq/leaderboard-definitions.json)
sépare la collecte brute des circuits de progression. Chaque file surveillée
possède une file de rejet durable portant le suffixe `.dead`.

| File | Consommateur attendu | Source |
|---|---|---|
| `leaderboard.raw-events` | Leaderboard | Les cinq échanges d’événements |
| `reward.combat-resolved` | Rewards | `dungeon.progression` |
| `leaderboard.combat-xp` | Leaderboard | `rewards.progression` |
| `player.level-up` | Player | `progression.events` |

La livraison de `progression.level-up.v1` vers Player et vers la collecte est
intentionnelle. Les deux consommateurs doivent conserver leur propre file.
La file `player.dungeon-run-ended` est déclarée par Player et reste hors de ce contrôle.

## Validation hors cluster

À la racine du dépôt, avec Python 3, PyYAML et la version de kubectl de la CI,
exécuter la commande suivante.

```sh
python3 -B -m unittest discover -s observability/statistics -v
```

La CI vérifie les définitions réellement montées par le Job de provisioning,
les autorisations de lecture des comptes applicatifs et les options des
Deployments après rendu Kustomize. Aucun accès au cluster n’est nécessaire.

## Vérification en préproduction

Vérifier le contexte Kubernetes autorisé avant la lecture. Pour afficher uniquement
les options de collecte et de progression des déploiements, utiliser `jq`.

```bash
kubectl config current-context
for app in player dungeon rewards leaderboard; do
  kubectl -n "$app" get deployment "$app-api" -o json |
    jq -r '.metadata.name, (.spec.template.spec.containers[0].env[]
      | select(.name | test("^(RabbitMq__(Enabled|ConsumeCombatXp|PublishXpAwards)|RawEventConsumer__(Enabled|TopologyProvisioned))$"))
      | "  \\(.name)=\\(.value)")'
done
```

Player et Dungeon activent RabbitMQ. Leaderboard active les cinq options.
Rewards active le traitement des XP avec `ConsumeCombatXp=true`, indépendamment
de l’outbox générique qui reste désactivée dans cet overlay. Ce contrôle lit
la configuration déployée. Confirmer l’existence de consommateurs avec les
métriques du broker.

Dans un premier terminal, ouvrir un tunnel local vers le port Prometheus.
Ne pas exposer l’interface de gestion et ne fournir aucun mot de passe.

```sh
kubectl -n rabbitmq port-forward --address 127.0.0.1 service/rabbitmq 15692:15692
```

Dans un autre terminal, lire un seul échantillon du broker K3s à un nœud.
Les [familles de métriques RabbitMQ](https://www.rabbitmq.com/docs/4.1/prometheus)
ci-dessous limitent la réponse aux files. Le script accepte également
`/metrics/per-object`. Fermer le tunnel avec Ctrl+C après vérification.

```bash
set -o pipefail
curl --fail --silent --show-error --max-time 10 \
  'http://127.0.0.1:15692/metrics/detailed?family=queue_coarse_metrics&family=queue_consumer_count' |
  python3 -B observability/statistics/queue_health.py
```

| Code | État | Action |
|---|---|---|
| 0 | OK | Chaque file active a au moins un consommateur. Les files de rejet sont vides et sans lecteur. |
| 1 | ALERT | Rechercher le consommateur absent, les rejets ou un lecteur de file de rejet inattendu. L’option `--max-depth N` alerte aussi au-delà de N messages en attente ou sans acquittement par file active. Calibrer N selon le trafic. |
| 2 | UNKNOWN | Contrôler le tunnel, le vhost `/`, les métriques et le Job de provisioning. Un échantillon incomplet ne prouve pas une file vide. |

Ces codes sont utilisables par une sonde externe. Le contrôle ponctuel ne déploie
aucun agent et ne crée aucune notification. Le nombre de consommateurs ne prouve
pas leur identité. La CI protège la séparation des comptes dans le manifeste.
En cas de rejet, conserver la file pour diagnostic. Après correction, conserver
les identifiants initiaux lors de toute reprise autorisée.

## Retard et rejouabilité

Pour suivre les consolidations en complément des files, lire les journaux
structurés de Leaderboard dans Loki ou consulter les lignes de fin de traitement.

```sh
kubectl -n leaderboard logs deployment/leaderboard-api --since=30m |
  grep 'Warehouse rebuild .* completed'
```

Dans la version de Leaderboard qui expose le détail du lot A, `CompletedAt`
date la publication et `LagSeconds` mesure son écart avec la dernière réception
incluse. Une file vide ne prouve pas la fraîcheur du classement. En présence
d’une partie témoin terminée, vérifier la publication de ses compteurs dans
les cinq minutes et contrôler toute absence de publication. Une période sans
trafic peut accroître cet écart sans incident.

Comparer `EventsProcessed`, `EventsApplied`, `DuplicatesIgnored` et
`EventsIgnored` par consolidation. Les événements ignorés incluent des faits
non éligibles. Ils ne mesurent pas les rejets du broker. Lors d’une reprise en
environnement de test, vérifier que les mêmes identifiants ne produisent ni
second crédit ni seconde victoire. En cas d’indisponibilité du collecteur,
vérifier séparément que la file de Rewards continue à être consommée.
