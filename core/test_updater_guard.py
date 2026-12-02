"""Only one caller passes the _install_update guard: check-and-set of _is_updating is atomic under the lock."""
import threading

import updater as u


class Passed(Exception):
    pass


class RecordingStatus(dict):
    def __init__(self):
        super().__init__()
        self.passes = 0

    def update(self, *a, **kw):
        self.passes += 1
        raise Passed  # stop right after the guard; the rest of the install is not under test


def test_only_one_thread_passes_the_updating_guard():
    barrier = threading.Barrier(2)

    class RacyUpdater(u.GitHubUpdater):
        @property
        def _is_updating(self):
            value = self.__dict__.get("_flag", False)
            try:
                barrier.wait(timeout=0.5)  # both threads have read the flag before either sets it, unless the lock serialises them
            except threading.BrokenBarrierError:
                pass
            return value

        @_is_updating.setter
        def _is_updating(self, value):
            self.__dict__["_flag"] = value

    upd = RacyUpdater.__new__(RacyUpdater)
    upd._lock = threading.Lock()
    upd._status = RecordingStatus()
    results = []

    def call():
        try:
            results.append(upd._install_update([], {}))
        except Passed:
            results.append("passed")

    threads = [threading.Thread(target=call) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert upd._status.passes == 1
    assert sorted(map(str, results)).count("passed") == 1
