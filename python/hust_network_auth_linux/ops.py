"""特权操作：NetworkManager、systemd 与 rjsupplicant 的封装。

GUI 通过 ``--helper`` 调用本模块；systemd 服务通过 ``--service`` 调用；
命令行 ``hust-netctl`` 通过 ``--netctl`` 调用。所有函数假定以 root 运行。
"""
from __future__ import annotations

import os
import pathlib
import re
import signal
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import http.client
import urllib.error
import urllib.request
import zipfile
from datetime import datetime

from .config import CONF_PATH, Config, load_config

SERVICE = "hust-8021x.service"
AUTHLOG = "/var/log/hust-8021x.log"
NETCTL_LOG = "/var/log/hust-netctl.log"
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
CLIENT_ZIP_URL = "https://ncc.hust.edu.cn/download/linux_v1.32.zip"
CLIENT_ZIP_FILENAME = "linux_v1.32.zip"
CLIENT_DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://ncc.hust.edu.cn/",
    "Accept": "*/*",
}
MAX_CLIENT_ZIP_BYTES = 32 * 1024 * 1024
MAX_EXTRACTED_BYTES = 64 * 1024 * 1024
FORBIDDEN_CLIENT_TARGETS = frozenset(
    {
        "/",
        "/bin",
        "/boot",
        "/etc",
        "/home",
        "/lib",
        "/lib64",
        "/opt",
        "/root",
        "/run",
        "/sbin",
        "/srv",
        "/sys",
        "/tmp",
        "/usr",
        "/usr/bin",
        "/usr/lib",
        "/usr/lib64",
        "/usr/local",
        "/usr/sbin",
        "/usr/share",
        "/var",
        "/var/lib",
    }
)
PROXY_VARS = (
    "http_proxy",
    "https_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "all_proxy",
    "ALL_PROXY",
    "ftp_proxy",
    "FTP_PROXY",
)
FAILURE_KEYS = ("非认证时段", "不在认证时段", "密码错误", "用户不存在", "无此用户", "不在服务")
STATE_TEXT = {
    "connected": "已连接",
    "disconnected": "未连接",
    "unavailable": "不可用",
    "connecting": "连接中…",
    "deactivating": "断开中…",
    "disconnected (externally)": "未托管（外部管理）",
    "unmanaged": "未托管",
    "unknown": "未知",
}


class OpsError(RuntimeError):
    """可以直接展示给用户的操作错误。"""


class AuthFailure(RuntimeError):
    """认证流程失败（区别于环境/参数错误）。"""


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _env(lc_all: bool = True) -> dict:
    env = dict(os.environ)
    env["PATH"] = SAFE_PATH
    for key in PROXY_VARS:
        env.pop(key, None)
    if lc_all:
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
    return env


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def run(args: list[str], timeout: float = 15, cwd: str | None = None,
        lc_all: bool = True) -> subprocess.CompletedProcess:
    """运行外部命令，绝不抛异常（超时记 rc=124，找不到命令记 rc=127）。"""
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            cwd=cwd,
            env=_env(lc_all),
        )
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            args, 124, _as_text(exc.stdout), _as_text(exc.stderr) + "\n超时"
        )
    except OSError as exc:
        return subprocess.CompletedProcess(args, 126, "", str(exc))


def _append_log(path: str, message: str) -> None:
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{now()} {message}\n")
    except OSError:
        pass


def log_auth(message: str) -> None:
    _append_log(AUTHLOG, f"[hust-network-auth-linux] {message}")


def log_netctl(message: str) -> None:
    _append_log(NETCTL_LOG, f"[hust-netctl] {message}")


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _new_text(path: str, offset: int) -> str:
    try:
        with open(path, "rb") as fh:
            fh.seek(offset)
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _tail_lines(path: str, count: int) -> list[str]:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - count * 400))
            data = fh.read().decode("utf-8", "replace")
    except OSError:
        return []
    lines = data.splitlines()
    return lines[-count:]


def clean_lines(text: str) -> list[str]:
    return [
        line
        for line in text.splitlines()
        if line.strip() and not line.startswith("sysctl: write error")
    ]


def _has_success(text: str) -> bool:
    for line in text.splitlines():
        if "认证成功" in line and "未认证成功" not in line and "未看到认证成功" not in line:
            return True
    return False


def _failure_from_text(text: str) -> str:
    lines = clean_lines(text)
    for line in reversed(lines):
        if any(key in line for key in ("失败原因", "认证失败", "非认证时段", "密码错误", "用户不存在", "无此用户")):
            return line.strip()
    for line in reversed(lines):
        if "失败" in line or "错误" in line:
            return line.strip()
    return ""


def client_last_error(cfg: Config) -> str:
    return _failure_from_text("\n".join(_tail_lines(cfg.run_log, 80)))


# ---------------------------------------------------------------------------
# NetworkManager 辅助
# ---------------------------------------------------------------------------


def _nm_devices() -> dict:
    result: dict = {}
    proc = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"], timeout=8)
    for line in proc.stdout.splitlines():
        parts = line.split(":")
        if len(parts) < 4:
            continue
        dev, typ, state = parts[0], parts[1], parts[2]
        connection = ":".join(parts[3:])
        result[dev] = {"type": typ, "state": state, "connection": connection}
    return result


def _dev_state(iface: str) -> str:
    return _nm_devices().get(iface, {}).get("state", "unknown")


def _ip4(iface: str) -> str:
    proc = run(["ip", "-4", "-o", "addr", "show", "dev", iface], timeout=5)
    match = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", proc.stdout)
    return match.group(1) if match else ""


def _carrier(iface: str) -> bool:
    proc = run(["ip", "-o", "link", "show", "dev", iface], timeout=5)
    return "LOWER_UP" in proc.stdout


def _default_route_dev() -> str:
    proc = run(["ip", "route", "show", "default"], timeout=5)
    match = re.search(r"\bdev (\S+)", proc.stdout)
    return match.group(1) if match else ""


def _profiles(kind: str | None = None) -> list[str]:
    proc = run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"], timeout=8)
    names: list[str] = []
    for line in proc.stdout.splitlines():
        if ":" not in line:
            continue
        name, typ = line.rsplit(":", 1)
        if kind is None or typ == kind:
            names.append(name)
    return names


def wifi_profile(cfg: Config) -> str:
    names = _profiles("802-11-wireless")
    if cfg.wifi_name in names:
        return cfg.wifi_name
    return names[0] if names else ""


def wired_profile(cfg: Config) -> str:
    names = _profiles("802-3-ethernet")
    if not names:
        return ""
    info = _nm_devices().get(cfg.wired_if)
    if info and info.get("connection") in names:
        return info["connection"]
    for name in names:
        proc = run(
            ["nmcli", "-g", "connection.interface-name", "connection", "show", name],
            timeout=5,
        )
        if proc.stdout.strip() == cfg.wired_if:
            return name
    return names[0]


def _modify_autoconnect(profile: str, enabled: bool) -> subprocess.CompletedProcess:
    return run(
        ["nmcli", "connection", "modify", profile, "connection.autoconnect", "yes" if enabled else "no"],
        timeout=10,
    )


def nm_ready() -> bool:
    run(["systemctl", "start", "NetworkManager"], timeout=15)
    for _ in range(20):
        if run(["nmcli", "-t", "general", "status"], timeout=5).returncode == 0:
            return True
        time.sleep(0.5)
    return False


def _wait_carrier(iface: str, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if _carrier(iface):
            return True
        time.sleep(1)
    return _carrier(iface)


def _wait_ip4(iface: str, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if _ip4(iface):
            return True
        time.sleep(1)
    return bool(_ip4(iface))


def _online() -> bool:
    proc = run(["curl", "-fsS", "-m", "6", "-o", "/dev/null", "https://www.baidu.com"],
               timeout=10, lc_all=False)
    return proc.returncode == 0


def _pgrep_client() -> bool:
    return run(["pgrep", "-x", "rjsupplicant"], timeout=5).returncode == 0


def _kill_client() -> None:
    if not _pgrep_client():
        return
    for sig in ("TERM", "KILL"):
        run(["pkill", "-x", f"-{sig}", "rjsupplicant"], timeout=5)
        for _ in range(10):
            if not _pgrep_client():
                return
            time.sleep(0.2)


def _svc_show() -> dict:
    proc = run(
        ["systemctl", "show", "-p", "ActiveState", "-p", "UnitFileState",
         "-p", "SubState", "-p", "MainPID", SERVICE],
        timeout=8,
    )
    info: dict = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            info[key] = value
    return info


def client_args(cfg: Config) -> list[str]:
    args = [
        cfg.client_bin,
        "-a", cfg.auth,
        "-d", cfg.dhcp,
        "-n", cfg.iface,
        "-u", cfg.user,
        "-p", cfg.password,
        "-S", cfg.save,
    ]
    if cfg.service:
        args += ["-s", cfg.service]
    if cfg.ssid and cfg.auth == "0":
        args += ["-I", cfg.ssid]
    return args


# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------


def get_logs() -> str:
    auth = [line for line in _tail_lines(AUTHLOG, 80) if not line.startswith("sysctl: write error")]
    net = [line for line in _tail_lines(NETCTL_LOG, 40) if not line.startswith("sysctl: write error")]
    parts: list[str] = []
    if auth:
        parts.append("── 认证日志 · /var/log/hust-8021x.log ──\n" + "\n".join(auth))
    if net:
        parts.append("── 切换日志 · /var/log/hust-netctl.log ──\n" + "\n".join(net))
    return "\n\n".join(parts) if parts else "（暂无日志）"


def _last_auth_line() -> str:
    fallback = ""
    for line in reversed(_tail_lines(AUTHLOG, 120)):
        if not line.strip() or line.startswith("sysctl:"):
            continue
        if not fallback:
            fallback = line.strip()
        if any(key in line for key in ("认证成功", "认证失败", "未认证成功", "非认证时段")):
            return line.strip()
    return fallback


def get_status() -> dict:
    cfg = load_config()
    svc = _svc_show()
    devs = _nm_devices()

    def device_info(name: str) -> dict:
        info = devs.get(name, {})
        return {
            "device": name,
            "present": name in devs,
            "type": info.get("type", ""),
            "state": info.get("state", "unknown"),
            "connection": info.get("connection", ""),
            "ip": _ip4(name),
            "carrier": _carrier(name),
        }

    devices = [name for name, info in devs.items() if info.get("type") in ("ethernet", "wifi")]
    return {
        "ok": True,
        "config": cfg.public(),
        "service": {
            "active": svc.get("ActiveState", "unknown"),
            "enabled": svc.get("UnitFileState", "unknown"),
            "sub": svc.get("SubState", "unknown"),
            "installed": os.path.exists(f"/usr/lib/systemd/system/{SERVICE}")
            or os.path.exists(f"/etc/systemd/system/{SERVICE}"),
        },
        "wired": device_info(cfg.wired_if),
        "wifi": device_info(cfg.wifi_if),
        "client_running": _pgrep_client(),
        "client_installed": cfg.client_installed,
        "default_route": _default_route_dev(),
        "last_auth": _last_auth_line(),
        "devices": devices,
        "config_exists": os.path.exists(CONF_PATH),
        "logs": get_logs(),
        "time": now(),
    }


# ---------------------------------------------------------------------------
# 关闭有线 / 恢复 WLAN
# ---------------------------------------------------------------------------


def do_off(cfg: Config, disable: bool = False) -> dict:
    steps: list[str] = []

    def step(message: str) -> None:
        steps.append(message)
        log_netctl(message)

    step("停止校园网认证，切回 WLAN")
    run(["systemctl", "stop", SERVICE], timeout=15)
    if disable:
        run(["systemctl", "disable", SERVICE], timeout=15)
    _kill_client()
    if not nm_ready():
        step("错误：NetworkManager 无法启动")
        return {"ok": False, "steps": steps, "message": "WLAN 切换失败：NetworkManager 无法启动"}

    profile = wired_profile(cfg)
    if profile and _modify_autoconnect(profile, False).returncode != 0:
        step(f"警告：无法关闭「{profile}」的自动连接")

    if _dev_state(cfg.wired_if) == "connected":
        run(["nmcli", "device", "disconnect", cfg.wired_if], timeout=15)
        step(f"已断开有线 {cfg.wired_if}")
    for _ in range(10):
        if not _ip4(cfg.wired_if):
            break
        time.sleep(1)

    run(["nmcli", "radio", "wifi", "on"], timeout=10)
    if _dev_state(cfg.wifi_if) != "connected":
        profile = wifi_profile(cfg)
        if profile:
            run(["nmcli", "connection", "up", profile], timeout=20)
    if not _wait_ip4(cfg.wifi_if, 30):
        step("错误：WLAN 未拿到 IPv4 地址")
        return {"ok": False, "steps": steps, "message": "WLAN 未拿到 IPv4 地址"}
    wifi_ip = _ip4(cfg.wifi_if)
    step(f"WLAN 已连接：{wifi_ip}")

    for _ in range(10):
        if _default_route_dev() == cfg.wifi_if:
            break
        time.sleep(1)
    if _default_route_dev() == cfg.wifi_if:
        step(f"默认路由已切到 {cfg.wifi_if}")
    else:
        step(f"警告：默认路由尚未切到 {cfg.wifi_if}")

    if _online():
        step("联网自检通过（已切回 WLAN）")
    else:
        step("警告：联网自检未通过")

    if disable:
        step("完成：校园网已关闭，开机也不会自动认证")
    else:
        step("完成：已关闭有线并切换到 WLAN")
    return {"ok": True, "steps": steps, "message": "已切换到 WLAN", "wifi_ip": wifi_ip}


# ---------------------------------------------------------------------------
# 有线认证流程
# ---------------------------------------------------------------------------


def _new_auth_text(offset: int) -> str:
    return _new_text(AUTHLOG, offset)


def auth_flow(cfg: Config, enable_service: bool = False, fallback: bool = True,
              disable_on_fallback: bool = False) -> dict:
    steps: list[str] = []

    def step(message: str) -> None:
        steps.append(message)
        log_netctl(message)

    log_netctl("开始认证流程")
    result = {"ok": False, "steps": steps, "message": ""}

    try:
        if not cfg.user or not cfg.password:
            raise OpsError("未配置学号或密码")
        if not cfg.client_installed:
            step("未找到锐捷客户端，正在自动下载安装…")
            install_client(cfg)
        if not nm_ready():
            raise OpsError("NetworkManager 无法启动")

        if cfg.auth == "1":
            profile = wired_profile(cfg)
            if not profile:
                raise OpsError("找不到有线连接配置")
            if _modify_autoconnect(profile, True).returncode != 0:
                step("警告：无法恢复有线自动连接")
            if enable_service and run(["systemctl", "enable", SERVICE], timeout=10).returncode != 0:
                step("警告：无法设置开机自启")
            if _dev_state(cfg.wired_if) != "connected":
                proc = run(["nmcli", "device", "connect", cfg.wired_if], timeout=20)
                if proc.returncode != 0:
                    run(["nmcli", "connection", "up", profile], timeout=20)
            if not _wait_carrier(cfg.wired_if, 15):
                raise AuthFailure("网线未插好或无载波")
        elif enable_service:
            run(["systemctl", "enable", SERVICE], timeout=10)

        before = _size(AUTHLOG)
        proc = run(["systemctl", "restart", SERVICE], timeout=15)
        if proc.returncode != 0:
            raise AuthFailure("认证服务启动失败")
        step("等待认证结果（最多 90 秒）…")

        deadline = time.monotonic() + 90
        ok = False
        while time.monotonic() < deadline:
            time.sleep(2)
            new = _new_auth_text(before)
            if _has_success(new):
                ok = True
                break
            if "未认证成功" in new:
                break
            if _svc_show().get("ActiveState") != "active":
                # 服务立即退出：配置错误或客户端无法启动
                time.sleep(0.5)
                break

        if not ok:
            reason = ""
            new = _new_auth_text(before)
            for line in reversed(clean_lines(new)):
                if "未认证成功：" in line:
                    reason = line.split("未认证成功：", 1)[1].strip()
                    break
            if not reason:
                reason = client_last_error(cfg) or "可能不在认证时段"
            raise AuthFailure(reason)

        run(["systemctl", "start", "NetworkManager"], timeout=15)
        if cfg.auth == "1":
            ip = ""
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                ip = _ip4(cfg.wired_if)
                if ip:
                    break
                time.sleep(1)
            if ip:
                step(f"认证成功：有线 {cfg.wired_if} 获取到 {ip}")
            else:
                step("认证成功，但有线暂未获取到 IPv4 地址")
                ip = ""
        else:
            ip = _ip4(cfg.iface)
            step(f"认证成功：{cfg.iface} {ip}".rstrip())
        time.sleep(0.5)
        if _online():
            step("联网自检通过（走校园网）")
        else:
            step("警告：联网自检未通过")
        result["ok"] = True
        result["message"] = "认证成功"
        result["ip"] = ip
        log_netctl("认证成功")
        return result

    except (OpsError, AuthFailure) as exc:
        reason = str(exc)
        step(f"认证未成功：{reason}")
        run(["systemctl", "stop", SERVICE], timeout=15)
        if fallback:
            step("自动切回 WLAN")
            off = do_off(cfg, disable=disable_on_fallback)
            steps.extend(off["steps"])
            result["wifi_ip"] = off.get("wifi_ip")
            if off.get("ok"):
                result["message"] = f"认证未成功：{reason}。已切回 WLAN。"
            else:
                detail = off.get("message") or "未知原因"
                result["message"] = f"认证未成功：{reason}。切回 WLAN 失败：{detail}"
        else:
            result["message"] = f"认证未成功：{reason}。"
        result["reason"] = reason
        return result
    except Exception as exc:  # 防御：保证 GUI 总能收到 JSON
        step(f"错误：{exc}")
        run(["systemctl", "stop", SERVICE], timeout=15)
        result["error"] = str(exc)
        result["message"] = f"认证失败：{exc}"
        if fallback:
            off = do_off(cfg, disable=disable_on_fallback)
            steps.extend(off["steps"])
        return result


# ---------------------------------------------------------------------------
# 开机自动认证开关
# ---------------------------------------------------------------------------


def autostart(cfg: Config, enabled: bool) -> dict:
    steps: list[str] = []

    def step(message: str) -> None:
        steps.append(message)
        log_netctl(message)

    try:
        if enabled:
            if not nm_ready():
                raise OpsError("NetworkManager 无法启动")
            profile = wired_profile(cfg)
            if profile and _modify_autoconnect(profile, True).returncode != 0:
                step("警告：无法恢复有线自动连接")
            proc = run(["systemctl", "enable", SERVICE], timeout=15)
            if proc.returncode != 0:
                raise OpsError("无法启用 hust-8021x.service")
            step("已启用开机自动认证")
            wlan_mode = (
                _dev_state(cfg.wifi_if) == "connected"
                and _dev_state(cfg.wired_if) != "connected"
            )
            if wlan_mode:
                step("当前使用 WLAN；开机时会自动切回有线认证")
            else:
                if _svc_show().get("ActiveState") != "active":
                    if run(["systemctl", "start", SERVICE], timeout=15).returncode != 0:
                        step("警告：开机自启已启用，但认证服务未能立即启动")
                    else:
                        step("已启动认证服务，正在尝试认证")
            return {"ok": True, "steps": steps, "message": "已启用开机自动认证"}
        else:
            proc = run(["systemctl", "disable", SERVICE], timeout=15)
            if proc.returncode != 0:
                raise OpsError("无法关闭 hust-8021x.service 开机自启")
            step("已关闭开机自动认证（当前正在运行的认证不受影响）")
            return {"ok": True, "steps": steps, "message": "已关闭开机自动认证"}
    except OpsError as exc:
        step(f"失败：{exc}")
        return {"ok": False, "steps": steps, "message": str(exc), "error": str(exc)}


# ---------------------------------------------------------------------------
# 客户端辅助命令 -q / -l / -w
# ---------------------------------------------------------------------------


def _download_client_zip(url: str, dest: str) -> int:
    """下载官方锐捷客户端压缩包；返回字节数。"""
    request = urllib.request.Request(url, headers=CLIENT_DOWNLOAD_HEADERS)
    total = 0
    got = 0
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            total = int(response.headers.get("Content-Length") or 0)
            if total > MAX_CLIENT_ZIP_BYTES:
                raise OpsError(f"锐捷客户端压缩包过大（{total} 字节）")
            with open(dest, "wb") as handle:
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > MAX_CLIENT_ZIP_BYTES:
                        raise OpsError("锐捷客户端压缩包超过大小限制")
                    handle.write(chunk)
    except OpsError:
        raise
    except urllib.error.HTTPError as exc:
        code = exc.code
        if code in (404, 410):
            raise OpsError(f"下载链接已失效（HTTP {code}），请检查学校官方下载地址") from exc
        if code in (401, 403):
            raise OpsError(
                f"下载被服务器拒绝（HTTP {code}），链接可能已失效或需要从校内网络访问"
            ) from exc
        if 500 <= code < 600:
            raise OpsError(f"学校下载服务器暂时故障（HTTP {code}），请稍后重试") from exc
        raise OpsError(f"服务器无法提供客户端下载（HTTP {code}），请稍后重试") from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, socket.gaierror):
            raise OpsError("网络连接失败：无法解析下载服务器域名，请检查网络与 DNS 设置") from exc
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise OpsError("连接下载服务器超时，请检查网络后重试") from exc
        if isinstance(reason, ConnectionRefusedError):
            raise OpsError("下载服务器拒绝连接，请稍后重试") from exc
        if isinstance(reason, ssl.SSLError):
            raise OpsError("安全连接（HTTPS）失败，请检查系统时间或网络证书设置") from exc
        raise OpsError(f"网络连接失败：{reason}") from exc
    except (socket.timeout, TimeoutError) as exc:
        raise OpsError("下载超时：服务器长时间没有响应，请检查网络后重试") from exc
    except ssl.SSLError as exc:
        raise OpsError("安全连接（HTTPS）失败，请检查系统时间或网络证书设置") from exc
    except http.client.IncompleteRead as exc:
        received = len(exc.partial) if exc.partial else 0
        raise OpsError(
            f"下载中断：服务器提前关闭了连接（已接收 {received} 字节）"
        ) from exc
    except (http.client.HTTPException, ConnectionError) as exc:
        raise OpsError(f"下载中断：与服务器的连接异常（{exc}）") from exc
    except OSError as exc:
        raise OpsError(f"下载失败：读取或保存客户端压缩包时出错（{exc}）") from exc
    except Exception as exc:  # noqa: BLE001 - 兜底避免 GUI 只能看到 traceback
        raise OpsError(f"下载锐捷客户端时发生未知错误：{exc}") from exc
    if got == 0:
        raise OpsError("下载锐捷客户端失败：服务器返回空内容")
    if total and got != total:
        raise OpsError(
            f"下载中断：数据不完整（期望 {total} 字节，实际 {got} 字节）"
        )
    return got


def _extract_client_zip(zip_path: str, extract_dir: str) -> str:
    """安全解压官方压缩包，返回包含 x64/rjsupplicant 的根目录。"""
    if not zipfile.is_zipfile(zip_path):
        raise OpsError(
            "下载到的不是有效的 ZIP 压缩包，可能下载链接已失效或服务器返回了错误页面"
        )
    total = 0
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                normalized = info.filename.replace("\\", "/")
                pure = pathlib.PurePosixPath(normalized)
                if pure.is_absolute() or ".." in pure.parts:
                    raise OpsError(f"压缩包包含非法路径：{info.filename}")
                total += info.file_size
                if total > MAX_EXTRACTED_BYTES:
                    raise OpsError("锐捷客户端解压后体积超过限制")
            archive.extractall(extract_dir)
    except zipfile.BadZipFile as exc:
        raise OpsError(f"锐捷客户端压缩包损坏：{exc}") from exc

    for dirpath, _dirnames, filenames in os.walk(extract_dir):
        if os.path.basename(dirpath) != "x64" or "rjsupplicant" not in filenames:
            continue
        root = os.path.dirname(dirpath)
        for walk_root, _walk_dirs, walk_files in os.walk(root):
            os.chmod(walk_root, 0o755)
            for filename in walk_files:
                path = os.path.join(walk_root, filename)
                executable = filename == "rjsupplicant" or filename.endswith(".sh")
                os.chmod(path, 0o755 if executable else 0o644)
        return root
    raise OpsError("压缩包中找不到 x64/rjsupplicant")


def install_client(cfg: Config) -> dict:
    """从学校官方地址下载并安装锐捷客户端到 ``cfg.client_dir``。"""
    steps: list[str] = []

    def step(message: str) -> None:
        steps.append(message)
        log_netctl(message)

    if cfg.client_installed:
        return {
            "ok": True,
            "installed": True,
            "steps": [],
            "message": f"锐捷客户端已安装：{cfg.client_bin}",
        }

    target = os.path.abspath(cfg.client_dir)
    if (
        target in FORBIDDEN_CLIENT_TARGETS
        or len(pathlib.PurePosixPath(target).parts) < 3
    ):
        raise OpsError(f"不安全的客户端安装目录：{target}")
    parent = os.path.dirname(target)
    try:
        os.makedirs(parent, exist_ok=True)
    except OSError as exc:
        raise OpsError(f"无法创建客户端安装目录 {parent}：{exc}") from exc

    step(f"未找到锐捷客户端，正在从 {CLIENT_ZIP_URL} 下载…")
    size = 0
    try:
        with tempfile.TemporaryDirectory(prefix=".hust-client-", dir=parent) as temp:
            zip_path = os.path.join(temp, CLIENT_ZIP_FILENAME)
            size = _download_client_zip(CLIENT_ZIP_URL, zip_path)
            step(f"下载完成（{size // 1024} KiB），正在解压…")
            extract_dir = os.path.join(temp, "extract")
            os.makedirs(extract_dir)
            root = _extract_client_zip(zip_path, extract_dir)
            if os.path.lexists(target):
                if not os.path.isdir(target) or os.path.islink(target):
                    raise OpsError(f"客户端安装路径已存在且不是目录：{target}")
                # 目标是已存在目录（例如上次安装不完整）时合并写入，不删除目录中其他文件。
                shutil.copytree(root, target, dirs_exist_ok=True)
            else:
                os.replace(root, target)
    except OSError as exc:
        raise OpsError(f"安装锐捷客户端失败：{exc}") from exc

    if not cfg.client_installed:
        raise OpsError(f"安装后仍找不到可执行的锐捷客户端：{cfg.client_bin}")
    message = f"锐捷客户端已安装到 {target}"
    log_netctl(message)
    return {
        "ok": True,
        "installed": True,
        "steps": steps,
        "bytes": size,
        "message": message,
    }


def _client_cmd(cfg: Config, args: list[str], timeout: float = 20) -> dict:
    if not cfg.client_installed:
        try:
            install_client(cfg)
        except OpsError as exc:
            return {"ok": False, "error": str(exc), "output": ""}
    proc = run([cfg.client_bin] + args, timeout=timeout, cwd=cfg.x64_dir, lc_all=False)
    output = "\n".join(clean_lines(proc.stdout + proc.stderr))
    ok = proc.returncode == 0
    if proc.returncode == 124:
        output = (output + "\n（命令超时）").strip()
    return {"ok": ok, "output": output, "returncode": proc.returncode}


def client_info(cfg: Config) -> dict:
    return _client_cmd(cfg, ["-l"], timeout=12)


def scan_wifi(cfg: Config) -> dict:
    return _client_cmd(cfg, ["-w", "-n", cfg.wifi_if], timeout=20)


def quit_client(cfg: Config) -> dict:
    steps: list[str] = []

    def step(message: str) -> None:
        steps.append(message)
        log_netctl(message)

    run(["systemctl", "stop", SERVICE], timeout=15)
    _kill_client()
    step("已停止认证服务并退出后台客户端")
    return {"ok": True, "steps": steps, "message": steps[-1], "output": steps[-1]}


# ---------------------------------------------------------------------------
# systemd 服务实现
# ---------------------------------------------------------------------------


_STOP = threading.Event()
_CURRENT_CHILD: subprocess.Popen | None = None


def _terminate_child(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        return
    try:
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=3)
        except OSError:
            pass


def _run_client_once(cfg: Config) -> tuple[bool, str]:
    global _CURRENT_CHILD
    log_path = cfg.run_log
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
    except OSError:
        pass
    log_auth(f"启动认证 iface={cfg.iface} user={cfg.user}")
    before = _size(log_path)
    args = client_args(cfg)
    try:
        fh = open(log_path, "ab")
    except OSError as exc:
        return False, f"无法写入客户端日志：{exc}"
    with fh:
        try:
            proc = subprocess.Popen(
                args,
                cwd=cfg.x64_dir,
                stdout=fh,
                stderr=subprocess.STDOUT,
                env=_env(lc_all=False),
            )
        except OSError as exc:
            return False, f"无法启动客户端：{exc}"
    _CURRENT_CHILD = proc

    result: tuple[bool, str] = (False, "客户端已退出")
    deadline = time.monotonic() + 80
    announced_timeout = False
    try:
        while not _STOP.is_set():
            if _has_success(_new_text(log_path, before)):
                result = (True, "认证成功")
                break
            if proc.poll() is not None:
                reason = _failure_from_text(_new_text(log_path, before)) or "客户端已退出"
                result = (False, reason)
                break
            if not announced_timeout and time.monotonic() >= deadline:
                log_auth("尚未看到认证成功，继续等待客户端")
                announced_timeout = True
            time.sleep(0.5)

        if _STOP.is_set():
            _terminate_child(proc)
            result = (False, "服务停止")
            return result

        ok, reason = result
        if ok:
            log_auth("认证成功，恢复 NetworkManager")
            run(["systemctl", "start", "NetworkManager"], timeout=15)
            # 客户端正常情况下会保持运行；等它退出（被踢下线或出错）后重试
            while not _STOP.is_set() and proc.poll() is None:
                time.sleep(1)
            if _STOP.is_set():
                _terminate_child(proc)
            else:
                log_auth(f"客户端退出 rc={proc.returncode}")
            return True, "认证成功"

        log_auth(f"未认证成功：{reason}")
        _terminate_child(proc)
        log_auth(f"客户端退出 rc={proc.returncode}")
        run(["systemctl", "start", "NetworkManager"], timeout=15)
        return False, reason
    finally:
        _CURRENT_CHILD = None


def service_main() -> int:
    global _CURRENT_CHILD
    if os.geteuid() != 0:
        print("hust-8021x.service 需要 root 权限", file=sys.stderr)
        return 1
    _STOP.clear()
    cfg = load_config()

    if not cfg.user or not cfg.password:
        log_auth("未配置学号或密码，认证服务不启动")
        return 0
    if not cfg.client_installed:
        log_auth("未找到锐捷客户端，尝试从学校官方地址自动下载")
        try:
            install_client(cfg)
        except OpsError as exc:
            log_auth(f"锐捷客户端自动下载失败：{exc}")
            return 1
        if not cfg.client_installed:
            log_auth(f"安装后仍找不到锐捷客户端：{cfg.client_bin}")
            return 1

    def _on_signal(signum, frame):  # noqa: ARG001
        _STOP.set()
        _terminate_child(_CURRENT_CHILD)

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    log_auth(f"服务启动 iface={cfg.iface} user={cfg.user}")

    if cfg.auth == "1":
        if nm_ready():
            profile = wired_profile(cfg)
            if profile:
                _modify_autoconnect(profile, True)
                if _dev_state(cfg.wired_if) != "connected":
                    proc = run(["nmcli", "device", "connect", cfg.wired_if], timeout=20)
                    if proc.returncode != 0:
                        run(["nmcli", "connection", "up", profile], timeout=20)
        else:
            log_auth("NetworkManager 尚未就绪")

    while not _STOP.is_set():
        if cfg.auth == "1":
            waited = 0
            last_try = 0.0
            while not _STOP.is_set() and not _carrier(cfg.wired_if):
                now_mono = time.monotonic()
                if now_mono - last_try >= 15:
                    last_try = now_mono
                    profile = wired_profile(cfg)
                    if profile and _dev_state(cfg.wired_if) != "connected":
                        run(["nmcli", "device", "connect", cfg.wired_if], timeout=8)
                time.sleep(2)
                waited += 2
                if waited >= 60:
                    log_auth(f"等待有线载波 {cfg.wired_if} …")
                    waited = 0
            if _STOP.is_set():
                break

        ok, reason = _run_client_once(cfg)
        if _STOP.is_set():
            break
        if ok:
            sleep_s = 5
            log_auth(f"客户端已退出，{sleep_s}s 后重新认证")
        else:
            fatal = any(key in reason for key in FAILURE_KEYS)
            sleep_s = 300 if fatal else 45
            log_auth(f"{reason}，{sleep_s}s 后重试")
        end = time.monotonic() + sleep_s
        while time.monotonic() < end and not _STOP.is_set():
            time.sleep(0.5)

    log_auth("服务停止")
    return 0


def save_payload(payload: dict) -> dict:
    cfg = load_config()
    cfg.apply(payload)
    from .config import save_config

    save_config(cfg)
    return {"ok": True, "message": "设置已保存"}


def service_action(cfg: Config, action: str) -> dict:
    if action not in ("start", "stop", "restart"):
        return {"ok": False, "message": f"未知服务操作：{action}"}
    names = {"start": "启动", "stop": "停止", "restart": "重启"}
    if action in ("start", "restart") and not nm_ready():
        return {"ok": False, "message": f"{names[action]}失败：NetworkManager 无法启动"}
    proc = run(["systemctl", action, SERVICE], timeout=20)
    log_netctl(f"systemctl {action} {SERVICE} rc={proc.returncode}")
    if proc.returncode != 0:
        detail = "\n".join(clean_lines(proc.stderr))
        return {
            "ok": False,
            "message": f"{names[action]}认证服务失败",
            "detail": detail,
        }
    return {"ok": True, "message": f"已{names[action]}认证服务"}
