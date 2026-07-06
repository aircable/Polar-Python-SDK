from .h10 import PolarH10
from .oh1 import PolarOH1
from .verity_sense import PolarVeritySense
from .watch import PolarWatch


def create_polar_connector(device, **kwargs):
    """Factory function to instantiate the correct connection class based on the Polar device name."""
    name = getattr(device, "name", "") or ""
    name_lower = name.lower()

    if "oh1" in name_lower:
        return PolarOH1(device, **kwargs)
    if "sense" in name_lower:
        return PolarVeritySense(device, **kwargs)
    elif "h10" in name_lower:
        return PolarH10(device, **kwargs)
    else:
        return PolarWatch(device, **kwargs)


__all__ = [
    "PolarH10",
    "PolarOH1",
    "PolarVeritySense",
    "PolarWatch",
    "create_polar_connector",
]
