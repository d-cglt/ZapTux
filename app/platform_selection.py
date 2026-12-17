"""Select a compatible Qt backend before QApplication is created."""


def prefer_xwayland(environ, argv, xcb_available):
    """Use XWayland on KDE Wayland when available, unless explicitly overridden.

    Native Wayland has no standard request for a normal window to stay above
    other applications. Other compositors and explicit Qt platform selections are
    left unchanged; an X display and the Qt XCB plugin must both be present.
    """
    desktops = environ.get('XDG_CURRENT_DESKTOP', '').lower().split(':')
    explicit = ('QT_QPA_PLATFORM' in environ or
                any(arg == '-platform' or arg.startswith('-platform=') for arg in argv[1:]))
    return (not explicit and environ.get('XDG_SESSION_TYPE', '').lower() == 'wayland'
            and 'kde' in desktops and bool(environ.get('DISPLAY')) and xcb_available)
