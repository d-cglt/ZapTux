# Third-party source and notice review

This review is incomplete and is not legal clearance or a complete corresponding-source offer. Checks are artifact-specific and apply only to the release identified in each section.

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

## FFmpeg in release 0.0.4

The retained AppImage matched GitHub's published release-asset digest; the public asset was not independently downloaded. Its seven bundled FFmpeg libraries (`libavcodec`, `libavdevice`, `libavfilter`, `libavformat`, `libavutil`, `libswresample` and `libswscale`) each matched the file content of the corresponding retained Ubuntu amd64 binary package at version `7:4.4.2-0ubuntu0.22.04.1`. This does not authenticate the retained packages or establish which libraries are selected at runtime.

The [Ubuntu source-package page](https://launchpad.net/ubuntu/+source/ffmpeg/7:4.4.2-0ubuntu0.22.04.1), source descriptor, upstream source archive and Ubuntu packaging/patch archive were anonymously accessible. The downloaded upstream and packaging archives matched the retrieved descriptor's sizes and SHA-256 values. The packaging archive's patch series listed two ARM-specific patches. Neither the descriptor signature nor the upstream detached signature was verified; matching an unverified descriptor establishes consistency, not authenticity. These checks do not establish complete corresponding source, applicable notices or recipient delivery obligations for the AppImage.

### Recipient access and notices

The 0.0.4 release description now directly links the identified Ubuntu FFmpeg source-package page and identifies the observed GPL-enabled build, while noting that source delivery and notices remain under review. The page lists both the upstream source archive and Ubuntu packaging/patch archive. The tagged README links an older review, which points indirectly to the Ubuntu page as a 0.0.3 lead rather than identifying the 0.0.4 library match above. The tagged 0.0.4 review predates the detailed findings in this document.

A targeted inspection of the release-matching AppImage's filenames, mpv notices and selected bundled README and notice text found no FFmpeg-specific source instructions or clearly labeled FFmpeg license file. It was not an exhaustive search and did not verify notices for transitive dependencies. The release-matching `ffprobe` and `libpostproc.so.55` also matched retained Ubuntu binary package files at version `7:4.4.2-0ubuntu0.22.04.1`. The matching `ffprobe -L` reports GPL version 2 or later; its configuration includes `--enable-gpl` and `--enable-shared`, without `--enable-version3` or `--enable-nonfree`. This does not resolve terms for every enabled component or dependency.

Recipient-facing materials in this repository are `packaging/FFMPEG-0.0.4-NOTICE.txt`, the full retained Ubuntu package copyright file `packaging/FFMPEG-0.0.4-COPYRIGHT.txt`, and GPL version 2 text `packaging/FFMPEG-0.0.4-GPL-2.txt`. They are not included in the released AppImage. The notice includes the matching configuration and source-package reference; these materials alone do not provide complete corresponding source or establish compliance. Determine the applicable notices and a practical recipient-facing delivery mechanism; simply adding a link would not establish complete source delivery.

### Source snapshot

The repository snapshot at `packaging/ffmpeg-source/0.0.4/` retains the source descriptor, upstream archive and detached signature, and Ubuntu packaging archive. The payload sizes and SHA-256 values matched the descriptor, whose SHA-256 matched the Ubuntu listing; neither signature was authenticated. A safety-filtered temporary extraction and application of both patches in the Ubuntu series succeeded. The packaging contains `debian/rules`, `debian/control` and package `.install` manifests; its standard amd64 configuration is consistent with the recorded `ffprobe` configuration. External build dependencies, a package build and AppImage installation or replacement were not verified. The snapshot was also unpacked successfully with `dpkg-source -x` in a disposable Ubuntu 22.04 container without network access; both patches applied. The tool warned that it could not verify the descriptor signature because the public key was unavailable.

The 0.0.4 release description links to the commit-pinned snapshot. An anonymous check downloaded all four package files and the README from that commit; their sizes and hashes matched the local snapshot, and the three payloads matched the descriptor. This establishes access from the test environment at that time, not signature authenticity or long-term availability. Whether the snapshot is complete corresponding source, repository-hosted delivery meets applicable terms, and which related components and notices are required remain open.

### Signature verification attempt

An isolated `gpgv` check of the Ubuntu descriptor with an empty keyring returned `NO_PUBKEY`, not a signature-validity result. The signature claims fingerprint `0ADCB2CFA6B3532E80641CD2906788EB31A737FF`; Ubuntu's public keyserver associates it with the upload sponsor and reports it revoked on 2026-12-14. An independently authenticated historical upload-key binding and the implications of the reported revocation remain unverified. A follow-up descriptor download timed out before the signature could be checked against the retrieved key.

[FFmpeg's official download page](https://ffmpeg.org/download.html) identifies release-signing fingerprint `FCF986EA15E6E293A5644F10B4322F04D67658D8`, and the key downloaded from the same official domain had that fingerprint. The detached signature was not checked: the archive download failed during this attempt. Key identity was not independently authenticated through a separate trust channel. Neither outcome establishes a bad signature or source authenticity; both signature checks remain open.

## Remaining review

- Verify mpv's complete corresponding source, build inputs, applicable notices and practical recipient access.
- Inventory and review transitive and dynamically loaded dependencies, host-selected graphics components, actual runtime resolution and bundled assets for the released AppImage.
- Check exact source, patches, licenses, notices and recipient access for all applicable components, including vendored material and the AppImage runtime.
- Review applicable installation, replacement and relinking obligations; obtain qualified advice where needed.
- Repeat the appropriate artifact-specific review for changed or rebuilt distributions.

The direct dependency list and tagged recipe are starting points, not a complete dependency, notice or source audit.
