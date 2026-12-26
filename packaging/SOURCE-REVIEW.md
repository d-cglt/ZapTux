# Candidate source and license review — not clearance

## Release context

The 0.0.3 beta is public and marked as the latest regular release. Its tested graphics-fix AppImage is identified in the [roadmap](../ROADMAP.md); the release asset is named `zaptux-0.0.3-linux-x86_64.appimage`. Fedora and Ubuntu VM graphics checks do not establish hardware decoding, audio or online playback. Software and Software (low) have not been fully tested on Ubuntu.

The reviews below are historical and artifact-specific: publication does not resolve their findings or constitute license clearance. The essential third-party notice and source review, including recipient access, remains incomplete. The earlier 0.0.3 candidate discussed immediately below is not the tested graphics-fix artifact.

## Ubuntu 0.0.3 GPL-mode candidate — notice gap

The candidate at `build/ubuntu-2204-003-candidate-20261221/` has SHA-256
`b403847d39f3584a20c8339d80b253e5ee0ecfd49f57fd8b714c4042e4bc2235`.
Its recorded mpv input is the locally retained
`build/ubuntu-2204-ejs-inputs-20261219/mpv-0.36.0.tar.gz` (SHA-256
`29abc44f8ebee013bb2f9fe14d80b30db19b534c679056e4851ceadf5a5e8bf6`).
The archive contains `Copyright`, `LICENSE.GPL` and `LICENSE.LGPL`; the first
identifies default mpv as GPL-2-or-later and describes other file licenses and
possible dependency effects. The candidate's configure log records `gpl=true`.
The separately retained `mpv-Copyright` is not a full GPL text, and the prior
payload pathname search did not find these mpv texts. See the candidate's
`MPV-INSPECTION.md` for scope and binary evidence.

The Ubuntu recipe now directs the builder to copy those three unmodified files
from the same extracted source tree used for Meson to `usr/share/licenses/mpv/`
in future images. The existing candidate is not modified, and this recipe change
has not been built or checked in a resulting artifact. The copy helper was tested
against the three retained archive members byte-for-byte; the packaging unittest
suite passed 54 tests. Local hashes demonstrate matching recorded inputs, not
authenticated origin or complete corresponding
source. Before any distribution, identify and provide the applicable complete
corresponding source and notices, including build scripts, configuration,
patches, dependencies and runtime; assess recipient source delivery, replacement
or relinking and installation information as applicable with qualified advice.
The archive and license texts alone are not a source offer or clearance; APT and
base-image inputs and the broader artifact remain incompletely reviewed.

## Ubuntu/Fedora local testing build — 2026-12-19

The Ubuntu-baseline local testing artifact has SHA-256 `fab205e8943a225d242fdc90e557b921069f7bb2b9916183ff00a323e24c4ffd`. It passed isolated Ubuntu and Fedora package checks, synthetic EJS solver tests, selected public-stream checks and an offline Ubuntu VM digital-audio test; the exact scope and limitations are in `build/ubuntu-2204-verified-candidate-20261219/RESULTS.md`. This artifact was selected for the private 0.0.2 beta release with further review postponed; these results do not constitute distribution clearance.

The build records wheel and source hashes, APT versions and downloaded archives, and selected notices. The base image and APT versions are not locked, and those records do not independently authenticate inputs or establish complete corresponding source, recipient notices, replacement/relinking rights or asset provenance.

A limited byte-pattern scan of 6,295 extracted files found 70 home-path-shaped matches in 19 files, 63 private-key-header matches in 20 files, and six AWS-key-shaped matches in three files. Triage traced six material-like blocks in the bundled GnuTLS library to public upstream self-tests, and the sole bounded AWS-shaped literal to the public upstream yt-dlp extractor; its ownership and validity were not tested. Of the path-shaped matches, five were URL components, 63 were third-party CI/build-associated, and two were in third-party documentation. None of their matched components matched this host's home-directory basename; this does not exclude other personal identifiers. No `/home/<name>/` pattern was found in the candidate's mpv executable or libmpv. The scan and source comparisons do not constitute a complete privacy audit. Sanitized evidence is retained in `build/privacy-provenance-fab205e-20261219/RESULTS.md`.

The 22-distribution Streamlink stage and `yt-dlp-ejs` were compared against 23 retained wheel inputs: 1,847 comparable members matched, excluding regenerated RECORD files. This is local correspondence, not authenticated origin or license clearance. EJS includes ISC and MIT notices in its bundled JavaScript; preserve and review them. The lxml wheel includes two XSL transformations which lxml's notice calls unlicensed; they match its published source distribution but contain no explicit grant. Removing only those files passed bounded offline Streamlink parsing/import checks yet breaks `lxml.isoschematron`, so this is not a proven-safe removal for every workflow. The candidate's seven pycountry JSON databases match the upstream iso-codes `v4.20.1` and Debian 4.20.1 source archives; all 614 translations have corresponding `.po` sources. Local compilation produced 550 byte-identical `.mo` files; the remaining 64 had equivalent parsed catalogs but different bytes. The certifi sdist and release-commit archive match across 12 shared files, including its CA bundle and license, but the historical upstream trust-store input remains unverified. Reconcile pycountry data's LGPL-2.1-or-later notices with wheel metadata, determine appropriate source/notice delivery, and complete lxml native source and replacement review, certifi obligations, and non-Python dependencies. Details are in `build/license-review-fab205-20261219/REPORT.md`, `build/lxml-resource-review-fab205-20261219/REPORT.md`, and `build/iso-certifi-review-fab205-20261219/REPORT.md`.

## Ubuntu 22.04 baseline experiment — 2026-12-19

A separate local experimental AppImage, SHA-256 `f92a9e9ee5b58bae86fdc4bbe18936e8bbb8033bf34a3246ee79434245d41e2d`, passed offline Ubuntu 22.04 and Fedora 45 container package checks and a private Ubuntu X11 playback test using null audio. Local fixtures exercised its mpv yt-dlp hook and Streamlink-to-mpv pipe; the normal FUSE package check passed on the development host with Fontconfig warnings. This artifact was built with an experimental packaging source copy: Qt plugin pruning remains unreviewed and has not been merged, while the Python 3.10 package-check compatibility change is tracked. Logs, inputs and limitations are retained under `build/ubuntu-2204-experiment-2-20261219/RESULTS.md`.

This is not distribution clearance. APT archives and exact sources were not fully retained or authenticated; Node was checked against a checksum from the same download source; runtime provenance, FFmpeg and other licenses, corresponding sources, notices, build paths and bundled allocator attribution need review. Real desktop, audible audio, Wayland and online services remain unverified. The mpv non-GPL build setting does not by itself establish the license status of its dependency stack.

## 0.0.2 local testing build — 2026-12-19

The new local-testing AppImage, SHA-256 `812ffda8fb38e5da39f95ad07236af879fd6f9265a5a57a20cb0d1aaac58ff7e`, passed normal and extract-and-run host package checks. It is not the final release artifact. A bounded comparison against the older reviewed candidate found the same 3,828 regular-file paths, with six application code or documentation files changed; the runtime prefix and all 1,865 Streamlink-stage files were byte-identical. Extraction omitted xattrs and filesystem metadata was not compared. Details and per-file hashes are retained locally under `build/0.0.2-comparison-20261219/`.

The retained mpv binaries still contain build-account paths. A limited scan of the new payload produced untriaged secret-pattern leads; counts are not evidence of actual secrets. Streamlink plugins can persist cache data including cookies or tokens, depending on plugin behavior, which was not tested. Frame buffers now use temporary file-backed storage that may reach disk or swap. The focused Streamlink review below does not clear these privacy issues or the remaining dependency, source and notice obligations.

## Streamlink wheel priority review — 2026-12-19 (not cleared)

**Scope:** local `build/streamlink-site`, its 20 retained wheels in
`build/0.0.2-wheel-review/`, and the new
`build/0.0.2-local-testing-20261219/ZapTux-0.0.2-local-testing-x86_64.AppImage`.
The AppImage SHA-256 was verified as
`812ffda8fb38e5da39f95ad07236af879fd6f9265a5a57a20cb0d1aaac58ff7e`.
The older candidate observations below are historical and do not by themselves
verify this new build. This is a bounded local inventory and priority review,
not legal advice, a recipient notice bundle, source offer or distribution clearance.

The table lists installed license/notice filenames found by name, not a complete
file-level license determination. Paths are relative to `build/streamlink-site/`;
`D` means the `<package>-<version>.dist-info/` directory named in the first
column. The corresponding retained wheel filename and SHA-256 for each row are
in `build/0.0.2-wheel-review/manifest.json` under `distribution_metadata_directory`,
`wheel_filename` and `sha256`; all 20 retained wheel hashes were recomputed and
matched that manifest. These local hashes do not authenticate the wheels.

| Package-version (`D`) | Installed license/notice paths |
| --- | --- |
| attrs-26.1.0 | `D/licenses/LICENSE` |
| certifi-2026.11.20 | `D/licenses/LICENSE` |
| charset_normalizer-3.5.3 | `D/licenses/LICENSE` |
| h11-0.16.0 | `D/licenses/LICENSE.txt` |
| idna-3.22 | `D/licenses/LICENSE.md` |
| isodate-0.7.2 | `D/LICENSE` |
| lxml-6.2.1 | `D/licenses/LICENSE.txt`, `D/licenses/LICENSES.txt` |
| outcome-1.3.0.post0 | `D/LICENSE`, `D/LICENSE.APACHE2`, `D/LICENSE.MIT` |
| pycountry-26.2.16 | `D/licenses/LICENSE.txt`, `pycountry/COPYRIGHT.txt` |
| pycryptodome-4.8.0 | `D/licenses/LICENSE.rst`, `D/licenses/src/mldsa-native/LICENSE`, `D/licenses/src/mlkem-native/LICENSE` |
| PySocks-1.7.1 | `D/LICENSE` |
| requests-2.34.2 | `D/licenses/LICENSE`, `D/licenses/NOTICE` |
| sniffio-1.3.1 | `D/LICENSE`, `D/LICENSE.APACHE2`, `D/LICENSE.MIT` |
| sortedcontainers-2.4.0 | `D/LICENSE` |
| streamlink-8.6.3 | `D/licenses/LICENSE` |
| trio-0.35.0 | `D/licenses/LICENSE`, `D/licenses/LICENSE.APACHE2`, `D/licenses/LICENSE.MIT` |
| trio_websocket-0.12.2 | `D/LICENSE` |
| urllib3-2.8.1 | `D/licenses/LICENSE.txt` |
| websocket_client-1.9.2 | `D/licenses/LICENSE` |
| wsproto-1.3.2 | `D/licenses/LICENSE` |

**Priority findings:**

- `pycountry-26.2.16.dist-info/METADATA:5` declares `LGPL-2.1-only`;
  `pycountry/COPYRIGHT.txt:3-5` says version 2.1 **or any later version** for
  pycountry, while lines 38-43 say the Debian iso-codes data in source databases
  and locales is under LGPL 2.1. Installed `pycountry/databases/` and `locales/`
  are present. Resolve the scope and version terms against exact corresponding
  sources and data notices; do not treat the metadata as a complete data audit.
- `lxml-6.2.1.dist-info/licenses/LICENSES.txt:39-51,78,103` says official
  binary wheels bundle zlib, iconv, libxml2, libxslt and libexslt, listing zlib,
  LGPL 2.1 for iconv and MIT for the latter three. This is the wheel's own
  statement, not independent identification of exact versions or link modes.
  `readelf -d` on `lxml/etree.cpython-315-x86_64-linux-gnu.so` lists only
  `librt.so.1`, `libm.so.6`, `libpthread.so.0` and `libc.so.6` as NEEDED;
  absence of those five names does not establish how they were linked. The same
  notice at lines 23-36 identifies schematron resources and describes two XSL
  transformations as unlicensed. Inspect actual included resources, exact native
  sources, build configuration, notices and LGPL replacement/relinking needs.

**Local verification and limits:** The new AppImage's SquashFS offset was
`870904` (`--appimage-offset`). Its `usr/lib/streamlink-site` was extracted with
`unsquashfs -no-xattrs -d build/0.0.2-local-testing-streamlink-review-20261219/payload -o 870904 <AppImage> usr/lib/streamlink-site`;
this separate ignored directory is retained for inspection. Comparison of regular
file contents by SHA-256 found all 1,865 artifact files identical to the local
stage, with no artifact-only files; 877 stage-only files were 873 bytecode/cache
files and four top-level `bin` files, consistent with the builder exclusions.
Recheck with `diff -qr -x __pycache__ -x '*.pyc' -x bin build/streamlink-site build/0.0.2-local-testing-streamlink-review-20261219/payload/usr/lib/streamlink-site`.
Extraction omitted xattrs; metadata, other AppImage contents and runtime behavior
were not checked here.

For wheel comparison, read each ZIP member, skip directory entries and
`.dist-info/RECORD`, map Streamlink's `.data/data/` prefix to the stage root,
and compare SHA-256 with the installed file: 1,824 members matched, none missing
or different. Installed `RECORD`, generated files and additional stage files
are not established by that comparison. The retained manifest records the earlier
comparison and cache provenance leads, not authenticated origin. For reproduction,
run `sha256sum build/0.0.2-wheel-review/*.whl` and compare against its manifest;
inspect the staged paths and `METADATA`, `COPYRIGHT.txt`, `LICENSES.txt`, and
`readelf -d` as cited above. No network retrieval was performed. Exact sources,
patches, build inputs, full vendored-code and notice review, recipient delivery,
and all non-Streamlink artifact obligations remain open.

## 0.0.2 candidate review (not cleared)

The local candidate's payload inventory and review leads are in the ignored
`build/0.0.2-license-review-no-xattrs/` (3,828 regular files; extraction omitted
xattrs). Twenty cached Streamlink dependency wheels, with hashes and comparison
results, are preserved in `build/0.0.2-wheel-review/`; their package members
match the stage, but download provenance and exact corresponding sources have
not been independently established. The exact bundled Streamlink stage matches
its local stage after builder exclusions. These local directories are not a
recipient notice bundle or source offer.

The 0.0.2 candidate's mpv CLI and libmpv match the prior local LGPL-mode stage;
selected FFmpeg and runtime bytes also match retained build inputs. This is not
a complete dependency or source audit. In particular, pycountry metadata and
its bundled data copyright differ on LGPL version language, and the lxml wheel
includes additional native libraries whose source, linking and notices need
review. Qt/PySide, mpv, FFmpeg and runtime replacement obligations, all other
native components, codec considerations, and exact recipient source delivery
remain open. The current SVG Repo-derived logo's original author, page and terms
remain unknown; the generated static clip's exact audio provenance also needs
confirmation. Seek qualified advice where appropriate.

Privacy inspection found build-account home paths in runtime `.rodata` of both
mpv binaries, including the configured prefix; stripping debug symbols alone
will not remove them. A candidate scan produced many untriaged third-party
matches; inspected high-priority examples were service constants, test URLs or
key-format code, not confirmed personal credentials. The artifact has not been
privacy-cleared. A neutral-prefix mpv rebuild was attempted but did not complete;
see `build/0.0.2-mpv-private-review/build.log`. No replacement binary or new
AppImage was produced.

## Streamlink packaging (local candidate, not cleared)

On 2026-12-18 the local `build/ZapTux-0.0.2-beta-lgpl-x86_64.AppImage`
(SHA-256 `4a6c95d3037307e0fd863750a87282cd097f13076c3aaee4502f5662e677b86a`)
passed host FUSE and extract-and-run package checks, including Streamlink 8.6.3,
yt-dlp, mpv and local media decoding. Real online playback, a clean system and
artifact-specific licensing, source and notice review remain unverified. The builder
requires an isolated Streamlink 8.6.3 stage. Packaging unit tests: 20 passed;
tests use fixtures; a separately installed isolated Streamlink stage also passed the CLI version check. PyPI listed 8.6.3 as its current
release on that date. Upstream PyPI metadata identifies Streamlink as
BSD-2-Clause, Python >=3.10, with source at https://github.com/streamlink/streamlink
and the 8.6.3 source archive at https://pypi.org/project/streamlink/8.6.3/#files.
The source archive SHA-256 published by PyPI is
`d3602a2629b62d935a7ddc2f31dcea7797b3780654dcccbd5c3dd5b5f7e380c8`;
the universal wheel SHA-256 is
`8279fe4207f49c6a53db0787e9d47ff0e2953a0ac79bbbc1e59ac1a5e586ed6c`.
These are upstream metadata, not a local artifact verification. Its declared direct
requirements include certifi, isodate, lxml, pycountry, pycryptodome, PySocks,
requests, trio, trio-websocket, urllib3 and websocket-client, plus conditional
requirements on older Python. Transitive requirements and their versions depend
on resolution; no optional decompression extra is requested.

The stage retains distribution metadata and included license files, but neither
that nor a source URL proves complete notices or corresponding source. Before
redistribution, inventory the actual resolved stage and native libraries, verify
all licenses and bundled notices (including third-party code inside wheels), obtain
and preserve exact corresponding sources, patches and build inputs, and satisfy
applicable notice and source obligations. Review the rest of the AppImage and its
runtime independently as described below. An older artifact inventory does not
cover this stage. Test isolated host compatibility and live extraction/playback
on the resulting artifact; neither has been verified here.

Review date: 2026-12-15. This is a working evidence and retrieval plan, not legal advice, a notice bundle, a source offer, or authorization to distribute. No publication was performed. It applies only to `build/ZapTux-0.0.1-beta-x86_64.AppImage`, SHA-256 `0a2b7a72de1c6de828cf2595a89dba1ef701118d3ea39db2e5bae89b2be1f9c6` (checksum verified). See `packaging/BUNDLED-INVENTORY.txt` and the local generated `build/license-review/REVIEW.txt`; their historical host-byte matches do not establish original package provenance, authenticity, or corresponding source. Source RPM names alone are not proof, and a source RPM may not by itself satisfy all applicable corresponding-source requirements.

## Source-package leads and how to verify them

Installed package metadata and DNF's recorded `from_repo` give these leads, not proof of what built the candidate:

| Inventoried binary / host repository | Source RPM lead | Retrieval / verification route |
| --- | --- | --- |
| Fedora `ffmpeg-free` and other `*-free` / `updates` | `ffmpeg-9.0.3-1.fc45.src.rpm` | [Fedora Koji build 3154896](https://koji.fedoraproject.org/koji/buildinfo?buildID=3154896) lists this SRPM and x86_64 binary RPMs, and identifies dist-git commit `031f5776dcd7aefcac203b42a8769e635e9f8ce6`. Obtain the source and binary RPMs using the build page; retain build logs and verify signatures, hashes, extracted payload bytes, patches and build settings. |
| RPM Fusion `libavcodec-freeworld` / `rpmfusion-free-updates` | **also** `ffmpeg-9.0.3-1.fc45.src.rpm` | This is a separate build lead despite the identical filename. Search RPM Fusion's build service and `rpmfusion-free-updates-source`; do not substitute the Fedora SRPM based on its name. The RPM Fusion Koji endpoint returned HTTP 401 in this environment. Record the actual build, SRPM checksum, spec, conditional flags and patches. |
| RPM Fusion `fdk-aac` / `rpmfusion-nonfree` | `fdk-aac-3.0.0-1.fc45.src.rpm` | Check `rpmfusion-nonfree-source` and its build service for this exact version and release, then authenticate and compare. |
| Fedora `mpv`, `mpv-libs` / `fedora` | `mpv-0.41.0-10.fc45.src.rpm` | Search Fedora Koji by exact build NVR; collect source RPM, x86_64 binary RPMs and logs. |
| Fedora `qt6-qtbase` / `updates` | `qt6-qtbase-6.12.1-1.fc45.src.rpm` | Search Fedora Koji by exact build NVR; repeat for each other Qt/ KDE source package in the inventory. |
| Fedora `python3-pyside6`, `python3-shiboken6` / `updates` | `python-pyside6-6.12.1-1.fc45.src.rpm` | Search Fedora Koji by exact build NVR and assess bundled bindings, Qt exceptions and licenses. |
| Fedora `python3-libs` / `updates` | `python3.15-3.15.2-1.fc45.src.rpm` | Search Fedora Koji by exact build NVR; audit bundled/vendored code and notices. |
| Fedora `yt-dlp` / `updates` | `yt-dlp-2026.10.21-2.fc45.src.rpm` | Search Fedora Koji by exact build NVR and inspect bundled material. |

Fedora's exact-build search pattern is `https://koji.fedoraproject.org/koji/search?match=exact&type=build&terms=mpv-0.41.0-10.fc45` (replace the NVR; results and availability must be checked). For RPM Fusion, an operator with access can query the appropriate configured source repository, e.g. `dnf repoquery --disablerepo='*' --enablerepo=rpmfusion-free-updates-source --location 'ffmpeg-9.0.3-1.fc45.src'` and similarly `rpmfusion-nonfree-source` for `fdk-aac-3.0.0-1.fc45.src`. These commands may refresh metadata and need network access; repository retention and exact command results are unverified. If absent, consult the build service or archives, not a newer version. Preserve each supplier's identically named SRPM in a separate directory.

For every inventory entry, deduplicate by **supplier/build plus source NVR**, not filename alone; establish repository and exact binary RPM, verify its trusted signature and digest, compare each shipped file to the binary RPM payload, and associate authenticated source RPM, source archives, spec, patches, configuration, build logs and any required build/install scripts. Verify source completeness, dependencies and local changes rather than assuming dist-git or an upstream tag is sufficient. The project's 43 matched files also need an immutable revision and a check for local modifications. Licenses, notices and source obligations require file-level and vendored-code review.

## Retrieved RPM Fusion source leads

On 2026-12-15, enabled source-repository queries located and HTTPS mirror downloads retrieved the following into `build/license-review/sources/` (local review materials, not shipped with the AppImage):

- `rpmfusion-ffmpeg/ffmpeg-9.0.3-1.fc45.src.rpm`, SHA-256 `70452983a8cc94c299763feda221dc39fa040023e380c57344c5cd0295acdcc2`, from `https://muug.ca/mirror/rpmfusion/free/fedora/updates/45/SRPMS/f/ffmpeg-9.0.3-1.fc45.src.rpm`. `rpm -Kv` reports signature and payload digest OK against the locally installed RPM key fingerprint `e9a491a3de247814e7e067eae06f8ecdd651ff2e`.
- `rpmfusion-fdk-aac/fdk-aac-3.0.0-1.fc45.src.rpm`, SHA-256 `e903c7bfd06788c9f5a97c7b1e969cfe39032f87dfd638af53b7fee88c1a755f`, from `https://www.mirrorservice.org/sites/download1.rpmfusion.org/nonfree/fedora/releases/45/Everything/source/SRPMS/f/fdk-aac-3.0.0-1.fc45.src.rpm`. Signature and payload digest check OK against locally installed key fingerprint `79bdb88f9bbf73910fd4095b6a2af96194843c65`.

On the same date, the exact-version x86_64 binary RPMs were downloaded into those respective directories. `libavcodec-freeworld-9.0.3-1.fc45.x86_64.rpm` (from `https://mirror.netone.nl/rpmfusion/free/fedora/updates/45/x86_64/l/libavcodec-freeworld-9.0.3-1.fc45.x86_64.rpm`) has SHA-256 `cd33aee7b669328ca1a2bf0a6d78a400402c32c10b8846bed06b0d6fecbd0c4f`; `fdk-aac-3.0.0-1.fc45.x86_64.rpm` (from `https://mirror.karneval.cz/pub/linux/rpmfusion/nonfree/fedora/releases/45/Everything/x86_64/os/Packages/f/fdk-aac-3.0.0-1.fc45.x86_64.rpm`) has SHA-256 `d5f3e8c5fb46d7509f4bc80af98c8ebd3d465b5084b677fd603d7ee115d63b6d`. `rpm -Kv` reports their signatures and payload digests OK against the corresponding locally installed keys listed above. Their source-RPM metadata names the respective source packages above.

The candidate's `usr/lib/libavcodec.so.63` SHA-256 `abf66a5e9c16685acb13d587bf3125d666d4bfc0259b89a570b69c8e23113c96` matches the binary RPM's `usr/lib64/ffmpeg/libavcodec.so.63.1.103`; its `usr/lib/libfdk-aac.so.2` SHA-256 `ce6d741b4d6bc9dd143d574fffdbae70899fc0ada870e7ed4b91a63a46e8758b` matches the binary RPM's `usr/lib64/fdk-aac/libfdk-aac.so.2.0.4`. Hashes were calculated from the AppImage SquashFS and RPM payloads directly. The RPM Fusion signing key fingerprints were independently corroborated against the supplier's [official key publication](https://rpmfusion.org/keys). This establishes the published key identifiers, not the build chain. Matching source names and signatures do not establish that the retrieved source packages produced those binaries, that their contents are complete corresponding source, or that redistribution is permitted. Obtain build records, verify build inputs and key provenance, and review the complete source and notices.

The retrieved FFmpeg spec enables GPL and libfdk-aac by default, and includes `ffmpeg-allow-fdk-aac-free.patch`, which moves `libfdk_aac` from FFmpeg's nonfree list into its general external-library list. Its comment refers to the Fedora limited build; the inventoried runtime library is instead matched to the separately installed RPM Fusion `fdk-aac` 3.0.0. Exact build-time dependencies and effects of the actual linked implementation must be established, not inferred from that comment, a patch label, or the host's current development packages. This is relevant evidence for qualified license review, not a compatibility determination.

## FDK / GPL — immediate escalation

The inventory identifies `usr/lib/libavcodec.so.63` as byte-matched to `/usr/lib64/ffmpeg/libavcodec.so.63` from RPM Fusion `libavcodec-freeworld`, and `usr/lib/libfdk-aac.so.2` as matched to `fdk-aac`. On the current host, `readelf -d /usr/lib64/ffmpeg/libavcodec.so.63` shows `DT_NEEDED` for `libfdk-aac.so.2` and `libavutil.so.61`. The installed freeworld RPM's license field says `GPLv3+`; the Fedora `ffmpeg-free` field says `GPL-3.0-or-later`. The byte-matched `libavcodec` contains an embedded configure string including `--enable-gpl`, `--enable-version3` and `--enable-libfdk-aac`; this is stronger evidence of its reported configuration than host `ffprobe -version`, but does not establish exact build inputs or how all linked components are used at runtime.

The locally collected FDK `NOTICE` requires, among other conditions, its complete license text in materials accompanying binary redistribution and free-of-charge availability of complete FDK source and modifications to binary recipients; it also discusses patent licensing. The `NOTICE` in the external review directory is not automatically distributed with the candidate. The combined GPL/FDK situation and codec patents need qualified review of the exact source, configuration, patches and distribution arrangement. Dynamic linkage and co-packaging do not settle compatibility. Consider a clean, deliberately configured build without FDK as an alternative, but re-audit its complete dependency closure and functionality; removing a file alone is not a tested remedy. Upstream's [FFmpeg legal guidance](https://ffmpeg.org/legal.html) describes an LGPL checklist for a different configuration and must not be presented as clearance for this GPL-marked build.

## No-FDK replacement experiment

Built a separate FFmpeg 9.0.3 shared stack on Fedora 45 under `build/ffmpeg-no-fdk-experiment/`, using the unpatched `ffmpeg-9.0.3.tar.xz` member of the retained RPM Fusion SRPM (tarball SHA-256 `ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da`). The tarball signature was not independently verified. The original beta was not modified. The experiment used GCC and these configure flags, then `make -j8` and a staged `make install` using `DESTDIR`:

```sh
./configure --enable-shared --disable-static --disable-autodetect \
  --disable-libfdk-aac --disable-gpl --disable-nonfree --disable-x86asm \
  --disable-doc --disable-ffplay --disable-encoders --enable-encoder=png \
  --enable-zlib --enable-gnutls --enable-libdav1d --enable-libopus --enable-libvpx
```

On the development host, `ldd -r` with the staged library path resolved FFmpeg libraries for mpv, libmpv and staged ffprobe to that stack, with no reported FDK, missing libraries or unresolved symbols in the filtered output. Using the staged stack, mpv wrote PNG frames and non-silent signed 16-bit PCM from synthetic H.264/AAC, HEVC/AAC, VP9/Opus and AV1/Opus fixtures. A temporary extraction of the beta with all seven FFmpeg shared libraries and ffprobe replaced, its bundled FDK library removed, and the current `package-check.py` installed passed the strengthened package check. No replacement AppImage was built. These checks do not prove the absence of FDK elsewhere in the bundle or in every runtime path, nor audible output, online playback, full codec/feature parity, portability or sustained performance. Standalone x86 assembly was disabled because neither NASM nor Yasm was available; measure performance and use a pinned assembler for a release build if needed. Most encoders were also disabled deliberately in this decode-focused experiment.

### Separate experimental AppImage

The builder's `--ffmpeg-prefix` option preloads the staged SONAMEs, selects staged ffprobe, and rejects FDK or FFmpeg resolution outside the selected stage during dependency collection. It requires a new output path and was exercised with:

```sh
python3 packaging/build-appimage.py \
  --runtime build/license-review/sources/appimage-runtime/runtime-x86_64 \
  --ffmpeg-prefix build/ffmpeg-no-fdk-experiment/stage/usr/local \
  --output build/ZapTux-0.0.1-beta-no-fdk-experimental-x86_64.AppImage
```

The original beta was not modified. The new image SHA-256 is `c771f64e6d5a7148e0fe6f99d31f8872cef3e83cc8315fa91a27de72c145017c`. Its runtime prefix matches the retained upstream runtime exactly. Its seven FFmpeg libraries and ffprobe match the stage, and none of the 603 scanned payload ELFs declared an FDK dependency. No extracted payload filename contained `libfdk`; these checks do not exclude every dynamic or static path. The new image passed `--appimage-extract-and-run --package-check` on the Fedora development host. The checksum and payload hashes are stored adjacent to the experimental image in `build/`; the hash manifest is not a dependency or license inventory. The original beta inventory above does not apply to this new image.

The new artifact now has a separate local inventory (`build/BUNDLED-INVENTORY-NO-FDK.txt`) and collected notice leads (`build/license-review-no-fdk/REVIEW.txt`). Of 2,490 regular files, 2,438 match current host bytes associated with 281 RPM records, 43 match current project files, eight match the staged FFmpeg inputs, and one matches the generated yt-dlp launcher; the remaining payload entry is the `usr/lib64 -> lib` symlink. RPM paths were rehashed against the artifact-specific payload manifest, and the notice collector checked the recorded installed package versions. The collector found 67 RPM entries with no installed license files; this is not a distributable notice bundle or a complete license review.

The new artifact no longer contains the separately inventoried GPL-marked Qt Charts, DataVisualization, NetworkAuth and Graphs packages from the old candidate. It still includes Qt PDF and WebEngine 6.140.0, with direct ELF dependencies from the PySide6 PDF and WebEngine bindings and the `libqpdf.so` image plugin (PDF only). A search found no explicit PDF or WebEngine use in the application modules. The builder now excludes those bindings and the PDF image plugin together. A fresh experimental `build/ZapTux-0.0.1-beta-no-fdk-qt-reduced-x86_64.AppImage` (SHA-256 `d406934b0aeba58cc743d5af20ffdb980b8036fa915313542e37facb73fb1c83`) passed `--appimage-extract-and-run --package-check` on Fedora. Relative to the preceding no-FDK image it removes 69 regular files, keeps all other file hashes and the symlink unchanged, and goes from 308 MiB to 206 MiB. No PDF/WebEngine or FDK library names were found in the extracted payload listing or in the declared ELF dependencies of the 539 scanned files. The staged runtime prefix remains byte-identical. This does not substitute for GUI, audio or online playback testing.

The reduced candidate has 2,422 payload entries and its own byte-derived inventory in `build/BUNDLED-INVENTORY-NO-FDK-QT-REDUCED.txt`. The collector verified recorded installed RPM versions and produced local leads for 268 RPM entries, with 64 missing or unresolved, in `build/license-review-no-fdk-qt-reduced/`. This removes the reviewed Qt PDF/WebEngine payloads from this candidate, not all Qt/vendored obligations. No existing artifact was replaced.

A further pruning pass excludes unused PySide QML/Quick, Qt 3D, Designer/Help/UI Tools, and related bindings and build tools. It keeps native QML/Quick for retained desktop plugins; the intermediate build resolved the KDE platform theme and Breeze Qt dependencies inside the bundle. The final pass also stops shipping the standalone rendering prototype, retaining its libmpv binding used by the app. `build/ZapTux-0.0.1-beta-no-fdk-qt-pruned-x86_64.AppImage` (189 MiB, SHA-256 `0e97d0d205fd6bfd387b103d76e417a52ce8c2145bb02488fefb30a1b5229eea`) passed the strengthened package check and three offscreen viewing tests using the packaged runtime: changing composited video frames, local channel handoff and missing-file handling, and local-directory advancement. Synthetic H.264/AAC and VP9/Opus yielded distinct PNG frames and non-silent PCM. No native X11/Wayland, speakers, or online sources were used. The user subsequently reported successful interactive GOG uploads, live and playlist playback with audible sound on this artifact. Its own inventory is `build/BUNDLED-INVENTORY-NO-FDK-QT-PRUNED.txt`: 2,347 entries, including 2,295 files attributable to 258 host RPM entries by hash comparison with the preceding audited artifact; the updated smoke check matches project source. No declared FDK or Qt PDF/WebEngine dependencies were found among 487 scanned ELFs. `build/license-review-no-fdk-qt-pruned/REVIEW.txt` records 61 missing or unresolved notice entries. This is not a distributable notice bundle or corresponding source.

Offline Podman tests of the exact extracted pruned image failed on Ubuntu 22.04.5 (required glibc ABI symbols absent) and Alpine 3.21.8 (cannot launch the bundled glibc Python); the maximum numbered GLIBC requirement observed in the payload was 2.44. The clean Fedora 45 container (image manifest `sha256:882ac35d4e05dc5d04c3430b040ec8b6bdd55c1db59bc6ce6a473e3abb939ad3`) reached the libmpv smoke check and exited 139 after `Failed loading SDL3 library.` The inventory includes `sdl2-compat` but not SDL3. Adding only the host's `libSDL3.so.0` from SDL3 3.4.22 in a temporary extraction made the Fedora package check pass, with Fontconfig missing-config warnings. That artifact was not changed. The builder now seeds the x86-64 `libSDL3.so.0` and Fedora RPM `LICENSE.txt` when the selected SDL2 compatibility library contains the SDL3 SONAME, and scans SDL3's link dependencies. The separate `build/ZapTux-0.0.1-beta-no-fdk-sdl3-x86_64.AppImage` (189.7 MiB, SHA-256 `6581ad5e4ac094377ebe4251d3f0346fe47a84068fe6d9cb86bc2bf79f27780f`) passed `--appimage-extract-and-run --package-check` on the host and in the same clean, offline Fedora 45 container. The container still emitted missing Fontconfig configuration warnings. Payload comparison confirmed exactly two added files (SDL3 and its RPM license text), each byte-matched to host SDL3 3.4.22-1.fc45.x86_64. The paired `build/BUNDLED-INVENTORY-NO-FDK-SDL3.txt` and `build/license-review-no-fdk-sdl3/REVIEW.txt` account for 2,349 payload entries and 259 RPMs, with 61 missing or unresolved notice entries. The included SDL3 license file does not establish full vendored attribution; the RPM metadata lists additional terms that still need file-level review. Neither container run establishes normal FUSE launch, native GUI or audible audio in a clean environment.

Before distribution, test the exact image with native graphical playback, audible audio, live/playlist/channel YouTube playback, local media and representative clean systems. Resolve remaining file-level notices, build inputs and corresponding source, and reassess mpv/Qt obligations and codec patents independently. Eliminating the observed FDK path does not clear other licenses.

### SDL3 candidate notice follow-up

The 61 unresolved RPM entries in `build/license-review-no-fdk-sdl3/REVIEW.txt` cover 137 files and 50 source RPM names. `build/license-review-no-fdk-sdl3/SIBLING-NOTICE-LEADS.txt` matches exact installed package versions, then groups by vendor and source RPM name. It finds candidate texts for 19 entries covering 93 files; 42 entries covering 44 files have no installed sibling lead. Those counts describe retrieval leads, not verified notice coverage.

Fedora's configured `updates-source` repository yielded the following matching-version SRPMs, retained in `build/license-review-no-fdk-sdl3/sources/`. Their signatures and payload digests verified against the installed Fedora 45 key, whose fingerprint was independently corroborated above. Python and Qt's initial transfers timed out but resumed successfully. These downloads are evidence, not proof of corresponding source for all binaries.

| Source RPM | SHA-256 | Verified contents / remaining review |
| --- | --- | --- |
| `python3.15-3.15.2-1.fc45.src.rpm` | `a4fbae98877c254dc04d39a2683dd3cf98bfe7480c7371176e087498a847c0f4` | All four D3 and d3-flame-graph files in the source tarball match the payload hashes. The corresponding vendor directories contain no separately named license file; recover the exact vendor grants and notices or omit the unused profiler assets in a new build. Review the rest of the Python package independently. |
| `qt6-qtbase-6.12.1-1.fc45.src.rpm` | `16db0cffcf7ad0a1c291ec4b940b5172f544973879b7598ac3c9636be3fdd792` | The archive includes a `LICENSES/` directory and per-component `qt_attribution.json` records. Determine which apply to the shipped Qt library and plugin builds; a full source-tree list is not the final notices. |
| `SDL3-3.4.22-1.fc45.src.rpm` | `1c48841ad01ff5525738f66935333f07759c9d48961a8eff2c7df71934007d17` | The spec attributes Khronos headers, miniz and stb_image separately from SDL's root Zlib license and uses `SDL_DEPS_SHARED=ON`. The archive contains additional notices, including hidapi and yuv2rgb. Determine which sources were compiled and which external dependencies load; the root text already shipped does not settle those notices. |

### Runtime-reduced release candidate (local only)

`build/ZapTux-0.0.1-beta-no-fdk-runtime-reduced-x86_64.AppImage` (187.5 MiB, SHA-256 `4696bbea24bc6b9278da83766f63c59ee9a841ae518ab573fe64531c2b163c52`) removes 96 entries from the SDL3 image without modifying any retained payload bytes or symlink targets. The removed files include Tkinter/Tcl/Tk, Python build-only configuration, and the unused sampling profiler and vendored D3 assets. The staged FFmpeg and SDL3 inputs remain unchanged. The artifact inventory is `build/BUNDLED-INVENTORY-RUNTIME-REDUCED.txt` (2,253 entries; 253 host RPM entries), and `build/license-review-runtime-reduced/REVIEW.txt` records 56 missing or unresolved notice entries. These materials are not for redistribution as the final notices.

All 17 packaging unit tests passed. This exact image passed the host and clean offline Fedora 45 extract-and-run package checks, three offscreen viewing tests, and synthetic H.264/AAC and VP9/Opus video/audio decode tests. The clean container still warns about missing Fontconfig configuration. It did not test FUSE, desktop audio or online playback; previous user testing was on a different checksum.

For the first beta, Fedora 45 x86_64 is a proposed initial support target, not a compatibility guarantee. Before distribution, freeze a checksum, verify normal launch and the viewing/audio/YouTube acceptance checks on a clean desktop of that target, and finish the exact artifact's remaining notices and corresponding source, runtime provenance, and applicable replacement or installation procedure. Do not copy the host notice archive wholesale or mark entries cleared merely because their RPM or SRPM was identified. Confirm applicable license and codec patent questions for the intended distribution; no publication is authorized by this record.

### Desktop-plugin candidate (local only)

`build/ZapTux-0.0.1-beta-desktop-plugins-x86_64.AppImage` (174.8 MiB, SHA-256 `de2618381d71cdc7c2e56acaa5ac917defeb42ffdbfee9d43581616332806d15`) scopes Qt platform plugins to X11, Wayland and offscreen, and image plugins to common formats. KDE theming and the staged media stack are unchanged. Compared with the runtime-reduced build, 70 payload entries and 27 RPM entries were removed, including JPEG XR/MNG libraries and unused graphics/input dependencies; all retained files and the symlink match the preceding payload. The fresh inventory is `build/BUNDLED-INVENTORY-DESKTOP-PLUGINS.txt` (2,183 entries, 226 RPM entries), and `build/license-review-desktop-plugins/REVIEW.txt` records 51 missing or unresolved notice entries. This remains review material only.

All 17 packaging unit tests passed. This exact image passed the clean Fedora 45 extract-and-run package check (same headless Fontconfig warnings), three offscreen viewing tests, and an offscreen Setup open/cancel/reopen check with empty configuration. Native X11/Wayland, audible playback, online sources and Setup saving were not tested on this artifact. Prior candidates are unchanged.

### Desktop-plugin candidate: parallel distribution review

All findings in this section are pinned to SHA-256 `de2618381d71cdc7c2e56acaa5ac917defeb42ffdbfee9d43581616332806d15`. The 51 no-license-file RPM entries cover 75 payload files across 42 source RPM names. Each of the 75 files was rechecked against the payload manifest and current host files. The original collector only queries `%license`; the supplemental review also checks package-owned documentation with license-like filenames and installed siblings with the same vendor and exact source RPM name. It copied 103 candidate texts with their hashes and donor versions under `build/license-review-desktop-plugins/supplemental-texts/`. The `SUPPLEMENTAL-NOTICE-LEADS.txt` index finds local texts for 38 entries (61 files); this is not 38 entries of confirmed license coverage.

The 13 entries (14 files) with no installed text lead map to seven exact Fedora source RPMs: `kf6-kcoreaddons`, `kf6-kio`, `kf6-kstatusnotifieritem`, `libdrm`, `libglvnd`, `mesa-libGLU`, and `xcb-util-keysyms`. All seven were retrieved from the configured Fedora source mirrors and passed `rpm -Kv` with the corroborated Fedora 45 key; files and digests are retained in `build/license-review-desktop-plugins/sources/` and `SHA256SUMS`. The `source-notice-leads/INDEX.txt` lists texts extracted from five of those source archives. The `libdrm` and GLU archives lack separately named license files in this scan; inspect source headers and the build object list, starting with `xf86drm.c` and `src/libutil/` and `src/libtess/` respectively. The signed SRPMs are leads, not proof of the complete corresponding source of the shipped binaries. In addition, the QtBase SRPM contains `Qt-GPL-exception-1.0.txt` and per-vendor attribution records that are not all captured by the installed RPM texts; determine applicability from the actual build.

The exact image's FFmpeg stack and ffprobe byte-match the local stage. The retained FFmpeg source tarball matches the member of the signed source RPM, and its 10,401 regular files match the source build tree. `ffbuild/config.log`, `ffbuild/config.mak`, configure/make/install logs and `COPYING.LGPLv2.1` are retained in `build/ffmpeg-no-fdk-experiment/`; exact compiler and development inputs and applicable notices still need review. The runtime prefix matches the retained upstream runtime unmodified. The release key verified the runtime signature, but its identity and the precise musl, zstd and zlib build inputs still need independent evidence. The original image's digest-field discrepancy does not apply to this artifact.

**Replacement experiment:** In a writable, isolated extraction, inherited `LD_LIBRARY_PATH` did not override `AppRun`'s bundled paths. Replacing only `usr/lib/libavcodec.so.63` with Fedora's 9.0.3-1 library broke libmpv initialization on the versioned symbol `av_amf_extract_hdr_metadata`. Replacing the complete seven-library matched Fedora FFmpeg set at the same `usr/lib/` locations allowed bundled libmpv to initialize and let bundled mpv and ffprobe decode a synthetic MPEG-2 fixture. Loader and device/inode checks confirmed the replacements were loaded. This was an experiment only, not a recommendation to ship the Fedora FFmpeg build. For QtCore and libmpv, marked otherwise byte-identical copies at the original paths loaded; this demonstrates selection, not compatibility with independent builds. A matched replacement Qt/PySide/plugin stack and a different libmpv build still need validation, including native playback and applicable installation information. The actual AppImage was not modified.

Follow-up: `build/license-review-desktop-plugins/source-notice-leads/SOURCE-HEADER-EVIDENCE.txt` indexes captured leading comments for the five C translation units in libdrm's Meson library target and 89 C/C++ units in GLU's. This excludes generated inputs, included headers, and downstream patch effects. GLU's source Meson metadata declares `SGI-B-1.1 AND SGI-B-2.0 AND MIT`; its Fedora RPM spec reports `X11`. Reconcile that difference against the actual source and binary rather than choosing an RPM label as the notice.

The exact retained runtime and matching upstream debug asset give version evidence for musl 1.2.5, zlib 1.3.2, zstd 1.5.6 and mimalloc 2.1.7, alongside patched libfuse 3.15.0 and squashfuse 0.5.2. Mimalloc is not named in the embedded dependency notice. The released key also matches the pinned repository key and the older signing-key introduction commit, which corroborates the release attachment without independently establishing signer identity. The pinned workflow publishes a Docker build based on `alpine:3.21` without an image digest or exact APK versions; historical build log downloads returned 403. The precise Alpine revisions, patches and toolchain are not authenticated by upstream version strings. Version-pinned upstream texts for these components and the runtime itself were downloaded and hashed in `build/license-review-desktop-plugins/runtime-notice-leads/`. These are upstream notice leads only, not a complete notice set for the binary. In particular, review how to satisfy applicable source and relinking requirements for the statically linked, patched libfuse; extracting and swapping a shared library does not address this runtime dependency.

**Runtime relink experiment:** `build/license-review-desktop-plugins/runtime-build-inputs/` contains the retained commit-pinned runtime archive (SHA-256 `e27ea3c837e9c660e1a9a2993b673ae93bbb53077330efba8654031e302d4e8e`) and the libfuse/squashfuse archives verified against upstream's pinned hashes. The local `try-relink.sh` uses these archives, applies upstream's libfuse patch and records installed APK versions. The first rootless Alpine 3.21 build compiled static libfuse but its install helper failed trying to create `/dev/fuse`. Setting `-Duseroot=false` avoided privileged install actions and the second build linked successfully. The logs, APK versions, rebuilt runtime and debug file are in `build/license-review-desktop-plugins/runtime-relink-experiment/`; the base manifest was `sha256:ce64758a109eb420d874a118f87920e625e12d3634e03b4a5573fd9f6e5d3507`.

The rebuilt runtime SHA-256 is `56dfe63b2f46d14532b76ff8b503ecdf64d021cc17b6a34e5cded644eb255ab1`. Its 870,904-byte prefix differs from the original signed runtime; current APKs included zlib 1.4 and zstd 1.6.0 rather than the historical 1.3.2 and 1.5.6. A temporary image containing this prefix plus the byte-identical original SquashFS (SHA-256 `16d88ca680957a52f81fe0ceb9cbfae971131aaa26656796483409eb82066c47`) passed host `--appimage-extract-and-run --package-check`. Normal FUSE mount and native desktop behavior were not tested. This demonstrates linking and reassembly with available inputs, not reproduction of the signed runtime, proof of its exact source, or legal compliance. A controlled replacement would need pinned APK artifacts and sources/patches, applicable notices and a review of the final relink materials; it would also change the candidate checksum.

**Pinned offline replay:** `runtime-build-inputs/` now retains the Alpine base OCI archive (SHA-256 `6620fe1167c3015fc63dc0bc30ae406d7757b891063e85c049bd62db7a9ed701`) and 139 exact APK additions/updates, with origins, hashes, and the expected installed version list. `try-relink.sh` verifies the archive inputs and APK signatures before building. With Podman networking disabled the runtime rebuilt byte-for-byte identically to the previous local rebuild (`56dfe63b2f46d14532b76ff8b503ecdf64d021cc17b6a34e5cded644eb255ab1`). The retained `APKBUILD` recipes are pinned to commits from the signed APK metadata for musl `1.2.5-r12` (`5245849e14d213abe18d589b4b80d65793327940`), zlib `1.4-r0` (`d3332621d44c2c4cf52e52217b16674db190212c`), zstd `1.6.0-r1` (`830652b9a76f070b8a2dd05979fe7e7475418a17`), and mimalloc2 `2.1.7-r0` (`5a1a5dc3216a69e3cd66a57ee07cb5ef01b8be39`). All 22 sources listed and checksummed by those four Alpine recipes were retained under `runtime-build-inputs/alpine-sources/` and verified against the recipe SHA-512 entries; the musl archive was retrieved from Alpine's distfiles mirror after upstream timed out. Root license texts were also extracted from the four verified source archives. These include the zlib 1.4 and zstd 1.6.0 texts applicable for review of this replacement; the earlier 1.3.2 and 1.5.6 texts are for the former runtime. These are source and notice inputs, not a demonstration that every applicable embedded notice has been accounted for or delivered, nor an independent rebuild of the Alpine APKs from their recipes.

A separate `build/ZapTux-0.0.1-beta-relinked-runtime-x86_64.AppImage` (SHA-256 `5b253431e1db06aac30d506c68bba46ca3d4ecb76c20f5ffceb676506ce41738`) uses that rebuilt prefix with the byte-identical desktop-plugin SquashFS. Its payload manifest reuses the verified unchanged file hashes; the original RPM payload attribution still applies, but runtime evidence differs. The exact new artifact passed extract-and-run package checks on the host and in clean offline Fedora 45; the latter still emitted Fontconfig configuration warnings. On the development host, the exact new artifact also passed `--package-check` without extraction flags, with libmpv loaded from its FUSE mount. The user subsequently confirmed video and audible sound on CH-71 GOG uploads, CH-44 YouTube Live, and CH-45 Napalm playlist using this exact AppImage. The development host reports Fedora Linux 45 KDE Plasma Desktop Edition, x86_64, kernel `7.3.9-300.fc45.x86_64`, KDE Wayland session, Intel Core i5-12450H, NVIDIA GeForce RTX 4060 Mobile, and 15 GiB usable RAM. The app can select XWayland within KDE Wayland, so this does not establish which Qt backend was used. Setup save/restart, user launch mode, and a clean desktop pass were not reported. No earlier artifact was modified or published.

Before distribution, map the candidate texts to the exact shipped builds, verify complete corresponding source and actually delivered notices, validate an installation/replacement procedure and complete the runtime audit. The 51 records in the automated ledger remain as historical collection gaps; the supplemental results must not be interpreted as legal clearance.

## Frozen 0.0.1 beta distribution draft (local only)

`build/0.0.1-beta-distribution-draft/` stages an unchanged copy of the tested `5b253431e1db06aac30d506c68bba46ca3d4ecb76c20f5ffceb676506ce41738` AppImage, its checksum and manifest, draft runtime notices and source/relink instructions, plus payload attribution, notice leads and selected signed sources. `DISTRIBUTION-STATUS.md` distinguishes source materials from the local-only OCI/APK replay kit, which needs separate review if distributed. The draft is not a release bundle or a source offer.

A replay from the staged inputs reproduced both the ELF and the entire AppImage byte-for-byte. An optional recipient patch changed a diagnostic in libfuse's `lib/fuse_lowlevel.c`; the marker was present in the new ELF (SHA-256 `3af2c6ce3027b5fd153933769664417813deeaf4e2436ee25e60cf7902890f37`). Both reassembled images reported the expected payload offset and passed normal FUSE and extract-and-run package checks on the host. This establishes a working libfuse modification path, not completeness of runtime attribution or a legal determination for the payload. The local `build/0.0.1-beta-relink-validation/` inputs and outputs were removed during cleanup; replay would require reconstruction.

- **GLU:** the shipped file matches the signed Fedora binary RPM. The signed, unpatched source's Meson targets tie the NURBS translation units to SGI B 1.1 and the utility/tessellator units to SGI B 2.0. Some headers also use 2.0; the MIT attribution is on the Meson build files. The staged GLU notices preserve representative original blocks, including the 1.1 Additional Notice Provisions; the complete source is in the matching SRPM. This reconciles the source terms with the less specific RPM `X11` label without relying on that label as the notice.
- **Qt HttpServer:** `usr/lib/libQt6HttpServer.so.6` is directly required by the bundled PySide6 QtHttpServer extension. Fedora Koji's exact signed SRPM, `qt6-qthttpserver-6.12.1-1.fc45.src.rpm` (SHA-256 `cf348881ec0c8751172c6b36c7d9d683adbdbf1563b0ea52674afc44ad8adf10`), and the installed target SBOM identify the core files as `LicenseRef-Qt-Commercial OR GPL-3.0-only`. The RPM label lists a Qt GPL exception; the source files and target SBOM do not establish it, and there is no LGPL alternative in those files. No shipped ZapTux Python import or direct ELF user other than the binding was found, and traced package check and bounded offscreen startup did not access either library. Recommend pruning the binding, stub and library in a separate candidate if no qualifying license route is established; absence on the traced paths does not prove all workflows unaffected.
- **Open work:** complete file-level and vendored attribution, applicable corresponding source and replacement materials (including Qt/PySide, mpv, SDL3, Python, Node and yt-dlp), FFmpeg build dependency provenance, runtime linker/notice review and any replay-kit redistribution review. Asset rights and applicable codec patents are separate. A clean Fedora desktop check is recommended follow-up for this limited beta, not a release gate; native platform coverage and clean Setup persistence remain unverified. Nothing was published.

## Qt HttpServer-free candidate (local only)

`build/ZapTux-0.0.1-beta-no-qthttpserver-x86_64.AppImage` (SHA-256 `e95d04e616c9d108a6ef9c39fba95956b86cd823499b40d30e49b68768f4002c`) keeps the frozen donor's exact runtime prefix and repacks its SquashFS without `usr/lib/libQt6HttpServer.so.6`, the PySide6 `QtHttpServer` extension, and `QtHttpServer.pyi`. A SquashFS pseudo-file round trip verified the filtered data and metadata, including extended attributes. All 2,180 retained file hashes/symlink targets match the donor; none of 411 remaining ELF files declares a Qt HttpServer dependency. The host-derived builder also excludes this module and fails if dependency discovery would bring the native library back in.

All 17 packaging tests passed. The new image passed normal FUSE and extract-and-run package checks on the host. A clean offline Fedora 45 Podman run with `--security-opt label=disable` passed extract-and-run for both donor and new candidate, with the existing Fontconfig warnings; a first run under default container labeling exited 139 before package output. Native desktop, audible playback and online services have not been retested on this checksum. The user-tested donor and the distribution draft pinned to it were not modified.

The new artifact-specific inventory is `build/BUNDLED-INVENTORY-NO-QTHTTPSERVER.txt`; `build/license-review-no-qthttpserver/` is the RPM-notice collector output for its 225 RPM entries. Qt HttpServer is no longer an issue for this candidate. The remaining payload notice/source and runtime review still applies; this is not distribution clearance. Nothing was published.

## LGPL-mode mpv AppImage trial (local only)

`build/ZapTux-0.0.1-beta-lgpl-mpv-trial-x86_64.AppImage` (SHA-256 `adce224d88bab898668a1969fef6b6856c4c292a095621a74ce16fc2ee8bfe3a`) is a separate build of the current recipe with both staged mpv binaries selected via `--mpv-prefix`, the established no-FDK FFmpeg stage, and the same relinked runtime. Extracted `mpv`, `libmpv.so.2`, ffprobe, all seven FFmpeg libraries and the runtime prefix match their respective staged bytes. No Qt HttpServer or FDK-named file was found. The payload drops 38 entries relative to the no-Qt-HttpServer candidate and changes only the two mpv binaries among retained entries. Removed branches include SDL2/SDL3, JACK, Rubber Band, CD/DVD/Blu-ray, libcaca, and GLU. See the candidate `.payload.txt` and `build/mpv-lgpl-experiment/payload-diff.txt`. These are byte-level records, not a finished artifact-specific source or notice inventory.

**Build:** `build/mpv-lgpl-experiment/` retains the mpv 0.41.0 tarball from the signed Fedora SRPM (VapourSynth-only downstream patches were not applied; VapourSynth is off), signatures-verified Meson and Lua-devel RPMs, the staged pair and configure/build/install logs. `host-build-rpms.txt` records selected host build inputs and `SHA256SUMS` pins retained archives/binaries. Meson used `pkg-config --define-prefix` with the staged FFmpeg and extracted Lua 5.1 pkg-config paths and the flags below; Ninja built both outputs. Nothing was installed system-wide.

```text
--wrap-mode=nofallback --auto-features=disabled --buildtype=release --default-library=shared --libdir=lib
-Dgpl=false -Dbuild-date=false -Dgl=disabled -Dlibmpv=true -Dcplayer=true -Dlua=lua-5.1
-Dpipewire=enabled -Dpulse=enabled -Dalsa=enabled -Dlibavdevice=enabled -Dzlib=enabled
```

The compile database contains the software-render and three audio output units but excludes the checked GPL-only C units listed by mpv. Both ELF dependency lists agree, and `ldd -r` under the stage resolved all FFmpeg entries to FFmpeg 9.0.3 without undefined symbols. Only the CLI and shared library from the mpv installation were packaged, not its desktop file or optional docs/configs. Upstream notes that disabling GPL features is not itself a license grant, and LGPL mode is primarily intended for libmpv. Finish the file-level and linked dependency audit, exact source/build and notices, and applicable replacement materials before release. Earlier license drafts do not apply wholesale to this checksum.

**Checks:** 18 packaging tests passed. 27 offscreen worker/video tests passed using the staged libmpv (host FFmpeg used only for fixture encoding), including a mock extractor and actual software-rendered frames. The staged CLI played ZapTux's offline graph through null output and initialized PipeWire at volume zero. The exact AppImage passed normal FUSE and extract-and-run on the host and headless extract-and-run in clean offline Fedora 45 (existing Fontconfig warnings). Its extracted, bundled yt-dlp found a GOG upload and bundled mpv decoded AV1/Opus with null outputs. User-visible video/audible audio, YouTube live/playlist and native graphics were not verified on this checksum. Earlier candidates were unchanged; nothing was published.

### Session-recovery follow-up

The user reported CH-44 YouTube Live worked on the original LGPL-mode trial, but CH-45 Napalm and CH-71 GOG stayed on Loading. The host snapshots showed both sessions roughly 4,000 seconds from their anchors with only about 1,981 and 1,358 seconds prepared, respectively. On return they tried to discover all missed entries before starting playback. The fix rebases an exhausted session to its last prepared occurrence, preserving its order and refill cursor. Fresh indexed discovery can still be slow and is not changed by this fix.

`build/ZapTux-0.0.1-beta-lgpl-mpv-session-fix-x86_64.AppImage` (SHA-256 `8fad32489d9ceb2aaed0d39adff77e225b303da6e117351dc23522500e79abd3`) keeps the trial's runtime and dependency bytes; only `app/main.py` and `virtual_tv/incremental_session.py` changed in the payload. Passed normal FUSE package check, 213 offscreen app tests (one skip) and 70 virtual-TV tests. Isolated copies of the user's saved sessions yielded real offscreen playback frames in 8.1 seconds on CH-45 and 8.7 seconds on CH-71 with the exact packaged components and null audio; the user's actual settings and cache were not changed. The user then confirmed interactive video and sound on CH-44 YouTube Live, CH-45 Napalm playlist, and CH-71 GOG uploads on the updated AppImage, and reported that loading felt faster. That observation is not a controlled startup benchmark. This is the current playback-tested candidate; the artifact-specific notice and corresponding-source review remains open. No release or publication.

### Session-fix distribution review draft (local only)

`build/0.0.1-beta-session-fix-review/` stages an unchanged copy of the playback-tested `8fad3248…` AppImage with its checksum, exact retained-file inventory, RPM notice collection, selected source inputs, and a recipient replacement procedure. The new inventory includes 192 RPM entries (43 without installed `%license` texts), separately attributes the local mpv and FFmpeg builds, and does not inherit discarded SDL3/GLU/Qt HttpServer findings. Sixteen Fedora SRPMs passed local signature verification, including newly retained exact-version Node, yt-dlp, PySide6, Breeze, mpg123, GDBM, Readline and Lua sources. These are provenance leads, not proof of complete corresponding source. The draft includes the complete Fedora Node notice, yt-dlp Unlicense, and staged runtime/mpv/FFmpeg licenses and build inputs. The `mpg123` SRPM has a GPL RPM label, LGPL-default global notice and explicitly LGPL 2.1 library source headers; confirm the whole compiled library target and exceptions rather than relying on either label in isolation.

A fresh build of the staged mpv source succeeded but did not match the candidate binary hashes. A separate version-marked mpv CLI and libmpv pair both contained the marker and passed `AppRun --package-check` after replacement in a writable extraction. The CLI has its own compiled core and must be replaced separately. Using the exact session-fix SquashFS tail, the prior offline reference runtime reassembled into a byte-identical AppImage, and the libfuse-modified runtime reassembled successfully. Both reassemblies passed normal FUSE and extract-and-run package checks on the host. Evidence is under `build/mpv-session-fix-replacement-validation/`. No interactive replacement tests or publishing occurred.

Still open: exact-file/vendored notices and corresponding source for retained dependencies, mpv linked-stack and FFmpeg build environment review, matched Qt/PySide replacement, runtime toolchain redistribution if shipped, and asset rights/codec patent review. The previous draft and tested artifact are unchanged.

### Pruned runtime candidate (local only)

`build/ZapTux-0.0.1-beta-pruned-runtime-x86_64.AppImage` (SHA-256 `824c1d275c52539b995130ef0d51453a38902070da8296cc19ed8b3bd8260ef8`) removes 125 regular files and 12 RPM inventory entries from the playback-tested session-fix donor, saving 7,942,144 bytes (about 7.6 MiB). Removed: Readline and GDBM adapters and libraries; 22 PySide6 binary bindings and their stubs; QtAsyncio and PySide deployment scripts; and native libraries no longer pulled into the Fedora build. `build/PRUNED-RUNTIME-REMOVALS.txt` lists the exact paths and RPMs. `libva` is no longer needed; native desktop Qt dependencies remain. The runtime prefix is unchanged, and the only retained payload file whose bytes differ is `app/README.md`. None of the 328 remaining ELF files declares a dependency on GDBM, Readline or Qt HttpServer.

All 18 packaging tests passed, as did normal FUSE and extract-and-run on the host and headless extract-and-run in clean offline Fedora 45 (existing Fontconfig warnings). The exact extracted payload's yt-dlp found a GOG upload and bundled mpv decoded AV1/Opus with null outputs. The user reported the requested interactive spot-check passed on this candidate (CH-44, CH-45, CH-71 video and sound, plus opening Setup); no per-step timings or clean-desktop results were reported. The previous user-tested AppImage is preserved.

`build/license-review-pruned-runtime/` has a fresh inventory/collection for the 180 retained RPM entries (43 with no installed `%license` text). Its `verified-notices/` stages the Node and yt-dlp texts and mpg123's exact upstream COPYING, AUTHORS, and the distinct Thorsten Glaser ICY notice. The signed mpg123 SRPM has no downstream patches. Decoder and linked compatibility code plus selected x86-64/AVX assembly carry LGPL 2.1 headers or fall under the upstream release's LGPL 2.1 default; the exact shipped binary contains the ICY converter, so its permissive notice also applies. The RPM label is package-wide and GPL-marked; the actual Fedora build/link record and Fedora's rationale for that label remain unverified. Preserve both the source attribution evidence and the package metadata rather than treating the blanket label as a target-specific conclusion.

Selected signed sources and tested replacement materials are retained in the session-fix review draft; reuse only for byte-matched components and update artifact hashes and payload inputs. Corresponding source, vendored notices and other license obligations remain incomplete. KDE and GTK plugin removals are deferred pending separate desktop integration tests; nothing was published.

### Standard-theme candidate (local only)

`build/ZapTux-0.0.1-beta-standard-theme-x86_64.AppImage` (SHA-256 `db8ff61406251244b0796c9cfeca46901b7707d05eebd4d4c40dfd046a3b2eef`) excludes bundled KDE/GTK platform themes, custom styles and Wayland decoration plugins while retaining the XDG desktop portal, X11/Wayland/offscreen platform plugins, audio and online playback components. Compared with the user-tested pruned-runtime donor, the payload has 80 fewer regular files and 61 fewer RPM entries, saving 30,019,584 bytes (about 28.6 MiB). All retained file hashes and the runtime prefix match the donor. See `build/STANDARD-THEME-REMOVALS.txt` and `build/BUNDLED-INVENTORY-STANDARD-THEME.txt`. The new review `build/license-review-standard-theme/` covers 119 RPM entries, 23 without an installed `%license` text; these are leads, not clearance.

All 18 packaging tests passed; the exact candidate passed host normal FUSE and extract-and-run and clean offline Fedora 45 extract-and-run checks (Fontconfig warnings). Two offscreen Setup smoke attempts reached Qt Fusion but failed because the test harness supplied invalid SetupDialog settings (first a dataclass, then tuples instead of lists); no conclusion about Setup opening follows from those attempts. The user subsequently confirmed that live, playlist and channel-video YouTube playback, sound, and Setup file dialogs work on this exact AppImage. Native Wayland versus XWayland and window decorations were not separately verified. Earlier user-tested candidates remain untouched.

**Node decision:** With bundled Node and libnode removed in a temporary isolated extraction, without host Node or Deno on PATH, CH-45's first playlist item decoded eight seconds with null outputs. GOG flat discovery succeeded, but playback hit YouTube's bot check; CH-44 selected audio/video but failed on HLS input/output. These results do not establish Node as the cause or establish that it is unnecessary. Node remains bundled. Revisit only with controlled tests of all three real sources and no host runtime fallback. Nothing published.

### Standard-theme distribution draft (local only)

On 2026-12-16 the project owner decided to consider the beta ready and accept the remaining uncertainty. This decision does not establish that the draft's notices, source delivery or replacement materials satisfy applicable licenses; the factual gaps below remain. No publication was authorized or performed.

`build/0.0.1-beta-standard-theme-draft/` stages an unchanged copy of the exact user-tested `db8ff614…` AppImage, its inventory/checksum, RPM notices, supplemental notice leads, 27 selected signed source RPMs, and mpv/FFmpeg/runtime build and replacement materials. All 23 RPM entries without installed `%license` text have a concrete local documentation, sibling, or signed-source lead in `NOTICE-LEADS.md`; applicability and completeness remain open. Forty-two project files were copied from the workspace only after their hashes matched the payload. The tested image's older `assets/pal-static/README.md` says the clip is unused, but `app/main.py` and the package check actually use it. The user subsequently replaced the workspace README with a script comment; the tested image and its staged source remain unchanged.

The draft now stages mpv embedded Lua and compiled-source notice leads in `notices/mpv-0.41.0/` and Qt/PySide source and attribution leads in `notices/qt-source-leads/`. These are not exhaustive or necessarily applicable to every final target; mpv's embedded OSD font provenance and the full applicable Glumpy BSD conditions still require review. The added 17 exact-version Fedora source RPMs have signature and payload checks recorded in `signed-source-leads/SIGNATURES.txt`; their signatures and version matches do not establish corresponding source or complete attribution.

Further artifact-specific evidence: `STATIC-PROVENANCE.md` records that isolated regeneration produced identical decoded video frames, but not identical audio or MP4 bytes; authorship and rights are not established. `notices/mpv-font-provenance/` identifies Symbola-derived glyphs and an upstream quoted permission lead, while the precise historical terms and other glyph origins remain open. `ffmpeg-source/standard-theme-build-evidence/` records that all seven FFmpeg libraries and ffprobe byte-match the local stage, and the retained source archive's regular files match the build tree. Exact build dependencies, standalone reproduction and replacement remain unverified.

The user states that the PAL clip was generated by its script and that the assistant created the icon in an earlier session; the user notes the icon resembles YouTube. The script's synthetic visual output matches the shipped decoded frames, although the full file and audio did not reproduce. The earlier creation session was not independently inspected; do not infer trademark clearance or CC0 authority solely from that account. See `notices/asset-provenance-review/REVIEW.md`.

Online source review adds `notices/ffmpeg-online-review/` (including IJG-derived compiled-unit notice leads), `notices/runtime-online-review/` (source and notices for the relinked runtime), and historical font and asset evidence. The retained FFmpeg 9.0.3 archive's upstream signature verified with the key and fingerprint published by ffmpeg.org; the key was not independently authenticated. A historical MPlayer GPL header and Symbola notice are font-provenance leads, not a conclusion about the current binary's license. Exact font and asset rights and applicable source and notice coverage remain open.

`notices/python-node-review/` records Python's bundled license matching both the staged notice and signed source, and Node's staged composite license matching its signed source; it identifies Node's direct shared-library declarations. The current payload manifest does not list the D3 profiling files seen in an older candidate. Python's source and matching binary evidence indicate bundled mimalloc; its source header and upstream MIT license lead are staged there, but Fedora's hardcoded reported version and the source version macro differ; the source header matches CPython 3.15.2 and differs from upstream mimalloc 2.5.2 only in trailing whitespace. The upstream license and source header copyright wording are not identical. `packaging/MIMALLOC-NOTICE.txt` preserves both attributions and the upstream MIT terms, and the builder now includes it in future images; the already-tested image is unchanged and the discrepancy still needs review. Embedded-code and final notice reconciliation remain open.

The local draft now contains `third-party-notices-draft/`, a consolidated working notice collection including the Glumpy source attribution and upstream BSD-3-Clause conditions, and `DISTRIBUTION-STATUS.md` has a finite release decision list. The collection is not yet a complete notice bundle, is not embedded in the tested image, and does not itself supply LGPL sources. Practical delivery of notices and applicable sources, replacement instructions, and the historical mpv-font license question remain to be resolved; a byte-identical rebuild is not assumed to be mandatory.

The interrupted parallel review preserved `notices/ytdlp-review/`, comparing the bundled yt-dlp tree with the signed Fedora source lead and staging EJS license/source leads. The Node challenge solver appears to lack its bundled companion library in the image; prior user playback succeeded, but clean-cache challenge solving and updating the private bundled yt-dlp remain untested. `runtime-replacement-review/` documents the separately retained 139-APK replay kit and explicitly does not claim it is redistributable or standalone. `qt-replacement-review/` records an extracted-image QtCore package check with identical host bytes and a failed incompatible older-library trial; a compatible modified Qt/PySide replacement remains unproven.

A version-marked replacement mpv CLI and libmpv passed package check in a writable extraction of this exact image. The previously reproduced reference runtime reassembled with this candidate's SquashFS reproduced its checksum, and a modified libfuse runtime also reassembled; both passed host FUSE and extract-and-run checks. Logs and `REPLACEMENT.md` are in the draft. The mpv reference rebuild was not byte-identical; Qt/PySide replacement, exact FFmpeg build environment, source/notice completeness, runtime-toolkit redistribution, icon/video provenance and codec patent review remain open. This draft is not legal clearance or a complete source offer, and nothing was published.

## Runtime evidence

The following comparison concerns an **earlier upstream-runtime candidate**, not the standard-theme draft: that draft uses the separately rebuilt 870,904-byte runtime with recorded Alpine zlib 1.4 inputs. See its `notices/runtime-online-review/README.md` for exact-candidate evidence and unresolved matters.

The earlier candidate reports `--appimage-version` as `https://github.com/AppImage/type2-runtime/commit/fedfad5`. Its `--appimage-help` identifies runtime, musl libc, libfuse, squashfuse, libzstd and zlib and gives upstream license URLs; strings also report squashfuse 0.5.2 and zlib 1.3.2. These are self-reported leads, not authenticated provenance or a complete dependency audit. [The upstream commit](https://github.com/AppImage/type2-runtime/commit/fedfad5) exists; [the upstream releases page](https://github.com/AppImage/type2-runtime/releases) listed its continuous release at `fedfad5` and its x86_64 runtime asset SHA-256 `617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46` on this review date. The candidate prefix through offset 944632 hashes to `f4a84fdb891af5381a2611f25a428847c9984f312952a73419efe9ad80dad091`, **not** that published asset hash. The mismatch is now localized: the downloaded upstream runtime has the same length and differs from the candidate prefix only at offsets `0xe3900`–`0xe390f`, exactly the `.digest_md5` ELF section. Upstream stores zeros there; the candidate stores `de61a89dd47d9655aca39379f417dd8b`. A whole-image MD5 with that field zeroed did not reproduce the value; the writer and digest calculation are unknown. This comparison accounts for every differing byte without authenticating the final AppImage.

The runtime, detached signature and public key are retained in `build/license-review/sources/appimage-runtime/`; all three SHA-256 digests match [release metadata](https://api.github.com/repos/AppImage/type2-runtime/releases/417724209). GnuPG verified the detached runtime signature in a temporary keyring using the release's key `570C77ACEA40C0F1B758902CBF96CCA56490F695`; the key identity was not independently authenticated. The release identifies commit `fedfad51acc2860b2916a1eef32ba4a500ff31ef`; its [dependency script](https://raw.githubusercontent.com/AppImage/type2-runtime/fedfad51acc2860b2916a1eef32ba4a500ff31ef/scripts/common/install-dependencies.sh) pins libfuse 3.15.0 and squashfuse 0.5.2 and applies a libfuse patch. Identify the remaining exact runtime build inputs, collect source and notices, and verify applicable replacement/relinking obligations. The moving continuous release and `main`/`master` license links are not immutable evidence.

## Additional artifact-specific audit findings

- The original candidate includes Qt Charts, DataVisualization, NetworkAuth, Graphs and GraphsWidgets bindings and libraries. Their corresponding host RPM metadata includes GPL terms or a Qt GPL exception; current builder exclusions apply only to new builds. The experimental filtered candidate is not this artifact and needs its own inventory, source and license audit. The original candidate's Charts library was independently rechecked against its current host counterpart (SHA-256 `48e7d83bc6eda246794d67e8324a27f8a89645baddf826eea5ffd3ebe7ebac28`); the match is not proof of build provenance.
- The inventory also identifies Qt WebEngine and PDF `6.140.0-2.fc45` libraries and `usr/qt-plugins/imageformats/libqpdf.so`. Their RPM metadata lists multiple license families, and the collected WebEngine `LICENSE.md` explicitly says it is not itself a license text. Review the exact build's Chromium-derived and other vendored components, configuration, patches, licenses and notices. No assumption of completeness follows from the collected `LICENSE.Chromium`.
- Python's bundled `usr/lib/python3.15/LICENSE.txt` does not alone settle vendored-code notices. The payload includes D3 7.8.5 and d3-flame-graph 4.1.3 assets under `usr/lib/python3.15/profiling/sampling/`. A filename scan did not identify separately named D3 or flame-graph license files, but cannot rule out notices embedded in other files. Retrieve and examine exact Python source and vendor materials and determine all accompanying notices. The same issue applies to embedded or vendored material in other matched packages, including yt-dlp and Qt.
- Of 363 RPM entries in the review report, 81 entries accounting for 225 inventoried files have no installed RPM license files found. These include `samba-client-libs` (43 files), `python3-tkinter` (37), `qt6-qtbase-gui` (30), `samba-ndr-libs` (16) and `samba-core-libs` (10). A missing subpackage license file does not establish that no license applies or that a sibling package's texts suffice; map source packages and file-specific notices.
- The Fedora Koji [mpv build 3103701](https://koji.fedoraproject.org/koji/buildinfo?buildID=3103701) is an exact-version lead for `mpv-0.41.0-10.fc45`; its dist-git revision is `a1351b00e4d0710509091fe9228151e87a2ade9f`. The locally collected mpv `Copyright` describes GPL as the default and restrictions on LGPL mode; do not assume libmpv is LGPL merely because it is a library. Review source, patches, build records, notices and applicable replacement rights.
- On 2026-12-15, Fedora source and binary RPMs for that version were obtained under `build/license-review/sources/fedora-mpv/` from `https://mirror.marwan.ma/fedora/fedora/linux/releases/45/Everything/source/tree/Packages/m/mpv-0.41.0-10.fc45.src.rpm` and `https://fedora.as3741.net/linux/releases/45/Everything/x86_64/os/Packages/m/` respectively. SHA-256: source `c282754d45d7d250ea4fed88350745f65567f5177fc35a0bd26255b4933bd5d0`; player RPM `f19dc077e31763530aac2e0825e01e3b8b4ac9db0f49d4d6ec88bff704a7a1de`; library RPM `4d6367d29c5a23fa0b4378aacc282b2a95733fc1378acf9c16bfca9a083f45ed`. `rpm -Kv` reports signature and payload digests OK against installed key fingerprint `4f50a6114cd5c6976a7f1179655a4b02f577861e`, corroborated against [Fedora's official Fedora 45 key fingerprint](https://fedoraproject.org/security/). Candidate `usr/bin/mpv` and `usr/lib/libmpv.so.2` match the respective binary RPM payloads, SHA-256 `10b0954e7c2474248b77f2ec633ad664f6044f718941d76c022c2779b1291f30` and `d70ba3c6e0aa1af898f0924ca430375b55c5f2fc541eba26e4ecf27c7ea3e2d3`. Matching source NVR does not prove a complete corresponding-source chain.
- The 43 project file matches lack an immutable revision. In particular, the bundled `assets/pal-static/pal-static.mp4` has a synthetic-generation recipe in `assets/pal-static/generate.sh`, but that recipe alone does not establish the shipped clip's origin or rights. Verify generation inputs and the icon authorship and dedication before distribution.

## Missing notices and remaining work

- `REVIEW.txt` records 81 package entries with no installed RPM license files found, including `ffmpeg-free`, `libavcodec-freeworld`, several X11 libraries and KDE subpackages. This means the collector found none for those installed binary RPMs, not that upstream has no license or that no other package carries it. `libavcodec-free` has two installed license files, but that does not automatically resolve the separate freeworld build or the correct full GPL text/notice set.
- The review directory collects some host RPM license files, not a complete artifact notice bundle. FDK, runtime, Qt/PySide, mpv, FFmpeg, Python/Node/yt-dlp and all vendored/transitive components need file-level attribution and exact applicable texts; verify what is actually included in the eventual distribution and where. Asset rights and codec patents remain separate work.
- Review exact GPL/LGPL obligations, source and modification notices, installation information where applicable, and practical library replacement/relinking. `LD_LIBRARY_PATH` and explicit libmpv selection are not a tested replacement mechanism. Obtain qualified advice before distribution.
- Re-run the inventory, source and notice review for any rebuilt or changed artifact; the current local candidate is not pinned, reproducible or approved for release.

The supplementary local `build/license-review/SIBLING-NOTICE-LEADS.txt` maps the 81 no-notice entries to installed sibling RPMs with the same vendor and source RPM name. It finds candidate license paths for 30 entries covering 171 files; 51 entries covering 54 files have no such local lead. These are paths for manual review, not verified coverage or copied distribution materials. Verify which texts apply at file level and obtain source or upstream evidence for unresolved entries.

## Environment and access observed

Fedora 45 source repository definitions exist but are disabled; binary Fedora and RPM Fusion repositories are enabled. Cache-only queries across all desired source repos failed because DNF reported no usable `fedora-source` cache; an individual cache-only `rpmfusion-nonfree-source` query returned no matching records. Available compressed source metadata inspected locally was for Fedora 43, not evidence of Fedora 45 source availability. Initially no relevant source RPM or runtime input was found in the project, `/var/cache/dnf` or `/tmp` during the limited search. Fedora Koji, GitHub and ffmpeg.org returned pages through the available fetch tool; RPM Fusion Koji returned 401. Subsequently, RPM Fusion and Fedora source/binary leads and the upstream runtime comparison files were downloaded as described above. No package was installed.
