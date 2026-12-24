"""Read a single RabbitMQ Prometheus scrape on stdin. No broker credentials needed."""

import argparse
import re
import sys


CONSUMERS = {
    "leaderboard.raw-events": "leaderboard",
    "reward.dungeon-run-ended": "rewards",
    "reward.combat-resolved": "rewards",
    "combat.dungeon-acceptance": "combat",
    "combat.reward-confirmation": "combat",
    "leaderboard.dungeon-acceptance": "leaderboard",
    "leaderboard.combat-xp": "leaderboard",
    "player.level-up": "player",
}
# Basic.Get workers poll a queue without registering a subscription.
POLLED = {"reward.combat-resolved", "combat.dungeon-acceptance", "combat.reward-confirmation"}
QUEUES = set(CONSUMERS) | {f"{queue}.dead" for queue in CONSUMERS}
SAMPLE = re.compile(r'rabbitmq_(?:detailed_)?queue_(messages|consumers)\{([^}]*)\}\s+(\S+)')
LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')


def read_metrics(lines):
    """Accept /metrics/per-object or the two queue families under /metrics/detailed."""
    metrics = {queue: {} for queue in QUEUES}
    for line in lines:
        match = SAMPLE.match(line)
        if not match:
            continue
        name, labels, value = match.groups()
        tags = dict(LABEL.findall(labels))
        queue = tags.get("queue")
        if tags.get("vhost") != "/" or queue not in metrics:
            continue
        if name in metrics[queue]:
            raise ValueError(f"{queue}: duplicate {name} series, use a single scrape")
        number = float(value)
        if not number.is_integer() or number < 0:
            raise ValueError(f"{queue}: invalid {name}")
        metrics[queue][name] = int(number)
    return metrics


def check(lines, max_depth=None, previous=None):
    """Return 0 for OK, 1 for an alert or 2 for incomplete telemetry."""
    try:
        metrics = read_metrics(lines)
        prior = read_metrics(previous) if previous is not None else None
    except ValueError as exc:
        print(f"UNKNOWN {exc}")
        return 2

    status = 0
    for queue in sorted(QUEUES):
        series = metrics[queue]
        if "messages" not in series or "consumers" not in series:
            print(f"UNKNOWN {queue} missing metrics")
            status = 2
            continue
        if prior is not None and ("messages" not in prior[queue] or "consumers" not in prior[queue]):
            print(f"UNKNOWN {queue} missing previous metrics")
            status = 2
            continue

        depth, readers = series["messages"], series["consumers"]
        causes = []
        if queue in CONSUMERS:
            unexpected_readers = readers > 0 if queue in POLLED else readers == 0
            if unexpected_readers:
                causes.append("unexpected-consumers")
            if max_depth is not None and depth > max_depth:
                causes.append("depth-limit")
            if prior is not None and depth >= prior[queue]["messages"] > 0:
                causes.append("backlog-not-falling")
        else:
            if depth:
                causes.append("dead-letters")
            if readers:
                causes.append("unexpected-dlq-consumers")
        if causes:
            status = max(status, 1)
        print(
            f"{'ALERT' if causes else 'OK'} {queue} owner={CONSUMERS.get(queue, 'DLQ')} "
            f"messages={depth} consumers={readers}" + (" mode=poll" if queue in POLLED else "")
            + (f" reason={','.join(causes)}" if causes else "")
        )
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-depth", type=int, help="Alert above this many ready + unacknowledged messages per live queue")
    parser.add_argument("--previous", type=argparse.FileType("r", encoding="utf-8"),
                        help="Alert when a positive backlog has not decreased since this earlier scrape")
    options = parser.parse_args()
    if options.max_depth is not None and options.max_depth < 0:
        parser.error("--max-depth must be non-negative")
    sys.exit(check(sys.stdin, options.max_depth, options.previous))
