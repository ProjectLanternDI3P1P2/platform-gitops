"""Queue health behaviour, using local RabbitMQ scrape samples."""

from contextlib import redirect_stdout
from io import StringIO
import unittest

from queue_health import CONSUMERS, POLLED, QUEUES, check


def scrape(changes=None, prefix="rabbitmq_"):
    changes = changes or {}
    for queue in QUEUES:
        depth, readers = changes.get(queue, (0, int(queue in CONSUMERS and queue not in POLLED)))
        yield f'{prefix}queue_messages{{queue="{queue}",vhost="/"}} {depth}\n'
        yield f'{prefix}queue_consumers{{vhost="/",queue="{queue}"}} {readers}\n'


class HealthTests(unittest.TestCase):
    def assert_status(self, lines, status, match, **options):
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(status, check(lines, **options))
        self.assertIn(match, output.getvalue())

    def test_idle_queues_and_multiple_workers_are_healthy(self):
        for prefix in ("rabbitmq_", "rabbitmq_detailed_"):
            lines = list(scrape({"leaderboard.raw-events": (0, 3)}, prefix))
            lines.append(f'{prefix}queue_messages{{vhost="other",queue="leaderboard.raw-events"}} 9999')
            self.assert_status(lines, 0, "OK leaderboard.raw-events ", max_depth=0)

    def test_inventory_closure_requires_an_independent_subscription(self):
        for queue, sample in (("reward.dungeon-run-ended", (1, 0)), ("reward.dungeon-run-ended.dead", (1, 0))):
            self.assert_status(scrape({queue: sample}), 1, f"ALERT {queue} ")

    def test_raw_consumer_down_keeps_reporting_reward(self):
        lines = list(scrape({"leaderboard.raw-events": (12, 0)}))
        self.assert_status(lines, 1, "ALERT leaderboard.raw-events ")
        self.assert_status(lines, 1, "OK reward.combat-resolved ")

    def test_rejected_messages_and_unexpected_dlq_readers(self):
        for sample in ((1, 0), (0, 1)):
            self.assert_status(scrape({"player.level-up.dead": sample}), 1, "ALERT player.level-up.dead ")

    def test_polled_queues_expect_no_subscription_and_check_backlog(self):
        for queue in ("combat.dungeon-acceptance", "combat.reward-confirmation", "reward.combat-resolved"):
            with self.subTest(queue=queue):
                self.assert_status(scrape(), 0, f"OK {queue} ")
                self.assert_status(scrape({queue: (0, 1)}), 1, f"ALERT {queue} ")
                self.assert_status(scrape({queue: (3, 0)}), 1, f"ALERT {queue} ", max_depth=2)
                self.assert_status(scrape({queue + ".dead": (1, 0)}), 1, f"ALERT {queue}.dead ")

    def test_leaderboard_needs_an_independent_acceptance_subscription(self):
        queue = "leaderboard.dungeon-acceptance"
        self.assert_status(scrape({queue: (0, 0)}), 1, f"ALERT {queue} ")

    def test_backlog_limit(self):
        lines = list(scrape({"leaderboard.combat-xp": (5, 1)}))
        self.assert_status(lines, 0, "OK leaderboard.combat-xp ", max_depth=5)
        self.assert_status(lines, 1, "ALERT leaderboard.combat-xp ", max_depth=4)

    def test_incomplete_or_corrupt_metrics_never_pass(self):
        lines = list(scrape())
        for data in ([], lines[:-1], lines + lines, scrape({"player.level-up": ("NaN", 1)})):
            self.assert_status(data, 2, "UNKNOWN")

    def test_backlog_uses_two_samples_even_for_basic_get_workers(self):
        for queue in ("reward.combat-resolved", "reward.dungeon-run-ended", "leaderboard.raw-events"):
            readers = int(queue not in POLLED)
            for count, expected in ((4, 1), (3, 1), (1, 0), (0, 0)):
                self.assert_status(scrape({queue: (count, readers)}), expected,
                                   "backlog-not-falling" if expected else f"OK {queue} ",
                                   previous=scrape({queue: (3, readers)}))
        self.assert_status(scrape(), 2, "missing previous metrics", previous=[])
        partial = [line for line in scrape() if "reward.dungeon-run-ended.dead" not in line]
        self.assert_status(scrape(), 2, "UNKNOWN reward.dungeon-run-ended.dead missing previous metrics", previous=partial)

    def test_reasons_include_both_unconsumed_and_over_limit(self):
        self.assert_status(scrape({"reward.dungeon-run-ended": (5, 0)}), 1,
                           "reason=unexpected-consumers,depth-limit", max_depth=3)
        self.assert_status(scrape({"reward.dungeon-run-ended.dead": (2, 1)}), 1,
                           "reason=dead-letters,unexpected-dlq-consumers")
