#!/bin/sh
# 构建可安装的 RPM（输出到 dist/）。需要 rpmbuild（dnf install rpm-build）。
set -eu
cd "$(dirname "$0")"

NAME=hust-network-auth-linux
VERSION=$(sed -n 's/^Version:[[:space:]]*//p' "${NAME}.spec" | head -n 1)
[ -n "$VERSION" ] || { echo "无法从 spec 读取 Version" >&2; exit 1; }

BUILD_DIR="$PWD/build"
rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR" dist

tar \
    --exclude='./.git' \
    --exclude='./build' \
    --exclude='./dist' \
    --exclude='*/__pycache__' \
    --exclude='*.pyc' \
    --transform "s,^\.,${NAME}-${VERSION}," \
    -czf "$BUILD_DIR/${NAME}-${VERSION}.tar.gz" .

rpmbuild -bb \
    --define "_topdir $BUILD_DIR/rpmbuild" \
    --define "_sourcedir $BUILD_DIR" \
    "${NAME}.spec"

find "$BUILD_DIR/rpmbuild/RPMS" -name '*.rpm' -exec cp -v {} dist/ \;
