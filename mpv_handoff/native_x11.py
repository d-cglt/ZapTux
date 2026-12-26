"""Worker-owned X11 child for experimental libmpv window output."""

import ctypes as C
import ctypes.util


class _XErrorEvent(C.Structure):
    _fields_ = [('type', C.c_int), ('display', C.c_void_p),
                ('resourceid', C.c_ulong), ('serial', C.c_ulong),
                ('error_code', C.c_ubyte), ('request_code', C.c_ubyte),
                ('minor_code', C.c_ubyte)]


_ERROR_HANDLER = C.CFUNCTYPE(C.c_int, C.c_void_p, C.POINTER(_XErrorEvent))


def _bind(lib, name, result, *args):
    function = getattr(lib, name)
    function.restype, function.argtypes = result, list(args)
    return function


class NativeWindow:
    def __init__(self, parent, size):
        library = ctypes.util.find_library('X11')
        if not library:
            raise RuntimeError('X11 library not found')
        lib = C.CDLL(library)
        p, w, i, u = C.c_void_p, C.c_ulong, C.c_int, C.c_uint
        self._close = _bind(lib, 'XCloseDisplay', i, p)
        self._create = _bind(lib, 'XCreateSimpleWindow', w, p, w, i, i, u, u, u, w, w)
        self._map = _bind(lib, 'XMapWindow', i, p, w)
        self._lower = _bind(lib, 'XLowerWindow', i, p, w)
        self._resize = _bind(lib, 'XResizeWindow', i, p, w, u, u)
        self._destroy = _bind(lib, 'XDestroyWindow', i, p, w)
        self._sync = _bind(lib, 'XSync', i, p, i)
        self._set_error_handler = _bind(lib, 'XSetErrorHandler', C.c_void_p, C.c_void_p)
        self.display = _bind(lib, 'XOpenDisplay', p, C.c_char_p)(None)
        self.window = 0
        if not self.display:
            raise RuntimeError('XOpenDisplay failed')
        try:
            def create():
                # A retired worker's window event may never be consumed. Start
                # off-host so it cannot cover the current player even then.
                self.window = self._create(self.display, parent, -32768, -32768, *size, 0, 0, 0)
                if not self.window:
                    raise RuntimeError('XCreateSimpleWindow failed')
                self._lower(self.display, self.window)
                self._map(self.display, self.window)
            self._checked(create)
        except BaseException:
            self.close()
            raise

    def _checked(self, operation):
        errors = []
        @_ERROR_HANDLER
        def handler(display, event):
            errors.append(event.contents.error_code)
            return 0
        previous = self._set_error_handler(C.cast(handler, C.c_void_p))
        try:
            operation()
            self._sync(self.display, 0)
        finally:
            self._set_error_handler(previous)
        if errors:
            raise RuntimeError(f'X11 request failed (error {errors[0]})')

    def resize(self, size):
        self._checked(lambda: self._resize(self.display, self.window, *size))

    def close(self):
        if self.display:
            try:
                if self.window:
                    try:
                        self._checked(lambda: self._destroy(self.display, self.window))
                    except RuntimeError:
                        pass  # The parent may already have destroyed its children.
            finally:
                self._close(self.display)
                self.display = None
                self.window = 0
