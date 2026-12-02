"""utils.spawn keeps a strong reference to a fire-and-forget task until it ends and logs a failure."""
import asyncio
import gc
import logging

import utils


def test_spawn_holds_reference_and_discards_when_done():
    async def scenario():
        gate = asyncio.Event()

        async def work():
            await gate.wait()
            return 1

        task = utils.spawn(work())
        assert task in utils._SPAWNED
        gate.set()
        await task
        await asyncio.sleep(0)
        assert task not in utils._SPAWNED

    asyncio.run(scenario())


def test_spawn_survives_garbage_collection():
    async def scenario():
        done = []

        async def work():
            await asyncio.sleep(0.01)
            done.append(1)

        utils.spawn(work())
        gc.collect()
        await asyncio.sleep(0.05)
        assert done == [1]

    asyncio.run(scenario())


def test_spawn_logs_a_failed_task(caplog):
    async def scenario():
        async def boom():
            raise ValueError("kaboom")

        task = utils.spawn(boom())
        await asyncio.wait({task})
        await asyncio.sleep(0)

    with caplog.at_level(logging.ERROR, logger="TwitchDrops"):
        asyncio.run(scenario())
    rec = [r for r in caplog.records if "kaboom" in r.getMessage() or (r.exc_info and "kaboom" in str(r.exc_info[1]))]
    assert rec and rec[0].exc_info
