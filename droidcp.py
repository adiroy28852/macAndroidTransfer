#!/usr/bin/env python3
"""
droidcp - two-pane terminal UI to copy files between your Mac and an Android phone over USB (adb).

  Left  : Mac file browser      (+ "Selected" tray at the bottom)
  Right : Android file browser

  Select files on either side. Pressing c copies each selected item to the folder
  open on the OTHER side: Mac files -> Android folder, phone files -> Mac folder.

Usage:
  droidcp                         # start in current folder, phone at /sdcard/Download
  droidcp ~/Movies                # start the Mac side somewhere else
  droidcp -d /sdcard/DCIM         # start the Android side somewhere else
  droidcp -s <serial>             # pick a phone if several are plugged in

Keys:
  Up/Down j/k  move        Enter/Right  open folder     Left/Backspace  go up
  Space        select / unselect, on either side (in Selected tray: remove)
  a            select all in folder      x  clear selection
  Tab          switch pane (Mac -> Selected -> Android)
  c / F5       copy selected items to the folder open on the other side
  n            new folder (in the focused pane)   r  refresh   .  show hidden   q  quit

Setup (once): brew install android-platform-tools ; enable USB debugging on the phone.
"""
import argparse
import curses
import locale
import os
import subprocess
import sys
import tempfile
import threading
import time
from curses.textpad import rectangle

locale.setlocale(locale.LC_ALL, "")

FOCUS_LOCAL, FOCUS_SEL, FOCUS_REMOTE = 0, 1, 2
C_DIR, C_SEL, C_ACTIVE, C_ERR, C_OK, C_BAR = 1, 2, 3, 4, 5, 6


# ---------------------------------------------------------------- helpers ----
def shq(s):
    return "'" + s.replace("'", "'\\''") + "'"


def human(n):
    n = float(n)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def rjoin(a, b):
    return "/" + b if a == "/" else a.rstrip("/") + "/" + b


def rparent(p):
    p = p.rstrip("/")
    i = p.rfind("/")
    return p[:i] if i > 0 else "/"


def tilde(p):
    home = os.path.expanduser("~")
    return "~" + p[len(home):] if p == home or p.startswith(home + "/") else p


def dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


class Entry:
    __slots__ = ("name", "is_dir", "size")

    def __init__(self, name, is_dir, size):
        self.name, self.is_dir, self.size = name, is_dir, size


def sort_entries(ents):
    ents.sort(key=lambda e: (not e.is_dir, e.name.lower()))
    return ents


# -------------------------------------------------------------------- adb ----
class Adb:
    def __init__(self, serial):
        self.serial = serial
        self.cmd = ["adb", "-s", serial]

    def shell(self, c, timeout=20):
        try:
            r = subprocess.run(self.cmd + ["shell", c], capture_output=True, text=True, timeout=timeout)
            return r.stdout.replace("\r", "")
        except subprocess.TimeoutExpired:
            return ""

    def model(self):
        return self.shell("getprop ro.product.model").strip() or self.serial

    def listdir(self, path):
        p = path.rstrip("/") + "/"
        out = self.shell(
            f"find -L {shq(p)} -mindepth 1 -maxdepth 1 -type d 2>/dev/null; echo @@SPLIT@@; "
            f"find -L {shq(p)} -mindepth 1 -maxdepth 1 ! -type d -exec stat -L -c '%s|%n' {{}} + 2>/dev/null"
        )
        if "@@SPLIT@@" not in out:
            return None  # device gone / command failed
        dpart, _, fpart = out.partition("@@SPLIT@@")
        ents = [Entry(os.path.basename(l.rstrip("/")), True, 0) for l in dpart.splitlines() if l.strip()]
        for l in fpart.splitlines():
            sz, sep, name = l.partition("|")
            if sep:
                ents.append(Entry(os.path.basename(name), False, int(sz) if sz.isdigit() else 0))
        return ents

    def mkdir(self, path):
        self.shell(f"mkdir -p {shq(path)}")

    def remote_size(self, path, is_dir):
        if is_dir:
            out = self.shell(f"du -sk {shq(path)} 2>/dev/null", timeout=10).split()
            return int(out[0]) * 1024 if out and out[0].isdigit() else 0
        out = self.shell(f"stat -c %s {shq(path)} 2>/dev/null", timeout=10).strip()
        return int(out) if out.isdigit() else 0

    def media_scan(self, path):
        self.shell(f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {shq('file://' + path)}")


def pick_device(serial):
    try:
        out = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=20).stdout
    except FileNotFoundError:
        sys.exit("adb not found. Install it with:  brew install android-platform-tools")
    rows = [l.split() for l in out.splitlines()[1:] if l.strip()]
    ready = [r[0] for r in rows if len(r) > 1 and r[1] == "device"]
    unauth = [r[0] for r in rows if len(r) > 1 and r[1] == "unauthorized"]
    if serial:
        if serial not in ready:
            sys.exit(f"Device '{serial}' not ready. Connected: {', '.join(ready) or 'none'}")
        return serial
    if not ready:
        if unauth:
            sys.exit("Phone found but not authorized: unlock it and tap 'Allow' on the USB debugging prompt.")
        sys.exit("No phone detected. Check: data-capable cable, USB debugging ON, phone unlocked.")
    if len(ready) > 1:
        sys.exit("Several devices connected, pick one with -s:\n  " + "\n  ".join(ready))
    return ready[0]


# ------------------------------------------------------------------- panes ---
class Pane:
    def __init__(self, path):
        self.path = path
        self.entries = []
        self.cur = 0
        self.top = 0

    def current(self):
        return self.entries[self.cur] if self.entries else None

    def move(self, d):
        if self.entries:
            self.cur = max(0, min(len(self.entries) - 1, self.cur + d))

    def focus_name(self, name):
        for i, e in enumerate(self.entries):
            if e.name == name:
                self.cur = i
                return
        self.cur = 0

    def clamp(self, h):
        n = len(self.entries)
        self.cur = max(0, min(self.cur, n - 1)) if n else 0
        if self.cur < self.top:
            self.top = self.cur
        if h > 0 and self.cur >= self.top + h:
            self.top = self.cur - h + 1
        self.top = max(0, min(self.top, max(0, n - h)))


# --------------------------------------------------------------------- app ---
class App:
    def __init__(self, scr, adb, local_start, remote_start):
        self.scr = scr
        self.adb = adb
        self.model = adb.model()
        self.left = Pane(os.path.abspath(os.path.expanduser(local_start)))
        self.right = Pane(remote_start.rstrip("/") or "/")
        self.selected = {}  # (side, abs path) -> Entry, side "L" = Mac, "R" = phone (insertion ordered)
        self.sel_cur = 0
        self.sel_top = 0
        self.focus = FOCUS_LOCAL
        self.hidden = False
        self.status = ("Space selects on either side - c copies each item to the folder open on the other side", 0)
        self.job = None
        self.heights = {}

        curses.curs_set(0)
        scr.keypad(True)
        scr.timeout(200)
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
                bg = -1
            except curses.error:
                bg = curses.COLOR_BLACK
            curses.init_pair(C_DIR, curses.COLOR_CYAN, bg)
            curses.init_pair(C_SEL, curses.COLOR_GREEN, bg)
            curses.init_pair(C_ACTIVE, curses.COLOR_YELLOW, bg)
            curses.init_pair(C_ERR, curses.COLOR_RED, bg)
            curses.init_pair(C_OK, curses.COLOR_GREEN, bg)
            curses.init_pair(C_BAR, curses.COLOR_BLACK, curses.COLOR_GREEN)

        self.load_local()
        self.load_remote()

    # ---- loading -------------------------------------------------------------
    def set_status(self, msg, color=0):
        self.status = (msg, color)

    def load_local(self, keep=None):
        p = self.left
        ents = []
        try:
            with os.scandir(p.path) as it:
                for e in it:
                    if not self.hidden and e.name.startswith("."):
                        continue
                    try:
                        isd = e.is_dir()
                        ents.append(Entry(e.name, isd, 0 if isd else e.stat().st_size))
                    except OSError:
                        continue
        except OSError as ex:
            self.set_status(f"Can't open {tilde(p.path)}: {ex.strerror}", C_ERR)
        sort_entries(ents)
        if p.path != "/":
            ents.insert(0, Entry("..", True, 0))
        p.entries = ents
        if keep:
            p.focus_name(keep)

    def load_remote(self, keep=None):
        p = self.right
        ents = self.adb.listdir(p.path)
        if ents is None:
            self.set_status("Lost contact with the phone - is it still plugged in and unlocked?", C_ERR)
            ents = []
        if not self.hidden:
            ents = [e for e in ents if not e.name.startswith(".")]
        sort_entries(ents)
        if p.path != "/":
            ents.insert(0, Entry("..", True, 0))
        p.entries = ents
        if keep:
            p.focus_name(keep)

    # ---- drawing -------------------------------------------------------------
    def put(self, y, x, text, width, attr=0):
        if width <= 0:
            return
        try:
            self.scr.addnstr(y, x, text, width, attr)
        except curses.error:
            pass

    def box(self, y, x, h, w, title, active):
        attr = (curses.color_pair(C_ACTIVE) | curses.A_BOLD) if active else curses.A_DIM
        self.scr.attron(attr)
        try:
            rectangle(self.scr, y, x, y + h - 1, x + w - 1)
        except curses.error:
            pass
        self.scr.attroff(attr)
        self.put(y, x + 2, f" {title} ", w - 4, attr)

    def draw_list(self, pane, y, x, h, w, active, is_local):
        inner_h, inner_w = h - 2, w - 2
        pane.clamp(inner_h)
        if not pane.entries:
            self.put(y + 1, x + 2, "(empty)", inner_w - 2, curses.A_DIM)
        for row in range(inner_h):
            i = pane.top + row
            if i >= len(pane.entries):
                break
            e = pane.entries[i]
            key = ("L", os.path.join(pane.path, e.name)) if is_local else ("R", rjoin(pane.path, e.name))
            picked = e.name != ".." and key in self.selected
            mark = "✓ " if picked else "  "
            size = "" if e.is_dir else human(e.size)
            name = e.name + ("/" if e.is_dir and e.name != ".." else "")
            room = inner_w - len(mark) - len(size) - 2
            if len(name) > room:
                name = name[: max(1, room - 1)] + "…"
            line = f"{mark}{name}".ljust(inner_w - len(size) - 1) + size + " "
            attr = curses.color_pair(C_SEL) | curses.A_BOLD if picked else (
                curses.color_pair(C_DIR) if e.is_dir else 0)
            if i == pane.cur:
                attr |= curses.A_REVERSE if active else curses.A_UNDERLINE
            self.put(y + 1 + row, x + 1, line, inner_w, attr)

    def draw_selected(self, y, x, h, w, active):
        inner_h, inner_w = h - 2, w - 2
        items = list(self.selected.items())
        n = len(items)
        self.sel_cur = max(0, min(self.sel_cur, n - 1)) if n else 0
        if self.sel_cur < self.sel_top:
            self.sel_top = self.sel_cur
        if self.sel_cur >= self.sel_top + inner_h:
            self.sel_top = self.sel_cur - inner_h + 1
        files_total = sum(e.size for _, e in items if not e.is_dir)
        ndirs = sum(1 for _, e in items if e.is_dir)
        to_phone = sum(1 for (side, _) in self.selected if side == "L")
        to_mac = n - to_phone
        title = f"Selected {n} ({human(files_total)}{' +' + str(ndirs) + ' dir' if ndirs else ''})"
        if n:
            title += f"  {to_phone}>phone {to_mac}>Mac"
        self.box(y, x, h, w, title, active)
        if not items:
            self.put(y + 1, x + 2, "Nothing yet - press Space on files in either pane", inner_w - 2, curses.A_DIM)
        for row in range(inner_h):
            i = self.sel_top + row
            if i >= n:
                break
            (side, path), e = items[i]
            tag = "Mac   " if side == "L" else "Phone "
            label = (tilde(path) if side == "L" else path) + ("/" if e.is_dir else "")
            room = inner_w - 2 - len(tag)
            if len(label) > room:
                label = "…" + label[-(room - 1):]
            label = tag + label
            attr = curses.color_pair(C_SEL) if side == "L" else curses.color_pair(C_DIR)
            if i == self.sel_cur and active:
                attr |= curses.A_REVERSE
            self.put(y + 1 + row, x + 1, " " + label.ljust(inner_w - 1), inner_w, attr)

    def draw_job(self, H, W):
        j = self.job
        w = min(W - 4, 72)
        h = 8
        y, x = (H - h) // 2, (W - w) // 2
        for r in range(h):
            self.put(y + r, x, " " * w, w)
        self.box(y, x, h, w, "Copying", True)
        iw = w - 4
        if not j["finished"]:
            total = max(1, j["total"])
            frac = min(1.0, j["done"] / total) if j["total"] else 0.0
            name = j["name"] if len(j["name"]) < iw - 12 else j["name"][: iw - 13] + "…"
            self.put(y + 2, x + 2, f"[{j['idx']}/{j['count']}]  {name}", iw)
            barw = iw - 7
            fill = int(barw * frac)
            self.put(y + 3, x + 2, " " * fill, fill, curses.color_pair(C_BAR))
            self.put(y + 3, x + 2 + fill, "·" * (barw - fill), barw - fill, curses.A_DIM)
            self.put(y + 3, x + 2 + barw + 1, f"{frac * 100:3.0f}%", 5)
            el = max(0.001, time.time() - j["start"])
            speed = j["done"] / el
            eta = (j["total"] - j["done"]) / speed if speed > 0 and j["total"] else 0
            sizing = "measuring…" if j["total"] == 0 and j["idx"] == 0 else f"{human(j['done'])} / {human(j['total'])}"
            self.put(y + 4, x + 2, f"{sizing}   {human(speed)}/s   ETA {int(eta) // 60}m{int(eta) % 60:02d}s", iw)
            self.put(y + 6, x + 2, j['dest'], iw, curses.A_DIM)
        else:
            ok, bad = len(j["ok"]), len(j["failed"])
            el = time.time() - j["start"] if not j.get("end") else j["end"] - j["start"]
            col = curses.color_pair(C_OK if not bad else C_ERR) | curses.A_BOLD
            self.put(y + 2, x + 2, f"Done: {ok} copied, {bad} failed   ({human(j['total'])} in {el:.0f}s)", iw, col)
            for k, (nm, why) in enumerate(j["failed"][:2]):
                self.put(y + 3 + k, x + 2, f"x {nm}: {why}", iw, curses.color_pair(C_ERR))
            self.put(y + 6, x + 2, "Press any key", iw, curses.A_DIM)

    def draw(self):
        scr = self.scr
        scr.erase()
        H, W = scr.getmaxyx()
        if H < 12 or W < 60:
            self.put(0, 0, "Terminal too small - make the window bigger.", W - 1)
            scr.refresh()
            return
        self.put(0, 0, f" droidcp   Mac  <->  {self.model} ({self.adb.serial}) ".ljust(W), W, curses.A_REVERSE | curses.A_BOLD)

        body = H - 3
        lw = W // 2
        rw = W - lw
        sel_h = max(6, body // 3)
        left_h = body - sel_h

        self.box(1, 0, left_h, lw, "Mac: " + tilde(self.left.path), self.focus == FOCUS_LOCAL)
        self.draw_list(self.left, 1, 0, left_h, lw, self.focus == FOCUS_LOCAL, True)
        self.draw_selected(1 + left_h, 0, sel_h, lw, self.focus == FOCUS_SEL)
        self.box(1, lw, body, rw, "Android: " + self.right.path, self.focus == FOCUS_REMOTE)
        self.draw_list(self.right, 1, lw, body, rw, self.focus == FOCUS_REMOTE, False)
        self.heights = {FOCUS_LOCAL: left_h - 2, FOCUS_SEL: sel_h - 2, FOCUS_REMOTE: body - 2}

        msg, col = self.status
        self.put(H - 2, 1, msg, W - 2, curses.color_pair(col) if col else 0)
        keys = " Space select  a all  x clear  Tab pane  Enter open  ← up  c COPY (to other side)  n mkdir  r refresh  . hidden  q quit"
        self.put(H - 1, 0, keys.ljust(W - 1), W - 1, curses.A_REVERSE)

        if self.job:
            self.draw_job(H, W)
        scr.refresh()

    # ---- prompts -------------------------------------------------------------
    def ask(self, msg):
        H, W = self.scr.getmaxyx()
        self.scr.timeout(-1)
        curses.echo()
        curses.curs_set(1)
        self.put(H - 2, 0, " " * (W - 1), W - 1)
        self.put(H - 2, 1, msg, W - 2, curses.A_BOLD)
        try:
            s = self.scr.getstr(H - 2, min(W - 2, len(msg) + 1), 200).decode("utf-8", "ignore").strip()
        except curses.error:
            s = ""
        curses.noecho()
        curses.curs_set(0)
        self.scr.timeout(200)
        return s

    def confirm(self, msg):
        H, W = self.scr.getmaxyx()
        self.put(H - 2, 0, " " * (W - 1), W - 1)
        self.put(H - 2, 1, msg + "  [y/n]", W - 2, curses.color_pair(C_ACTIVE) | curses.A_BOLD)
        self.scr.refresh()
        self.scr.timeout(-1)
        k = self.scr.getch()
        self.scr.timeout(200)
        return k in (ord("y"), ord("Y"), 10, 13)

    # ---- actions -------------------------------------------------------------
    def open_left(self):
        e = self.left.current()
        if not e or not e.is_dir:
            return
        if e.name == "..":
            return self.up_left()
        self.left.path = os.path.join(self.left.path, e.name)
        self.left.cur = self.left.top = 0
        self.load_local()

    def up_left(self):
        old = os.path.basename(self.left.path)
        self.left.path = os.path.dirname(self.left.path) or "/"
        self.load_local(keep=old)

    def open_right(self):
        e = self.right.current()
        if not e or not e.is_dir:
            return
        if e.name == "..":
            return self.up_right()
        self.right.path = rjoin(self.right.path, e.name)
        self.right.cur = self.right.top = 0
        self.load_remote()

    def up_right(self):
        if self.right.path == "/":
            return
        old = self.right.path.rstrip("/").rsplit("/", 1)[-1]
        self.right.path = rparent(self.right.path)
        self.load_remote(keep=old)

    def pane_key(self, side, name):
        if side == "L":
            return ("L", os.path.join(self.left.path, name))
        return ("R", rjoin(self.right.path, name))

    def toggle_select(self, side):
        pane = self.left if side == "L" else self.right
        e = pane.current()
        if not e or e.name == "..":
            return
        key = self.pane_key(side, e.name)
        if key in self.selected:
            del self.selected[key]
        else:
            self.selected[key] = e
        pane.move(1)

    def select_all(self, side):
        pane = self.left if side == "L" else self.right
        items = [e for e in pane.entries if e.name != ".."]
        keys = [self.pane_key(side, e.name) for e in items]
        if keys and all(k in self.selected for k in keys):
            for k in keys:
                self.selected.pop(k, None)
            self.set_status("Unselected everything in this folder")
        else:
            for k, e in zip(keys, items):
                self.selected[k] = e
            self.set_status(f"Selected {len(keys)} item(s)")

    def remove_selected(self):
        keys = list(self.selected)
        if keys:
            del self.selected[keys[self.sel_cur]]

    def mkdir(self):
        if self.focus == FOCUS_LOCAL:
            name = self.ask(f"New folder in {tilde(self.left.path)}: ")
            if not name or "/" in name:
                return self.set_status("Cancelled")
            try:
                os.makedirs(os.path.join(self.left.path, name), exist_ok=True)
            except OSError as ex:
                return self.set_status(f"Couldn't create folder: {ex.strerror}", C_ERR)
            self.load_local(keep=name)
            self.set_status(f"Created {tilde(os.path.join(self.left.path, name))}", C_OK)
        elif self.focus == FOCUS_REMOTE:
            name = self.ask(f"New folder in {self.right.path}: ")
            if not name or "/" in name:
                return self.set_status("Cancelled")
            self.adb.mkdir(rjoin(self.right.path, name))
            self.load_remote(keep=name)
            self.set_status(f"Created {rjoin(self.right.path, name)}", C_OK)
        else:
            self.set_status("Switch to the Mac or Android pane to make a folder there")

    def start_copy(self):
        if not self.selected:
            self.set_status("Nothing selected - press Space on files in either pane first", C_ERR)
            return
        items = list(self.selected.items())
        n_push = sum(1 for (side, _), _ in items if side == "L")
        n_pull = len(items) - n_push
        parts = []
        if n_push:
            parts.append(f"{n_push} to phone {self.right.path}")
        if n_pull:
            parts.append(f"{n_pull} to Mac {tilde(self.left.path)}")
        if not self.confirm("Copy " + " and ".join(parts) + " ? (same names get overwritten)"):
            self.set_status("Cancelled")
            return
        jobs = [(side, path, e, self.right.path if side == "L" else self.left.path)
                for (side, path), e in items]
        self.job = dict(total=0, done=0, idx=0, count=len(jobs), name="", dest="", start=time.time(),
                        finished=False, ok=[], failed=[])
        threading.Thread(target=self.copy_worker, args=(jobs,), daemon=True).start()

    def copy_worker(self, jobs):
        j = self.job
        sizes = []
        for side, path, e, _ in jobs:
            if side == "L":
                sizes.append(dir_size(path) if e.is_dir else e.size)
            else:
                sizes.append(self.adb.remote_size(path, True) if e.is_dir else e.size)
        j["total"] = sum(sizes)
        j["start"] = time.time()
        done = 0
        for i, ((side, path, e, dest), sz) in enumerate(zip(jobs, sizes)):
            name = os.path.basename(path.rstrip("/"))
            if side == "L":  # Mac -> phone
                target = rjoin(dest, name)
                cmd = self.adb.cmd + ["push", path, dest.rstrip("/") + "/"]
                j.update(idx=i + 1, name=name, dest="-> phone " + dest)

                def measure():
                    return self.adb.remote_size(target, e.is_dir)
            else:  # phone -> Mac
                target = os.path.join(dest, name)
                cmd = self.adb.cmd + ["pull", "-a", path, dest]
                j.update(idx=i + 1, name=name, dest="-> Mac " + tilde(dest))

                def measure():
                    try:
                        return dir_size(target) if e.is_dir else os.path.getsize(target)
                    except OSError:
                        return 0
            with tempfile.TemporaryFile() as log:
                proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
                while proc.poll() is None:
                    time.sleep(0.7)
                    if proc.poll() is None:
                        j["done"] = done + min(sz, measure())
                log.seek(0)
                out = log.read().decode("utf-8", "ignore").strip().splitlines()
            if proc.returncode == 0:
                j["ok"].append((side, path))
                if side == "L" and not e.is_dir:
                    self.adb.media_scan(target)
            else:
                j["failed"].append((name, out[-1] if out else f"adb exit {proc.returncode}"))
            done += sz
            j["done"] = done
        j["end"] = time.time()
        j["finished"] = True

    def finish_job(self):
        j = self.job
        for key in j["ok"]:
            self.selected.pop(key, None)
        self.job = None
        self.load_local(keep=(self.left.current() or Entry("", 0, 0)).name)
        self.load_remote(keep=(self.right.current() or Entry("", 0, 0)).name)
        if j["failed"]:
            self.set_status(f"{len(j['ok'])} copied, {len(j['failed'])} failed (still selected - fix & retry with c)", C_ERR)
        else:
            self.set_status(f"Copied {len(j['ok'])} item(s)", C_OK)

    # ---- main loop -----------------------------------------------------------
    def run(self):
        while True:
            self.draw()
            k = self.scr.getch()
            if k == -1 or k == curses.KEY_RESIZE:
                continue
            if self.job:
                if self.job["finished"]:
                    self.finish_job()
                continue  # ignore keys while copying

            if k in (ord("q"), ord("Q"), 27):
                return
            if k == 9:  # Tab
                self.focus = (self.focus + 1) % 3
                continue
            if k == curses.KEY_BTAB:
                self.focus = (self.focus - 1) % 3
                continue
            if k in (ord("c"), ord("C"), curses.KEY_F5):
                self.start_copy()
                continue
            if k == ord("x"):
                self.selected.clear()
                self.set_status("Selection cleared")
                continue
            if k == ord("."):
                self.hidden = not self.hidden
                self.load_local(keep=(self.left.current() or Entry("", 0, 0)).name)
                self.load_remote(keep=(self.right.current() or Entry("", 0, 0)).name)
                self.set_status("Hidden files " + ("shown" if self.hidden else "hidden"))
                continue
            if k in (ord("r"), ord("R")):
                self.load_local(keep=(self.left.current() or Entry("", 0, 0)).name)
                self.load_remote(keep=(self.right.current() or Entry("", 0, 0)).name)
                self.set_status("Refreshed")
                continue
            if k == ord("n"):
                self.mkdir()
                continue

            page = max(1, self.heights.get(self.focus, 10) - 1)
            moves = {curses.KEY_UP: -1, ord("k"): -1, curses.KEY_DOWN: 1, ord("j"): 1,
                     curses.KEY_PPAGE: -page, curses.KEY_NPAGE: page,
                     curses.KEY_HOME: -10 ** 9, ord("g"): -10 ** 9, curses.KEY_END: 10 ** 9, ord("G"): 10 ** 9}
            enter = k in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT, ord("l"))
            back = k in (curses.KEY_LEFT, curses.KEY_BACKSPACE, 127, 8, ord("h"))

            if self.focus == FOCUS_LOCAL:
                if k in moves:
                    self.left.move(moves[k])
                elif enter:
                    self.open_left()
                elif back:
                    self.up_left()
                elif k == ord(" "):
                    self.toggle_select("L")
                elif k == ord("a"):
                    self.select_all("L")
            elif self.focus == FOCUS_SEL:
                if k in moves:
                    self.sel_cur = max(0, min(len(self.selected) - 1, self.sel_cur + moves[k]))
                elif k in (ord(" "), curses.KEY_DC, 127, 8, curses.KEY_BACKSPACE):
                    self.remove_selected()
            else:
                if k in moves:
                    self.right.move(moves[k])
                elif enter:
                    self.open_right()
                elif back:
                    self.up_right()
                elif k == ord(" "):
                    self.toggle_select("R")
                elif k == ord("a"):
                    self.select_all("R")


def main():
    ap = argparse.ArgumentParser(description="Two-pane Mac <-> Android file copier over USB (adb).")
    ap.add_argument("local", nargs="?", default=".", help="Mac folder to start in (default: current)")
    ap.add_argument("-d", "--dest", default="/sdcard/Download", help="Android folder to start in")
    ap.add_argument("-s", "--serial", help="device serial (if several phones connected)")
    a = ap.parse_args()
    adb = Adb(pick_device(a.serial))
    os.environ.setdefault("ESCDELAY", "25")
    curses.wrapper(lambda scr: App(scr, adb, a.local, a.dest).run())


if __name__ == "__main__":
    main()
