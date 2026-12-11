#!/bin/sh
# Builds one Debian package per GUI version into dist/deb; the packages install side by side and share one working folder.
set -eu
umask 022
cd "$(dirname "$0")"
version=1.4
mkdir -p dist/deb
build() {
  variant=$1 entry=$2 title=$3 description=$4
  package="generator-naklejek-$variant"
  staging=$(mktemp -d)
  chmod 755 "$staging"
  lib="$staging/usr/lib/$package" share="$staging/usr/share/$package"
  mkdir -p "$staging/DEBIAN" "$lib" "$share" "$staging/usr/bin" "$staging/usr/share/applications" "$staging/usr/share/icons/hicolor/256x256/apps"
  cat > "$staging/DEBIAN/control" <<CONTROL
Package: $package
Version: $version
Section: utils
Priority: optional
Architecture: all
Maintainer: Almara
Depends: python3, python3-tk, python3-jinja2, python3-qrcode, python3-pil, texlive-latex-base, texlive-latex-recommended, lmodern, cups, cups-client
Description: Generator etykiet QR — $title
 $description
CONTROL
  install -m 644 gui.py label_generator.py label_utils.py name_lists.py print_log.py "$lib/"
  [ "$entry" = gui.py ] || install -m 644 "$entry" "$lib/"
  install -m 644 sticker_template.tex sticker_template_lots.tex logo.png "$share/"
  cat > "$staging/usr/bin/$package" <<LAUNCHER
#!/bin/sh
set -eu
work_dir="\${XDG_DATA_HOME:-\$HOME/.local/share}/generator-naklejek"
mkdir -p "\$work_dir"
cp /usr/share/$package/sticker_template.tex /usr/share/$package/sticker_template_lots.tex /usr/share/$package/logo.png "\$work_dir/"
cd "\$work_dir"
exec /usr/bin/python3 /usr/lib/$package/$entry
LAUNCHER
  chmod 755 "$staging/usr/bin/$package"
  cat > "$staging/usr/share/applications/$package.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Generator naklejek — $title
Comment=Generowanie i drukowanie etykiet QR
Exec=$package
Icon=$package
Terminal=false
Categories=Office;
DESKTOP
  install -m 644 debian/generator-naklejek.png "$staging/usr/share/icons/hicolor/256x256/apps/$package.png"
  dpkg-deb --root-owner-group --build "$staging" "dist/deb/$package.deb"
  rm -rf "$staging"
}
build produkcja gui.py Produkcja "Etykiety produkcyjne 100 x 60 mm drukowane na drukarkach CUPS."
build biuro gui_office.py Biuro "Etykiety biurowe 100 x 60 lub 100 x 150 mm drukowane na drukarkach CUPS."
build paczki gui_packs.py Opakowania "Etykiety dla opakowań surowców, także z numerami partii, drukowane na drukarkach CUPS."
