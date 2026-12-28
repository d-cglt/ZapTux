"""Small checked XCB operations for experimental worker-owned child windows.

A separate connection keeps asynchronous X errors from reaching Qt's Xlib error
handler. Operations can still fail if a worker destroys its window concurrently.
"""
import ctypes as C
import ctypes.util


class _Cookie(C.Structure):
    _fields_ = [('sequence', C.c_uint)]


class _XcbError(C.Structure):
    _fields_ = [('response_type', C.c_uint8), ('error_code', C.c_uint8)]


class X11RequestError(OSError):
    def __init__(self, code):
        super().__init__(f'X11 window operation failed (error {code})')
        self.code = code


class _Rectangle(C.Structure):
    _fields_ = [('x', C.c_int16), ('y', C.c_int16),
                ('width', C.c_uint16), ('height', C.c_uint16)]


class _ExtensionReply(C.Structure):
    _fields_ = [('response_type', C.c_uint8), ('pad', C.c_uint8),
                ('sequence', C.c_uint16), ('length', C.c_uint32),
                ('present', C.c_uint8)]


def _bind(lib, name, result, *arguments):
    function = getattr(lib, name)
    function.restype, function.argtypes = result, list(arguments)
    return function


def _open_shape_library():
    # find_library can miss libraries shipped in an application's library path.
    name = ctypes.util.find_library('xcb-shape') or 'libxcb-shape.so.0'
    try:
        return C.CDLL(name)
    except OSError as exc:
        raise RuntimeError(f'libxcb-shape is unavailable (could not load {name}): {exc}') from exc


class X11Native:
    def __init__(self):
        name = ctypes.util.find_library('xcb')
        if not name:
            raise RuntimeError('libxcb is unavailable')
        self.lib = C.CDLL(name)
        ptr, uint = C.c_void_p, C.c_uint32
        self._connect = _bind(self.lib, 'xcb_connect', ptr, C.c_char_p, ptr)
        self._error = _bind(self.lib, 'xcb_connection_has_error', C.c_int, ptr)
        self._disconnect = _bind(self.lib, 'xcb_disconnect', None, ptr)
        self._max_request_length = _bind(self.lib, 'xcb_get_maximum_request_length', uint, ptr)
        self._configure = _bind(self.lib, 'xcb_configure_window_checked', _Cookie, ptr, uint, C.c_uint16, C.POINTER(uint))
        self._unmap = _bind(self.lib, 'xcb_unmap_window_checked', _Cookie, ptr, uint)
        self._check = _bind(self.lib, 'xcb_request_check', ptr, ptr, _Cookie)
        self._get_attributes = _bind(self.lib, 'xcb_get_window_attributes', _Cookie, ptr, uint)
        self._attributes_reply = _bind(self.lib, 'xcb_get_window_attributes_reply', ptr, ptr, _Cookie, C.POINTER(ptr))
        self._free = C.CDLL(None).free
        self._free.argtypes, self._free.restype = [ptr], None
        self._shape_lib = None
        self.connection = self._connect(None, None)
        if not self.connection or self._error(self.connection):
            if self.connection:
                self._disconnect(self.connection)
            self.connection = None
            raise RuntimeError('cannot connect to X11')

    def _checked(self, cookie):
        error = self._check(self.connection, cookie)
        if error:
            code = C.cast(error, C.POINTER(_XcbError)).contents.error_code
            self._free(error)
            if self._error(self.connection):
                raise OSError('X11 connection failed')
            raise X11RequestError(code)
        if self._error(self.connection):
            raise OSError('X11 connection failed')

    def window_exists(self, window):
        error = C.c_void_p()
        reply = self._attributes_reply(self.connection, self._get_attributes(self.connection, window), C.byref(error))
        try:
            if self._error(self.connection):
                raise OSError('X11 connection failed')
            if error.value:
                code = C.cast(error, C.POINTER(_XcbError)).contents.error_code
                if code == 3:  # BadWindow
                    return False
                raise OSError(f'X11 window query failed (error {code})')
            if not reply:
                raise OSError('X11 window query returned no reply')
            return True
        finally:
            if reply:
                self._free(reply)
            if error.value:
                self._free(error.value)

    def place(self, window, width, height, visible):
        # Uncommitted windows are kept mapped but completely outside the host;
        # some VOs stop producing the readiness heuristic when unmapped.
        position = 0 if visible else -32768
        values = (C.c_uint32 * 4)(position & 0xffffffff, position & 0xffffffff,
                                 max(1, width), max(1, height))
        self._checked(self._configure(self.connection, window, 0x0f, values))

    def raise_window(self, window):
        values = (C.c_uint32 * 1)(0)  # XCB_STACK_MODE_ABOVE
        self._checked(self._configure(self.connection, window, 0x40, values))

    def hide(self, window):
        try:
            self._checked(self._unmap(self.connection, window))
        except X11RequestError as exc:
            if exc.code != 3:  # The worker may already have destroyed its window.
                raise

    def _load_shape(self):
        if self._shape_lib is not None:
            return
        lib = _open_shape_library()
        ptr, uint = C.c_void_p, C.c_uint32
        extension_data = _bind(self.lib, 'xcb_get_extension_data', C.POINTER(_ExtensionReply), ptr, ptr)
        extension = C.c_byte.in_dll(lib, 'xcb_shape_id')
        reply = extension_data(self.connection, C.addressof(extension))
        if not reply or not reply.contents.present:
            if self._error(self.connection):
                raise OSError('X11 connection failed')
            raise RuntimeError('X11 SHAPE extension is unavailable')
        rectangles = _bind(lib, 'xcb_shape_rectangles_checked', _Cookie, ptr,
                           C.c_uint8, C.c_uint8, C.c_uint8, uint,
                           C.c_int16, C.c_int16, uint, C.POINTER(_Rectangle))
        mask = _bind(lib, 'xcb_shape_mask_checked', _Cookie, ptr,
                     C.c_uint8, C.c_uint8, uint, C.c_int16, C.c_int16, uint)
        self._shape_rectangles, self._shape_mask = rectangles, mask
        self._shape_lib = lib

    def set_bounding_shape(self, window, region):
        """Set host bounding shape from physical-pixel QRegion, or reset with None."""
        rects = []
        if region is not None:
            for rect in region:
                x, y, width, height = rect.getRect()
                if not (-32768 <= x <= 32767 and -32768 <= y <= 32767 and
                        0 < width <= 65535 and 0 < height <= 65535):
                    raise ValueError('region rectangle exceeds X11 SHAPE coordinate limits')
                rects.append(_Rectangle(x, y, width, height))
            # Keep within the core protocol request limit, even without BIG-REQUESTS.
            if 16 + 8 * len(rects) > 65535 * 4:
                raise ValueError('region has too many rectangles for an X11 SHAPE request')
        self._load_shape()
        if region is not None and 16 + 8 * len(rects) > min(65535, self._max_request_length(self.connection)) * 4:
            raise ValueError('region exceeds the X11 server request size limit')
        if region is None:
            # ShapeSet, ShapeBounding, pixmap None restores the default shape.
            cookie = self._shape_mask(self.connection, 0, 0, window, 0, 0, 0)
        else:
            array = (_Rectangle * len(rects))(*rects)
            # ShapeSet, ShapeBounding, Unsorted; zero rectangles is an empty shape.
            cookie = self._shape_rectangles(self.connection, 0, 0, 0, window,
                                            0, 0, len(rects), array)
        self._checked(cookie)

    def close(self):
        if self.connection:
            self._disconnect(self.connection)
            self.connection = None
