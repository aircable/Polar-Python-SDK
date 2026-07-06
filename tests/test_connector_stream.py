from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from polar_ble_sdk.connector.ble_discovery import discover_dual_polar_devices
from polar_ble_sdk.connector.stream import (
    PolarOH1,
    PolarH10,
    PolarVeritySense,
    create_polar_connector,
)
from polar_python.constants import PmdMeasurementType


def test_factory_routes_oh1_to_dedicated_profile():
    device = SimpleNamespace(name="Polar OH1 D82C3727", address="A0:9E:1A:D8:2C:37")

    connector = create_polar_connector(device)

    assert isinstance(connector, PolarOH1)
    assert connector._ppg_default_rate == 55


def test_factory_routes_verity_sense_to_verity_profile():
    device = SimpleNamespace(
        name="Polar Verity Sense 11781835", address="A0:9E:1A:D8:2C:38"
    )

    connector = create_polar_connector(device)

    assert isinstance(connector, PolarVeritySense)
    assert not isinstance(connector, PolarOH1)


def test_factory_routes_h10_to_h10_profile():
    device = SimpleNamespace(name="Polar H10 B0F2F326", address="C0:13:0E:8A:5E:EC")

    connector = create_polar_connector(device)

    assert isinstance(connector, PolarH10)


@pytest.mark.asyncio
async def test_ppg_start_retries_after_malformed_control_response():
    device = SimpleNamespace(name="Polar OH1 D82C3727", address="A0:9E:1A:D8:2C:37")
    connector = PolarOH1(device, ppg_callback=lambda _data: None, verbose=False)

    attempts = {"count": 0}

    class FakePolarDevice:
        async def start_ppg_stream(self, handler, sample_rate, resolution, channels):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise IndexError("bytearray index out of range")

    connector.polar_device = FakePolarDevice()

    async def fake_get_default_settings(_measurement_type):
        return {}

    async def fake_drain_queue():
        return None

    connector._get_default_settings = fake_get_default_settings  # type: ignore[method-assign]
    connector._drain_pmd_control_queue = fake_drain_queue  # type: ignore[method-assign]

    await connector._start_pmd_stream(
        connector.ppg_callback,
        PmdMeasurementType.PPG,
        "start_ppg_stream",
        connector._ppg_handler,
        [PmdMeasurementType.PPG],
        {"sample_rate": 55, "resolution": 22, "channels": 4},
        "PPG",
    )

    assert attempts["count"] == 2


@pytest.mark.asyncio
async def test_oh1_starts_ppg_with_raw_control_write():
    device = SimpleNamespace(name="Polar OH1 D82C3727", address="A0:9E:1A:D8:2C:37")
    connector = PolarOH1(device, ppg_callback=lambda _data: None, verbose=False)

    class FakeClient:
        def __init__(self):
            self.writes = []

        async def write_gatt_char(self, uuid, payload):
            self.writes.append((uuid, bytes(payload)))

    class FakePolarDevice:
        def __init__(self):
            self._client = FakeClient()
            self._ppg_callback = None
            self.start_ppg_called = False

        async def start_hr_stream(self, handler):
            return None

        async def get_available_features(self):
            return [PmdMeasurementType.PPG]

        async def start_ppg_stream(self, *args, **kwargs):
            self.start_ppg_called = True
            raise AssertionError("start_ppg_stream should not be called for OH1")

    fake_polar_device = FakePolarDevice()
    connector.polar_device = fake_polar_device

    async def fake_start_pmd_stream(*args, **kwargs):
        return None

    connector._start_pmd_stream = fake_start_pmd_stream  # type: ignore[method-assign]

    await connector.start_streams()

    assert not fake_polar_device.start_ppg_called
    assert fake_polar_device._client.writes
    assert fake_polar_device._ppg_callback is not None
    assert fake_polar_device._client.writes[0][1] == bytes(
        [0x02, 0x01, 0x00, 0x01, 0x82, 0x00, 0x01, 0x01, 0x16, 0x00]
    )


@pytest.mark.asyncio
async def test_dual_discovery_matches_oh1_as_sense(monkeypatch):
    h10 = SimpleNamespace(name="Polar H10 B0F2F326", address="C0:13:0E:8A:5E:EC")
    oh1 = SimpleNamespace(name="Polar OH1 D82C3727", address="A0:9E:1A:D8:2C:37")

    class FakeScanner:
        def __init__(self, callback):
            self.callback = callback

        async def start(self):
            self.callback(h10, SimpleNamespace(local_name=h10.name))
            self.callback(oh1, SimpleNamespace(local_name=oh1.name))

        async def stop(self):
            return None

    monkeypatch.setattr(
        "polar_ble_sdk.connector.ble_discovery.BleakScanner", FakeScanner
    )

    found_h10, found_sense = await discover_dual_polar_devices(timeout=0.1)

    assert found_h10 == h10
    assert found_sense == oh1
