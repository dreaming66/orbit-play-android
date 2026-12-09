"""Zero-copy Apple Metal video widget rendering VideoToolbox CVPixelBuffer frames (SDR & HDR)."""
import ctypes
from pathlib import Path
import sys

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QWidget
from chiaki_py.gui.stream.views.base_view import VideoMixin

from .runtime import ROOT

_PICTURE_INT = {'fit': 0, 'fill': 1, 'stretch': 2}
_lib = None
_lib_checked = False


def library_path():
    candidates = [
        ROOT / 'resources' / 'liborbit_metal.dylib',
        Path(__file__).resolve().parent.parent / 'resources' / 'liborbit_metal.dylib',
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _load():
    global _lib, _lib_checked
    if _lib_checked:
        return _lib
    _lib_checked = True
    if sys.platform != 'darwin':
        return None
    path = library_path()
    if path is None:
        return None
    try:
        lib = ctypes.CDLL(str(path))
        lib.orbit_metal_attach.argtypes = [ctypes.c_uint64]
        lib.orbit_metal_attach.restype = ctypes.c_void_p
        lib.orbit_metal_resize.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_double]
        lib.orbit_metal_resize.restype = None
        lib.orbit_metal_render.argtypes = [
            ctypes.c_void_p, ctypes.c_uint64,
            ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        lib.orbit_metal_render.restype = ctypes.c_int
        lib.orbit_metal_detach.argtypes = [ctypes.c_void_p]
        lib.orbit_metal_detach.restype = None
        _lib = lib
    except OSError:
        _lib = None
    return _lib


def available():
    return _load() is not None


class MetalVideoWidget(VideoMixin, QWidget):
    """Presents VideoToolbox frames directly via CAMetalLayer with zero CPU copy or sws_scale."""

    def __init__(self, session, frame_thread, fps_thread, parent=None):
        super().__init__(frame_thread, fps_thread, parent)
        self.session = session
        self.picture = 'fit'
        self._ctx = None
        self._last_size = (frame_thread.width, frame_thread.height)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

    def paintEngine(self):
        return None

    def paintEvent(self, event):
        pass

    def _ensure_ctx(self):
        lib = _load()
        if lib is None:
            return None
        if self._ctx is None:
            wid = int(self.winId())
            if wid:
                self._ctx = lib.orbit_metal_attach(wid)
                if self._ctx:
                    lib.orbit_metal_resize(self._ctx, max(1, self.width()), max(1, self.height()), float(self.devicePixelRatioF() or 1.0))
        return self._ctx

    def showEvent(self, event):
        super().showEvent(event)
        self._ensure_ctx()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        lib = _load()
        if lib is not None and self._ctx:
            lib.orbit_metal_resize(self._ctx, max(1, self.width()), max(1, self.height()), float(self.devicePixelRatioF() or 1.0))

    def _render(self):
        lib = _load()
        frame = self._frame
        if lib is None or frame is None:
            return
        try:
            pb = int(frame.cv_pixel_buffer)
        except Exception:
            return
        if not pb:
            return
        ctx = self._ensure_ctx()
        if not ctx:
            return
        self._fps_thread.tick_render()
        w = int(frame.width)
        h = int(frame.height)
        self._last_size = (w, h)
        mode = _PICTURE_INT.get(self.picture, 0)
        lib.orbit_metal_render(ctx, pb, w, h, mode, int(frame.colorspace), int(frame.color_trc), int(frame.color_range))
        self._fps_thread.tock_render()

    def _get_frame_size(self):
        try:
            if self._frame is not None and self._frame.cv_pixel_buffer:
                return (int(self._frame.width), int(self._frame.height))
        except Exception:
            pass
        return self._last_size

    def update(self):
        if self._ctx and self._frame is not None:
            try:
                if self._frame.cv_pixel_buffer:
                    self._render()
                    return
            except Exception:
                pass
        super().update()

    def release(self):
        super().release()
        lib = _load()
        if lib is not None and self._ctx:
            lib.orbit_metal_detach(self._ctx)
            self._ctx = None
