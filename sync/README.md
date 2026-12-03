# ReWii Sync

A Wii homebrew app that installs the channel WADs ReWii puts in the USB drive's `wad/`
folder, so YAWMME isn't needed for them.

It shows a plan first (what is new, what changed, what is already on the Wii) and installs
after one press of A. It only installs ordinary channels (title type `00010001`: game
channels, Virtual Console, WiiWare). System titles such as the Wii Menu and IOS are always
refused. This version never removes anything.

Needs d2x cIOS in slot 249, like ReWii's channels.

## Building

With Docker, from this folder:

```
docker run --rm -u $(id -u):$(id -g) -v $PWD:/src -w /src devkitpro/devkitppc:latest make
```

That makes `boot.dol`. Put it with `apps/ReWiiSync/meta.xml` in `apps/ReWiiSync/` on the
USB drive.

## Status

Not yet tested in Dolphin or on a real Wii. Don't use it until it has been.
