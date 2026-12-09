"""Validated playback preferences shared by the UI service and isolated engine."""
import sys

from .controls import default_keymap, default_pad, validate_keymap, validate_pad
from .helper import FlowError
from .i18n import tr

DEFAULTS = {"resolution": 720, "fps": 60, "bitrate": 10000, "reconnect": True,
            "codec": "h264", "hardware_decoding": True, "show_hud": True, "theme": "system",
            "rumble": "normal", "triggers": True, "haptics": True, "sound": True, "picture": "fit",
            "keyboard": True, "remote_control": False, "power_off": False, "fullscreen": False,
            "mouse_aim": False, "mouse_sensitivity": 5, "keys": default_keymap(), "pad": default_pad()}
CODECS = ("h264", "hevc", "hevc_hdr")
THEMES = ("system", "light", "dark")
RUMBLE = ("off", "weak", "normal", "strong")
# How the picture meets a window of another shape: all of it with black bars,
# filling the window with its edges cropped, or stretched to the window.
PICTURE = ("fit", "fill", "stretch")
RUMBLE_SCALE = {"off": 0.0, "weak": 0.5, "normal": 1.0, "strong": 2.0}
# Each platform's hardware video decoder in FFmpeg; the engine decodes in
# software when it is unavailable.
HARDWARE_DECODERS = {"darwin": "videotoolbox", "win32": "d3d11va", "linux": "vulkan"}


def defaults():
    return DEFAULTS | {"keys": default_keymap(), "pad": default_pad()}


def validate(value):
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise FlowError("settings", tr("Invalid playback settings."))
    result = defaults() | value
    if (type(result["resolution"]) is not int or result["resolution"] not in (360, 540, 720, 1080)
            or type(result["fps"]) is not int or result["fps"] not in (30, 60)
            or type(result["bitrate"]) is not int or not 1000 <= result["bitrate"] <= 50000
            or type(result["reconnect"]) is not bool):
        raise FlowError("settings", tr("Choose 360–1080p, 30 or 60 fps, and 1–50 Mbps."))
    if result["codec"] not in CODECS or result["rumble"] not in RUMBLE:
        raise FlowError("settings", tr("Choose a supported video codec and rumble strength."))
    if result["picture"] not in PICTURE:
        raise FlowError("settings", tr("Choose fit, fill or stretch for the picture."))
    if result["theme"] not in THEMES:
        raise FlowError("settings", tr("Invalid playback settings."))
    if any(type(result[name]) is not bool for name in ("hardware_decoding", "show_hud", "triggers", "haptics", "sound", "keyboard",
                                                  "remote_control", "mouse_aim", "power_off", "fullscreen")):
        raise FlowError("settings", tr("Invalid playback settings."))
    if type(result["mouse_sensitivity"]) is not int or not 1 <= result["mouse_sensitivity"] <= 10:
        raise FlowError("settings", tr("Choose a mouse sensitivity from 1 to 10."))
    result["keys"] = validate_keymap(result["keys"])
    result["pad"] = validate_pad(result["pad"])
    return result


def hardware_decoder(platform=None):
    platform = platform or sys.platform
    return next((name for prefix, name in HARDWARE_DECODERS.items() if platform.startswith(prefix)), "")


def native(value):
    from chiaki_py.lib import RumbleHapticsIntensity, Settings, VideoResolutionPreset, VideoFPSPreset
    from chiaki_py.lib.core.common import Codec
    value = validate(value)
    settings = Settings()
    resolution = getattr(VideoResolutionPreset, f'Resolution{value["resolution"]}p')
    codec = (Codec.H265_HDR if value["codec"] == "hevc_hdr"
             else Codec.H265 if value["codec"] == "hevc" else Codec.H264)
    # Apply both profiles so Chiaki's network classification cannot ignore the UI.
    for scope in ("local", "remote"):
        getattr(settings, f"set_resolution_{scope}_ps5")(resolution)
        getattr(settings, f"set_fps{scope}_ps5")(VideoFPSPreset(value["fps"]))
        getattr(settings, f"set_bitrate_{scope}_ps5")(value["bitrate"])
        getattr(settings, f"set_codec_{scope}_ps5")(codec)
    settings.set_hardware_decoder(hardware_decoder() if value["hardware_decoding"] else "")
    # Whether the engine turns the console's haptics into rumble when the
    # controller can't play them; the player scales every rumble itself.
    settings.set_rumble_haptics_intensity(RumbleHapticsIntensity.Off if value["rumble"] == "off"
                                          else RumbleHapticsIntensity.Normal)
    return settings
