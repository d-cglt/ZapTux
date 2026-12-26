#!/bin/bash
# Run only in a disposable Ubuntu 22.04 container, with /src and /inputs read-only
# and a new, empty /out. The base image must already provide Python 3.10;
# the compiler toolchain is installed inside the disposable container.
# Input hashes do not authenticate upstream provenance. APT and the image are not locked;
# source files can still change while building, so this is not hermetic.
set -euo pipefail
[ -e /run/.containerenv ] || [ -e /.dockerenv ] || { echo 'Disposable container required' >&2; exit 1; }
. /etc/os-release
[ "$ID" = ubuntu ] && [ "$VERSION_ID" = 22.04 ] && [ "$(uname -m)" = x86_64 ] || { echo 'Ubuntu 22.04 x86_64 required' >&2; exit 1; }
[ -d /out ] && [ -z "$(ls -A /out)" ] || { echo '/out must be a new empty directory' >&2; exit 1; }
command -v python3 >/dev/null && python3 -I -c 'import sys; assert sys.version_info[:2] == (3, 10)' || { echo 'Base image must provide Python 3.10' >&2; exit 1; }
exec > >(tee /out/build.log) 2>&1
export DEBIAN_FRONTEND=noninteractive
unset PYTHONPATH PYTHONHOME
work=$(mktemp -d /tmp/zaptux-ubuntu-build.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
printf '%s\n' 'Experimental build: APT and image provenance are not locked or authenticated.'
date -u
cat /etc/os-release
# The final publisher uses hard links; fail before downloads and compilation.
python3 -I /src/packaging/ubuntu-build-support.py output /out/ZapTux-ubuntu2204-x86_64.AppImage
(cd /inputs && sha256sum -c /src/packaging/ubuntu-2204-inputs.sha256)
cp /src/packaging/ubuntu-2204-inputs.sha256 /out/input-sha256.txt
# Reject source symlinks: the general builder follows them but this manifest
# cannot otherwise guarantee their targets are covered.
python3 -I /src/packaging/ubuntu-build-support.py manifest /src > /out/source-sha256.txt
apt-get update -qq
packages=(build-essential python3-pip ninja-build pkg-config curl xz-utils squashfs-tools ffmpeg libavcodec-dev libavdevice-dev libavfilter-dev libavformat-dev libavutil-dev libswresample-dev libswscale-dev libass-dev libpulse-dev libasound2-dev libgl-dev libegl1 libegl-dev libx11-dev libxss-dev libxext-dev libxinerama-dev libxpresent-dev libxrandr-dev liblua5.2-dev libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-shape0 libxcb-xkb1 libxkbcommon-x11-0)
mkdir /out/apt-archives "$work/wheels" "$work/app-python" "$work/streamlink" "$work/meson"
apt-get install --download-only -y --no-install-recommends "${packages[@]}" > /out/apt-download.log 2>&1
# Container images commonly delete the archive cache after dpkg runs.
shopt -s nullglob
archives=(/var/cache/apt/archives/*.deb)
if (( ${#archives[@]} )); then
    cp -a "${archives[@]}" /out/apt-archives/
    (cd /out/apt-archives && sha256sum ./*.deb) > /out/apt-archive-sha256.txt
else
    echo 'No APT archives downloaded; packages already in the image are not retained.' > /out/apt-archive-sha256.txt
fi
apt-get install -y --no-install-recommends "${packages[@]}" > /out/apt-install.log 2>&1
dpkg-query -W -f='${binary:Package}\t${Version}\t${Architecture}\n' | sort > /out/dpkg-versions.tsv
# Copy only verified wheels, so pip cannot choose an unrecorded file.
while read -r hash file; do
    case "$file" in wheels/*) cp "/inputs/$file" "$work/wheels/" ;; esac
done < /src/packaging/ubuntu-2204-inputs.sha256
grep '  wheels/' /src/packaging/ubuntu-2204-inputs.sha256 | (cd "$work" && sha256sum -c -)
pip_isolated() { PIP_CONFIG_FILE=/dev/null python3 -I -m pip --isolated --disable-pip-version-check "$@"; }
pip_install() { pip_isolated install --no-cache-dir --no-index --ignore-installed --find-links "$work/wheels" "$@"; }
pip_install --target "$work/meson" 'meson==1.3.2'
pip_install --target "$work/app-python" 'PySide6-Essentials==6.8.3' 'yt-dlp==2026.10.21' 'yt-dlp-ejs==0.8.0'
pip_install --target "$work/streamlink" 'streamlink==8.6.3'
cp "$work/app-python/yt_dlp_ejs-0.8.0.dist-info/METADATA" /out/yt-dlp-ejs-METADATA
cp "$work/app-python/yt_dlp_ejs-0.8.0.dist-info/licenses/LICENSE" /out/yt-dlp-ejs-LICENSE
pip_isolated list --path "$work/app-python" --format freeze > /out/app-python-versions.txt
pip_isolated list --path "$work/streamlink" --format freeze > /out/streamlink-versions.txt
tar -xf /inputs/node-v22.15.0-linux-x64.tar.xz -C "$work"
install -m 755 "$work/node-v22.15.0-linux-x64/bin/node" /usr/local/bin/node
cp "$work/node-v22.15.0-linux-x64/LICENSE" /out/node-LICENSE
tar -xzf /inputs/mpv-0.36.0.tar.gz -C "$work"
meson() { PYTHONPATH="$work/meson" python3 -s -m mesonbuild.mesonmain "$@"; }
meson setup "$work/mpv-build" "$work/mpv-0.36.0" --prefix=/usr/local --libdir=lib -Dgpl=true -Dlibmpv=true -Dlua=lua52 -Djavascript=disabled -Dmanpage-build=disabled -Dgl=enabled -Dplain-gl=enabled -Dx11=enabled -Degl=enabled -Degl-x11=enabled -Dpulse=enabled -Dalsa=enabled | tee /out/mpv-configure.log
meson compile -C "$work/mpv-build" -j 4
meson install -C "$work/mpv-build"
ldconfig
cp "$work/mpv-0.36.0/Copyright" /out/mpv-Copyright
cp "$work/mpv-build/meson-logs/meson-log.txt" /out/mpv-meson-log.txt
cat > /usr/local/bin/qtpaths6 <<EOF
#!/bin/sh
[ "\$1" = --plugin-dir ] || exit 2
printf '%s\n' '$work/app-python/PySide6/Qt/plugins'
EOF
chmod 755 /usr/local/bin/qtpaths6
export PYTHONPATH="$work/app-python"
export LD_LIBRARY_PATH="$work/app-python/PySide6/Qt/lib:/usr/local/lib"
python3 /src/packaging/build-appimage.py --runtime /inputs/runtime-x86_64 --streamlink-site "$work/streamlink" --mpv-notice-source "$work/mpv-0.36.0" --output /out/ZapTux-ubuntu2204-x86_64.AppImage
sha256sum /out/ZapTux-ubuntu2204-x86_64.AppImage > /out/artifact-sha256.txt
# A failed or timed-out check leaves the artifact for diagnosis but fails the build.
python3 -I /src/packaging/ubuntu-build-support.py check /out/ZapTux-ubuntu2204-x86_64.AppImage 2>&1 | tee /out/package-check.log
python3 -I /src/packaging/ubuntu-build-support.py manifest /src > /out/source-after-sha256.txt
cmp /out/source-sha256.txt /out/source-after-sha256.txt || { echo 'Source changed during build' >&2; exit 1; }
