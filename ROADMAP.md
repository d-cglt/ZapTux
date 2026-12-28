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
- [ ] Complete mpv corresponding-source and recipient-access review.
- [ ] Verify recipient access to the relevant third-party source and notices.

## Normal

- [ ] Fix banner and drag-area offsets when the AppImage window moves partly off-screen.
- [ ] Check software rendering on Ubuntu and collect beta feedback.
- [ ] Validate playback and hardware decoding across desktops and GPUs.
- [ ] Check broader online source coverage.
- [ ] Test Auto fallback and recovery from GPU initialization or runtime failures.
- [ ] Verify adaptive sizing, diagnostics and buffering with real streams.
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
- [x] Publish 0.0.3 as the latest release with the Ubuntu software-rendering warning and feedback request.
- [x] Run a bounded tracked-file and Git-history check before going public.
- [x] Make the repository and 0.0.3 beta public.
- [x] Check online playback, channel switching and audio on Fedora.
- [x] Run focused worker retirement and blocked-race shutdown tests.
- [x] Check AppImage shutdown on the tested desktop.
- [x] Check fullscreen, resizing, focus, stacking and fractional-scale corners on the tested desktop.
- [x] Address jerky fullscreen playback with hardware-assisted rendering and fallback.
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
