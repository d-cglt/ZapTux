# Third-party source and notice review

This review is incomplete and is not legal clearance or a complete corresponding-source offer. The checks below apply to the released 0.0.3 AppImage, not automatically to other builds.

## mpv in release 0.0.3

The AppImage contains `usr/bin/mpv`, `usr/lib/libmpv.so.2`, and the mpv `Copyright`, `LICENSE.GPL` and `LICENSE.LGPL` notices under `usr/share/licenses/mpv/`. The notices matched those in the retained mpv 0.36.0 source input. The recorded build configuration enabled both GPL mode and libmpv.

All 775 regular files in that input matched the public [upstream mpv v0.36.0 source archive](https://api.github.com/repos/mpv-player/mpv/tarball/v0.36.0), with no additional regular files in either archive. This comparison did not verify file modes, symlinks, provenance authentication or complete corresponding source for the distributed binary.

The public 0.0.3 tag provides the [Ubuntu build recipe](https://github.com/d-cglt/ZapTux/blob/0.0.3/packaging/build-ubuntu-2204.sh) and [input hashes](https://github.com/d-cglt/ZapTux/blob/0.0.3/packaging/ubuntu-2204-inputs.sha256). These, `packaging/ubuntu-build-support.py` and `packaging/build-appimage.py` matched the retained pre-build manifest. This four-file comparison does not establish a reproducible build or a complete source-delivery mechanism.

### Recipient access check — 2026-12-28

The public upstream mpv v0.36.0 source tree and archive were reachable; an anonymous archive download returned HTTP 200. This access check did not save or compare the downloaded archive; the earlier regular-file comparison is described above. The public tagged recipe and input hashes were also reachable. The recipe specifies Meson 1.3.2 and mpv configuration options, but expects pre-supplied inputs and does not lock the Ubuntu base image or APT packages.

The current repository README and the 0.0.3 release description link to the mpv source, tagged recipe and input hashes; the release links were added after this access check. The README at the 0.0.3 tag does not contain those links.

The original input archive and recorded build and Meson logs are retained locally; their public availability has not been established. Exact dependency source packages and patches, complete build inputs and recipient instructions have not been verified. In particular, reachable upstream mpv files and a recipe are not proof that all corresponding source is available or that distribution obligations are met. Decide and verify an appropriate recipient-facing delivery mechanism and review the applicable obligations before closing this item.

### Direct mpv dependencies

The released `mpv` executable and `libmpv.so.2` have the same direct ELF `DT_NEEDED` entries:

- FFmpeg: `libavcodec.so.58`, `libavfilter.so.7`, `libavformat.so.58`, `libavutil.so.56`, `libavdevice.so.58`, `libswresample.so.3`, `libswscale.so.5`.
- Subtitles, scripting and compression: `libass.so.9`, `liblua5.2.so.0`, `libz.so.1`.
- Audio: `libasound.so.2`, `libpulse.so.0`.
- Graphics and windowing: `libX11.so.6`, `libXss.so.1`, `libXext.so.6`, `libXinerama.so.1`, `libXpresent.so.1`, `libXrandr.so.2`, `libEGL.so.1`.
- C runtime: `libc.so.6`, `libm.so.6`.

The recorded build configuration detected libass 0.15.2, Lua 5.2.0, zlib 1.2.11, ALSA 1.2.6.1 and PulseAudio 15.99.1; FFmpeg library versions were `58.134.100` (avcodec), `7.110.100` (avfilter), `58.76.100` (avformat), `56.70.100` (avutil), `58.13.100` (avdevice), `3.9.100` (swresample) and `5.9.100` (swscale). These build-time detections do not independently identify every runtime library.

### FFmpeg source-package lead

Retained Ubuntu package records list FFmpeg `7:4.4.2-0ubuntu0.22.04.1` for the relevant runtime and development packages. The [matching Ubuntu source-package page](https://launchpad.net/ubuntu/+source/ffmpeg/7:4.4.2-0ubuntu0.22.04.1) was reachable and lists upstream source, Ubuntu packaging and patches, a source descriptor and a signature. The listed files were not downloaded or checked. The records inspected have not yet been conclusively tied to the released artifact, nor have its bundled libraries been compared to those packages. This is a source lead, not proof of corresponding-source delivery.

## Remaining review

- Verify mpv's complete corresponding source, build inputs, applicable notices and practical recipient access.
- Inventory and review transitive and dynamically loaded dependencies, host-selected graphics components, actual runtime resolution and bundled assets for the released AppImage.
- Check exact source, patches, licenses, notices and recipient access for all applicable components, including vendored material and the AppImage runtime.
- Review applicable installation, replacement and relinking obligations; obtain qualified advice where needed.
- Repeat the appropriate artifact-specific review for changed or rebuilt distributions.

The direct dependency list and tagged recipe are starting points, not a complete dependency, notice or source audit.
