"""zsh the way a Mac has it, in REAL ConPTY terminals (MSYS2 zsh, read through a VT emulator),
against a sandbox daemon and config. Each setup is a .zshrc a Mac user might have:

  plain          reman alone
  apple          macOS's /etc/zshrc key block (Up = up-line-or-search, from terminfo), then reman
  omz-before     oh-my-zsh's key bindings (keypad mode on, so Up sends ^[OA; Up bound in emacs,
                 viins and vicmd), then reman
  omz-after      reman first, then oh-my-zsh and history-substring-search taking Up
  vi-before      `bindkey -v`, then reman
  vi-after       reman, then `bindkey -v`

For each: no error while loading; reman's widgets on both Up forms in emacs and viins; Up (both
forms), Ctrl-R and Tab open the finder and a pick lands on the line; Alt-F inserts a fix; and with
Up turned off in settings, every keymap gets back exactly what the same .zshrc gives without reman.

(The macOS-only part of the bug, kqueue refusing /dev/tty, can't happen here: CI's macOS job
drives zsh in a real pty for that, `e2e/zsh_unix_pty.py`.)

  python e2e/zsh_setups_terminal.py
"""
import json, os, re, socket, subprocess, sys, tempfile, threading, time
import winpty, pyte

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
EXE = os.environ.get("REMAN_EXE_UNDER_TEST") or os.path.join(HERE, "..", "target", "release", "reman.exe")
EXE_FWD = EXE.replace("\\", "/")
ZSH = r"D:\msys64\usr\bin\zsh.exe"
PORT = 8791
ROWS, COLS = 30, 120
TABS = "Recall  Fixes  Flows"
KEY = {"enter": "\r", "up": "\x1b[A", "up_app": "\x1bOA", "esc": "\x1b", "ctrl_r": "\x12", "ctrl_u": "\x15", "alt_f": "\x1bf",
       "tab": "\t", "ctrl_a": "\x01", "ctrl_e": "\x05"}
results = []

sys.path.insert(0, HERE)
from zsh_setups import SETUPS, PROBE
REMAN = f'eval "$("{EXE_FWD}" init zsh)"\n'


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f"\n{detail}" if detail and not ok else ""))


def call(obj, timeout=60):
    with socket.create_connection(("127.0.0.1", PORT), timeout=timeout) as s:
        s.sendall((json.dumps(obj) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(1 << 20)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf)


class Term:
    prompt = "RMN> "

    def __init__(self, argv, env):
        self.screen = pyte.Screen(COLS, ROWS)
        self.stream = pyte.Stream(self.screen)
        self.lock = threading.Lock()
        self.p = winpty.PtyProcess.spawn(argv, env=env, dimensions=(ROWS, COLS), cwd=env["PROJ"])
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        while True:
            try:
                data = self.p.read(65536)
            except EOFError:
                return
            if "\x1b[c" in data:
                self.p.write("\x1b[?61;4;6;7;14;21;22;23;24;28;32;42c")
            with self.lock:
                self.stream.feed(data)
                if "\x1b[6n" in data:
                    self.p.write(f"\x1b[{self.screen.cursor.y + 1};{self.screen.cursor.x + 1}R")

    def text(self):
        with self.lock:
            return "\n".join(l.rstrip() for l in self.screen.display)

    def wait(self, pattern, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if re.search(pattern, self.text()):
                return True
            time.sleep(0.1)
        return False

    def keys(self, *ks, wait=0.4):
        for k in ks:
            self.p.write(KEY.get(k, k))
            time.sleep(wait)

    def type(self, s):
        for ch in s:
            self.p.write(ch)
            time.sleep(0.02)

    def run(self, cmd, wait=1.5):
        self.type(cmd)
        self.keys("enter")
        time.sleep(wait)

    def clear(self):
        with self.lock:
            self.screen.reset()

    def line(self):
        ls = [l for l in self.text().splitlines() if self.prompt in l]
        return ls[-1].rsplit(self.prompt, 1)[-1] if ls else ""

    def bindings(self):
        self.clear()
        self.run(PROBE, 1.5)
        return {(m.group(1), m.group(2)): m.group(3) for m in re.finditer(r"^KB (\w+) (\S+) (\S+)$", self.text(), re.M)}

    def close(self):
        try:
            self.p.terminate(force=True)
        except Exception:
            pass


def start(parts, env, tmp, with_reman=True):
    d = tempfile.mkdtemp(prefix="zsh-setup-", dir=tmp)
    rc = 'PROMPT="RMN> "\n' + "".join((REMAN if with_reman else "") if p == "REMAN" else p for p in parts)
    open(os.path.join(d, ".zshrc"), "w", newline="\n").write(rc)
    env = dict(env, ZDOTDIR=d.replace("\\", "/"), MSYSTEM="MSYS", PATH=r"D:\msys64\usr\bin;" + env["PATH"])
    t = Term([ZSH, "-i"], env)
    t.wait(r"RMN>", 40)
    time.sleep(1.0)
    return t


def finder_opens(t, key):
    t.keys("ctrl_u")
    t.clear()
    t.keys(key, wait=0.5)
    ok = t.wait(TABS, 15)
    t.keys("esc", wait=1.5)
    t.keys("ctrl_u")
    return ok


def exercise(name, parts, env, tmp, cfg):
    print(f"\n{name}:")
    emacs = not any("bindkey -v" in p for p in parts)
    with open(cfg, "w") as f:
        json.dump({"finder_height": 0}, f)
    # the same .zshrc without reman: what every key does on its own
    base = start(parts, env, tmp, with_reman=False)
    want = base.bindings()
    base.close()
    check(f"{name}: (without reman, the probe reads 4 bindings)", len(want) == 4, want)

    t = start(parts, env, tmp)
    try:
        errors = ("command not found", "parse error", "bad pattern", "no such", "Error:", "bad option", "bindkey:", "zle:")
        check(f"{name}: no error while reman loads", t.wait(r"RMN>", 5) and not any(e in t.text() for e in errors), t.text())
        got = t.bindings()
        check(f"{name}: Up (both forms) is reman's finder in emacs and viins", len(got) == 4 and set(got.values()) == {"__reman_find_here"}, got)
        check(f"{name}: Up opens the finder", finder_opens(t, "up"), t.text())
        check(f"{name}: Up in keypad mode (^[OA, as Terminal.app sends under oh-my-zsh) opens the finder", finder_opens(t, "up_app"), t.text())
        check(f"{name}: Tab on an empty line opens the finder", finder_opens(t, "tab"), t.text())
        t.clear()
        t.keys("ctrl_r", wait=0.5)
        opened = t.wait(TABS, 15)
        t.type("git status")
        time.sleep(1.5)
        t.keys("enter", wait=1.5)
        check(f"{name}: Ctrl-R opens the finder and the pick lands on the line", opened and t.line().strip() == "git status", repr(t.line()) + "\n" + t.text())
        t.keys("ctrl_u")
        t.clear()
        t.run("gti status", 3.0)
        t.keys("alt_f", wait=1.0)
        check(f"{name}: Alt-F inserts the fix", t.line().strip() == "git status", repr(t.line()) + "\n" + t.text())
        t.keys("ctrl_u")
        if emacs:
            t.run("echo next-thing", 1.5)
            t.type("echo one two")
            t.keys("ctrl_a", "alt_f")
            t.type("X")
            time.sleep(0.6)
            check(f"{name}: Alt-F with no fix waiting is forward-word", "echoX one two" in t.line() or "echo Xone two" in t.line(), repr(t.line()))
            t.keys("ctrl_e", "ctrl_u")
        # Up turned off in settings: at the next prompt every keymap has what it had without reman
        time.sleep(1.2)
        with open(cfg, "w") as f:
            json.dump({"finder_height": 0, "keys": {"find_here": [], "tab": []}}, f)
        time.sleep(1.2)
        t.run("echo zz-reload", 2.0)
        back = t.bindings()
        check(f"{name}: Up turned off gives every keymap back what it had without reman", back == want, f"without reman {want}\nnow {back}")
        t.clear()
        t.keys("up", wait=1.5)
        # (the screen was cleared first: the command showing at all means Up brought it back)
        check(f"{name}: ...and Up brings back the last command (no finder)", TABS not in t.text() and "for km in emacs viins" in t.text(), t.text())
        t.keys("ctrl_u")
    finally:
        t.close()


def main():
    tmp = tempfile.mkdtemp(prefix="reman-zsh-setups-")
    proj = os.path.join(tmp, "shop")
    os.makedirs(proj)
    cfg = os.path.join(tmp, "config.json")
    env = dict(os.environ, REMAN_PORT=str(PORT), REMAN_DB=os.path.join(tmp, "reman.db"), REMAN_SPOOL=os.path.join(tmp, "spool.jsonl"),
               REMAN_CONFIG=cfg, REMAN_CONNECT_HOME=os.path.join(tmp, "home"), PROJ=proj, TERM="xterm-256color")
    for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "AGENT", "REMAN_SESSION", "REMAN_PTY", "EDITOR", "VISUAL"):
        env.pop(k, None)
    with open(cfg, "w") as f:
        json.dump({"finder_height": 0}, f)
    proc = subprocess.Popen([EXE, "daemon", "--port", str(PORT)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(240):
            try:
                call({"op": "ping"}, timeout=2)
                break
            except OSError:
                time.sleep(0.5)
        base = int(time.time()) - 86400
        for k in range(3):
            call({"op": "ingest", "command": "git status", "exit": 0, "cwd": proj, "session": f"seed{k}", "actor": "human", "ts": base + k * 60})
        only = sys.argv[1:]
        for name, parts in SETUPS.items():
            if not only or name in only:
                exercise(name, parts, env, tmp, cfg)
    finally:
        try:
            call({"op": "shutdown"}, timeout=5)
        except OSError:
            pass
        proc.wait(timeout=30)
    print(f"\n{sum(results)}/{len(results)} checks")
    print("ZSH SETUPS RESULT:", "PASS" if all(results) else "FAIL")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
