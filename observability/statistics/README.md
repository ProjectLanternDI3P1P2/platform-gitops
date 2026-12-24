# Contrôle de la collecte et de la progression

La [topologie complète](../../platform/rabbitmq/leaderboard-definitions.json)
sépare la collecte brute des circuits de progression. Chaque file surveillée
possède une file de rejet durable portant le suffixe `.dead`.

| File | Consommateur attendu | Source |
|---|---|---|
| `leaderboard.raw-events` | Leaderboard | Les cinq échanges d’événements |
| `reward.dungeon-run-ended` | Rewards | `dungeon.events` pour D02 et, après activation du lot E, D01 |
| `reward.combat-resolved` | Rewards | `dungeon.progression` |
| `combat.dungeon-acceptance` | Combat | `dungeon.progression` |
| `leaderboard.dungeon-acceptance` | Leaderboard | `dungeon.progression` |
| `combat.reward-confirmation` | Combat | `rewards.progression` |
| `leaderboard.combat-xp` | Leaderboard | `rewards.progression` |
| `player.level-up` | Player | `progression.events` |

Le même `dungeon.combat-resolved.v1` arrive dans trois files distinctes. Rewards,
Combat et Leaderboard peuvent ainsi traiter chacun sa copie. Combat reçoit
également `rewards.combat-confirmed.v1` avant de publier sa fin de combat.
Les messages de preuve restent sur les échanges privés de progression.

La livraison de `progression.level-up.v1` vers Player et vers la collecte est
intentionnelle. Les deux consommateurs doivent conserver leur propre file.
La file `player.dungeon-run-ended` est déclarée par Player et reste hors de ce contrôle.
La file `reward.dungeon-run-ended` garde son nom historique. Un même lecteur
Rewards traite la clôture D02 et, après activation, l’ouverture D01. Cette copie
durable permet de reprendre les appels `OpenRunInventory` et `CloseRunInventory`
manqués et de rapprocher les mouvements par héros, y compris les bilans à zéro.
Vérifier que son consommateur est actif et que sa file de rejet est vide avant
de tester une victoire sans consommable.

## Validation hors cluster

À la racine du dépôt, avec Python 3, PyYAML et la version de kubectl de la CI,
exécuter la commande suivante.

```sh
python3 -B -m unittest discover -s observability/statistics -v
python3 -B .github/scripts/validate-migration-jobs.py
```

La CI vérifie les définitions réellement montées par le Job de provisioning,
les autorisations de lecture et d’écriture, les options des Deployments après
rendu Kustomize et l’authentification du chemin des succès sur les deux domaines. Aucun accès au cluster n’est nécessaire.

## Lot E · Contrôle des images et ordre de mise en service

Argo CD synchronise RabbitMQ automatiquement depuis `main`. Le
[générateur Kustomize](../../platform/rabbitmq/kustomization.yaml) monte donc
[la définition historique](../../platform/rabbitmq/leaderboard-legacy.json)
par défaut sous le nom attendu par le Job. La CI vérifie que **seule la liaison
D01 vers Rewards** la distingue de la définition complète utilisée en local.
Un ancien lecteur Rewards rejetterait D01. Le passage à la définition complète
fait l’objet d’une promotion distincte, après vérification de toutes les répliques.

### Avant la promotion

Sur la branche candidate, utiliser les cinq dépôts backend avec leurs tags de
publication et un moteur Docker disposant des images locales par empreinte.
Le paramètre `--sources` désigne le répertoire parent de ces dépôts.

```sh
python3 -B observability/statistics/verify_images.py --sources ..
```

Le script rend les cinq overlays avec `kubectl kustomize`. Il lit le registre
attendu dans la [configuration de Harbor](../../platform/harbor/values.yaml)
et vérifie que la migration et l’API emploient la même image avec version et empreinte SHA-256.
Il cherche les fonctions attendues dans le commit du tag Git, puis rapproche
l’empreinte et les étiquettes OCI `source` et `revision` de l’image locale.
Il n’effectue ni téléchargement ni déploiement. `--app rewards` limite le
diagnostic à un service. Seul un contrôle complet avec un code de sortie 0
permet de poursuivre. Une incohérence donne 1 (`BLOCKED`). Un outil, tag,
dépôt ou artefact local inaccessible donne 2 (`UNKNOWN`). Les marqueurs de
code et les métadonnées OCI sont des indices de compatibilité. Conserver les
contrôles de provenance habituels et les essais fonctionnels en préproduction.

### Ordre des opérations

1. Prévoir une fenêtre sans nouvelles parties. Attendre la fin des parties en
   cours et contrôler les files et les journaux d’envoi. Conserver les messages
   en attente. Vérifier les sauvegardes et la disponibilité des bases et du broker.
   Pour chaque application, attendre le succès du Job `PreSync` avec `--migrate`
   et le remplacement de toutes les anciennes répliques avant l’étape suivante.
2. Mettre à jour Leaderboard en premier. Vérifier la relecture des anciennes
   données JSON des champs 38 et 39 et celle des nouveaux messages Protobuf
   typés des champs 40 et 41 avant d’activer les producteurs correspondants.
3. Mettre à jour Player pour l’identité `player_id` de `GetOwnedHeroReply`,
   puis Rewards pour la migration `RewardReliability`, l’inventaire à l’entrée
   et à la sortie, le consommateur D01/D02 et le traitement des vaincus de D04.
   Vérifier le catalogue et les confirmations de combat.
4. Mettre à jour Combat pour la lecture de l’inventaire et les preuves de combat,
   puis Dungeon pour les RPC d’inventaire, les ennemis vaincus et l’indicateur de
   simulation de D04. Vérifier les empreintes des images en service dans Argo CD.
5. Relancer le contrôle sur les cinq versions effectivement retenues. Sur la
   branche d’activation, enregistrer son résultat uniquement en cas de succès.

   ```sh
   versions=$(python3 -B observability/statistics/verify_images.py --sources .. --baseline) &&
     printf '%s\n' "$versions" > platform/rabbitmq/statistics-baseline.json
   ```

   Dans le même changement, remplacer `leaderboard-definitions.json=leaderboard-legacy.json`
   par `leaderboard-definitions.json` dans le générateur. Relancer les validations
   hors cluster et joindre le résultat du contrôle à la revue. La CI exige les
   cinq références et refuse une version inférieure ou une empreinte modifiée
   à version égale. La référence conserve les premières versions vérifiées.
   Pour chaque promotion suivante, refaire le contrôle sur les candidats.
   Une version supérieure à elle seule ne garantit pas la compatibilité.
6. Après validation, vérifier le Job `PostSync` de RabbitMQ et les deux liaisons
   vers `reward.dungeon-run-ended`. Tester une partie sans recharge de fiole.
   Vérifier un seul inventaire initial R08 par héros, le bilan final R13, les XP
   et R18, ainsi que R02 pour les objets réellement reçus. Rejouer les mêmes
   identifiants en préproduction et vérifier l’absence de second gain. Une
   simulation ne doit distribuer aucun gain. Contrôler les rejets et la fraîcheur
   du classement avant la reprise générale.

En cas d’incident, suspendre les nouveaux départs et conserver les journaux
et les files. L’import de définitions RabbitMQ est additif. Revenir au fichier
historique ne retire pas une liaison déjà créée. Avant tout retour à un lecteur
D02 seul, faire retirer explicitement la liaison D01 vers Rewards, traiter les
messages restants avec le lecteur compatible et contrôler la file de rejet.
Conserver un lecteur Leaderboard capable de relire les événements déjà émis.

## Vérification en préproduction

Vérifier le contexte Kubernetes autorisé avant la lecture. Pour afficher uniquement
les options de collecte et de progression des déploiements, utiliser `jq`.

```bash
kubectl config current-context
for app in player dungeon combat rewards leaderboard; do
  kubectl -n "$app" get deployment "$app-api" -o json |
    jq -r '.metadata.name, (.spec.template.spec.containers[0].env[]
      | select(.name | test("^(RabbitMq__(Enabled|ConsumeCombatXp|ConsumeCombatProofs|ConsumeCombatAcceptances|PublishCombatConfirmations|PublishBestiary|PublishEvidence|PublishContextFacts|PublishInventoryFacts|ConsumeRunClosures|RunClosureQueueName|PublishXpAwards|DungeonAcceptanceQueueName|RewardConfirmationQueueName|AcceptanceQueueName)|RawEventConsumer__(Enabled|TopologyProvisioned))$"))
      | "  \\(.name)=\\(.value)")'
done
```

Player et Dungeon activent RabbitMQ. Leaderboard active notamment
`ConsumeCombatAcceptances` en plus des options de collecte et de progression.
Rewards active `ConsumeCombatXp`, `PublishCombatConfirmations`,
`ConsumeRunClosures`, `PublishContextFacts` et `PublishInventoryFacts`. Combat active
`PublishBestiary`, `PublishEvidence` et
`ConsumeCombatProofs`. Ces traitements fonctionnent indépendamment de l’outbox
générique dans les overlays Combat et Rewards. Vérifier les noms de files dans
le tableau ci-dessus puis contrôler les métriques du broker.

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
| 0 | OK | Les abonnements correspondent au mode de lecture attendu. Les files de rejet sont vides et sans lecteur. |
| 1 | ALERT | Rechercher un abonnement absent ou inattendu et les éventuels rejets. L’option `--max-depth N` alerte aussi au-delà de N messages en attente ou sans acquittement par file active. Calibrer N selon le trafic. |
| 2 | UNKNOWN | Contrôler le tunnel, le vhost `/`, les métriques et le Job de provisioning. Un échantillon incomplet ne prouve pas une file vide. |

Pour détecter une accumulation persistante, comparer deux mesures espacées
d’un intervalle supérieur au temps de traitement habituel. Dans cet exemple,
le tunnel reste ouvert pendant les deux mesures.

```bash
set -euo pipefail
url='http://127.0.0.1:15692/metrics/detailed?family=queue_coarse_metrics&family=queue_consumer_count'
previous=$(mktemp)
trap 'rm -f -- "$previous"' EXIT
curl --fail --silent --show-error --max-time 10 "$url" > "$previous"
sleep 60
curl --fail --silent --show-error --max-time 10 "$url" |
  python3 -B observability/statistics/queue_health.py --previous "$previous"
```

Le motif `backlog-not-falling` signale une file active dont la profondeur,
déjà positive, reste stable ou augmente. Une arrivée continue de messages
peut aussi produire ce signal. Examiner les débits et les journaux du
consommateur. Les motifs `dead-letters`, `unexpected-dlq-consumers`,
`unexpected-consumers` et `depth-limit` identifient les autres alertes.

Les trois files de Rewards et Combat apparaissent avec `mode=poll`. Leurs services
utilisent `Basic.Get`. Il est donc normal que le broker annonce zéro abonné.
Un abonné sur ces files déclenche une alerte. Pour vérifier que les workers
tournent, surveiller leur profondeur avec `--max-depth`, renouveler la mesure
pendant un combat témoin et contrôler les journaux des deux services en cas
d’accumulation. Une file vide ne permet pas de confirmer la disponibilité
d’un worker en interrogation périodique.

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

## Lot D · Contextes et économie

1. Installer la migration et le lecteur Leaderboard avant de démarrer la publication des nouvelles routes. Les liaisons existantes vers `leaderboard.raw-events` couvrent `player.events`, `combat.events`, `dungeon.events` et `rewards.events`.
2. Migrer les bases Combat, Dungeon et Reward. Vérifier la première version du bestiaire avec `PublishBestiary` et celle du catalogue d’objets avec `PublishContextFacts`. Vérifier ensuite les fermetures de lobby, les recherches et les intervalles d’activité sur une partie de test.
3. Vérifier que `GET /api/leaderboard/v1/players/me/wallet-statistics` refuse les requêtes anonymes sur les deux domaines. Un compte sans portefeuille couvert reçoit une liste vide. Ne jamais journaliser de soldes, de jetons ou le contenu des messages.

Pour suspendre les publications du bestiaire et de l’économie, désactiver les deux nouveaux paramètres et conserver les données en attente dans les bases des producteurs. Les confirmations du lot B et les détails du lot C disposent de leurs propres options.
