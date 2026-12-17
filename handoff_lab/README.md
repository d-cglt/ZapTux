# Video handoff experiment

This standalone, video-only experiment checks whether a Qt UI can keep displaying **moving** old video while a separate incoming decoder starts. It does not import, modify, or integrate with ZapTux. Each player is an independent FFmpeg process; fixed-size RGB frames travel over its stdout pipe to the Qt process, where a timer polls and displays them. The old player is retired only after the incoming player supplies a complete frame. A timed-out, failed, cancelled, or superseded incoming request leaves the old player in place.

## Run

Requires Python 3, PySide6, and `ffmpeg` on PATH. From this directory:

```sh
python3 lab.py /path/to/video
```

Use **Open incoming…** to start a handoff, or **Cancel incoming** to cancel it. Sources loop and are read in real time. Videos are downscaled to 160×90; this is deliberately not a production player. The file picker can temporarily interrupt GUI updates while its native dialog is open; motion during the actual load is the behavior tested here.

Run the bounded, headless tests (Linux, Qt offscreen plugin and FFmpeg's `testsrc2` and `ffv1` support required):

```sh
QT_QPA_PLATFORM=offscreen timeout 40s python3 -m unittest -v
```

Tests generate their own moving video. They compare distinct displayed image hashes while incoming startup is artificially delayed, verify successful replacement, exercise stale callbacks and cancellation, and use a blocked FIFO to verify timeout kills an already-started incoming decoder. Tests have individual deadlines as well as the outer timeout.

## Scope and limitations

- This proves the frame-transfer/handoff concept with FFmpeg, **not mpv's software render API**. It uses pipes, not shared memory. The Python frame accumulator is bounded to one image and work per timer tick is capped; Qt's internal QProcess buffering is not explicitly bounded, so total buffering is not guaranteed bounded if the UI cannot keep up. A production implementation needs a bounded latest-frame transport with backpressure or frame dropping.
- Audio is disabled (`-an`): there is no audio IPC, mute control, or proof of glitch-free audio handoff. Audio routing and synchronization remain separate work.
- The delay test delays decoder launch rather than simulating realistic network buffering. The FIFO test covers a decoder blocked while opening input, not all network or decoder failure modes. No real stream, hardware decoding, rendering performance, A/V sync, or cross-platform behavior is verified.
- This is a fixed-resolution software-frame demonstration, without aspect-ratio preservation during decoding, status UI, timestamps, seeking, or recovery of an old player that itself stops. It scales frames to the window and can distort source aspect ratios.
- Process cleanup uses a synchronous kill and up to 500 ms wait on the GUI thread. Normally it completes promptly, but this is not a hard real-time guarantee. Production code should implement asynchronous teardown and handle unresponsive processes explicitly. The short commit/cleanup phase may pause UI updates; the demonstrated requirement is continued motion **while the incoming source loads**, not a seamless frame-perfect switch.
