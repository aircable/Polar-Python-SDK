#!/usr/bin/env python3
"""Dual Polar ECG/PPG alignment test built on Polar-Python-SDK.

The script captures H10 ECG and OH1 PPG streams, reconstructs per-sample
timelines from packet timestamps, discards a warm-up window after both streams
are active, and measures the delay from each ECG R-peak to the matched PPG foot
and PPG peak.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
import numpy as np
sys.path.append(str(PROJECT_ROOT / "src"))

try:
    from polar_ble_sdk.connector.ble_discovery import discover_dual_polar_devices
    from polar_ble_sdk.connector.stream import create_polar_connector
    from polar_ble_sdk.timing.alignment import check_beat_consistency
except ImportError as exc:  # pragma: no cover - import guard for local runs
    print(
        "Error: could not import polar_ble_sdk. Make sure the repo checkout is "
        f"on PYTHONPATH via {PROJECT_ROOT / 'src'}. Details: {exc}"
    )
    raise SystemExit(1)


SCRIPT_START_NS = time.perf_counter_ns()


def log(message: str) -> None:
    elapsed_ms = (time.perf_counter_ns() - SCRIPT_START_NS) / 1_000_000.0
    print(f"[{elapsed_ms:9.3f} ms] {message}")


@dataclass
class SamplePacket:
    packet_timestamp_us: float
    samples: list[float]
    host_timestamp_s: float


@dataclass
class StreamCapture:
    name: str
    sample_rate_hz: float
    packets: list[SamplePacket] = field(default_factory=list)
    verbose: bool = False

    def record_packet(self, packet_timestamp_us: float, samples: object, host_timestamp_s: float) -> None:
        try:
            if isinstance(samples, (list, tuple)) and len(samples) > 0:
                first = samples[0]
                if isinstance(first, (list, tuple)):
                    sample_values = [float(s[0]) for s in samples]
                elif hasattr(first, "ppg0"):
                    sample_values = [float(getattr(s, "ppg0")) for s in samples]
                else:
                    sample_values = [float(value) for value in samples]
            else:
                sample_values = [float(value) for value in samples]  # type: ignore[arg-type]
        except Exception:
            sample_values = []

        if not sample_values:
            return

        self.packets.append(
            SamplePacket(
                packet_timestamp_us=float(packet_timestamp_us),
                samples=sample_values,
                host_timestamp_s=host_timestamp_s,
            )
        )

        if self.verbose and len(self.packets) <= 3:
            preview = sample_values[:3]
            log(
                f"[{self.name}] packet {len(self.packets)}: "
                f"{len(sample_values)} samples {preview}"
            )

    @property
    def packet_count(self) -> int:
        return len(self.packets)

    @property
    def sample_count(self) -> int:
        return sum(len(packet.samples) for packet in self.packets)

    @property
    def first_packet_ts_us(self) -> Optional[float]:
        if not self.packets:
            return None
        return self.packets[0].packet_timestamp_us

    def build_series(self, origin_s: float) -> tuple[list[float], list[float]]:
        if not self.packets:
            return [], []

        period_us = 1_000_000.0 / float(self.sample_rate_hz)
        times_s: list[float] = []
        values: list[float] = []

        # Track the minimum offset over a local sliding window to correct BLE transmission jitter.
        # This aligns the device hardware clock to host monotonic time.
        window_half_s = 15.0
        offsets = [p.host_timestamp_s - (p.packet_timestamp_us / 1_000_000.0) for p in self.packets]

        for packet_idx, packet in enumerate(self.packets):
            t_packet = packet.host_timestamp_s
            local_offsets = [
                offsets[j]
                for j, p in enumerate(self.packets)
                if abs(p.host_timestamp_s - t_packet) <= window_half_s
            ]
            # Use median of local offsets for robust jitter correction
            offset = float(np.median(local_offsets)) if local_offsets else offsets[packet_idx]

            packet_aligned_s = (packet.packet_timestamp_us / 1_000_000.0) + offset
            first_sample_s = packet_aligned_s - (len(packet.samples) - 1) * (period_us / 1_000_000.0)

            for index, value in enumerate(packet.samples):
                sample_time_s = first_sample_s + index * (period_us / 1_000_000.0)
                times_s.append(sample_time_s - origin_s)
                values.append(float(value))

        return times_s, values

    def packet_period_stats(self) -> dict:
        if len(self.packets) < 2:
            return {
                "packet_count": self.packet_count,
                "sample_count": self.sample_count,
                "mean_packet_period_ms": None,
                "median_packet_period_ms": None,
                "p95_packet_period_ms": None,
            }

        intervals_ms = [
            (self.packets[index].packet_timestamp_us - self.packets[index - 1].packet_timestamp_us)
            / 1000.0
            for index in range(1, len(self.packets))
        ]
        return {
            "packet_count": self.packet_count,
            "sample_count": self.sample_count,
            "mean_packet_period_ms": round(statistics.fmean(intervals_ms), 6),
            "median_packet_period_ms": round(statistics.median(intervals_ms), 6),
            "p95_packet_period_ms": round(
                statistics.quantiles(intervals_ms, n=20, method="inclusive")[18], 6
            )
            if len(intervals_ms) > 1
            else round(intervals_ms[0], 6),
        }


async def run_timing_test(
    *,
    duration_seconds: int,
    h10_target: Optional[str],
    oh1_target: Optional[str],
    h10_ecg_rate: int,
    oh1_ppg_rate: int,
    setup_settle_sec: float,
    scan_timeout_sec: float,
    connect_timeout_sec: float,
    min_samples: int,
    max_jitter_us: float,
    max_drift_us: float,
    verbose: bool,
    warmup_sec: float = 5.0,
    window_sec: float = 30.0,
    window_step_sec: Optional[float] = None,
    hr_bin_width_bpm: float = 10.0,
    max_window_spread_ms: float = 50.0,
    max_hr_bin_spread_ms: float = 50.0,
    ppg_peak_band_low_ms: float = 200.0,
    ppg_peak_band_high_ms: float = 300.0,
    ppg_foot_band_low_ms: float = 150.0,
    ppg_foot_band_high_ms: float = 250.0,
) -> dict:
    log("Scanning for Polar devices...")
    h10_dev, oh1_dev = await discover_dual_polar_devices(
        h10_target,
        oh1_target,
        timeout=scan_timeout_sec,
    )

    if not h10_dev or not oh1_dev:
        missing = []
        if not h10_dev:
            missing.append("H10")
        if not oh1_dev:
            missing.append("OH1")
        return {
            "pass_fail": False,
            "error": "Could not find all requested devices",
            "missing": missing,
            "duration_sec": 0.0,
        }

    log(f"Found H10 as {h10_dev.address} ({getattr(h10_dev, 'name', 'unknown')})")
    log(f"Found OH1 as {oh1_dev.address} ({getattr(oh1_dev, 'name', 'unknown')})")

    h10_capture = StreamCapture("H10", float(h10_ecg_rate), verbose=verbose)
    oh1_capture = StreamCapture("OH1", float(oh1_ppg_rate), verbose=verbose)

    def h10_ecg_callback(data) -> None:
        host_ts = time.monotonic()
        packet_timestamp_us, samples = data
        h10_capture.record_packet(
            packet_timestamp_us=packet_timestamp_us,
            samples=samples,
            host_timestamp_s=host_ts,
        )

    def oh1_ppg_callback(data) -> None:
        host_ts = time.monotonic()
        packet_timestamp_us, samples = data
        oh1_capture.record_packet(
            packet_timestamp_us=packet_timestamp_us,
            samples=samples,
            host_timestamp_s=host_ts,
        )

    h10_conn = create_polar_connector(
        h10_dev,
        ecg_callback=h10_ecg_callback,
        connect_timeout=connect_timeout_sec,
        verbose=verbose,
    )
    oh1_conn = create_polar_connector(
        oh1_dev,
        ppg_callback=oh1_ppg_callback,
        ppg_sample_rate=oh1_ppg_rate,
        connect_timeout=connect_timeout_sec,
        verbose=verbose,
    )

    try:
        log(f"[H10] connecting to {h10_dev.address}")
        await h10_conn.start_notify()
        if setup_settle_sec > 0:
            log(f"[H10] settling adapter for {setup_settle_sec:.2f}s")
            await asyncio.sleep(setup_settle_sec)

        log(f"[OH1] connecting to {oh1_dev.address}")
        await oh1_conn.start_notify()
        if setup_settle_sec > 0:
            log(f"[OH1] settling adapter for {setup_settle_sec:.2f}s")
            await asyncio.sleep(setup_settle_sec)

        start_time = time.monotonic()
        log(f"Measuring for {duration_seconds}s...")

        while (time.monotonic() - start_time) < duration_seconds:
            await asyncio.sleep(0.2)

    except Exception as exc:
        log(f"Error during timing test: {exc}")
        return {
            "pass_fail": False,
            "error": str(exc),
            "duration_sec": 0.0,
        }
    finally:
        cleanup_tasks = [h10_conn.stop_notify(), oh1_conn.stop_notify()]
        await asyncio.gather(*cleanup_tasks, return_exceptions=True)

    if not h10_capture.packets or not oh1_capture.packets:
        return {
            "pass_fail": False,
            "error": "One or both streams produced no packets",
            "duration_sec": duration_seconds,
            "h10": h10_capture.packet_period_stats(),
            "oh1": oh1_capture.packet_period_stats(),
        }

    h10_first_host = min(p.host_timestamp_s for p in h10_capture.packets)
    oh1_first_host = min(p.host_timestamp_s for p in oh1_capture.packets)
    common_origin_s = min(h10_first_host, oh1_first_host)

    h10_times_s, h10_values = h10_capture.build_series(common_origin_s)
    oh1_times_s, oh1_values = oh1_capture.build_series(common_origin_s)

    alignment = analyze_alignment(
        h10_times_s,
        h10_values,
        oh1_times_s,
        oh1_values,
        ecg_sample_rate_hz=float(h10_ecg_rate),
        ppg_sample_rate_hz=float(oh1_ppg_rate),
        warmup_sec=warmup_sec,
        ppg_peak_band_ms=(ppg_peak_band_low_ms, ppg_peak_band_high_ms),
        ppg_foot_band_ms=(ppg_foot_band_low_ms, ppg_foot_band_high_ms),
        window_s=window_sec,
        window_step_s=window_step_sec,
        hr_bin_width_bpm=hr_bin_width_bpm,
        max_window_spread_ms=max_window_spread_ms,
        max_hr_bin_spread_ms=max_hr_bin_spread_ms,
    )

    errors: list[str] = []
    if alignment.get("ecg", {}).get("sample_count", 0) < min_samples:
        errors.append(
            f"H10 sample count below threshold: {alignment.get('ecg', {}).get('sample_count', 0)}"
        )
    if alignment.get("ppg", {}).get("sample_count", 0) < min_samples:
        errors.append(
            f"OH1 sample count below threshold: {alignment.get('ppg', {}).get('sample_count', 0)}"
        )

    r_to_ppgf = alignment.get("r_to_ppgf", {})
    if r_to_ppgf.get("median_ms") is None:
        errors.append("No matched ECG-to-PPG beats with foot were detected")
    elif not (ppg_foot_band_low_ms <= float(r_to_ppgf["median_ms"]) <= ppg_foot_band_high_ms):
        errors.append(
            f"PPGf median outside band: {r_to_ppgf['median_ms']} ms "
            f"(expected {ppg_foot_band_low_ms}-{ppg_foot_band_high_ms} ms)"
        )

    stability = alignment.get("stability", {})
    foot_window_spread = stability.get("foot_window_median_spread_ms")
    foot_hr_spread = stability.get("foot_hr_bin_median_spread_ms")
    if foot_window_spread is not None and float(foot_window_spread) > max_window_spread_ms:
        errors.append(
            f"PPGf window median spread above threshold: {foot_window_spread} ms"
        )
    if foot_hr_spread is not None and float(foot_hr_spread) > max_hr_bin_spread_ms:
        errors.append(f"PPGf HR-bin median spread above threshold: {foot_hr_spread} ms")

    result = {
        "duration_sec": duration_seconds,
        "pass_fail": alignment.get("pass_fail", False) and not errors,
        "alignment": alignment,
        "h10": {
            "packets": h10_capture.packet_period_stats(),
            "legacy_packet_limits": {
                "max_jitter_us": max_jitter_us,
                "max_drift_us": max_drift_us,
            },
        },
        "oh1": {
            "packets": oh1_capture.packet_period_stats(),
            "legacy_packet_limits": {
                "max_jitter_us": max_jitter_us,
                "max_drift_us": max_drift_us,
            },
        },
        "errors": errors,
        "notes": [
            "sample timelines are reconstructed from packet timestamps and sample counts",
            "warm-up is discarded after both streams are active",
            "PPGf is the primary pass/fail metric (ECG R-peak to PPG foot)",
            "PPGh is reported separately as a secondary metric",
        ],
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Test H10 ECG and OH1 PPG beat alignment through Polar-Python-SDK"
    )
    parser.add_argument("--duration", type=int, default=60, help="Measurement window in seconds")
    parser.add_argument("--h10", type=str, default=None, help="H10 MAC address or name fragment")
    parser.add_argument("--oh1", type=str, default=None, help="OH1 MAC address or name fragment")
    parser.add_argument("--h10-ecg-rate", type=int, default=130, help="Expected H10 ECG sample rate (Hz)")
    parser.add_argument("--oh1-ppg-rate", type=int, default=55, help="Expected OH1 PPG sample rate (Hz)")
    parser.add_argument("--setup-settle-sec", type=float, default=1.0, help="Pause after each connection before starting the next one")
    parser.add_argument("--scan-timeout-sec", type=float, default=10.0, help="BLE scan timeout in seconds")
    parser.add_argument("--connect-timeout-sec", type=float, default=30.0, help="Connection timeout in seconds")
    parser.add_argument("--min-samples", type=int, default=100, help="Minimum samples required per stream")
    parser.add_argument("--max-jitter-us", type=float, default=1000.0, help="Legacy packet diagnostic: maximum allowed per-stream jitter in microseconds")
    parser.add_argument("--max-drift-us", type=float, default=1000.0, help="Legacy packet diagnostic: maximum allowed cross-stream drift in microseconds")
    parser.add_argument("--warmup-sec", type=float, default=5.0, help="Discard this many seconds after both streams are active")
    parser.add_argument("--window-sec", type=float, default=30.0, help="Window length for stability summaries")
    parser.add_argument("--window-step-sec", type=float, default=None, help="Optional sliding window step; defaults to half of --window-sec")
    parser.add_argument("--hr-bin-width-bpm", type=float, default=10.0, help="Heart-rate bin width for stability summaries")
    parser.add_argument("--max-window-spread-ms", type=float, default=50.0, help="Maximum allowed spread of window medians")
    parser.add_argument("--max-hr-bin-spread-ms", type=float, default=50.0, help="Maximum allowed spread of HR-bin medians")
    parser.add_argument("--ppg-peak-band-low-ms", type=float, default=200.0, help="Lower bound for the median R->PPGh delay")
    parser.add_argument("--ppg-peak-band-high-ms", type=float, default=300.0, help="Upper bound for the median R->PPGh delay")
    parser.add_argument("--ppg-foot-band-low-ms", type=float, default=150.0, help="Lower bound for the median R->PPGf delay")
    parser.add_argument("--ppg-foot-band-high-ms", type=float, default=250.0, help="Upper bound for the median R->PPGf delay")
    parser.add_argument("--verbose", action="store_true", help="Print connection and packet-level logs")
    args = parser.parse_args()

    results = asyncio.run(
        run_timing_test(
            duration_seconds=args.duration,
            h10_target=args.h10,
            oh1_target=args.oh1,
            h10_ecg_rate=args.h10_ecg_rate,
            oh1_ppg_rate=args.oh1_ppg_rate,
            setup_settle_sec=args.setup_settle_sec,
            scan_timeout_sec=args.scan_timeout_sec,
            connect_timeout_sec=args.connect_timeout_sec,
            min_samples=args.min_samples,
            max_jitter_us=args.max_jitter_us,
            max_drift_us=args.max_drift_us,
            verbose=args.verbose,
            warmup_sec=args.warmup_sec,
            window_sec=args.window_sec,
            window_step_sec=args.window_step_sec,
            hr_bin_width_bpm=args.hr_bin_width_bpm,
            max_window_spread_ms=args.max_window_spread_ms,
            max_hr_bin_spread_ms=args.max_hr_bin_spread_ms,
            ppg_peak_band_low_ms=args.ppg_peak_band_low_ms,
            ppg_peak_band_high_ms=args.ppg_peak_band_high_ms,
            ppg_foot_band_low_ms=args.ppg_foot_band_low_ms,
            ppg_foot_band_high_ms=args.ppg_foot_band_high_ms,
        )
    )

    print(json.dumps(results, indent=2))
    return 0 if results.get("pass_fail") else 1


if __name__ == "__main__":
    raise SystemExit(main())
