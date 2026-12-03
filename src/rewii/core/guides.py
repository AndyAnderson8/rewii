"""Step-by-step guides for the parts that happen on the Wii itself, after it has been
softmodded. ReWii prepares the files on the drive ("prepare" action), then the guide tells
the user exactly what to press. Content condensed from wii.hacks.guide, which also covers
the softmod itself (installing the Homebrew Channel, BootMii and the NAND backup) and the
d2x cIOS: those are prerequisites, out of ReWii's scope.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import ReWiiError


class UnknownGuide(ReWiiError, KeyError):
    """No guide has this id."""

    def __str__(self) -> str:
        return f"There is no guide called {self.args[0]!r}." if self.args else "There is no such guide."


@dataclass
class Guide:
    id: str
    title: str
    summary: str
    body: str  # markdown
    prepare: str = ""  # action id the UI can run before the steps
    essential: bool = False
    link: str = ""


GUIDES: list[Guide] = [
    Guide(
        "start",
        "Start here",
        "What to do once your Wii has the Homebrew Channel and cIOS.",
        """\
ReWii picks up after the softmod. If your Wii doesn't have the Homebrew Channel yet, follow
https://wii.hacks.guide first. That guide also has you back up the Wii's memory (NAND) with
BootMii. Keep nand.bin and keys.bin somewhere besides the SD card, because they're what gets
a bricked Wii working again. To play games from USB you also need the d2x cIOS, which the
same guide installs (https://wii.hacks.guide/cios).

1. Plug the USB drive into your computer, then go to **Drive** and press **Use drive**. If
   the Wii can't read the drive, ReWii asks to format it first, which erases it. Then it
   installs USB Loader GX, Nintendont, YAWMME and SaveGame Manager GX.
2. **Games → Add games** to put your games on the drive. Their cover art comes along.
3. To get games on the Wii Menu too, select them and press **Create channels**.

On the Wii, use the back USB port closest to the edge (port 0).
""",
        essential=True,
        link="https://wii.hacks.guide",
    ),
    Guide(
        "install-wads",
        "Install channels and WADs (YAWMME)",
        "Put game channels, Virtual Console or WiiWare titles on the Wii Menu.",
        """\
In ReWii, **Games → Create channels** makes channels for your games, and **Games → Add
games** also takes Virtual Console and WiiWare WADs. Both land in the drive's wad/ folder.

On the Wii:
1. Open **YAWM ModMii Edition** from the Homebrew Channel. Choose USB if it asks.
2. Highlight each WAD you want and press **+** to mark it.
3. Press **A**, choose **Install** and wait for *Success*.
4. Press HOME to exit.

The new channels show up on the Wii Menu. Stick to WADs for your own region, and never
install ones made for the Wii U (vWii). ReWii warns you about both. To remove a channel,
use the Wii's Data Management or YAWMME's *Uninstall*.

If you move a GameCube game later, its channel stops finding it. The drive check spots
this and has a button that rebuilds the channel.
""",
        link="https://wii.hacks.guide/yawmme",
    ),
    Guide(
        "usbloadergx",
        "Play games with USB Loader GX",
        "The game launcher for the Wii and GameCube games on your drive.",
        """\
1. Open **USB Loader GX** from the Homebrew Channel, or from its channel if you made one.
2. Pick a game and press **A**.

ReWii sets it to its Channel grid, which shows your games as channels with their banner
animations, like the Wii Menu. You can pick another layout in its settings.

GameCube games start through Nintendont on their own. Play them with a GameCube controller,
a Classic Controller or a supported USB gamepad.

Cheats are optional. Choose them in ReWii's **Cheats** section, then turn on **Ocarina** in
the game's settings in USB Loader GX.

If your games don't show up, check that the drive is in the right USB port and that the
cIOS is installed.
""",
        link="https://wii.hacks.guide/wii-loaders",
    ),
    Guide(
        "saves",
        "Back up and restore game saves",
        "Copy saves between the Wii and your computer.",
        """\
Wii saves go through SaveGame Manager GX, which ReWii puts on the drive.

To back them up:
1. On the Wii, open **SaveGame Manager GX**, pick your saves and choose *Extract*. They
   go to the drive's savegames/ folder.
2. In ReWii, go to **Saves**, check them and press *Back up*.

To put one back, press *Restore…* in **Saves**, then *Install* it in SaveGame Manager GX.

GameCube saves are Nintendont's memory card files in the drive's saves/ folder. ReWii backs
those up directly, so there's nothing to do on the Wii.
""",
        link="https://wiki.hacks.guide/wiki/Wii:Transferring_Game_Saves",
    ),
    Guide(
        "online",
        "Play online again (Wiimmfi / WiiLink WFC)",
        "Nintendo's online service closed in 2014. These bring it back.",
        """\
ReWii turns on Wiimmfi in USB Loader GX when it sets up the drive, so just start the game
from USB Loader GX and use its online mode.

For WiiLink WFC, install the WiiLink WFC Patcher app from **Homebrew** and run it from the
Homebrew Channel. It patches the games and channels you've installed.

WiiConnect24 channels like Forecast, News and Check Mii Out are covered at
https://wiilink.ca.
""",
        link="https://wii.hacks.guide/nintendowfc",
    ),
    Guide(
        "dump",
        "Rip your own discs (CleanRip)",
        "Make backups of Wii and GameCube discs you own.",
        """\
1. Open **CleanRip** from the Homebrew Channel. Choose USB, FAT32 and the largest chunk
   size.
2. Insert the disc and answer its questions. A dump can take about an hour.
3. In ReWii, **Games → Add games** and pick the *.part0.iso*. ReWii joins the parts and
   checks the dump.

A Wii mini, Family Edition or Wii U can't rip GameCube discs.
""",
        prepare="cleanrip",
        link="https://wii.hacks.guide/dump-games",
    ),
    Guide(
        "recovery",
        "If something goes wrong",
        "What to do if the Wii won't start normally.",
        """\
- **Black screen after installing a channel.** If you have Priiloader, hold RESET while
  turning the Wii on, then go Homebrew Channel → YAWMME and uninstall that WAD.
- **A game won't start.** Check that it isn't marked damaged in **Games** and that the d2x
  cIOS is installed (https://wii.hacks.guide/cios).
- **A real brick.** Restore the NAND backup you made while softmodding, using BootMii from
  the SD card (https://wii.hacks.guide/bricks). Never restore another Wii's backup.
""",
        link="https://wii.hacks.guide/bricks",
    ),
    Guide(
        "credits",
        "Credits",
        "The projects ReWii is built on. Thank you!",
        """ReWii uses these people's work. Each project is theirs, under its own license
([third-party notices](https://github.com/AndyAnderson8/rewii/blob/main/NOTICE.md)).

**In the channels ReWii makes**
- **Configurable USB Loader** (cfg-loader) by oggzee and contributors, version 55 beta 2. The
  loader each Wii game channel starts its game with. Its source code comes with every ReWii
  release. [github.com/jayfen7/cfg-loader](https://github.com/jayfen7/cfg-loader)
- **CRAP** (later WiiGSC) by WiiCrazy. ReWii's channel layout, its loader builds and the
  ticket and TMD templates come from it. [gamebrew.org/wiki/WiiGSC](https://gamebrew.org/wiki/WiiGSC)
- **NAND loader** by marcan, as included with CRAP. The small program that starts a channel.
  [wiibrew.org/wiki/NANDLoader](https://wiibrew.org/wiki/NANDLoader)
- **USB Loader GX** by Dimok, blackb0x and contributors. The banner template for GameCube
  channels, and the loader ReWii sets the drive up for. [github.com/wiidev/usbloadergx](https://github.com/wiidev/usbloadergx)
- **Nintendont** by FIX94 and contributors. Plays GameCube games, and starts every
  GameCube channel. [github.com/FIX94/Nintendont](https://github.com/FIX94/Nintendont)

**Tools ReWii runs**
- **nod** by Luke Street (encounter). Converts RVZ, WIA and other disc images.
  [github.com/encounter/nod](https://github.com/encounter/nod)
- **libWiiPy** by NinjaCheetah. Reads and writes WADs, tickets and TMDs.
  [github.com/NinjaCheetah/libWiiPy](https://github.com/NinjaCheetah/libWiiPy)

**Where ReWii gets things from**
- **Open Shop Channel**. Every homebrew app and the app list.
  [github.com/OpenShopChannel](https://github.com/OpenShopChannel)
- **GameTDB**. Cover art, game titles and details. [gametdb.com](https://www.gametdb.com)
- **RiiConnect24**. The cheat code database. [github.com/RiiConnect24](https://github.com/RiiConnect24)
- **Wii Hacks Guide**. The softmod guide everything here starts from.
  [github.com/hacks-guide/Guide_Wii](https://github.com/hacks-guide/Guide_Wii)

**What ReWii's formats are based on**
- **Riivolution** by AerialX. The mod format ReWii installs. [github.com/AerialX/rawksd](https://github.com/AerialX/rawksd)
- **Dolphin** by the Dolphin team. Save formats (data.bin, GameCube memory cards) and disc
  details. [github.com/dolphin-emu/dolphin](https://github.com/dolphin-emu/dolphin)
- **WiiBrew**. The Wii's file formats and title IDs. [wiibrew.org](https://wiibrew.org)
""",
    ),
]


def get(gid: str) -> Guide:
    for g in GUIDES:
        if g.id == gid:
            return g
    raise UnknownGuide(gid)
