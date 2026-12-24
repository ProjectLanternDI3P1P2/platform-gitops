# MongoDB, RabbitMQ et Redis

| Service | Namespace | Adresse interne | Stockage |
| --- | --- | --- | --- |
| MongoDB 7.0, replica set `rs0` à un membre | `mongodb` | `mongodb.mongodb.svc.cluster.local:27017` | 10 Gi, `longhorn-stateful` |
| RabbitMQ 4.1 | `rabbitmq` | `rabbitmq.rabbitmq.svc.cluster.local:5672` (AMQP) | 5 Gi, `longhorn-stateful` |
| Redis 8.2 | `redis` | `redis.redis.svc.cluster.local:6379` | Éphémère (`emptyDir`) |

- `mongodb` (réservé à Leaderboard) est une application du projet `lantern-apps`, générée par
  l'ApplicationSet à partir de `apps/mongodb/overlays/k3s`.
- `rabbitmq` (commun à tous les microservices) est un composant de plateforme : application
  `rabbitmq` du projet `lantern-platform-k3s`. Le bootstrap Argo CD existant applique
  [son manifeste](../../bootstrap/argocd/k3s/rabbitmq.yaml). L'application synchronise
  `platform/rabbitmq` sur `main` et exécute le Job de provisioning après le déploiement.
- `redis` fournit le backplane SignalR de Dungeon, Player et Combat. Chaque service
  utilise un préfixe de canaux distinct. Le bootstrap Argo CD synchronise `platform/redis`
  sans pruning. Les messages Pub/Sub sont transitoires et peuvent être perdus si l'unique
  instance Redis est indisponible.
- Traefik utilise un cookie d'affinité par service pour envoyer `/negotiate` et
  l'ouverture du WebSocket au même pod. Le frontend de production utilise le gateway
  sur la même origine.

## Choix

- **Replica set MongoDB.** Leaderboard écrit avec `w: majority` + journal et se connecte avec
  `replicaSet=rs0` (ADR-0037 de `leaderboard-backend`) : un replica set est obligatoire, même
  avec une seule instance. Le membre est déclaré sous le nom stable du pod
  (`mongodb-0.mongodb-headless.mongodb.svc.cluster.local`), résolu depuis tous les namespaces.
  Le changer après la mise en service demanderait un `rs.reconfig`.
- **Accès réseau.** MongoDB n'accepte que le namespace `leaderboard` (NetworkPolicy
  `mongodb-ingress`). RabbitMQ reste commun à tous les services : AMQP et métriques sont
  ouverts au cluster, l'API de management seulement au namespace `rabbitmq`.
- **Classe de stockage `longhorn-stateful`.** `longhorn-db` garde une seule copie parce que la
  redondance vient des 3 instances PostgreSQL. MongoDB et RabbitMQ n'ont qu'une instance :
  la redondance doit venir de Longhorn (3 copies). `Retain` protège contre une suppression
  accidentelle du PVC.
- **Comptes MongoDB.** `leaderboard` n'a que `find` et `insert` sur `progression_lake`
  (magasin en ajout seul). La collection `raw_events`, son validateur et ses index sont créés
  par le Job `mongodb-bootstrap`, qui reprend `RawEventCollectionInitializer` : l'image de
  Leaderboard ne l'exécute jamais (seuls les tests l'appellent). Une évolution du schéma
  côté `leaderboard-backend` doit être reportée dans `bootstrap-job.yaml`.
  `leaderboard-migrator` reste disponible pour les migrations futures.
- **Topologie RabbitMQ.** Avant l’activation du lot E, le Job `rabbitmq-provisioning` importe
  [la définition historique](../../platform/rabbitmq/leaderboard-legacy.json).
  [La définition complète](../../platform/rabbitmq/leaderboard-definitions.json) utilisée par
  Docker Compose ajoute la liaison de début de donjon vers Rewards. Les cinq exchanges producteurs sont liés directement à la file
  quorum `leaderboard.raw-events` avec `#`. Le broker rejette les messages vers la file quorum
  `leaderboard.raw-events.dead` via l'exchange par défaut. Avec
  `RawEventConsumer__TopologyProvisioned=true`, Leaderboard consomme la file provisionnée avec un
  compte qui lit aussi les tirages et les acceptations de combat et écrit sur `progression.events`.

## Progression en cours de partie

Pour valider les liaisons et contrôler les consommateurs, les files de rejet et les retards,
suivre la [procédure de contrôle de la collecte](../../observability/statistics/README.md).

| Exchange | Clé | File | Consommateur |
| --- | --- | --- | --- |
| `dungeon.events` | `dungeon.dungeon-run-ended.v1` et, après [activation du lot E](../../observability/statistics/README.md), `dungeon.dungeon-run-started.v1` | `reward.dungeon-run-ended` | Rewards |
| `dungeon.progression` | `dungeon.combat-resolved.v1` | `reward.combat-resolved` | Rewards |
| `dungeon.progression` | `dungeon.combat-resolved.v1` | `combat.dungeon-acceptance` | Combat |
| `dungeon.progression` | `dungeon.combat-resolved.v1` | `leaderboard.dungeon-acceptance` | Leaderboard |
| `rewards.progression` | `rewards.combat-confirmed.v1` | `combat.reward-confirmation` | Combat |
| `rewards.progression` | `rewards.combat-xp.v1` | `leaderboard.combat-xp` | Leaderboard |
| `progression.events` | `progression.level-up.v1` | `player.level-up` | Player |

Les échanges `dungeon.progression` et `rewards.progression` transportent des
messages Protobuf spécifiques. La résolution du donjon est livrée à trois files
distinctes pour ne mettre aucun des consommateurs en concurrence. Combat
rapproche l’acceptation du donjon et la confirmation de Rewards avant de publier
`combat.combat-completed.v1` sur `combat.events`. Les preuves restent privées.
Les liaisons `#` de la collecte brute restent limitées aux cinq échanges d’événements.
Les crédits et les changements de niveau rejoignent donc aussi `leaderboard.raw-events`.
Pour le lot C, installer d’abord la topologie et le lecteur Leaderboard.
Les lots de détails `combat.evidence-batch.v1`, `dungeon.evidence-batch.v1`
et `rewards.evidence-batch.v1` utilisent les liaisons `#` existantes de la
collecte. La fin de run est également livrée séparément à Rewards, qui publie
les bilans d’inventaire avec `ConsumeRunClosures` et `PublishInventoryFacts`.
Combat utilise `PublishEvidence` avec `ConsumeCombatProofs`. Déployer les
producteurs après leurs migrations. Pour suspendre ces flux, désactiver les
indicateurs correspondants en conservant les files et leurs messages.

Chaque nouvelle file quorum possède une file de rejet durable suffixée `.dead`.
Après correction d'une erreur, rejouer sur la file d'origine avec les identifiants initiaux.

Synchroniser RabbitMQ et vérifier le Job de provisioning avant les nouvelles images.
Vérifier la présence de `rabbitmq-credentials` dans le namespace `combat`.
Le script de bootstrap crée déjà ce Secret. Les files de preuve peuvent accumuler
des messages en attendant la promotion des images compatibles. Contrôler leur
vidage et les éventuels rejets dès que ces images sont déployées.
Appliquer les migrations de chaque service avant son démarrage. Déployer Player avec
ses routes internes, Leaderboard et Rewards avant d'activer les nouveaux rapports de combat.
Dungeon accepte les anciens appels et doit être à jour avant que Player démarre des
runs de niveau supérieur à 1. Activer Combat avec le contrat qui fournit l'heure de fin.
Le traitement des tirages dans Rewards est indépendant de l'activation du butin.

## Secrets (jamais dans Git)

Créés par `_scripts/bootstrap-data-services-secrets.ps1`, qui ne remplace jamais un Secret existant.

| Namespace | Secret | Clés |
| --- | --- | --- |
| `mongodb` | `mongodb-root` | `username`, `password` |
| `mongodb` | `mongodb-keyfile` | `keyfile` |
| `mongodb` | `mongodb-users` | `leaderboard`, `leaderboard-migrator` |
| `rabbitmq` | `rabbitmq-admin` | `username`, `password` |
| `rabbitmq` | `rabbitmq-users` | `leaderboard`, `player`, `dungeon`, `combat`, `rewards` |
| `redis` | `redis-auth` | `password`, `users.acl` |
| `dungeon`, `player`, `combat` | `redis-connection` | `connection-string` |
| `leaderboard` | `leaderboard-mongodb` | `connection-string`, `migration-connection-string` |
| `leaderboard`, `player`, `dungeon`, `combat`, `rewards` | `rabbitmq-credentials` | `username`, `password` |

Changer un mot de passe applicatif : modifier la clé dans `mongodb-users` ou `rabbitmq-users`
**et** le Secret côté application, puis resynchroniser l'application : les Jobs PostSync
appliquent les nouveaux mots de passe. Les comptes `root` et `admin` ne sont créés qu'au
premier démarrage : les changer ensuite se fait à la main dans le serveur.

Pour changer le mot de passe Redis, planifier une interruption du temps réel.
Supprimer ensemble `redis/redis-auth` et les trois Secrets `redis-connection`
des namespaces `dungeon`, `player` et `combat`. Relancer le script, puis redémarrer
Redis et les trois Deployments API pour recharger leurs identifiants.

## Mise en service initiale

Avant de synchroniser les overlays Dungeon, Player et Combat et de promouvoir leurs images avec Redis :

1. Après fusion des manifests GitOps, synchroniser `cluster-foundation` pour créer le namespace
   `redis` et la classe de stockage `longhorn-stateful` lors de l'installation du cluster.
2. Créer les Secrets :

   ```powershell
   powershell -File .\_scripts\bootstrap-data-services-secrets.ps1 -KubeConfig '<kubeconfig>'
   ```

   Fonctionne avec Windows PowerShell 5.1 (`powershell`) comme avec PowerShell 7 (`pwsh`).

3. Vérifier que l'application Argo CD `redis` est `Healthy` ; la synchroniser si ses retries
   initiaux ont expiré avant la création du namespace et du Secret.
4. Vérifier que les Jobs `mongodb-bootstrap` et `rabbitmq-provisioning` sont `Complete`.
   Une fois Redis `Healthy` et les trois Secrets applicatifs présents, synchroniser
   Dungeon, Player et Combat. Attendre la fin de chaque rollout avant de vérifier la
   réception d'événements SignalR entre deux clients connectés à des pods différents.

Sur un cluster déjà initialisé, les changements Git de topologie sont appliqués par
la synchronisation automatique de `rabbitmq`. La consommation avec le compte en lecture seule
requiert une image Leaderboard prenant en charge `RawEventConsumer__TopologyProvisioned`.

## Raccordement des producteurs

L'overlay K3s de Player active RabbitMQ avec le Secret `rabbitmq-credentials` du namespace
`player`. Les autres producteurs peuvent suivre le modèle de la branche
`feat/rabbitmq-producers` dans leurs overlays respectifs.

```yaml
- name: RabbitMq__Enabled
  value: "true"
- name: RabbitMq__HostName
  value: rabbitmq.rabbitmq.svc.cluster.local
- name: RabbitMq__UserName
  valueFrom: { secretKeyRef: { name: rabbitmq-credentials, key: username } }
- name: RabbitMq__Password
  valueFrom: { secretKeyRef: { name: rabbitmq-credentials, key: password } }
```

`RabbitMq__ExchangeName` doit rester `<service>.events`, la valeur par défaut des dépôts.

### Collecte d'une participation Player (AB#1044)

Utiliser un environnement de recette isolé. Vérifier la présence des Secrets RabbitMQ et MongoDB,
la réussite des Jobs `rabbitmq-provisioning` et `mongodb-bootstrap`, puis promouvoir les images
Player et Leaderboard qui incluent respectivement `ParticipantJoined` et
`RawEventConsumer__TopologyProvisioned` avec leurs tags et digests publiés.

1. Vérifier que `player.events` route `player.game-session-participant-joined.v1` vers
   `leaderboard.raw-events` et qu'un consommateur écoute cette file.
2. Créer un lobby solo en tant que joueur authentifié. Relever le `sessionId` retourné, puis le
   `messageId` publié par Player. Capturer le corps AMQP dans une file d'observation temporaire liée
   à cette clé sur `player.events`.
3. Chercher le même `messageId` dans `progression_lake.raw_events`. Vérifier `transactionId`,
   `producer = Player`, `receivedAt` et `parseStatus = Valid`. Comparer les octets capturés au
   champ binaire `payload` et vérifier que l'enveloppe contient le `sessionId` de l'action.
4. Répéter avec un arrêt contrôlé du collecteur avant l'écriture MongoDB. Vérifier que la livraison
   est en cours sans ACK et qu'aucun reçu ne porte encore ce `messageId`. Relancer le collecteur et
   retrouver le reçu avec le même `messageId`, les mêmes octets et `redelivered = true`.

## Validation

```bash
# Services et volumes
kubectl -n mongodb get pods,svc,pvc
kubectl -n rabbitmq get pods,svc,pvc
kubectl -n mongodb logs job/mongodb-bootstrap
kubectl -n rabbitmq logs job/rabbitmq-provisioning

# Replica set
kubectl -n mongodb exec mongodb-0 -- mongosh --quiet --eval 'rs.status().members[0].stateStr'
# attendu : PRIMARY

# Connexion de Leaderboard à MongoDB (compte applicatif, depuis le namespace leaderboard)
kubectl -n leaderboard run mongo-check --rm -it --restart=Never --image=mongo:7.0 \
  --overrides='{"spec":{"containers":[{"name":"mongo-check","image":"mongo:7.0","stdin":true,"tty":true,
  "command":["sh","-c","mongosh \"$URI\" --quiet --eval \"db.raw_events.find().limit(1).toArray()\""],
  "env":[{"name":"URI","valueFrom":{"secretKeyRef":{"name":"leaderboard-mongodb","key":"connection-string"}}}]}]}}'

# Publication puis consommation d'un message (API de management, compte admin)
kubectl -n rabbitmq port-forward svc/rabbitmq 15672:15672
#   publier sur combat.events avec la clé combat.combat-started.v1
#   -> le message doit apparaître dans la file leaderboard.raw-events, puis être consommé
#      par Leaderboard (compteur "Ready" à 0) et stocké dans progression_lake.raw_events.

# Persistance : redémarrer les pods puis refaire les vérifications ci-dessus
kubectl -n mongodb delete pod mongodb-0
kubectl -n rabbitmq delete pod rabbitmq-0
```
