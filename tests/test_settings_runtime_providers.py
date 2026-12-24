"""Provider configuration must honor environment changes after module import."""

import pytest

from acessilia_core.config import EXTRACTION_PROVIDERS
from acessilia_sdk.toolbox.capabilities import provider_default
from backend.config.settings import Settings


@pytest.mark.parametrize(
    "attribute,environment,default",
    [
        ("toolbox_page_ocr_provider", "TOOLBOX_PAGE_OCR_PROVIDER", provider_default("toolbox_page_ocr_provider")),
        ("toolbox_adjudicate_provider", "TOOLBOX_ADJUDICATE_PROVIDER", provider_default("toolbox_adjudicate_provider")),
        ("toolbox_orientation_provider", "TOOLBOX_ORIENTATION_PROVIDER", provider_default("toolbox_orientation_provider")),
    ],
)
def test_provider_environment_is_read_at_instantiation(
    monkeypatch, tmp_path, attribute, environment, default
):
    paths = dict(temp_dir=tmp_path / "temp", data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    monkeypatch.delenv(environment, raising=False)
    original = Settings(**paths)
    assert getattr(original, attribute) == default

    monkeypatch.setenv(environment, "custom-provider")
    configured = Settings(**paths)
    assert getattr(configured, attribute) == "custom-provider"
    assert getattr(original, attribute) == default


EXTRACTION = [
    ("TOOLBOX_PROVIDER", "toolbox_provider"),
    ("FUSION_SECONDARY_PROVIDER", "fusion_secondary_provider"),
]


@pytest.fixture
def start(monkeypatch, tmp_path):
    """The service's settings, as read at startup with ``environment`` set."""
    for variable, _ in EXTRACTION:
        monkeypatch.delenv(variable, raising=False)

    def _start(**environment: str) -> Settings:
        for variable, value in environment.items():
            monkeypatch.setenv(variable, value)
        return Settings(
            temp_dir=tmp_path / "temp", data_dir=tmp_path / "data", logs_dir=tmp_path / "logs"
        )

    return _start


@pytest.mark.parametrize("mode", ["single", "dual"])
@pytest.mark.parametrize("variable", [variable for variable, _ in EXTRACTION])
@pytest.mark.parametrize("provider", ["nougat", "teleocr", "mineru-hyb", "unknown"])
def test_the_service_refuses_to_start_with_another_extraction_provider(
    start, mode, variable, provider
):
    """#1262: before the first plan, content may be obtained but not recognized."""
    with pytest.raises(ValueError, match=f"{variable} must be one of docling, mineru, got '{provider}'"):
        start(**{variable: provider, "FUSION_MODE": mode})


@pytest.mark.parametrize("variable,attribute", EXTRACTION)
@pytest.mark.parametrize("provider", ["docling", "mineru", ""])
def test_the_service_starts_with_an_accepted_extraction_provider(start, variable, attribute, provider):
    assert getattr(start(**{variable: provider}), attribute) == provider


def test_the_default_extraction_provider_is_accepted():
    """An empty value means this default."""
    assert provider_default("toolbox_provider") in EXTRACTION_PROVIDERS


def test_a_leftover_hybrid_provider_variable_does_not_stop_the_service(start):
    """The removed option chose nothing; a ``.env`` may still have it."""
    assert not hasattr(start(FUSION_HYBRID_PROVIDER="mineru-hyb"), "fusion_hybrid_provider")
