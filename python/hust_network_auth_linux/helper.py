"""Privileged helper entry point.

The GUI invokes ``hust-network-auth-linux --helper <command>`` through pkexec or
sudo.  The request arrives as JSON on stdin (usually empty) and the reply is
printed as one JSON object on the last line of stdout.
"""
from __future__ import annotations

import json
import os
import sys
import traceback

from . import ops
from .config import FIELD_MAP, load_config


def _dispatch(cmd, data):
    cfg = load_config()
    if cmd in (
        "save",
        "auth",
        "wlan-on",
        "wlan-off",
        "autostart-on",
        "autostart-off",
        "install-client",
    ):
        payload = {key: value for key, value in data.items() if key in FIELD_MAP}
        if payload:
            resp = ops.save_payload(payload)
            if not resp.get("ok"):
                return resp
            cfg = load_config()
    if cmd == "status":
        return ops.get_status()
    if cmd == "logs":
        return {"ok": True, "logs": ops.get_logs()}
    if cmd == "save":
        resp = ops.save_payload({key: value for key, value in data.items() if key in FIELD_MAP})
        return resp
    if cmd == "auth":
        return ops.auth_flow(
            cfg, enable_service=False, fallback=True, disable_on_fallback=False
        )
    if cmd == "wlan-on":
        # 停用认证、关闭开机自启并切回 WLAN
        return ops.do_off(cfg, disable=True)
    if cmd == "wlan-off":
        # Turning the WLAN switch off means: go back to wired and authenticate.
        return ops.auth_flow(
            cfg, enable_service=False, fallback=True, disable_on_fallback=False
        )
    if cmd == "autostart-on":
        return ops.autostart(cfg, True)
    if cmd == "autostart-off":
        return ops.autostart(cfg, False)
    if cmd == "install-client":
        return ops.install_client(cfg)
    if cmd == "quit":
        return ops.quit_client(cfg)
    if cmd == "client-info":
        res = ops.client_info(cfg)
        return {"ok": True, "code": res.get("returncode"),
                "message": res.get("output") or res.get("error") or "（客户端没有输出）"}
    if cmd == "scan":
        res = ops.scan_wifi(cfg)
        return {"ok": True, "code": res.get("returncode"),
                "message": res.get("output") or res.get("error") or "（没有扫描结果）"}
    raise ops.OpsError(f"未知命令：{cmd}")


def helper_main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if os.geteuid() != 0:
        print(json.dumps({"ok": False, "message": "需要管理员权限（root）"}, ensure_ascii=False))
        return 1
    if not argv:
        print(json.dumps({"ok": False, "message": "缺少 helper 命令"}, ensure_ascii=False))
        return 2
    cmd = argv[0]
    raw = sys.stdin.read()
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        print(json.dumps({"ok": False, "message": "请求格式错误"}, ensure_ascii=False))
        return 2
    if not isinstance(data, dict):
        data = {}
    try:
        resp = _dispatch(cmd, data)
    except Exception as exc:  # noqa: BLE001 - never dump a traceback to the GUI
        traceback.print_exc(file=sys.stderr)
        resp = {"ok": False, "message": str(exc), "error": str(exc)}
    print(json.dumps(resp, ensure_ascii=False))
    return 0 if resp.get("ok") else 1
