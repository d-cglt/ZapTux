"""Small ctypes binding for the libmpv client and OpenGL render APIs."""

import ctypes as C
import ctypes.util
import locale
import os
import threading


class MpvError(RuntimeError):
    """An operation failed in libmpv."""


class Event(C.Structure):
    """The libmpv event header; its data is valid only until the next poll."""

    _fields_ = [("event_id", C.c_int), ("error", C.c_int),
                ("reply_userdata", C.c_uint64), ("data", C.c_void_p)]


class StartFile(C.Structure):
    _fields_ = [("playlist_entry_id", C.c_int64)]


class EndFile(C.Structure):
    _fields_ = [("reason", C.c_int), ("error", C.c_int),
                ("playlist_entry_id", C.c_int64), ("playlist_insert_id", C.c_int64),
                ("playlist_insert_num_entries", C.c_int)]


class RenderParam(C.Structure):
    """A libmpv render parameter and its pointed-to value."""

    _fields_ = [("type", C.c_int), ("data", C.c_void_p)]


GetProcAddress = C.CFUNCTYPE(C.c_void_p, C.c_void_p, C.c_char_p)
UpdateCallback = C.CFUNCTYPE(None, C.c_void_p)


class OpenGLInitParams(C.Structure):
    """OpenGL function resolver supplied to libmpv."""

    _fields_ = [("get_proc_address", GetProcAddress), ("get_proc_address_ctx", C.c_void_p)]


class OpenGLFBO(C.Structure):
    """Framebuffer description for MPV_RENDER_PARAM_OPENGL_FBO."""

    _fields_ = [("fbo", C.c_int), ("w", C.c_int), ("h", C.c_int), ("internal_format", C.c_int)]


def _bind(lib, name, result, *args):
    function = getattr(lib, name)
    function.restype = result
    function.argtypes = list(args)
    return function


class Mpv:
    """Own one libmpv instance and, optionally, its OpenGL render context."""

    def __init__(self, *, ytdl=None):
        # libmpv requires the process-wide numeric locale to be C.
        locale.setlocale(locale.LC_NUMERIC, "C")
        path = os.environ.get("ZAPTUX_LIBMPV") or ctypes.util.find_library("mpv")
        if not path:
            raise MpvError("libmpv was not found")
        self.lib = C.CDLL(path)
        ptr = C.c_void_p
        self._create = _bind(self.lib, "mpv_create", ptr)
        self._initialize = _bind(self.lib, "mpv_initialize", C.c_int, ptr)
        self._set_option = _bind(self.lib, "mpv_set_option_string", C.c_int, ptr, C.c_char_p, C.c_char_p)
        version = _bind(self.lib, "mpv_client_api_version", C.c_ulong)()
        if version < (1 << 16 | 108):
            raise MpvError("libmpv client API 1.108 or newer is required for playlist event IDs")
        self._command_async = _bind(self.lib, "mpv_command_async", C.c_int, ptr, C.c_uint64, C.POINTER(C.c_char_p))
        self._wait_event = _bind(self.lib, "mpv_wait_event", C.POINTER(Event), ptr, C.c_double)
        self._error = _bind(self.lib, "mpv_error_string", C.c_char_p, C.c_int)
        self._destroy = _bind(self.lib, "mpv_terminate_destroy", None, ptr)
        self._render_create = _bind(self.lib, "mpv_render_context_create", C.c_int, C.POINTER(ptr), ptr, C.POINTER(RenderParam))
        self._render_callback = _bind(self.lib, "mpv_render_context_set_update_callback", None, ptr, ptr, ptr)
        self._render = _bind(self.lib, "mpv_render_context_render", C.c_int, ptr, C.POINTER(RenderParam))
        self._render_free = _bind(self.lib, "mpv_render_context_free", None, ptr)
        self.handle = self._create()
        self.render_context = ptr()
        self._resolver = None
        self._callback = None
        if not self.handle:
            raise MpvError("mpv_create failed")
        try:
            self.check(self._set_option(self.handle, b"vo", b"libmpv"))
            self.check(self._set_option(self.handle, b"terminal", b"no"))
            if ytdl is not None:
                self.check(self._set_option(self.handle, b"ytdl", b"yes" if ytdl else b"no"))

            self.check(self._initialize(self.handle))
        except Exception:
            self.close()
            raise

    def check(self, code):
        """Raise a readable error for a negative libmpv return code."""
        if code < 0:
            raise MpvError(self._error(code).decode("utf-8", "replace"))

    def load(self, filename, request_id):
        """Submit a file or URL replacement; poll events for the tagged reply.

        Calls, polling and close must be serialized by the owner. The reply
        identifies the command, but START_FILE does not; serializing loads alone
        cannot prove which command caused a start. A successful reply only means
        the playlist was changed, not loaded.
        """
        import os

        if not self.handle:
            raise MpvError("mpv core is closed")
        if not 0 < request_id < 2**64:
            raise ValueError("request_id must be a nonzero uint64")
        args = (C.c_char_p * 4)(b"loadfile", os.fsencode(filename), b"replace", None)
        self.check(self._command_async(self.handle, request_id, args))

    def poll_event(self):
        """Return copied event fields, or None when the queue is empty.

        Only one thread may poll a handle. Unknown events have no payload;
        event data is copied before the next mpv_wait_event call.
        """
        if not self.handle:
            return None
        event = self._wait_event(self.handle, 0).contents
        if not event.event_id:
            return None
        result = {"id": event.event_id, "error": event.error, "request_id": event.reply_userdata}
        if event.event_id == 6 and event.data:
            result["entry_id"] = C.cast(event.data, C.POINTER(StartFile)).contents.playlist_entry_id
        elif event.event_id == 7 and event.data:
            end = C.cast(event.data, C.POINTER(EndFile)).contents
            result.update(entry_id=end.playlist_entry_id, reason=end.reason, file_error=end.error,
                          insert_id=end.playlist_insert_id, insert_count=end.playlist_insert_num_entries)
        return result

    def error_string(self, code):
        """Describe a libmpv error code without retaining native event data."""
        return self._error(code).decode("utf-8", "replace")

    def create_render_context(self, resolver, callback):
        """Create the render context while the owning GL context is current."""
        if not self.handle:
            raise MpvError("mpv core is closed")
        if self.render_context:
            raise MpvError("render context already exists")
        self._resolver = GetProcAddress(resolver)
        self._callback = UpdateCallback(callback)
        api = C.create_string_buffer(b"opengl")
        init = OpenGLInitParams(self._resolver, None)
        params = (RenderParam * 3)(
            RenderParam(1, C.cast(api, C.c_void_p)),
            RenderParam(2, C.cast(C.pointer(init), C.c_void_p)),
            RenderParam(0, None),
        )
        try:
            self.check(self._render_create(C.byref(self.render_context), self.handle, params))
            self._render_callback(self.render_context, C.cast(self._callback, C.c_void_p), None)
        except Exception:
            self.free_render_context()
            raise

    def render(self, fbo, width, height):
        """Render into Qt's current framebuffer in physical pixels."""
        target = OpenGLFBO(fbo, width, height, 0)
        flip = C.c_int(1)
        params = (RenderParam * 3)(
            RenderParam(3, C.cast(C.pointer(target), C.c_void_p)),
            RenderParam(4, C.cast(C.pointer(flip), C.c_void_p)),
            RenderParam(0, None),
        )
        self.check(self._render(self.render_context, params))

    def free_render_context(self):
        """Detach callbacks and free rendering while its GL context is current."""
        if self.render_context:
            self._render_callback(self.render_context, None, None)
            self._render_free(self.render_context)
            self.render_context = C.c_void_p()
        self._callback = None
        self._resolver = None

    def close(self, finished=None):
        """Destroy the core on a worker after its renderer has been freed.

        The completion callback runs on the worker thread. Callers must keep
        their event loop alive until it fires and must not use the core again.
        """
        if self.render_context:
            raise RuntimeError("free the render context with its GL context current first")
        handle, self.handle = self.handle, None
        if handle:
            def destroy():
                try:
                    self._destroy(handle)
                finally:
                    if finished is not None:
                        finished()

            threading.Thread(target=destroy, name="mpv-termination").start()
        elif finished is not None:
            finished()
