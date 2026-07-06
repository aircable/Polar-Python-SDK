# Implementation Plan - Dual-BLE Time Alignment for ECG/PPG PTT

This plan details the technical steps to implement a robust, real-time clock synchronization and timing measurement system using two Polar BLE sensors (H10 and OH1). 

## Goal Description
To establish sub-millisecond timing consistency between two concurrent BLE streams (H10 ECG at 130 Hz and OH1 PPG at 55 Hz) to measure Pulse Transit Time (PTT) for real-time blood pressure estimation.

---

## User Review Required
We recommend the following mathematical and architectural design decisions for your review:

> [!IMPORTANT]
> **Real-Time NTP-Style Clock Alignment:**
> Instead of assuming the two sensors share a timebase, we will record the host's monotonic receipt time ($T_{host}$) for every packet. For each device, we track the offset $O = T_{host} - (t_{device\_us} / 1,000,000.0)$. 
> Since packet transmission delay is always positive and subject to BLE scheduling jitter, we track the running minimum offset over a sliding window (e.g. 30 seconds) to estimate the true clock offset:
> $$T_{aligned}(t_{device\_us}) = \frac{t_{device\_us}}{1,000,000.0} + \min(O)$$
> Both timelines are mapped to the host monotonic timebase, achieving sub-ms relative alignment.

> [!IMPORTANT]
> **Sub-Sample Parabolic Interpolation:**
> Raw samples at 130 Hz (ECG) and 55 Hz (PPG) introduce a discrete quantization step of $\sim 7.7\text{ ms}$ and $\sim 18.2\text{ ms}$. To achieve sub-ms accuracy, we fit a local parabola around the discrete peak/foot index $i$:
> $$\delta = \frac{1}{2} \frac{y_{i-1} - y_{i+1}}{y_{i-1} - 2y_i + y_{i+1}}$$
> The continuous time of the peak/foot is then estimated as $t_i + \delta \cdot \Delta t$, reducing quantization noise to sub-millisecond levels.

---

## Open Questions
There are no major open questions, as you have clarified the environment, real-time requirements, and scope of this doability test.

---

## Proposed Changes

### 1. Timing Component & Peak Detection
Update the alignment algorithms to support clock synchronization and sub-sample interpolation.

#### [MODIFY] [alignment.py](file:///home/juergen/AIRcableLLC/ESP_SW/NEWEST/Scanadu/polarpy/Polar-Python-SDK/src/polar_ble_sdk/timing/alignment.py)
* Update `detect_r_peaks` and `detect_ppg_peaks` to apply parabolic interpolation around the local extrema, calculating the continuous sub-sample offset.
* Update `detect_ppg_foot` to apply the same parabolic interpolation on local minima.
* Modify the `pair_beats` function to match these interpolated continuous timestamps.
* Prioritize `r_to_ppgf` (ECG R-peak to PPG foot) as the primary stability and pass/fail metric.

---

### 2. Stream Capture & Test Runner
Update the real-time callback loop to record host packet receipt timestamps and map clock offsets.

#### [MODIFY] [polar_timing_test.py](file:///home/juergen/AIRcableLLC/ESP_SW/NEWEST/Scanadu/polarpy/Polar-Python-SDK/scripts/polar_timing_test.py)
* Update `SamplePacket` and `StreamCapture` to store the host's `time.monotonic()` receipt timestamp alongside each BLE packet.
* Fix the multi-channel PPG unpacking bug in `StreamCapture.record_packet` to safely extract channel 0 (first green LED).
* Implement the NTP-style sliding-minimum filter in `build_series` to align the H10 and OH1 hardware timelines using the host timebase.

---

## Verification Plan

### Automated Tests
Run the updated unit test suite via `uv run` to ensure that simulated signals are correctly aligned and interpolated:
```bash
/home/juergen/.local/bin/uv run --with joblib --with pytest --with pytest-asyncio --with matplotlib pytest tests/test_timing_alignment.py tests/test_polar_timing_test.py
```

### Manual Verification (Feasibility Check)
You will run the script with your physical sensors connected to verify real-time timing consistency:
```bash
python3 scripts/polar_timing_test.py --h10 <H10_MAC_OR_NAME> --oh1 <OH1_MAC_OR_NAME> --verbose
```
Verify that:
1. "No matched ECG-to-PPG beats" errors are resolved.
2. The measured PTT values (`r_to_ppgf` median and spread) are highly consistent across heart beats (spread is $< 10\text{ ms}$).
