"""研究室サーバーのサイト (WordPress) とのやりとり。
書き込みは 予約・順番待ち・自分の予約の利用終了/延長・順番待ちの取消・SSH アカウント作成 だけ。"""
import html as _html
import http.cookiejar
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from . import paths

DEFAULT_BASE = "http://192.168.50.138/lab_server/"
UA = "menglab/2"
TIMEOUT = 20


class LoginRequired(Exception):
    pass


class LoginFailed(Exception):
    pass


def base():
    b = paths.load_json("config.json", {}).get("site") or DEFAULT_BASE
    return b if b.endswith("/") else b + "/"


_lock = threading.RLock()
_op = None
_jar = None


def _opener():
    global _op, _jar
    with _lock:
        if _op is None:
            _jar = http.cookiejar.MozillaCookieJar(str(paths.path("cookies.txt")))
            try:
                _jar.load(ignore_discard=True, ignore_expires=True)
            except Exception:
                pass
            _op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_jar))
            _op.addheaders = [("User-Agent", UA)]
        return _op


def reset_session():
    global _op, _jar
    with _lock:
        _op = _jar = None


def _logged_in(html, url):
    return "wp-login.php" not in url and 'name="pwd"' not in html


def get(path):
    r = _opener().open(urllib.parse.urljoin(base(), path), timeout=TIMEOUT)
    return r.geturl(), r.read().decode("utf-8", "replace")


def login(user=None, password=None):
    """ログインして Cookie を保存する。user/password が無ければ保存済みのものを使う。"""
    if user is None:
        c = paths.load_credentials()
        if not c:
            raise LoginRequired()
        user, password = c
    with _lock:
        op = _opener()
        b = base()
        op.open(b + "wp-login.php", timeout=TIMEOUT).read()
        data = urllib.parse.urlencode({"log": user, "pwd": password, "rememberme": "forever",
                                       "wp-submit": "Log In", "redirect_to": b, "testcookie": "1"}).encode()
        r = op.open(b + "wp-login.php", data=data, timeout=TIMEOUT)
        html = r.read().decode("utf-8", "replace")
        if not _logged_in(html, r.geturl()):
            raise LoginFailed("ログインできませんでした。ユーザー名とパスワードを確かめてください")
        _jar.save(ignore_discard=True, ignore_expires=True)
        try:
            paths.path("cookies.txt").chmod(0o600)
        except OSError:
            pass


def session_get(path):
    url, html = get(path)
    if not _logged_in(html, url):
        login()
        url, html = get(path)
    return url, html


def post(page, data):
    url = urllib.parse.urljoin(base(), page)
    r = _opener().open(url, data=urllib.parse.urlencode(data).encode(), timeout=30)
    return r.read().decode("utf-8", "replace")


def text(h):
    h = re.sub(r"<script.*?</script>|<style.*?</style>", "", h, flags=re.S)
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def details_page(sid):
    return f"index.php/server_details/?id={int(sid)}&gpu=0"


def details_url(sid):
    return urllib.parse.urljoin(base(), details_page(sid))


# ---------------- 読む ----------------
def detail_from_html(h):
    t = text(h)
    d = {}
    m = re.search(r"Occupied By (.+?) ⏰ Reserved Until (\d{4}-\d\d-\d\d \d\d:\d\d)", t)
    if m:
        d["user"], d["until"] = m.group(1).strip(), m.group(2)
    m = re.search(r"Close User Action (.*?) ✅ Queue Successful", t)
    q = m.group(1).strip() if m else ""
    d["queue"] = [] if (not q or "No queue records" in q) else [q]
    return d


def status():
    """全サーバーの状態と GPU の値 (予約者などは含まない)。"""
    _, body = session_get("wp-content/themes/astra/proxy.php?mode=status_cache")
    payload = json.loads(body)
    rows = []
    for s in sorted(payload.get("servers", []), key=lambda x: x.get("id", 0)):
        gpus = {}
        for r in (s.get("data") or {}).get("result", []):
            g = gpus.setdefault(r["metric"].get("gpu", "0"), {})
            g[r["metric"]["__name__"].replace("gpu_", "")] = float(r["value"][1])
        rows.append({"id": s.get("id"), "name": s.get("name"), "ip": s.get("ip"), "status": s.get("status"),
                     "fetched_at": s.get("fetched_at"),
                     "gpus": [dict(gpu=k, **v) for k, v in sorted(gpus.items())]})
    return {"generated_at": payload.get("generated_at"), "servers": rows}


class _Forms(HTMLParser):
    """ページの form を集める: {attrs, inputs:{name:value}, labels:[ボタンの文字], context:直前の文}"""

    def __init__(self):
        super().__init__()
        self.forms, self.cur, self.btn, self.recent = [], None, None, []

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "form":
            self.cur = {"attrs": a, "inputs": {}, "labels": [], "context": " ".join(self.recent[-12:])}
        elif self.cur is not None and tag in ("input", "select", "textarea"):
            t = (a.get("type") or "").lower()
            if t == "submit":
                self.cur["labels"] += [a.get("value") or "", a.get("data-i18n-val") or ""]
                if a.get("name"):
                    self.cur["inputs"][a["name"]] = a.get("value") or ""
            elif a.get("name") and (t not in ("checkbox", "radio") or a.get("checked") is not None):
                self.cur["inputs"][a["name"]] = a.get("value") or ""
        elif self.cur is not None and tag == "button":
            self.btn = ""
            self.cur["labels"].append(a.get("data-i18n") or "")
            if a.get("name"):
                self.cur["inputs"][a["name"]] = a.get("value") or ""

    def handle_endtag(self, tag):
        if tag == "form" and self.cur is not None:
            self.forms.append(self.cur)
            self.cur = None
        elif tag == "button" and self.btn is not None:
            if self.cur is not None:
                self.cur["labels"].append(self.btn.strip())
            self.btn = None

    def handle_data(self, d):
        if self.btn is not None:
            self.btn += d
        d = d.strip()
        if d:
            self.recent.append(d)


def forms(h):
    p = _Forms()
    p.feed(re.sub(r"<script.*?</script>|<style.*?</style>", "", h, flags=re.S))
    return p.forms


ACT_KINDS = [("release", ("release", "利用終了")), ("renew", ("renew", "extend", "延長")),
             ("cancel_queue", ("cancel_queue", "cancel queue", "順番待ちを取消"))]


def _kind(f):
    lab = " ".join(f["labels"]).lower() + " " + " ".join(f"{k}={v}" for k, v in f["inputs"].items()).lower()
    if "kill" in lab or "free gpu" in lab or "release_resource" in lab:
        return None  # 他人の GPU を止める操作は扱わない
    for k, keys in ACT_KINDS:
        if any(x in lab for x in keys):
            return k
    return None


def mine():
    """自分の予約・順番待ちと、押せる操作 (利用終了・延長・取消)。"""
    _, h = session_get("index.php/my_usage/")
    t = text(h)
    using = re.search(r"Currently Using(.*?)⏳ Queueing", t)
    queue = re.search(r"⏳ Queueing(.*?)📋 Usage History", t)
    acts = []
    for f in forms(h):
        k = _kind(f)
        if k:
            acts.append({"kind": k, "page": f["attrs"].get("action") or "index.php/my_usage/",
                         "data": f["inputs"], "context": f["context"][-200:]})
    return {"using": using.group(1).strip() if using else "",
            "queue": queue.group(1).strip() if queue else "", "actions": acts}


# ---------------- 書く ----------------
def _server(sid):
    for r in status()["servers"]:
        if str(r["id"]) == str(sid):
            return r
    raise RuntimeError(f"サーバーが見つかりません: {sid}")


def reserve(sid, date, tm=""):
    r = _server(sid)
    if r["status"] != "ready":
        raise RuntimeError(f"{r['name']} は空いていません")
    _, h = session_get(details_page(sid))
    f = next((f for f in forms(h) if f["attrs"].get("id") == "reservation-form"), None)
    if not f:
        raise RuntimeError("予約の入力欄が見つかりません")
    m = re.search(r'id="usage_date"[^>]*min="([\d-]+)"[^>]*max="([\d-]+)"', h)
    if m and not (m.group(1) <= date <= m.group(2)):
        raise RuntimeError(f"終了日は {m.group(1)} 〜 {m.group(2)} の範囲で指定してください")
    data = dict(f["inputs"])
    data["usage_date"], data["usage_time"] = date, tm or ""
    post(details_page(sid), data)
    return {"server": r["name"], "after": detail_from_html(session_get(details_page(sid))[1])}


def join_queue(sid):
    r = _server(sid)
    _, h = session_get(details_page(sid))
    f = next((f for f in forms(h) if f["attrs"].get("id") == "queue-form"), None)
    if not f:
        raise RuntimeError("順番待ちの入力欄が見つかりません")
    post(details_page(sid), dict(f["inputs"]))
    return {"server": r["name"], "after": detail_from_html(session_get(details_page(sid))[1])}


def act(index, kind):
    """mine() の index 番目の操作を実行する。kind が今の内容と違えば実行しない。"""
    m = mine()
    if not (0 <= index < len(m["actions"])) or m["actions"][index]["kind"] != kind:
        raise RuntimeError("予約の状況が変わりました。更新してからやり直してください")
    a = m["actions"][index]
    post(a["page"], a["data"])
    return {"done": kind, "after": mine()}


# ---------------- SSH アカウント ----------------
def ssh_info(sid):
    """そのサーバーの自分の SSH アカウント。has_account=False なら作成できる。syncing=True なら作成の途中。"""
    _, h = session_get(details_page(sid))
    can_create = 'name="create_ssh_account"' in h
    syncing = "const syncUrl" in h
    i = h.find('id="ssh-account-section"')
    j = h.find("<!-- end sticky wrapper", i)
    sec_html = h[i:j if j > 0 else i + 20000] if i >= 0 else ""
    sec = text(sec_html)
    info = {"has_account": not can_create, "syncing": syncing}
    if can_create or syncing:
        return info
    m = re.search(r"ssh\s+(?:-p\s*(\d+)\s+)?([\w.-]+)@([\w.-]+)(?:\s+-p\s*(\d+))?", sec)
    if m:
        info.update(user=m.group(2), host=m.group(3), port=int(m.group(1) or m.group(4) or 22), command=m.group(0))
    for key, pat in (("user", r"Username\s+([A-Za-z0-9_.-]+)"), ("host", r"Server IP\s+([\d.]+)"),
                     ("port", r"SSH Port\s+(\d+)")):
        m = re.search(pat, sec)
        if m and key not in info:
            info[key] = int(m.group(1)) if key == "port" else m.group(1)
    # 説明文にも <code>passwd</code> があるので、コピーのボタン (smCopy) が付いた <code> を取る
    k = sec_html.find("Initial Password")
    if k >= 0:
        m = re.search(r'<code[^>]*>([^<]*)</code>\s*<button[^>]*smCopy\(&quot;(.*?)&quot;', sec_html[k:k + 4000], re.S)
        if m and _html.unescape(m.group(1)).strip() == _html.unescape(m.group(2)).strip():
            info["initial_password"] = _html.unescape(m.group(1)).strip()
    return info


def sync_account(sid):
    """作成の 2 段目 (サイトのページが自動で呼ぶもの)。"""
    _, h = session_get(details_page(sid))
    m = re.search(r'const syncUrl = "([^"]+)"', h)
    if not m:
        return {"status": "none"}
    r = _opener().open(m.group(1).replace("\\/", "/"), timeout=60)
    try:
        d = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return {"status": "unknown"}
    return {"status": d.get("status"), "message": d.get("message")}


def create_account(sid):
    _, h = session_get(details_page(sid))
    f = next((f for f in forms(h) if "create_ssh_account" in f["inputs"]), None)
    if not f:
        raise RuntimeError("作成の入力欄がありません (作成済みかもしれません)")
    post(details_page(sid), dict(f["inputs"]))
    sy = sync_account(sid)
    for _ in range(3):
        if sy.get("status") not in ("none", "synced", "failed"):
            time.sleep(3)
            sy = sync_account(sid)
    if sy.get("status") == "failed":
        raise RuntimeError(f"サーバー側の作成に失敗しました: {sy.get('message') or '理由不明'}")
    info = ssh_info(sid)
    if not info["has_account"]:
        raise RuntimeError("作成を確かめられませんでした。サイトで確認してください")
    return info
