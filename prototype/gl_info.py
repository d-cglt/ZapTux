"""Best-effort identification of the OpenGL context currently bound by Qt.

The classification is a renderer-string heuristic, not proof of GPU use,
acceleration, playback capability, or performance.
"""

import ctypes

from PySide6.QtGui import QGuiApplication, QOpenGLContext

_SOFTWARE_MARKERS = (
    "llvmpipe", "softpipe", "swrast", "software rasterizer", "swiftshader",
    "lavapipe", "microsoft basic render driver",
)
_GL_STRINGS = {"vendor": 0x1F00, "renderer": 0x1F01, "version": 0x1F02}


def classify_renderer(renderer):
    """Return known_software, hardware_candidate, or unknown for a GL renderer string."""
    if not renderer or not renderer.strip():
        return "unknown"
    if any(marker in renderer.casefold() for marker in _SOFTWARE_MARKERS):
        return "known_software"
    return "hardware_candidate"


def current_gl_info():
    """Return platform and current-context GL strings; missing values are None.

    Call on the thread where Qt has made the desired context current. No context
    is created or changed. The returned dictionary is a point-in-time snapshot.
    """
    info = {"platform": QGuiApplication.platformName() or None,
            "vendor": None, "renderer": None, "version": None,
            "classification": "unknown"}
    context = QOpenGLContext.currentContext()
    if context is None:
        return info
    address = context.getProcAddress(b"glGetString")
    if not address:
        return info
    get_string = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_uint)(int(address))
    for key, enum in _GL_STRINGS.items():
        value = get_string(enum)
        if value:
            info[key] = value.decode("utf-8", "replace")
    info["classification"] = classify_renderer(info["renderer"])
    return info
