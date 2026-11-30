"""Find the contracts and UI bundled with this checkout or installed distribution."""
from pathlib import Path
import sysconfig


def resource_root() -> Path:
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "contracts" / "CONTRACT_LOCK.json").is_file():
        return checkout
    return Path(sysconfig.get_path("data")) / "share" / "infrared-platfrom"
