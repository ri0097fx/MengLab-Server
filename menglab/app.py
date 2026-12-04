"""手元だけで動く小さなサーバー。画面はブラウザに出す。"""
import datetime
import http.server
import json
import mimetypes
import os
import pathlib
import secrets
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser

from . import paths, site, term, usage

PORT = 18780
STATUS_EVERY = 60      # 状態を取る間隔 (秒)
DETAIL_EVERY = 300     # 予約者・利用記録を取る間隔 (秒)


def web_dir():
    root = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).resolve().parent.parent))
    return root / "menglab" / "web"


# ---------------- 状態を集める係 ----------------
class Worker:
    def __init__(self):
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.state = {"servers": [], "details": {}, "mine": None, "error": None, "last_ok": None,
                      "last_detail": None, "loading": False}
        self.next_detail = 0
        self.need_login = paths.load_credentials() is None

    def snapshot(self):
        with self.lock:
            s = dict(self.state)
        s["need_login"] = self.need_login
        c = paths.load_credentials()
        s["user"] = c[0] if c else None
        s["watch"] = paths.load_json("watch.json", [])
        s["site"] = site.base()
        return s

    def refresh_now(self, detail=True):
        if detail:
            self.next_detail = 0
        self.wake.set()

    def run(self):
        while True:
            if not self.need_login:
                self.tick()
            self.wake.wait(STATUS_EVERY)
            self.wake.clear()

    def tick(self):
        with self.lock:
            self.state["loading"] = True
        try:
            st = site.status()
            with self.lock:
                self.state.update(servers=st["servers"], error=None, last_ok=time.time())
            if time.time() >= self.next_detail:
                self.next_detail = time.time() + DETAIL_EVERY
                details = usage.collect(st)
                try:
                    m = site.mine()
                    m["actions"] = [{"kind": a["kind"], "context": a["context"][-80:]} for a in m["actions"]]
                except Exception as e:
                    m = {"error": str(e)}
                with self.lock:
                    self.state.update(details={str(k): v for k, v in details.items()}, mine=m,
                                      last_detail=time.time())
        except site.LoginRequired:
            self.need_login = True
        except site.LoginFailed as e:
            self.need_login = True
            with self.lock:
                self.state["error"] = str(e)
        except Exception as e:
            with self.lock:
                self.state["error"] = f"取得に失敗しました: {e}"
        finally:
            with self.lock:
                self.state["loading"] = False


# ---------------- HTTP ----------------
class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "menglab"
    token = ""
    worker = None

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self):
        # ほかのサイトから名前を付け替えて来る要求 (DNS rebinding) を断る
        return self.headers.get("Host", "") in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

    def _auth(self):
        return secrets.compare_digest(self.headers.get("X-Token", ""), self.token)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/ping":
            return self._send(200, {"app": "menglab"})
        if u.path.startswith("/api/"):
            if not self._auth():
                return self._send(403, {"error": "forbidden"})
            return self._api("GET", u.path, dict(urllib.parse.parse_qsl(u.query)))
        name = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
        p = (web_dir() / name).resolve()
        if web_dir().resolve() not in p.parents or not p.is_file():
            return self._send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._send(200, p.read_bytes(), ctype)

    def do_POST(self):
        if not self._host_ok() or not self._auth():
            return self._send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            return self._send(400, {"error": "bad json"})
        self._api("POST", urllib.parse.urlparse(self.path).path, body)

    def _api(self, method, path, q):
        fn = ROUTES.get((method, path))
        if not fn:
            return self._send(404, {"error": "not found"})
        try:
            self._send(200, fn(self.worker, q) or {"ok": True})
        except (site.LoginRequired, site.LoginFailed) as e:
            self.worker.need_login = True
            self._send(401, {"error": str(e) or "ログインが必要です"})
        except (RuntimeError, ValueError) as e:
            self._send(400, {"error": str(e)})
        except Exception as e:
            if sys.stderr:
                traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})


# ---------------- API ----------------
def api_state(w, q):
    return w.snapshot()


def api_login(w, q):
    user, pw = (q.get("user") or "").strip(), q.get("password") or ""
    if not user or not pw:
        raise ValueError("ユーザー名とパスワードを入れてください")
    if q.get("site"):
        s = q["site"].strip()
        if not s.startswith(("http://", "https://")):
            raise ValueError("サイトの URL は http:// か https:// で始めてください")
        cfg = paths.load_json("config.json", {})
        cfg["site"] = s
        paths.save_json("config.json", cfg)
    site.reset_session()
    site.login(user, pw)
    paths.save_credentials(user, pw)
    w.need_login = False
    w.refresh_now()
    return {"ok": True}


def api_logout(w, q):
    paths.delete_credentials()
    site.reset_session()
    w.need_login = True
    with w.lock:
        w.state.update(mine=None)
    return {"ok": True}


def api_refresh(w, q):
    w.refresh_now(detail=bool(q.get("detail", True)))
    return {"ok": True}


def _after(w):
    w.refresh_now()


def api_reserve(w, q):
    date = q.get("date") or ""
    datetime.date.fromisoformat(date)
    tm = (q.get("time") or "").strip()
    if tm:
        datetime.datetime.strptime(tm, "%H:%M")
    out = site.reserve(q["id"], date, tm)
    _after(w)
    return out


def api_queue(w, q):
    out = site.join_queue(q["id"])
    _after(w)
    return out


def api_act(w, q):
    out = site.act(int(q["index"]), q["kind"])
    _after(w)
    return {"done": out["done"]}


def api_account(w, q):
    return site.ssh_info(q["id"])


def api_account_create(w, q):
    return site.create_account(q["id"])


def api_account_sync(w, q):
    r = site.sync_account(q["id"])
    return {"status": r.get("status"), "info": site.ssh_info(q["id"])}


def _conn(sid):
    return paths.load_json("ssh.json", {}).get(str(sid))


def api_conn(w, q):
    return {"conn": _conn(q["id"])}


def api_conn_save(w, q):
    c = {"user": q.get("user", "").strip(), "host": q.get("host", "").strip(), "port": int(q.get("port") or 22)}
    term.ssh_args(c["user"], c["host"], c["port"])  # 形を確かめる
    d = paths.load_json("ssh.json", {})
    d[str(q["id"])] = c
    paths.save_json("ssh.json", d)
    return {"conn": c, "command": term.command_line(term.ssh_args(**c))}


def api_terminal(w, q):
    c = _conn(q["id"])
    if not c:
        info = site.ssh_info(q["id"])
        if not info.get("user"):
            raise RuntimeError("このサーバーの SSH アカウントがありません。先に作成してください")
        c = {"user": info["user"], "host": info.get("host") or q.get("ip"), "port": info.get("port") or 22}
    cmd = term.command_line(term.ssh_args(**c))
    try:
        term.open_ssh(**c)
    except RuntimeError as e:
        return {"opened": False, "command": cmd, "message": str(e)}
    return {"opened": True, "command": cmd}


def api_watch(w, q):
    s = set(paths.load_json("watch.json", []))
    (s.add if q.get("on") else s.discard)(q["name"])
    paths.save_json("watch.json", sorted(s))
    return {"watch": sorted(s)}


def api_stats(w, q):
    since = int(q["since"]) if q.get("since") else None
    return usage.stats(since)


def api_quit(w, q):
    threading.Timer(0.3, lambda: os._exit(0)).start()
    return {"ok": True}


ROUTES = {("GET", "/api/state"): api_state, ("GET", "/api/stats"): api_stats,
          ("GET", "/api/account"): api_account, ("GET", "/api/conn"): api_conn,
          ("POST", "/api/login"): api_login, ("POST", "/api/logout"): api_logout,
          ("POST", "/api/refresh"): api_refresh, ("POST", "/api/reserve"): api_reserve,
          ("POST", "/api/queue"): api_queue, ("POST", "/api/act"): api_act,
          ("POST", "/api/account/create"): api_account_create, ("POST", "/api/account/sync"): api_account_sync,
          ("POST", "/api/conn"): api_conn_save, ("POST", "/api/terminal"): api_terminal,
          ("POST", "/api/watch"): api_watch, ("POST", "/api/quit"): api_quit}


# ---------------- 起動 ----------------
def say(*a):
    if sys.stdout:  # 窓なしで起動したときは出力先が無い
        print(*a, flush=True)


def _running_url():
    """すでに動いていれば、その URL を返す。"""
    info = paths.load_json("running.json", None)
    if not info:
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/ping", timeout=2) as r:
            if json.loads(r.read()).get("app") == "menglab":
                return info["url"]
    except Exception:
        pass
    return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    for f in (sys.stdout, sys.stderr):
        if f and hasattr(f, "reconfigure"):
            f.reconfigure(errors="replace")
    no_browser = "--no-browser" in argv
    url = _running_url()
    if url:
        say("すでに起動しています:", url.split("#")[0])
        if not no_browser:
            webbrowser.open(url)
        return
    token = secrets.token_urlsafe(24)
    Handler.token = token
    Handler.worker = Worker()
    srv = None
    for port in [PORT] + list(range(PORT + 1, PORT + 20)):
        try:
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if srv is None:
        sys.exit("使えるポートが見つかりませんでした")
    port = srv.server_port
    url = f"http://127.0.0.1:{port}/#t={token}"
    paths.save_json("running.json", {"port": port, "url": url})
    threading.Thread(target=Handler.worker.run, daemon=True).start()
    say("研究室 GPU を起動しました:", f"http://127.0.0.1:{port}/")
    say("終了するときは、画面の右上の「終了」を押します。")
    if not no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
