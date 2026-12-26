"""Tests for the dictation daemon supervisor with the spawn mocked (no real
subprocess). Verifies idempotent start/stop and settings reconciliation.

Run: .venv\\Scripts\\python.exe -m tests.test_dictation_supervisor
"""
import dictation.supervisor as sup


class _FakeProc:
    def __init__(self):
        self.pid = 4242
        self._alive = True
        self.terminated = 0

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self.terminated += 1
        self._alive = False

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self._alive = False


def _reset():
    sup._proc = None
    sup._spawn = None


def test_enable_spawns_once():
    _reset()
    spawns = []

    def _spawn():
        p = _FakeProc()
        spawns.append(p)
        return p

    sup._spawn = _spawn
    assert sup.start() is True
    assert sup.start() is False  # idempotent — already running
    assert len(spawns) == 1
    assert sup.is_running() is True
    print("ok test_enable_spawns_once")


def test_disable_terminates():
    _reset()
    sup._spawn = _FakeProc
    sup.start()
    assert sup.stop() is True
    assert sup.is_running() is False
    assert sup.stop() is False  # nothing to stop now
    print("ok test_disable_terminates")


def test_reconcile_only_acts_on_change():
    _reset()
    spawns = []
    sup._spawn = lambda: (spawns.append(1) or _FakeProc())

    # Unchanged enabled=False -> no spawn.
    sup.reconcile_from_settings(
        {"dictation": {"enabled": False}}, {"dictation": {"enabled": False}}
    )
    assert spawns == []
    # False -> True spawns.
    sup.reconcile_from_settings(
        {"dictation": {"enabled": False}}, {"dictation": {"enabled": True}}
    )
    assert len(spawns) == 1 and sup.is_running()
    # True -> True does nothing new.
    sup.reconcile_from_settings(
        {"dictation": {"enabled": True}}, {"dictation": {"enabled": True}}
    )
    assert len(spawns) == 1
    # A changed setting restarts a running daemon.
    sup.reconcile_from_settings(
        {"dictation": {"enabled": True, "volume_steps": 5}},
        {"dictation": {"enabled": True, "volume_steps": 8}},
    )
    assert len(spawns) == 2 and sup.is_running()
    # True -> False stops.
    sup.reconcile_from_settings(
        {"dictation": {"enabled": True}}, {"dictation": {"enabled": False}}
    )
    assert not sup.is_running()
    print("ok test_reconcile_only_acts_on_change")


def test_dead_process_is_restartable():
    _reset()
    proc = _FakeProc()
    sup._spawn = lambda: proc
    sup.start()
    proc._alive = False  # simulate crash
    assert sup.is_running() is False
    # A fresh spawn should succeed since the tracked one is dead.
    new = _FakeProc()
    sup._spawn = lambda: new
    assert sup.start() is True
    print("ok test_dead_process_is_restartable")


if __name__ == "__main__":
    test_enable_spawns_once()
    test_disable_terminates()
    test_reconcile_only_acts_on_change()
    test_dead_process_is_restartable()
    _reset()
    print("\nall dictation supervisor tests passed")
