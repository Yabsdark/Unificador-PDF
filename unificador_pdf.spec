# -*- mode: python ; coding: utf-8 -*-

import os
from PyInstaller.utils.hooks import collect_submodules, collect_data_files, collect_all

block_cipher = None

hiddenimports = []
hiddenimports += collect_submodules('ttkbootstrap')
hiddenimports += collect_submodules('pypdf')
hiddenimports += collect_submodules('PIL')
hiddenimports += collect_submodules('flet', filter=lambda name: not name.startswith('flet.testing'))
hiddenimports += collect_submodules('cryptography')
hiddenimports += [
    'PIL._imagingtk',
    'PIL._tkinter_finder',
]

datas = []
datas += collect_data_files('ttkbootstrap')
datas += collect_data_files('flet')
datas += collect_data_files('cryptography')
datas += [(os.path.abspath('./vendor/SumatraPDF/SumatraPDF.exe'), 'vendor/SumatraPDF')]

_gs_vendor = os.path.abspath('./vendor/Ghostscript')
if os.path.isdir(_gs_vendor):
    for _root, _dirs, _files in os.walk(_gs_vendor):
        for _fname in _files:
            _src = os.path.join(_root, _fname)
            _rel = os.path.relpath(_src, _gs_vendor)
            _dst = os.path.join('vendor', 'Ghostscript', _rel).replace('\\', '/')
            datas.append((_src, os.path.dirname(_dst)))

binaries = []

# Include full desktop runtime (flet_desktop/app with flet.exe and DLLs)
fd_datas, fd_binaries, fd_hiddenimports = collect_all('flet_desktop')
datas += fd_datas
binaries += fd_binaries
hiddenimports += fd_hiddenimports

# pywin32 / COM automation (needed for Excel -> PDF export)
hiddenimports += [
    'win32api',
    'pythoncom',
    'pywintypes',
    'win32com',
    'win32com.client',
    'win32print',
    'Src.Model.anexos_merge',
    'Src.Model.license_guard',
    'Src.Model.manual_merge',
    'Src.Model.pdf_print',
    'Src.Model.pdf_to_excel',
    'Src.Model.pdf_to_word',
    'Src.Model.pdf_split',
    'Src.Model.pdf_tools',
    'Src.Model.app_config',
    'Src.Model.update_checker',
    'Src.config.app_version',
    'Src.config.license_public',
    'flet_desktop',
    'flet_desktop.version',
]
hiddenimports += collect_submodules('pdfplumber')
hiddenimports += collect_submodules('pdfminer')
hiddenimports += collect_submodules('openpyxl')
hiddenimports += collect_submodules('pdf2docx')
hiddenimports += collect_submodules('ocrmypdf')


a = Analysis(
    ['main.py'],
    pathex=['.', './Src'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['flet.testing'],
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
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    version=os.path.abspath('./version_info.txt'),
    codesign_identity=None,
    entitlements_file=None,
)
