"""ビルドした実行ファイルが起動して画面を返すかを確かめる。使い方: python tests/exe_smoke.py dist/menglab-gpu.exe"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

tmp = tempfile.mkdtemp()
env = dict(os.environ, APPDATA=tmp, XDG_CONFIG_HOME=tmp, HOME=tmp)
p = subprocess.Popen([sys.argv[1], "--no-browser"], env=env)
try:
    for _ in range(100):
        found = [os.path.join(r, "running.json") for r, _, f in os.walk(tmp) if "running.json" in f]
        if found:
            info = json.load(open(found[0], encoding="utf-8"))
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/", timeout=2) as r:
                    assert "研究室 GPU" in r.read().decode("utf-8")
                print("ok")
                break
            except OSError:
                pass
        time.sleep(0.3)
    else:
        sys.exit("起動しなかった")
finally:
    p.terminate()
