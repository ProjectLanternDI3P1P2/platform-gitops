# Installation et configuration de Kyverno sur Lantern

**Projet :** Lantern — US-07, moteur de politiques Kubernetes  
**Date de référence :** 18 décembre 2026  
**Environnement :** K3s, Argo CD, Harbor, Ansible  
**Versions :** chart Helm Kyverno 3.10.0, Kyverno v1.20.0 ; K3s v1.36.4+k3s1 observé

## 1. Objectif et architecture

Kyverno contrôle les nouvelles ressources soumises à l'API Kubernetes et évalue périodiquement les ressources existantes. L'objectif de l'US-07 est d'empêcher les configurations de workloads dangereuses et de disposer de preuves de conformité. Les contrôles de registre, de signature Cosign et de provenance (US-15) utilisent également Kyverno, mais constituent un périmètre distinct.

Le déploiement est réalisé par GitOps dans le dépôt [platform-gitops](https://github.com/ProjectLanternDI3P1P2/platform-gitops). Argo CD installe le chart Helm et applique les politiques déclarées dans Git. Une modification manuelle dans le cluster n'est pas le mode de maintenance normal.

```mermaid
flowchart LR
    G[Git main] --> A[Argo CD]
    A --> K[Kyverno chart Helm]
    A --> P[Politiques CEL]
    U[API Kubernetes] --> W[Webhook admission]
    W --> K
    K --> P
    K --> H[Harbor et Cosign]
    K --> R[PolicyReports]
```

| Composant | Rôle | Réplicas observés |
|---|---|---:|
| Admission controller | Validation des requêtes d'admission | 3 |
| Background controller | Traitements de politiques en arrière-plan | 1 |
| Reports controller | Production et agrégation des rapports | 1 |
| Cleanup controller | Exécution des politiques de nettoyage | 1 |

La haute disponibilité concerne le contrôleur d'admission. Les trois autres contrôleurs restent à une réplique dans la configuration Lantern. Le test d'une panne réelle n'a pas été effectué.

## 2. Prérequis

- Accès à Git et à Argo CD avec droits de synchronisation des applications concernées.
- Accès administrateur à l'API Kubernetes pour le diagnostic (`sudo k3s kubectl` sur un serveur K3s, ou kubeconfig approuvé).
- Nœuds Linux et capacité d'exécuter trois réplicas d'admission sur des workers distincts.
- Accès HTTPS à Harbor : `10.4.111.200:18443` ; CA privée validée indépendamment ; credentials de lecture limités au besoin.
- Sauvegarde des valeurs Helm et des manifests précédemment fonctionnels. Vérification du quorum etcd avant toute maintenance des masters.
- Helm sur le poste de validation ou dans la CI ; son installation sur chaque master n'est pas nécessaire.

Contrôler le cluster et les labels :

```bash
kubectl get nodes -o wide
kubectl get --raw='/readyz?verbose'
kubectl get nodes -L kubernetes.io/os,node-role.kubernetes.io/worker
```

Le 18 décembre, les trois masters (01, 02, 03) et trois workers (01, 02, 04) étaient Ready. Le label des workers est `node-role.kubernetes.io/worker=worker`. Le worker 03 figurait dans un ancien inventaire mais n'était pas présent dans cette liste Kubernetes.

## 3. Organisation GitOps

| Chemin ou ressource | Fonction |
|---|---|
| `platform/kyverno/values.yaml` | Configuration du chart Kyverno |
| `platform/kyverno/policies/kustomization.yaml` | Liste des manifests de politiques à déployer |
| `platform/kyverno/policies/lantern-workload-security.yaml` | Dix politiques de sécurité des workloads |
| `platform/kyverno/tests/` | Fixtures, attentes et contexte CLI |
| `.github/workflows/validate-kyverno.yaml` | Validation de non-régression |
| AppProject `lantern-platform-k3s` | Autorisations Argo CD |
| Application `kyverno` | Installation du chart et configuration Helm |
| Application `kyverno-policies` | Déploiement des politiques avec Kustomize |

Pour retrouver les fichiers déclarant les applications et le projet sans supposer leur nom :

```bash
git grep -n 'name: lantern-platform-k3s'
git grep -n 'name: kyverno-policies'
git grep -n 'name: kyverno'
```

Extrait de la configuration effectivement observée pour l'application `kyverno` (section `spec` ; conserver les autres champs de l'application existante) :

```yaml
project: lantern-platform-k3s
sources:
  - chart: kyverno
    repoURL: https://kyverno.github.io/kyverno/
    targetRevision: "3.10.0"
    helm:
      releaseName: kyverno
      valueFiles:
        - $values/platform/kyverno/values.yaml
  - repoURL: https://github.com/ProjectLanternDI3P1P2/platform-gitops.git
    targetRevision: main
    ref: values
destination:
  server: https://kubernetes.default.svc
  namespace: kyverno
```

L'AppProject doit autoriser la source Git, le dépôt Helm et les destinations `kyverno` et `kyverno-exceptions`. Sa liste de ressources cluster doit inclure, parmi les ressources nécessaires au chart, les CRD et les types `ValidatingPolicy` et `ImageValidatingPolicy` du groupe `policies.kyverno.io`. Conserver les autres permissions nécessaires à la plateforme ; ne pas élargir les droits à tous les groupes sans revue.

## 4. Confiance TLS Harbor sur les nœuds

Kyverno et containerd sont des clients distincts. Un certificat accepté sur le master ou par curl ne prouve pas qu'un conteneur Kyverno ou un autre nœud l'accepte. Tous les nœuds susceptibles de tirer des images doivent disposer de la CA correcte, y compris les masters s'ils sont schedulables.

### 4.1 Automatisation Ansible

Le contrôleur Ansible du projet est `lxc-ansible-01`, répertoire `/lantern/ansible`. L'automatisation préparée comprend `harbor-ca/install-harbor-ca.yml`, `harbor-ca/stage-k3s-config.yml`, `harbor-ca/group_vars/k3s.yml` et un inventaire complémentaire.

1. Déposer le certificat public CA PEM approuvé dans `harbor-ca/files/harbor-ca.crt`. Ne jamais copier une clé privée ni un certificat récupéré sans validation de son origine.
2. Confirmer l'empreinte auprès de l'administrateur Harbor :

```bash
openssl x509 -in harbor-ca/files/harbor-ca.crt \
  -noout -subject -issuer -dates -fingerprint -sha256
```

La CA utilisée lors de cette intervention était **Lantern Harbor Private CA 2026**, empreinte SHA-256 :

`FB:AA:2F:7C:6A:3A:01:D6:EB:A1:B8:34:B4:0C:6C:94:16:2D:C3:2A:26:A7:65:C3:B2:CF:48:47:49:AD:CE:94`

Cette valeur est une référence historique, à vérifier de nouveau lors d'une rotation. Renseigner `harbor_ca_sha256` dans les variables du groupe k3s.

3. Vérifier les hôtes ciblés. Ne pas réactiver automatiquement un nœud retiré ; ajouter le master 01 reconstruit uniquement après vérification de son identité et de sa connexion.
4. Simuler, puis déployer sur un premier nœud :

```bash
cd /lantern/ansible
ansible-inventory -i hosts.ini -i harbor-ca/inventory.ini --graph
ansible -i hosts.ini -i harbor-ca/inventory.ini k3s -m ping
ansible-playbook -i hosts.ini -i harbor-ca/inventory.ini \
  harbor-ca/install-harbor-ca.yml --syntax-check
ansible-playbook -i hosts.ini -i harbor-ca/inventory.ini \
  harbor-ca/install-harbor-ca.yml --limit kube-master-02 --check
ansible-playbook -i hosts.ini -i harbor-ca/inventory.ini \
  harbor-ca/install-harbor-ca.yml --limit kube-master-02
```

5. Après validation, exécuter le playbook sur les autres membres vérifiés du groupe k3s. Rejouer pour constater l'idempotence. Le playbook préparé vérifie l'empreinte et la validité, place la CA dans un emplacement K3s persistant et dans le magasin Debian, puis contrôle TLS. Il ne redémarre pas K3s automatiquement.

Contrôle attendu : `HTTP 401` pour une requête anonyme à l'API du registre (TLS accepté, authentification requise).

```bash
curl -sS -o /dev/null -w 'HTTP Status: %{http_code}\n' \
  https://10.4.111.200:18443/v2/
```

### 4.2 Configuration persistante containerd si nécessaire

K3s peut générer sa configuration containerd depuis `/etc/rancher/k3s/registries.yaml`. Exemple de section à fusionner avec la configuration existante, **pas à écraser** :

```yaml
configs:
  "10.4.111.200:18443":
    tls:
      ca_file: /etc/rancher/k3s/lantern-harbor-ca.crt
```

Vérifier les anciens `hosts.toml`, notamment ceux pour `registry.lantern.diiage`, avant migration. Le FQDN interne et l'IP externe ne sont pas interchangeables pour TLS. Le playbook de staging est facultatif. Si une modification impose un redémarrage, procéder nœud par nœud en fenêtre de maintenance, avec contrôle du quorum et de la disponibilité ; ne jamais redémarrer les trois masters simultanément. Ne pas utiliser `insecure_skip_verify`.

Le test final de pull authentifié a réussi sur cinq nœuds. Le master 01, réintégré après reconstruction, doit faire l'objet du même test ; aucune preuve de pull ne lui est attribuée.

## 5. Configuration du chart Kyverno

Les valeurs ci-dessous reprennent les réglages identifiés ; le bundle PEM doit être complet et inséré à l'emplacement indiqué. Cet extrait n'est pas un remplacement intégral du fichier de production.

```yaml
features:
  policyExceptions:
    enabled: true
    namespace: kyverno-exceptions

global:
  nodeSelector:
    kubernetes.io/os: linux
    node-role.kubernetes.io/worker: worker
  # caCertificates.data : bloc PEM complet du bundle approuvé

admissionController:
  replicas: 3
  updateStrategy:
    type: RollingUpdate
    rollingUpdate:
      maxSurge: 0
      maxUnavailable: 1
  podAntiAffinity:
    preferredDuringSchedulingIgnoredDuringExecution: []
    requiredDuringSchedulingIgnoredDuringExecution:
      - labelSelector:
          matchExpressions:
            - key: app.kubernetes.io/component
              operator: In
              values:
                - admission-controller
        topologyKey: kubernetes.io/hostname
  podDisruptionBudget:
    enabled: true
    minAvailable: 2

backgroundController:
  replicas: 1
cleanupController:
  replicas: 1
reportsController:
  replicas: 1
crds:
  install: true
```

La séparation par hostname évite que les trois pods d'admission soient placés sur un seul worker. Avec trois workers éligibles, `maxSurge: 0` et `maxUnavailable: 1` facilitent un rollout sans demander un quatrième emplacement. Le PDB autorise une éviction volontaire lorsque les trois replicas sont disponibles ; il ne protège pas contre toutes les pannes.

### 5.1 Bundle de confiance dans Kyverno

Sur le contrôleur Ansible, construire un bundle avec les CA publiques du système et la CA privée Harbor validée :

```bash
cd /lantern/ansible/harbor-ca
{
  cat /etc/ssl/certs/ca-certificates.crt
  printf '\n'
  cat files/harbor-ca.crt
} > /home/ansible/kyverno-ca-bundle.crt
openssl crl2pkcs7 -nocrl \
  -certfile /home/ansible/kyverno-ca-bundle.crt -out /dev/null
openssl s_client -connect 10.4.111.200:18443 \
  -verify_ip 10.4.111.200 \
  -CAfile /home/ansible/kyverno-ca-bundle.crt \
  -verify_return_error -brief </dev/null
```

Insérer l'intégralité du bundle dans `global.caCertificates.data: |`, avec indentation YAML correcte. Ne pas tronquer de certificat. Conserver les autres valeurs. Un ancien bundle comportait trois en-têtes PEM mais seulement deux fins ; il a été remplacé par un bundle de 150 certificats complets.

Le contrôle OpenSSL standard a réussi mais le contrôle strict a révélé l'absence d'Authority Key Identifier sur le certificat serveur ; Python 3.13 a refusé la chaîne en mode strict. Cette anomalie PKI est à corriger auprès du gestionnaire Harbor (réémission conforme, validation de la chaîne). Ce problème ne justifie pas de désactiver la validation TLS.

### 5.2 Exceptions et secrets

Créer et gérer `kyverno-exceptions` par GitOps avec l'AppProject autorisé. Le namespace a été vu Active. Restreindre par RBAC la création des `PolicyException` dans ce namespace. Vérifier le schéma de l'API installée :

```bash
kubectl explain policyexception.spec --api-version=policies.kyverno.io/v1 --recursive
kubectl auth can-i create policyexceptions.policies.kyverno.io \
  -n kyverno-exceptions --as=system:serviceaccount:dungeon:default
```

Le résultat observé de la seconde commande était `no`. Cela atteste ce compte uniquement. Une exception doit être revue, minimale, temporaire, liée à une politique précise et retirée dans Git. L'activation de la fonctionnalité ne démontre pas à elle seule une exception fonctionnelle.

Pour les vérifications d'images, le secret `kyverno-harbor-pull` dans `kyverno` est distinct des secrets `harbor-pull` dans les namespaces applicatifs. Le secret Kyverno a été recréé par un collègue après refus d'un ancien token Harbor. Ne pas copier de credentials dans Git ou dans les logs ; utiliser le mécanisme de gestion des secrets approuvé. Le namespace `admission-test` ne possédait pas initialement son pull secret.

## 6. Déploiement et passage en production

1. Créer une PR avec les modifications Helm / Kustomize. Valider le rendu local ou en CI avant fusion :

```bash
helm repo add kyverno https://kyverno.github.io/kyverno/
helm repo update
helm template kyverno kyverno/kyverno --version 3.10.0 \
  --namespace kyverno --include-crds \
  -f platform/kyverno/values.yaml > /tmp/kyverno-rendered.yaml
kubectl kustomize platform/kyverno/policies > /tmp/kyverno-policies.yaml
kyverno test platform/kyverno/tests --detailed-results
```

2. Après merge, synchroniser l'application `kyverno` dans Argo CD ; attendre la disponibilité des contrôleurs et des CRD.
3. Vérifier les manifests de politiques et synchroniser manuellement `kyverno-policies`, sans activer Dry Run. Pour la suppression d'une exception, utiliser Prune après vérification précise des ressources à supprimer.
4. Si seuls les ConfigMaps de CA changent, vérifier que les pods utilisent la nouvelle version du bundle : le montage `subPath` ne se rafraîchit pas automatiquement. Redémarrer progressivement les contrôleurs concernés après revue. Sur Lantern, seuls background et reports ont nécessité une recréation explicite lors du dernier contrôle ; les pods d'admission avaient été renouvelés.
5. Commencer les nouvelles règles en Audit + Warn, analyser les rapports, corriger ou accepter explicitement les écarts, puis activer Deny sur les règles validées.

### 6.1 Périmètre et état final des politiques US-07

Les `ValidatingPolicy` de type CEL ciblent les Pods en CREATE/UPDATE dans les namespaces combat, dungeon, frontend-game, frontend-public, leaderboard, player, rewards et admission-test. Autogen est déclaré pour Deployment, StatefulSet, DaemonSet, Job et CronJob. Les namespaces d'infrastructure restent hors périmètre de ces dix règles.

| Politique | Exigence | Actions | failurePolicy |
|---|---|---|---|
| lantern-disallow-privileged | Pas de conteneur privilégié | Deny, Audit | Fail |
| lantern-require-non-root | Exécution non-root, pas d'UID 0 explicite | Deny, Audit | Fail |
| lantern-disallow-privilege-escalation | allowPrivilegeEscalation=false | Deny, Audit | Fail |
| lantern-disallow-hostpath | Pas de volume hostPath | Deny, Audit | Fail |
| lantern-disallow-host-namespaces | Pas de partage hostNetwork, hostPID, hostIPC | Deny, Audit | Fail |
| lantern-disallow-latest-tag | Pas de tag latest | Deny, Audit | Fail |
| lantern-require-seccomp | RuntimeDefault ou Localhost | Deny, Audit | Fail |
| lantern-require-resource-limits | Requests CPU/mémoire et limite mémoire | Deny, Audit | Fail |
| lantern-require-readonly-rootfs | readOnlyRootFilesystem=true | Audit, Warn | Ignore |
| lantern-require-application-label | Label app ou app.kubernetes.io/name non vide | Audit, Warn | Ignore |

Les limites CPU restent facultatives, conformément à la décision d'équipe exprimée lors du déploiement ; ne pas ajouter de plafond CPU par défaut. Les limites CPU déjà définies par les applications restent intactes. Les requests CPU permettent au scheduler de réserver la capacité demandée ; elles ne fixent pas un plafond d'utilisation.

Pour les politiques CEL : Audit enregistre la non-conformité sans refuser ; Warn émet un avertissement ; Deny refuse les violations. failurePolicy traite les erreurs d'évaluation/appel et ne se confond pas avec l'action métier. La configuration Fail est recherchée pour les politiques bloquantes, avec une revue des webhooks effectifs nécessaire.

Les politiques US-15 `restrict-lantern-image-registries` et `verify-lantern-images` sont aussi en Deny + Audit / Fail ; `verify-lantern-provenance` reste en Audit / Ignore. Ne pas modifier ces règles dans une PR de maintenance US-07.

## 7. Contrôles après synchronisation

```bash
kubectl get application kyverno kyverno-policies -n argocd
kubectl get deployments -n kyverno
kubectl get pods -n kyverno -o wide
kubectl get pdb -n kyverno
kubectl get validatingpolicies
kubectl get imagevalidatingpolicies
kubectl get policyreports -A
kubectl get clusterpolicyreports
```

Attendus observés : deux applications Synced / Healthy, admission 3/3 sur les workers 01/02/04, les autres contrôleurs 1/1, PDB minAvailable=2 et allowedDisruptions=1, onze ValidatingPolicy Ready (dix workload + restriction de registre).

Contrôle du bundle :

```bash
for c in admission background reports; do
  kubectl get configmap "kyverno-${c}-controller-ca-certificates" \
    -n kyverno -o jsonpath='{.data.ca-certificates}' > "/tmp/kyverno-${c}-ca.crt"
  grep -c 'BEGIN CERTIFICATE' "/tmp/kyverno-${c}-ca.crt"
  grep -c 'END CERTIFICATE' "/tmp/kyverno-${c}-ca.crt"
  openssl crl2pkcs7 -nocrl -certfile "/tmp/kyverno-${c}-ca.crt" -out /dev/null
done
```

Voir le rapport de tests associé pour les preuves et les commandes de reproduction.

## 8. Exploitation et dépannage

| Symptôme | Diagnostic et action |
|---|---|
| Argo CD ComparisonError, missing Resource metadata | Vérifier le document YAML complet, les apiVersion/kind/metadata et la liste resources de Kustomize. Construire localement, corriger dans Git, synchroniser. |
| Helm cannot unmarshal string into map | Vérifier indentation et structure de values.yaml, surtout le bloc PEM. |
| x509 unknown authority | Vérifier CA, SAN et endpoint sur le nœud concerné et dans les contrôleurs. |
| HTTP 401 sur /v2/ sans credentials | TLS et endpoint fonctionnent ; vérifier les droits avec un vrai pull. |
| ImagePullBackOff / FailedToRetrieveImagePullSecret | Contrôler events, secret dans le bon namespace, token Harbor et politique de projet. |
| PolicyReport absent après dry-run | Un dry-run ne crée pas de ressource persistante ; attendre l'agrégation pour une ressource réelle. |
| Provenance .att refusée par Harbor | Diagnostiquer la politique Harbor, l'état du scan et l'attestation ; maintenir la provenance en Audit jusqu'à résolution. |

En cas de régression d'une politique workload, revenir par PR ciblée à Audit + Warn et, après revue du risque, failurePolicy Ignore ; synchroniser puis refaire les tests. Ne pas supprimer Kyverno, ses CRD ni modifier directement ses webhooks gérés. En cas d'incident majeur, appliquer la procédure de changement et de retour arrière approuvée par l'équipe.

## 9. Références et suivi

- [Installation Kyverno](https://kyverno.io/docs/installation/installation/)
- [Haute disponibilité Kyverno](https://kyverno.io/docs/guides/high-availability/)
- [Exceptions Kyverno](https://kyverno.io/docs/guides/exceptions/)
- [Configuration des registres privés K3s](https://docs.k3s.io/installation/private-registry)
- [Dépôt GitOps Lantern](https://github.com/ProjectLanternDI3P1P2/platform-gitops)
- Documentation complémentaire du dépôt : `_docs/technical/us07-kyverno-validation.md` et `_docs/technical/image-admission-runbook.md`.

**Suivi :** confirmer la conformité de la PKI en mode strict, le pull du master 01 reconstruit, la couverture effective fail-closed et l'accord de l'équipe pour les deux politiques en Audit. La protection de main par checks requis est recommandée, mais relève de l'administration GitHub ; ne pas la déclarer active sans contrôle.
