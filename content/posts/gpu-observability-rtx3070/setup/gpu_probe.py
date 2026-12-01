#!/usr/bin/env python3
"""One line per interval of NVML readings for a single GPU.

pip install nvidia-ml-py
python gpu_probe.py [interval_seconds]
"""
import sys
import time

import pynvml as nv

# Bit values from nvml.h (nvmlClocksEventReason*).
REASONS = {
    0x001: "idle", 0x002: "app_clocks", 0x004: "sw_power_cap",
    0x008: "hw_slowdown", 0x010: "sync_boost", 0x020: "sw_thermal",
    0x040: "hw_thermal", 0x080: "hw_power_brake", 0x100: "display_clk",
    0x200: "board_limit", 0x400: "reliability",
}


def decode(mask):
    names = [n for bit, n in REASONS.items() if mask & bit]
    return "+".join(names) if names else "none"


def get(fn, *args, default=None):
    """Return fn(*args), or default when this GPU or driver lacks the call."""
    try:
        return fn(*args)
    except nv.NVMLError:
        return default


def main():
    sys.stdout.reconfigure(line_buffering=True)
    interval = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0
    nv.nvmlInit()
    h = nv.nvmlDeviceGetHandleByIndex(0)
    reasons = getattr(nv, "nvmlDeviceGetCurrentClocksEventReasons", None) \
        or nv.nvmlDeviceGetCurrentClocksThrottleReasons

    print("gpu:", nv.nvmlDeviceGetName(h), "| driver:", nv.nvmlSystemGetDriverVersion())
    print("power limit W:", nv.nvmlDeviceGetEnforcedPowerLimit(h) / 1000,
          "| max sm MHz:", nv.nvmlDeviceGetMaxClockInfo(h, nv.NVML_CLOCK_SM),
          "| slowdown C:", get(nv.nvmlDeviceGetTemperatureThreshold, h,
                               nv.NVML_TEMPERATURE_THRESHOLD_SLOWDOWN))
    ecc = get(nv.nvmlDeviceGetEccMode, h, default=None)
    print("ecc mode:", "unsupported on this GPU" if ecc is None else ecc)

    header = ("time      util% mem% smMHz memMHz  powerW  tC fan%  vramMiB  "
              "gen x  rxMB/s txMB/s enc% dec%  reasons")
    n = 0
    while True:
        if n % 20 == 0:
            print(header)
        n += 1
        u = nv.nvmlDeviceGetUtilizationRates(h)
        mem = nv.nvmlDeviceGetMemoryInfo(h)
        enc = get(nv.nvmlDeviceGetEncoderUtilization, h, default=(0, 0))[0]
        dec = get(nv.nvmlDeviceGetDecoderUtilization, h, default=(0, 0))[0]
        rx = get(nv.nvmlDeviceGetPcieThroughput, h, nv.NVML_PCIE_UTIL_RX_BYTES, default=0)
        tx = get(nv.nvmlDeviceGetPcieThroughput, h, nv.NVML_PCIE_UTIL_TX_BYTES, default=0)
        print(f"{time.strftime('%H:%M:%S')}  {u.gpu:4d} {u.memory:4d} "
              f"{nv.nvmlDeviceGetClockInfo(h, nv.NVML_CLOCK_SM):5d} "
              f"{nv.nvmlDeviceGetClockInfo(h, nv.NVML_CLOCK_MEM):6d} "
              f"{nv.nvmlDeviceGetPowerUsage(h) / 1000:7.1f} "
              f"{nv.nvmlDeviceGetTemperature(h, nv.NVML_TEMPERATURE_GPU):3d} "
              f"{get(nv.nvmlDeviceGetFanSpeed, h, default=0):4d} "
              f"{mem.used // 2**20:8d}  "
              f"{nv.nvmlDeviceGetCurrPcieLinkGeneration(h)} "
              f"{nv.nvmlDeviceGetCurrPcieLinkWidth(h):2d} "
              f"{rx / 1000:7.0f} {tx / 1000:6.0f} {enc:4d} {dec:4d}  "
              f"{decode(reasons(h))}")
        time.sleep(interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
