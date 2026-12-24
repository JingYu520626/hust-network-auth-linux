PREFIX ?= /usr
DESTDIR ?=

BINDIR = $(DESTDIR)$(PREFIX)/bin
LIBDIR = $(DESTDIR)$(PREFIX)/lib/hust-network-auth-linux
UNITDIR = $(DESTDIR)$(PREFIX)/lib/systemd/system
DATADIR = $(DESTDIR)$(PREFIX)/share
APPDIR = $(DATADIR)/applications
ICONDIR = $(DATADIR)/icons/hicolor/scalable/apps
METAINFODIR = $(DATADIR)/metainfo
POLKITDIR = $(DATADIR)/polkit-1/actions
DOCDIR = $(DATADIR)/doc/hust-network-auth-linux

APP_ID = io.github.jingyu520626.HustNetworkAuth
PYTHON ?= /usr/bin/python3

.PHONY: all check install uninstall

all: check

check:
	$(PYTHON) -m py_compile $(wildcard python/hust_network_auth_linux/*.py)
	$(PYTHON) -c "import xml.dom.minidom as m; m.parse('data/metainfo/$(APP_ID).metainfo.xml'); m.parse('data/polkit/$(APP_ID).policy')"
	@echo "syntax check OK"

install:
	install -d $(BINDIR) $(LIBDIR) $(UNITDIR) $(APPDIR) $(ICONDIR) $(METAINFODIR) $(POLKITDIR) $(DOCDIR)
	cp -r python/hust_network_auth_linux $(LIBDIR)/
	find $(LIBDIR) -name '__pycache__' -type d -prune -exec rm -rf {} +
	find $(LIBDIR) -name '*.pyc' -delete
	install -m 0755 bin/hust-network-auth-linux $(BINDIR)/hust-network-auth-linux
	install -m 0755 bin/hust-netctl $(BINDIR)/hust-netctl
	install -m 0644 data/systemd/hust-8021x.service $(UNITDIR)/hust-8021x.service
	install -m 0644 data/desktop/$(APP_ID).desktop $(APPDIR)/$(APP_ID).desktop
	install -m 0644 data/icons/$(APP_ID).svg $(ICONDIR)/$(APP_ID).svg
	install -m 0644 data/metainfo/$(APP_ID).metainfo.xml $(METAINFODIR)/$(APP_ID).metainfo.xml
	install -m 0644 data/polkit/$(APP_ID).policy $(POLKITDIR)/$(APP_ID).policy
	install -m 0644 data/config/hust-8021x.conf.example $(DOCDIR)/hust-8021x.conf.example

uninstall:
	rm -f $(BINDIR)/hust-network-auth-linux $(BINDIR)/hust-netctl
	rm -rf $(LIBDIR)
	rm -f $(UNITDIR)/hust-8021x.service
	rm -f $(APPDIR)/$(APP_ID).desktop
	rm -f $(ICONDIR)/$(APP_ID).svg
	rm -f $(METAINFODIR)/$(APP_ID).metainfo.xml
	rm -f $(POLKITDIR)/$(APP_ID).policy
	rm -f $(DOCDIR)/hust-8021x.conf.example
	@echo "已卸载程序文件；/etc/hust-8021x.conf 与日志保留"
