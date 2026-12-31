# FFmpeg source-package snapshot for ZapTux 0.0.4

Ubuntu source package: `ffmpeg` version `7:4.4.2-0ubuntu0.22.04.1` (Jammy). The epoch `7:` is part of the package version but not the filenames. This snapshot is not a determination of complete corresponding source.

Provenance: [Ubuntu's exact source-package listing](https://launchpad.net/ubuntu/+source/ffmpeg/7:4.4.2-0ubuntu0.22.04.1). Original downloaded files:

- [Source descriptor](https://launchpad.net/ubuntu/+archive/primary/+sourcefiles/ffmpeg/7:4.4.2-0ubuntu0.22.04.1/ffmpeg_4.4.2-0ubuntu0.22.04.1.dsc) — 5,669 bytes
- [Upstream archive](https://launchpad.net/ubuntu/+archive/primary/+sourcefiles/ffmpeg/7:4.4.2-0ubuntu0.22.04.1/ffmpeg_4.4.2.orig.tar.xz) — 9,562,968 bytes
- [Upstream detached signature](https://launchpad.net/ubuntu/+archive/primary/+sourcefiles/ffmpeg/7:4.4.2-0ubuntu0.22.04.1/ffmpeg_4.4.2.orig.tar.xz.asc) — 520 bytes
- [Ubuntu packaging archive](https://launchpad.net/ubuntu/+archive/primary/+sourcefiles/ffmpeg/7:4.4.2-0ubuntu0.22.04.1/ffmpeg_4.4.2-0ubuntu0.22.04.1.debian.tar.xz) — 54,484 bytes

The three payloads matched the byte sizes and SHA-256 values in the downloaded descriptor. The descriptor's SHA-256 matched the Ubuntu listing; its size above is the measured download size, not an exact size supplied by the listing. The original downloaded bytes were retained. Neither signature was authenticated: matching an unverified descriptor or listing does not establish authenticity. See `packaging/SOURCE-REVIEW.md` for the unresolved signature, dependency, notice and recipient-delivery review.

Both archives were inspected without extraction: member names were screened for common secret filenames and regular files up to 10 MB for private-key headers and AWS access-key patterns. No candidates were found. This limited check cannot rule out sensitive content.

To unpack the Ubuntu source package and apply its packaging and patches, in a suitable working directory with `dpkg-source` already available, keep all four files together and run:

```sh
dpkg-source -x ffmpeg_4.4.2-0ubuntu0.22.04.1.dsc
```

This command succeeded in a disposable Ubuntu 22.04 container with networking disabled: it unpacked the source and applied both patches. `dpkg-source` warned that the descriptor signature could not be verified because the public key was unavailable. Extraction does not authenticate the source or install build dependencies; review signature warnings separately.

As a separate local check, a safety-filtered extraction followed by `patch --batch --forward --fuzz=0 -p1` applied both patches listed in `debian/patches/series` successfully. The packaging includes `debian/rules`, `debian/control`, package `.install` manifests and other build controls. Its standard amd64 configuration is consistent with the recorded ffprobe configuration, but no build, install or AppImage library-replacement procedure was tested. External build dependencies and complete corresponding-source scope remain unverified.
