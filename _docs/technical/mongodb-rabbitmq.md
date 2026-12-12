# MongoDB et RabbitMQ

| Service | Namespace | Adresse interne | Stockage |
| --- | --- | --- | --- |
| MongoDB 7.0, replica set `rs0` à un membre | `mongodb` | `mongodb.mongodb.svc.cluster.local:27017` | 10 Gi, `longhorn-stateful` |
| RabbitMQ 4.1 | `rabbitmq` | `rabbitmq.rabbitmq.svc.cluster.local:5672` (AMQP) | 5 Gi, `longhorn-stateful` |

- `mongodb` (réservé à Leaderboard) est une application du projet `lantern-apps`, générée par
  l'ApplicationSet à partir de `apps/mongodb/overlays/k3s`.
- `rabbitmq` (commun à tous les microservices) est un composant de plateforme : application
  `rabbitmq` du projet `lantern-platform-k3s`, déclarée dans
  `platform/argocd/applications/rabbitmq.yaml` et rendue depuis `platform/rabbitmq`.
  Comme le reste de la plateforme, elle se synchronise à la main.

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
- **Topologie RabbitMQ.** Les applications déclarent elles-mêmes leurs exchanges et leurs
  files. Le Job `rabbitmq-provisioning` ajoute seulement les liaisons
  `<service>.events → progression.events`. Sur K3s, `RawEventConsumer__UseBrokerExchangeOnly`
  limite la liaison de `leaderboard.raw-events` à `progression.events`. Chaque producteur dispose
  du droit d'écriture sur son exchange, et `leaderboard` dispose du droit de lecture sur ses files.
  `leaderboard` dispose aussi du droit d'écriture sur `amq.default` pour acheminer les rejets vers
  `leaderboard.raw-events.dead`.
- **Futurs consommateurs.** La configuration de `player-backend` prévoit déjà une file
  (`player.events.v1`, abonnement à `dungeon.events`, rejet vers `lantern.dead-letter`), mais
  aucun code ne la consomme encore. Le jour où un producteur consomme, ajouter ses droits de
  lecture dans `provisioning-job.yaml`.

## Secrets (jamais dans Git)

Créés par `_scripts/bootstrap-data-services-secrets.ps1`, qui ne remplace jamais un Secret existant.

| Namespace | Secret | Clés |
| --- | --- | --- |
| `mongodb` | `mongodb-root` | `username`, `password` |
| `mongodb` | `mongodb-keyfile` | `keyfile` |
| `mongodb` | `mongodb-users` | `leaderboard`, `leaderboard-migrator` |
| `rabbitmq` | `rabbitmq-admin` | `username`, `password` |
| `rabbitmq` | `rabbitmq-users` | `leaderboard`, `player`, `dungeon`, `combat`, `rewards` |
| `leaderboard` | `leaderboard-mongodb` | `connection-string`, `migration-connection-string` |
| `leaderboard`, `player`, `dungeon`, `combat`, `rewards` | `rabbitmq-credentials` | `username`, `password` |

Changer un mot de passe applicatif : modifier la clé dans `mongodb-users` ou `rabbitmq-users`
**et** le Secret côté application, puis resynchroniser l'application : les Jobs PostSync
appliquent les nouveaux mots de passe. Les comptes `root` et `admin` ne sont créés qu'au
premier démarrage : les changer ensuite se fait à la main dans le serveur.

## Mise en service (ordre)

1. La classe de stockage `longhorn-stateful` est créée par la synchronisation manuelle de
   `cluster-foundation` (étape 5) : la faire avant de synchroniser `mongodb` et `rabbitmq`.
2. Créer les Secrets :

   ```powershell
   powershell -File .\_scripts\bootstrap-data-services-secrets.ps1 -KubeConfig '<kubeconfig>'
   ```

   Fonctionne avec Windows PowerShell 5.1 (`powershell`) comme avec PowerShell 7 (`pwsh`).

3. Fusionner la pull request. La CI valide le rendu Kustomize. Ne pas inverser avec
   l'étape 2 : l'overlay de Leaderboard lit `leaderboard-mongodb` et `rabbitmq-credentials`,
   et son pod ne démarre plus si ces Secrets manquent.
4. `lantern-argocd-bootstrap` applique automatiquement les projets `lantern-apps` et
   `lantern-platform-k3s` (nouvelles destinations) ; l'ApplicationSet crée l'application
   `mongodb` et le parent `platform` déclare l'application `rabbitmq`.
5. Synchroniser à la main `cluster-foundation` pour créer les deux namespaces et poser leurs
   labels Pod Security (synchronisation manuelle par conception). `rabbitmq` ne crée pas son
   namespace (`CreateNamespace=false`).
6. Synchroniser à la main `platform`, puis l'application `rabbitmq`.
7. Vérifier que les Jobs `mongodb-bootstrap` et `rabbitmq-provisioning` sont `Complete`.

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
`RawEventConsumer__UseBrokerExchangeOnly` avec leurs tags et digests publiés.

1. Vérifier que `player.events` route `player.game-session-participant-joined.v1` vers
   `progression.events` et qu'un consommateur écoute `leaderboard.raw-events`.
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
