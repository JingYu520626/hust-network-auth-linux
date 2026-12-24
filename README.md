# 校园网认证（HUST Network Auth for Linux）

华中科技大学校园网锐捷 802.1X 认证工具的 **GTK4 + libadwaita** 图形界面，附带命令行工具 `hust-netctl`。

提供学号密码、认证方式、IP 获取方式、认证服务、无线 SSID 等配置，以及**开机自动认证**、**关闭有线网卡并切换到 WLAN**、状态面板与日志查看；缺少锐捷客户端时会自动从学校官方地址下载安装。

![主界面截图](screenshots/main.png)

## 功能

- 图形界面配置 `rjsupplicant` 的常用参数：
  - 学号 / 密码（`-u` / `-p`）
  - 认证方式：有线 / 无线（`-a`）
  - IP 获取方式：DHCP / 静态（`-d`）
  - 认证服务（`-s`）
  - 无线 SSID（`-I`）
  - 记住密码（`-S`）
  - 锐捷客户端目录
  - 有线网卡、WLAN 网卡与 WLAN 连接配置名
- 首次启动（还没有配置文件时）自动检测有线 / WLAN 网卡与 WLAN 连接配置名；高级设置中也可手动点「检测」重新识别。
- **立即认证**：自动连接有线网卡、启动认证服务并等待结果；失败时自动切回 WLAN。
- **开机自动认证**开关：启用 / 禁用 `hust-8021x.service`。启用后开机时会自动连接有线并认证。
- **关闭有线网卡，使用 WLAN** 开关：停止认证、关闭开机自启、断开有线并切换到 WLAN；关闭开关后恢复有线自动连接并立即认证。
- 状态面板显示认证服务、有线 / WLAN 连接与 IP、最近一次认证结果，以及实时日志。
- 主菜单提供客户端信息（`rjsupplicant -l`）、扫描无线网络（`-w`）、退出后台客户端与关于。启动时若默认目录没有锐捷客户端，会弹窗询问是否立即下载；取消后可在高级设置中自行指定目录。
- 命令行 `hust-netctl` 提供 `auth`、`on` / `off`、`autostart-on/off`、`install-client`、`scan`、`info`、`logs` 等模式，并可直接传入 `-u/-p/-a/-d/-s/-I/-S/-D` 等参数保存配置。

## 依赖

在 Fedora 上安装：

```bash
sudo dnf install python3 python3-gobject gtk4 libadwaita NetworkManager polkit curl iproute iputils procps-ng
```

## 锐捷客户端

锐捷客户端 `rjsupplicant` 是锐捷网络的闭源专有程序，再分发权不明确，因此 RPM **不直接内置它的二进制文件**。软件会在以下时机自动从学校官方地址
`https://ncc.hust.edu.cn/download/linux_v1.32.zip` 下载、解压并安装到软件目录 `/usr/lib/hust-network-auth-linux/rjsupplicant`：

- GUI 启动时检测到默认目录没有客户端，或执行「立即认证」，且客户端缺失时（启动弹窗可取消，之后自行指定目录）；
- 开机认证服务启动时；
- `sudo hust-netctl install-client`。

首次使用需要能够访问互联网（认证前可先用 WLAN 或手机热点联网）。也可以在安装前自行下载该 ZIP 并解压到任意目录，然后在「高级设置 → 锐捷客户端目录」或配置文件的 `RJ_DIR` 中指向包含 `x64/rjsupplicant` 的目录。自动安装后的目录结构为 `<RJ_DIR>/x64/rjsupplicant`。

## 安装

### RPM（Fedora）

从 Releases 下载 RPM（当前提供由 Fedora 45 构建的 noarch 包）：

```bash
sudo dnf install https://github.com/JingYu520626/hust-network-auth-linux/releases/download/v1.0.1/hust-network-auth-linux-1.0.1-1.fc45.noarch.rpm
```

也可以按下面步骤从源码构建：

```bash
sudo dnf install ./hust-network-auth-linux-1.0.1-1.fc45.noarch.rpm
```

### 从源码

```bash
make check
./build_rpm.sh
sudo dnf install ./dist/hust-network-auth-linux-1.0.1-1.fc45.noarch.rpm
```

也可以直接安装到系统目录：

```bash
sudo make install
```

安装后从应用菜单启动「校园网认证」，或运行 `hust-network-auth-linux`。

### DEB（Debian / Ubuntu）

Releases 提供在 Fedora 上交叉构建的 noarch `.deb`：

```bash
curl -LO https://github.com/JingYu520626/hust-network-auth-linux/releases/download/v1.0.1/hust-network-auth-linux_1.0.1_all.deb
sudo apt install ./hust-network-auth-linux_1.0.1_all.deb
```

下面是从源码自行构建 `.deb` 的步骤（产物不会自动上传）。

本程序使用 `Adw.ToolbarView` 等 API，需要 **GTK 4.10 / libadwaita 1.4 或更新版本**（Ubuntu 24.04、Debian 13 及更新版本）。Debian 12、Ubuntu 22.04 的 libadwaita 太旧，无法运行。

安装构建与运行依赖：

```bash
sudo apt update
sudo apt install -y make python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 \
  network-manager polkitd pkexec curl iproute2 iputils-ping procps
```

在仓库根目录执行：

```bash
make check
rm -rf build/deb
make install DESTDIR="$PWD/build/deb/pkg" PREFIX=/usr
mkdir -p build/deb/pkg/DEBIAN

cat > build/deb/pkg/DEBIAN/control <<'EOF'
Package: hust-network-auth-linux
Version: 1.0.1
Architecture: all
Maintainer: JingYu520626 <JingYu520626@users.noreply.github.com>
Depends: python3, python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, network-manager, polkitd, pkexec, curl, iproute2, iputils-ping, procps
Section: net
Priority: optional
Description: HUST campus network Ruijie 802.1X authentication GUI
 GTK4 + libadwaita front-end for the HUST campus network Ruijie
 802.1X client, with boot autostart and WLAN switching.
EOF

cat > build/deb/pkg/DEBIAN/postinst <<'EOF'
#!/bin/sh
set -e
if [ ! -e /etc/hust-8021x.conf ]; then
    install -m 0600 -o root -g root /dev/null /etc/hust-8021x.conf
fi
systemctl daemon-reload >/dev/null 2>&1 || true
update-desktop-database -q /usr/share/applications 2>/dev/null || true
gtk-update-icon-cache -q -t /usr/share/icons/hicolor 2>/dev/null || true
EOF
chmod 0755 build/deb/pkg/DEBIAN/postinst

mkdir -p dist
dpkg-deb --root-owner-group --build build/deb/pkg dist/hust-network-auth-linux_1.0.1_all.deb
sudo apt install ./dist/hust-network-auth-linux_1.0.1_all.deb
```

`Version` 与输出文件名末尾的 `1.0.1` 要和 `hust-network-auth-linux.spec` 的 `Version` 一致。

### Arch Linux（PKGBUILD，自行构建）

> 同样不提供预编译包；`makepkg` 必须在 Arch 上以普通用户运行，不能加 `sudo`。

在空的构建目录中创建 `PKGBUILD` 后执行 `makepkg -si`：

```bash
mkdir -p hust-network-auth-linux-arch
cd hust-network-auth-linux-arch

cat > PKGBUILD <<'EOF'
pkgname=hust-network-auth-linux
pkgver=1.0.1
pkgrel=1
pkgdesc="HUST campus network Ruijie 802.1X authentication GUI (GTK4/libadwaita)"
arch=('any')
url="https://github.com/JingYu520626/hust-network-auth-linux"
license=('MIT')
depends=('python' 'python-gobject' 'gtk4' 'libadwaita' 'networkmanager' 'polkit' 'curl' 'iproute2' 'iputils' 'procps-ng')
source=("$pkgname-$pkgver.tar.gz::$url/archive/refs/heads/main.tar.gz")
sha256sums=('SKIP')

build() {
    cd "$srcdir/hust-network-auth-linux-main"
    make check
}

package() {
    cd "$srcdir/hust-network-auth-linux-main"
    make install DESTDIR="$pkgdir" PREFIX=/usr
    install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
EOF

makepkg -si
```

`sha256sums=('SKIP')` 方便首次复制；需要校验时可把 `sha256sums` 替换为 `makepkg -g` 的输出。

## 首次使用

1. 启动「校园网认证」，填写学号与密码。
2. 确认认证方式和网卡名；首次启动会自动检测有线 / WLAN 网卡，也可在「高级设置」中手动修改。
3. 点击「保存配置」，或直接点击「立即认证」（执行操作前会自动保存）。
4. 如需开机自动认证，打开「开机自动认证」开关。
5. 需要临时改用 WLAN 时，打开「关闭有线网卡，使用 WLAN」开关。

## 命令行

```text
hust-netctl status            显示状态（默认）
hust-netctl auth              立即认证（不改变开机自启；失败时切回 WLAN）
hust-netctl on                启用开机自启并立即认证；失败时切回 WLAN 并关闭自启
hust-netctl off               关闭认证与开机自启，断开有线并切回 WLAN
hust-netctl autostart-on      只启用开机自动认证（也可写 autostart on）
hust-netctl autostart-off     只关闭开机自动认证（也可写 autostart off）
hust-netctl start|stop|restart 操作 systemd 服务
hust-netctl quit              停止服务并退出后台锐捷客户端
hust-netctl scan              扫描无线网络（rjsupplicant -w）
hust-netctl info              客户端信息（rjsupplicant -l）
hust-netctl install-client    下载并安装锐捷客户端（需联网）
hust-netctl logs              最近日志
```

`on` / `off` / `auth` 认证失败时返回退出码 3。

配置选项会写入 `/etc/hust-8021x.conf`（需 root），例如：

```bash
sudo hust-netctl -u U202300000 -p '你的密码' -a 1 -d 1 -s internet -S 1   # 仅保存
sudo hust-netctl -u U202300000 -p '你的密码' auth                        # 保存并认证
sudo hust-netctl --wired-if enp4s0 --wifi-if wlp5s0 --wifi-name HUST_WIRELESS
```

## 配置文件

`/etc/hust-8021x.conf`（`root:root`、`0600`，键值采用 shell 风格）：

| 键 | 含义 | 默认 |
| --- | --- | --- |
| `RJ_USER` / `RJ_PASS` | 学号 / 密码 | 空 |
| `RJ_IFACE` | 认证网卡（`-n`）；GUI 会按认证方式自动取有线 / WLAN 网卡 | `enp4s0` |
| `RJ_AUTH` | 0 无线 / 1 有线（`-a`） | `1` |
| `RJ_DHCP` | 0 静态 / 1 DHCP（`-d`） | `1` |
| `RJ_SERVICE` | 认证服务（`-s`） | `internet` |
| `RJ_SSID` | 无线 SSID（`-I`） | 空 |
| `RJ_SAVE` | 记住密码（`-S`） | `1` |
| `RJ_DIR` | 锐捷客户端目录 | `/usr/lib/hust-network-auth-linux/rjsupplicant` |
| `WIRED_IF` | 有线网卡 | `enp4s0` |
| `WIFI_IF` | WLAN 网卡 | `wlp5s0` |
| `WIFI_NAME` | NetworkManager 中的 WLAN 连接配置名 | `HUST_WIRELESS` |

配置里的密码与学号以明文保存（`rjsupplicant -p` 需要明文），文件权限为 `0600`，仅 root 可读。

## 实现要点与权限

- GUI 以普通用户运行，优先用 `sudo -n` 调用 `/usr/bin/hust-network-auth-linux --helper <命令>`；不可用时通过 `pkexec` 请求 Polkit 授权。请求与结果走 JSON；Polkit 动作定义在 `/usr/share/polkit-1/actions/`，可见范围由系统策略决定。
- 客户端自动下载使用 HTTPS，并带浏览器 User-Agent 与 Referer（学校服务器对裸请求返回 403）。解压前会检查 ZIP 路径穿越与大小上限，安装时跳过已存在且可执行的客户端；下载失败会在认证流程中作为普通失败处理并切回 WLAN。
- `hust-8021x.service` 为 `Type=simple`，执行 `hust-network-auth-linux --service`。服务启动后按配置认证；成功则等待客户端退出后重试，失败按 45 秒退避（非认证时段、密码错误等 5 分钟退避）并持续重试。
- 「关闭有线网卡」实际是停止认证、关闭开机自启、`nmcli connection modify <有线配置> connection.autoconnect no`、`nmcli device disconnect`，再启用并连接 WLAN；并非 `ip link set down`，以便之后能自动恢复。
- 界面操作失败（包括密码错误、当前非认证时段、网线未插）时自动停止认证并切回 WLAN；认证成功后会重新启动 NetworkManager 并做联网自检。
- 日志：`/var/log/hust-8021x.log`（认证服务）与 `/var/log/hust-netctl.log`（切换 / 认证流程），界面「运行日志」可查看。
- 图标取自华中科技大学校史馆标志图形，由项目作者重绘为矢量图，仅供本工具使用。

## 开发与测试

```bash
make check
HUST_NETWORK_AUTH_LIB="$PWD/python" ./bin/hust-network-auth-linux        # 直接以当前用户启动 GUI
HUST_NETWORK_AUTH_LIB="$PWD/python" ./bin/hust-netctl status      # 需要 root 的操作用 sudo
sudo ./build_rpm.sh                                              # 生成 rpm 到 dist/
```

## 许可

[MIT](LICENSE)
