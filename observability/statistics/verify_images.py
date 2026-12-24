"""Read-only preflight for a coordinated statistics rollout. Never pulls or deploys images."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

import yaml


ROOT = Path(__file__).resolve().parents[2]
ORGANIZATION = "https://github.com/ProjectLanternDI3P1P2"
BASELINE = ROOT / "platform" / "rabbitmq" / "statistics-baseline.json"
HARBOR = ROOT / "platform" / "harbor" / "values.yaml"
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
REVISION = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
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


def repository(app):
    if app not in REQUIREMENTS:
        raise ValueError("service inconnu")
    return ("reward" if app == "rewards" else app) + "-backend"


def image_name(app):
    external_url = yaml.safe_load(HARBOR.read_text(encoding="utf-8"))["externalURL"]
    match = re.fullmatch(r"https://([a-z0-9][a-z0-9.-]*(?::[0-9]{1,5})?)/?", external_url)
    if not match:
        raise ValueError("adresse externe Harbor invalide")
    return f"{match.group(1)}/lantern/{repository(app)}"


def validate_pinned(app, pinned):
    name, _, digest = pinned.partition("@")
    if name != image_name(app) or not DIGEST.fullmatch(digest):
        raise ValueError(f"{app} référence d’image invalide")


def resolve_image(app, resources):
    images = []
    for kind in ("Deployment", "Job"):
        targets = [r for r in resources if r and r["kind"] == kind]
        if len(targets) != 1 or targets[0]["metadata"]["namespace"] != app:
            raise ValueError(f"{kind} absent, ambigu ou hors du namespace attendu")
        pod = targets[0]["spec"]["template"]["spec"]
        images.append(pod["containers"][0]["image"])
    if images[0] != images[1]:
        raise ValueError("les images de la migration et de l’API divergent")
    reference, _, digest = images[0].partition("@")
    name, _, tag = reference.rpartition(":")
    if name != image_name(app) or not TAG.fullmatch(tag) or not DIGEST.fullmatch(digest):
        raise ValueError("image, version ou empreinte SHA-256 manquante ou inattendue")
    return tag, f"{name}@{digest}"


def inspect_source(app, tag, sources):
    repo = (sources / repository(app)).resolve()
    if not TAG.fullmatch(tag):
        raise ValueError("version Git invalide")
    revision = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", f"refs/tags/{tag}^{{commit}}"],
        cwd=repo, text=True, stderr=subprocess.PIPE, timeout=30,
    ).strip()
    if not REVISION.fullmatch(revision):
        raise ValueError("commit Git invalide")
    for path, markers in REQUIREMENTS[app].items():
        try:
            source = subprocess.check_output(
                ["git", "cat-file", "blob", "--", f"{revision}:{path}"],
                cwd=repo, text=True, stderr=subprocess.PIPE, timeout=30,
            )
        except subprocess.CalledProcessError:
            raise ValueError(f"{tag} ne contient pas {path}") from None
        missing = [marker for marker in markers if marker not in source]
        if missing:
            raise ValueError(f"{tag} incompatible dans {path} ({', '.join(missing)})")
    return revision


def inspect_image(app, pinned, revision):
    validate_pinned(app, pinned)
    # Limit output to the digest and public OCI build labels. Never read env or secrets.
    template = ('{{json .RepoDigests}}\n{{index .Config.Labels "org.opencontainers.image.source"}}\n'
                '{{index .Config.Labels "org.opencontainers.image.revision"}}')
    digests, source, actual = subprocess.check_output(
        ["docker", "image", "inspect", "--format", template, "--", pinned],
        text=True, stderr=subprocess.PIPE, timeout=30,
    ).splitlines()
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
        if not REVISION.fullmatch(entry["revision"]):
            raise ValueError(f"{app} commit Git absent ou invalide")
        if not TAG.fullmatch(entry["tag"]):
            raise ValueError(f"{app} version de référence invalide")
        validate_pinned(app, entry["image"])
        current = tuple(map(int, tag[1:].split(".")))
        minimum = tuple(map(int, entry["tag"][1:].split(".")))
        if current < minimum or (current == minimum and pinned != entry["image"]):
            raise ValueError(f"{app} version antérieure ou empreinte de référence modifiée")


def render_overlay(app):
    if app not in REQUIREMENTS:
        raise ValueError("service inconnu")
    rendered = subprocess.check_output(
        ["kubectl", "kustomize", "."], cwd=ROOT / "apps" / app / "overlays/k3s",
        text=True, stderr=subprocess.PIPE, timeout=30,
    )
    return list(yaml.safe_load_all(rendered))


def check(apps, sources, baseline=False):
    status = 0
    verified = {}
    output = sys.stderr if baseline else sys.stdout
    for app in apps:
        try:
            tag, pinned = resolve_image(app, render_overlay(app))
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
