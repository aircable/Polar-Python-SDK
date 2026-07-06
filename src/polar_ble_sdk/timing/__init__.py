"""Timing analysis helpers for beat alignment tests."""

from __future__ import annotations

from .alignment import (
    BeatDelaySample,
    analyze_alignment,
    detect_ppg_foot,
    detect_ppg_peaks,
    detect_r_peaks,
    pair_beats,
    summarize_delay_by_hr_bins,
    summarize_delay_series,
    summarize_delay_windows,
    trim_series_by_time,
)

__all__ = [
    "BeatDelaySample",
    "analyze_alignment",
    "detect_ppg_foot",
    "detect_ppg_peaks",
    "detect_r_peaks",
    "pair_beats",
    "summarize_delay_by_hr_bins",
    "summarize_delay_series",
    "summarize_delay_windows",
    "trim_series_by_time",
]
