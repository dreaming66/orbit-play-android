import argparse
from pathlib import Path
import sys
import threading
import webbrowser

from .server import Server
from .service import Service
from .storage import Store


def main():
    if sys.argv[1:2] == ["control"]:
        from .control import main as control
        sys.exit(control(sys.argv[2:], prog="python -m orbit_play control"))
    if sys.argv[1:] == ["--engine"]:
        from .engine import run
        run()
        return
    if sys.argv[1:] == ["--self-test"]:
        from .selftest import run
        run()
        return
    if sys.argv[1:] == ["--controller-check"]:
        from .controller_check import run
        run()
        return
    parser = argparse.ArgumentParser(description="Orbit Play local PS5 companion")
    parser.add_argument("--port", type=int)
    parser.add_argument("--no-open", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--desktop", action="store_true", default=getattr(sys, "frozen", False))
    mode.add_argument("--headless", action="store_true", help="Run the loopback interface without a desktop window")
    parser.add_argument("--state-dir")
    parser.add_argument("--play", nargs="?", const="", metavar="PS5",
                        help="Go straight into a stream from a saved PS5, by its name or address (the last one used "
                             "when none is given), and quit when the stream ends")
    parser.add_argument("--game", metavar="TITLE_ID", help="With --play: start in this game instead of the saved choice")
    parser.add_argument("--power-off", action="store_true", help="With --play: turn the PS5 off when the stream ends")
    args = parser.parse_args()
    if args.play is None and (args.game or args.power_off):
        parser.error("--game and --power-off go with --play")
    if args.headless:
        args.desktop = False
    service = Service(Store(args.state_dir))
    server = Server(service, args.port if args.port is not None else (0 if args.desktop else 41877))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # At most daily, and only while "Check for updates" is on.
    threading.Thread(target=service.watch_updates, daemon=True).start()
    threading.Thread(target=service.start_link, daemon=True).start()
    shortcut = None if args.play is None else {"console": args.play, "game": args.game or "", "power_off": args.power_off}
    finished = threading.Event()
    try:
        if args.desktop:
            if sys.platform == "darwin":
                from .runtime import ROOT
                import subprocess
                web_bin = None
                for candidate in (
                    Path(sys.executable).parent / "OrbitPlayWeb",
                    ROOT / "resources/OrbitPlayWeb",
                    Path(__file__).resolve().parent.parent / "resources/OrbitPlayWeb",
                ):
                    if candidate.is_file():
                        web_bin = candidate
                        break
                if web_bin is not None:
                    # Read macOS preferred languages without importing PyQt6 (~1s saved on cold start).
                    langs = []
                    try:
                        raw = subprocess.check_output(
                            ["defaults", "read", "-g", "AppleLanguages"],
                            text=True, timeout=2, stderr=subprocess.DEVNULL
                        )
                        import re as _re
                        langs = _re.findall(r'"?([A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,4})*)"?', raw)
                    except Exception:
                        pass
                    service.follow_system(langs)
                    from .storage import copy_name
                    name = copy_name(args.state_dir)
                    title = "Orbit Play" + (f" · {name}" if name else "")
                    icon = ROOT / "resources/orbit-play.png" if getattr(sys, "frozen", False) else ROOT / "web/brand/icon.png"
                    web_proc = subprocess.Popen(
                        [str(web_bin), "--url", server.url, "--title", title, "--icon", str(icon)],
                        stdin=subprocess.PIPE,
                    )
                    def _quit_web():
                        try:
                            if web_proc.stdin:
                                web_proc.stdin.write(b"QUIT\n")
                                web_proc.stdin.flush()
                        except Exception:
                            pass
                        web_proc.terminate()
                    service.quit_app = _quit_web
                    if shortcut is not None:
                        service.after_shortcut = service.quit_app
                        service.start("shortcut", shortcut)
                    web_proc.wait()
                    return
            from PyQt6.QtCore import QMetaObject, Qt, QUrl
            from PyQt6.QtGui import QIcon
            from PyQt6.QtWidgets import QApplication, QFileDialog
            from PyQt6.QtWebEngineWidgets import QWebEngineView
            from PyQt6.QtWebEngineCore import QWebEngineUrlRequestInterceptor
            class LocalOnly(QWebEngineUrlRequestInterceptor):
                def interceptRequest(self, info):
                    url = info.requestUrl()
                    if url.scheme() == "blob" and url.toString().startswith("blob:" + server.origin + "/"):
                        return
                    if url.scheme() != "http" or url.host() != "127.0.0.1" or url.port() != server.server_port:
                        info.block(True)
            app = QApplication(["Orbit Play"])
            from PyQt6.QtCore import QLocale
            service.follow_system(list(QLocale.system().uiLanguages()))
            # An installed update restarts the app: quit from the service's thread.
            service.quit_app = lambda: QMetaObject.invokeMethod(app, "quit", Qt.ConnectionType.QueuedConnection)
            from .runtime import ROOT
            icon = ROOT / "resources/orbit-play.png" if getattr(sys, "frozen", False) else ROOT / "web/brand/icon.png"
            app.setWindowIcon(QIcon(str(icon)))
            view = QWebEngineView()
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
            # The page draws focus on individual controls, never around the web view.
            view.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
            guard = LocalOnly(view)
            view.page().profile().setUrlRequestInterceptor(guard)
            def download(request):
                name = request.suggestedFileName()
                if name == "orbit-play-diagnostics.json":
                    title, file_filter = "Save Orbit Play diagnostics", "JSON diagnostics (*.json)"
                elif name == "orbit-play.elf":
                    title, file_filter = "Save PS5 helper", "PS5 payload (*.elf)"
                else:
                    request.cancel()
                    return
                filename, _ = QFileDialog.getSaveFileName(view, title, name, file_filter)
                if filename:
                    path = Path(filename)
                    request.setDownloadDirectory(str(path.parent))
                    request.setDownloadFileName(path.name)
                    request.accept()
                else:
                    request.cancel()
            view.page().profile().downloadRequested.connect(download)
            from .storage import copy_name
            name = copy_name(args.state_dir)
            view.setWindowTitle("Orbit Play" + (f" · {name}" if name else ""))
            view.resize(1120, 820)
            view.setMinimumSize(420, 580)
            view.setUrl(QUrl(server.url))
            view.show()
            if view.focusProxy() is not None:
                view.focusProxy().setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
            if shortcut is not None:
                # The window shows the connection being made, and stays if something needs the user.
                service.after_shortcut = service.quit_app
                service.start("shortcut", shortcut)
            app.exec()
        else:
            service.follow_system()
            print("Orbit Play:", server.url, flush=True)
            if not args.no_open:
                webbrowser.open(server.url)
            if shortcut is not None:
                service.after_shortcut = finished.set
                service.start("shortcut", shortcut)
            # signal.pause is POSIX-only; a wait with a timeout keeps Ctrl+C working everywhere.
            while not finished.wait(3600):
                pass
    except KeyboardInterrupt:
        pass
    finally:
        service.close()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
