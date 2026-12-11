import asyncio

import pytest

from app.llm.errors import CancelledError
from app.routers.ingest import _read_frame_batches


@pytest.mark.parametrize("network,limit", [(True, 2), (False, 1)])
def test_bounded_reads_keep_order_and_separate_files(tmp_path, network, limit):
    async def run():
        active = peak = 0
        folders = []
        second_done = asyncio.Event()

        class Reader:
            batch = 1

            async def read(self, batch, work, cancel):
                nonlocal active, peak
                active += 1
                peak = max(peak, active)
                folders.append(work)
                (work / "crop.png").write_text(str(batch[0]))
                if network and batch[0] == 0:
                    await second_done.wait()
                if batch[0] == 1:
                    second_done.set()
                await asyncio.sleep(0)
                assert (work / "crop.png").read_text() == str(batch[0])
                active -= 1
                return [(str(batch[0]), None)]

        reader = Reader()
        reader.network = network
        results = [row async for row in _read_frame_batches(reader, list(range(5)), tmp_path, asyncio.Event())]
        assert [row[2][0][0] for row in results] == [str(i) for i in range(5)]
        assert peak == limit
        assert len(set(folders)) == 5
        assert active == 0
    asyncio.run(asyncio.wait_for(run(), 5))


def test_cancel_does_not_submit_next_group(tmp_path):
    async def run():
        cancel = asyncio.Event()
        started = []

        class Reader:
            batch = 1
            network = True

            async def read(self, batch, work, event):
                if event.is_set():
                    raise CancelledError()
                started.extend(batch)
                cancel.set()
                return [("text", None)]

        with pytest.raises(CancelledError):
            _ = [row async for row in _read_frame_batches(Reader(), list(range(6)), tmp_path, cancel)]
        assert started == [0]
    asyncio.run(run())


def test_error_waits_for_other_running_batch_and_stops_next_group(tmp_path):
    async def run():
        started, finished = [], []

        class Reader:
            batch = 1
            network = True

            async def read(self, batch, work, cancel):
                started.extend(batch)
                if batch[0] == 0:
                    raise ValueError("provider rejected request")
                await asyncio.sleep(0)
                finished.extend(batch)
                return [("text", None)]

        with pytest.raises(ValueError, match="provider rejected"):
            _ = [row async for row in _read_frame_batches(Reader(), list(range(6)), tmp_path, asyncio.Event())]
        assert started == [0, 1]
        assert finished == [1]
    asyncio.run(run())
