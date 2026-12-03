# Roadmap

Ideas for ReWii's future. Nothing here is promised or scheduled.

## ReWii Sync

A Wii app for the parts of ReWii that need the Wii itself. ReWii on the PC manages the
drive; Sync manages what's inside the Wii, which a PC can't reach. Cheats, mods, homebrew
and GameCube saves already work from the drive, so Sync leaves them to ReWii.

It looks like a small ReWii (sections as tabs, a grouped table, hints along the bottom)
and works with the Wii Remote's pointer as well as the D-pad. Choices are made in ReWii;
Sync makes the Wii match the drive and says what it does.

1. **Channels** (replaces YAWMME). The drive's channels grouped like ReWii's Games list,
   and one Sync button: install new channels, update older ones, and remove channels
   ReWii made for games deleted from the drive. Never the Homebrew Channel, Sync or
   channels ReWii didn't make. Done in PR #62.
2. **Wii.** Region, Wii Menu version, whether d2x cIOS works, and free blocks (also on
   the Channels page, with a warning before a sync that won't fit). Sync writes this to
   `rewii/wii.json`, and ReWii shows it on the Drive page and marks channels "on the
   Wii", so it's clear which WADs are safe to delete. Done in PR #62.
3. **Saves** (replaces SaveGame Manager GX). Every sync also backs up the Wii's saves to
   the drive in the format ReWii reads. Putting one back is the one choice, kept on its
   own page. Done in PR #62.
4. **A channel of its own**, with an animated tile and banner and a short music loop,
   tested on Dolphin's Wii Menu first. ReWii puts Sync on the drive during setup. Opened
   from the Homebrew Channel, Sync offers to add itself to the Wii Menu (Add, Not now,
   Don't ask again, saved on the drive) and to update its channel when the drive has a
   newer one; the Wii page keeps an "Add Sync to the Wii Menu" button. The channel, the
   setup step and the offers are done in PR #62; the animated banner and music are next.

Out of scope: launching games or mods (that's a loader's job), and managing files on the
drive (ReWii on the PC does that). Written in C (devkitPPC and libogc), needs d2x cIOS to
install, tested in Dolphin and then on a real Wii before any release.

## Cheats turned on for you

ReWii writes the cheat file, but you still turn cheats on yourself in USB Loader GX. ReWii
could set that in USB Loader GX's per-game settings on the drive when you pick cheats, and
start a game's channel with cheats on (the loader takes settings when the channel starts,
as it does `ios=249`; to be checked in its source first).

## Mods without the game disc

Riivolution plays mods from the game disc only. ReWii could instead build a modded copy of
a game on the PC that any USB loader shows as its own game. Mods that swap files would
work; mods that patch code the game loads later might not, so ReWii would check each mod
and say when it can't. Needs a look at popular mods before it's planned.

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
