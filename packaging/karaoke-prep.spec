# Build with: pyinstaller packaging/karaoke-prep.spec
import shutil
import sys
from pathlib import Path

import imageio_ffmpeg
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

NAME = "Karaoke Prep"
ROOT = Path(SPECPATH).parent

# The pipeline calls "ffmpeg", so give the downloaded program that name
ffmpeg = Path(workpath) / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
ffmpeg.parent.mkdir(parents=True, exist_ok=True)
shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), ffmpeg)

analysis = Analysis(
    [str(ROOT / "src" / "app.py")],
    pathex=[str(ROOT / "src")],
    binaries=[(str(ffmpeg), "bin")],
    datas=[
        (str(ROOT / "src" / "static"), "static"),
        (str(ROOT / "packaging" / "licenses"), "licenses"),
        *collect_data_files("demucs"),
    ],
    hiddenimports=collect_submodules("uvicorn"),
    excludes=["imageio_ffmpeg", "tensorboard", "pytest"],
)
exe = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    exclude_binaries=True,
    name=NAME,
    console=False,
)
collected = COLLECT(exe, analysis.binaries, analysis.datas, name=NAME)
if sys.platform == "darwin":
    BUNDLE(
        collected,
        name=f"{NAME}.app",
        bundle_identifier="com.github.jayjaybeeuk.karaoke-prep",
        info_plist={
            "NSHighResolutionCapable": True,
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        },
    )
