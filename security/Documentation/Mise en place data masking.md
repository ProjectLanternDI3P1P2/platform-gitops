# Documentation technique – Data Masking des logs d’infrastructure

| Champ | Valeur |
| --- | --- |
| Projet | P1 P2 D3 – Infrastructure Security |
| User Story | US 01 |
| Tâche | T293 – Secure Infrastructure Logs (Data Masking) |
| Auteure | Leslie Lemaire |
| Statut | Guide d’implémentation |

## 1. Objectif et périmètre

Mettre en place des règles de masquage dans le pipeline de logs Grafana Alloy existant afin d’empêcher la transmission des valeurs sensibles reconnues vers Loki, tout en conservant des logs exploitables dans Grafana pour la supervision et le diagnostic. Ce document porte uniquement sur la modification liée au data masking, et non sur l’installation d’Alloy, Loki ou Grafana.

Le projet utilise plusieurs instances Loki (SOC, K3s et Security) ainsi qu’une instance Grafana pour la visualisation. La modification décrite ci-dessous protège le flux `pod_logs` relié à `loki_endpoint`. Vérifier sa destination réelle et les autres routes de logs dans le dépôt avant de leur appliquer des règles équivalentes.

## 2. Prérequis

- Accès au dépôt Git de l’infrastructure et autorisation de créer une branche et une pull request.
- Helm et kubectl, configurés avec le contexte Kubernetes approprié.
- Accès à l’application Argo CD `alloy` existante et à Grafana Explore.
- Un namespace Kubernetes de test autorisé et une image de conteneur adaptée.

## 3. Gestion des modifications avec Git

Partir d’une branche `main` à jour et sans modification locale. Ne pas écraser le travail en cours.

```bash
git status
git switch main
git pull --ff-only origin main
git switch -c feat/alloy-log-masking
```

Fichiers concernés :

- `observability/alloy/values.yaml` : ajout des étapes de masquage dans la configuration Alloy existante.
- `observability/alloy/README.md` : documentation du périmètre des règles et de leurs limites.

## 4. Modification de la configuration Alloy

### 4.1 Rediriger les logs collectés vers le composant de masquage

Dans la configuration Alloy existante du fichier `values.yaml` (généralement le bloc YAML situé sous `alloy.configMap.content`), identifier le composant `loki.source.file "pod_logs"`.

Remplacer la destination directe :

```alloy
forward_to = [loki.write.loki_endpoint.receiver]
```

par :

```alloy
forward_to = [loki.process.mask_secrets.receiver]
```

Conserver tous les autres paramètres. Si la source possède plusieurs destinations ou une chaîne de traitement existante, analyser les routes et intégrer le masquage avant le stockage sans interrompre les traitements existants. Ne pas créer de route parallèle vers Loki contournant le masquage.

### 4.2 Ajouter le composant de masquage

Insérer le bloc proposé ci-dessous avant le composant existant `loki.write "loki_endpoint"`. Respecter l’indentation du bloc de configuration YAML.

```alloy
loki.process "mask_secrets" {
  // JWT-shaped values
  stage.replace {
    expression = `(eyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*)`
    replace    = "***JWT***"
  }

  // Authorization: Bearer / Basic
  stage.replace {
    expression = `(?i)authorization["']?\s*[:=]\s*["']?(?:bearer|basic)\s+([A-Za-z0-9._~+/=-]+)`
    replace    = "***"
  }

  // Sensitive fields with double-quoted values
  stage.replace {
    expression = `(?i)(?:password|passwd|pwd|secret|client_secret|api[_-]?key|access_token|refresh_token|id_token|token)["']?\s*[:=]\s*"([^"\\]*(?:\\.[^"\\]*)*)"`
    replace    = "***"
  }

  // Sensitive fields with single-quoted values
  stage.replace {
    expression = `(?i)(?:password|passwd|pwd|secret|client_secret|api[_-]?key|access_token|refresh_token|id_token|token)["']?\s*[:=]\s*'([^'\\]*(?:\\.[^'\\]*)*)'`
    replace    = "***"
  }

  // Unquoted sensitive fields (forms and query strings)
  stage.replace {
    expression = `(?i)(?:password|passwd|pwd|secret|client_secret|api[_-]?key|access_token|refresh_token|id_token|token)["']?\s*[:=]\s*([^\s"'&,;}*]+)`
    replace    = "***"
  }

  // Cookies: conservatively mask the matched header value
  stage.replace {
    expression = `(?i)(?:set-cookie|cookie)["']?\s*[:=]\s*["']?([^\r\n"']+)`
    replace    = "***"
  }

  forward_to = [loki.write.loki_endpoint.receiver]
}
```

Le composant d’écriture Loki, ses endpoints et sa configuration d’authentification restent inchangés.

Les expressions utilisent une syntaxe compatible RE2. Le groupe capturant identifie la valeur à remplacer ; les groupes non capturants identifient le nom du champ ou le mécanisme d’authentification. En l’absence du paramètre `source`, le remplacement s’applique directement au contenu du log. Les étapes sont exécutées successivement. La règle JWT peut donc masquer un jeton avant qu’une règle de champ ultérieure ne le traite.

La configuration proposée s’appuie sur la procédure de l’équipe, avec deux améliorations : prise en charge explicite du champ générique `token` et des caractères échappés par un antislash dans les valeurs directement entourées de guillemets. Ces améliorations doivent être validées sur des exemples représentatifs avec la version déployée d’Alloy. La règle de masquage des cookies est volontairement large et peut masquer le texte suivant un en-tête non entouré de guillemets.

### 4.3 Exemples de masquage attendus

Toutes les valeurs ci-dessous sont fictives. Il s’agit de résultats attendus, et non de résultats de tests effectués dans le cluster.

| Contenu initial du log | Résultat attendu |
| --- | --- |
| `password=Test123` | `password=***` |
| `{"password":"FakePassword"}` | `{"password":"***"}` |
| `api_key='FakeKey'` | `api_key='***'` |
| `token=FakeToken` | `token=***` |
| `access_token=FakeAccessToken` | `access_token=***` |
| `Authorization: Bearer FakeBearer123` | `Authorization: Bearer ***` |
| `Authorization: Basic RmFrZTpGYWtl` | `Authorization: Basic ***` |
| `jwt=eyJhbGciOiJub25lIn0.eyJzdWIiOiJmYWtlIn0.fakeSignature` | `jwt=***JWT***` |
| `Cookie: session=FakeSession; other=FakeValue` | `Cookie: ***` |
| `level=info message=ServiceReady` | Inchangé |

Une simulation locale préliminaire du remplacement des groupes capturants avec les expressions régulières Python a réussi sur les dix exemples ci-dessus et sur un cas supplémentaire comportant un guillemet échappé. Cette simulation ne constitue pas un test d’Alloy ni de son moteur RE2. Les validations Helm, Alloy et de bout en bout dans le cluster restent à réaliser.

## 5. Validation avant déploiement

Depuis la racine du dépôt, générer les manifests Helm avec la version du chart communiquée par l’équipe (vérifier qu’elle correspond à la version épinglée dans GitOps) :

```bash
helm template alloy grafana/alloy \
  --version 1.13.0 \
  -f observability/alloy/values.yaml \
  > /tmp/alloy-rendered.yaml
```

Si le dépôt Helm Grafana n’est pas configuré localement, l’ajouter avec `helm repo add grafana https://grafana.github.io/helm-charts`, puis utiliser `helm repo update`.

Vérifier dans le ConfigMap généré que le composant de masquage et les deux liens de transmission sont présents. Le rendu Helm ne valide pas à lui seul la syntaxe interne d’Alloy. Extraire l’entrée `config.alloy` du ConfigMap généré dans un fichier local, puis utiliser un binaire Alloy correspondant à la version déployée :

```bash
alloy validate /tmp/config.alloy
```

Utiliser, si nécessaire, les mêmes options de stabilité et d’activation de fonctionnalités que l’instance Alloy déployée. Vérifier également le comportement des expressions avec des données fictives : une validation syntaxique ne garantit pas l’efficacité du masquage.

Vérifier les modifications :

```bash
git diff --check
git diff -- observability/alloy/values.yaml observability/alloy/README.md
```

Ne pas enregistrer dans Git une configuration générée contenant des identifiants, ni la joindre à une tâche.

## 6. Documentation et pull request

Ajouter une section à `observability/alloy/README.md` décrivant le composant de masquage, les valeurs ciblées et le fait que les fichiers de logs bruts ne sont pas modifiés. Le présent document peut servir de base à cette section.

```bash
git add observability/alloy/values.yaml observability/alloy/README.md
git commit -m "feat: mask sensitive infrastructure logs in Alloy"
git push -u origin feat/alloy-log-masking
```

Ouvrir une pull request vers `main` et demander les deux approbations requises. Vérifier le résultat du contrôle `Validate GitOps`. En cas d’échec, consulter les logs pour déterminer si l’erreur provient des fichiers modifiés ou d’un manifest Kyverno préexistant et sans rapport. Documenter tout échec externe à la modification et respecter le processus de revue de l’équipe, sans contourner les contrôles requis.

## 7. Déploiement via Argo CD

Après approbation et fusion de la pull request, ouvrir l’application `alloy` existante dans Argo CD. Selon la procédure de l’équipe, la synchronisation automatique est désactivée. Examiner les différences, synchroniser manuellement la révision approuvée et vérifier que l’application est `Synced` et `Healthy`. Ne pas effectuer de mise à jour Helm séparée en dehors du processus GitOps.

Vérifier le contexte du cluster et les workloads Alloy :

```bash
kubectl config current-context
kubectl -n monitoring get daemonsets
kubectl -n monitoring get pods -l app.kubernetes.io/name=alloy -o wide
```

Vérifier que les nombres de pods souhaités et prêts du DaemonSet Alloy correspondent et qu’un pod Alloy est présent sur chaque nœud éligible. Contrôler les logs Alloy afin de détecter d’éventuelles erreurs de configuration, puis vérifier que les logs ordinaires continuent d’arriver dans la source Loki attendue.

## 8. Tests fonctionnels dans Grafana

### 8.1 Générer des logs de test

Utiliser un namespace de test autorisé, déjà présent dans le cluster. Choisir une image de test approuvée si BusyBox n’est pas autorisée. Le pod suivant génère uniquement des valeurs fictives, puis attend leur collecte. Remplacer `<approved-test-namespace>` par le namespace réel.

```bash
NS="<approved-test-namespace>"
RUN_ID="masking-test-$(date -u +%Y%m%dT%H%M%SZ)"
POD="$RUN_ID"
kubectl -n "$NS" run "$POD" --image=busybox:1.36 --restart=Never -- \
  sh -c 'echo "$1 password=Test123";
  echo "$1 jwt=eyJhbGciOiJub25lIn0.eyJzdWIiOiJmYWtlIn0.fakeSignature";
  echo "$1 api_key=FakeKey";
  echo "$1 token=FakeToken";
  echo "$1 Authorization: Bearer FakeBearer123";
  echo "$1 Authorization: Basic RmFrZTpGYWtl";
  echo "$1 Cookie: session=FakeSession";
  echo "$1 level=info message=ServiceReady";
  sleep 120' sh "$RUN_ID"
```

Ne jamais utiliser de véritables identifiants ni de logs confidentiels pour ce test.

### 8.2 Vérifier le masquage et la collecte

Dans Grafana, ouvrir **Explore**, sélectionner la source Loki recevant les logs Kubernetes et définir une période débutant avant la création du pod de test. Remplacer les paramètres ci-dessous par le namespace et l’identifiant d’exécution réels. Si le label `namespace` diffère, utiliser les labels effectivement présents.

Vérifier d’abord la présence des nouveaux logs :

```logql
{namespace="<approved-test-namespace>"} |= "<RUN_ID>"
```

Puis vérifier que le mot de passe est masqué :

```logql
{namespace="<approved-test-namespace>"} |= "<RUN_ID>" |= "password=***"
```

Vérifier le marqueur JWT et les autres valeurs masquées dans les lignes retournées. Le message ordinaire `ServiceReady` doit rester lisible. Rechercher ensuite les valeurs fictives originales :

```logql
{namespace="<approved-test-namespace>"} |= "<RUN_ID>" |~ "Test123|fakeSignature|FakeKey|FakeToken|FakeBearer123|RmFrZTpGYWtl|FakeSession"
```

**Résultat attendu :** aucune ligne ne contient les valeurs fictives non masquées, et la requête positive retourne bien les messages de test. Une recherche négative ne suffit pas à démontrer l’efficacité du masquage si les logs n’ont pas été collectés.

Prendre des captures d’écran des résultats positifs et négatifs, avec les requêtes et la période sélectionnée. Noter l’identifiant du test ainsi que la révision Git déployée. Compléter les tests avec des exemples de champs entre guillemets et d’autres formats pertinents avant la clôture.

Supprimer ensuite le pod de test :

```bash
kubectl -n "$NS" delete pod "$POD" --ignore-not-found
```

## 9. Logs d’accès Ingress Traefik

Vérifier si la journalisation des accès Traefik est activée dans sa configuration déployée :

```bash
kubectl -n kube-system get deploy traefik -o yaml | grep -i accesslog
```

Cette commande constitue une première vérification uniquement. Une sortie vide ne prouve pas que les logs d’accès sont désactivés. Examiner si nécessaire les arguments du déploiement, les valeurs Helm ou les fichiers de configuration statique montés, ainsi que les flux de logs disponibles. Si les logs d’accès existent, vérifier qu’ils passent par le composant de masquage et effectuer des tests fictifs équivalents lorsque cela est autorisé. Sinon, indiquer que la collecte des logs d’accès n’est pas activée ou que son état n’a pas pu être vérifié.

## 10. Limites et retour arrière

- Les fichiers de logs bruts sur les nœuds (généralement sous `/var/log/pods`) restent inchangés : Alloy modifie uniquement la copie transmise à Loki.
- Les logs déjà stockés dans Loki ne sont pas concernés.
- Les règles ciblent des noms de champs et formats reconnus, sans garantir la détection de chaque secret, valeur encodée, label ou métadonnée.
- Le composant protège seulement les routes qui lui sont reliées. Vérifier indépendamment les autres routes Loki si nécessaire.
- Empêcher la journalisation de secrets par les applications reste la mesure de sécurité principale.

Si la modification perturbe la collecte, signaler le problème et coordonner avec l’équipe un `git revert` ou une pull request corrective, puis synchroniser la révision approuvée dans Argo CD. Un retour arrière peut réintroduire l’envoi de logs non masqués : évaluer ce risque et appliquer une stratégie temporaire de collecte sécurisée si nécessaire. Ne pas désactiver silencieusement le contrôle de sécurité.

## 11. Suivi de validation de la tâche T293

| Contrôle | Résultat attendu | Statut |
| --- | --- | --- |
| Rendu Helm et validation Alloy | Validation réussie | À réaliser |
| Pull request | Deux approbations et contrôles GitOps examinés | À réaliser |
| Synchronisation Argo CD | Révision approuvée saine et synchronisée | À réaliser |
| DaemonSet Alloy | Tous les pods attendus prêts | À réaliser |
| Collecte des logs | Logs ordinaires de test présents | À réaliser |
| Tests de masquage | Valeurs sensibles fictives remplacées | À réaliser |
| Recherche négative | Aucune valeur fictive non masquée dans le flux de test | À réaliser |
| Logs d’accès Traefik | État et périmètre documentés | À réaliser |
| Captures et lien de la PR | Ajoutés à T293 | À réaliser |

Après validation, ajouter un commentaire en anglais dans Azure DevOps contenant le lien de la pull request, la révision déployée, le périmètre des règles, les captures de tests, les résultats des vérifications Ingress et la limite liée aux logs bruts sur les nœuds. Passer T293 en `Closed` uniquement après réussite des vérifications requises et accord de l’équipe sur les éventuels écarts restants.

## Références

- Grafana Alloy – [Composant loki.process](https://grafana.com/docs/alloy/latest/reference/components/loki/loki.process/)
- Grafana Alloy – [Configuration sur Kubernetes](https://grafana.com/docs/alloy/latest/configure/kubernetes/)
- Grafana Alloy – [Commande validate](https://grafana.com/docs/alloy/latest/reference/cli/validate/)
