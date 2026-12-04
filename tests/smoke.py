"""サイトにつながなくても確かめられる部分の動作確認 (各 OS の CI で実行)。"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["XDG_CONFIG_HOME"] = tmp
os.environ["HOME"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from menglab import paths, term, usage  # noqa: E402

paths.save_credentials("user1", "pa ss/日本語")
assert paths.load_credentials() == ("user1", "pa ss/日本語")
raw = paths.path("credentials").read_bytes()
assert b"pa ss" not in raw or os.name != "nt", "Windows では暗号化して保存する"
paths.delete_credentials()
assert paths.load_credentials() is None

assert term.ssh_args("alice", "192.168.50.10", 2222)[-3:] == ["-p", "2222", "alice@192.168.50.10"]
for bad in (("a;rm", "h", 22), ("a", "h h", 22), ("a", "h", 70000)):
    try:
        term.ssh_args(*bad)
        raise AssertionError(f"通ってはいけない: {bad}")
    except ValueError:
        pass

st = usage.stats()
assert st["n_samples"] == 0 and st["idle"] == {}

env = dict(os.environ)
log = open(os.path.join(tmp, "server.log"), "w+", encoding="utf-8")
p = subprocess.Popen([sys.executable, "-m", "menglab", "--no-browser"], env=env, stdout=log, stderr=subprocess.STDOUT,
                     cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    info = None
    for _ in range(300):
        try:
            info = paths.load_json("running.json", None)
            if info:
                urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/ping", timeout=2)
                break
        except Exception:
            pass
        time.sleep(0.2)
    if not info:
        log.seek(0)
        sys.exit(f"起動しなかった (終了コード {p.poll()})\n{log.read()}")
    port, tok = info["port"], info["url"].split("#t=")[1]

    def call(path, token=tok, method="GET", body=None):
        rq = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                    data=json.dumps(body).encode() if body is not None else None,
                                    headers={"X-Token": token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(rq, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    assert call("/api/state", token="wrong")[0] == 403
    c, b = call("/api/state")
    assert c == 200 and json.loads(b)["need_login"] is True
    assert call("/")[0] == 200 and call("/app.js")[0] == 200 and call("/style.css")[0] == 200
    assert call("/../menglab/app.py")[0] == 404
    assert call("/api/watch", method="POST", body={"name": "4090-0", "on": True})[0] == 200
    assert json.loads(call("/api/state")[1])["watch"] == ["4090-0"]
    print("ok")
except BaseException:
    log.seek(0)
    print("--- server log ---\n" + log.read())
    raise
finally:
    p.terminate()
