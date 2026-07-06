# TimingConsistency.md

## Goal
The purpose of the **Polar‑Python‑SDK timing test** is to verify that the BLE streams from a Polar H10 ECG sensor and a Polar OH1 PPG sensor are **not time‑distorted** relative to each other.  We do this by checking the **delay between an ECG R‑peak and the subsequent PPG peak** (the maximum of the PPG waveform).

## Expected physiological relationship
- The ECG signal is essentially instantaneous (no propagation delay).  
- The PPG signal experiences a **vascular propagation delay** of roughly **200 – 300 ms**.
- This delay should be **stable** from beat to beat: the variation (jitter) must be **≤ 10 ms**.

## What the code must accomplish
1. **Capture raw samples** from both devices, reconstruct timestamps (seconds) for each sample.
2. **Detect peaks** on each signal using a lightweight algorithm:
   - Find local maxima via a sign‑change of the first derivative.
   - Enforce a minimum distance between peaks (default 0.5 s, which works for ~60 bpm).
   - (Optional) Apply an amplitude threshold to reject noise.
3. **Match beats**:
   - For every ECG R‑peak, locate the **first PPG peak that occurs after it**.
   - Compute the **delay** = `PPG_peak_time – ECG_R_peak_time` (in milliseconds).
4. **Statistics & pass/fail**:
   - Report count, mean, standard deviation, min, max of the delays.
   - Pass if:
     - `200 ms ≤ mean ≤ 300 ms`
     - `max – min ≤ 20 ms` (i.e., jitter ≤ 10 ms each side of the mean).
   - Populate the JSON result under `alignment.r_to_ppgf` (or a new field) with those numbers.
   - If the criteria are not met, add an error message such as `"PPG peak delay varies >10 ms"`.
5. **Output format** (kept compatible with existing script):
   ```json
   {
     "duration_sec": 60,
     "pass_fail": true,
     "alignment": {
       "pass_fail": true,
       "ecg": {"sample_count": ..., "peak_count": ...},
       "ppg": {"sample_count": ..., "peak_count": ...},
       "r_to_ppgf": {
         "count": 9,
         "mean_ms": 215.3,
         "std_ms": 5.2,
         "min_ms": 208.0,
         "max_ms": 222.0
       },
       "errors": []
     },
     ...
   }
   ```
6. **No global time‑sync needed** – we only compare *relative* timestamps within the same capture, so any offset between device clocks can be ignored.
7. **Robustness** – if either stream yields no peaks, the result should be `pass_fail: false` with a clear error message.

## Implementation hints
- Add the helper functions `_detect_peaks` and `check_beat_consistency` to `src/polar_ble_sdk/timing/alignment.py` (they already exist after the recent changes).
- In `scripts/polar_timing_test.py` replace the call to `analyze_alignment` with a call to `check_beat_consistency` and populate the JSON as described.
- Keep the existing packet‑capture code (`StreamCapture.build_series`) unchanged; it provides the timestamps and samples needed for the simple analysis.

---
**Result**: A concise, deterministic test that confirms the BLE data from both sensors maintain the expected physiological delay with tight jitter, thereby proving that the dual‑BLE connection does not introduce timing distortion.
