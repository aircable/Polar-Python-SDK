from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

import numpy as np


@dataclass(frozen=True)
class BeatDelaySample:
    beat_index: int
    ecg_peak_index: int
    ecg_peak_time_s: float
    ppg_peak_index: int
    ppg_peak_time_s: float
    ppg_foot_index: int | None
    ppg_foot_time_s: float | None
    ppg_peak_delay_s: float
    ppg_foot_delay_s: float | None
    hr_bpm: float | None


def _as_float_array(values: Sequence[float] | np.ndarray) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64).reshape(-1)
    if arr.size == 0:
        return arr
    return arr[np.isfinite(arr)]


def trim_series_by_time(
    times_s: Sequence[float] | np.ndarray,
    values: Sequence[float] | np.ndarray,
    start_s: float,
    end_s: float | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    times = _as_float_array(times_s)
    vals = np.asarray(values, dtype=np.float64).reshape(-1)
    if times.size == 0 or vals.size == 0:
        return np.asarray([], dtype=np.float64), np.asarray([], dtype=np.float64)

    limit = min(times.size, vals.size)
    times = times[:limit]
    vals = vals[:limit]

    mask = times >= float(start_s)
    if end_s is not None:
        mask &= times <= float(end_s)
    return times[mask], vals[mask]


def _normalize(signal: np.ndarray) -> np.ndarray:
    signal = np.asarray(signal, dtype=np.float64).reshape(-1)
    if signal.size == 0:
        return signal
    std = float(np.std(signal))
    if std < 1e-8:
        return signal - float(np.mean(signal))
    return (signal - float(np.mean(signal))) / std


def _detect_local_maxima(
    signal: np.ndarray,
    *,
    sample_rate_hz: float,
    min_distance_s: float,
    threshold_percentile: float,
) -> np.ndarray:
    signal = _normalize(signal)
    if signal.size < 3:
        return np.asarray([], dtype=np.int64)

    threshold = float(np.percentile(signal, threshold_percentile))
    candidates = np.where(signal > threshold)[0]

    peaks: list[int] = []
    min_distance = max(1, int(round(min_distance_s * sample_rate_hz)))
    last_peak = -min_distance

    for idx in candidates:
        if idx <= 0 or idx >= signal.size - 1:
            continue
        if signal[idx] <= signal[idx - 1] or signal[idx] < signal[idx + 1]:
            continue

        if idx - last_peak < min_distance:
            if peaks and signal[idx] > signal[peaks[-1]]:
                peaks[-1] = int(idx)
                last_peak = int(idx)
            continue

        peaks.append(int(idx))
        last_peak = int(idx)

    return np.asarray(peaks, dtype=np.int64)


def detect_r_peaks(
    ecg: Sequence[float] | np.ndarray,
    sample_rate_hz: float,
    *,
    min_distance_s: float = 0.25,
    threshold_percentile: float = 70.0,
) -> np.ndarray:
    """Detect ECG R-peaks with a lightweight local-maxima heuristic."""
    signal = np.asarray(ecg, dtype=np.float64).reshape(-1)
    return _detect_local_maxima(
        signal,
        sample_rate_hz=sample_rate_hz,
        min_distance_s=min_distance_s,
        threshold_percentile=threshold_percentile,
    )


def detect_ppg_peaks(
    ppg: Sequence[float] | np.ndarray,
    sample_rate_hz: float,
    *,
    min_distance_s: float = 0.35,
    threshold_percentile: float = 45.0,
) -> np.ndarray:
    """Detect PPG systolic peaks with mild smoothing and peak suppression."""
    signal = np.asarray(ppg, dtype=np.float64).reshape(-1)
    if signal.size < 3:
        return np.asarray([], dtype=np.int64)

    smoothing = max(3, int(round(0.03 * sample_rate_hz)))
    kernel = np.ones(smoothing, dtype=np.float64) / float(smoothing)
    smoothed = np.convolve(signal, kernel, mode="same")
    return _detect_local_maxima(
        smoothed,
        sample_rate_hz=sample_rate_hz,
        min_distance_s=min_distance_s,
        threshold_percentile=threshold_percentile,
    )


def detect_ppg_foot(
    ppg: Sequence[float] | np.ndarray,
    peak_indices: Sequence[int] | np.ndarray,
    sample_rate_hz: float,
    *,
    search_back_s: float = 0.45,
    min_lead_s: float = 0.03,
) -> np.ndarray:
    """Estimate PPG foot points as the local minimum preceding each peak."""
    signal = np.asarray(ppg, dtype=np.float64).reshape(-1)
    peaks = np.asarray(peak_indices, dtype=np.int64).reshape(-1)
    if signal.size == 0 or peaks.size == 0:
        return np.asarray([], dtype=np.int64)

    search_back = max(1, int(round(search_back_s * sample_rate_hz)))
    min_lead = max(1, int(round(min_lead_s * sample_rate_hz)))

    feet: list[int] = []
    previous_peak = 0
    for peak_idx in peaks:
        peak_idx = int(peak_idx)
        start = max(previous_peak + 1, peak_idx - search_back)
        stop = max(start, peak_idx - min_lead)
        if stop <= start:
            feet.append(max(0, peak_idx - 1))
            previous_peak = peak_idx
            continue

        window = signal[start : stop + 1]
        if window.size >= 3:
            local_minima = np.where(
                (window[1:-1] <= window[:-2]) & (window[1:-1] < window[2:])
            )[0]
            if local_minima.size > 0:
                foot_idx = int(start + local_minima[-1] + 1)
            else:
                foot_idx = int(start + np.argmin(window))
        else:
            foot_idx = int(start + np.argmin(window))
        feet.append(foot_idx)
        previous_peak = peak_idx

    return np.asarray(feet, dtype=np.int64)


def pair_beats(
    ecg_peak_times_s: Sequence[float] | np.ndarray,
    ppg_peak_times_s: Sequence[float] | np.ndarray,
    ppg_foot_times_s: Sequence[float] | np.ndarray | None = None,
    *,
    min_delay_s: float = 0.05,
    max_delay_s: float = 0.6,
) -> list[BeatDelaySample]:
    """Pair ECG R-peaks to the first subsequent PPG peak in the alignment band."""
    ecg_peak_times = _as_float_array(ecg_peak_times_s)
    ppg_peak_times = _as_float_array(ppg_peak_times_s)
    if ecg_peak_times.size == 0 or ppg_peak_times.size == 0:
        return []

    ppg_foot_times = (
        _as_float_array(ppg_foot_times_s)
        if ppg_foot_times_s is not None
        else np.asarray([], dtype=np.float64)
    )

    pairs: list[BeatDelaySample] = []
    ppg_index = 0

    for beat_index, ecg_time in enumerate(ecg_peak_times):
        while ppg_index < ppg_peak_times.size and ppg_peak_times[ppg_index] < ecg_time + min_delay_s:
            ppg_index += 1

        if ppg_index >= ppg_peak_times.size:
            break

        ppg_peak_time = float(ppg_peak_times[ppg_index])
        if ppg_peak_time > ecg_time + max_delay_s:
            continue

        ppg_foot_time = None
        ppg_foot_index = None
        if ppg_foot_times.size > ppg_index:
            # Search backwards from current peak index for a foot that lies between ECG and peak
            foot_candidate_idx = ppg_index
            while foot_candidate_idx >= 0:
                candidate_foot = float(ppg_foot_times[foot_candidate_idx])
                if ecg_time <= candidate_foot <= ppg_peak_time:
                    ppg_foot_time = candidate_foot
                    ppg_foot_index = foot_candidate_idx
                    break
                foot_candidate_idx -= 1
        
        hr_bpm = None
        if beat_index > 0:
            rr_s = float(ecg_time - ecg_peak_times[beat_index - 1])
            if rr_s > 1e-6:
                hr_bpm = 60.0 / rr_s

        pairs.append(
            BeatDelaySample(
                beat_index=beat_index,
                ecg_peak_index=beat_index,
                ecg_peak_time_s=float(ecg_time),
                ppg_peak_index=ppg_index,
                ppg_peak_time_s=ppg_peak_time,
                ppg_foot_index=ppg_foot_index,
                ppg_foot_time_s=ppg_foot_time,
                ppg_peak_delay_s=float(ppg_peak_time - ecg_time),
                ppg_foot_delay_s=(
                    float(ppg_foot_time - ecg_time)
                    if ppg_foot_time is not None
                    else None
                ),
                hr_bpm=hr_bpm,
            )
        )
        ppg_index += 1

    return pairs


def summarize_delay_series(delays_s: Sequence[float] | np.ndarray) -> dict:
    values = _as_float_array(delays_s)
    if values.size == 0:
        return {
            "count": 0,
            "median_s": None,
            "median_ms": None,
            "p05_s": None,
            "p95_s": None,
            "spread_s": None,
            "mean_s": None,
            "std_s": None,
            "min_s": None,
            "max_s": None,
        }

    p05, median, p95 = np.percentile(values, [5, 50, 95])
    return {
        "count": int(values.size),
        "median_s": float(median),
        "median_ms": float(median * 1000.0),
        "p05_s": float(p05),
        "p95_s": float(p95),
        "spread_s": float(p95 - p05),
        "spread_ms": float((p95 - p05) * 1000.0),
        "mean_s": float(np.mean(values)),
        "std_s": float(np.std(values)) if values.size > 1 else 0.0,
        "min_s": float(np.min(values)),
        "max_s": float(np.max(values)),
    }


def summarize_delay_windows(
    pairs: Sequence[BeatDelaySample],
    *,
    delay_attr: str,
    window_s: float = 30.0,
    step_s: float | None = None,
    min_beats: int = 3,
) -> list[dict]:
    if not pairs:
        return []

    step_s = window_s / 2.0 if step_s is None else step_s
    times = np.asarray([pair.ecg_peak_time_s for pair in pairs], dtype=np.float64)
    values = np.asarray(
        [getattr(pair, delay_attr) for pair in pairs], dtype=np.float64
    )
    valid = np.isfinite(values)
    times = times[valid]
    values = values[valid]
    if times.size == 0:
        return []

    start = float(times[0])
    end = float(times[-1])
    windows: list[dict] = []

    window_start = start
    while window_start <= end:
        window_end = window_start + window_s
        mask = (times >= window_start) & (times < window_end)
        if int(np.sum(mask)) >= min_beats:
            summary = summarize_delay_series(values[mask])
            summary.update(
                {
                    "window_start_s": float(window_start),
                    "window_end_s": float(window_end),
                }
            )
            windows.append(summary)
        window_start += step_s

    return windows


def summarize_delay_by_hr_bins(
    pairs: Sequence[BeatDelaySample],
    *,
    delay_attr: str,
    bin_width_bpm: float = 10.0,
    min_beats: int = 3,
) -> list[dict]:
    if not pairs:
        return []

    hr_values = np.asarray([pair.hr_bpm for pair in pairs], dtype=np.float64)
    delays = np.asarray([getattr(pair, delay_attr) for pair in pairs], dtype=np.float64)
    valid = np.isfinite(hr_values) & np.isfinite(delays)
    hr_values = hr_values[valid]
    delays = delays[valid]
    if hr_values.size == 0:
        return []

    bins = np.floor(hr_values / bin_width_bpm) * bin_width_bpm
    groups: dict[float, list[float]] = {}
    for hr_bin, delay in zip(bins, delays, strict=False):
        groups.setdefault(float(hr_bin), []).append(float(delay))

    summary: list[dict] = []
    for hr_bin in sorted(groups):
        values = np.asarray(groups[hr_bin], dtype=np.float64)
        if values.size < min_beats:
            continue
        stats = summarize_delay_series(values)
        stats.update(
            {
                "hr_bin_start_bpm": float(hr_bin),
                "hr_bin_end_bpm": float(hr_bin + bin_width_bpm),
            }
        )
        summary.append(stats)

    return summary


def _spread_from_series(items: Sequence[dict], key: str) -> float | None:
    values = [item.get(key) for item in items if item.get(key) is not None]
    if not values:
        return None
    return float(max(values) - min(values))


def interpolate_peak_time(
    times: np.ndarray,
    values: np.ndarray,
    index: int,
    sample_rate_hz: float,
) -> float:
    """Apply local parabolic interpolation around a discrete peak/valley index to obtain sub-sample time precision."""
    if index <= 0 or index >= values.size - 1:
        return float(times[index])

    y1 = float(values[index - 1])
    y2 = float(values[index])
    y3 = float(values[index + 1])

    denom = y1 - 2.0 * y2 + y3
    if abs(denom) > 1e-8:
        delta = 0.5 * (y1 - y3) / denom
        # Constrain delta to ensure it stays within the boundary of the adjacent samples
        delta = max(-0.5, min(0.5, delta))
    else:
        delta = 0.0

    return float(times[index] + delta / sample_rate_hz)


def analyze_alignment(
    ecg_times_s: Sequence[float] | np.ndarray,
    ecg_values: Sequence[float] | np.ndarray,
    ppg_times_s: Sequence[float] | np.ndarray,
    ppg_values: Sequence[float] | np.ndarray,
    *,
    ecg_sample_rate_hz: float,
    ppg_sample_rate_hz: float,
    warmup_sec: float = 5.0,
    ppg_peak_band_ms: tuple[float, float] = (200.0, 300.0),
    ppg_foot_band_ms: tuple[float, float] = (150.0, 250.0),
    min_delay_s: float = 0.05,
    max_delay_s: float = 0.6,
    window_s: float = 30.0,
    window_step_s: float | None = None,
    hr_bin_width_bpm: float = 10.0,
    max_window_spread_ms: float = 50.0,
    max_hr_bin_spread_ms: float = 50.0,
) -> dict:
    ecg_times = _as_float_array(ecg_times_s)
    ecg_values_arr = np.asarray(ecg_values, dtype=np.float64).reshape(-1)
    ppg_times = _as_float_array(ppg_times_s)
    ppg_values_arr = np.asarray(ppg_values, dtype=np.float64).reshape(-1)

    ecg_limit = min(ecg_times.size, ecg_values_arr.size)
    ppg_limit = min(ppg_times.size, ppg_values_arr.size)
    ecg_times = ecg_times[:ecg_limit]
    ecg_values_arr = ecg_values_arr[:ecg_limit]
    ppg_times = ppg_times[:ppg_limit]
    ppg_values_arr = ppg_values_arr[:ppg_limit]

    if ecg_times.size == 0 or ppg_times.size == 0:
        return {
            "pass_fail": False,
            "error": "Missing ECG or PPG samples",
            "ecg": {"sample_count": int(ecg_times.size)},
            "ppg": {"sample_count": int(ppg_times.size)},
        }

    active_start_s = max(float(ecg_times[0]), float(ppg_times[0])) + float(warmup_sec)
    ecg_times, ecg_values_arr = trim_series_by_time(
        ecg_times, ecg_values_arr, start_s=active_start_s
    )
    ppg_times, ppg_values_arr = trim_series_by_time(
        ppg_times, ppg_values_arr, start_s=active_start_s
    )

    ecg_peak_indices = detect_r_peaks(ecg_values_arr, ecg_sample_rate_hz)
    ppg_peak_indices = detect_ppg_peaks(ppg_values_arr, ppg_sample_rate_hz)
    ppg_foot_indices = detect_ppg_foot(
        ppg_values_arr, ppg_peak_indices, ppg_sample_rate_hz
    )

    if ecg_peak_indices.size:
        ecg_peak_times = np.array([
            interpolate_peak_time(ecg_times, ecg_values_arr, idx, ecg_sample_rate_hz)
            for idx in ecg_peak_indices
        ], dtype=np.float64)
    else:
        ecg_peak_times = np.asarray([], dtype=np.float64)

    if ppg_peak_indices.size:
        ppg_peak_times = np.array([
            interpolate_peak_time(ppg_times, ppg_values_arr, idx, ppg_sample_rate_hz)
            for idx in ppg_peak_indices
        ], dtype=np.float64)
    else:
        ppg_peak_times = np.asarray([], dtype=np.float64)

    if ppg_foot_indices.size:
        ppg_foot_times = np.array([
            interpolate_peak_time(ppg_times, ppg_values_arr, idx, ppg_sample_rate_hz)
            for idx in ppg_foot_indices
        ], dtype=np.float64)
    else:
        ppg_foot_times = np.asarray([], dtype=np.float64)

    pairs = pair_beats(
        ecg_peak_times,
        ppg_peak_times,
        ppg_foot_times,
        min_delay_s=min_delay_s,
        max_delay_s=max_delay_s,
    )

    r_to_ppgh = summarize_delay_series([pair.ppg_peak_delay_s for pair in pairs])
    r_to_ppgf = summarize_delay_series(
        [pair.ppg_foot_delay_s for pair in pairs if pair.ppg_foot_delay_s is not None]
    )

    window_ppgh = summarize_delay_windows(
        pairs,
        delay_attr="ppg_peak_delay_s",
        window_s=window_s,
        step_s=window_step_s,
    )
    window_ppgf = summarize_delay_windows(
        pairs,
        delay_attr="ppg_foot_delay_s",
        window_s=window_s,
        step_s=window_step_s,
    )
    hr_bins_ppgh = summarize_delay_by_hr_bins(
        pairs, delay_attr="ppg_peak_delay_s", bin_width_bpm=hr_bin_width_bpm
    )
    hr_bins_ppgf = summarize_delay_by_hr_bins(
        pairs, delay_attr="ppg_foot_delay_s", bin_width_bpm=hr_bin_width_bpm
    )

    ppg_foot_low_ms, ppg_foot_high_ms = ppg_foot_band_ms
    foot_band_ok = (
        r_to_ppgf["median_ms"] is not None
        and ppg_foot_low_ms <= r_to_ppgf["median_ms"] <= ppg_foot_high_ms
    )

    foot_window_median_spread_ms = _spread_from_series(window_ppgf, "median_ms")
    foot_hr_bin_median_spread_ms = _spread_from_series(hr_bins_ppgf, "median_ms")

    stability_ok = True
    if foot_window_median_spread_ms is not None and foot_window_median_spread_ms > max_window_spread_ms:
        stability_ok = False
    if foot_hr_bin_median_spread_ms is not None and foot_hr_bin_median_spread_ms > max_hr_bin_spread_ms:
        stability_ok = False

    pass_fail = bool(
        foot_band_ok
        and stability_ok
        and r_to_ppgf["count"] > 0
        and len(pairs) > 0
    )

    return {
        "pass_fail": pass_fail,
        "active_start_s": float(active_start_s),
        "ecg": {
            "sample_count": int(ecg_times.size),
            "sample_rate_hz": float(ecg_sample_rate_hz),
            "peak_count": int(ecg_peak_indices.size),
        },
        "ppg": {
            "sample_count": int(ppg_times.size),
            "sample_rate_hz": float(ppg_sample_rate_hz),
            "peak_count": int(ppg_peak_indices.size),
            "foot_count": int(ppg_foot_indices.size),
        },
        "pairs": [asdict(pair) for pair in pairs],
        "r_to_ppgh": r_to_ppgh,
        "r_to_ppgf": r_to_ppgf,
        "windowed": {
            "ppgh": window_ppgh,
            "ppgf": window_ppgf,
        },
        "hr_binned": {
            "ppgh": hr_bins_ppgh,
            "ppgf": hr_bins_ppgf,
        },
        "stability": {
            "foot_window_median_spread_ms": foot_window_median_spread_ms,
            "foot_hr_bin_median_spread_ms": foot_hr_bin_median_spread_ms,
            "window_limit_ms": float(max_window_spread_ms),
            "hr_bin_limit_ms": float(max_hr_bin_spread_ms),
            "foot_band_ms": [float(ppg_foot_low_ms), float(ppg_foot_high_ms)],
        },
        "notes": [
            "beat pairing uses ECG R-peaks as the anchor",
            "PPGf is the primary alignment metric (ECG R-peak to PPG foot)",
            "PPGh is reported separately as a secondary metric",
        ],
    }
