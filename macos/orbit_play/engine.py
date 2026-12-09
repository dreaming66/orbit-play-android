"""Isolated native engine workers. No PSN login, web authorization, or discovery."""
import json
import logging
import re
import sys
import threading

from .runtime import configure_engine


class RegistrationFailed(Exception):
    """Native registration failed; its exception text can contain credentials."""


class RegistrationDiagnostics(logging.Handler):
    """Extract two numeric protocol fields and discard every other log message."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.http_status = self.reason = None

    def emit(self, record):
        message = record.getMessage()
        status = re.fullmatch(r'Regist received HTTP code ([1-5][0-9]{2})', message)
        reason = re.fullmatch(r'Reported Application Reason: (0x[0-9a-fA-F]{1,8}) \([^\r\n]*\)', message)
        if status:
            self.http_status = int(status[1])
        if reason:
            self.reason = int(reason[1], 16)


def register(request, register_host, target):
    diagnostic = RegistrationDiagnostics()
    logger = logging.getLogger('chiaki_py.lib')
    handlers, level, propagate = logger.handlers[:], logger.level, logger.propagate
    disabled = logging.root.manager.disable
    logger.handlers[:] = [diagnostic]
    logger.setLevel(logging.ERROR)
    logger.propagate = False
    logging.disable(logging.NOTSET)
    try:
        return register_host(host=request['host'], psn_id=request['account_id'],
                             pin=request['pin'], target=target, broadcast=False)
    except RuntimeError:
        if diagnostic.http_status is not None:
            print('ORBIT_PLAY_REGISTRATION_HTTP:' + str(diagnostic.http_status), file=sys.stderr)
        if diagnostic.reason is not None:
            print('ORBIT_PLAY_REGISTRATION_REASON:' + format(diagnostic.reason, '08x'), file=sys.stderr)
        raise RegistrationFailed() from None
    finally:
        logging.disable(disabled)
        logger.handlers[:], logger.level, logger.propagate = handlers, level, propagate


def main():
    configure_engine()
    # Native debug output may include registration material; never send it to UI logs.
    logging.disable(logging.CRITICAL)
    # One request line; during a stream the parent may then send a login passcode.
    request = json.loads(sys.stdin.readline())
    if request["action"] == "self-test":
        # Never open a session or enumerate controllers/audio devices in this probe.
        try:
            from importlib.metadata import version
            engine_version = version('chiaki-py')
            if engine_version != '0.3.3+orbitplay.3':
                raise RuntimeError('The patched native engine is missing; run make setup.')
            from chiaki_py.gui import StreamDisplay
            from dualsense_py.backends import SDL3Backend
            from PyQt6.QtWidgets import QApplication
            import miniaudio
            import sdl3
            from . import metal_video
            from .settings import native, defaults
            settings = native(defaults())
            assert settings.get_bitrate_local_ps5() == defaults()["bitrate"]
            print(json.dumps({"engine": "ok", "engine_version": engine_version,
                              "metal": metal_video.available(),
                              "sdl_version": sdl3.SDL_GetVersion()}))
        except Exception:
            # Import diagnostics are safe here: this action contains no credentials.
            import traceback
            traceback.print_exc()
            sys.exit(1)
        return
    from chiaki_py import HostRegistration, register_host, Session
    from chiaki_py.lib import Target, CpuFrameHandler, VulkanFrameHandler
    if request["action"] == "register":
        registration = register(request, register_host, Target.PS5_1)
        sys.stdout.write(registration.model_dump_json())
        return
    if request["action"] != "stream":
        raise ValueError("Unknown engine action")
    # The player speaks the language the app is shown in.
    from .i18n import set_language
    set_language(request.get("language"))
    from .display import show_stream
    registration = HostRegistration.model_validate(request["registration"])
    # The parent enforces a connection deadline. The marker contains no secrets.
    from .settings import native, validate
    from . import metal_video
    from chiaki_py.session import SessionConnectError
    preferences = validate(request.get("settings", {}))
    frame_handler_cls = (
        VulkanFrameHandler
        if sys.platform == "darwin" and preferences["hardware_decoding"] and metal_video.available()
        else CpuFrameHandler
    )
    session = Session(registration, frame_handler_cls=frame_handler_cls,
                      settings=native(preferences), keyboard=preferences['keyboard'])
    reasons = []
    def ended(reason):
        if int(reason) > 1:
            reasons.append(int(reason))
    subscription = session.cp_session.on_session_quit().subscribe(ended)
    passcode = session.cp_session.on_login_pin_requested().subscribe(
        lambda incorrect: request_passcode(session.cp_session, bool(incorrect)))
    diagnostic = RegistrationDiagnostics()
    logger = logging.getLogger('chiaki_py.lib')
    handlers, level, propagate = logger.handlers[:], logger.level, logger.propagate
    disabled = logging.root.manager.disable
    logger.handlers[:] = [diagnostic]
    logger.setLevel(logging.ERROR)
    logger.propagate = False
    logging.disable(logging.NOTSET)
    try:
        with session:
            print("ORBIT_PLAY_CONNECTED", flush=True)
            result = show_stream(session, preferences, request.get('state_dir'))
        if reasons:
            print("ORBIT_PLAY_QUIT:" + str(reasons[0]), flush=True)
            sys.exit(2)
        sys.exit(result)
    except SessionConnectError as error:
        print("ORBIT_PLAY_QUIT:" + str(int(error.reason)), flush=True)
        sys.exit(2)
    finally:
        if diagnostic.reason is not None:
            print('ORBIT_PLAY_STREAM_REASON:' + format(diagnostic.reason, '08x'), flush=True)
        logging.disable(disabled)
        logger.handlers[:], logger.level, logger.propagate = handlers, level, propagate
        # Keep the callback subscriptions alive until the session is closed.
        del subscription, passcode


_passcodes = None


def request_passcode(cp_session, incorrect):
    """Ask the parent for the profile's login passcode and answer the console with it."""
    global _passcodes
    print('ORBIT_PLAY_LOGIN_PIN:' + ('1' if incorrect else '0'), flush=True)
    if _passcodes is None:
        def read():
            for line in sys.stdin:
                match = re.fullmatch(r'LOGIN_PIN:([0-9]{4})', line.strip())
                if match:
                    cp_session.set_login_pin(match[1])
        _passcodes = threading.Thread(target=read, daemon=True)
        _passcodes.start()


def run():
    try:
        main()
    except RegistrationFailed:
        print("ORBIT_PLAY_REGISTRATION_FAILED", file=sys.stderr)
        sys.exit(1)
    except Exception:
        # Pairing keys and raw engine errors are intentionally not printed.
        print("ORBIT_PLAY_ENGINE_ERROR", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    run()
