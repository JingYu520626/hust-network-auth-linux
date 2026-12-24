"""读写 /etc/hust-8021x.conf。

格式为简单的 shell 风格 ``KEY=VALUE``；未识别的新键会在改写时原样保留。
"""
from __future__ import annotations

import os
import shlex
import tempfile

from .netinfo import detect_interfaces

CONF_PATH = "/etc/hust-8021x.conf"
DEFAULT_CLIENT_DIR = "/usr/lib/hust-network-auth-linux/rjsupplicant"

DEFAULTS = {
    "RJ_USER": "",
    "RJ_PASS": "",
    "RJ_IFACE": "",
    "RJ_AUTH": "1",
    "RJ_DHCP": "1",
    "RJ_SERVICE": "internet",
    "RJ_SSID": "",
    "RJ_SAVE": "1",
    "RJ_DIR": DEFAULT_CLIENT_DIR,
    "WIRED_IF": "",
    "WIFI_IF": "",
    "WIFI_NAME": "",
}

# GUI 使用的字段名 → 配置文件键名
FIELD_MAP = {
    "username": "RJ_USER",
    "password": "RJ_PASS",
    "iface": "RJ_IFACE",
    "auth": "RJ_AUTH",
    "dhcp": "RJ_DHCP",
    "service": "RJ_SERVICE",
    "ssid": "RJ_SSID",
    "save": "RJ_SAVE",
    "client_dir": "RJ_DIR",
    "wired_if": "WIRED_IF",
    "wifi_if": "WIFI_IF",
    "wifi_name": "WIFI_NAME",
}

HEADER = """# HUST 802.1X 认证配置（root:root 600）
# 本文件由 hust-network-auth-linux 图形界面与 hust-netctl 共同维护。
# RJ_USER / RJ_PASS   学号与密码
# RJ_IFACE / RJ_AUTH / RJ_DHCP   对应 rjsupplicant 的 -n / -a / -d
# RJ_SERVICE / RJ_SSID / RJ_SAVE 对应 -s / -I / -S
# RJ_DIR   锐捷客户端目录（其中应有 x64/rjsupplicant）
# WIRED_IF / WIFI_IF / WIFI_NAME 有线网卡、无线网卡与 WLAN 配置名
"""


class Config(dict):
    """配置字典，带少量便捷属性。"""

    @property
    def user(self) -> str:
        return self.get("RJ_USER", "")

    @property
    def password(self) -> str:
        return self.get("RJ_PASS", "")

    @property
    def iface(self) -> str:
        return self.get("RJ_IFACE", "") or self.wired_if

    @property
    def auth(self) -> str:
        return self.get("RJ_AUTH", "1") or "1"

    @property
    def dhcp(self) -> str:
        return self.get("RJ_DHCP", "1") or "1"

    @property
    def service(self) -> str:
        return self.get("RJ_SERVICE", "")

    @property
    def ssid(self) -> str:
        return self.get("RJ_SSID", "")

    @property
    def save(self) -> str:
        return self.get("RJ_SAVE", "1") or "1"

    @property
    def client_dir(self) -> str:
        return self.get("RJ_DIR", "") or DEFAULT_CLIENT_DIR

    @property
    def x64_dir(self) -> str:
        return os.path.join(self.client_dir, "x64")

    @property
    def client_bin(self) -> str:
        return os.path.join(self.client_dir, "x64", "rjsupplicant")

    @property
    def client_installed(self) -> bool:
        return os.path.isfile(self.client_bin) and os.access(self.client_bin, os.X_OK)

    @property
    def run_log(self) -> str:
        return os.path.join(self.client_dir, "x64", "log", "run.log")

    @property
    def wired_if(self) -> str:
        return self.get("WIRED_IF", "") or self.get("RJ_IFACE", "") or "enp4s0"

    @property
    def wifi_if(self) -> str:
        return self.get("WIFI_IF", "") or "wlp5s0"

    @property
    def wifi_name(self) -> str:
        return self.get("WIFI_NAME", "") or "HUST_WIRELESS"

    def public(self) -> dict:
        """可安全发送给 GUI 的配置（不含密码）。"""
        return {
            "username": self.user,
            "has_password": bool(self.password),
            "iface": self.iface,
            "auth": self.auth,
            "dhcp": self.dhcp,
            "service": self.service,
            "ssid": self.ssid,
            "save": self.save,
            "client_dir": self.client_dir,
            "wired_if": self.wired_if,
            "wifi_if": self.wifi_if,
            "wifi_name": self.wifi_name,
        }

    def apply(self, payload: dict) -> None:
        """应用 GUI 传来的字段；空密码表示保持原密码。"""
        for field, key in FIELD_MAP.items():
            if field not in payload or payload[field] is None:
                continue
            value = str(payload[field])
            if field == "password" and value == "":
                continue
            self[key] = value
        # 只改了认证网卡但没给 WIRED_IF 时，同步有线网卡
        if "iface" in payload and "wired_if" not in payload:
            self["WIRED_IF"] = self.iface
        # 认证网卡跟随认证方式：有线认证用 WIRED_IF，无线认证用 WIFI_IF
        if "iface" not in payload and any(
            key in payload for key in ("wired_if", "wifi_if", "auth")
        ):
            self["RJ_IFACE"] = self.wired_if if self.auth == "1" else self.wifi_if


def _parse_value(raw: str) -> str:
    raw = raw.strip()
    if not raw:
        return ""
    if raw[0] in ("'", '"'):
        try:
            parts = shlex.split(raw)
            return parts[0] if parts else ""
        except ValueError:
            return raw.strip("'\"")
    # 未加引号：只去掉行尾注释
    if " #" in raw:
        raw = raw.split(" #", 1)[0].rstrip()
    return raw


def load_config(path: str = CONF_PATH) -> Config:
    cfg = Config(DEFAULTS)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                if stripped.startswith("export "):
                    stripped = stripped[7:].lstrip()
                if "=" not in stripped:
                    continue
                key, value = stripped.split("=", 1)
                key = key.strip()
                if not key or not all(c.isalnum() or c == "_" for c in key):
                    continue
                cfg[key] = _parse_value(value)
    except FileNotFoundError:
        pass

    # 网卡名因机器而异。配置为空（或旧配置里写死的默认网卡在当前机器
    # 不存在）时自动检测；检测失败才回退到兼容旧版的默认值。
    try:
        detected = detect_interfaces()
    except Exception:  # noqa: BLE001 - 检测失败不应阻断配置读取
        detected = {}
    devices = detected.get("devices") or {}
    profiles = detected.get("profiles") or []
    wired = (cfg.get("WIRED_IF", "") or "").strip()
    if not wired and cfg.get("RJ_IFACE"):
        wired = cfg["RJ_IFACE"].strip()
    if not wired or (devices and wired not in devices):
        wired = detected.get("wired_if") or wired
    cfg["WIRED_IF"] = wired or "enp4s0"

    wifi = (cfg.get("WIFI_IF", "") or "").strip()
    if not wifi or (devices and wifi not in devices):
        wifi = detected.get("wifi_if") or wifi
    cfg["WIFI_IF"] = wifi or "wlp5s0"

    wifi_name = (cfg.get("WIFI_NAME", "") or "").strip()
    if not wifi_name:
        wifi_name = detected.get("wifi_name") or "HUST_WIRELESS"
    elif wifi_name == "HUST_WIRELESS" and profiles and wifi_name not in profiles:
        wifi_name = detected.get("wifi_name") or wifi_name
    cfg["WIFI_NAME"] = wifi_name

    if not cfg.get("RJ_IFACE") or (devices and cfg.get("RJ_IFACE") not in devices):
        cfg["RJ_IFACE"] = cfg["WIRED_IF"] if cfg.auth == "1" else cfg["WIFI_IF"]
    return cfg


def save_config(cfg: Config, path: str = CONF_PATH) -> None:
    """原子写入配置，权限固定为 0600。"""
    ordered = [k for k in DEFAULTS if k in cfg]
    extra = [k for k in cfg if k not in DEFAULTS]
    lines = [HEADER.rstrip(), ""]
    for key in ordered + extra:
        value = str(cfg[key])
        if value == "":
            rendered = "''"
        else:
            rendered = shlex.quote(value)
        lines.append(f"{key}={rendered}")
    data = "\n".join(lines) + "\n"

    directory = os.path.dirname(path) or "/etc"
    fd, tmp = tempfile.mkstemp(prefix=".hust-8021x.conf.", dir=directory)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        if os.geteuid() == 0:
            os.chown(path, 0, 0)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
