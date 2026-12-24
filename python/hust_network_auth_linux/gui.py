"""GTK4 + libadwaita 图形界面。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, PROJECT_URL, VERSION  # noqa: E402
from . import ops  # noqa: E402
from .config import DEFAULT_CLIENT_DIR  # noqa: E402
from .netinfo import detect_interfaces  # noqa: E402

CSS = """
.banner-box {
    padding: 12px 14px;
    border-radius: 12px;
}
.banner-box.info {
    background-color: rgba(53, 132, 228, 0.14);
}
.banner-box.error {
    background-color: rgba(224, 27, 36, 0.14);
}
.banner-title {
    font-weight: bold;
}
.log-view {
    border-radius: 12px;
    background-color: rgba(0, 0, 0, 0.04);
}
"""

SAVE_COMMANDS = (
    "save",
    "auth",
    "wlan-on",
    "wlan-off",
    "autostart-on",
    "autostart-off",
)


def _state_text(state: str) -> str:
    return ops.STATE_TEXT.get(state, state or "未知")


def _helper_exe() -> str:
    env = os.environ.get("HUST_AUTH_HELPER")
    if env:
        return env
    found = shutil.which("hust-network-auth-linux")
    if found:
        return found
    return "/usr/bin/hust-network-auth-linux"


def _parse_helper_output(stdout: str):
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and "ok" in data:
            return data
    return None


def call_helper(cmd: str, payload: dict | None = None, timeout: float = 240) -> dict:
    """同步调用特权 helper（在后台线程中运行）。"""
    exe = _helper_exe()
    base = [exe, "--helper", cmd]
    if os.geteuid() != 0:
        sudo = shutil.which("sudo")
        if sudo:
            probe = subprocess.run(
                [sudo, "-n", "true"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if probe.returncode == 0:
                base = [sudo, "-n"] + base
            else:
                pkexec = shutil.which("pkexec")
                if not pkexec:
                    raise RuntimeError("需要管理员权限，但找不到 sudo 或 pkexec")
                base = [pkexec] + base
        else:
            pkexec = shutil.which("pkexec")
            if not pkexec:
                raise RuntimeError("需要管理员权限，但找不到 sudo 或 pkexec")
            base = [pkexec] + base
    try:
        proc = subprocess.run(
            base,
            input=json.dumps(payload or {}, ensure_ascii=False),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("找不到 hust-network-auth-linux 程序，请先安装软件包") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("操作超时") from exc
    data = _parse_helper_output(proc.stdout)
    if data is None:
        detail = "\n".join(ops.clean_lines((proc.stderr or "") + "\n" + (proc.stdout or "")))
        detail = detail.strip()[-600:]
        if proc.returncode in (126, 127) and not detail:
            detail = "认证被取消或权限不足"
        raise RuntimeError(detail or f"助手退出码 {proc.returncode}")
    return data


class Worker:
    """后台线程与主线程之间的调度。"""

    def __init__(self, window):
        self.window = window
        self._refreshing = False

    def refresh(self):
        if self._refreshing:
            return
        self._refreshing = True
        threading.Thread(target=self._do_refresh, daemon=True).start()

    def _do_refresh(self):
        try:
            data = call_helper("status", timeout=60)
        except Exception as exc:  # noqa: BLE001
            data = {"ok": False, "message": str(exc)}
        GLib.idle_add(self._after_refresh, data)

    def _after_refresh(self, data):
        self._refreshing = False
        self.window.apply_status(data)
        return False

    def run(self, cmd, payload, busy_text="正在处理…", on_done=None, toast=True):
        if self.window._busy:
            return
        self.window._set_busy(True, busy_text)
        threading.Thread(
            target=self._do_action, args=(cmd, payload, on_done, toast), daemon=True
        ).start()

    def _do_action(self, cmd, payload, on_done, toast):
        try:
            data = call_helper(cmd, payload, timeout=300)
        except Exception as exc:  # noqa: BLE001
            data = {"ok": False, "message": str(exc)}
        GLib.idle_add(self._after_action, cmd, data, on_done, toast)

    def _after_action(self, cmd, data, on_done, toast):
        if cmd in SAVE_COMMANDS and data.get("ok"):
            self.window._dirty = False
            self.window._last_cfg = None
        self.window._set_busy(False)
        if on_done is not None:
            on_done(data)
        else:
            self.window._handle_result(data)
        self.refresh()
        return False

    def detect(self):
        if self.window._busy:
            return
        self.window._set_busy(True, "正在检测网卡…")
        threading.Thread(target=self._do_detect, daemon=True).start()

    def _do_detect(self):
        try:
            data = detect_interfaces()
        except Exception as exc:  # noqa: BLE001
            data = {"ok": False, "message": str(exc)}
        GLib.idle_add(self._after_detect, data)
        return False

    def _after_detect(self, data):
        self.window._set_busy(False)
        self.window.apply_detected(data)
        return False


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app)
        self.set_title(APP_NAME)
        self.set_default_size(780, 900)
        self.set_size_request(360, 480)

        self._updating = False
        self._form_loaded = False
        self._dirty = False
        self._last_cfg = None
        self._last_status = None
        self._busy = False
        self._has_password = False
        self._alive = True
        self._client_prompt_shown = False
        self._client_prompt_dialog = None
        self._first_run = False
        self._auto_detect_done = False

        self.worker = Worker(self)
        self._build_ui()
        self._build_actions()
        self._load_css()
        self.connect("close-request", self._on_close_request)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        header = Adw.HeaderBar()
        title_widget = Adw.WindowTitle(title=APP_NAME, subtitle="华中科技大学 · 锐捷 802.1X")
        header.set_title_widget(title_widget)

        self.refresh_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.refresh_button.set_tooltip_text("刷新状态")
        self.refresh_button.connect("clicked", lambda *_: self.worker.refresh())
        header.pack_start(self.refresh_button)

        menu_button = Gtk.MenuButton()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_tooltip_text("主菜单")
        menu = Gio.Menu()
        section1 = Gio.Menu()
        section1.append("锐捷客户端信息", "win.client-info")
        section1.append("扫描无线网络", "win.scan")
        section1.append("下载锐捷客户端", "win.install-client")
        section1.append("退出后台客户端", "win.quit")
        menu.append_section(None, section1)
        section2 = Gio.Menu()
        section2.append("关于本应用", "win.about")
        menu.append_section(None, section2)
        menu_button.set_popover(Gtk.PopoverMenu.new_from_model(menu))
        header.pack_end(menu_button)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)

        self.toast_overlay = Adw.ToastOverlay()
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)
        self.toast_overlay.set_child(scrolled)
        toolbar.set_content(self.toast_overlay)
        self.set_content(toolbar)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(640)
        clamp.set_tightening_threshold(520)
        clamp.set_margin_top(12)
        clamp.set_margin_bottom(24)
        clamp.set_margin_start(18)
        clamp.set_margin_end(18)
        scrolled.set_child(clamp)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        clamp.set_child(main_box)

        self.busy_revealer = Gtk.Revealer()
        self.busy_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        busy_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        busy_box.add_css_class("banner-box")
        busy_box.add_css_class("info")
        self.busy_spinner = Gtk.Spinner()
        self.busy_label = Gtk.Label(label="正在处理…", xalign=0, hexpand=True, wrap=True)
        busy_box.append(self.busy_spinner)
        busy_box.append(self.busy_label)
        self.busy_revealer.set_child(busy_box)
        main_box.append(self.busy_revealer)

        self.msg_revealer = Gtk.Revealer()
        self.msg_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.msg_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.msg_box.add_css_class("banner-box")
        msg_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        self.msg_title = Gtk.Label(xalign=0, wrap=True)
        self.msg_title.add_css_class("banner-title")
        self.msg_body = Gtk.Label(xalign=0, wrap=True)
        msg_text.append(self.msg_title)
        msg_text.append(self.msg_body)
        close_btn = Gtk.Button.new_from_icon_name("window-close-symbolic")
        close_btn.add_css_class("flat")
        close_btn.set_valign(Gtk.Align.START)
        close_btn.set_tooltip_text("关闭提示")
        close_btn.connect("clicked", lambda *_: self._hide_message())
        self.msg_box.append(msg_text)
        self.msg_box.append(close_btn)
        self.msg_revealer.set_child(self.msg_box)
        main_box.append(self.msg_revealer)

        main_box.append(self._build_status_group())
        main_box.append(self._build_actions_group())
        main_box.append(self._build_form_group())
        main_box.append(self._build_save_group())
        main_box.append(self._build_log_group())

        footer = Gtk.Label(
            label="配置写入 /etc/hust-8021x.conf · 以 MIT 许可证开源",
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
        footer.add_css_class("dim-label")
        footer.add_css_class("caption")
        main_box.append(footer)

    def _build_status_group(self):
        group = Adw.PreferencesGroup()
        group.set_title("当前状态")
        self.row_auth, self.icon_auth = self._status_row(group, "认证服务", "dialog-information-symbolic")
        self.row_wired, self.icon_wired = self._status_row(group, "有线网络", "network-wired-symbolic")
        self.row_wifi, self.icon_wifi = self._status_row(group, "WLAN", "network-wireless-symbolic")
        self.row_last, self.icon_last = self._status_row(group, "最近认证", "document-open-recent-symbolic")
        return group

    @staticmethod
    def _status_row(group, title, icon_name):
        row = Adw.ActionRow()
        row.set_title(title)
        row.set_subtitle("读取中…")
        icon = Gtk.Image.new_from_icon_name(icon_name)
        row.add_prefix(icon)
        group.add(row)
        return row, icon

    def _build_form_group(self):
        group = Adw.PreferencesGroup()
        group.set_title("锐捷认证配置")
        group.set_description("对应 rjsupplicant 命令行参数；修改后保存，立即认证时会自动保存当前表单")

        self.user_row = Adw.EntryRow(title="学号")
        self.pass_row = Adw.PasswordEntryRow(title="密码")
        self.save_switch = Adw.SwitchRow()
        self.save_switch.set_title("记住密码")
        self.save_switch.set_subtitle("对应 rjsupplicant 参数 -S")
        self.save_switch.connect("notify::active", self._on_form_changed)
        self.user_row.connect("changed", self._on_form_changed)
        self.pass_row.connect("changed", self._on_form_changed)

        self.auth_row = Adw.ComboRow(title="认证方式")
        self.auth_row.set_model(
            Gtk.StringList.new(["有线认证", "无线认证"])
        )
        self.auth_row.connect("notify::selected", self._on_auth_mode_changed)

        self.dhcp_row = Adw.ComboRow(title="IP 获取方式")
        self.dhcp_row.set_model(Gtk.StringList.new(["自动（DHCP）", "手动（静态 IP）"]))
        self.dhcp_row.connect("notify::selected", self._on_form_changed)

        self.service_row = Adw.EntryRow(title="认证服务")
        self.service_row.connect("changed", self._on_form_changed)

        self.ssid_row = Adw.EntryRow(title="无线 SSID（仅无线认证使用）")
        self.ssid_row.connect("changed", self._on_form_changed)

        group.add(self.user_row)
        group.add(self.pass_row)
        group.add(self.save_switch)
        group.add(self.auth_row)
        group.add(self.dhcp_row)
        group.add(self.service_row)
        group.add(self.ssid_row)

        self.adv_row = Adw.ExpanderRow()
        self.adv_row.set_title("高级设置")
        self.adv_row.set_subtitle("客户端目录、网卡名与 WLAN 连接配置；网卡可自动检测")
        self.detect_row = Adw.ActionRow()
        self.detect_row.set_title("自动检测网卡")
        self.detect_row.set_subtitle("从 NetworkManager 读取当前有线 / WLAN 网卡与 WLAN 配置名")
        self.detect_button = Gtk.Button(label="检测")
        self.detect_button.set_valign(Gtk.Align.CENTER)
        self.detect_button.connect("clicked", self._on_detect_nics)
        self.detect_row.add_suffix(self.detect_button)
        self.dir_row = Adw.EntryRow(title="锐捷客户端目录")
        self.wired_if_row = Adw.EntryRow(title="有线网卡")
        self.wifi_if_row = Adw.EntryRow(title="WLAN 网卡")
        self.wifi_name_row = Adw.EntryRow(title="WLAN 连接配置名")
        for row in (
            self.detect_row,
            self.dir_row,
            self.wired_if_row,
            self.wifi_if_row,
            self.wifi_name_row,
        ):
            self.adv_row.add_row(row)
        for row in (self.dir_row, self.wired_if_row, self.wifi_if_row, self.wifi_name_row):
            row.connect("changed", self._on_form_changed)
        group.add(self.adv_row)
        return group

    def _build_actions_group(self):
        group = Adw.PreferencesGroup()
        group.set_title("快捷操作")

        self.auth_action = Adw.ActionRow()
        self.auth_action.set_title("立即认证")
        self.auth_action.set_subtitle("使用以上配置认证；失败时自动切回 WLAN")
        self.auth_spinner = Gtk.Spinner()
        self.auth_spinner.set_visible(False)
        self.auth_button = Gtk.Button(label="认证")
        self.auth_button.add_css_class("suggested-action")
        self.auth_button.set_valign(Gtk.Align.CENTER)
        self.auth_button.connect("clicked", self._on_auth_clicked)
        self.auth_action.add_suffix(self.auth_spinner)
        self.auth_action.add_suffix(self.auth_button)
        group.add(self.auth_action)

        self.auto_switch = Adw.SwitchRow()
        self.auto_switch.set_title("开机自动认证")
        self.auto_switch.set_subtitle("开机时自动启用认证服务并连接有线网卡")
        self.auto_switch.connect("notify::active", self._on_autostart_switch)
        group.add(self.auto_switch)

        self.wlan_switch = Adw.SwitchRow()
        self.wlan_switch.set_title("关闭有线网卡，使用 WLAN")
        self.wlan_switch.set_subtitle("打开后关闭有线与开机自启并切换到 WLAN；关闭后连接有线并立即认证")
        self.wlan_switch.connect("notify::active", self._on_wlan_switch)
        group.add(self.wlan_switch)
        return group

    def _build_save_group(self):
        group = Adw.PreferencesGroup()
        row = Adw.ActionRow()
        row.set_title("保存配置")
        row.set_subtitle("写入 /etc/hust-8021x.conf；即时操作会先自动保存")
        button = Gtk.Button(label="保存")
        button.set_valign(Gtk.Align.CENTER)
        button.connect("clicked", self._on_save_clicked)
        row.add_suffix(button)
        group.add(row)
        return group

    def _build_log_group(self):
        group = Adw.PreferencesGroup()
        self.log_expander = Adw.ExpanderRow()
        self.log_expander.set_title("运行日志")
        self.log_expander.set_subtitle("/var/log/hust-8021x.log 与 /var/log/hust-netctl.log")
        self.log_expander.connect("notify::expanded", self._on_log_expanded)

        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.set_monospace(True)
        self.log_view.set_top_margin(10)
        self.log_view.set_bottom_margin(10)
        self.log_view.set_left_margin(12)
        self.log_view.set_right_margin(12)
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        log_scroll.set_min_content_height(280)
        log_scroll.set_child(self.log_view)
        log_scroll.add_css_class("log-view")
        self.log_expander.add_row(log_scroll)
        group.add(self.log_expander)
        return group

    def _build_actions(self):
        for name, callback in (
            ("client-info", self._on_client_info),
            ("scan", self._on_scan),
            ("install-client", self._on_install_client),
            ("quit", self._on_quit),
            ("about", self._on_about),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, cb=callback: cb())
            self.add_action(action)

    def _load_css(self):
        provider = Gtk.CssProvider()
        if hasattr(provider, "load_from_string"):
            provider.load_from_string(CSS)
        else:
            provider.load_from_data(CSS.encode("utf-8"), -1)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    # ---------------------------------------------------------- 状态更新
    def _tick(self):
        if not self._alive:
            return False
        if not self._busy:
            self.worker.refresh()
        return True

    def _on_close_request(self, *_args):
        self._alive = False
        return False

    def apply_status(self, data):
        if data.get("ok"):
            # 状态刷新成功不代表上一次操作成功；保留操作失败的红框，
            # 避免刚显示的下载/认证报错被随后的后台刷新吞掉。
            if not self.msg_box.has_css_class("error"):
                self._hide_message()
        else:
            self._show_message(False, data.get("message") or "无法读取状态")
            return
        self._last_status = data
        cfg = data.get("config") or {}
        svc = data.get("service") or {}
        wired = data.get("wired") or {}
        wifi = data.get("wifi") or {}

        active = svc.get("active") == "active"
        enabled = svc.get("enabled") == "enabled"
        parts = []
        if not svc.get("installed"):
            parts.append("未安装 systemd 服务")
        else:
            parts.append("认证服务运行中" if active else "认证服务未运行")
        if enabled:
            parts.append("已启用开机自启")
        if data.get("client_running"):
            parts.append("后台客户端运行中")
        if not data.get("client_installed"):
            parts.append("未找到锐捷客户端（认证时自动下载）")
        self.row_auth.set_subtitle(" · ".join(parts))
        if data.get("client_installed"):
            self.auth_action.set_subtitle("使用以上配置认证；失败时自动切回 WLAN")
        else:
            self.auth_action.set_subtitle("缺少客户端时自动下载；失败时自动切回 WLAN")
        self.icon_auth.set_from_icon_name(
            "emblem-ok-symbolic" if active else "dialog-information-symbolic"
        )

        wired_name = wired.get("device") or cfg.get("wired_if", "")
        wifi_name = wifi.get("device") or cfg.get("wifi_if", "")
        self.row_wired.set_title(f"有线网络（{wired_name}）")
        self.row_wifi.set_title(f"WLAN（{wifi_name}）")

        def net_subtitle(info):
            state = _state_text(info.get("state"))
            ip = info.get("ip") or ""
            conn = info.get("connection") or ""
            if state == "已连接":
                text = "已连接"
                text += f"，IP {ip}" if ip else "（尚未获取 IP）"
                if conn:
                    text += f" · {conn}"
                return text
            if not info.get("present"):
                return f"未找到网卡 {info.get('device', '')}"
            return state + (f" · {conn}" if conn else "")

        self.row_wired.set_subtitle(net_subtitle(wired))
        self.row_wifi.set_subtitle(net_subtitle(wifi))
        self.icon_wired.set_from_icon_name(
            "emblem-ok-symbolic" if wired.get("state") == "connected" else "network-wired-symbolic"
        )
        self.icon_wifi.set_from_icon_name(
            "emblem-ok-symbolic" if wifi.get("state") == "connected" else "network-wireless-symbolic"
        )
        self.row_last.set_subtitle(data.get("last_auth") or "暂无记录")

        wlan_mode = (
            wifi.get("state") == "connected"
            and wired.get("state") != "connected"
        )
        if enabled and wlan_mode:
            self.auto_switch.set_subtitle("已启用；当前使用 WLAN，开机后会自动切回有线认证")
        else:
            self.auto_switch.set_subtitle("开机时自动启用认证服务并连接有线网卡")
        if not self._busy:
            if not self._dirty and cfg != self._last_cfg:
                self._populate_form(cfg)
                self._last_cfg = cfg
            self._updating = True
            try:
                self.auto_switch.set_active(enabled)
                self.wlan_switch.set_active(wlan_mode)
            finally:
                self._updating = False

        if self.log_expander.get_expanded():
            self._set_log_text(data.get("logs") or "")
        if data.get("config_exists") is False:
            self._first_run = True
        self._maybe_prompt_client(data)
        self._maybe_auto_detect()

    def _set_log_text(self, text):
        buffer = self.log_view.get_buffer()
        buffer.set_text(text or "（暂无日志）")

    def _on_log_expanded(self, *_args):
        if self.log_expander.get_expanded() and self._last_status is not None:
            self._set_log_text(self._last_status.get("logs") or "")

    # ---------------------------------------------------------- 表单
    def _on_form_changed(self, *_args):
        if self._updating:
            return
        self._dirty = True

    def _on_auth_mode_changed(self, *_args):
        if self._updating:
            return
        self._dirty = True
        self._update_auth_dependents()

    def _update_auth_dependents(self):
        wireless = self.auth_row.get_selected() == 1
        self.ssid_row.set_sensitive(wireless)

    def _populate_form(self, cfg):
        self._updating = True
        try:
            self.user_row.set_text(cfg.get("username", ""))
            self.pass_row.set_text("")
            self._has_password = bool(cfg.get("has_password"))
            self.auth_row.set_selected(0 if cfg.get("auth", "1") == "1" else 1)
            self.dhcp_row.set_selected(0 if cfg.get("dhcp", "1") == "1" else 1)
            self.service_row.set_text(cfg.get("service", ""))
            self.ssid_row.set_text(cfg.get("ssid", ""))
            self.dir_row.set_text(cfg.get("client_dir", ""))
            self.wired_if_row.set_text(cfg.get("wired_if", ""))
            self.wifi_if_row.set_text(cfg.get("wifi_if", ""))
            self.wifi_name_row.set_text(cfg.get("wifi_name", ""))
            self.save_switch.set_active(cfg.get("save", "1") == "1")
        finally:
            self._updating = False
        self._dirty = False
        self._form_loaded = True
        self._update_auth_dependents()
        self.pass_row.set_title("密码（留空保持原密码）" if self._has_password else "密码")

    def _form_payload(self):
        return {
            "username": self.user_row.get_text().strip(),
            "password": self.pass_row.get_text(),
            "auth": "1" if self.auth_row.get_selected() == 0 else "0",
            "dhcp": "1" if self.dhcp_row.get_selected() == 0 else "0",
            "service": self.service_row.get_text().strip(),
            "ssid": self.ssid_row.get_text().strip(),
            "save": "1" if self.save_switch.get_active() else "0",
            "client_dir": self.dir_row.get_text().strip(),
            "wired_if": self.wired_if_row.get_text().strip() or "enp4s0",
            "wifi_if": self.wifi_if_row.get_text().strip() or "wlp5s0",
            "wifi_name": self.wifi_name_row.get_text().strip() or "HUST_WIRELESS",
        }

    def _validated_payload(self, require_credentials: bool = True):
        payload = self._form_payload()
        if not payload["username"]:
            self._show_message(False, "请先填写学号")
            return None
        if require_credentials and not payload["password"] and not self._has_password:
            self._show_message(False, "请先填写密码")
            return None
        if not payload["client_dir"]:
            self._show_message(False, "请填写锐捷客户端目录")
            return None
        return payload

    # ---------------------------------------------------------- 忙碌状态
    def _set_busy(self, busy: bool, text: str = ""):
        self._busy = busy
        self.busy_revealer.set_reveal_child(busy)
        self.refresh_button.set_sensitive(not busy)
        self.detect_button.set_sensitive(not busy)
        self.auth_button.set_sensitive(not busy)
        self.auth_spinner.set_visible(busy)
        if busy:
            self.busy_label.set_text(text or "正在处理…")
            self.busy_spinner.start()
            self.auth_spinner.start()
        else:
            self.busy_spinner.stop()
            self.auth_spinner.stop()

    # ---------------------------------------------------------- 消息
    def _show_message(self, ok: bool, message: str):
        self.msg_box.remove_css_class("info")
        self.msg_box.remove_css_class("error")
        self.msg_box.add_css_class("info" if ok else "error")
        self.msg_title.set_text("操作成功" if ok else "操作未完成")
        self.msg_body.set_text(message or "")
        self.msg_body.set_visible(bool(message))
        self.msg_revealer.set_reveal_child(True)
        self.toast(message or ("完成" if ok else "操作未完成"))

    def _hide_message(self):
        self.msg_revealer.set_reveal_child(False)

    def toast(self, message: str):
        if message:
            self.toast_overlay.add_toast(Adw.Toast(title=message, timeout=4))

    def _handle_result(self, data):
        if data.get("ok"):
            self._hide_message()
            self.toast(data.get("message") or "完成")
        else:
            message = data.get("message") or data.get("reason") or "操作未完成"
            self._show_message(False, message)

    # ---------------------------------------------------------- 操作
    def _run_action(self, cmd, busy_text, require_credentials=True, on_done=None):
        if self._busy:
            return
        payload = self._validated_payload(require_credentials)
        if payload is None:
            self.apply_status_after_invalid_switch()
            return
        self.worker.run(cmd, payload, busy_text, on_done=on_done)

    def apply_status_after_invalid_switch(self):
        """校验失败时把被拨动的开关恢复成真实状态。"""
        if self._last_status is not None:
            self._updating = True
            try:
                svc = self._last_status.get("service") or {}
                wired = self._last_status.get("wired") or {}
                wifi = self._last_status.get("wifi") or {}
                self.auto_switch.set_active(svc.get("enabled") == "enabled")
                self.wlan_switch.set_active(
                    wifi.get("state") == "connected" and wired.get("state") != "connected"
                )
            finally:
                self._updating = False

    def _on_auth_clicked(self, *_args):
        self._run_action("auth", "正在认证（最多约 90 秒）…")

    def _on_save_clicked(self, *_args):
        if self._busy:
            return
        payload = self._validated_payload(require_credentials=False)
        if payload is None:
            return
        self.worker.run("save", payload, "正在保存配置…", on_done=self._on_save_done)

    def _on_save_done(self, data):
        if data.get("ok"):
            self._dirty = False
            self._last_cfg = None
            self._hide_message()
            self.toast(data.get("message") or "设置已保存")
        else:
            self._show_message(False, data.get("message") or data.get("reason") or "保存失败")
            self.apply_status_after_invalid_switch()

    def _on_autostart_switch(self, row, _pspec):
        if self._updating:
            return
        if self._busy:
            return
        want = row.get_active()
        payload = self._validated_payload(require_credentials=False)
        if payload is None:
            self.apply_status_after_invalid_switch()
            return
        cmd = "autostart-on" if want else "autostart-off"
        self.worker.run(cmd, payload, "正在更新开机自动认证…", on_done=self._handle_result)

    def _on_wlan_switch(self, row, _pspec):
        if self._updating:
            return
        if self._busy:
            return
        want = row.get_active()
        payload = self._validated_payload(require_credentials=not want)
        if payload is None:
            self.apply_status_after_invalid_switch()
            return
        cmd = "wlan-on" if want else "wlan-off"
        text = "正在关闭有线并切换到 WLAN…" if want else "正在连接有线并认证…"
        self.worker.run(cmd, payload, text, on_done=self._handle_result)

    def _on_quit(self):
        if self._busy:
            return
        self.worker.run("quit", {}, "正在停止认证服务…", on_done=self._handle_result)

    def _on_client_info(self):
        if self._busy:
            return
        self.worker.run(
            "client-info",
            {},
            "正在读取客户端信息…",
            on_done=lambda d: self._show_text_dialog(
                "锐捷客户端信息", d.get("message") or d.get("reason") or "（无输出）"
            ),
        )

    def _on_scan(self):
        if self._busy:
            return
        self.worker.run(
            "scan",
            {},
            "正在扫描无线网络…",
            on_done=lambda d: self._show_text_dialog(
                "无线网络扫描", d.get("message") or d.get("reason") or "（无输出）"
            ),
        )

    def _on_install_client(self):
        if self._busy:
            return
        # 下载客户端只依赖目录，不要求学号/密码，避免首次启动时无法下载。
        payload = {}
        client_dir = self.dir_row.get_text().strip()
        if client_dir:
            payload["client_dir"] = client_dir
        self.worker.run("install-client", payload, "正在下载并安装锐捷客户端…")

    def _on_detect_nics(self, *_args):
        if self._busy:
            return
        self.worker.detect()

    def apply_detected(self, data):
        if not data.get("ok"):
            self.toast(data.get("message") or "未检测到可用的有线或 WLAN 网卡")
            return
        self._updating = True
        try:
            if data.get("wired_if"):
                self.wired_if_row.set_text(data["wired_if"])
            if data.get("wifi_if"):
                self.wifi_if_row.set_text(data["wifi_if"])
            if data.get("wifi_name"):
                self.wifi_name_row.set_text(data["wifi_name"])
        finally:
            self._updating = False
        self._dirty = True
        wired = data.get("wired_if") or "未找到"
        wifi = data.get("wifi_if") or "未找到"
        self.toast(f"已检测：有线 {wired}，WLAN {wifi}")

    def _maybe_auto_detect(self):
        if self._auto_detect_done or not self._first_run or self._busy:
            return
        if self._client_prompt_dialog is not None:
            return
        self._auto_detect_done = True
        self.worker.detect()

    def _maybe_prompt_client(self, data):
        if self._client_prompt_shown or self._busy or data.get("client_installed"):
            return
        cfg = data.get("config") or {}
        client_dir = os.path.normpath(cfg.get("client_dir") or "")
        if client_dir != os.path.normpath(DEFAULT_CLIENT_DIR):
            # 用户已经指定了其他目录，尊重其配置，不在启动时打扰。
            return
        self._client_prompt_shown = True
        dialog = Adw.AlertDialog()
        dialog.set_heading("默认目录未安装锐捷CLI")
        dialog.set_body("是否现在从华中科技大学官方地址下载并安装？")
        hint = Gtk.Label(
            label="若已自行下载，可在「高级设置→锐捷客户端目录」中指定",
            wrap=True,
            justify=Gtk.Justification.CENTER,
            max_width_chars=36,
        )
        hint.add_css_class("caption")
        hint.add_css_class("dim-label")
        hint.set_margin_top(4)
        hint.set_margin_bottom(4)
        dialog.set_extra_child(hint)
        dialog.add_response("cancel", "取消")
        dialog.add_response("download", "立即下载")
        dialog.set_response_appearance("download", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("download")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_client_prompt_response)
        self._client_prompt_dialog = dialog
        dialog.present(self)

    def _on_client_prompt_response(self, dialog, response):
        self._client_prompt_dialog = None
        dialog.close()
        if response == "download":
            self._on_install_client()
            return
        self.adv_row.set_expanded(True)
        self.toast("请在「高级设置 → 锐捷客户端目录」中指定已下载的客户端目录")
        self._maybe_auto_detect()

    def _on_about(self):
        about = Adw.AboutDialog()
        about.set_application_name(APP_NAME)
        about.set_application_icon(APP_ID)
        about.set_developer_name("京羽")
        about.set_version(VERSION)
        about.set_comments(
            "华中科技大学校园网（锐捷 802.1X）认证工具，GTK4 + libadwaita 图形界面。"
        )
        about.set_website(PROJECT_URL)
        about.set_issue_url(PROJECT_URL + "/issues")
        about.set_developers(["京羽"])
        about.set_copyright("© 2026 京羽")
        about.set_license_type(Gtk.License.MIT_X11)
        about.present(self)

    def _show_text_dialog(self, title, text):
        dialog = Adw.AlertDialog()
        dialog.set_heading(title)

        view = Gtk.TextView()
        view.set_editable(False)
        view.set_cursor_visible(False)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.set_monospace(True)
        view.set_top_margin(8)
        view.set_bottom_margin(8)
        view.set_left_margin(10)
        view.set_right_margin(10)
        view.get_buffer().set_text(text or "（无输出）")

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_width(520)
        scroll.set_min_content_height(300)
        scroll.set_child(view)
        scroll.add_css_class("log-view")

        dialog.set_extra_child(scroll)
        dialog.add_response("close", "关闭")
        dialog.set_close_response("close")
        dialog.connect("response", lambda dlg, _resp: dlg.close())
        dialog.present(self)


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self._window = None
        self.connect("startup", self._on_startup)
        self.connect("activate", self._on_activate)

    def _on_startup(self, *_args):
        Gtk.Window.set_default_icon_name(APP_ID)

    def _on_activate(self, *_args):
        if self._window is None:
            self._window = MainWindow(self)
            self._window.present()
            GLib.timeout_add(300, self._initial_refresh, self._window)
            GLib.timeout_add_seconds(5, self._window._tick)
        else:
            self._window.present()

    @staticmethod
    def _initial_refresh(window):
        window.worker.refresh()
        return False


def gui_main(argv=None):
    app = Application()
    return app.run(argv if argv is not None else [])
