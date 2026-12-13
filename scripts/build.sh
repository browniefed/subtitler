#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
version=0.1.0
mkdir -p .build dist
stage=$(mktemp -d .build/release.XXXXXX)
app="$stage/Subtitler.app"
res="$app/Contents/Resources"
mkdir -p "$res/engine" "$app/Contents/MacOS" "$stage/AppIcon.iconset"
swift scripts/Icon.swift "$stage/AppIcon.iconset"
iconutil -c icns "$stage/AppIcon.iconset" -o "$res/AppIcon.icns"
swiftc -O -parse-as-library -target arm64-apple-macos14.0 -file-prefix-map "$PWD"=. Sources/Subtitler.swift -o "$app/Contents/MacOS/Subtitler"
cp engine/{audit,cli,scanner,setup_models,translate,worker}.py "$res/engine/"
cp subtitler "$res/"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Subtitler</string>
<key>CFBundleExecutable</key><string>Subtitler</string>
<key>CFBundleIdentifier</key><string>com.github.browniefed.subtitler</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundleShortVersionString</key><string>$version</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>NSRemovableVolumesUsageDescription</key><string>Scan selected folders and create requested subtitles beside videos.</string>
</dict></plist>
PLIST
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
name="Subtitler-$version-macOS-arm64.zip"
(cd "$stage" && /usr/bin/zip -Xqr "$name" Subtitler.app)
cp "$stage/$name" dist/
(cd dist && shasum -a 256 "$name" > "$name.sha256")
echo "Built $app and dist/$name"
cli="subtitler-cli-$version-macos.tar.gz"
mkdir -p "$stage/subtitler-cli"
cp -R "$res/engine" "$res/subtitler" README.md AGENTS.md "$stage/subtitler-cli/"
python3 scripts/package_cli.py "$stage/subtitler-cli" "dist/$cli"
(cd dist && shasum -a 256 "$cli" > "$cli.sha256")
