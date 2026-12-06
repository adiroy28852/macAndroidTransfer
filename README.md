# droidcp

A two-pane terminal file manager for copying files between a Mac and an Android phone over USB, in both directions.

Your Mac is on the left and the phone is on the right. Select files and folders on either side, open the folder you want them in on the other side, and press `c`. Mac files go to the folder open on the phone, and phone files go to the folder open on the Mac.

```
 droidcp   Mac  <->  Pixel 8 (R58N12ABCDE)
┌ Mac: ~/Movies ───────────────────────────┐┌ Android: /sdcard/DCIM/Camera ────────────┐
│  ..                                      ││  ..                                      │
│✓ Trip/                                   ││✓ IMG_2041.jpg                    3.4 MB  │
│✓ clip.mp4                       412.3 MB ││  IMG_2042.jpg                    3.1 MB  │
│  notes.txt                          2 KB ││✓ VID_0107.mp4                   88.0 MB  │
└──────────────────────────────────────────┘│                                          │
┌ Selected 4 (503.7 MB +1 dir)  2>phone 2>Mac│                                          │
│ Mac   ~/Movies/Trip/                     ││                                          │
│ Mac   ~/Movies/clip.mp4                  ││                                          │
│ Phone /sdcard/DCIM/Camera/IMG_2041.jpg   ││                                          │
│ Phone /sdcard/DCIM/Camera/VID_0107.mp4   ││                                          │
└──────────────────────────────────────────┘└──────────────────────────────────────────┘
 Space select  a all  x clear  Tab pane  Enter open  ← up  c COPY (to other side)  n mkdir  q quit
```

## Features

- Full-screen terminal UI (curses) with no extra Python packages to install
- Copies both ways: Mac → phone (`adb push`) and phone → Mac (`adb pull`), even in the same batch
- Select multiple files and folders on either side, including from different folders
- A "Selected" tray showing everything picked, where it came from, and its total size
- Browse both sides and create folders on either one
- Progress bar with speed and time remaining while copying
- Copied items are cleared from the tray; failed ones stay selected so you can retry
- Asks Android to index new media so it shows up in Gallery right away
- Files pulled to the Mac keep their original timestamps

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

Each selected item goes to the folder that's open on the **other** side.

**Mac → phone**
1. In the **Mac** pane, press `Space` on each file or folder you want. You can change folders and keep selecting.
2. Press `Tab` to the **Android** pane and open the destination folder (`Enter` to go in, `←` to go up).
3. Press `c`, then `y`.

**Phone → Mac**
1. In the **Android** pane, press `Space` on each file or folder you want.
2. Press `Tab` to the **Mac** pane and open the destination folder.
3. Press `c`, then `y`.

You can select on both sides and copy everything in one go. The confirm prompt shows how many items are going each way, and where.

### Keys

| Key | Action |
| --- | --- |
| `↑` `↓` / `j` `k` | Move |
| `PgUp` `PgDn`, `g` `G` | Page up/down, jump to top/bottom |
| `Enter` / `→` | Open folder |
| `←` / `Backspace` | Go up a folder |
| `Space` | Select / unselect, in either pane (in the Selected tray: remove) |
| `a` | Select all in the current folder (press again to unselect) |
| `x` | Clear the selection |
| `Tab` / `Shift+Tab` | Switch pane: Mac → Selected → Android |
| `c` / `F5` | Copy selected items to the folder open on the other side |
| `n` | New folder in the focused pane (Mac or phone) |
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

**`Can't open ~/Desktop: Operation not permitted`** (or a pull to the Mac fails with "Permission denied")
macOS is blocking Terminal from that folder. Allow it in **System Settings → Privacy & Security → Files and Folders** (or **Full Disk Access**) for your terminal app.

**`Lost contact with the phone`**
The cable came loose or the phone locked and dropped the connection. Replug, unlock, and press `r`.

**`quote>` prompt after pasting commands**
A pasted line contained an unmatched `'`. Press `Ctrl+C` and type the commands one at a time.

**"Terminal too small"**
Make the window at least 60 columns by 12 rows.

## Notes and limits

- Files with the same name in the destination are overwritten, in both directions (the confirm prompt reminds you).
- Some phone folders, such as `/sdcard/Android/data`, are off-limits to adb on newer Android versions.
- Progress is measured by checking the file size on the phone, so it updates about once a second.
- Close Android File Transfer, OpenMTP or similar apps if `adb` has trouble seeing the phone.

## How it works

droidcp is a single Python script using the standard library's `curses` module for the UI. It lists the phone's folders with `adb shell find` / `stat`, copies with `adb push` (to the phone) and `adb pull -a` (to the Mac), and tracks progress by polling the size of the destination file while the copy runs.
