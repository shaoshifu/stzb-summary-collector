# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

root = Path(SPECPATH)
a = Analysis(
    [str(root / 'summary_collector_main.py')],
    pathex=[str(root / 'src')],
    binaries=[],
    datas=[(str(root / 'assets'), 'assets')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'frida', 'cv2', 'rapidocr_onnxruntime', 'onnxruntime', 'shapely', 'pyclipper',
        'torch', 'torchvision', 'torchaudio', 'transformers', 'scipy', 'sklearn',
        'matplotlib', 'numba', 'llvmlite', 'PIL', 'numpy',
        'IPython', 'jupyter', 'notebook', 'tensorflow', 'paddle', 'paddleocr', 'mxnet',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='率土概要战报采集器',
    console=False,
    debug=False,
    strip=False,
    upx=False,
    icon=[str(root / 'assets/app_icon.ico')],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='率土概要战报采集器',
)
