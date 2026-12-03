# ReWii Sync

A Wii homebrew app that installs the channel WADs ReWii puts in the USB drive's `wad/`
folder, so YAWMME isn't needed for them.

It shows a plan first (what is new, what changed, what is already on the Wii) and installs
after one press of A. It only installs ordinary channels (title type `00010001`: game
channels, Virtual Console, WiiWare). System titles such as the Wii Menu and IOS are always
refused. This version never removes anything.

Needs d2x cIOS in slot 249, like ReWii's channels. With no USB drive it reads `wad/` on
the SD card instead.

## Building

With Docker, from this folder:

```
docker run --rm -u $(id -u):$(id -g) -v $PWD:/src -w /src devkitpro/devkitppc:latest make
```

That makes `boot.dol`. Put it with `apps/ReWiiSync/meta.xml` in `apps/ReWiiSync/` on the
USB drive.

## Testing in Dolphin

Dolphin has no USB drives and no cIOS, so Sync notices it's in Dolphin (it has a
`/dev/dolphin` device) and carries on without cIOS, reading `wad/` from the virtual SD card.
Copy WADs into Dolphin's SD image with mtools (`mcopy -i WiiSD.raw X.wad ::/wad/`) and boot
`boot.dol`.

Dolphin checks title signatures the way an unmodified Wii does, so the install itself
always fails there with error -2011. That is expected: ReWii's channels are fakesigned, and
d2x cIOS is what lets a real Wii install them.

## Status

Tested in Dolphin: the plan (install, update, already installed, system title refused),
leaving without changes, and the refused install. Installing still has to be tested on a
real Wii. Don't use it until it has been.

## Pictures and fonts

`source/assets.c` and `apps/ReWiiSync/icon.png` are made by `tools/mkassets.py` from
ReWii's logo (`packaging/icon.png`) and DejaVu Sans, whose Bitstream Vera license allows
embedding it. Run it again after changing either, and commit what it writes.
