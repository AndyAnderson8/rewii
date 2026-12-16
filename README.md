<p align="center"><img src="packaging/icon.png" width="128" alt="ReWii icon"></p>

# ReWii

**ReWii** is an all-in-one terminal toolkit for softmodded Wiis. Everything you do on the computer side once your Wii has the Homebrew Channel and the d2x cIOS ([wii.hacks.guide](https://wii.hacks.guide) covers both):

- **Games**: add Wii and GameCube games (ISO, WBFS, CISO, RVZ, WIA, NKit, CleanRip dumps) straight onto the drive in the right layout, with cover art; each new game is checked for damage.
- **Channels**: put any Wii or GameCube game on the Wii Menu, right from the Games list. When you create it, pick the loading screen it shows while the game starts (**cover art and title**, **Loader default**, the start-up screen of the loader each channel carries, or plain **black**). ReWii remembers your pick, and creating a channel again replaces the old one. GameCube channels start the game in Nintendont and show their box art on the Wii Menu.
- **WADs**: add Virtual Console, WiiWare and other channel WADs to the drive for YAWMME; ReWii inspects each one and blocks dangerous ones (another console's system files).
- **Saves**: back up Wii and GameCube saves into a folder you choose (every version kept) and restore them.
- **Cheats** and **Mods**: pick Ocarina/Gecko cheat codes per game, and add Riivolution mods.
- **Homebrew**: browse, install and update the Open Shop Channel's apps, and ReWii Sync.
- **Drive**: format the USB drive as FAT32 at any size (Windows can't format drives over 32 GB as FAT32), set up the apps the Wii needs, and find and fix problems.
- **Backup/Restore**: copy the whole drive to a folder you choose, and restore it.
- **Guides**: step-by-step help for what's done on the Wii itself: installing channels, playing games and online, saves, ripping discs.

Softmodding the Wii itself (installing the Homebrew Channel, BootMii and backing up its NAND) is out of scope: follow [wii.hacks.guide](https://wii.hacks.guide) first, and keep the NAND backup it has you make.

## The ReWii way: one USB drive

Everything lives on one FAT32 USB drive; no SD card needed. Plug it into the Wii's **back USB port closest to the edge**.

```
apps/                       homebrew (e.g., USB Loader GX, Nintendont and YAWMME)
wbfs/Title [ID]/ID.wbfs     Wii games (split into .wbf1… over 4 GB)
games/Title [ID]/game.iso   GameCube games (+ disc2.iso)
txtcodes/  codes/           cheats
savegames/  saves/          Wii saves / Nintendont memory cards
wad/                        WADs waiting to be installed with YAWMME
```

An SD card is only needed for BootMii (NAND restore) and the Wii Menu's own Data Management.

## Getting it

Download the file for your computer from the [latest release](https://github.com/AndyAnderson8/rewii/releases) and run it. There's nothing to install. Releases are listed in [CHANGELOG.md](CHANGELOG.md); how branches and releases work is in [CONTRIBUTING.md](CONTRIBUTING.md).

| OS | File |
|---|---|
| Windows | `rewii-windows-x86_64.exe` (double-click) |
| macOS (Apple Silicon / Intel) | `rewii-macos-arm64` / `rewii-macos-x86_64`. The first time, right-click → Open, or run `xattr -d com.apple.quarantine rewii-macos-*` |
| Linux | `rewii-linux-x86_64` (`chmod +x`, then run it in a terminal) |

It runs in a terminal window and works with the mouse or keyboard.

### From source

```
uv sync
uv run rewii                # the app
uv run rewii --help         # scriptable commands (games, channel, verify, health, setup, drives and more)
uv run pytest               # tests (hermetic: no network, nothing written outside temp folders)
uv run ruff check src tests && uv run mypy src/rewii
uv run pyinstaller packaging/rewii.spec   # build the single-file app
dist/rewii selftest         # check the built app: bundled files, libraries, building channels
```

The version number is written in one place, `pyproject.toml`; a release tag `vX.Y.Z` must match it (CI checks).

## Where things are kept

- **Games, channels and apps**: on the Wii's USB drive only (channels wait in `wad/` for YAWMME). ReWii notes which channel ID each game's channel got in `rewii/channel-ids.json` on the drive.
- **ReWii's notes on the drive** (`rewii/`): `history.log` lists what ReWii did to the drive and when, with the ReWii version (plain text, about 256 KB at most); `drive.json` says which version set the drive up and last used it. Handy when something on the drive needs explaining.
- **Backups** (drive, saves): wherever you choose each time you back something up.
- **Settings and log** (`rewii.log`: what ReWii did and the details of every error, kept to a few MB): the per-OS config folder (`%APPDATA%\ReWii`, `~/Library/Application Support/ReWii`, `~/.config/ReWii`).
- **Downloads cache** (covers, app zips, title database, tools): the per-OS cache folder.
- Set `REWII_CONFIG_DIR` / `REWII_CACHE_DIR` to keep settings or the cache somewhere else (a portable copy on a USB stick, for example).

## Safety

- Nothing is written to a drive without asking first. Formatting requires typing `ERASE`, and system disks are never offered.
- WADs that can brick a Wii (another region's or console's System Menu or IOS, boot2) are blocked.
- Channels are never made for games known to brick the Wii Menu (Mario Party 9, A Boy and His Blob).

## Notes on game channels

ReWii's channels carry their own copy of Configurable USB Loader in "direct start" mode (as CRAP/make_wad.py did), so they need nothing installed except the d2x cIOS. They boot the game straight from `wbfs/` on the USB drive. The loader was written for Hermes' cIOS 222, which reports a good USB read differently than d2x, so ReWii patches that one check in its USB driver (both the read and the write) for d2x.

- **Loader default** style: Configurable USB Loader's own start-up screen, untouched (what CRAP and WiiGSC channels show).
- **Black** style: the loader is started with `intro=0`, so the screen stays black until the game starts.
- **Cover art and title** style: the game's cover with its title, publisher and year, in the middle of the screen. The loader only reads full-colour pictures, and one with a cover doesn't fit in the 32 KB slot of its own start-up picture, so the picture gets a section of its own in the loader, in memory the loader never uses. The loader stretches its picture over the whole screen, so the section holds a 16:9 copy as well, squeezed into the middle, and a few instructions of ReWii's pick the copy that matches the Wii's TV setting. The loader is started with `intro=0` as for Black, so it prints nothing over the picture except errors, and the return that setting causes before the picture is drawn is taken out.

**GameCube channels** contain their own copy of Nintendont (v6.509 or newer, taken from the Open Shop Channel). It's started with an autoboot config pointing at the game's folder on the USB drive, and with AHB access in the channel's TMD. The channel banner is built from USB Loader GX's GameCube banner template. The Wii Menu tile is the game's case and disc in 3D, made from GameTDB's full cover and disc art. The Wii Menu can only move, stretch and shade flat pictures, so the case's front is drawn as narrow strips, each as tall as that part looks from the front, which gives it its perspective. The tile is kept under the size the Wii Menu can load (about 92 KB, like Nintendo's own) and its animation under the length it plays. The box art also fills the picture above the title. Without box art, both show the disc's own small banner picture. The title, publisher, year and description from GameTDB fill the template's text. Your `nincfg.bin` settings (e.g., video mode and memory card size) are carried over.

The loading screen is Nintendont's own background picture, swapped in the channel's copy of Nintendont. A picture that fits goes in the old one's place, so nothing else in Nintendont moves. A bigger one gets a section of its own in memory Nintendont hasn't used yet when it reads the picture, and the one place Nintendont loads its address from is pointed there. On a 16:9 TV Nintendont draws the picture squeezed into the middle itself, and the bars at the sides take the picture's background colour.

- **Cover art and title** style: the same picture a Wii channel shows. Nintendont prints its progress over its background (three lines at the top left and messages in the middle). Those lines are black and aren't drawn on this style; its errors are maroon and are drawn white.
- **Black** style: black, with Nintendont's lines hidden the same way.
- **Loader default** style: Nintendont's light grey with its lines as they are, and the box art, title and details in a band along the bottom, below them. Without box art, Nintendont's screen stays as it is.

- Make the channel for disc 1; Nintendont switches to `disc2.iso` itself.
- The channel points at the game's folder on the drive. If the game is renamed or moved, ReWii rebuilds the channel for you (same channel ID), and you reinstall it with YAWMME.

## License

ReWii is free software under the **GNU GPL v3 or later** (see [LICENSE](LICENSE)). Bundled third-party files keep their own licenses (see [NOTICE.md](NOTICE.md)). The source code of the bundled GPL loader (Configurable USB Loader) is attached to every release.

## Credits

ReWii builds on the work of the Wii homebrew community: wii.hacks.guide, GameTDB, the Open Shop Channel, libWiiPy, nod, USB Loader GX, Configurable USB Loader, Nintendont, and many more. See [NOTICE.md](NOTICE.md).
