import pytest

from monitor_instagram.provider_circuit import ProviderCircuitState


def test_provider_circuit_rejects_invalid_threshold():
    with pytest.raises(ValueError, match="threshold invalido"):
        ProviderCircuitState(threshold=0, circuit_providers={"instasaved"})


def test_provider_circuit_opens_after_consecutive_failures():
    state = ProviderCircuitState(threshold=2, circuit_providers={"instasaved"})

    assert state.record_status("instasaved", "timeout") is False
    assert state.should_skip("instasaved") is False
    assert state.record_status("instasaved", "provider_error") is True
    assert state.should_skip("instasaved") is True


def test_provider_circuit_resets_after_healthy_status():
    state = ProviderCircuitState(threshold=2, circuit_providers={"instasaved"})

    state.record_status("instasaved", "timeout")
    state.record_status("instasaved", "ok")

    assert state.record_status("instasaved", "timeout") is False
    assert state.should_skip("instasaved") is False


def test_provider_circuit_ignores_unconfigured_provider():
    state = ProviderCircuitState(threshold=1, circuit_providers={"instasaved"})

    assert state.record_status("anonyig", "provider_error") is False
    assert state.should_skip("anonyig") is False
