"""Default-off compatibility without the verified tests' discovery fixture."""

from core_config_support import core_config
from test_remote_text_normalization import ENDPOINT, Probe, manifest_for, normalize

from acessilia_sdk.toolbox.operation import EXPECTED_AUTHORITY_ID_HEADER


def test_default_normalization_works_before_identity_endpoint_is_deployed(respx_mock):
    config = core_config()
    assert config.toolbox.verify_authority is False
    provider = Probe()
    # No discovery route exists: any accidental probe is an unmocked failure.
    respx_mock.post(ENDPOINT).mock(side_effect=provider.answer)
    assert normalize(manifest_for(["ﬁ"]), config=config).success
    assert len(provider.requests) == 1
    assert EXPECTED_AUTHORITY_ID_HEADER not in provider.requests[0][0].headers
