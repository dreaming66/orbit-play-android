"""Render the approved pixel Orbit mark into each platform's app icon and the window icon."""
import os
from pathlib import Path
import struct
import subprocess
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path(os.environ.get('ORBIT_PLAY_BUILD', ROOT.parent / 'build'))


def main():
    # Reads the committed icon; tools/export-brand.py re-renders it only when the brand
    # changes. Rendering here would rewrite source per platform (Qt's PNG output varies),
    # so builds would no longer match the released source.
    source = QImage(str(ROOT / 'web/brand/icon.png'))
    if source.isNull():
        raise RuntimeError('Invalid Orbit Play icon PNG')
    iconset = BUILD / 'OrbitPlay.iconset'
    iconset.mkdir(parents=True, exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            pixels = size * scale
            canvas = source.scaled(pixels, pixels, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            suffix = '@2x' if scale == 2 else ''
            if not canvas.save(str(iconset / f'icon_{size}x{size}{suffix}.png'), 'PNG'):
                raise RuntimeError('Cannot save app icon')
    if sys.platform == 'darwin':
        subprocess.run(['iconutil', '-c', 'icns', str(iconset), '-o', str(BUILD / 'OrbitPlay.icns')], check=True)
    # Windows reads PNG-compressed ICO entries; 256 is the largest it accepts.
    sizes = [(16, 'icon_16x16.png'), (32, 'icon_32x32.png'), (64, 'icon_32x32@2x.png'),
             (128, 'icon_128x128.png'), (256, 'icon_256x256.png')]
    images = [(size, (iconset / name).read_bytes()) for size, name in sizes]
    offset = 6 + 16 * len(images)
    header = struct.pack('<HHH', 0, 1, len(images))
    entries = b''
    for size, data in images:
        entries += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    (BUILD / 'OrbitPlay.ico').write_bytes(header + entries + b''.join(data for _, data in images))
    resources = BUILD / 'package-resources'
    resources.mkdir(parents=True, exist_ok=True)
    (resources / 'orbit-play.png').write_bytes((iconset / 'icon_256x256@2x.png').read_bytes())
    print('Rendered app icons and the runtime window icon.')


if __name__ == '__main__':
    main()
