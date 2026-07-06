# Polar ECG/PPG Timing Alignment Analysis

We have analyzed the current codebase, specifically:
- [polar_timing_test.py](file:///home/juergen/AIRcableLLC/ESP_SW/NEWEST/Scanadu/polarpy/Polar-Python-SDK/scripts/polar_timing_test.py)
- [alignment.py](file:///home/juergen/AIRcableLLC/ESP_SW/NEWEST/Scanadu/polarpy/Polar-Python-SDK/src/polar_ble_sdk/timing/alignment.py)
- [test_timing_alignment.py](file:///home/juergen/AIRcableLLC/ESP_SW/NEWEST/Scanadu/polarpy/Polar-Python-SDK/tests/test_timing_alignment.py)

Here is a breakdown of why the current implementation cannot achieve your goal on real devices, along with concrete solutions.

---

## 1. Critical Technical Findings

### 🔴 Independent Device Clock Domains (Will Fail on Real Hardware)
* **The Problem:** The H10 chest strap and the OH1 optical sensor are completely separate hardware devices. Their internal microsecond timers start at `0` when they boot. Their clocks are **never synchronized** in hardware or via the BLE connection.
* **Why it Fails:** In [polar_timing_test.py](file:///home/juergen/AIRcableLLC/ESP_SW/NEWEST/Scanadu/polarpy/Polar-Python-SDK/scripts/polar_timing_test.py#L247-249), the script uses:
  ```python
  common_origin_us = min(h10_capture.first_packet_ts_us, oh1_capture.first_packet_ts_us)
  ```
  And then subtracts this origin from both device timestamps. This assumes that `0` on the H10 timeline equals `0` on the OH1 timeline. In practice, the initial packet timestamps will differ by seconds, minutes, or hours depending on when each device was turned on.
* **The Result:** The reconstructed timelines will be offset by a large, arbitrary constant. Since the matching algorithm in `pair_beats` uses a strict sliding window (`min_delay_s=0.05` to `max_delay_s=0.6`), it will fail to match any beats and will return `"No matched ECG-to-PPG beats were detected"`.
* **The Solution:** Track the host computer's monotonic time (e.g. `time.monotonic_ns()`) for every packet arrival. Construct a clock-translation mapping between each device's hardware time and the common host timeline. Because BLE packet transmission is subject to OS scheduling jitter (typically 5–30 ms), you must estimate the starting offset by taking the lower envelope of the arrival delays (a simplified NTP-style minimum filter or linear regression on the arrival delays) to isolate the true clock offset.

### 🔴 PPG Multi-Channel Unpacking Bug (Will Crash on Real Hardware)
* **The Problem:** The OH1 returns PPG samples as multi-channel tuples/objects (normally 4 channels: 3 green LED channels + 1 ambient/infrared photodiode channel), not as single floats.
* **Why it Fails:** In `StreamCapture.record_packet`:
  ```python
  sample_values = [float(value) for value in samples]
  ```
  On real hardware, `value` is a tuple/object like `(ppg0, ppg1, ppg2, ambient)`. Attempting `float(value)` will raise a `TypeError`. This error is swallowed by the `try-except` block, resulting in `sample_values = []`, meaning no PPG data is ever recorded.
* **The Solution:** Unpack the first element (the primary green channel) before converting to float:
  ```python
  sample_values = [float(s[0] if isinstance(s, (list, tuple)) else getattr(s, "ppg0", s)) for s in samples]
  ```

### 🟡 Lack of Sub-Sample Interpolation (Limits Sub-ms Precision)
* **The Problem:** The H10 ECG runs at 130 Hz (spacing $\approx 7.69\text{ ms}$). The OH1 PPG runs at 55 Hz (spacing $\approx 18.18\text{ ms}$).
* **Why it Fails:** Currently, peaks and feet are detected directly on the raw discrete grids in [alignment.py](file:///home/juergen/AIRcableLLC/ESP_SW/NEWEST/Scanadu/polarpy/Polar-Python-SDK/src/polar_ble_sdk/timing/alignment.py). Simple peak matching on these grids means measured PTT delays will be quantized into discrete steps of $7.69\text{ ms}$ or $18.18\text{ ms}$, introducing significant artificial quantization noise.
* **The Solution:** Perform local quadratic (parabolic) interpolation or cubic spline fitting around the detected discrete peak and foot indices to estimate the true peak/foot positions in continuous time. This yields sub-millisecond precision.

### 🟡 Physiological Alignment: Prioritize PPG Foot over PPG Peak
* **The Problem:** The script treats the systolic peak delay (`r_to_ppgh`) as the primary pass/fail metric.
* **Why it matters:** In blood pressure estimation models (e.g., using the Moens-Korteweg equation), Pulse Transit Time (PTT) is defined as the delay from the ventricular contraction (ECG R-peak) to the systolic onset (PPG foot). The systolic peak delay is heavily distorted by vascular compliance, arterial reflections, and peripheral resistance.
* **The Solution:** The foot-to-R-peak delay (`r_to_ppgf`) should be the primary pass/fail and calibration metric.

---

## 2. Proposed System Architecture for Sub-ms Alignment

To achieve your goal, the stream alignment system should operate as follows:

```mermaid
graph TD
    H10[Polar H10 ECG] -->|BLE Packet| RxH10[Host Rx + Local Monotonic Timestamp]
    OH1[Polar OH1 PPG] -->|BLE Packet| RxOH1[Host Rx + Local Monotonic Timestamp]
    
    RxH10 -->|Hardware TS + Host TS| ClockAligner[NTP-Style Clock Aligner]
    RxOH1 -->|Hardware TS + Host TS| ClockAligner
    
    ClockAligner -->|Calibrated Shift| SyncedTimeline[Unified Timeline]
    
    SyncedTimeline -->|130 Hz ECG| ECGPeak[R-Peak Detector + Interpolation]
    SyncedTimeline -->|55 Hz PPG| PPGFoot[PPG Foot Detector + Interpolation]
    
    ECGPeak -->|Sub-ms R-Peak Times| PTT[PTT Engine: ECG R to PPG Foot]
    PPGFoot -->|Sub-ms Foot Times| PTT
    
    PTT -->|Real-time / Offline PTT| BP[Blood Pressure Estimator]
```

---

## 3. Questions for Clarification

To help me refine this plan, could you provide some context on the following questions?

1. **Hardware & Environment:** What host operating system (e.g. Linux/BlueZ, Windows, macOS) are you running the Python script on? OS-level BLE scheduling latency varies significantly across platforms.
2. **Real-Time vs. Post-Processing:** Do you need to estimate PTT in real-time as the data streams in, or will you capture data to a file first and process it offline? Post-processing makes clock synchronization much easier and more precise because we can align retrospectively.
3. **Calibration Strategy:** Are you planning to calibrate the PTT measurements using a standard cuff-based blood pressure monitor (to establish user-specific diastolic/systolic blood pressure formulas)?
