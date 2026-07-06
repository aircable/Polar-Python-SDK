from __future__ import annotations

import types

import pytest

import scripts.polar_timing_test as polar_timing_test


class _FakeConnector:
    async def start_notify(self):
        return None

    async def stop_notify(self):
        return None


@pytest.mark.asyncio
async def test_run_timing_test_forwards_oh1_ppg_rate(monkeypatch):
    h10 = types.SimpleNamespace(name="Polar H10", address="H10")
    oh1 = types.SimpleNamespace(name="Polar OH1", address="OH1")
    captured_kwargs = []

    async def fake_discover_dual_polar_devices(*_args, **_kwargs):
        return h10, oh1

    def fake_create_polar_connector(device, **kwargs):
        captured_kwargs.append((device, kwargs))
        return _FakeConnector()

    monkeypatch.setattr(
        polar_timing_test, "discover_dual_polar_devices", fake_discover_dual_polar_devices
    )
    monkeypatch.setattr(
        polar_timing_test, "create_polar_connector", fake_create_polar_connector
    )

    result = await polar_timing_test.run_timing_test(
        duration_seconds=0,
        h10_target=None,
        oh1_target=None,
        h10_ecg_rate=130,
        oh1_ppg_rate=77,
        setup_settle_sec=0.0,
        scan_timeout_sec=0.0,
        connect_timeout_sec=1.0,
        min_samples=1,
        max_jitter_us=1_000.0,
        max_drift_us=1_000.0,
        verbose=False,
        warmup_sec=0.0,
    )

    assert result["pass_fail"] is False
    assert result["error"] == "One or both streams produced no packets"
    assert any(
        device is oh1 and kwargs.get("ppg_sample_rate") == 77
        for device, kwargs in captured_kwargs
    )
