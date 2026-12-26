# Roadmap

## 0.0.3 beta

- [x] Add native video, software rendering modes and Auto fallback.
- [x] Fix native window controls and rounded corners in the source build.
- [x] Fix Fedora AppImage graphics compatibility; the user confirmed video.
- [x] Verify changing video pixels in the Ubuntu 22.04 VM.
- [x] Commit and push the source to `main`.
- [x] Prepare the private release draft with the tested AppImage.
- [ ] Complete the essential third-party notice and source review.
- [x] Publish 0.0.3 as the latest release with the Ubuntu software-rendering warning and feedback request.
- [x] Run a bounded tracked-file and Git-history check before going public.
- [x] Make the repository and 0.0.3 beta public.

Publish releases as regular releases, mark them Latest, and upload only `zaptux-<version>-linux-x86_64.appimage`. GitHub-generated source archives are separate. A local `refs/original` backup contains personal email metadata and is not among the advertised remote refs; do not mirror or push it.

The tested candidate is `build/ubuntu-2204-003-graphics-fix-candidate/ZapTux-ubuntu2204-x86_64.AppImage` (SHA-256 `003e36ddeb180fd1f75d393ea850c5dc1ac9f33962cfa728e2aed1bc1b3f2671`). Its Fedora and Ubuntu checks do not prove hardware decoding, audio or online playback. See [CHANGELOG.md](CHANGELOG.md) and [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md).

## Playback and validation

- [ ] Check software rendering on Ubuntu and collect beta feedback.
- [ ] Validate playback and hardware decoding across desktops and GPUs.
- [ ] Check audio handoff, online sources, channel switching and shutdown.
- [ ] Verify fullscreen, resizing, focus, stacking and fractional-scale corners.
- [ ] Test Auto fallback and recovery from GPU initialization or runtime failures.
- [ ] Measure and investigate jerky fullscreen playback before optimizing.
- [ ] Verify adaptive sizing, diagnostics and buffering with real streams.
- [ ] Test the YouTube live race, retries, cancellation and cleanup on a desktop.
- [ ] Investigate intermittent process-inspection and offline-static test failures.
- [ ] Verify TLS trust behavior and Python 3.10 discovery on target desktops.

## Channels and setup

- [ ] Investigate unexpected channel switching and offline recovery.
- [ ] Verify channel editing, keyboard shortcuts and new-install defaults.
- [ ] Improve recovery from changed folders and YouTube playlists.
- [ ] Add generic local and remote playlist playback.
- [ ] Clarify the standalone Setup API's handling of legacy settings.

## Release and test resources

- [x] Record the icon source and updated notice in `packaging/ICON-LICENSE.txt`.
- [x] Preserve the candidate's source snapshot and build-input records.
- [ ] Verify recipient access to the relevant third-party source and notices.
- [x] Update build defaults to the versioned Linux AppImage name.
- [ ] Preserve the existing Ubuntu VM and backing image for later tests.

The preserved VM is `build/ubuntu-2204-003-disposable-vm-20261221-tOxCzF/guest.qcow2`; keep its `jammy-server-cloudimg-amd64.img` backing file alongside it. Use a fresh overlay, offline networking and a private display for future tests. See `build/ubuntu-2204-003-graphics-vm-check-P8VqxKsX/RESULTS.md` for the latest VM evidence.
