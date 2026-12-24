"""HUST 校园网认证 —— GTK4 / libadwaita 图形界面。

同一入口（hust-network-auth-linux）承担三种角色：
  * GUI：直接运行，调用 root helper 完成特权操作；
  * helper：``--helper <command>``，由 GUI 以 root 身份调用，stdin 传入 JSON；
  * 认证服务与命令行切换：``--service`` / ``--netctl on|off|status``。
"""

APP_ID = "io.github.jingyu520626.HustNetworkAuth"
APP_NAME = "校园网认证"
VERSION = "1.0.1"
PROJECT_URL = "https://github.com/JingYu520626/hust-network-auth-linux"
SERVICE_NAME = "hust-8021x.service"
