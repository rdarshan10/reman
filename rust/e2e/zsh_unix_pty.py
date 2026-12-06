"""zsh in a real pty on macOS and Linux (CI), loading `reman init zsh`, against a sandbox daemon and
config. This is where a Mac's own failures show: the finder reads keys from the terminal zsh hands
it as /dev/tty, which macOS's kqueue can't watch (crossterm then quit with "Failed to initialize
input reader" on the first key), and Terminal.app under oh-my-zsh sends Up as ^[OA.

For each setup in e2e/zsh_setups.py: no error while loading; Up (both forms), Tab and Ctrl-R open
the finder; a pick from Ctrl-R lands on the line; Alt-F inserts a fix.

  pip install pyte; python3 e2e/zsh_unix_pty.py
"""
import fcntl, json, os, pty, re, shutil, signal, socket, struct, subprocess, sys, tempfile, termios, threading, time
import pyte

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from zsh_setups import SETUPS

EXE = os.environ.get("REMAN_EXE_UNDER_TEST") or os.path.join(HERE, "..", "target", "release", "reman")
EXE = os.path.abspath(EXE)
ZSH = shutil.which("zsh") or "/bin/zsh"
PORT = 8792
ROWS, COLS = 30, 120
TABS = "Recall  Fixes  Flows"
KEY = {"enter": "\r", "up": "\x1b[A", "up_app": "\x1bOA", "esc": "\x1b", "ctrl_r": "\x12", "ctrl_u": "\x15", "alt_f": "\x1bf", "tab": "\t"}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f"\n{detail}" if detail and not ok else ""), flush=True)
    if not ok and os.environ.get("GITHUB_ACTIONS"):
        # job logs need sign-in; an annotation can be read through the API, so it carries the detail
        seen = " | ".join(l.strip() for l in str(detail).splitlines() if l.strip())[-900:]
        print(f"::error::{name}: {seen}".replace("%", "%25").replace("\r", "%0D"), flush=True)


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

    def __init__(self, argv, env, cwd):
        self.screen = pyte.Screen(COLS, ROWS)
        self.stream = pyte.ByteStream(self.screen)
        self.lock = threading.Lock()
        self.raw = b""
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(cwd)
            os.execve(argv[0], argv, env)
        self.pid, self.fd = pid, fd
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        while True:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                return
            if not data:
                return
            with self.lock:
                self.raw += data
                self.stream.feed(data)
                if b"\x1b[6n" in data:
                    os.write(self.fd, f"\x1b[{self.screen.cursor.y + 1};{self.screen.cursor.x + 1}R".encode())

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
            os.write(self.fd, KEY.get(k, k).encode())
            time.sleep(wait)

    def type(self, s):
        for ch in s:
            os.write(self.fd, ch.encode())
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

    def close(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except OSError:
            pass


def finder_opens(t, key):
    t.keys("ctrl_u")
    t.clear()
    t.keys(key, wait=0.5)
    ok = t.wait(TABS, 20)
    t.keys("esc", wait=1.5)
    t.keys("ctrl_u")
    return ok


def exercise(name, parts, env, tmp, proj):
    print(f"\n{name}:", flush=True)
    d = tempfile.mkdtemp(prefix="zsh-setup-", dir=tmp)
    rc = 'PROMPT="RMN> "\n' + "".join(f'eval "$("{EXE}" init zsh)"\n' if p == "REMAN" else p for p in parts)
    open(os.path.join(d, ".zshrc"), "w").write(rc)
    t = Term([ZSH, "-i"], dict(env, ZDOTDIR=d), proj)
    try:
        started = t.wait(r"RMN>", 40)
        time.sleep(1.0)
        errors = ("command not found", "parse error", "bad pattern", "no such", "Error:", "bad option", "bindkey:", "zle:")
        check(f"{name}: zsh starts with no error while reman loads", started and not any(e in t.text() for e in errors), t.text())
        check(f"{name}: Up opens the finder", finder_opens(t, "up"), t.text())
        check(f"{name}: Up as ^[OA (keypad mode) opens the finder", finder_opens(t, "up_app"), t.text())
        check(f"{name}: Tab on an empty line opens the finder", finder_opens(t, "tab"), t.text())
        t.clear()
        t.keys("ctrl_r", wait=0.5)
        opened = t.wait(TABS, 20)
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
        with t.lock:
            raw = t.raw
        check(f"{name}: the finder never failed to read the terminal", b"input reader" not in raw and b"Failed to" not in raw, raw[-600:])
    finally:
        t.close()


def main():
    tmp = tempfile.mkdtemp(prefix="reman-zsh-pty-")
    proj = os.path.join(tmp, "shop")
    os.makedirs(proj)
    cfg = os.path.join(tmp, "config.json")
    with open(cfg, "w") as f:
        json.dump({"finder_height": 0}, f)
    env = dict(os.environ, REMAN_PORT=str(PORT), REMAN_DB=os.path.join(tmp, "reman.db"), REMAN_SPOOL=os.path.join(tmp, "spool.jsonl"),
               REMAN_CONFIG=cfg, REMAN_CONNECT_HOME=os.path.join(tmp, "home"), HOME=os.path.join(tmp, "home"), TERM="xterm-256color")
    os.makedirs(env["HOME"])
    for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "AGENT", "REMAN_SESSION", "REMAN_PTY", "EDITOR", "VISUAL"):
        env.pop(k, None)
    print(f"zsh: {subprocess.run([ZSH, '--version'], capture_output=True, text=True).stdout.strip()}   reman: {EXE}", flush=True)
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
                exercise(name, parts, env, tmp, proj)
    finally:
        try:
            call({"op": "shutdown"}, timeout=5)
        except OSError:
            pass
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
    print(f"\n{sum(results)}/{len(results)} checks")
    print("ZSH PTY RESULT:", "PASS" if all(results) else "FAIL")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
