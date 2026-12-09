"""Keeps the computer and its screen awake while the player is open.

A controller doesn't count as activity for the system's idle timers, and a stream
watched while someone plays with a controller on the PS5 has no input here at all.
Each hold ends with the player process, so a crash can't leave the computer awake.
"""
import ctypes
import sys

REASON = 'Orbit Play is streaming from your PS5'


def _windows():
    continuous, system, display = 0x80000000, 0x00000001, 0x00000002
    state = ctypes.windll.kernel32.SetThreadExecutionState
    state.argtypes, state.restype = [ctypes.c_uint32], ctypes.c_uint32
    if not state(continuous | system | display):
        raise OSError('SetThreadExecutionState failed')
    # The state belongs to the thread that set it: the player's GUI thread.
    return lambda: state(continuous)


def _macos():
    iokit = ctypes.CDLL('/System/Library/Frameworks/IOKit.framework/IOKit')
    cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    create = iokit.IOPMAssertionCreateWithName
    create.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    create.restype = ctypes.c_int
    release = iokit.IOPMAssertionRelease
    release.argtypes, release.restype = [ctypes.c_uint32], ctypes.c_int
    utf8, level_on = 0x08000100, 255
    # kIOPMAssertionTypePreventUserIdleDisplaySleep also keeps the system awake.
    kind = cf.CFStringCreateWithCString(None, b'PreventUserIdleDisplaySleep', utf8)
    name = cf.CFStringCreateWithCString(None, REASON.encode(), utf8)
    assertion = ctypes.c_uint32()
    try:
        result = create(kind, level_on, name, ctypes.byref(assertion))
    finally:
        cf.CFRelease(kind)
        cf.CFRelease(name)
    if result:
        raise OSError(f'IOPMAssertionCreateWithName failed: {result}')
    return lambda: release(assertion.value)


def _linux():
    """Ask the desktop through D-Bus: its portal first (GNOME, KDE and others),
    then the older screensaver service."""
    from PyQt6.QtCore import QMetaType, QVariant
    from PyQt6.QtDBus import QDBusConnection, QDBusMessage
    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        raise OSError('No D-Bus session bus.')

    def uint(value):
        variant = QVariant(value)
        variant.convert(QMetaType(QMetaType.Type.UInt.value))
        return variant

    def call(service, path, interface, method, *arguments):
        message = QDBusMessage.createMethodCall(service, path, interface, method)
        message.setArguments(list(arguments))
        reply = bus.call(message, timeout=2000)
        if reply.type() != QDBusMessage.MessageType.ReplyMessage:
            raise OSError(reply.errorMessage() or reply.errorName())
        return reply.arguments()

    portal = 'org.freedesktop.portal.Desktop'
    try:
        # Flags 4 | 8: suspending and going idle.
        handle = call(portal, '/org/freedesktop/portal/desktop', 'org.freedesktop.portal.Inhibit',
                      'Inhibit', '', uint(12), {'reason': REASON})[0]
        path = handle.path() if hasattr(handle, 'path') else str(handle)
        return lambda: call(portal, path, 'org.freedesktop.portal.Request', 'Close')
    except OSError:
        pass
    service, path = 'org.freedesktop.ScreenSaver', '/org/freedesktop/ScreenSaver'
    cookie = call(service, path, service, 'Inhibit', 'Orbit Play', REASON)[0]
    return lambda: call(service, path, service, 'UnInhibit', uint(cookie))


HOLDERS = {'win32': _windows, 'darwin': _macos, 'linux': _linux}


class KeepAwake:
    """Holds off sleep and the screen turning off from start() until stop()."""

    def __init__(self, platform=None):
        self.hold = HOLDERS.get(platform or sys.platform)
        self.release = None

    def start(self):
        if self.release is None and self.hold:
            try:
                self.release = self.hold()
            except Exception:
                self.release = None  # A convenience: the stream works without it.
        return self.release is not None

    def stop(self):
        release, self.release = self.release, None
        if release:
            try:
                release()
            except Exception:
                pass
