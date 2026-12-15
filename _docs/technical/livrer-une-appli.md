# Lantern — livrer une appli : ce qui a changé et comment déployer

Fiche d'une page pour l'équipe. Le détail est dans [application-delivery.md](application-delivery.md).

## Ce qui a changé

Depuis fin novembre 2026, une version ne part en production que par une **release**, et tout le reste est automatique.

- **Un seul déclencheur : l'étiquette `vX.Y.Z`.** Elle est créée par release-please quand on fusionne sa PR de release. Un push sur `dev` ou `main` ne construit plus d'image de prod.
- **Image signée avant toute utilisation.** Harbor refuse maintenant toute image non signée ou avec une faille CRITICAL (erreur 412). Le workflow partagé `publish-and-promote.yaml` (platform-gitops) construit, analyse, signe avec cosign, puis seulement relit l'image.
- **Promotion par un compte de service.** `Diiage-Service-Account` (secret `GITOPS_DISPATCH_TOKEN2`) remplace le jeton personnel utilisé avant. Il ouvre la PR `deploy(<appli>): vX.Y.Z` dans platform-gitops et la fusionne seul quand « Validate GitOps » est vert.
- **Déploiement par digest.** Argo CD déploie l'image par son étiquette **et** son empreinte (digest) : c'est exactement l'image signée qui tourne.
- **Une seule relecture humaine : la PR de release.** Les 7 applis (5 backends, 2 fronts) utilisent la même CD, sur `dev` comme sur `main`.

## Comment livrer une nouvelle version

Trois fusions par des humains, puis la machine fait le reste.

1. **Coder sur `dev` avec des messages normalisés.** `feat: …` pour une nouveauté, `fix: …` pour une correction : c'est ce qui décide du numéro de version.
2. **PR `dev` → `main`**, avec les 2 approbations demandées.
3. **Fusionner la PR de release** que release-please ouvre seul sur `main` (`chore(main): release X.Y.Z`). Sa fusion crée l'étiquette `vX.Y.Z`.
4. **Automatique :** la CD construit, analyse, signe et pousse l'image dans Harbor. Le compte de service ouvre et fusionne la PR `deploy(<appli>): vX.Y.Z` dans platform-gitops, puis Argo CD déploie.

**Vérifier que c'est en ligne :** run « CD - Publish and promote image vX.Y.Z » vert, PR `deploy(…)` fusionnée, image « Signed » dans Harbor, appli `Synced` et `Healthy` dans Argo CD.

## Les 3 pièges à éviter

Les trois ont déjà bloqué des releases en novembre.

| Piège | Ce qui se passe | À faire |
| --- | --- | --- |
| Un commit `chore:`, `ci:` ou `docs:` seul | release-please l'ignore : pas de PR de release, pas d'étiquette, rien ne part (dungeon « release 2.6.1 ») | Au moins un `feat:` ou `fix:`. Un correctif de CI qui doit sortir s'écrit `fix(cd): …` |
| Fusionner une PR de release avant qu'un correctif de CD soit sur `main` | La CD lit le fichier tel qu'il était dans le commit de l'étiquette : la release part avec l'ancienne CD et échoue (dungeon v2.6.0) | Quand un correctif de CD est en cours, attendre qu'il soit sur `main` avant toute release |
| Relancer une CD qui a échoué | Elle reprend le même vieux fichier et échoue de nouveau | Faire une nouvelle release (`fix:` → `X.Y.Z+1`) |

## En cas de problème

- **Erreur 412 ou pod en `ImagePullBackOff`** : l'image n'est pas signée ou a une faille CRITICAL, Harbor la refuse. Publier une nouvelle release ; ne jamais pousser une image à la main.
- **Revenir à la version d'avant** : PR dans platform-gitops qui remet l'ancienne étiquette **et** l'ancien digest dans `apps/<appli>/overlays/k3s/kustomization.yaml` (2 approbations). Changer l'étiquette seule ne suffit pas : le digest l'emporte.

Pour le détail (secrets, ordre d'installation, contrôle d'admission) :

- [Application delivery](application-delivery.md)
- [Image admission runbook](image-admission-runbook.md)
- [ADR 6 — Image admission](../adr/6.%20ImageAdmission.md)
