# Roadmap

## How to manage this file

- Keep items short and actionable; update them when work or verification changes.
- Order sections: **High**, **Normal**, **Low**, **Pending**, then **Finished**. Normal replaces the former Medium priority.
- Use unchecked boxes for work still to do. Pending holds future ideas or deliberately deferred work without a committed priority.
- Move completed items to Finished, check them, and remove their priority. Record partial checks separately from remaining work.
- Keep private and machine-specific development notes in the Git-ignored `.private-dev/` directory, not public project documents.

## Release rule

Publish regular releases, mark them Latest, and upload only `zaptux-<version>-linux-x86_64.appimage`. GitHub-generated source archives are separate.


## High

- [ ] Complete the essential third-party notice and source review.
- [ ] Complete mpv corresponding-source and recipient-access review; complete inputs and delivery remain unresolved (see `packaging/SOURCE-REVIEW.md`).
- [ ] Complete FFmpeg 0.0.4 recipient delivery and applicable notice review; the linked source snapshot is publicly accessible, but signature trust, source completeness and dependency obligations remain unresolved (see `packaging/SOURCE-REVIEW.md`).
- [ ] Verify recipient access to the relevant third-party source and notices.
- [ ] Verify FFmpeg 0.0.4 source signatures and signing-key trust; the descriptor signing key is reported revoked and the upstream verification attempt encountered download failures (see `packaging/SOURCE-REVIEW.md`).

## Normal

- [ ] Verify clean process shutdown of the 0.0.4 candidate; the user confirmed normal close, but process cleanup remains unverified.
- [ ] Complete broader desktop and AppImage pointer smoke-testing of the 0.0.4 candidate; hardware decoding and compatibility remain unverified. The package check passed; isolated playback smoke was inconclusive.
- [ ] Fix banner and drag-area offsets when the AppImage window moves partly off-screen.
- [ ] Check software rendering on Ubuntu and collect beta feedback.
- [ ] Investigate software video freezing in windowed mode while audio continues and Software (low) channel-load failure; reported Hardware playback works.
- [ ] Validate playback and hardware decoding across desktops and GPUs.
- [ ] Investigate CH-16 playback failures: fresh first-16 discovery succeeded, but three player loads failed and one produced an authentication-related hint; the 98-second delay remains unexplained.
- [ ] Verify the YouTube virtual-TV failure internet-only probe and its Diagnostics results on a real network; failure is inconclusive, not proof of no internet.
- [ ] Check broader online source coverage.
- [ ] Verify software resize and frame integrity during fullscreen/windowed transitions.
- [ ] Review legacy saved Auto fallback on source playback errors; new configurations default to Hardware.
- [ ] Verify adaptive sizing, F5 silence and behavior, the visible channel-load log, and buffering with real streams on a desktop; F5 immediately requests a stop of current playback before a fresh reload, unlike smooth channel switches, and worker retirement is asynchronous. The reload and Diagnostics changes are not in the released 0.0.3 AppImage.
- [ ] Investigate the reported perceived reload during video transitions; its cause is unconfirmed. Normal background playlist preparation remains enabled.
- [ ] Test the YouTube live race, retries, cancellation and cleanup on a desktop.
- [ ] Verify TLS trust behavior and Python 3.10 discovery on target desktops.
- [ ] Verify deferred offline recovery on a desktop.
- [ ] Investigate the unreproduced channel 1→2 switch.
- [ ] Improve recovery from changed folders and YouTube playlists.

## Low

- [ ] Investigate intermittent process-inspection and offline-static test failures.
- [ ] Add generic local and remote playlist playback.

## Pending

- [ ] Add undo for the last channel-editor action.
- [ ] Merge multiple sources into one channel number; use F3 to switch, remember the last source across sessions, and switch automatically when a source is offline.
- [ ] Build a channel from multiple playlists or YouTube channels, such as a combined videogame channel.
- [ ] Explore mixed video and audio sources and optional custom widgets, such as a logo, RSS feed, clock or weather.
- [ ] Add configurable YouTube filters for duration, view count and publication date, such as videos under five minutes with at least 100,000 views posted in the last month.

## Finished

- [x] Publish 0.0.4 as the latest regular release with the versioned AppImage.
- [x] User manually confirmed video and audio, the windowed volume slider, F5 and normal close on the 0.0.4 candidate.
- [x] Fix volume-slider drags moving the window in source; Qt offscreen regression passed and the user confirmed the source launcher.

- [x] Run offscreen app, mpv handoff, AppImage builder and native prototype test suites; desktop-dependent prototype tests were skipped.
- [x] Add native video, software rendering modes and Auto fallback.
- [x] Fix native window controls and rounded corners in the source build.
- [x] Fix Fedora AppImage graphics compatibility; the user confirmed video.
- [x] Verify changing video pixels in the Ubuntu 22.04 VM.
- [x] Commit and push the source to `main`.
- [x] Prepare the private release draft with the tested AppImage.
- [x] Check released mpv notices, upstream source files and public build recipe.
- [x] Document mpv source and 0.0.3 build links for recipients.
- [x] Match the public 0.0.3 build recipe and support files to the retained build manifest.
- [x] Inventory released mpv's direct ELF dependencies and recorded build versions.
- [x] Check public access to upstream mpv source and tagged build files; record recipient-facing gaps.
- [x] Add mpv source and build links to the 0.0.3 release description.
- [x] Identify a public FFmpeg source-package lead from retained Ubuntu records.
- [x] Match seven released 0.0.4 FFmpeg library files to retained Ubuntu binary packages and check matching source-archive access and descriptor consistency; authentication and broader review remain open.
- [x] Check how 0.0.4 recipients find the FFmpeg source and inspect selected bundled notices; record gaps.
- [x] Match 0.0.4 ffprobe and libpostproc to retained Ubuntu packages, record GPL-enabled configuration and prepare local FFmpeg notices.
- [x] Unpack the FFmpeg source snapshot and apply its Ubuntu patches with `dpkg-source` in an offline disposable container; signature verification remains open.
- [x] Publish the 0.0.4 FFmpeg source snapshot in the repository, link it from the release, and check anonymous downloads; completeness review remains open.
- [x] Add the verified FFmpeg package and source-page reference to the 0.0.4 release description; complete source delivery and notices remain open.
- [x] Add privacy-safe YouTube random-start request timing and outcome diagnostics to source; focused tests passed.
- [x] Compare CH-16 whole-playlist random and first-page startup lookups in a bounded AppImage extractor test.
- [x] Add first-16 random startup for new YouTube sessions in source; focused tests passed.
- [x] Verify actual parent/worker frame-lock exclusion with a real-worker regression test.
- [x] Default new configurations to Hardware and remove Auto from the rendering selector in source; desktop verification remains.
- [x] Add F5 one-shot fresh channel reload and the bounded in-memory channel-load view alongside the file log in source, including staged timings and categorical outcomes; session changes are checkpointed on clean shutdown, and desktop verification remains.
- [x] Publish 0.0.3 as the latest release with the Ubuntu software-rendering warning and feedback request.
- [x] Run a bounded tracked-file and Git-history check before going public.
- [x] Make the repository and 0.0.3 beta public.
- [x] Check online playback, channel switching and audio on Fedora.
- [x] Run focused worker retirement and blocked-race shutdown tests.
- [x] Check AppImage shutdown on the tested desktop.
- [x] Check fullscreen, resizing, focus, stacking and fractional-scale corners on the tested desktop.
- [x] Address jerky fullscreen playback with hardware-assisted rendering and fallback.
- [x] Add an internet-only `1.1.1.1:443` connectivity probe for terminal YouTube virtual-TV failures, reporting confirmed or inconclusive in Diagnostics; it discloses the client IP and makes no channel request. Real-network verification remains pending.
- [x] Add a basic internet and HTTP source check after direct URL failures.
- [x] Check network diagnostics against a local HTTP server.
- [x] Check diagnostics after a real mpv HTTP failure against a local server.
- [x] Check network diagnostics with an external failed source.
- [x] Handle already-destroyed X11 windows during retirement.
- [x] Check native fallback cleanup on the tested desktop.
- [x] Log queued worker errors seen in the bounded timeout drain.
- [x] Run the offline-static suite and a process-inspection test once on the current source tree.
- [x] Fix the environment-dependent HTTP 403 diagnostics test assumption.
- [x] Resolve fallback-test mock typing diagnostics.
- [x] Clear editor diagnostics in the local throughput benchmark.
- [x] Fix recovered channels being deactivated and switched after Setup closes.
- [x] Run focused channel-editing, keyboard and default-settings tests.
- [x] Check channel editing, cancel, F12, F11 and numeric selection on the tested desktop.
- [x] Clarify the standalone Setup API's handling of legacy settings.
- [x] Record the icon source and updated notice in `packaging/ICON-LICENSE.txt`.
- [x] Preserve the candidate's source snapshot and build-input records.
- [x] Update build defaults to the versioned Linux AppImage name.
- [x] Keep the existing Ubuntu VM and backing image for later tests.
