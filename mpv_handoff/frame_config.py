"""Shared, bounded software frame dimensions for the widget and worker."""

DEFAULT_FRAME_SIZE = (1280, 720)
MAX_DIMENSION = 3840
MAX_PIXELS = 3840 * 2160
# Two unsigned 32-bit dimensions followed by packed RGB32 pixels.
FRAME_HEADER = 8
FRAME_STORAGE = FRAME_HEADER + MAX_PIXELS * 4


def frame_dimensions(value):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError('frame_size must be a (width, height) pair')
    width, height = value
    if any(not isinstance(n, int) or isinstance(n, bool) for n in (width, height)):
        raise ValueError('frame dimensions must be integers')
    if not (1 <= width <= MAX_DIMENSION and 1 <= height <= MAX_DIMENSION):
        raise ValueError(f'frame dimensions must be between 1 and {MAX_DIMENSION}')
    if width * height > MAX_PIXELS:
        raise ValueError(f'frame size must not exceed {MAX_PIXELS} pixels')
    return width, height
