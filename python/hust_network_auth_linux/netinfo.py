"""网络信息与网卡自动检测。

优先通过 NetworkManager 的 ``nmcli`` 获取设备状态和连接配置名；没有
NetworkManager 时用 ``/sys/class/net`` 做最小兜底。这个模块不依赖
``ops``，以免与配置读取形成循环导入。
"""
from __future__ import annotations

import os
import subprocess


def _run(cmd: list[str], timeout: float = 8) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def nm_devices() -> dict[str, dict[str, str]]:
    """返回 ``{网卡名: {type, state, connection}}``。"""
    proc = _run(
        ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"]
    )
    if proc is None or proc.returncode != 0:
        return {}
    result: dict[str, dict[str, str]] = {}
    for line in proc.stdout.splitlines():
        parts = line.split(":")
        if len(parts) < 4:
            continue
        dev, typ, state = parts[0], parts[1], parts[2]
        connection = ":".join(parts[3:])
        if not dev:
            continue
        result[dev] = {"type": typ, "state": state, "connection": connection}
    return result


def nm_profiles(kind: str | None = None) -> list[str]:
    """返回 NetworkManager 连接配置名，可按类型过滤（如 ``802-11-wireless``）。"""
    proc = _run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"])
    if proc is None or proc.returncode != 0:
        return []
    names: list[str] = []
    for line in proc.stdout.splitlines():
        if ":" not in line:
            continue
        name, typ = line.rsplit(":", 1)
        if kind is None or typ == kind:
            names.append(name)
    return names


def _profile_ssid(name: str) -> str:
    proc = _run(["nmcli", "-g", "802-11-wireless.ssid", "connection", "show", name])
    if proc is None or proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _sysfs_devices() -> tuple[list[str], list[str]]:
    """没有 NetworkManager 时，从 sysfs 粗略区分有线网卡和无线网卡。"""
    wired: list[str] = []
    wifi: list[str] = []
    try:
        names = sorted(os.listdir("/sys/class/net"))
    except OSError:
        return wired, wifi
    for name in names:
        if name == "lo":
            continue
        base = os.path.join("/sys/class/net", name)
        if os.path.isdir(os.path.join(base, "wireless")):
            wifi.append(name)
            continue
        try:
            with open(os.path.join(base, "type"), encoding="ascii") as fh:
                if fh.read().strip() == "1":
                    wired.append(name)
        except OSError:
            continue
    return wired, wifi


def _state_rank(info: dict[str, str]) -> tuple[int, int]:
    state = info.get("state", "")
    order = {
        "connected": 0,
        "connecting": 1,
        "disconnected": 2,
        "unmanaged": 3,
        "unavailable": 4,
    }
    return (order.get(state, 5), 0 if info.get("connection") else 1)


def detect_interfaces() -> dict:
    """自动选择有线 / 无线网卡，并尽量匹配校园网 WLAN 连接配置名。

    选择顺序：NetworkManager 中已连接的设备优先，其次按连接状态排序；
    只有一块网卡时直接使用。WLAN 配置名只匹配名为/SSID 为
    ``HUST_WIRELESS`` 的 profile，避免误选当前手机热点。
    """
    devices = nm_devices()
    wired_candidates = [
        name for name, info in devices.items() if info.get("type") == "ethernet"
    ]
    wifi_candidates = [
        name for name, info in devices.items() if info.get("type") == "wifi"
    ]

    if not devices:
        wired_candidates, wifi_candidates = _sysfs_devices()

    wired = (
        min(wired_candidates, key=lambda n: _state_rank(devices.get(n, {})))
        if wired_candidates
        else ""
    )
    wifi = (
        min(wifi_candidates, key=lambda n: _state_rank(devices.get(n, {})))
        if wifi_candidates
        else ""
    )

    wifi_name = ""
    profiles = nm_profiles("802-11-wireless")
    if "HUST_WIRELESS" in profiles:
        wifi_name = "HUST_WIRELESS"
    else:
        for name in profiles:
            if _profile_ssid(name) == "HUST_WIRELESS":
                wifi_name = name
                break

    return {
        "ok": bool(wired or wifi),
        "wired_if": wired,
        "wifi_if": wifi,
        "wifi_name": wifi_name,
        "devices": devices,
        "profiles": profiles,
    }
