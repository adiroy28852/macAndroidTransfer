# droidcp

A two-pane terminal file manager for copying files from a Mac to an Android phone over USB.

Browse your Mac on the left, pick as many files and folders as you like, open the destination folder on the phone on the right, and press `c`.

```
 droidcp   Mac  ->  Pixel 8 (R58N12ABCDE)
┌ Mac: ~/Movies ─────────────────────┐┌ Android: /sdcard/Download   <- destination ┐
│  ..                                ││  ..                                         │
│✓ Trip/                             ││  Old/                                       │
│✓ clip.mp4                 412.3 MB ││  existing.pdf                      1.2 MB   │
│  notes.txt                    2 KB ││                                             │
└────────────────────────────────────┘│                                             │
┌ Selected: 2  (412.3 MB + 1 folder) ┐│                                             │
│ ~/Movies/Trip/                     ││                                             │
│ ~/Movies/clip.mp4                  ││                                             │
└────────────────────────────────────┘└─────────────────────────────────────────────┘
 Space select  a all  x clear  Tab pane  Enter open  ← up  c COPY  n mkdir  q quit
```

## Features

- Full-screen terminal UI (curses) with no extra Python packages to install
- Select multiple files and folders, including from different folders on the Mac
- A "Selected" tray showing everything picked, with its total size
- Browse the phone's storage and create folders on it
- Progress bar with speed and time remaining while copying
- Copied items are cleared from the tray; failed ones stay selected so you can retry
- Asks Android to index new media so it shows up in Gallery right away

## Requirements

- macOS with Python 3 (`python3 --version`)
- `adb` (Android platform tools)
- An Android phone with **USB debugging** turned on
- A USB cable that carries data, not just charge

## Setup

### 1. Install adb on the Mac

```bash
brew install android-platform-tools
```

### 2. Turn on USB debugging on the phone

The phone's "File transfer" (MTP) USB mode is not enough. droidcp works through `adb`, which needs USB debugging.

1. **Settings → About phone**, tap **Build number** 7 times until it says "You are now a developer".
   - Xiaomi/Redmi: tap **MIUI version** (or **OS version**)
   - Samsung: **About phone → Software information → Build number**
2. **Settings → System → Developer options** (on some phones: **Additional settings → Developer options**).
3. Turn on **USB debugging**. On Xiaomi, also turn on **USB debugging (Security settings)**.
4. Plug the phone in and unlock it. When it asks **"Allow USB debugging?"**, tick **Always allow from this computer** and tap **Allow**.

### 3. Check the connection

```bash
adb devices
```

You should see your phone with the status `device`:

```
List of devices attached
R58N12ABCDE    device
```

## Install

```bash
chmod +x droidcp.py
```

Optional: to run it from anywhere as `droidcp`:

```bash
mv droidcp.py /usr/local/bin/droidcp
```

## Usage

```bash
python3 droidcp.py                         # Mac side: current folder, phone side: /sdcard/Download
python3 droidcp.py ~/Movies                # start the Mac side in ~/Movies
python3 droidcp.py -d /sdcard/DCIM         # start the phone side in /sdcard/DCIM
python3 droidcp.py -s R58N12ABCDE          # choose a phone when more than one is plugged in
```

### Copying files

1. In the **Mac** pane, move to a file and press `Space` to select it. Repeat for as many as you want; you can change folders and keep selecting.
2. Press `Tab` until the **Android** pane is highlighted.
3. Open the folder you want the files in (`Enter` to go in, `←` to go up). The folder that's open is the destination.
4. Press `c`, then `y` to confirm.

### Keys

| Key | Action |
| --- | --- |
| `↑` `↓` / `j` `k` | Move |
| `PgUp` `PgDn`, `g` `G` | Page up/down, jump to top/bottom |
| `Enter` / `→` | Open folder |
| `←` / `Backspace` | Go up a folder |
| `Space` | Select / unselect (in the Selected tray: remove) |
| `a` | Select all in the current folder (press again to unselect) |
| `x` | Clear the selection |
| `Tab` / `Shift+Tab` | Switch pane: Mac → Selected → Android |
| `c` / `F5` | Copy selected items into the open Android folder |
| `n` | New folder on the phone |
| `r` | Refresh both panes |
| `.` | Show / hide hidden files |
| `q` / `Esc` | Quit |

## Troubleshooting

**`No phone detected`**
USB debugging is off, the cable only charges, or the phone is locked. Run `adb devices` to check. "File transfer" mode alone does not count.

**`Phone found but not authorized`**
Unlock the phone and tap **Allow** on the USB debugging popup. If the popup never shows up: Developer options → **Revoke USB debugging authorizations**, then run:

```bash
adb kill-server && adb devices
```

and replug the cable.

**`adb not found`**
Run `brew install android-platform-tools`.

**`Several devices connected`**
Pick one with `-s <serial>` (the serials are listed by `adb devices`).

**`Can't open ~/Desktop: Operation not permitted`**
macOS is blocking Terminal from that folder. Allow it in **System Settings → Privacy & Security → Files and Folders** (or **Full Disk Access**) for your terminal app.

**`Lost contact with the phone`**
The cable came loose or the phone locked and dropped the connection. Replug, unlock, and press `r`.

**`quote>` prompt after pasting commands**
A pasted line contained an unmatched `'`. Press `Ctrl+C` and type the commands one at a time.

**"Terminal too small"**
Make the window at least 60 columns by 12 rows.

## Notes and limits

- Copies Mac → Android only.
- Files with the same name in the destination are overwritten (the confirm prompt reminds you).
- Some phone folders, such as `/sdcard/Android/data`, are off-limits to adb on newer Android versions.
- Progress is measured by checking the file size on the phone, so it updates about once a second.
- Close Android File Transfer, OpenMTP or similar apps if `adb` has trouble seeing the phone.

## How it works

droidcp is a single Python script using the standard library's `curses` module for the UI. It lists the phone's folders with `adb shell find` / `stat`, copies with `adb push`, and tracks progress by polling the size of the file on the phone while the push runs.
