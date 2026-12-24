"""Entry point: `python -m document_parser.worker`."""

import asyncio

from ..infrastructure.shutdown import stop_on_signal
from .bootstrap import worker_from_env


async def run() -> None:
    worker = worker_from_env()
    stop = stop_on_signal()
    try:
        await worker.start()
        await stop.wait()
    finally:
        await worker.stop()


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
