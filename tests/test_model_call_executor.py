"""Model execution stays bounded while a provider remains blocked (#276)."""

import asyncio
import contextvars
import threading
import time
from types import SimpleNamespace

import pytest
from assembly_support import executed_run

from acessilia_core.agents.model_calls import (
    ModelCallClosed,
    ModelCallRejected,
    ModelCallTimeout,
    current_model_calls,
    model_call_scope,
)
from acessilia_core.agents.salvage import RegionOwner
from acessilia_core.blocking import run_blocking
from acessilia_core.i18n import active_locale, reset_request_locale, set_request_locale
from acessilia_core.ports import RunPorts
from backend.services.model_calls import ModelCallExecutor, ModelCallLimits, _Call
from tests.core_config_support import core_config, model_config, toolbox_config
from tests.pddl_support import build_manifest


async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(0.001)


async def drained(runner):
    await until(lambda: runner.snapshot()["active"] == 0)


class Blocked:
    def __init__(self, value="answer"):
        self.started = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()
        self.value = value
        self.locales = []

    def __call__(self, **_kwargs):
        self.started.set()
        self.locales.append(active_locale())
        try:
            self.release.wait()
            return self.value
        finally:
            self.finished.set()


class _GatedTimeout:
    """An async timeout that expires only when the test releases its gate."""

    def __init__(self, gate: threading.Event) -> None:
        self._gate = gate
        self._expired = False
        self._task = None
        self._waiter = None

    async def __aenter__(self):
        self._task = asyncio.current_task()
        self._waiter = asyncio.create_task(self._expire())
        return self

    async def _expire(self) -> None:
        while not self._gate.is_set():
            await asyncio.sleep(0.01)
        self._expired = True
        assert self._task is not None
        self._task.cancel()

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if self._waiter is not None:
            self._waiter.cancel()
            try:
                await self._waiter
            except asyncio.CancelledError:
                # The helper task is cancelled during teardown by design.
                pass
        if self._expired and exc_type is asyncio.CancelledError:
            raise TimeoutError
        return False

    def expired(self) -> bool:
        return self._expired


class _GatedAsyncio:
    """The executor's asyncio surface, with only ``timeout`` replaced."""

    def __init__(self, gate: threading.Event) -> None:
        self._gate = gate

    def timeout(self, _delay: float) -> _GatedTimeout:
        return _GatedTimeout(self._gate)

    def __getattr__(self, name):
        return getattr(asyncio, name)


@pytest.fixture
def runner():
    service = ModelCallExecutor(ModelCallLimits(workers=1, max_pending=1))
    try:
        yield service
    finally:
        service.close(wait=True)


@pytest.mark.asyncio
async def test_running_deadline_retains_capacity_and_default_executor_stays_available(runner, monkeypatch):
    """An expired running call is abandoned, not cancelled, and holds its slot.

    The running call keeps its worker slot and counts as abandoned when its
    deadline expires, while a pending call still occupies the single admission
    slot and overflow is rejected. The default blocking executor stays usable
    throughout, cancelling a pending call counts as a cancellation rather than
    an abandoned reservation, and releasing the provider drains the runner so
    its capacity is reused.
    """
    from backend.services import model_calls

    blocked = Blocked()
    # Freeze the executor's clock and gate the awaiter's timeout while the
    # worker starts: a loaded runner can schedule the thread after the
    # deadline, and either the worker would expire the call before Blocked runs
    # or the awaiter would abandon it first.
    monkeypatch.setattr(model_calls, "time", SimpleNamespace(monotonic=lambda: 0.0))
    expire = threading.Event()
    monkeypatch.setattr(model_calls, "asyncio", _GatedAsyncio(expire))
    call = asyncio.create_task(runner.run(blocked, timeout=0.1, label="blocked"))
    try:
        await until(blocked.started.is_set)
        monkeypatch.setattr(model_calls, "time", time)
        expire.set()
        with pytest.raises(ModelCallTimeout):
            await asyncio.wait_for(call, 2)
        monkeypatch.setattr(model_calls, "asyncio", asyncio)
        assert not blocked.finished.is_set()
        assert runner.snapshot()["active"] == runner.snapshot()["abandoned"] == 1
        assert runner.snapshot()["expirations"] == 1
        assert runner.snapshot()["abandoned_total"] == 1
        assert runner.snapshot()["cancelled_total"] == 0
        # One pending slot is allowed; fill it without letting inference start.
        pending = asyncio.create_task(runner.run(lambda: "pending", timeout=5, label="pending"))
        await until(lambda: runner.snapshot()["pending"] == 1)
        with pytest.raises(ModelCallRejected):
            await runner.run(lambda: "overflow", timeout=5, label="overflow")
        assert await asyncio.wait_for(run_blocking(lambda: "independent"), 2) == "independent"
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(pending, 2)
        # A pending call cancelled before it starts is a cancellation, not an
        # abandoned running reservation.
        assert runner.snapshot()["cancelled_total"] == 1
        assert runner.snapshot()["abandoned_total"] == 1
    finally:
        blocked.release.set()
        await asyncio.gather(call, return_exceptions=True)
        await drained(runner)
    assert await runner.run(lambda: "reused", timeout=1, label="reused") == "reused"


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_pending_calls_are_removed_and_never_start_late(runner, cancel):
    blocked = Blocked()
    executed = []
    active = asyncio.create_task(runner.run(blocked, timeout=5, label="active"))
    pending = None
    try:
        await until(blocked.started.is_set)
        for _ in range(12):
            pending = asyncio.create_task(runner.run(
                lambda: executed.append(True), timeout=0.03 if not cancel else 5, label="queued"
            ))
            await until(lambda: runner.snapshot()["pending"] == 1)
            if cancel:
                pending.cancel()
            with pytest.raises(asyncio.CancelledError if cancel else ModelCallTimeout):
                await asyncio.wait_for(pending, 2)
            assert runner.snapshot()["pending"] == 0
            assert runner.snapshot()["active"] == 1
        assert executed == []
        snapshot = runner.snapshot()
        if cancel:
            assert snapshot["cancelled_total"] == 12
            assert snapshot["expirations"] == 0
        else:
            assert snapshot["expirations"] == 12
            assert snapshot["cancelled_total"] == 0
        assert snapshot["abandoned_total"] == 0
    finally:
        blocked.release.set()
        if pending is not None:
            pending.cancel()
        await asyncio.gather(active, *([pending] if pending else []), return_exceptions=True)
        await drained(runner)
    assert executed == []


@pytest.mark.asyncio
async def test_worker_checks_deadline_before_inference_even_when_loop_timer_is_delayed(runner):
    blocked = Blocked()
    executed = []
    active = asyncio.create_task(runner.run(blocked, timeout=5, label="active"))
    pending = None
    try:
        await until(blocked.started.is_set)
        pending = asyncio.create_task(runner.run(lambda: executed.append(True), timeout=0.03, label="queued"))
        await until(lambda: runner.snapshot()["pending"] == 1)
        # Delay this loop's timer while the worker is allowed to drain the queue.
        time.sleep(0.06)
        blocked.release.set()
        time.sleep(0.03)
        with pytest.raises(ModelCallTimeout):
            await asyncio.wait_for(pending, 2)
        assert executed == []
    finally:
        blocked.release.set()
        await asyncio.gather(active, *([pending] if pending else []), return_exceptions=True)


@pytest.mark.asyncio
async def test_saturation_is_explicit_observable_and_does_not_grow_admission(runner):
    blocked = Blocked()
    active = asyncio.create_task(runner.run(blocked, timeout=5, label="active"))
    pending = None
    messages = []
    from acessilia_core.logger import logger
    sink = logger.add(messages.append, format="{message}")
    try:
        await until(blocked.started.is_set)
        pending = asyncio.create_task(runner.run(lambda: None, timeout=5, label="pending"))
        await until(lambda: runner.snapshot()["pending"] == 1)
        for _ in range(10):
            with pytest.raises(ModelCallRejected):
                await runner.run(lambda: pytest.fail("rejected work ran"), timeout=1, label="saturated")
        assert runner.snapshot()["active"] == runner.snapshot()["pending"] == 1
        assert runner.snapshot()["rejections"] == 10
        assert any("saturated" in message for message in messages)
    finally:
        blocked.release.set()
        await asyncio.gather(active, *([pending] if pending else []), return_exceptions=True)
        logger.remove(sink)


@pytest.mark.asyncio
async def test_running_cancellation_propagates_and_late_result_is_discarded(runner):
    blocked = Blocked()
    call = asyncio.create_task(runner.run(blocked, timeout=5, label="cancelled"))
    try:
        await until(blocked.started.is_set)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(call, 2)
        assert not blocked.finished.is_set()
        assert runner.snapshot()["abandoned"] == 1
        assert runner.snapshot()["abandoned_total"] == 1
        assert runner.snapshot()["cancelled_total"] == 1
    finally:
        blocked.release.set()
        await asyncio.gather(call, return_exceptions=True)
        await drained(runner)
    assert call.cancelled()


@pytest.mark.asyncio
async def test_each_submission_preserves_its_own_locale_including_queue_wait(runner):
    blocked = Blocked()
    active = asyncio.create_task(runner.run(blocked, timeout=5, label="blocker"))
    pending = None
    extra = contextvars.ContextVar("submission_marker", default="unset")
    try:
        await until(blocked.started.is_set)
        token = set_request_locale("pt_BR")
        marker = extra.set("portuguese")
        try:
            pending = asyncio.create_task(runner.run(
                lambda: (active_locale(), extra.get()), timeout=5, label="portuguese"
            ))
        finally:
            reset_request_locale(token)
            extra.reset(marker)
        await until(lambda: runner.snapshot()["pending"] == 1)
        blocked.release.set()
        assert await pending == ("pt_BR", "portuguese")
        token = set_request_locale("en_US")
        try:
            assert await runner.run(lambda: (active_locale(), extra.get()), timeout=1, label="english") == ("en_US", "unset")
        finally:
            reset_request_locale(token)
    finally:
        blocked.release.set()
        await asyncio.gather(active, *([pending] if pending else []), return_exceptions=True)


@pytest.mark.asyncio
async def test_provider_timeout_keeps_its_original_exception(runner):
    error = TimeoutError("provider timeout")
    def fail():
        raise error
    with pytest.raises(TimeoutError) as observed:
        await runner.run(fail, timeout=1, label="provider")
    # asyncio.wrap_future can reconstruct the built-in TimeoutError; the
    # provider's type/message must survive without becoming our deadline.
    assert type(observed.value) is TimeoutError
    assert str(observed.value) == "provider timeout"
    assert runner.snapshot()["expirations"] == 0


@pytest.mark.asyncio
async def test_provider_cancelled_error_is_a_failure_not_a_caller_cancellation(runner):
    def fail():
        raise asyncio.CancelledError("provider interrupted")

    with pytest.raises(asyncio.CancelledError, match="provider interrupted"):
        await runner.run(fail, timeout=1, label="provider-cancelled")

    snapshot = runner.snapshot()
    assert snapshot["failed"] == 1
    assert snapshot["cancelled_total"] == 0
    assert snapshot["abandoned_total"] == 0
    assert snapshot["abandoned"] == 0
    assert snapshot["active"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [SystemExit, KeyboardInterrupt, asyncio.CancelledError])
async def test_worker_transfers_base_exceptions_to_the_awaiter(runner, error_type):
    def fail():
        raise error_type("provider interrupted")

    with pytest.raises(error_type, match="provider interrupted"):
        await runner.run(fail, timeout=1, label="interrupted")
    assert runner.snapshot()["active"] == runner.snapshot()["expirations"] == 0
    assert await runner.run(lambda: "reused", timeout=1, label="reused") == "reused"


def test_process_gives_the_run_its_runner_the_job_config_and_its_ports(monkeypatch, tmp_path, runner):
    """The service passes all three explicitly (ADR-0016 steps 3 and 4): no
    scope, no settings, and the region cache is the service's own."""
    from backend import service

    source = tmp_path / "input.txt"
    source.write_text("content")
    received = {}

    async def execute(*_args, config, model_calls, ports, **_kwargs):
        received.update(config=config, model_calls=model_calls, ports=ports)
        return executed_run()

    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute))
    monkeypatch.setattr(service, "get_model_calls", lambda: runner)
    for name in ("get_cached", "set_cache", "registrar_conversao"):
        monkeypatch.setattr(service, name, noop)
    monkeypatch.setattr(service, "_salvar_json_canonico", lambda *_args: None)
    monkeypatch.setattr(service.state_manager, "obter", lambda *_args: object())
    monkeypatch.setattr(service.state_manager, "atualizar", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(service.state_manager, "verificar_cancelamento", lambda *_args: None)
    job_config = core_config()

    async def request():
        result = await service.process(source, task_id="scope-wiring", config=job_config)
        assert result["source"]["name"] == source.name

    contextvars.Context().run(asyncio.run, request())

    assert received["config"] is job_config
    assert received["model_calls"] is runner
    from backend.services.cache import ContentCache

    assert isinstance(received["ports"].region_cache, ContentCache)
    assert received["ports"].checkpoints.job_id == "scope-wiring"
    assert received["ports"].operations.job_id == "scope-wiring"


def test_a_run_installs_its_runner_and_restores_the_scope(monkeypatch, tmp_path, runner):
    """A fresh Context bypasses the autouse scope, as a real service entry does."""
    from types import SimpleNamespace as Namespace

    from acessilia_core.agents.data_agent import DataAgent
    from acessilia_core.agents.vision_agent import VisionAgent
    from acessilia_core.pipeline import orchestrator as pddl, preflight
    from tests.pddl_support import build_element, build_manifest, build_orchestrator

    observed = []

    class Stop(Exception):
        pass

    async def stage(*_args, **_kwargs):
        observed.append(current_model_calls())
        models, toolbox = model_config(), toolbox_config()
        assert DataAgent(models=models, toolbox=toolbox).model_calls is runner
        assert VisionAgent(models=models, toolbox=toolbox, region_cache=None).model_calls is runner
        raise Stop

    async def no_inspection(*_args, **_kwargs):
        return None

    # The one stage left before planning, under the run's scope (#640, M4b).
    monkeypatch.setattr(pddl, "_prepare_pictures", stage)
    monkeypatch.setattr(preflight, "inspect_source_media", no_inspection)
    orchestrator = build_orchestrator()
    manifest = build_manifest([build_element("h", "heading", text="Title")], [])
    orchestrator.information_structural = Namespace(process=lambda *a, **k: manifest)

    async def request():
        with pytest.raises(RuntimeError, match="runner must be supplied"):
            current_model_calls()
        with pytest.raises(Stop):
            await orchestrator.execute(
                tmp_path / "doc.pdf", tmp_path, config=core_config(), model_calls=runner, ports=RunPorts.none()
            )
        with pytest.raises(RuntimeError, match="runner must be supplied"):
            current_model_calls()

    contextvars.Context().run(asyncio.run, request())

    assert observed == [runner]


@pytest.mark.asyncio
async def test_close_discards_pending_work_without_joining_running_provider(runner):
    blocked = Blocked()
    executed = []
    active = asyncio.create_task(runner.run(blocked, timeout=5, label="active"))
    pending = None
    try:
        await until(blocked.started.is_set)
        pending = asyncio.create_task(runner.run(lambda: executed.append(True), timeout=5, label="pending"))
        await until(lambda: runner.snapshot()["pending"] == 1)
        runner.close(wait=False)
        assert not blocked.finished.is_set()
        snapshot = runner.snapshot()
        assert snapshot["active"] == 1
        assert snapshot["pending"] == 0
        # The running call is actually abandoned; the pending one is only closed.
        assert snapshot["abandoned_total"] == 1
        assert snapshot["cancelled_total"] == 0
        assert snapshot["closed_total"] == 2
        for task in (active, pending):
            with pytest.raises(ModelCallClosed):
                await asyncio.wait_for(task, 2)
        with pytest.raises(ModelCallClosed):
            await runner.run(lambda: None, timeout=1, label="closed")
        assert runner.snapshot()["closed_total"] == 3
    finally:
        blocked.release.set()
        await asyncio.gather(active, *([pending] if pending else []), return_exceptions=True)
        await drained(runner)
    assert executed == []
    # The provider finished after close, but its result was discarded: it is
    # not a completed or failed provider outcome.
    assert runner.snapshot()["completed"] == 0
    assert runner.snapshot()["failed"] == 0


def test_close_does_not_recount_an_already_terminal_active_reservation(runner, monkeypatch):
    entry = _Call(
        lambda: pytest.fail("terminal reservation must not run"),
        contextvars.copy_context(),
        time.monotonic() + 5,
        "expired-before-start",
    )
    # Keep the dispatched reservation in _active without starting inference.
    monkeypatch.setattr(runner._pool, "submit", lambda *_args, **_kwargs: None)
    with runner._lock:
        runner._dispatch(entry)
        runner._expire(entry)
    assert entry.result.done()

    runner.close(wait=False)

    snapshot = runner.snapshot()
    assert snapshot["expirations"] == 1
    assert snapshot["closed_total"] == 0
    assert snapshot["abandoned_total"] == 0


def test_close_before_inference_counts_the_held_reservation_as_abandoned(runner, monkeypatch):
    entry = _Call(
        lambda: pytest.fail("pre-start reservation must not run"),
        contextvars.copy_context(),
        time.monotonic() + 5,
        "pre-start",
    )
    monkeypatch.setattr(runner._pool, "submit", lambda *_args, **_kwargs: None)
    with runner._lock:
        runner._dispatch(entry)

    runner.close(wait=False)

    snapshot = runner.snapshot()
    assert snapshot["abandoned_total"] == 1
    assert snapshot["closed_total"] == 1
    assert snapshot["expirations"] == 0
    assert entry.started is None


def test_close_does_not_recount_an_already_abandoned_reservation(runner, monkeypatch):
    entry = _Call(
        lambda: pytest.fail("abandoned reservation must not run"),
        contextvars.copy_context(),
        time.monotonic() + 5,
        "abandoned-before-close",
    )
    monkeypatch.setattr(runner._pool, "submit", lambda *_args, **_kwargs: None)
    with runner._lock:
        runner._dispatch(entry)
    runner._abandon(entry, expired=False)
    assert entry.result.cancelled()

    runner.close(wait=False)

    snapshot = runner.snapshot()
    assert snapshot["abandoned_total"] == 1
    assert snapshot["cancelled_total"] == 1
    assert snapshot["closed_total"] == 0


@pytest.mark.parametrize("agent_kind,nested", [
    ("data", False), ("vision", False), ("region-handler", False),
    ("page-handler", False), ("region-handler", True), ("page-handler", True),
])
def test_sync_call_returns_while_provider_stays_blocked(monkeypatch, runner, agent_kind, nested):
    from acessilia_core.agents import data_agent, model_call_policy, vision_agent
    from acessilia_core.pipeline.handlers.inspection import (
        _inspect_page,
        _inspect_region,
    )
    from backend.services import model_calls

    blocked = Blocked(SimpleNamespace(content=None))
    for module in (data_agent, vision_agent):
        monkeypatch.setattr(module, "Agent", lambda **_kwargs: SimpleNamespace(run=blocked))
        monkeypatch.setattr(module, "get_agno_model", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(data_agent, "load_region_prompt", lambda _key: "prompt")
    models = model_config(data_agent_timeout_seconds=0, model_call_timeout_seconds=0)
    toolbox = toolbox_config()
    monkeypatch.setattr(model_call_policy, "CALL_DEADLINE_GRACE_SECONDS", 0.05)
    # Freeze the executor's clock while the worker starts: submission and the
    # pre-start deadline check see the same instant, so provider startup under
    # a loaded worker cannot expire the call before Blocked is invoked. The
    # awaiter still uses the real event-loop clock and times out.
    monkeypatch.setattr(model_calls, "time", SimpleNamespace(monotonic=lambda: 0.0))
    expire = threading.Event()
    monkeypatch.setattr(model_calls, "asyncio", _GatedAsyncio(expire))
    # Exercise a worker start later than the 50 ms margin: the frozen admission
    # clock keeps the call admissible, and expiry is released only after start.
    original_invoke = runner._invoke

    def delayed_invoke(entry):
        time.sleep(0.1)
        return original_invoke(entry)

    monkeypatch.setattr(runner, "_invoke", delayed_invoke)
    # The VisionAgent retries once; allow the second attempt to remain pending
    # and expire behind the first, still-blocked attempt.
    returned = threading.Event()
    results = []
    locales = []
    owner = RegionOwner(build_manifest([], []), "unknown-1")

    def invoke():
        if agent_kind == "data":
            results.append(asyncio.run(data_agent.DataAgent(models=models, toolbox=toolbox, model_calls=runner).process_region(b"image", "table")))
        elif agent_kind == "vision":
            results.append(asyncio.run(vision_agent.VisionAgent(region_cache=None, toolbox=toolbox, models=models, model_calls=runner).describe_region(b"image", "embedded_image")))
        elif agent_kind == "region-handler":
            results.append(_inspect_region(b"image", 1, 1, "medio", region_cache=None, toolbox=toolbox, models=models, owner=owner))
        else:
            try:
                _inspect_page(b"image", 1, 1, "medio", region_cache=None, toolbox=toolbox, models=models)
            except ModelCallTimeout:
                results.append(None)

    async def inside_loop():
        invoke()

    def sync_handler():
        token = set_request_locale("pt_BR")
        try:
            with model_call_scope(runner):
                if nested:
                    asyncio.run(inside_loop())
                else:
                    invoke()
                locales.append(active_locale())
        finally:
            reset_request_locale(token)
            returned.set()

    thread = threading.Thread(target=sync_handler, daemon=True)
    thread.start()
    try:
        assert blocked.started.wait(30), "the provider did not start"
        expire.set()
        assert returned.wait(30), "asyncio.run joined the blocked provider"
        assert not blocked.finished.is_set()
        assert results == [None]
        assert locales == ["pt_BR"]
        assert blocked.locales == ["pt_BR"]
    finally:
        expire.set()
        blocked.release.set()
        thread.join(2)
    assert not thread.is_alive()


@pytest.mark.parametrize("workers,pending", [(0, 1), (1, -1)])
def test_invalid_capacity_is_rejected(workers, pending):
    with pytest.raises(ValueError):
        ModelCallLimits(workers, pending)


@pytest.mark.asyncio
async def test_concurrent_requests_keep_independent_contexts():
    service = ModelCallExecutor(ModelCallLimits(2, 0))
    barrier = threading.Barrier(2)

    def model():
        barrier.wait(timeout=2)
        return active_locale()

    async def request(locale):
        token = set_request_locale(locale)
        try:
            return await service.run(model, timeout=2, label=locale)
        finally:
            reset_request_locale(token)

    try:
        assert await asyncio.gather(request("pt_BR"), request("en_US")) == ["pt_BR", "en_US"]
    finally:
        barrier.abort()
        service.close(wait=True)


def test_get_model_calls_rederives_a_stale_pending_capacity(monkeypatch):
    """Architect reassessment of #1042, RV-01: the owner-creation boundary
    must not read a stale, construction-derived ``MODEL_CALL_MAX_PENDING``
    straight off the global singleton."""
    from backend.config import settings as settings_module
    from backend.services import model_calls as owner_module

    configured = settings_module.Settings(
        queue_max_concurrent=1,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=-1,
    )
    # 1 job x 2 calls = 2, below the 4 workers: the historical floor applies.
    assert configured.model_call_max_pending == 4

    # A derivation input changes before the owner is first created.
    configured.vision_concurrency = 10
    monkeypatch.setattr(settings_module, "settings", configured)
    monkeypatch.setattr(owner_module, "_owner", None)

    owner = owner_module.get_model_calls()
    try:
        # 1 job x 10 calls = 10, minus the 4 workers.
        assert owner.limits.workers == 4
        assert owner.limits.max_pending == 6
    finally:
        owner.close(wait=True)


def test_get_model_calls_preserves_an_explicit_pending_capacity(monkeypatch):
    """ADR-0021: an explicit value below the nominal floor is still respected."""
    from backend.config import settings as settings_module
    from backend.services import model_calls as owner_module

    configured = settings_module.Settings(
        queue_max_concurrent=1,
        queue_multi_job_experimental=True,
        vision_concurrency=2,
        model_call_workers=4,
        model_call_max_pending=1,
    )

    configured.vision_concurrency = 10
    monkeypatch.setattr(settings_module, "settings", configured)
    monkeypatch.setattr(owner_module, "_owner", None)

    owner = owner_module.get_model_calls()
    try:
        assert owner.limits.max_pending == 1
    finally:
        owner.close(wait=True)


@pytest.mark.asyncio
async def test_process_owner_does_not_replace_a_closed_pool_with_abandoned_threads(monkeypatch, runner):
    from backend.services import model_calls as owner
    monkeypatch.setattr(owner, "_owner", runner)
    blocked = Blocked()
    active = asyncio.create_task(runner.run(blocked, timeout=5, label="old-owner"))
    replacement = None
    try:
        await until(blocked.started.is_set)
        owner.shutdown_model_calls()
        assert owner.get_model_calls() is runner
        assert not blocked.finished.is_set()
        with pytest.raises(ModelCallRejected):
            await asyncio.wait_for(active, 2)
        blocked.release.set()
        await until(lambda: runner.snapshot()["active"] == 0)
        replacement = owner.get_model_calls()
        assert replacement is not runner
        assert owner.get_model_calls() is replacement
        # A replacement owner is a new generation: cumulative counters reset.
        fresh = replacement.snapshot()
        assert fresh["submitted"] == fresh["admitted"] == 0
        assert fresh["abandoned_total"] == fresh["cancelled_total"] == fresh["closed_total"] == 0
        assert fresh["uptime_seconds"] >= 0
        assert await replacement.run(lambda: "new lifecycle", timeout=1, label="new") == "new lifecycle"
    finally:
        blocked.release.set()
        await asyncio.gather(active, return_exceptions=True)
        if replacement is not None:
            replacement.close(wait=True)


@pytest.mark.asyncio
async def test_model_call_executes_off_event_loop_thread(runner):
    loop_thread = threading.get_ident()
    worker_thread = await runner.run(
        threading.get_ident, timeout=10, label="thread-identity"
    )
    assert worker_thread != loop_thread


@pytest.mark.asyncio
async def test_serial_successes_release_capacity_before_returning():
    service = ModelCallExecutor(ModelCallLimits(1, 0))
    try:
        for value in range(8):
            assert await service.run(lambda: value, timeout=1, label="serial") == value
            assert service.snapshot()["active"] == 0
    finally:
        service.close(wait=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("timeout", [-1, float("inf"), float("nan")])
async def test_a_call_requires_a_finite_nonnegative_deadline(runner, timeout):
    with pytest.raises(ValueError):
        await runner.run(lambda: pytest.fail("invalid call ran"), timeout=timeout, label="invalid")
    assert runner.snapshot()["active"] == runner.snapshot()["pending"] == 0


@pytest.mark.asyncio
async def test_an_already_expired_call_does_not_begin_inference(runner):
    with pytest.raises(ModelCallTimeout):
        await runner.run(lambda: pytest.fail("expired inference ran"), timeout=0, label="expired")


def test_runs_at_once_share_the_process_bound_across_event_loops():
    """Several runs at once, each on its own event loop with its own stage
    bound, share the process's workers (#547): their stage bounds add up
    (3 runs x 1 > 2 workers), the runner's bound does not.

    Deterministic (review of #589): the runs start together (a barrier), and
    each stage allows one call at a time, so two calls in the provider at once
    come from two different runs. The first call waits for the second, so the
    overlap always happens.
    """
    workers, stage_bound, runs, calls_per_run = 2, 1, 3, 3
    service = ModelCallExecutor(ModelCallLimits(workers, max_pending=runs * stage_bound))
    lock = threading.Lock()
    in_provider: list[int] = []
    most = {"calls": 0, "runs": 0}
    start = threading.Barrier(runs)

    def call(run_index):
        with lock:
            in_provider.append(run_index)
            most["calls"] = max(most["calls"], len(in_provider))
            most["runs"] = max(most["runs"], len(set(in_provider)))
        deadline = time.monotonic() + 2
        while most["calls"] < workers and time.monotonic() < deadline:
            time.sleep(0.001)
        time.sleep(0.005)
        with lock:
            in_provider.remove(run_index)
        return run_index

    def one_run(run_index, results):
        async def stage():
            slots = asyncio.Semaphore(stage_bound)  # as the enrichment stages do

            async def one():
                async with slots:
                    return await service.run(lambda: call(run_index), timeout=5, label=f"run-{run_index}")

            return await asyncio.gather(*(one() for _ in range(calls_per_run)))

        start.wait(timeout=5)
        results[run_index] = asyncio.run(stage())

    results = [None] * runs
    threads = [threading.Thread(target=one_run, args=(index, results)) for index in range(runs)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
    finally:
        service.close(wait=True)

    assert results == [[index] * calls_per_run for index in range(runs)]
    assert most["calls"] == workers, "the process bound holds, and is reached"
    assert most["runs"] == workers, "the calls at once came from different runs"
