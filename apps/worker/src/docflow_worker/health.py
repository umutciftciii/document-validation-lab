"""Konteyner sağlık denetimi: bu makinedeki worker son 20 saniyede nabız verdi mi?"""

from __future__ import annotations

import sys

import redis
from docflow_core.settings import QueueSettings

from docflow_worker.heartbeat import connect, key


def main() -> int:
    try:
        with connect(QueueSettings()) as client:
            return 0 if client.exists(key()) else 1
    except redis.RedisError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
