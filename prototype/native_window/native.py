"""Experimental worker-owned X11 window and libmpv GPU output; not app code."""

import ctypes as C
import ctypes.util
import locale
import multiprocessing
import os
import queue
import threading
import time


def bind(lib, name, restype, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = restype, list(args)
    return fn


class Event(C.Structure):
    _fields_ = [("id", C.c_int), ("error", C.c_int),
                ("reply", C.c_uint64), ("data", C.c_void_p)]


class EndFile(C.Structure):
    _fields_ = [("reason", C.c_int), ("error", C.c_int)]


class Log(C.Structure):
    _fields_ = [("prefix", C.c_char_p), ("level", C.c_char_p),
                ("text", C.c_char_p), ("log_level", C.c_int)]


class X11:
    def __init__(self):
        library = ctypes.util.find_library("X11")
        if not library:
            raise RuntimeError("X11 library not found")
        self.lib = C.CDLL(library)
        p, w, i, u = C.c_void_p, C.c_ulong, C.c_int, C.c_uint
        self.open = bind(self.lib, "XOpenDisplay", p, C.c_char_p)
        self.close = bind(self.lib, "XCloseDisplay", i, p)
        self.create = bind(self.lib, "XCreateSimpleWindow", w, p, w, i, i, u, u, u, w, w)
        self.map = bind(self.lib, "XMapWindow", i, p, w)
        self.resize = bind(self.lib, "XResizeWindow", i, p, w, u, u)
        self.destroy = bind(self.lib, "XDestroyWindow", i, p, w)
        self.sync = bind(self.lib, "XSync", i, p, i)
        self.display = self.open(None)
        if not self.display:
            raise RuntimeError("XOpenDisplay failed")


class Outbox:
    """Keep a slow or absent reader from blocking the native event loop."""

    def __init__(self, connection, capacity=64):
        self.connection = connection
        self.messages = queue.Queue(maxsize=capacity)
        self.thread = threading.Thread(target=self._send, daemon=True)
        self.thread.start()

    def _send(self):
        while True:
            message = self.messages.get()
            if message is None:
                return
            try:
                self.connection.send(message)
            except (BrokenPipeError, EOFError, OSError):
                return

    def send(self, message, important=False):
        try:
            self.messages.put_nowait(message)
        except queue.Full:
            if important:
                try:
                    self.messages.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self.messages.put_nowait(message)
                except queue.Full:
                    pass

    def close(self):
        self.send(None, important=True)
        self.thread.join(0.1)


def worker(connection, parent, width, height, filename):
    """All X11 and mpv calls occur here, independently of Qt's GUI process."""
    x = None
    handle = None
    terminate = None
    child = None
    outbox = Outbox(connection)
    try:
        locale.setlocale(locale.LC_NUMERIC, "C")
        x = X11()
        child = x.create(x.display, parent, 0, 0, max(1, width), max(1, height), 0, 0, 0)
        if not child:
            raise RuntimeError("XCreateSimpleWindow failed")
        x.map(x.display, child)
        x.sync(x.display, 0)
        outbox.send({"type": "window", "parent": parent, "child": child, "pid": os.getpid()})

        library = ctypes.util.find_library("mpv")
        if not library:
            raise RuntimeError("libmpv not found")
        lib = C.CDLL(library)
        p = C.c_void_p
        create = bind(lib, "mpv_create", p)
        option = bind(lib, "mpv_set_option_string", C.c_int, p, C.c_char_p, C.c_char_p)
        initialize = bind(lib, "mpv_initialize", C.c_int, p)
        command = bind(lib, "mpv_command", C.c_int, p, C.POINTER(C.c_char_p))
        wait = bind(lib, "mpv_wait_event", C.POINTER(Event), p, C.c_double)
        logs = bind(lib, "mpv_request_log_messages", C.c_int, p, C.c_char_p)
        prop = bind(lib, "mpv_get_property_string", p, p, C.c_char_p)
        free = bind(lib, "mpv_free", None, p)
        terminate = bind(lib, "mpv_terminate_destroy", None, p)
        error = bind(lib, "mpv_error_string", C.c_char_p, C.c_int)
        handle = create()
        if not handle:
            raise RuntimeError("mpv_create failed")

        def check(result):
            if result < 0:
                raise RuntimeError(error(result).decode("utf-8", "replace"))

        for key, value in (("config", "no"), ("terminal", "no"), ("input-default-bindings", "no"),
                           ("osc", "no"), ("ytdl", "no"), ("audio", "no"),
                           ("vo", "gpu"), ("gpu-api", "opengl"), ("gpu-context", "x11egl"),
                           ("hwdec", "no"), ("loop-file", "inf"), ("wid", str(child))):
            check(option(handle, key.encode(), value.encode()))
        check(initialize(handle))
        check(logs(handle, b"v"))
        args = (C.c_char_p * 4)(b"loadfile", os.fsencode(filename), b"replace", None)
        check(command(handle, args))
        next_sample = 0
        running = True
        while running:
            for _ in range(64):
                if not connection.poll():
                    break
                message = connection.recv()
                if message[0] == "close":
                    running = False
                    break
                if message[0] == "resize":
                    x.resize(x.display, child, max(1, int(message[1])), max(1, int(message[2])))
                    x.sync(x.display, 0)
                    outbox.send({"type": "resized", "width": message[1], "height": message[2]})
            if not running:
                break
            event = wait(handle, 0.02).contents
            if event.id == 2 and event.data:
                log = C.cast(event.data, C.POINTER(Log)).contents
                outbox.send({"type": "log", "prefix": (log.prefix or b"").decode(errors="replace")[:256],
                             "text": (log.text or b"").decode(errors="replace").strip()[:4096]})
            elif event.id == 8:
                outbox.send({"type": "file-loaded"})
            elif event.id == 7 and event.data:
                end = C.cast(event.data, C.POINTER(EndFile)).contents
                outbox.send({"type": "end-file", "reason": end.reason, "error": end.error})
            now = time.monotonic()
            if now >= next_sample:
                next_sample = now + 0.25
                values = {}
                for name in ("time-pos", "estimated-frame-number", "vo-configured", "video-params",
                             "video-out-params", "current-vo", "hwdec-current"):
                    value = prop(handle, name.encode())
                    if value:
                        values[name] = C.string_at(value).decode(errors="replace")[:4096]
                        free(value)
                if values:
                    outbox.send({"type": "sample", **values})
    except (EOFError, BrokenPipeError):
        pass
    except Exception as exc:
        outbox.send({"type": "error", "message": repr(exc)[:4096]}, important=True)
        raise
    finally:
        try:
            if handle and terminate is not None:
                terminate(handle)
        finally:
            try:
                if x:
                    try:
                        if child:
                            x.destroy(x.display, child)
                            x.sync(x.display, 0)
                    finally:
                        x.close(x.display)
            finally:
                outbox.close()
                connection.close()


def start_worker(parent, width, height, filename):
    if not os.path.isfile(filename):
        raise ValueError("a local regular file is required")
    ctx = multiprocessing.get_context("spawn")
    receiver, sender = ctx.Pipe()
    process = ctx.Process(target=worker, args=(sender, parent, width, height, os.path.abspath(filename)))
    try:
        process.start()
    except BaseException:
        receiver.close()
        raise
    finally:
        sender.close()
    return process, receiver


def stop_worker(process, connection, timeout=4):
    try:
        os.set_blocking(connection.fileno(), False)
        connection.send(("close",))
    except (BrokenPipeError, EOFError, OSError):
        pass
    process.join(timeout)
    forced = process.is_alive()
    if forced:
        process.terminate()
        process.join(2)
    if process.is_alive():
        process.kill()
        process.join(2)
    connection.close()
    return not forced and not process.is_alive() and process.exitcode == 0
