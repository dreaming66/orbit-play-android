"""PyInstaller entry point; engine workers reuse this executable."""
from multiprocessing import freeze_support
import sys

if __name__ == "__main__":
    freeze_support()
    if sys.argv[1:2] == ["control"]:
        # Player control for scripts: answer before loading the rest of the app.
        from pathlib import Path
        from orbit_play.control import main as control
        if sys.platform == "win32" and sys.stdout is None:
            # A windowed Windows app has no console of its own. Started from a terminal with
            # nothing capturing its output, it borrows that terminal's to print the reply.
            try:
                import ctypes
                if ctypes.windll.kernel32.AttachConsole(-1):
                    sys.stdout = open("CONOUT$", "w")
            except OSError:
                pass
        sys.exit(control(sys.argv[2:], prog=Path(sys.executable).name + " control"))
    from orbit_play.__main__ import main
    main()
