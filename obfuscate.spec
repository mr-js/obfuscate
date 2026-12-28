import os
from PyInstaller.utils.hooks import collect_submodules
import shutil

entry_script = 'obfuscate.py' if os.path.exists('obfuscate.py') else os.path.join('obfuscate', 'obfuscate.py')
icon_path = os.path.join('images', 'obfuscate.ico')

hiddenimports = (
    [
        'processors',
        'processors.images',
        'processors.documents',
        'processors.media',
        'processors.archives',
        'processors.timestamps',
        'olefile',
        'tqdm',
        'PIL._webp',
        'PIL.ImageOps',
        'PIL.IcoImagePlugin',
        'PIL.WebPImagePlugin',
        'PIL.JpegImagePlugin',
        'PIL.PngImagePlugin',
        'PIL.BmpImagePlugin',
        'PIL.GifImagePlugin',
        'PIL.TiffImagePlugin',
    ]
    + collect_submodules('mutagen')
    + collect_submodules('pypdf')
)

a = Analysis(
    [entry_script],
    pathex=['.', 'obfuscate'],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['pytest', '_pytest', 'pluggy', 'iniconfig'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Obfuscate',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=['vcruntime140.dll', 'python311.dll'],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[icon_path] if os.path.exists(icon_path) else None,
)

if os.path.exists("README.md"):
    os.makedirs("dist", exist_ok=True)
    shutil.copy2("README.md", os.path.join("dist", "README.md"))
