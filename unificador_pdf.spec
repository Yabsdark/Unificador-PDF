# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_submodules, collect_data_files, collect_all

block_cipher = None

hiddenimports = []
hiddenimports += collect_submodules('ttkbootstrap')
hiddenimports += collect_submodules('pypdf')
hiddenimports += collect_submodules('PIL')
hiddenimports += collect_submodules('flet')
hiddenimports += [
    'PIL._imagingtk',
    'PIL._tkinter_finder',
]

datas = []
datas += collect_data_files('ttkbootstrap')
datas += collect_data_files('flet')

binaries = []

# Include full desktop runtime (flet_desktop/app with flet.exe and DLLs)
fd_datas, fd_binaries, fd_hiddenimports = collect_all('flet_desktop')
datas += fd_datas
binaries += fd_binaries
hiddenimports += fd_hiddenimports

# pywin32 / COM automation (needed for Excel -> PDF export)
hiddenimports += [
    'pythoncom',
    'pywintypes',
    'win32com',
    'win32com.client',
    'Src.Model.anexos_merge',
    'Src.Model.manual_merge',
]


a = Analysis(
    ['main.py'],
    pathex=['.', './Src'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='UnificadorPDF',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
