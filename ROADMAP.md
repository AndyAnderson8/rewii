# Roadmap

Ideas for ReWii's future. Nothing here is promised or scheduled.

## ReWii Sync

A small app you open from the Homebrew Channel that keeps the Wii's channels in step with
the USB drive. ReWii writes a list of the channels it made, and Sync shows a plan
("Install 3, update 1, remove 2") and does it after one press of A. No more YAWMME for
ReWii's channels.

- Only touches the kinds of channels ReWii makes and your own Virtual Console and WiiWare
  games. Anything else, especially system titles, is refused.
- Written in C for the Wii (devkitPPC and libogc) and needs d2x cIOS.
- Tested in Dolphin first, then on a real Wii before any release.

## Cover art loading screen for Wii channels

The loader inside a channel (Configurable USB Loader) only reads full-colour PNGs, and its
start-up picture has a fixed 32 KB slot. A full-colour screen with a cover needs about
40 to 70 KB, so the style is hidden for now. Making it work means patching the loader to
read a bigger picture from elsewhere in memory, tested in Dolphin before a real Wii.

## Box art banners for GameCube channels

GameCube discs only carry a 96×32 picture, which looks poor on the Wii Menu. The channel
banner could show the game's GameTDB box art instead, on the tile and on the screen you
see after clicking it. This needs a new banner layout, and a bad banner can crash the Wii
Menu, so it gets a test build first.

## Cover art while a GameCube game starts

GameCube channels start Nintendont straight away, which shows its own screen. Showing the
cover there would mean changing Nintendont, so it needs looking into before it's planned.

## Folders in wad/

Sort the channel WADs into folders (Wii games, GameCube, Virtual Console, WiiWare). Only if
YAWMME can install from a folder inside wad/.

## A drive that's unplugged while ReWii is open

Each section would show "The drive was disconnected" in place of its old contents, and
read the drive again by itself when it's plugged back in.

## A NAND loader with known source

The small program that starts a channel has no known source or license. Replace it with
an open source one (Open Shop Channel's or FIX94's) once it has been tested on a real Wii.
