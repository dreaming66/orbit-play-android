"""Prove a Mac app's native files run on an older macOS, using that macOS's own SDK.

Each Mach-O file records the macOS it was built for. Files built here target the
app's declared minimum, but some arrive built for the build Mac's own macOS:
Python and the Homebrew libraries the engine links. On an older macOS such a
file fails to load only if it uses a system function or class that macOS lacks,
as 0.8.0's Python did with an XML function new in macOS 26. So for every file,
each symbol it takes from the system must be in the older macOS SDK's .tbd
stubs, the list of what that macOS exports. Symbols imported as weak, and
libraries linked as weak, may be missing: the file checks for them itself.

With --retag, a file that passes and was built for a newer macOS is marked
with the declared minimum and signed again, so the app's own minimum check
(verify-mac.py) holds for it too.

Usage: macos-compat.py APP [--minimum 15.0] [--retag]
"""
import argparse
import bisect
import functools
import glob
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile

MAGIC = (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe")
SDK_ROOTS = ("/Library/Developer/CommandLineTools/SDKs",
             "/Applications/Xcode.app/Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs")
TARGET = "arm64-macos"
SYMBOL_KEYS = {"symbols": ("{}",), "weak-symbols": ("{}",), "thread-local-symbols": ("{}",),
               "objc-classes": ("_OBJC_CLASS_$_{}", "_OBJC_METACLASS_$_{}"),
               "objc-eh-types": ("_OBJC_EHTYPE_$_{}",), "objc-ivars": ("_OBJC_IVAR_$_{}",)}
LIST = re.compile(r"(?m)^(\s*)(- )?\s*([a-z-]+):\s*\[(.*?)\]", re.S)
IMPORT = re.compile(r"^\s+(?:0x[0-9A-Fa-f]+\s+)?(\S+)\s*(\[weak-import\])?\s*\(from (.+)\)\s*$")


def native_files(app):
    for path in sorted(Path(app).rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as source:
            if source.read(4) in MAGIC:
                yield path


def find_sdk(minimum):
    major = minimum.split(".")[0]
    for root in SDK_ROOTS:
        found = sorted(glob.glob(os.path.join(root, f"MacOSX{major}.*sdk")) + glob.glob(os.path.join(root, f"MacOSX{major}.sdk")))
        if found:
            return Path(found[-1]).resolve()
    raise SystemExit(f"The macOS {major} SDK is missing: install Command Line Tools that include MacOSX{major}.sdk.")


class SDK:
    """What each system library of one macOS SDK exports, re-exported libraries included."""

    def __init__(self, root):
        self.root = Path(root)
        self.documents = {}  # install name -> (symbols, re-exported install names)

    def stub(self, install_name):
        base = self.root / install_name.lstrip("/")
        for candidate in (base.with_suffix(".tbd") if base.suffix == ".dylib" else Path(str(base) + ".tbd"),):
            if candidate.is_file():
                return candidate
        return None

    def load(self, path):
        text = path.read_text(errors="replace")
        if text.lstrip().startswith("{"):
            raise SystemExit(f"{path} is a JSON .tbd, which this check does not read")
        for document in text.split("--- !tapi-tbd")[1:]:
            name = re.search(r"(?m)^install-name:\s*'?([^'\n]+)'?", document)
            if not name:
                continue
            symbols, reexports, targets = set(), [], []
            # Top-level keys (exports:, reexported-libraries: ...) own the lists indented below them.
            tops = [(m.start(), m.group(1)) for m in re.finditer(r"(?m)^([a-z-]+):", document)]
            for match in LIST.finditer(document):
                indent, item, key, body = match.groups()
                values = [value.strip().strip("'\"") for value in body.replace("\n", " ").split(",") if value.strip()]
                if not indent and not item:
                    continue  # the document's own targets list
                section = tops[bisect.bisect_right(tops, (match.start(), "~")) - 1][1] if tops else None
                if key == "targets":
                    targets = values
                    continue
                if TARGET not in targets:
                    continue
                if section in ("exports", "reexports") and key in SYMBOL_KEYS:
                    symbols.update(form.format(value) for form in SYMBOL_KEYS[key] for value in values)
                elif section == "reexported-libraries" and key == "libraries":
                    reexports.extend(values)
            self.documents[name.group(1)] = (symbols, reexports)

    @functools.cache
    def exports(self, install_name):
        """Every symbol a library offers, or None when this macOS doesn't have the library."""
        if install_name not in self.documents:
            path = self.stub(install_name)
            if path is None:
                return None
            self.load(path)
        if install_name not in self.documents:
            return None
        symbols, reexports = self.documents[install_name]
        found = set(symbols)
        for library in reexports:
            found |= self.exports(library) or set()
        return frozenset(found)


def dependents(path):
    """The libraries a file links: (load path, weak)."""
    output = subprocess.run(["dyld_info", "-dependents", str(path)], capture_output=True, text=True, check=True).stdout
    found = []
    for line in output.splitlines()[3:]:
        parts = line.split()
        if parts and parts[-1].startswith(("/", "@")):
            found.append((parts[-1], "weak-link" in parts[:-1]))
    return found


def imports(path):
    """The symbols a file takes from other files: (symbol, weak, short library name)."""
    output = subprocess.run(["dyld_info", "-imports", str(path)], capture_output=True, text=True, check=True).stdout
    return [(m.group(1), bool(m.group(2)), m.group(3)) for m in map(IMPORT.match, output.splitlines()) if m]


def exported(path):
    output = subprocess.run(["dyld_info", "-exports", str(path)], capture_output=True, text=True, check=True).stdout
    return {line.split()[1] for line in output.splitlines() if re.match(r"^\s+0x[0-9A-Fa-f]+\s+\S", line)}


def short_names(load_path):
    """The names an import may give its library: libexpat.1.dylib is "libexpat" or "libexpat.1"."""
    name = load_path.rsplit("/", 1)[-1]
    if name.endswith(".dylib"):
        name = name[:-len(".dylib")]
    names = {name}
    while re.search(r"\.(\d+|[A-Z])$", name):
        name = name.rsplit(".", 1)[0]
        names.add(name)
    return names


def system(load_path):
    return load_path.startswith(("/usr/lib/", "/System/Library/"))


def minimum_of(path):
    output = subprocess.run(["vtool", "-show-build", str(path)], capture_output=True, text=True).stdout
    versions = [tuple(int(p) for p in line.split()[1].split(".")) for line in output.splitlines()
                if line.strip().startswith("minos")]
    return max(versions) if versions else None


def problems(app, sdk):
    """Every system symbol or library a file needs that this macOS lacks."""
    files = list(native_files(app))
    links = {path: dependents(path) for path in files}
    # A flat-namespace import is looked up in every loaded file: the app's own and the
    # system libraries any of them links.
    flat = set()
    for path in files:
        flat |= exported(path)
        for load, _ in links[path]:
            if system(load):
                flat |= sdk.exports(load) or set()
    found = {}
    for path in files:
        missing = [f"library {load}" for load, weak in links[path]
                   if system(load) and not weak and sdk.exports(load) is None]
        by_name = {name: load for load, _ in links[path] for name in short_names(load)}
        for symbol, weak, source in imports(path):
            if weak or source in ("<weak-def-coalesce>", "<executable>", "<self>"):
                continue
            if source == "<flat-namespace>":
                if symbol not in flat:
                    missing.append(symbol)
                continue
            load = by_name.get(source)
            if load is None or not system(load):
                continue  # another file in the app
            offered = sdk.exports(load)
            if offered is not None and symbol not in offered:
                missing.append(f"{symbol} from {source}")
        if missing:
            found[path] = missing
    return files, found


def retag(files, minimum):
    """Record the declared minimum in files built for a newer macOS, then sign them again."""
    target = tuple(int(p) for p in (minimum.split(".") + ["0", "0"])[:3])
    changed = []
    for path in files:
        built = minimum_of(path)
        if built is None or built <= target:
            continue
        output = subprocess.run(["vtool", "-show-build", str(path)], capture_output=True, text=True, check=True).stdout
        sdk = next(line.split()[1] for line in output.splitlines() if line.strip().startswith("sdk"))
        with tempfile.TemporaryDirectory() as folder:
            temporary = Path(folder) / path.name
            subprocess.run(["vtool", "-set-build-version", "macos", minimum, sdk, "-replace", "-output", str(temporary), str(path)],
                           check=True, capture_output=True)
            mode = path.stat().st_mode
            temporary.replace(path)
            path.chmod(mode)
        subprocess.run(["codesign", "--force", "--sign", "-", str(path)], check=True, capture_output=True)
        changed.append(path)
    return changed


def declared_minimum(app):
    return plistlib.loads((Path(app) / "Contents/Info.plist").read_bytes())["LSMinimumSystemVersion"]


def check(app, minimum=None, retag_files=False):
    minimum = minimum or declared_minimum(app)
    sdk = SDK(find_sdk(minimum))
    files, found = problems(app, sdk)
    if found:
        lines = [f"  {Path(path).relative_to(app)}: " + ", ".join(sorted(missing)[:8]) for path, missing in sorted(found.items())]
        raise RuntimeError(f"{len(found)} native files need what macOS {minimum} lacks ({sdk.root.name}):\n" + "\n".join(lines))
    changed = retag(files, minimum) if retag_files else []
    print(f"macOS {minimum}: {len(files)} native files use only what {sdk.root.name} offers"
          + (f"; {len(changed)} built for a newer macOS marked {minimum}" if retag_files else ""), flush=True)
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("app", type=Path)
    parser.add_argument("--minimum", help="defaults to the app's LSMinimumSystemVersion")
    parser.add_argument("--retag", action="store_true")
    args = parser.parse_args()
    try:
        check(args.app, args.minimum, args.retag)
    except RuntimeError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
