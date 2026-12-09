"""Small calls to the window system that Qt doesn't offer, kept to the platforms that need them."""
import ctypes

from PyQt6.QtGui import QGuiApplication

# NSWindowCollectionBehavior: on every desktop Space, and allowed beside another app's full screen.
_ALL_SPACES = 1 << 0
_FULL_SCREEN_AUXILIARY = 1 << 8


def _objc():
    objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    return objc


def _send(receiver, selector, restype, *args):
    """objc_msgSend with unsigned-long arguments (all these selectors need)."""
    objc = _objc()
    address = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
    call = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *[ctypes.c_ulong] * len(args))(address)
    return call(receiver, objc.sel_registerName(selector), *args)


def _ns_window(widget):
    # winId is the NSView; the window server's window is its NSWindow.
    return _send(int(widget.winId()), b'window', ctypes.c_void_p)


def window_number(widget):
    """The window system's ID for a shown window: what screencapture -l takes on a Mac, an X11 ID on Linux."""
    platform = QGuiApplication.platformName()
    try:
        if platform == 'cocoa':
            window = _ns_window(widget)
            return int(_send(window, b'windowNumber', ctypes.c_long)) if window else None
        if platform == 'xcb':
            return int(widget.winId())
    except (OSError, AttributeError, ValueError):
        pass
    return None


def follow_spaces(widget, on):
    """On a Mac, show a window on every desktop Space and beside other apps' full-screen windows, or stop.
    Qt's stay-on-top flag keeps it above other windows; elsewhere that flag is all there is."""
    if QGuiApplication.platformName() != 'cocoa':
        return False
    try:
        window = _ns_window(widget)
        if not window:
            return False
        behaviour = int(_send(window, b'collectionBehavior', ctypes.c_ulong))
        flags = _ALL_SPACES | _FULL_SCREEN_AUXILIARY
        _send(window, b'setCollectionBehavior:', None, behaviour | flags if on else behaviour & ~flags)
        return True
    except (OSError, AttributeError, ValueError):
        return False
