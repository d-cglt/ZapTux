"""Experimental X11/EGL libmpv renderer, independent of Qt.

Create, render, resize and close on one dedicated thread. The caller owns the
initialized libmpv core and must keep it alive until close succeeds. The update
callback may run on a libmpv thread: it must only wake the render thread, never
call libmpv or this renderer. Native driver calls can block; process isolation
and an external deadline are required for a hard initialization/shutdown bound.

render() returns tightly packed, top-down B,G,R,A bytes suitable for the
worker's RGB32 shared-memory payload on little-endian Linux. Alpha is opaque;
the caller remains responsible for locking, headers and notifications. This
module does not implement worker fallback or publication itself.
"""

import contextlib
import ctypes as C
import ctypes.util
import logging
import sys
import threading

from mpv_handoff.frame_config import frame_dimensions
from prototype.mpv_binding import OpenGLFBO, RenderParam


class EglRendererError(RuntimeError):
    """EGL or OpenGL initialization, rendering or cleanup failed."""


class EglCleanupError(RuntimeError):
    """Initialization failed and native resources could not be fully released.

    Keep the renderer and core alive; do not attach another renderer or destroy
    the core. A process owner must escalate termination if cleanup cannot finish.
    """

    def __init__(self, renderer):
        super().__init__('EGL initialization cleanup failed')
        self.renderer = renderer


def _library(name):
    path = ctypes.util.find_library(name)
    if not path:
        raise EglRendererError(f'lib{name} not found')
    try:
        return C.CDLL(path)
    except OSError as exc:
        raise EglRendererError(f'cannot load lib{name}: {exc}') from exc


def _bind(lib, name, result, *args):
    try:
        fn = getattr(lib, name)
    except AttributeError as exc:
        raise EglRendererError(f'missing native function {name}') from exc
    fn.restype = result
    fn.argtypes = list(args)
    return fn


class EglRenderer:
    """Own an X11 EGL context and libmpv render context for one core.

    ``display`` is an X display name, or None to use DISPLAY. ``on_update``
    receives no arguments and must be thread-safe and nonblocking. Dimensions
    obey the same limits as the worker and the driver's texture limit.
    Initialization errors raise EglRendererError (or the core's mpv error).
    No timer can interrupt a stuck native call.
    """

    def __init__(self, core, size, on_update, *, display=None):
        width, height = frame_dimensions(size)
        if sys.byteorder != 'little':
            raise EglRendererError('RGB32 publication requires little-endian byte order')
        if not callable(on_update):
            raise TypeError('on_update must be callable')
        if core.render_context:
            raise ValueError('core already has a render context')
        self._thread = threading.get_ident()
        self._core = core
        self._x = self._egl = None
        self._display = self._edpy = self._surface = self._context = None
        self._initialized = False
        self._ever_current = False
        self._resolver_error: BaseException | None = None
        self._fbo = C.c_uint()
        self._texture = C.c_uint()
        self._size = None
        self._pixels = None
        self._closed = False
        self._update = on_update
        try:
            self._open(display)
            self._load_gl()
            self.resize((width, height))
            core.create_render_context(self._resolve, self._request_update)
            if self._resolver_error is not None:
                raise EglRendererError('OpenGL function resolver failed') from self._resolver_error
        except BaseException:
            try:
                self.close()
            except Exception as cleanup_error:
                raise EglCleanupError(self) from cleanup_error
            raise

    def _open(self, display):
        p, i = C.c_void_p, C.c_int
        self._x = _library('X11')
        self._xopen = _bind(self._x, 'XOpenDisplay', p, C.c_char_p)
        self._xclose = _bind(self._x, 'XCloseDisplay', i, p)
        self._display = self._xopen(None if display is None else display.encode())
        if not self._display:
            raise EglRendererError('cannot open X11 display')
        self._egl = _library('EGL')
        egl = self._egl
        self._get_proc = _bind(egl, 'eglGetProcAddress', p, C.c_char_p)
        self._get_error = _bind(egl, 'eglGetError', i)
        self._initialize = _bind(egl, 'eglInitialize', i, p, C.POINTER(i), C.POINTER(i))
        self._terminate = _bind(egl, 'eglTerminate', i, p)
        self._bind_api = _bind(egl, 'eglBindAPI', i, C.c_uint)
        self._choose = _bind(egl, 'eglChooseConfig', i, p, C.POINTER(i), C.POINTER(p), i, C.POINTER(i))
        self._create_surface = _bind(egl, 'eglCreatePbufferSurface', p, p, p, C.POINTER(i))
        self._create_context = _bind(egl, 'eglCreateContext', p, p, p, p, C.POINTER(i))
        self._make_current = _bind(egl, 'eglMakeCurrent', i, p, p, p, p)
        self._destroy_surface = _bind(egl, 'eglDestroySurface', i, p, p)
        self._destroy_context = _bind(egl, 'eglDestroyContext', i, p, p)
        address = self._get_proc(b'eglGetPlatformDisplayEXT')
        if not address:
            raise EglRendererError('EGL X11 platform extension unavailable')
        get_platform = C.CFUNCTYPE(p, C.c_uint, p, C.POINTER(i))(address)
        self._edpy = get_platform(0x31D5, self._display, None)  # EGL_PLATFORM_X11_EXT
        if not self._edpy:
            self._error('eglGetPlatformDisplayEXT')
        if not self._initialize(self._edpy, None, None):
            self._error('eglInitialize')
        self._initialized = True
        if not self._bind_api(0x30A2):  # EGL_OPENGL_API
            self._error('eglBindAPI')
        attrs = (i * 13)(0x3033, 1, 0x3040, 8, 0x3024, 8, 0x3023, 8,
                         0x3022, 8, 0x3021, 8, 0x3038)
        config, count = p(), i()
        if not self._choose(self._edpy, attrs, C.byref(config), 1, C.byref(count)) or not count.value:
            self._error('eglChooseConfig (OpenGL pbuffer)')
        surface_attrs = (i * 5)(0x3057, 1, 0x3056, 1, 0x3038)
        self._surface = self._create_surface(self._edpy, config, surface_attrs)
        if not self._surface:
            self._error('eglCreatePbufferSurface')
        context_attrs = (i * 1)(0x3038)
        self._context = self._create_context(self._edpy, config, None, context_attrs)
        if not self._context:
            self._error('eglCreateContext')
        self._current()

    def _error(self, operation):
        raise EglRendererError(f'{operation} failed (EGL 0x{self._get_error():04x})')

    def _current(self):
        if not self._make_current(self._edpy, self._surface, self._surface, self._context):
            self._error('eglMakeCurrent')
        self._ever_current = True

    def _resolve(self, _opaque, name):
        try:
            address = self._get_proc(name)
            return int(address) if address else None
        except BaseException as exc:
            # ctypes callbacks cannot propagate exceptions across the C boundary.
            if self._resolver_error is None:
                self._resolver_error = exc
            with contextlib.suppress(BaseException):
                logging.getLogger('zaptux.egl').exception('OpenGL function resolver failed')
            return None

    def _request_update(self, _opaque):
        try:
            self._update()
        except BaseException:
            # Never propagate a Python exception across a native callback.
            with contextlib.suppress(BaseException):
                logging.getLogger('zaptux.egl').exception('EGL update callback failed')

    def _load_gl(self):
        u, i, p = C.c_uint, C.c_int, C.c_void_p
        def gl(name, result, *args):
            address = self._get_proc(name.encode('ascii'))
            if not address:
                raise EglRendererError(f'missing OpenGL function {name}')
            return C.CFUNCTYPE(result, *args)(address)
        self._gl_error = gl('glGetError', u)
        self._get_integer = gl('glGetIntegerv', None, u, C.POINTER(i))
        self._gen_textures = gl('glGenTextures', None, i, C.POINTER(u))
        self._delete_textures = gl('glDeleteTextures', None, i, C.POINTER(u))
        self._bind_texture = gl('glBindTexture', None, u, u)
        self._tex_parameter = gl('glTexParameteri', None, u, u, i)
        self._tex_image = gl('glTexImage2D', None, u, i, i, i, i, i, u, u, p)
        self._gen_fbos = gl('glGenFramebuffers', None, i, C.POINTER(u))
        self._delete_fbos = gl('glDeleteFramebuffers', None, i, C.POINTER(u))
        self._bind_fbo = gl('glBindFramebuffer', None, u, u)
        self._attach = gl('glFramebufferTexture2D', None, u, u, u, u, i)
        self._check_fbo = gl('glCheckFramebufferStatus', u, u)
        self._read_pixels = gl('glReadPixels', None, i, i, i, i, u, u, p)
        self._pixel_store = gl('glPixelStorei', None, u, i)
        self._bind_buffer = gl('glBindBuffer', None, u, u)
        limit = i()
        self._get_integer(0x0D33, C.byref(limit))  # GL_MAX_TEXTURE_SIZE
        self._gl_check('query texture limit')
        self._limit = limit.value
        if self._limit <= 0:
            raise EglRendererError('invalid GL_MAX_TEXTURE_SIZE')

    def _gl_check(self, operation):
        error = self._gl_error()
        if error:
            raise EglRendererError(f'{operation} failed (OpenGL 0x{error:04x})')

    def _assert_owner(self):
        if threading.get_ident() != self._thread:
            raise RuntimeError('renderer must be used on its owning thread')
        if self._closed:
            raise RuntimeError('renderer is closed')

    @property
    def size(self):
        return self._size

    def resize(self, size):
        """Replace the target transactionally; a failed resize retains the old target."""
        self._assert_owner()
        w, h = frame_dimensions(size)
        if w > self._limit or h > self._limit:
            raise EglRendererError(f'frame exceeds GL_MAX_TEXTURE_SIZE {self._limit}')
        if self._size == (w, h):
            return
        pixels = (C.c_ubyte * (w * h * 4))()
        self._current()
        texture, fbo = C.c_uint(), C.c_uint()
        try:
            self._gen_textures(1, C.byref(texture))
            self._bind_texture(0x0DE1, texture.value)
            self._tex_parameter(0x0DE1, 0x2801, 0x2601)
            self._tex_parameter(0x0DE1, 0x2800, 0x2601)
            self._tex_image(0x0DE1, 0, 0x8058, w, h, 0, 0x1908, 0x1401, None)
            self._gen_fbos(1, C.byref(fbo))
            self._bind_fbo(0x8D40, fbo.value)
            self._attach(0x8D40, 0x8CE0, 0x0DE1, texture.value, 0)
            status = self._check_fbo(0x8D40)
            self._gl_check('allocate framebuffer')
            if not texture.value or not fbo.value or status != 0x8CD5:
                raise EglRendererError(f'incomplete framebuffer: 0x{status:04x}')
        except BaseException:
            if fbo.value:
                self._delete_fbos(1, C.byref(fbo))
            if texture.value:
                self._delete_textures(1, C.byref(texture))
            raise
        if self._fbo.value:
            self._delete_fbos(1, C.byref(self._fbo))
        if self._texture.value:
            self._delete_textures(1, C.byref(self._texture))
        self._fbo, self._texture, self._size, self._pixels = fbo, texture, (w, h), pixels

    def render(self):
        """Render the current mpv frame and return packed top-down RGB32 bytes."""
        return bytes(self.render_view())

    def render_view(self):
        """Return a read-only RGB32 view, valid until the next render on this thread.

        Resize replaces the backing allocation; existing views keep it alive.
        Callbacks only signal updates and must not render or modify the view.
        """
        self._assert_owner()
        self._current()
        if self._size is None or self._pixels is None:
            raise EglRendererError('framebuffer is not initialized')
        w, h = self._size
        # Unlike the Qt surface, leave mpv's flip disabled so the first
        # glReadPixels row corresponds to the top of the published image.
        target = OpenGLFBO(self._fbo.value, w, h, 0)
        flip = C.c_int(0)
        params = (RenderParam * 3)(
            RenderParam(3, C.cast(C.pointer(target), C.c_void_p)),
            RenderParam(4, C.cast(C.pointer(flip), C.c_void_p)),
            RenderParam(0, None),
        )
        self._core.check(self._core._render(self._core.render_context, params))
        if self._resolver_error is not None:
            raise EglRendererError('OpenGL function resolver failed') from self._resolver_error
        self._bind_fbo(0x8D40, self._fbo.value)
        self._bind_buffer(0x88EB, 0)  # GL_PIXEL_PACK_BUFFER
        self._pixel_store(0x0D05, 1)  # GL_PACK_ALIGNMENT
        self._pixel_store(0x0D02, 0)  # GL_PACK_ROW_LENGTH
        self._pixel_store(0x0D03, 0)  # GL_PACK_SKIP_ROWS
        self._pixel_store(0x0D04, 0)  # GL_PACK_SKIP_PIXELS
        self._read_pixels(0, 0, w, h, 0x80E1, 0x1401, self._pixels)  # GL_BGRA
        self._gl_check('frame readback')
        return memoryview(self._pixels).cast('B').toreadonly()

    def close(self):
        """Free mpv first while GL is current, then destroy EGL and X11 resources.

        If making the context current or freeing mpv fails, resources are kept
        for retry and the core must not be destroyed.
        """
        if threading.get_ident() != self._thread:
            raise RuntimeError('renderer must be used on its owning thread')
        if self._closed:
            return
        if self._context and self._surface:
            if self._core.render_context or self._fbo.value or self._texture.value:
                self._current()
            if self._core.render_context:
                self._core.free_render_context()
            if self._fbo.value:
                self._delete_fbos(1, C.byref(self._fbo))
                self._fbo.value = 0
            if self._texture.value:
                self._delete_textures(1, C.byref(self._texture))
                self._texture.value = 0
            if self._ever_current:
                if not self._make_current(self._edpy, None, None, None):
                    self._error('eglMakeCurrent release')
                self._ever_current = False
        if self._context:
            if not self._destroy_context(self._edpy, self._context):
                self._error('eglDestroyContext')
            self._context = None
        if self._surface:
            if not self._destroy_surface(self._edpy, self._surface):
                self._error('eglDestroySurface')
            self._surface = None
        if self._initialized:
            if not self._terminate(self._edpy):
                self._error('eglTerminate')
            self._initialized = False
        if self._display:
            self._xclose(self._display)
            self._display = None
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
