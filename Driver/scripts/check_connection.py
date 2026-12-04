"""Read-only CP2112 USB/HID check; never changes GPIO or sends I2C traffic.

Run with the project's .venv\\Scripts\\python.exe. No package installation
is needed beyond hidapi: this script loads the adjacent src directory.
"""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cp2112 import CP2112  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", help="check only this USB serial number")
    args = parser.parse_args()
    try:
        import hid
    except ImportError:
        parser.exit(2, "hidapi is missing. Use .venv\\Scripts\\python.exe or install hidapi.\n")

    result = {"checked_at_utc": datetime.now(timezone.utc).isoformat(),
              "read_only": True, "devices": []}
    devices = hid.enumerate(CP2112.VENDOR_ID, CP2112.PRODUCT_ID)
    if args.serial:
        devices = [d for d in devices if d.get("serial_number") == args.serial]
    if not devices:
        result["error"] = "No matching CP2112 detected"
        print(json.dumps(result, indent=2))
        return 1

    passed = True
    for device in devices:
        entry = {"vendor_id": f"0x{device['vendor_id']:04X}",
                 "product_id": f"0x{device['product_id']:04X}",
                 "serial_number": device.get("serial_number"),
                 "manufacturer": device.get("manufacturer_string"),
                 "product": device.get("product_string")}
        result["devices"].append(entry)
        try:
            with CP2112.open(path=device["path"]) as bridge:
                part, version = bridge.version
                if part != 0x0C:
                    raise RuntimeError(f"Unexpected device part number 0x{part:02X}")
                direction, push_pull, special, divider = bridge.get_gpio_config()
                entry.update({
                    "part_number": f"0x{part:02X}", "device_version": version,
                    "smbus": asdict(bridge.get_smbus_config()),
                    "gpio": {"direction_mask": f"0x{direction:02X}",
                             "push_pull_mask": f"0x{push_pull:02X}",
                             "special_function_mask": f"0x{special:02X}",
                             "clock_divider": divider,
                             "pin_values": f"0x{bridge.read_gpio():02X}"},
                    "connection": "PASS"})
        except (OSError, RuntimeError) as exc:
            entry.update({"connection": "FAIL", "error": str(exc)})
            passed = False
    print(json.dumps(result, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
