"""利用記録 (アプリを開いている間、数分ごとに記録する)。

samples   … 時刻・サーバー・状態・予約者・GPU 数・平均使用率・使用メモリ・動いている GPU 数
user_use  … 時刻・サーバー・アカウント・その人のプロセスがある GPU の数・GPU メモリ
resv      … 各サーバーの予約履歴 (サイトに出る直近 10 件)

集計:
  予約時間   … 予約中だった時間 × GPU 数。記録を始める前の分は予約履歴から推定 (前の予約の終了 〜 終了、最長 6 日)
  実使用時間 … その人のプロセスがメモリを確保している GPU の数 × 時間
  空き予約   … 予約中なのに動いていない GPU の数 × 時間
"""
import datetime
import json
import re
import sqlite3
import threading
import time
import urllib.parse

from . import paths, site

BUSY_UTIL, BUSY_MEM = 5, 1024  # GPU 1 枚が動いているとみなす使用率 (%) と使用メモリ (MB)
MAX_GAP = 20 * 60              # これより間が空いた記録どうしは、つながっていないとみなす (秒)
_lock = threading.Lock()


def db():
    c = sqlite3.connect(str(paths.path("usage.sqlite")), timeout=30)
    c.executescript("""
    create table if not exists samples(t integer, server text, status text, reserver text, ngpu integer,
                                       util real, mem_mb real, busy integer, primary key(t, server));
    create table if not exists user_use(t integer, server text, account text, ngpu integer, mem_mb real,
                                        primary key(t, server, account));
    create table if not exists resv(server text, user text, end_time text, status text,
                                    primary key(server, user, end_time));
    """)
    return c


def gpu_busy(g):
    return (g.get("utilization") or 0) >= BUSY_UTIL or (g.get("memory_used") or 0) >= BUSY_MEM


def _resv_history(h):
    out = []
    for t in re.findall(r"<table[^>]*>.*?</table>", h, re.S):
        head = [site.text(x) for x in re.findall(r"<th[^>]*>(.*?)</th>", t, re.S)]
        if head[:2] != ["User", "End Time"]:
            continue
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S):
            cells = [site.text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            if len(cells) >= 2 and re.match(r"\d{4}-\d\d-\d\d", cells[1]):
                out.append((cells[0], cells[1][:16], cells[2] if len(cells) > 2 else ""))
    return out


def _user_usage(sid, h):
    m = re.search(r'rmProxyUrl\s*=\s*["\']([^"\']+)', h)
    url = m.group(1).replace("\\/", "/") if m else urllib.parse.urljoin(site.base(), "wp-content/themes/astra/proxy.php")
    _, body = site.get(f"{url}?server_id={int(sid)}&endpoint=api/user/resource-usage")
    out = {}
    for u in json.loads(body).get("users", []):
        procs = (u.get("gpu") or {}).get("processes", [])
        idx = {str(p.get("gpu_index")) for p in procs if (p.get("gpu_memory_mb") or 0) > 0}
        mem = sum(p.get("gpu_memory_mb") or 0 for p in procs)
        if idx or mem:
            out[u.get("username") or "?"] = (len(idx), mem)
    return out


def collect(st):
    """st (site.status() の結果) の全サーバーの詳細ページを読み、記録する。戻り値: {サーバー id: 予約者などの詳細}"""
    details = {}
    with _lock:
        now = int(time.time())
        c = db()
        try:
            for r in st["servers"]:
                sid, name = r["id"], r["name"]
                try:
                    _, h = site.session_get(site.details_page(sid))
                except Exception:
                    continue
                d = site.detail_from_html(h)
                details[sid] = d
                reserver = d.get("user") if r["status"] == "occupied" else None
                gp = r["gpus"]
                util = sum(g.get("utilization", 0) for g in gp) / len(gp) if gp else 0
                mem = sum(g.get("memory_used", 0) for g in gp)
                busy = sum(1 for g in gp if gpu_busy(g))
                c.execute("insert or replace into samples values(?,?,?,?,?,?,?,?)",
                          (now, name, r["status"], reserver, len(gp), util, mem, busy))
                for u, e, s in _resv_history(h):
                    c.execute("insert or ignore into resv values(?,?,?,?)", (name, u, e, s))
                try:
                    for acc, (ng, mb) in _user_usage(sid, h).items():
                        c.execute("insert or replace into user_use values(?,?,?,?,?)", (now, name, acc, ng, mb))
                except Exception:
                    pass
                time.sleep(0.2)
            c.commit()
        finally:
            c.close()
    return details


def _intervals(ts):
    ts = sorted(set(ts))
    nxt = {a: min(b - a, MAX_GAP) for a, b in zip(ts, ts[1:])}
    if ts:
        nxt[ts[-1]] = 300
    return nxt


def _add(d, k, v):
    d[k] = d.get(k, 0) + v


def stats(since=None):
    """since (UNIX 秒) 以降の集計。"""
    since = since or 0
    c = db()
    try:
        S = c.execute("select t, server, status, reserver, ngpu, util, mem_mb, busy from samples where t>=? order by t",
                      (since,)).fetchall()
        U = c.execute("select t, server, account, ngpu, mem_mb from user_use where t>=? order by t", (since,)).fetchall()
        R = c.execute("select server, user, end_time, status from resv").fetchall()
        first = c.execute("select min(t) from samples").fetchone()[0]
        ngpu = dict(c.execute("select server, max(ngpu) from samples group by server").fetchall())
    finally:
        c.close()

    reserved, used, idle = {}, {}, {}
    daily = {"reserved": {}, "used": {}, "idle": {}}
    dt = _intervals(r[0] for r in S)
    by_t = {}
    for t, srv, status, who, ng, util, mem, busy in S:
        h = dt.get(t, 300) / 3600
        day = datetime.date.fromtimestamp(t).isoformat()
        if status == "occupied" and who:
            free = h * max(ng - (busy or 0), 0)
            _add(reserved, who, h * ng)
            _add(idle, who, free)
            _add(daily["reserved"].setdefault(day, {}), who, h * ng)
            _add(daily["idle"].setdefault(day, {}), who, free)
        b = by_t.setdefault(t, [0, 0, 0])
        b[0] += util * ng
        b[1] += ng
        b[2] += busy or 0
    series = [(t, v[0] / v[1] if v[1] else 0, v[2], v[1]) for t, v in sorted(by_t.items())]

    du = _intervals(r[0] for r in U)
    for t, srv, acc, ng, mb in U:
        h = du.get(t, 300) / 3600
        _add(used, acc, h * max(ng, 0))
        _add(daily["used"].setdefault(datetime.date.fromtimestamp(t).isoformat(), {}), acc, h * max(ng, 0))

    # 記録を始める前の予約は、履歴から推定
    est = {}
    cutoff = first or time.time()
    per = {}
    for srv, user, end, status in R:
        try:
            e = datetime.datetime.strptime(end, "%Y-%m-%d %H:%M").timestamp()
        except ValueError:
            continue
        per.setdefault(srv, []).append((e, user))
    for srv, lst in per.items():
        lst.sort()
        prev = None
        for e, user in lst:
            start = max(prev or 0, e - 6 * 86400)
            prev = e
            a, b = max(start, since), min(e, cutoff)
            if b > a:
                _add(est, user, (b - a) / 3600 * (ngpu.get(srv) or 1))
    return {"reserved": reserved, "used": used, "idle": idle, "est_reserved": est, "daily": daily,
            "series": series, "first": first, "n_samples": len({r[0] for r in S})}
