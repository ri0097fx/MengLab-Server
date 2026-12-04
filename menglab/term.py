"""OS の端末を開いて ssh する。"""
import os
import re
import shlex
import shutil
import subprocess
import sys

USER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


def ssh_args(user, host, port=22):
    if not USER_RE.match(user or "") or not HOST_RE.match(host or ""):
        raise ValueError("ユーザー名かホストの形が正しくありません")
    port = int(port or 22)
    if not 0 < port < 65536:
        raise ValueError("ポート番号が正しくありません")
    args = ["ssh", "-o", "ServerAliveInterval=30"]
    if port != 22:
        args += ["-p", str(port)]
    return args + [f"{user}@{host}"]


def command_line(args):
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def open_ssh(user, host, port=22):
    """端末を開いて ssh を始める。開けなければ RuntimeError。戻り値は実行したコマンドの文字列。"""
    args = ssh_args(user, host, port)
    cmd = command_line(args)
    if os.name == "nt":
        if not shutil.which("ssh"):
            raise RuntimeError("ssh が見つかりません。設定 → システム → オプション機能 から「OpenSSH クライアント」を追加してください")
        subprocess.Popen(["cmd", "/k"] + args, creationflags=subprocess.CREATE_NEW_CONSOLE)
        return cmd
    if sys.platform == "darwin":
        script = cmd.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.Popen(["osascript", "-e", f'tell application "Terminal" to do script "{script}"',
                          "-e", 'tell application "Terminal" to activate'])
        return cmd
    for term, pre in (("x-terminal-emulator", ["-e"]), ("gnome-terminal", ["--"]), ("konsole", ["-e"]),
                      ("xfce4-terminal", ["-x"]), ("kitty", []), ("alacritty", ["-e"]), ("xterm", ["-e"])):
        if shutil.which(term):
            subprocess.Popen([term] + pre + args, start_new_session=True)
            return cmd
    raise RuntimeError("端末のアプリが見つかりません。表示されたコマンドを端末に貼って実行してください")
