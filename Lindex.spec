# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [
    ('D:/AI-project/Lindex/domain_dict.txt', '.'),
    ('D:/AI-project/Lindex/Lindex.ico', '.'),
]
datas += collect_data_files('rapidocr', excludes=['**/PP-OCRv6*', '**/pytorch/**'])
datas += collect_data_files('opencc')

_skip_backends = ('pytorch', 'paddle', 'openvino', 'mnn', 'tensorrt', 'torch')
hiddenimports = collect_submodules(
    'rapidocr',
    filter=lambda name: not any(b in name for b in _skip_backends),
)


a = Analysis(
    ['D:/AI-project/Lindex/lindex/app.py'],
    pathex=['D:/AI-project/Lindex'],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'torch', 'torchvision', 'paddle', 'paddlepaddle', 'openvino',
        'botocore', 'boto3', 's3transfer', 'pandas', 'cryptography',
        'rapidocr_onnxruntime', 'scipy', 'matplotlib', 'tkinter',
        'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets',
        'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtOpenGL',
        'PySide6.QtOpenGLWidgets', 'PySide6.QtNetwork', 'PySide6.QtSql',
        'PySide6.QtMultimedia', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
    ],
    noarchive=False,
    optimize=0,
)

# Drop unused heavy DLLs pulled in by opencv/PySide6 hooks (no video, no QML/OpenGL)
_drop_dll_prefixes = (
    'opencv_videoio_ffmpeg',
    'opengl32sw.dll',
    'qt6quick', 'qt6qml', 'qt6pdf', 'qt6opengl', 'qt6network',
    'qt6shadertools', 'qt6virtualkeyboard',
)
a.binaries = [
    b for b in a.binaries
    if not any(b[0].replace('\\', '/').rsplit('/', 1)[-1].lower().startswith(p)
               for p in _drop_dll_prefixes)
]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Lindex',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['D:/AI-project/Lindex/Lindex.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Lindex',
)
