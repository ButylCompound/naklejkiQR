#!/bin/sh
set -eu
umask 022
cd "$(dirname "$0")"
staging=$(mktemp -d)
chmod 755 "$staging"
trap 'rm -rf "$staging"' EXIT HUP INT TERM
mkdir -p "$staging/DEBIAN" "$staging/usr/lib/generator-naklejek"     "$staging/usr/share/generator-naklejek" "$staging/usr/share/applications" "$staging/usr/bin"
install -m 644 debian/control "$staging/DEBIAN/control"
install -m 644 gui.py label_generator.py label_utils.py "$staging/usr/lib/generator-naklejek/"
install -m 644 sticker_template.tex logo.png "$staging/usr/share/generator-naklejek/"
install -m 755 debian/generator-naklejek "$staging/usr/bin/generator-naklejek"
install -m 644 debian/generator-naklejek.desktop "$staging/usr/share/applications/"
install -d "$staging/usr/share/icons/hicolor/256x256/apps"
install -m 644 debian/generator-naklejek.png "$staging/usr/share/icons/hicolor/256x256/apps/"
mkdir -p dist
dpkg-deb --root-owner-group --build "$staging" dist/generator-naklejek-produkcja.deb
