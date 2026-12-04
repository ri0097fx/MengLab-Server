"""ターミナルを開かずに起動するための入口を作る (python3 -m menglab --install)。
macOS: ~/Applications/研究室 GPU.app 、Linux: アプリ一覧の項目。"""
import os
import pathlib
import plistlib
import shlex
import sys

NAME = "研究室 GPU"
ROOT = pathlib.Path(__file__).resolve().parent.parent


def _mac():
    app = pathlib.Path.home() / "Applications" / f"{NAME}.app"
    macos = app / "Contents" / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    exe = macos / "menglab"
    exe.write_text("#!/bin/bash\n"
                   f"cd {shlex.quote(str(ROOT))} || exit 1\n"
                   f"exec {shlex.quote(sys.executable)} -m menglab >/dev/null 2>&1\n", encoding="utf-8")
    exe.chmod(0o755)
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump({"CFBundleName": NAME, "CFBundleDisplayName": NAME, "CFBundleIdentifier": "jp.menglab.gpu",
                       "CFBundleExecutable": "menglab", "CFBundlePackageType": "APPL", "CFBundleVersion": "1",
                       "LSUIElement": True}, f)
    return app


def _linux():
    d = pathlib.Path(os.environ.get("XDG_DATA_HOME") or pathlib.Path.home() / ".local/share") / "applications"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "menglab-gpu.desktop"
    q = lambda x: '"' + "".join("\\" + c if c in '"`$\\' else c for c in x) + '"'
    p.write_text("[Desktop Entry]\nType=Application\n"
                 f"Name={NAME}\nComment=研究室の GPU サーバーの空き状況・予約\n"
                 f"Path={ROOT}\nExec={q(sys.executable)} -m menglab\n"
                 "Icon=utilities-system-monitor\nTerminal=false\nCategories=Utility;\n", encoding="utf-8")
    return p


def install():
    if os.name == "nt":
        print("Windows では menglab-gpu.exe を使ってください。")
        return
    p = _mac() if sys.platform == "darwin" else _linux()
    print(f"作成しました: {p}")
    if sys.platform == "darwin":
        print(f"Launchpad か Finder の「アプリケーション」から「{NAME}」で起動できます（Dock に追加しておくと便利です）。")
    else:
        print(f"アプリ一覧から「{NAME}」で起動できます。")
    print("終了するときは、画面の右上の「終了」を押します。")
