# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [('src/mujoco_mcp', 'mujoco_mcp'), ('web_sota/backend', 'web_sota/backend')]
binaries = []
hiddenimports = [
    'uvicorn.logging', 'uvicorn.loops', 'uvicorn.loops.asyncio', 'uvicorn.protocols',
    'uvicorn.protocols.http', 'uvicorn.protocols.http.httptools_impl',
    'uvicorn.protocols.http.h11_impl', 'uvicorn.lifespan', 'uvicorn.lifespan.on',
]
hiddenimports += collect_submodules('mujoco_mcp')
# The sim runner is started as a script, so PyInstaller does not see what it imports.
for package in ('mujoco', 'glfw'):
    package_datas, package_binaries, package_imports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports

a = Analysis(
    ['run_server.py'], pathex=['src'],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    # RL training needs torch, which is far too big to ship. Whole packages are left out here;
    # filtering files by name also dropped numpy's own scipy-openblas DLL.
    excludes=[
        'torch', 'stable_baselines3', 'sb3_contrib', 'tensorboard', 'tensorflow', 'gymnasium',
        'scipy', 'pandas', 'matplotlib', 'sklearn', 'IPython', 'pytest',
        'tkinter', 'setuptools', 'pip', 'wheel', '_distutils_hack',
    ],
    noarchive=True,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.zipfiles, a.datas, name='mujoco-mcp-backend', debug=False, strip=False, upx=False, upx_exclude=[], runtime_tmpdir=None, console=False)
