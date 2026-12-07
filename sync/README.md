# ReWii Sync

A Wii homebrew app for the parts of ReWii that need the Wii itself. It looks like ReWii
(sections as tabs in the title bar, a grouped table, key hints along the bottom) and works
with the Wii Remote pointer or the D-pad.

Choices are made in ReWii on the computer. Sync makes the Wii match the drive.

**Channels** lists the channels, grouped as in ReWii's Games list (Wii games, GameCube
games, WiiWare, Virtual Console, channels for games not on the drive, other channels),
with each one's status. One press of **Sync** then:

- installs every channel WAD in the drive's `wad/` folder that isn't on the Wii, and
  updates older copies;
- removes channels ReWii made whose game and WAD are both gone from the drive (the game
  was deleted in ReWii), after listing them and asking. Their saves stay, as with the Wii
  Menu's own erase.

It knows which channels ReWii made from `rewii/channel-ids.json`, and which games are on
the drive from the folders in `wbfs/` and `games/`. A WAD deleted from the drive after
installing is no reason to remove a channel, and Sync never removes Virtual Console,
WiiWare or other channels. System titles such as the Wii Menu and IOS are never installed
or removed, and the Homebrew Channel and Sync itself are never removed. Sync only removes
anything when it could read all of `wbfs/`, `games/`, `wad/` and `channel-ids.json`; if one
of them is unreadable or damaged, a sync installs but removes nothing. Selecting a channel
says why it has its status.

**Saves** lists the Wii's saves and their backups. Every press of Sync also backs up the
saves that changed, to `savegames/<title ID>/` on the drive (SaveGame Manager GX's
"extract" layout, which ReWii reads). Selecting a save puts its backup back on the Wii,
after asking. The save it replaces is kept in `rewii/replaced-saves/` on the drive, and if
putting the backup back fails, the old save goes back. A backup is written beside the old
one and swapped in only once it's complete, so a failed backup leaves the last good one. A
game has to have been played once before its save can go back. Only the saves of games and
channels are touched, never the Wii Menu's or other system saves.

**Wii** shows the region, Wii Menu version, whether d2x cIOS works, free space in blocks and
how many channels are installed. Sync saves the same details and the list of installed
channels to `rewii/wii.json` on the drive whenever it starts or changes something, so
ReWii can show what's on the Wii. Free space also shows on the Channels page, and Sync
warns before a sync that won't fit.

Installing needs d2x cIOS in slot 249, like ReWii's channels. Without it Sync can still
remove channels. With no USB drive it reads the SD card instead, and with neither it says so
and offers to try again.

Sync starts d2x cIOS first, and the cIOS's own USB 2.0 module then has the drive, so libogc's
USB driver can't see it. Sync reads the drive through the cIOS instead (`source/usb.c`, adapted
from USB Loader GX), as USB loaders do, and uses libogc's driver only when the cIOS isn't
there.

**Its own channel.** ReWii puts Sync on the drive when it sets the drive up: the app in
`apps/ReWiiSync/` for the Homebrew Channel, and Sync's channel (RWSY) next to it as
`apps/ReWiiSync/channel.wad`. That WAD stays out of `wad/` so a sync never adds it without
asking. Opened from the Homebrew Channel, Sync offers to add its channel to the Wii Menu
(Add, Not now, or Don't ask again, which is saved in `rewii/sync.json` on the drive), and
to update it when the drive's copy is newer. The Wii page shows the channel's state and
has a button for the same. Leaving Sync goes back to where it was started from: the
Homebrew Channel, or the Wii Menu.

## Building

With Docker, from this folder:

```
docker run --rm -u $(id -u):$(id -g) -v $PWD:/src -w /src devkitpro/devkitppc:latest make
```

That makes `boot.dol`. Put it with `apps/ReWiiSync/meta.xml` and `icon.png` in
`apps/ReWiiSync/` on the USB drive. ReWii's CI builds it the same way and bundles the
three files in ReWii (`src/rewii/assets/sync/`), which puts them on drives it sets up and
builds the channel from them. To try that from a checkout, copy the three files there.

## Checking the code

Before committing, run from the repo root:

```
sync/tools/lint.sh --fix
```

It formats the C code with clang-format (style in `.clang-format`), then checks it with
GCC's stricter warnings and static analyser (`-fanalyzer`), clang-tidy (checks in
`.clang-tidy`) and cppcheck, each as an error. It runs in the devkitPPC Docker image and
gets the clang tools through uv, at fixed versions. CI runs it without `--fix`, and builds
with `make WERROR=1`.

`source/parse.c` reads the files ReWii writes on the drive (`channel-ids.json`,
`sync.json`, game folder and WAD names), which anyone can edit. It doesn't depend on the
Wii, so `tests/test_sync_parse.py` (in ReWii's tests) builds it with `tests/parse_test.c`
on the computer, with AddressSanitizer and UBSan, and checks it with ordinary, damaged and
cut-off input.

## Testing in Dolphin

Dolphin has no USB drives or cIOS, so Sync reads `wad/` from the SD card and can't
install, as on any Wii without d2x. Put WADs in Dolphin's SD image with mtools
(`mcopy -i WiiSD.raw X.wad ::/wad/`) and boot `boot.dol`.

## Status

Tested in Dolphin: grouping, statuses, the pointer and D-pad, syncing a removal (the
channel's contents go and its save stays), backing up a save and putting it back, the Wii
page and `rewii/wii.json`, the channel on the Wii Menu (its tile shows and animates, and
it starts), the offers to add and update the channel, and "Don't ask again". Reading the
drive through the cIOS, installing, and the banner and music (Dolphin's Wii Menu takes no
input, so the tile can't be opened there) still have to be tested on a real Wii. Don't use
it until they have been.

## Pictures and fonts

`source/assets.c` and `apps/ReWiiSync/icon.png` are made by `tools/mkassets.py` from
ReWii's logo (`packaging/icon.png`) and DejaVu Sans, whose Bitstream Vera license allows
embedding it. Run it again after changing either, and commit what it writes.

The channel's banner (`src/rewii/assets/sync/banner.bnr`: the Wii Menu tile, the banner
and its music) is made by `tools/mkbanner.py` from the same logo and font. The music is
written in the script too, so everything in it is original. From the repo root:

```
PYTHONPATH=src uv run --with numpy python sync/tools/mkbanner.py
```

It also writes previews to `/tmp/rewii-banner` (the tile, the banner and the music as a WAV).
Commit the new `banner.bnr`.
