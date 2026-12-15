#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-1.0.0}"
VERSION="${VERSION#v}"
PKG_NAME="kitty-zoxide-sessions"
STAGE_DIR="build/${PKG_NAME}_${VERSION}_all"

rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR/DEBIAN" \
         "$STAGE_DIR/usr/bin" \
         "$STAGE_DIR/usr/share/${PKG_NAME}"

if [ -f "kitty-zoxide-sessions.py" ]; then
  SRC_SCRIPT="kitty-zoxide-sessions.py"
elif [ -f "kitty-zoxide-sessions" ]; then
  SRC_SCRIPT="kitty-zoxide-sessions"
else
  echo "Error: kitty-zoxide-sessions(.py) not found in repository root" >&2
  exit 1
fi

cp "$SRC_SCRIPT" "$STAGE_DIR/usr/share/${PKG_NAME}/kitty-zoxide-sessions.py"
chmod 755 "$STAGE_DIR/usr/share/${PKG_NAME}/kitty-zoxide-sessions.py"

if [ -f "default.kitty-session" ]; then
  cp "default.kitty-session" "$STAGE_DIR/usr/share/${PKG_NAME}/default.kitty-session"
  chmod 644 "$STAGE_DIR/usr/share/${PKG_NAME}/default.kitty-session"
fi

ln -s "../share/${PKG_NAME}/kitty-zoxide-sessions.py" \
      "$STAGE_DIR/usr/bin/${PKG_NAME}"

cat <<CTRL > "$STAGE_DIR/DEBIAN/control"
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.10), fzf, zoxide
Recommends: kitty
Maintainer: brozi <brozi@localhost>
Description: Fuzzy session manager for Kitty terminal using zoxide
 Manage, create, edit, and launch Kitty sessions from zoxide directory
 entries with customizable session templates.
CTRL
chmod 644 "$STAGE_DIR/DEBIAN/control"

dpkg-deb --root-owner-group --build "$STAGE_DIR" "${PKG_NAME}_${VERSION}_all.deb"
