"""Backend fusion layer tests (Phase 4).

Toolbox is mocked — no test requires a running service.
"""
from collections import Counter
from pathlib import Path

import pytest
from core_config_support import toolbox_config
from fusion_candidate_support import as_extraction

from acessilia_core.pipeline.fusion import apply_page_routes, extract_fused
from acessilia_sdk.toolbox import ToolboxProviderUnavailable
from docstruct.fusion.payload import group_payload_by_page as _group_by_page

#: The Toolbox fuses the two extractions (#804): its in-process stand-in.
pytestmark = pytest.mark.usefixtures("fusion_candidate")


def _payload(elements: list[dict]) -> dict:
    return {
        "status": "succeeded",
        "provider": "test",
        "document": {"elements": elements},
    }


def _el(text: str, order: int, page: int = 0, type_: str = "paragraph", **kw) -> dict:
    el = {"type": type_, "text": text, "reading_order": order, "page": page}
    el.update(kw)
    return el


class TestGroupByPage:
    def test_groups_by_page(self):
        payload = _payload([
            _el("a", 0, page=0),
            _el("b", 1, page=1),
            _el("c", 2, page=0),
        ])
        groups = _group_by_page(payload)
        assert set(groups) == {0, 1}
        assert [b["text"] for b in groups[0]] == ["a", "c"]

    def test_empty_text_ignored(self):
        payload = _payload([_el("", 0), _el("x", 1)])
        assert list(_group_by_page(payload).values())[0][0]["text"] == "x"

    def test_bbox_preserved(self):
        payload = _payload([
            _el("a", 0, bbox=[1.0, 2.0, 3.0, 4.0], page_size=[100.0, 200.0])
        ])
        block = _group_by_page(payload)[0][0]
        assert block["bbox"] == [1.0, 2.0, 3.0, 4.0]
        assert block["page_index"] == 0

    def test_manifest_page_number_is_normalized_to_zero_based_index(self):
        payload = _payload([
            {"type": "paragraph", "text": "página 1", "page_number": 1}
        ])

        groups = _group_by_page(payload)

        assert set(groups) == {0}


class TestExtractFused:
    @pytest.mark.asyncio
    async def test_primary_failure_fallback(self, monkeypatch):
        async def fake_extract(provider):
            if provider == "docling":
                raise ToolboxProviderUnavailable("docling down")
            return _payload([_el("só mineru", 0)])

        monkeypatch.setattr(
            "acessilia_core.pipeline.fusion._structure_client",
            _FakeClientFactory(extract_fn=fake_extract),
        )
        result = await extract_fused("arquivo.pdf", secondary_provider="mineru", toolbox=toolbox_config())
        # retorno é exatamente o payload do secundário (sem fusão)
        assert result["document"]["elements"][0]["text"] == "só mineru"

    @pytest.mark.asyncio
    async def test_both_fail(self, monkeypatch):
        async def fake_extract(provider):
            raise ToolboxProviderUnavailable(f"{provider} down")

        monkeypatch.setattr(
            "acessilia_core.pipeline.fusion._structure_client",
            _FakeClientFactory(extract_fn=fake_extract),
        )

        with pytest.raises(ToolboxProviderUnavailable):
            await extract_fused("arquivo.pdf", secondary_provider="mineru", toolbox=toolbox_config())

    @pytest.mark.asyncio
    async def test_unexpected_provider_error_is_not_hidden(self, monkeypatch):
        async def fake_extract(provider):
            raise FileNotFoundError("arquivo ausente")

        monkeypatch.setattr(
            "acessilia_core.pipeline.fusion._structure_client",
            _FakeClientFactory(extract_fn=fake_extract),
        )

        with pytest.raises(FileNotFoundError, match="arquivo ausente"):
            await extract_fused("arquivo.pdf", secondary_provider="mineru", toolbox=toolbox_config())

    @pytest.mark.asyncio
    async def test_basic_fusion(self, monkeypatch):
        async def fake_extract(provider):
            if provider == "docling":
                return _payload([
                    _el("Parágrafo comum aos dois providers aqui", 0,
                        bbox=[10, 10, 90, 30], page_size=[100, 100]),
                    _el("Só no docling texto suficiente", 1,
                        bbox=[10, 80, 90, 95], page_size=[100, 100]),
                ])
            return _payload([
                _el("Parágrafo comum aos dois providers aqui", 0,
                    bbox=[10, 10, 90, 30], page_size=[100, 100]),
            ])

        monkeypatch.setattr(
            "acessilia_core.pipeline.fusion._structure_client",
            _FakeClientFactory(extract_fn=fake_extract),
        )
        result = await extract_fused("arquivo.pdf", secondary_provider="mineru", toolbox=toolbox_config())
        assert result["status"] == "succeeded"
        assert "docling+mineru" in result["provider"]
        texts = [e["text"] for e in result["document"]["elements"]]
        assert "Parágrafo comum aos dois providers aqui" in texts
        # docling-only aparece (min_len=0)
        assert "Só no docling texto suficiente" in texts
        assert result["fusion_stats"]
        assert result["fusion_evidence"]["pages"][0]["page_number"] == 1
        assert result["fusion_evidence"]["pages"][0]["stats"]["provider_count"] == 2

    @pytest.mark.asyncio
    async def test_mineru_skeleton_order(self, monkeypatch):
        """Reading order follows the secondary provider (MinerU)."""
        async def fake_extract(provider):
            if provider == "docling":
                return _payload([
                    _el("B", 0, bbox=[0, 40, 100, 60], page_size=[100, 100]),
                    _el("A", 1, bbox=[0, 0, 100, 30], page_size=[100, 100]),
                ])
            return _payload([
                _el("A", 0, bbox=[0, 0, 100, 30], page_size=[100, 100]),
                _el("B", 1, bbox=[0, 40, 100, 60], page_size=[100, 100]),
            ])

        monkeypatch.setattr(
            "acessilia_core.pipeline.fusion._structure_client",
            _FakeClientFactory(extract_fn=fake_extract),
        )
        result = await extract_fused("arquivo.pdf", secondary_provider="mineru", toolbox=toolbox_config())
        texts = [e["text"] for e in result["document"]["elements"]]
        assert texts.index("A") < texts.index("B")

    @pytest.mark.asyncio
    async def test_repetition_guard_changes_fused_output(self, monkeypatch):
        async def fake_extract(provider):
            return _payload([_el("observacao", 0)])

        def fake_merge_blocks(*args, **kwargs):
            return [" ".join(["observacao"] * 6)], Counter()

        monkeypatch.setattr(
            "acessilia_core.pipeline.fusion._structure_client",
            _FakeClientFactory(extract_fn=fake_extract),
        )
        monkeypatch.setattr("docstruct.fusion.payload.merge_blocks", fake_merge_blocks)

        result = await extract_fused("arquivo.pdf", secondary_provider="mineru", toolbox=toolbox_config())

        assert result["document"]["elements"][0]["text"].strip() == "observacao"
        assert (
            result["fusion_evidence"]["pages"][0]["stats"]["repetition_tokens_cut"]
            == 5
        )

    @pytest.mark.asyncio
    async def test_repetition_guard_does_not_cut_across_blocks(self, monkeypatch):
        """`guard_page` collapses repetitions within a block, never across blocks.

        Calling it per fused block therefore reports the same `tokens_cut` as
        calling it once on the whole page: a phrase repeated as separate blocks is
        left alone either way.
        """
        from docstruct.fusion.repetition import guard_page

        blocks = ["observacao observacao observacao"] * 2

        async def fake_extract(provider):
            return _payload([_el("observacao", 0)])

        def fake_merge_blocks(*args, **kwargs):
            return list(blocks), Counter()

        monkeypatch.setattr(
            "acessilia_core.pipeline.fusion._structure_client",
            _FakeClientFactory(extract_fn=fake_extract),
        )
        monkeypatch.setattr("docstruct.fusion.payload.merge_blocks", fake_merge_blocks)

        result = await extract_fused("arquivo.pdf", secondary_provider="mineru", toolbox=toolbox_config())

        _, page_cut, _ = guard_page("\n\n".join(blocks), "observacao", "observacao")
        assert page_cut == 0
        assert [e["text"].strip() for e in result["document"]["elements"]] == blocks
        assert (
            "repetition_tokens_cut"
            not in result["fusion_evidence"]["pages"][0]["stats"]
        )

    @pytest.mark.asyncio
    async def test_fusion_stats_are_page_local_and_not_double_counted(
        self, monkeypatch
    ):
        async def fake_extract(provider):
            if provider == "docling":
                return _payload([
                    _el("Mesmo texto", 0, page=0),
                    _el("Texto Docling", 1, page=1),
                ])
            return _payload([
                _el("Mesmo texto", 0, page=0),
                _el("Texto MinerU", 1, page=1),
            ])

        def fake_merge_blocks(docling, mineru, policy, *, stats, **kwargs):
            stats["pair-text-auto->mineru"] += 1
            return [docling[0].md], stats

        monkeypatch.setattr(
            "acessilia_core.pipeline.fusion._structure_client",
            _FakeClientFactory(extract_fn=fake_extract),
        )
        monkeypatch.setattr("docstruct.fusion.payload.merge_blocks", fake_merge_blocks)

        result = await extract_fused("arquivo.pdf", secondary_provider="mineru", toolbox=toolbox_config())
        pages = result["fusion_evidence"]["pages"]

        assert [page["page_number"] for page in pages] == [1, 2]
        assert pages[0]["stats"]["pair-text-auto->mineru"] == 1
        assert pages[1]["stats"]["pair-text-auto->mineru"] == 1
        assert pages[0]["stats"]["text_divergence"] is False
        assert pages[1]["stats"]["text_divergence"] is True
        assert result["fusion_stats"]["pair-text-auto->mineru"] == 2


class _FakeClientFactory:
    """Builds fake clients with an async extract_structure."""

    def __init__(self, extract_fn):
        self.extract_fn = extract_fn

    def __call__(self, provider: str = "docling", _toolbox=None, **kw):
        return _FakeClient(provider, self.extract_fn)


class _FakeClient:
    def __init__(self, provider, extract_fn):
        self.provider = provider
        self._extract_fn = extract_fn

    async def extract_structure(self, file_path=None, *, language="pt-BR", **kw):
        return as_extraction(await self._extract_fn(self.provider))

    async def close(self):
        pass


class _RecordingToolbox:
    """Fake ``_structure_client`` factory that records, in order, how each
    provider received the document. State lives on the instance, so every
    test gets its own recorder."""

    def __init__(
        self,
        *,
        missing_artifact: bool = False,
        missing_providers: set[str] | None = None,
    ):
        self.missing_artifact = missing_artifact
        self.missing_providers = set(missing_providers or ())
        self.calls: list[tuple[str, str | None, object]] = []

    def __call__(self, provider: str = "docling", _toolbox=None, **kw):
        return _RecordingClient(self, provider)


class _RecordingClient:
    def __init__(self, recorder: _RecordingToolbox, provider: str):
        self._recorder = recorder
        self.provider = provider

    async def extract_structure(
        self, file_path=None, *, artifact_id=None, language="pt-BR", **kw
    ):
        from acessilia_sdk.toolbox import ToolboxArtifactNotFound

        self._recorder.calls.append((self.provider, artifact_id, file_path))
        missing = (
            self._recorder.missing_artifact
            or self.provider in self._recorder.missing_providers
        )
        if artifact_id and missing:
            raise ToolboxArtifactNotFound("artifact expired")
        return as_extraction(_payload([_el(f"texto {self.provider}", 0)]))

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_extract_fused_reuses_the_stored_artifact(monkeypatch):
    toolbox = _RecordingToolbox()
    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", toolbox)

    await extract_fused(
        "doc.pdf",
        primary_provider="docling",
        secondary_provider="mineru",
        artifact_id="art-1",
        toolbox=toolbox_config(),
    )

    assert sorted(toolbox.calls) == [
        ("docling", "art-1", None),
        ("mineru", "art-1", None),
    ]


@pytest.mark.asyncio
async def test_extract_fused_uploads_when_the_artifact_is_gone(monkeypatch):
    toolbox = _RecordingToolbox(missing_artifact=True)
    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", toolbox)

    result = await extract_fused(
        "doc.pdf",
        primary_provider="docling",
        secondary_provider="mineru",
        artifact_id="art-1",
        toolbox=toolbox_config(),
    )

    assert result["status"] == "succeeded"
    # Each provider first asks for the stored artifact and only uploads the
    # file after the Toolbox reports it missing.
    for provider in ("docling", "mineru"):
        assert [c for c in toolbox.calls if c[0] == provider] == [
            (provider, "art-1", None),
            (provider, None, Path("doc.pdf")),
        ]


@pytest.mark.asyncio
async def test_extract_fused_verified_never_resends_the_source(monkeypatch):
    """#1202: the verified pilot forbids direct file submission.

    A missing artifact is a provider failure; it is never a second send with
    the source file, whichever provider answered it.
    """
    from acessilia_sdk.operations.fusion import DualFusionUnavailable
    from acessilia_sdk.toolbox import ToolboxArtifactNotFound

    toolbox = _RecordingToolbox(missing_artifact=True)
    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", toolbox)

    with pytest.raises(DualFusionUnavailable) as raised:
        await extract_fused(
            "doc.pdf",
            primary_provider="docling",
            secondary_provider="mineru",
            artifact_id="art-1",
            toolbox=toolbox_config(verify_authority=True),
        )

    assert sorted(toolbox.calls) == [
        ("docling", "art-1", None),
        ("mineru", "art-1", None),
    ]
    assert raised.value.artifact_fallbacks == ()
    assert all(
        isinstance(error, ToolboxArtifactNotFound)
        for error in raised.value.failures.values()
    )


@pytest.mark.asyncio
async def test_extract_fused_verified_never_resends_for_one_missing_provider(monkeypatch):
    """#1202: one missing artifact degrades to the survivor, without a resend."""
    toolbox = _RecordingToolbox(missing_providers={"mineru"})
    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", toolbox)

    result = await extract_fused(
        "doc.pdf",
        primary_provider="docling",
        secondary_provider="mineru",
        artifact_id="art-1",
        toolbox=toolbox_config(verify_authority=True),
    )

    # The survivor is the primary's payload, since the secondary lost its artifact.
    assert [el["text"] for el in result["document"]["elements"]] == ["texto docling"]
    assert sorted(toolbox.calls) == [
        ("docling", "art-1", None),
        ("mineru", "art-1", None),
    ]


@pytest.mark.asyncio
async def test_extract_fused_verified_requires_the_artifact(monkeypatch):
    """#1202: without an artifact the verified pilot has nothing to send."""
    from acessilia_sdk.toolbox import ToolboxContractViolation

    toolbox = _RecordingToolbox()
    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", toolbox)

    with pytest.raises(ToolboxContractViolation, match="artifact id"):
        await extract_fused(
            "doc.pdf",
            primary_provider="docling",
            secondary_provider="mineru",
            toolbox=toolbox_config(verify_authority=True),
        )

    assert toolbox.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("use_remote_cache", [True, False])
@pytest.mark.parametrize("artifact_id", [None, "sha256:abc"])
async def test_extract_fused_forwards_the_remote_cache_setting(
    monkeypatch, use_remote_cache, artifact_id
):
    """The run's ``use_remote_cache`` reaches every extraction, by file or by artifact."""
    seen: list[object] = []

    class Client:
        def __init__(self, provider, _toolbox):
            self.provider = provider

        async def extract_structure(self, *args, **kwargs):
            seen.append(kwargs.get("use_remote_cache"))
            return as_extraction(_payload([_el("texto", 0)]))

        async def close(self):
            pass

    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", Client)

    await extract_fused(
        "arquivo.pdf", artifact_id=artifact_id, secondary_provider="mineru",
        toolbox=toolbox_config(use_remote_cache=use_remote_cache),
    )

    assert seen == [use_remote_cache, use_remote_cache]


@pytest.mark.asyncio
async def test_extract_fused_takes_the_primary_provider_from_the_run_config(monkeypatch):
    """Without ``primary_provider``, the primary is the run's ``toolbox_provider``."""
    providers: list[str] = []

    class Client:
        def __init__(self, provider, _toolbox):
            self.provider = provider
            providers.append(provider)

        async def extract_structure(self, *args, **kwargs):
            return as_extraction(_payload([_el("texto", 0)]))

        async def close(self):
            pass

    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", Client)

    await extract_fused(
        "arquivo.pdf", secondary_provider="mineru",
        toolbox=toolbox_config(providers={"toolbox_provider": "run-primary"}),
    )

    assert sorted(providers) == ["mineru", "run-primary"]


@pytest.mark.asyncio
async def test_extract_fused_logs_both_failures_and_artifact_fallbacks_when_both_fail(
    monkeypatch,
):
    from acessilia_core.logger import logger
    from acessilia_sdk.toolbox import (
        ToolboxArtifactNotFound,
        ToolboxProviderUnavailable,
    )

    class FailingClient:
        def __init__(self, provider, _toolbox):
            self.provider = provider
            self.closed = False

        async def extract_structure(self, file_path=None, *, artifact_id=None, **kwargs):
            if artifact_id:
                raise ToolboxArtifactNotFound("expired")
            raise ToolboxProviderUnavailable(f"{self.provider} down")

        async def close(self):
            self.closed = True

    clients: list[FailingClient] = []

    def factory(provider, toolbox):
        client = FailingClient(provider, toolbox)
        clients.append(client)
        return client

    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(str(message)), level="INFO")
    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", factory)
    try:
        with pytest.raises(ToolboxProviderUnavailable):
            await extract_fused(
                "doc.pdf",
                primary_provider="docling",
                secondary_provider="mineru",
                artifact_id="art-9",
                toolbox=toolbox_config(),
            )
    finally:
        logger.remove(sink_id)

    assert all(client.closed for client in clients)
    joined = "\n".join(messages)
    assert "artifact art-9 not in the Toolbox; uploading for docling" in joined
    assert "artifact art-9 not in the Toolbox; uploading for mineru" in joined
    assert "provider docling failed (ToolboxProviderUnavailable)" in joined
    assert "provider mineru failed (ToolboxProviderUnavailable)" in joined


def test_apply_page_routes_warns_when_secondary_misses_routed_page():
    from acessilia_core.logger import logger

    primary = {
        "document": {
            "pages": [{"page_number": 1, "width": 100.0, "height": 200.0, "element_ids": ["p1"]}],
            "elements": [{"id": "p1", "type": "paragraph", "text": "p1", "page_number": 1, "reading_order": 1}],
        }
    }
    secondary = {"document": {"pages": [], "elements": []}}
    evidence = [{"page_number": 1, "stats": {"route": "mineru"}}]

    warnings: list[str] = []
    sink_id = logger.add(lambda message: warnings.append(str(message)), level="WARNING")
    try:
        payload, replaced = apply_page_routes(
            primary, secondary, evidence, secondary_provider="mineru"
        )
    finally:
        logger.remove(sink_id)

    assert payload is primary
    assert replaced == {}
    assert any("has no elements on pages [1]" in msg for msg in warnings)


@pytest.mark.asyncio
async def test_extract_fused_closes_both_clients_even_if_one_close_raises(monkeypatch):
    closed: list[str] = []

    class CloseErrorClient:
        def __init__(self, provider, _toolbox):
            self.provider = provider

        async def extract_structure(self, *args, **kwargs):
            return as_extraction(_payload([_el(f"texto {self.provider}", 0)]))

        async def close(self):
            closed.append(self.provider)
            if self.provider == "mineru":
                raise RuntimeError("close failed")

    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", CloseErrorClient)

    with pytest.raises(RuntimeError, match="close failed"):
        await extract_fused("arquivo.pdf", secondary_provider="mineru", toolbox=toolbox_config())

    assert set(closed) == {"docling", "mineru"}
