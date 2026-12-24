"""Command line interface: a superset of the old ``hust-netctl`` script."""
from __future__ import annotations

import argparse
import sys

from . import ops
from .config import load_config

MODES = [
    "status",
    "on",
    "off",
    "auth",
    "start",
    "stop",
    "restart",
    "autostart-on",
    "autostart-off",
    "quit",
    "scan",
    "info",
    "install-client",
    "logs",
]

EPILOG = """\
模式:
  status          显示认证服务、有线/WLAN 状态与最近认证结果（默认）
  on              启用开机自动认证并立即认证；失败时切回 WLAN 并关闭自启
  off             关闭认证与开机自动认证，断开有线并切回 WLAN
  auth            立即认证（不改开机自启；失败时切回 WLAN）
  autostart-on    只启用开机自动认证
  autostart-off   只关闭开机自动认证
  start/stop/restart  直接操作 systemd 认证服务
  quit            停止认证服务并退出后台锐捷客户端
  scan            扫描无线网络（rjsupplicant -w）
  info            显示锐捷客户端信息（rjsupplicant -l）
  install-client  从学校官方地址下载锐捷客户端到安装目录（缺失时自动执行）
  logs            显示最近日志

配置选项会写入 /etc/hust-8021x.conf（需要 root）；不带模式时只保存配置。
"""


def build_parser():
    p = argparse.ArgumentParser(
        prog="hust-netctl",
        description="华中科技大学校园网 802.1X 认证控制",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("mode", nargs="?", default=None, help="操作模式，见下方说明")
    p.add_argument("-u", "--user", help="学号（RJ_USER）")
    p.add_argument("-p", "--password", help="密码（RJ_PASS；留空表示保持原密码）")
    p.add_argument("--iface", help="认证网卡（RJ_IFACE，默认随认证方式取有线/WLAN 网卡）")
    p.add_argument("--wired-if", help="有线网卡（WIRED_IF，默认 enp4s0）")
    p.add_argument("--wifi-if", help="WLAN 网卡（WIFI_IF，默认 wlp5s0）")
    p.add_argument("--wifi-name", help="WLAN 连接配置名（WIFI_NAME）")
    p.add_argument("-a", "--auth", choices=["0", "1"], help="0=无线认证，1=有线认证（RJ_AUTH）")
    p.add_argument("-d", "--dhcp", choices=["0", "1"], help="0=手动 IP，1=DHCP（RJ_DHCP）")
    p.add_argument("-s", "--service", help="认证服务（RJ_SERVICE，默认 internet）")
    p.add_argument("-I", "--ssid", help="无线 SSID（RJ_SSID，仅无线认证使用）")
    p.add_argument("-S", "--save", choices=["0", "1"], help="是否保存密码（RJ_SAVE）")
    p.add_argument("-D", "--client-dir", help="锐捷客户端目录（RJ_DIR）")
    p.add_argument("--debug", action="store_true", help="显示异常回溯")
    return p


def _config_payload(ns, cfg):
    payload = {}
    pairs = {
        "user": ns.user,
        "password": ns.password,
        "iface": ns.iface,
        "wired_if": ns.wired_if,
        "wifi_if": ns.wifi_if,
        "wifi_name": ns.wifi_name,
        "auth": ns.auth,
        "dhcp": ns.dhcp,
        "service": ns.service,
        "ssid": ns.ssid,
        "save": ns.save,
        "client_dir": ns.client_dir,
    }
    for key, value in pairs.items():
        if value is not None:
            payload[key] = value
    if "iface" not in payload and ("wired_if" in payload or "wifi_if" in payload):
        fixed = cfg.wired_if if payload.get("auth", cfg.auth) == "1" else cfg.wifi_if
        if "wired_if" in payload:
            fixed = payload["wired_if"] if payload.get("auth", cfg.auth) == "1" else fixed
        if "wifi_if" in payload:
            fixed = payload["wifi_if"] if payload.get("auth", cfg.auth) != "1" else fixed
        payload["iface"] = fixed
    return payload


def _print_steps(resp):
    for line in resp.get("steps") or []:
        print(line)


def _print_status(cfg):
    data = ops.get_status()
    if not data.get("ok"):
        print(f"错误：{data.get('message', '无法读取状态')}")
        return 1
    svc = data["service"]
    wired = data["wired"]
    wifi = data["wifi"]

    def netline(info):
        state = ops.STATE_TEXT.get(info["state"], info["state"])
        if info["ip"]:
            return f"{state}，IP {info['ip']}"
        if info["connection"]:
            return f"{state}（配置：{info['connection']}）"
        return state

    print(f"认证服务: {'运行中' if svc.get('active') == 'active' else '未运行'}"
          f"（开机自启：{'已启用' if svc.get('enabled') == 'enabled' else '未启用'}）")
    print(f"有线 {cfg.wired_if}: {netline(wired)}")
    print(f"WLAN {cfg.wifi_if}: {netline(wifi)}")
    print(f"当前默认路由: {data.get('default_route') or '无'}")
    print(f"后台客户端: {'运行中' if data.get('client_running') else '未运行'}")
    print(f"最近认证: {data.get('last_auth') or '无记录'}")
    print(f"配置: 学号 {cfg.user or '未填写'}，认证方式 {'有线' if cfg.auth == '1' else '无线'}"
          f"，服务 {cfg.service}，认证网卡 {cfg.iface}")
    return 0


def netctl_main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Allow "autostart on" / "wlan on" spellings.
    if len(argv) >= 2 and argv[0] in ("autostart", "wlan") and argv[1] in ("on", "off"):
        argv = [f"{argv[0]}-{argv[1]}"] + argv[2:]
    parser = build_parser()
    ns = parser.parse_args(argv)

    cfg = load_config()
    payload = _config_payload(ns, cfg)
    mode = ns.mode
    if mode is None:
        mode = "save" if payload else "status"
    elif mode not in MODES:
        parser.error(f"未知模式：{mode}")

    try:
        if payload:
            resp = ops.save_payload(payload)
            if not resp.get("ok"):
                print(f"错误：{resp.get('message', '保存失败')}")
                return 1
            cfg = load_config()
            if ns.mode is None:
                print("配置已保存到 /etc/hust-8021x.conf")
                return 0

        if mode == "save":
            print("配置已保存到 /etc/hust-8021x.conf")
            return 0
        if mode == "status":
            return _print_status(cfg)
        if mode == "logs":
            print(ops.get_logs())
            return 0
        if mode in ("start", "stop", "restart"):
            resp = ops.service_action(cfg, mode)
            print(resp.get("message") or "完成")
            return 0 if resp.get("ok") else 1
        if mode == "on":
            resp = ops.auth_flow(cfg, enable_service=True, fallback=True,
                                 disable_on_fallback=True)
            _print_steps(resp)
            print(resp.get("message") or ("认证成功" if resp.get("ok") else "认证失败"))
            return 0 if resp.get("ok") else 3
        if mode == "auth":
            resp = ops.auth_flow(cfg, enable_service=False, fallback=True,
                                 disable_on_fallback=False)
            _print_steps(resp)
            print(resp.get("message") or ("认证成功" if resp.get("ok") else "认证失败"))
            return 0 if resp.get("ok") else 3
        if mode == "off":
            resp = ops.do_off(cfg, disable=True)
            _print_steps(resp)
            print(resp.get("message") or ("完成" if resp.get("ok") else "失败"))
            return 0 if resp.get("ok") else 1
        if mode == "autostart-on":
            resp = ops.autostart(cfg, True)
            _print_steps(resp)
            print(resp.get("message") or "完成")
            return 0 if resp.get("ok") else 1
        if mode == "autostart-off":
            resp = ops.autostart(cfg, False)
            _print_steps(resp)
            print(resp.get("message") or "完成")
            return 0 if resp.get("ok") else 1
        if mode == "quit":
            resp = ops.quit_client(cfg)
            _print_steps(resp)
            print(resp.get("message") or "完成")
            return 0
        if mode == "scan":
            res = ops.scan_wifi(cfg)
            print(res.get("output") or res.get("error") or "（没有扫描结果）")
            return 0 if res.get("ok") else 1
        if mode == "info":
            res = ops.client_info(cfg)
            print(res.get("output") or res.get("error") or "（客户端没有输出）")
            return 0 if res.get("ok") else 1
        if mode == "install-client":
            resp = ops.install_client(cfg)
            _print_steps(resp)
            print(resp.get("message") or "完成")
            return 0 if resp.get("ok") else 1
        parser.error(f"未知模式：{mode}")
    except ops.OpsError as exc:
        print(f"错误：{exc}")
        return 1
    except KeyboardInterrupt:
        print("\n已取消")
        return 130
    except Exception as exc:  # noqa: BLE001
        if ns.debug:
            raise
        print(f"错误：{exc}")
        return 1
    return 0
