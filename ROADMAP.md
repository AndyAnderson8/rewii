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

## Folders in wad/

Sort the channel WADs into folders (Wii games, GameCube, Virtual Console, WiiWare). Only if
YAWMME can install from a folder inside wad/.

## A drive that's unplugged while ReWii is open

Each section would show "The drive was disconnected" in place of its old contents, and
read the drive again by itself when it's plugged back in.

## A NAND loader with known source

The small program that starts a channel has no known source or license. Replace it with
an open source one (Open Shop Channel's or FIX94's) once it has been tested on a real Wii.
