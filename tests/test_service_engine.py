"""Regression tests for engine and orchestrator selection in backend/service.py.

Covers:
- _normalized_engine(): mapping of PIPELINE_ENGINE values
- _build_orchestrator(): the correct orchestrator type per engine
- PDDL settings: defaults and backward-compatible PMV_* aliases
"""
from __future__ import annotations

import importlib

import pytest

from backend.config.settings import settings

# ---------------------------------------------------------------------------
# _normalized_engine
# ---------------------------------------------------------------------------


def _reimport_service(monkeypatch, engine_value: str):
    """Re-importa backend.service com PIPELINE_ENGINE sobrescrito."""
    monkeypatch.setattr(settings, "pipeline_engine", engine_value)
    import backend.service as svc

    importlib.reload(svc)
    return svc


def test_normalized_engine_legacy(monkeypatch):
    # Import first: importing backend.service builds the orchestrator, which
    # would itself raise if the engine were already "legacy".
    from backend.service import _normalized_engine

    monkeypatch.setattr(settings, "pipeline_engine", "legacy")

    with pytest.raises(RuntimeError, match="desativado"):
        _normalized_engine()


def test_normalized_engine_pddl(monkeypatch):
    svc = _reimport_service(monkeypatch, "pddl")
    assert svc._normalized_engine() == "pddl"


def test_normalized_engine_pmv_alias(monkeypatch):
    """Alias 'pmv' deve resolver para 'pddl'."""
    svc = _reimport_service(monkeypatch, "pmv")
    assert svc._normalized_engine() == "pddl"


def test_normalized_engine_case_insensitive(monkeypatch):
    svc = _reimport_service(monkeypatch, "  PDDL  ")
    assert svc._normalized_engine() == "pddl"


def test_normalized_engine_unknown_defaults_to_legacy(monkeypatch):
    monkeypatch.setattr(settings, "pipeline_engine", "unknown-engine")
    from backend.service import _normalized_engine

    with pytest.raises(RuntimeError, match="desativado"):
        _normalized_engine()


# ---------------------------------------------------------------------------
# _build_orchestrator
# ---------------------------------------------------------------------------


def test_build_orchestrator_returns_legacy_by_default(monkeypatch):
    monkeypatch.setattr(settings, "pipeline_engine", "legacy")
    from backend.service import _build_orchestrator

    with pytest.raises(RuntimeError, match="desativado"):
        _build_orchestrator()


def test_build_orchestrator_returns_pddl_when_configured(monkeypatch):
    from acessilia_core.pipeline.orchestrator import PddlAccessibilityOrchestrator

    monkeypatch.setattr(settings, "pddl_fast_downward", "")
    monkeypatch.setattr(settings, "pddl_fast_downward_alias", "")
    svc = _reimport_service(monkeypatch, "pddl")
    orchestrator = svc._build_orchestrator()
    assert isinstance(orchestrator, PddlAccessibilityOrchestrator)


def test_build_orchestrator_passes_the_planning_profile(monkeypatch, tmp_path):
    """#934 PR 3c-3c-2: the causal profile is opt-in and needs Fast Downward."""
    planner = tmp_path / "fast-downward.py"
    planner.write_text("")
    monkeypatch.setattr(settings, "pddl_fast_downward", str(planner))
    monkeypatch.setattr(settings, "pddl_fast_downward_alias", "")
    monkeypatch.setattr(settings, "pddl_planning_profile", "causal@1")
    svc = _reimport_service(monkeypatch, "pddl")
    assert svc._build_orchestrator().planning_profile == "causal@1"


@pytest.mark.parametrize(
    ("env", "profile"),
    [
        pytest.param({"PDDL_PLANNING_PROFILE": ""}, "obligations@2.4", id="blank-is-the-default"),
        pytest.param({"PDDL_PLANNING_PROFILE": "  causal@1 "}, "causal@1", id="trimmed"),
        pytest.param({"PMV_PLANNING_PROFILE": "causal@1"}, "obligations@2.4", id="no-deprecated-pmv-alias"),
    ],
)
def test_the_planning_profile_setting(monkeypatch, env, profile):
    cfg_mod = importlib.import_module("backend.config.settings")

    for key in ("PDDL_PLANNING_PROFILE", "PMV_PLANNING_PROFILE"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert cfg_mod.Settings().pddl_planning_profile == profile


def test_the_causal_profile_without_fast_downward_fails_at_start(monkeypatch):
    svc = importlib.import_module("backend.service")

    with monkeypatch.context() as patch:
        patch.setattr(settings, "pddl_fast_downward", "")
        patch.setattr(settings, "pddl_fast_downward_alias", "")
        patch.setattr(settings, "pddl_planning_profile", "causal@1")
        # The service builds its orchestrator on import: the service does not start.
        with pytest.raises(ValueError, match="needs Fast Downward"):
            _reimport_service(patch, "pddl")
    importlib.reload(svc)  # back to a service built with the original settings


# ---------------------------------------------------------------------------
# Toolbox backend
# ---------------------------------------------------------------------------


def test_build_orchestrator_pddl_with_toolbox_uses_toolbox_extractor(monkeypatch):
    """PIPELINE_ENGINE=pddl always extracts through ToolboxManifestExtractor."""
    from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
    from acessilia_core.pipeline.orchestrator import PddlAccessibilityOrchestrator

    monkeypatch.setattr(settings, "pddl_fast_downward", "")
    monkeypatch.setattr(settings, "pddl_fast_downward_alias", "")
    svc = _reimport_service(monkeypatch, "pddl")
    orchestrator = svc._build_orchestrator()
    assert isinstance(orchestrator, PddlAccessibilityOrchestrator)
    extractor = orchestrator.information_structural.extractor
    assert isinstance(extractor, ToolboxManifestExtractor)
    assert orchestrator.extractor_backend == "toolbox"


def test_toolbox_settings_defaults():
    """Settings da Toolbox carregam defaults corretos."""
    import os

    for key in (
        "TOOLBOX_BASE_URL",
        "TOOLBOX_BASE_URLS",
        "TOOLBOX_RETRIES",
        "TOOLBOX_RETRY_BACKOFF_SECONDS",
        "TOOLBOX_PROVIDER",
        "TOOLBOX_TIMEOUT_SECONDS",
        "TOOLBOX_USE_ARTIFACT_STORE",
        "TOOLBOX_USE_REMOTE_CACHE",
    ):
        os.environ.pop(key, None)

    import backend.config.settings as cfg_mod

    fresh = cfg_mod.Settings()

    assert fresh.toolbox_base_url == "http://localhost:8002"
    assert fresh.toolbox_base_urls == ""
    assert fresh.toolbox_retries == 1
    assert fresh.toolbox_retry_backoff_seconds == 0.5
    assert fresh.toolbox_provider == "docling"
    assert fresh.toolbox_timeout_seconds == 3600
    assert fresh.toolbox_use_artifact_store is True
    assert fresh.toolbox_use_remote_cache is True


@pytest.mark.parametrize(
    "key", ["TOOLBOX_RETRIES", "TOOLBOX_RETRY_BACKOFF_SECONDS"]
)
def test_negative_toolbox_retry_settings_fail_at_load(monkeypatch, key):
    """Um valor negativo falha ao carregar os settings, não no primeiro job."""
    import backend.config.settings as cfg_mod

    monkeypatch.setenv(key, "-1")
    with pytest.raises(ValueError, match=key):
        cfg_mod.Settings()


# ---------------------------------------------------------------------------
# Settings PDDL — defaults e aliases PMV_*
# ---------------------------------------------------------------------------


def test_settings_pddl_defaults():
    import os

    # Ensure the env vars are not set in the test environment.
    for key in (
        "PIPELINE_ENGINE",
        "PDDL_EXECUTE_DRY_RUN",
        "PMV_EXECUTE_DRY_RUN",
        "PDDL_PLANNER_BACKEND",
        "PDDL_PREFERRED_PLAN",
        "PDDL_FAST_DOWNWARD",
        "PDDL_FAST_DOWNWARD_ALIAS",
        "PDDL_FAST_DOWNWARD_SEARCH",
        "PDDL_PLANNING_PROFILE",
    ):
        os.environ.pop(key, None)

    import backend.config.settings as cfg_mod

    fresh = cfg_mod.Settings()

    assert fresh.pipeline_engine == "pddl"
    assert fresh.pddl_execute_dry_run is True
    assert fresh.pddl_planner_backend == "internal"
    assert fresh.pddl_preferred_plan == "internal"
    assert fresh.pddl_fast_downward == ""
    assert fresh.pddl_fast_downward_alias == ""
    assert fresh.pddl_fast_downward_search == "astar(blind())"
    assert fresh.pddl_planning_profile == "obligations@2.4"


def test_settings_pmv_aliases_reflect_pddl_values(monkeypatch):
    monkeypatch.setattr(settings, "pddl_execute_dry_run", False)
    monkeypatch.setattr(settings, "pddl_planner_backend", "fast-downward")
    monkeypatch.setattr(settings, "pddl_preferred_plan", "fast-downward")
    monkeypatch.setattr(settings, "pddl_fast_downward", "/usr/bin/downward")
    monkeypatch.setattr(settings, "pddl_fast_downward_alias", "lama-first")
    monkeypatch.setattr(settings, "pddl_fast_downward_search", "custom()")

    # Deprecated: each read warns, naming its replacement.
    with pytest.warns(DeprecationWarning, match="use Settings.pddl_execute_dry_run"):
        assert settings.pmv_execute_dry_run is False
    with pytest.warns(DeprecationWarning, match="use Settings.pddl_planner_backend"):
        assert settings.pmv_planner_backend == "fast-downward"
    with pytest.warns(DeprecationWarning, match="use Settings.pddl_preferred_plan"):
        assert settings.pmv_preferred_plan == "fast-downward"
    with pytest.warns(DeprecationWarning, match="use Settings.pddl_fast_downward$"):
        assert settings.pmv_fast_downward == "/usr/bin/downward"
    with pytest.warns(DeprecationWarning, match="use Settings.pddl_fast_downward_alias"):
        assert settings.pmv_fast_downward_alias == "lama-first"
    with pytest.warns(DeprecationWarning, match="use Settings.pddl_fast_downward_search"):
        assert settings.pmv_fast_downward_search == "custom()"


def test_settings_api_defaults():
    """Campos de API introduzidos pela branch api-standalone devem ter defaults corretos."""
    import os

    for key in ("API_HOST", "API_PORT", "API_BASE_URL", "WEB_PORT"):
        os.environ.pop(key, None)

    import backend.config.settings as cfg_mod

    fresh = cfg_mod.Settings()
    assert fresh.api_host == "0.0.0.0"
    assert fresh.api_port == 8000
    assert fresh.api_base_url == "http://localhost:8000"
    assert fresh.web_port == 8001
    assert "api" in fresh.enabled_interfaces
