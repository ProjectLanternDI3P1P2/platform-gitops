"""Verify the rendered K3s queue contracts without a cluster or credentials."""

import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest

import yaml

from queue_health import CONSUMERS, QUEUES
import verify_images as gate


ROOT = Path(__file__).resolve().parents[2]
RAW_SOURCES = {"player.events", "dungeon.events", "combat.events", "rewards.events", "progression.events"}
ROUTES = [
    *((source, "#", "leaderboard.raw-events") for source in RAW_SOURCES),
    ("dungeon.events", "dungeon.dungeon-run-started.v1", "reward.dungeon-run-ended"),
    ("dungeon.events", "dungeon.dungeon-run-ended.v1", "reward.dungeon-run-ended"),
    ("dungeon.progression", "dungeon.combat-resolved.v1", "reward.combat-resolved"),
    ("dungeon.progression", "dungeon.combat-resolved.v1", "combat.dungeon-acceptance"),
    ("dungeon.progression", "dungeon.combat-resolved.v1", "leaderboard.dungeon-acceptance"),
    ("rewards.progression", "rewards.combat-confirmed.v1", "combat.reward-confirmation"),
    ("rewards.progression", "rewards.combat-xp.v1", "leaderboard.combat-xp"),
    ("progression.events", "progression.level-up.v1", "player.level-up"),
]


def render(path):
    output = subprocess.check_output(["kubectl", "kustomize", str(ROOT / path)], text=True)
    return [resource for resource in yaml.safe_load_all(output) if resource]


class TopologyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        resources = render("platform/rabbitmq")
        job, = (r for r in resources if r["kind"] == "Job")
        maps = {r["metadata"]["name"]: r["data"] for r in resources if r["kind"] == "ConfigMap"}
        volumes = job["spec"]["template"]["spec"]["volumes"]
        mounted = {v["name"]: maps[v["configMap"]["name"]] for v in volumes if "configMap" in v}
        cls.mounted = json.loads(mounted["definitions"]["leaderboard-definitions.json"])
        cls.definitions = json.loads((ROOT / "platform/rabbitmq/leaderboard-definitions.json").read_text())
        cls.provision = mounted["scripts"]["provision.sh"]
        cls.plugins = maps["rabbitmq-config"]["enabled_plugins"]

    def test_provisioned_routes_keep_private_progression_out_of_raw_events(self):
        self.assertIn("api POST /definitions @/definitions/leaderboard-definitions.json", self.provision)
        self.assertIn("rabbitmq_prometheus", self.plugins)
        exchanges = {item["name"]: item for item in self.definitions["exchanges"]}
        for source in {name for name, _, _ in ROUTES}:
            exchange = exchanges[source]
            self.assertEqual("/", exchange["vhost"])
            self.assertEqual("topic", exchange["type"])
            self.assertTrue(exchange["durable"])
            self.assertFalse(exchange["auto_delete"])
        bindings = self.definitions["bindings"]
        self.assertCountEqual(
            ROUTES,
            [(b["source"], b["routing_key"], b["destination"]) for b in bindings],
        )
        for binding in bindings:
            self.assertEqual("/", binding["vhost"])
            self.assertEqual("queue", binding["destination_type"])
            self.assertEqual({}, binding["arguments"])

    def test_each_consumer_has_its_own_durable_quorum_dlq(self):
        queues = self.definitions["queues"]
        self.assertCountEqual(QUEUES, [q["name"] for q in queues])
        for queue in queues:
            name = queue["name"]
            with self.subTest(queue=name):
                self.assertEqual("/", queue["vhost"])
                self.assertTrue(queue["durable"])
                self.assertFalse(queue["auto_delete"])
                arguments = queue["arguments"]
                self.assertEqual("quorum", arguments["x-queue-type"])
                if name in CONSUMERS:
                    self.assertEqual("reject-publish", arguments["x-overflow"])
                    self.assertEqual("at-least-once", arguments["x-dead-letter-strategy"])
                    self.assertEqual("", arguments["x-dead-letter-exchange"])
                    self.assertEqual(name + ".dead", arguments["x-dead-letter-routing-key"])
                else:
                    self.assertNotIn("x-dead-letter-exchange", arguments)

    def test_only_the_expected_account_can_consume_each_queue(self):
        # Parse the literal user declarations without executing the provisioning job.
        readers = {}
        publishers = {}
        administrators = {}
        for line in self.provision.replace("\\\n", "").splitlines():
            if line.startswith("user "):
                _, account, configure, write_pattern, read_pattern = shlex.split(line)
                publishers[account] = re.compile(write_pattern)
                administrators[account] = re.compile(configure)
                readers[account] = re.compile(read_pattern)
        self.assertEqual({"player", "dungeon", "combat", "rewards", "leaderboard"}, set(readers))
        for queue in QUEUES:
            with self.subTest(queue=queue):
                allowed = {account for account, pattern in readers.items() if pattern.search(queue)}
                self.assertEqual({CONSUMERS[queue]} if queue in CONSUMERS else set(), allowed)
                for grants in (publishers, administrators):
                    self.assertFalse(any(pattern.search(queue) for pattern in grants.values()))

        for source, owner in [
            ("combat.events", "combat"),
            ("dungeon.events", "dungeon"),
            ("rewards.events", "rewards"),
            ("player.events", "player"),
            ("dungeon.progression", "dungeon"),
            ("rewards.progression", "rewards"),
            ("progression.events", "leaderboard"),
        ]:
            with self.subTest(exchange=source):
                self.assertEqual({owner}, {name for name, rule in publishers.items() if rule.search(source)})

    def test_rendered_apis_use_the_provisioned_broker_and_data_store(self):
        switches = {
            "player": {"RabbitMq__Enabled": "true", "RabbitMq__ExchangeName": "player.events"},
            "dungeon": {"RabbitMq__Enabled": "true", "RabbitMq__ExchangeName": "dungeon.events"},
            "combat": {
                "RabbitMq__PublishBestiary": "true",
                "RabbitMq__PublishEvidence": "true",
                "RabbitMq__ConsumeCombatProofs": "true",
                "RabbitMq__DungeonAcceptanceQueueName": "combat.dungeon-acceptance",
                "RabbitMq__RewardConfirmationQueueName": "combat.reward-confirmation",
                "RabbitMq__ExchangeName": "combat.events",
            },
            "rewards": {
                "RabbitMq__PublishContextFacts": "true",
                "RabbitMq__PublishInventoryFacts": "true",
                "RabbitMq__ConsumeRunClosures": "true",
                "RabbitMq__RunClosureQueueName": "reward.dungeon-run-ended",
                "RabbitMq__ExchangeName": "rewards.events",
                "RabbitMq__ConsumeCombatXp": "true",
                "RabbitMq__PublishCombatConfirmations": "true",
            },
            "leaderboard": {
                "RabbitMq__Enabled": "true",
                "RabbitMq__ConsumeCombatXp": "true",
                "RabbitMq__PublishXpAwards": "true",
                "RabbitMq__ConsumeCombatAcceptances": "true",
                "RabbitMq__AcceptanceQueueName": "leaderboard.dungeon-acceptance",
                "RawEventConsumer__Enabled": "true",
                "RawEventConsumer__TopologyProvisioned": "true",
                "Mongo__DatabaseName": "progression_lake",
                "Mongo__CollectionName": "raw_events",
            },
        }
        for app, expected in switches.items():
            with self.subTest(app=app):
                resources = render(f"apps/{app}/overlays/k3s")
                deployment, = (r for r in resources if r["kind"] == "Deployment")
                self.assertEqual(app, deployment["metadata"]["namespace"])
                api = deployment["spec"]["template"]["spec"]["containers"][0]
                env = {item["name"]: item for item in api["env"]}
                for field, value in {
                    **expected,
                    "RabbitMq__HostName": "rabbitmq.rabbitmq.svc.cluster.local",
                    "RabbitMq__VirtualHost": "/",
                    "RabbitMq__Port": "5672",
                }.items():
                    self.assertEqual(value, env[field]["value"], field)
                for field, key in [("UserName", "username"), ("Password", "password")]:
                    reference = env[f"RabbitMq__{field}"]["valueFrom"]["secretKeyRef"]
                    self.assertEqual({"name": "rabbitmq-credentials", "key": key}, reference)

    def test_achievement_reads_only_match_authenticated_ingress(self):
        self.assert_private_route("/api/leaderboard/v1/players/me/heroes/example/achievements")

    def test_wallet_statistics_only_match_authenticated_ingress(self):
        self.assert_private_route("/api/leaderboard/v1/players/me/wallet-statistics")

    def test_inventory_start_and_end_have_one_consumer_and_still_feed_raw(self):
        bindings = self.definitions["bindings"]
        for boundary in ("started", "ended"):
            route = f"dungeon.dungeon-run-{boundary}.v1"
            targets = [binding["destination"] for binding in bindings
                       if binding["source"] == "dungeon.events" and binding["routing_key"] in ("#", route)]
            self.assertCountEqual(["leaderboard.raw-events", "reward.dungeon-run-ended"], targets)

    def test_inventory_start_requires_verified_compatible_images_before_activation(self):
        legacy = json.loads((ROOT / "platform/rabbitmq/leaderboard-legacy.json").read_text())
        self.assertEqual(legacy, {
            **self.definitions,
            "bindings": [b for b in self.definitions["bindings"]
                         if b["routing_key"] != "dungeon.dungeon-run-started.v1"],
        })
        if gate.BASELINE.exists():
            images = {app: gate.resolve_image(app, render(f"apps/{app}/overlays/k3s"))
                      for app in gate.REQUIREMENTS}
            gate.check_baseline(json.loads(gate.BASELINE.read_text()), images)
            self.assertEqual(self.definitions, self.mounted)
        else:
            self.assertEqual(legacy, self.mounted, "D01 requires verify_images.py --baseline")

    def test_activation_mounts_the_complete_definition_at_the_existing_job_path(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "rabbitmq"
            shutil.copytree(ROOT / "platform" / "rabbitmq", target)
            path = target / "kustomization.yaml"
            path.write_text(path.read_text().replace("leaderboard-definitions.json=leaderboard-legacy.json",
                                                     "leaderboard-definitions.json"))
            resources = render(target)
            job, = (r for r in resources if r["kind"] == "Job")
            self.assertEqual("PostSync", job["metadata"]["annotations"]["argocd.argoproj.io/hook"])
            volumes = job["spec"]["template"]["spec"]["volumes"]
            mounted, = (v["configMap"]["name"] for v in volumes if v["name"] == "definitions")
            data, = (r["data"] for r in resources if r["kind"] == "ConfigMap" and r["metadata"]["name"] == mounted)
            self.assertEqual(self.definitions, json.loads(data["leaderboard-definitions.json"]))

    def assert_private_route(self, path):
        matches = []
        for ingress in render("apps/leaderboard/overlays/k3s"):
            if ingress["kind"] != "Ingress":
                continue
            for rule in ingress["spec"]["rules"]:
                for route in rule["http"]["paths"]:
                    prefix = route["path"].rstrip("/")
                    if path == prefix or (route["pathType"] == "Prefix" and path.startswith(prefix + "/")):
                        matches.append(rule["host"])
                        self.assertEqual("leaderboard-api", route["backend"]["service"]["name"])
                        self.assertEqual(
                            "leaderboard-leaderboard-authenticated@kubernetescrd",
                            ingress["metadata"]["annotations"]["traefik.ingress.kubernetes.io/router.middlewares"],
                        )
        self.assertCountEqual(["api.lantern.diiage", "groupe7.diiage.org"], matches)
