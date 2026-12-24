"""Read-only preflight for a coordinated statistics rollout. Never pulls or deploys images."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

import yaml


ROOT = Path(__file__).resolve().parents[2]
REGISTRY = "10.4.111.200:18443/lantern"
ORGANIZATION = "https://github.com/ProjectLanternDI3P1P2"
BASELINE = ROOT / "platform" / "rabbitmq" / "statistics-baseline.json"
# Search the release commit, never the developer's current checkout. These are
# compatibility indicators, not a replacement for the end-to-end smoke test.
REQUIREMENTS = {
    "leaderboard": {
        "Leaderboard.Infrastructure/Warehouse/GameEventPlayerActionDecoder.cs":
            ("TypedEvidence", "TypedContext", "EvidenceBatch", "ContextRecord"),
        "Leaderboard.Contracts/Protos/collection_events_v1.proto":
            ("typed_evidence = 40", "typed_context = 41"),
    },
    "player": {
        "Player.Application/Statistics/ContextMessages.cs": ("TypedContext",),
        "Player.Presentation/Grpc/Services/RewardPlayerGrpcService.cs": ("PlayerId = hero.PlayerId",),
    },
    "rewards": {
        "Reward.Infrastructure/Evidence/InventoryEvidenceWorker.cs":
            ("dungeon.dungeon-run-started.v1", "TypedContext", "TypedEvidence"),
        "Reward.Infrastructure/Messaging/CombatResolutionDecoder.cs": ("DefeatedMonsters",),
        "Reward.Presentation/Grpc/Services/InventoryGrpcService.cs": ("OpenRunInventory", "CloseRunInventory"),
    },
    "combat": {
        "Combat.Infrastructure/Messaging/CombatEvidence.cs": ("TypedEvidence",),
        "Combat.Infrastructure/Messaging/Bestiary.cs": ("TypedContext",),
    },
    "dungeon": {
        "Dungeon.Infrastructure/Grpc/Clients/RunInventoryNotifier.cs": ("OpenRunInventoryAsync", "CloseRunInventoryAsync"),
        "Dungeon.Application/Features/EncounterUseCase/ResolveEncounter/CombatResolvedMessage.cs":
            ("DefeatedMonsters", "IsSimulated"),
    },
}


def read_command(*command):
    return subprocess.check_output(command, text=True, stderr=subprocess.PIPE, timeout=30).strip()


def repository(app):
    return ("reward" if app == "rewards" else app) + "-backend"


def resolve_image(app, resources):
    name = f"{REGISTRY}/{repository(app)}"
    images = []
    for kind in ("Deployment", "Job"):
        targets = [r for r in resources if r and r["kind"] == kind]
        if len(targets) != 1 or targets[0]["metadata"]["namespace"] != app:
            raise ValueError(f"{kind} absent, ambigu ou hors du namespace attendu")
        pod = targets[0]["spec"]["template"]["spec"]
        images.append(pod["containers"][0]["image"])
    if images[0] != images[1]:
        raise ValueError("les images de la migration et de l’API divergent")
    match = re.fullmatch(re.escape(name) + r":(v\d+\.\d+\.\d+)@(sha256:[0-9a-f]{64})", images[0])
    if not match:
        raise ValueError("image, version ou empreinte SHA-256 manquante ou inattendue")
    tag, digest = match.groups()
    return tag, f"{name}@{digest}"


def inspect_source(app, tag, sources):
    repo = sources / repository(app)
    revision = read_command("git", "-C", repo, "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
    for path, markers in REQUIREMENTS[app].items():
        try:
            source = read_command("git", "-C", repo, "show", f"{revision}:{path}")
        except subprocess.CalledProcessError:
            raise ValueError(f"{tag} ne contient pas {path}") from None
        missing = [marker for marker in markers if marker not in source]
        if missing:
            raise ValueError(f"{tag} incompatible dans {path} ({', '.join(missing)})")
    return revision


def inspect_image(app, pinned, revision):
    # Limit output to the digest and public OCI build labels. Never read env or secrets.
    template = ('{{json .RepoDigests}}\n{{index .Config.Labels "org.opencontainers.image.source"}}\n'
                '{{index .Config.Labels "org.opencontainers.image.revision"}}')
    digests, source, actual = read_command("docker", "image", "inspect", "--format", template, pinned).splitlines()
    if pinned not in (json.loads(digests) or []):
        raise ValueError("l’empreinte locale diffère du rendu GitOps")
    if source != f"{ORGANIZATION}/{repository(app)}" or actual != revision:
        raise ValueError("la provenance OCI ne correspond pas au dépôt et au commit de la version")


def check_baseline(baseline, images):
    """Prevent rollback below the first verified releases while D01 is live."""
    if set(baseline) != set(REQUIREMENTS) or set(images) != set(REQUIREMENTS):
        raise ValueError("les cinq versions de référence sont requises")
    for app, (tag, pinned) in images.items():
        entry = baseline[app]
        if not re.fullmatch(r"[a-f0-9]{40}", entry["revision"]):
            raise ValueError(f"{app} commit Git absent ou invalide")
        if not re.fullmatch(r"v\d+\.\d+\.\d+", entry["tag"]):
            raise ValueError(f"{app} version de référence invalide")
        repository_ref = re.escape(f"{REGISTRY}/{repository(app)}")
        if not re.fullmatch(repository_ref + r"@sha256:[0-9a-f]{64}", entry["image"]):
            raise ValueError(f"{app} référence d’image invalide")
        current = tuple(map(int, tag[1:].split(".")))
        minimum = tuple(map(int, entry["tag"][1:].split(".")))
        if current < minimum or (current == minimum and pinned != entry["image"]):
            raise ValueError(f"{app} version antérieure ou empreinte de référence modifiée")


def check(apps, sources, baseline=False):
    status = 0
    verified = {}
    output = sys.stderr if baseline else sys.stdout
    for app in apps:
        try:
            rendered = read_command("kubectl", "kustomize", ROOT / "apps" / app / "overlays/k3s")
            tag, pinned = resolve_image(app, list(yaml.safe_load_all(rendered)))
            revision = inspect_source(app, tag, sources)
            inspect_image(app, pinned, revision)
        except (OSError, subprocess.SubprocessError, yaml.YAMLError) as exc:
            print(f"UNKNOWN {app} ({type(exc).__name__}) vérifier outils, dépôts, tags et images locales", file=output)
            status = 2
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            print(f"BLOCKED {app} {exc}", file=output)
            status = max(status, 1)
        else:
            print(f"OK {app} {tag} {revision} {pinned}", file=output)
            verified[app] = {"tag": tag, "image": pinned, "revision": revision}
    if baseline and status == 0:
        print(json.dumps(verified, indent=2))
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=ROOT.parent, help="Parent directory of the tagged backend clones")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--app", action="append", choices=REQUIREMENTS, help="Restrict a diagnostic to one or more services")
    selection.add_argument("--baseline", action="store_true", help="Output all five verified versions as JSON on stdout")
    options = parser.parse_args()
    sys.exit(check(options.app or REQUIREMENTS, options.sources, options.baseline))
