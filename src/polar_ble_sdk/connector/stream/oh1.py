from polar_python.constants import PmdMeasurementType, PolarCharacteristic

from .verity_sense import PolarVeritySense


class PolarOH1(PolarVeritySense):
    """Connection wrapper for Polar OH1 optical heart rate sensors.

    OH1 uses the same BLE streaming implementation as Verity Sense, but the
    explicit profile keeps its identity distinct and allows OH1-specific
    defaults to be adjusted without affecting Verity Sense devices.
    """

    def __init__(self, device, **kwargs):
        super().__init__(device, **kwargs)
        self._ppg_default_rate = 55
        self._ppg_start_command = bytearray(
            [0x02, 0x01, 0x00, 0x01, 0x82, 0x00, 0x01, 0x01, 0x16, 0x00]
        )

    async def start_streams(self) -> None:
        """Start OH1 streams using the raw PPG control path from known-working examples."""
        features = await self._fetch_available_features()

        if self.callback:
            try:
                await self.polar_device.start_hr_stream(self._hr_handler)
                self._log("[DEBUG] HR stream started OK")
            except Exception as e:
                self._log(f"[DEBUG] HR stream failed: {e}")
                if self._strict_hr:
                    raise

        await self._start_pmd_stream(
            self.ecg_callback,
            PmdMeasurementType.ECG,
            "start_ecg_stream",
            self._ecg_handler,
            features,
            {"sample_rate": 130, "resolution": 14},
            "ECG",
        )

        await self._start_raw_ppg_stream(features)

        await self._start_pmd_stream(
            self.acc_callback,
            PmdMeasurementType.ACC,
            "start_acc_stream",
            self._acc_handler,
            features,
            {"sample_rate": 52, "resolution": 16, "range": 8, "channels": None},
            "ACC",
        )

        if self.ppi_callback and PmdMeasurementType.PPI in features:
            try:
                self._ppi_active = True
                await self.polar_device.start_ppi_stream(self._ppi_handler)
                self._log("[DEBUG] PPI stream started OK")
            except Exception:
                self._ppi_active = False
                self._log("[DEBUG] PPI stream failed:")
                if self.verbose:
                    import traceback

                    traceback.print_exc()

        await self._start_pmd_stream(
            self.gyro_callback,
            PmdMeasurementType.GYRO,
            "start_gyro_stream",
            self._gyro_handler,
            features,
            {"sample_rate": 52, "resolution": 16, "range": 2, "channels": 3},
            "GYRO",
        )

        await self._start_pmd_stream(
            self.mag_callback,
            PmdMeasurementType.MAG,
            "start_mag_stream",
            self._mag_handler,
            features,
            {"sample_rate": 20, "resolution": 16, "range": 50, "channels": 3},
            "MAG",
        )

    async def _start_raw_ppg_stream(self, features: list) -> None:
        """Start OH1 PPG using the raw command sequence from the working reference app."""
        if not self.ppg_callback:
            return
        if PmdMeasurementType.PPG not in features:
            self._log("[DEBUG] PPG skipped — not in available features")
            return

        self.polar_device._ppg_callback = self._ppg_handler
        await self.polar_device._client.write_gatt_char(
            PolarCharacteristic.PMD_CONTROL_POINT.value,
            self._ppg_start_command,
        )
        self._log("[DEBUG] PPG stream started OK")
