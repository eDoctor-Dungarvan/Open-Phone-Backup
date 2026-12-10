# PyInstaller spec: slim onedir build with OpenPhoneBackup.exe (windowed) and
# openphonebackup-cli.exe (console). Run through build\build.ps1.

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"

# Only include the pymobiledevice3 modules we actually use (AFC, lockdown, usbmux, mobilebackup2),
# avoiding 67 MB of unused FFmpeg (av.libs) and server/CLI extras (fastapi, uvicorn, IPython...).
PMD3_HIDDEN = [
    "pymobiledevice3",
    "pymobiledevice3.usbmux",
    "pymobiledevice3.lockdown",
    "pymobiledevice3.lockdown_service_provider",
    "pymobiledevice3.service_connection",
    "pymobiledevice3.pair_records",
    "pymobiledevice3.exceptions",
    "pymobiledevice3.common",
    "pymobiledevice3.ca",
    "pymobiledevice3.utils",
    "pymobiledevice3.services",
    "pymobiledevice3.services.lockdown_service",
    "pymobiledevice3.services.afc",
    "pymobiledevice3.services.mobilebackup2",
]

hidden = (
    collect_submodules("comtypes.gen")
    + PMD3_HIDDEN
    + collect_submodules("pyiosbackup")
    + [m for m in collect_submodules("openphonebackup") if not m.startswith("openphonebackup.spike")]
    + ["win32timezone", "pythoncom", "win32com.client", "certifi"]
)

datas = [
    (str(ROOT / "rules"), "rules"),
    (str(ROOT / "resources"), "resources"),
]
# Bundle ExifTool (Perl Artistic / GPL-1.0+, redistributable under GPL-3.0).
# Do NOT bundle vendor/platform-tools (ADB is downloaded directly from Google on first run).
exiftool_dir = ROOT / "vendor" / "exiftool"
if exiftool_dir.exists():
    datas.append((str(exiftool_dir), "vendor/exiftool"))

for doc_file in ("LICENSE", "THIRD_PARTY_NOTICES.txt"):
    p = ROOT / doc_file
    if p.exists():
        datas.append((str(p), "."))

datas += collect_data_files("pymobiledevice3")
datas += collect_data_files("certifi")
binaries = collect_dynamic_libs("pillow_heif")

excludes = [
    "openphonebackup.spike",
    "av", "IPython", "jedi", "parso", "fastapi", "starlette", "uvicorn",
    "ASGIWebDAV", "ASGIMiddlewareStaticFile", "typer", "rich", "questionary",
    "prompt_toolkit", "pygments", "Pygments", "qh3", "tkinter", "pytest",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel",
    "PySide6.Qt3DCore", "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQml",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtSql",
    "PySide6.QtNetwork", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg", "PySide6.QtSvgWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtTest", "PySide6.QtDesigner",
    "PySide6.QtHelp", "PySide6.QtWebSockets", "PySide6.QtHttpServer",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech", "PySide6.QtVirtualKeyboard", "PySide6.QtSpatialAudio",
    "PySide6.QtDBus", "PySide6.QtConcurrent",
]


def analysis(script):
    a = Analysis(
        [str(ROOT / "build" / script)],
        pathex=[str(SRC)],
        binaries=binaries,
        datas=datas,
        hiddenimports=hidden,
        excludes=excludes,
        noarchive=False,
    )
    # Never bundle adbutils's embedded adb.exe; OpenPhoneBackup downloads official ADB on demand.
    a.datas = [d for d in a.datas if not d[0].replace("\\", "/").startswith("adbutils/binaries")]
    a.binaries = [b for b in a.binaries if not b[0].replace("\\", "/").startswith("adbutils/binaries")]
    # Drop unused Qt DLLs if hooks still pulled any large optional frameworks.
    drop_qt = (
        "qt6quick", "qt6qml", "qt6webengine", "qt6pdf", "qt6multimedia",
        "qt6opengl", "qt6network", "qt6sql", "qt6svg", "qt63d", "qt6charts",
        "opengl32sw.dll", "d3dcompiler_", "avcodec-", "avformat-", "avutil-",
        "avfilter-", "avdevice-", "libsvtav1", "libdav1d", "libvpx", "libvmaf",
    )
    a.binaries = [
        b for b in a.binaries
        if not any(tok in b[0].lower().replace("\\", "/") for tok in drop_qt)
    ]
    return a


icon_path = str(ROOT / "resources" / "icon.ico") if (ROOT / "resources" / "icon.ico").exists() else None
ver_path = str(ROOT / "build" / "version_info.txt") if (ROOT / "build" / "version_info.txt").exists() else None

app_a = analysis("launch_app.py")
cli_a = analysis("launch_cli.py")

app_exe = EXE(
    PYZ(app_a.pure), app_a.scripts, [],
    exclude_binaries=True, name="OpenPhoneBackup",
    console=False, upx=False, icon=icon_path, version=ver_path,
)
cli_exe = EXE(
    PYZ(cli_a.pure), cli_a.scripts, [],
    exclude_binaries=True, name="openphonebackup-cli",
    console=True, upx=False, icon=icon_path, version=ver_path,
)

coll = COLLECT(
    app_exe, app_a.binaries, app_a.datas,
    cli_exe, cli_a.binaries, cli_a.datas,
    upx=False, name="OpenPhoneBackup",
)
