from __future__ import annotations

import numpy as np

from polar_ble_sdk.timing.alignment import (
    analyze_alignment,
    pair_beats,
    summarize_delay_by_hr_bins,
    summarize_delay_series,
    summarize_delay_windows,
    trim_series_by_time,
)


def _make_ecg_series(
    beat_times_s: list[float],
    sample_rate_hz: float,
    *,
    time_offset_s: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    duration_s = beat_times_s[-1] + 1.0
    times = np.arange(int(np.ceil(duration_s * sample_rate_hz))) / sample_rate_hz
    times = times + time_offset_s
    values = np.zeros_like(times)

    for beat_time_s in beat_times_s:
        idx = int(round(beat_time_s * sample_rate_hz))
        if 0 <= idx < values.size:
            values[idx] = 1.0

    return times, values


def _make_ppg_series(
    beat_times_s: list[float],
    sample_rate_hz: float,
    *,
    time_offset_s: float = 0.0,
    foot_delay_s: float | list[float] = 0.18,
    peak_delay_s: float | list[float] = 0.25,
) -> tuple[np.ndarray, np.ndarray]:
    duration_s = beat_times_s[-1] + 1.0
    times = np.arange(int(np.ceil(duration_s * sample_rate_hz))) / sample_rate_hz
    times = times + time_offset_s
    values = np.full(times.shape, 0.1, dtype=np.float64)

    fall_length = max(1, int(round(0.2 * sample_rate_hz)))

    for beat_index, beat_time_s in enumerate(beat_times_s):
        foot_delay = foot_delay_s[beat_index] if isinstance(foot_delay_s, list) else foot_delay_s
        peak_delay = peak_delay_s[beat_index] if isinstance(peak_delay_s, list) else peak_delay_s
        foot_idx = int(round((beat_time_s + foot_delay) * sample_rate_hz))
        peak_idx = int(round((beat_time_s + peak_delay) * sample_rate_hz))
        if foot_idx <= 0 or peak_idx >= values.size:
            continue

        pre_idx = max(0, foot_idx - 1)
        values[pre_idx] = 0.2

        if peak_idx > foot_idx:
            rise = np.linspace(0.0, 1.0, peak_idx - foot_idx + 1)
            values[foot_idx : peak_idx + 1] = np.maximum(
                values[foot_idx : peak_idx + 1], rise
            )

        fall_end = min(values.size, peak_idx + fall_length)
        if fall_end > peak_idx:
            fall = np.linspace(1.0, 0.15, fall_end - peak_idx)
            values[peak_idx:fall_end] = np.maximum(values[peak_idx:fall_end], fall)

        values[foot_idx] = 0.0
        values[peak_idx] = 1.0

    return times, values


def test_analyze_alignment_measures_expected_peak_delay():
    beat_times_s = [float(index) for index in range(1, 14)]
    ecg_times, ecg_values = _make_ecg_series(beat_times_s, 100.0)
    ppg_times, ppg_values = _make_ppg_series(
        beat_times_s,
        50.0,
        foot_delay_s=0.18,
        peak_delay_s=0.25,
    )

    result = analyze_alignment(
        ecg_times,
        ecg_values,
        ppg_times,
        ppg_values,
        ecg_sample_rate_hz=100.0,
        ppg_sample_rate_hz=50.0,
        warmup_sec=0.0,
        window_s=6.0,
        hr_bin_width_bpm=15.0,
    )

    assert result["pass_fail"] is True
    assert result["r_to_ppgh"]["count"] == len(result["pairs"])
    assert 200.0 <= result["r_to_ppgh"]["median_ms"] <= 300.0
    assert 160.0 <= result["r_to_ppgf"]["median_ms"] <= 200.0
    assert result["r_to_ppgf"]["median_ms"] < result["r_to_ppgh"]["median_ms"]
    assert result["ecg"]["peak_count"] >= 10
    assert result["ppg"]["peak_count"] >= 10


def test_analyze_alignment_ignores_startup_gap():
    beat_times_s = [float(index) for index in range(1, 14)]
    ecg_times, ecg_values = _make_ecg_series(beat_times_s, 100.0)
    ppg_times, ppg_values = _make_ppg_series(
        beat_times_s,
        50.0,
        time_offset_s=4.0,
        foot_delay_s=0.18,
        peak_delay_s=0.25,
    )

    result = analyze_alignment(
        ecg_times,
        ecg_values,
        ppg_times,
        ppg_values,
        ecg_sample_rate_hz=100.0,
        ppg_sample_rate_hz=50.0,
        warmup_sec=2.0,
        window_s=6.0,
    )

    assert result["pass_fail"] is True
    assert len(result["pairs"]) == 7
    assert result["pairs"][0]["ecg_peak_time_s"] >= 7.0
    assert result["active_start_s"] == 6.0


def test_pairing_supports_different_sample_rates():
    beat_times_s = [1.0, 2.0, 3.0, 4.0]
    ecg_times, ecg_values = _make_ecg_series(beat_times_s, 120.0)
    ppg_times, ppg_values = _make_ppg_series(
        beat_times_s,
        47.0,
        foot_delay_s=0.16,
        peak_delay_s=0.24,
    )

    result = analyze_alignment(
        ecg_times,
        ecg_values,
        ppg_times,
        ppg_values,
        ecg_sample_rate_hz=120.0,
        ppg_sample_rate_hz=47.0,
        warmup_sec=0.0,
        window_s=4.0,
    )

    assert result["pass_fail"] is True
    assert len(result["pairs"]) == len(beat_times_s)
    assert abs(result["r_to_ppgh"]["median_ms"] - 240.0) < 20.0


def test_alignment_spread_grows_with_delay_drift():
    beat_times_s = []
    current_time_s = 1.0
    for _ in range(8):
        beat_times_s.append(current_time_s)
        current_time_s += 1.15
    for _ in range(8):
        beat_times_s.append(current_time_s)
        current_time_s += 0.82

    ecg_times, ecg_values = _make_ecg_series(beat_times_s, 100.0)

    ppg_times, ppg_values = _make_ppg_series(
        beat_times_s,
        50.0,
        foot_delay_s=[0.17] * 8 + [0.23] * 8,
        peak_delay_s=[0.22] * 8 + [0.31] * 8,
    )

    result = analyze_alignment(
        ecg_times,
        ecg_values,
        ppg_times,
        ppg_values,
        ecg_sample_rate_hz=100.0,
        ppg_sample_rate_hz=50.0,
        warmup_sec=0.0,
        window_s=5.0,
        window_step_s=2.5,
        hr_bin_width_bpm=20.0,
        max_window_spread_ms=20.0,
        max_hr_bin_spread_ms=20.0,
    )

    assert result["pass_fail"] is False
    assert result["stability"]["foot_window_median_spread_ms"] > 20.0
    assert result["stability"]["foot_hr_bin_median_spread_ms"] > 20.0


def test_trim_series_by_time_discards_prefix():
    times = np.linspace(0.0, 9.0, 10)
    values = np.arange(10)

    trimmed_times, trimmed_values = trim_series_by_time(times, values, start_s=4.0)

    assert trimmed_times[0] == 4.0
    assert trimmed_values[0] == 4
    assert trimmed_times.size == 6


def test_summary_helpers_handle_beat_samples():
    beat_times_s = [1.0, 2.0, 3.0, 4.0]
    pairs = pair_beats(
        np.asarray(beat_times_s, dtype=np.float64),
        np.asarray([beat + 0.25 for beat in beat_times_s], dtype=np.float64),
        np.asarray([beat + 0.18 for beat in beat_times_s], dtype=np.float64),
    )
    window_stats = summarize_delay_windows(pairs, delay_attr="ppg_peak_delay_s")
    hr_stats = summarize_delay_by_hr_bins(pairs, delay_attr="ppg_peak_delay_s")
    summary = summarize_delay_series([pair.ppg_peak_delay_s for pair in pairs])

    assert summary["count"] == len(pairs)
    assert window_stats
    assert hr_stats
