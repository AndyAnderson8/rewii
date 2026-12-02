"""Step-by-step guides for the parts that happen on the Wii itself, after it has been
softmodded. ReWii prepares the files on the drive ("prepare" action), then the guide tells
the user exactly what to press. Content condensed from wii.hacks.guide, which also covers
the softmod itself (installing the Homebrew Channel, BootMii and the NAND backup) - that is
out of ReWii's scope.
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
    body: str                       # markdown
    prepare: str = ""               # action id the UI can run before the steps
    essential: bool = False
    link: str = ""


GUIDES: list[Guide] = [
    Guide(
        "start", "Start here: the ReWii setup",
        "The order to do things in once your Wii has the Homebrew Channel.",
        """\
ReWii takes over **after** the softmod. If your Wii doesn't have the Homebrew Channel yet,
follow https://wii.hacks.guide first - it also has you back up the Wii's memory (NAND) with
BootMii. **Keep that nand.bin and keys.bin somewhere safe** (not only on the SD card): it's
what undoes a brick.

Then everything lives on **one USB drive**:

1. **Drive → Use drive** – ReWii formats the drive if the Wii can't read it (that erases it!)
   and installs the apps the Wii needs: USB Loader GX, Nintendont, YAWMME, SaveGame
   Manager GX and the d2x cIOS installer, with the files it needs.
2. On the Wii: **install the d2x cIOS** (next guide) - needed to play games from USB.
3. **Games → Add games** – they go straight onto the drive, with their cover art.
4. Optional: **Games → Create channels** so games show up on the Wii Menu.

Plug the drive into the **back USB port closest to the edge of the Wii** (port 0).
Hard drives and SSDs are more reliable than flash sticks. 3.5" drives need their own power.
""", essential=True, link="https://wii.hacks.guide"),
    Guide(
        "cios", "Install the d2x cIOS (play games from USB)",
        "USB Loader GX and game channels need it.",
        """\
**Get the files:** setting up the drive already put the d2x cIOS installer and the four base
IOS files from Nintendo's servers on the drive. (The button below does it again if needed.)

On the Wii (original Wii / Family Edition / vWii):
1. Homebrew Channel → **d2x cIOS Installer**. Press A to continue.
2. Set: **cIOS d2x v11-beta3**, **base 56**, **slot 249**, revision 65535. Press A, then A to install.
3. Repeat with **base 57 → slot 250**, then **base 38 → slot 248**, then **base 58 → slot 251**.
4. Press B to exit when all four are done.

Wii mini uses the special *d2xl* installer: only **base 57 → slot 249**.
""", prepare="cios", essential=True, link="https://wii.hacks.guide/cios"),
    Guide(
        "install-wads", "Install channels and WADs (YAWMME)",
        "Put game channels, Virtual Console or WiiWare titles on the Wii Menu.",
        """\
**On the computer:** Games → *Create channels* (for game channels) or *Add games…* with WAD files (Virtual
Console, WiiWare). Both put the files in the drive's **wad/** folder. GameCube channels start
the game in Nintendont; if a GameCube game is moved, the drive check offers to rebuild its channel.

On the Wii:
1. Homebrew Channel → **YAWM ModMii Edition**. Choose **USB** as the source if asked.
2. It opens the **wad/** folder. Highlight a WAD, press **+** to mark it (mark several if you like).
3. Press **A** and choose **Install**. Wait until each one says *Success*.
4. Press HOME to exit. The new channels are on the Wii Menu.

Never install WADs meant for another region or for the Wii U (vWii) – ReWii warns you.
To remove a channel, use the Wii's own Data Management, or YAWMME's *Uninstall*.
""", link="https://wii.hacks.guide/yawmme"),
    Guide(
        "usbloadergx", "Play games with USB Loader GX",
        "The game launcher for Wii and GameCube games on your drive.",
        """\
1. Homebrew Channel → **USB Loader GX** (or its channel, if you installed one).
2. Your games appear with covers. Pick one and press **A** to start.
3. GameCube games run through **Nintendont** automatically; use a GameCube controller,
   or a Classic Controller / supported USB pad.
4. Cheats: choose them in ReWii's **Cheats** section, then in the game's settings in USB
   Loader GX turn on **Ocarina**.

If games don't show up: make sure the drive is in the right USB port and the cIOS is installed.
""", link="https://wii.hacks.guide/wii-loaders"),
    Guide(
        "saves", "Back up and restore game saves",
        "Copy saves between the Wii and your computer.",
        """\
**Wii saves** – use *SaveGame Manager GX* (installed when ReWii sets up the drive):
1. Homebrew Channel → **SaveGame Manager GX**.
2. **Backup**: pick saves → *Extract*. They go to the drive's **savegames/** folder.
3. On the computer: **Saves** → tick them → *Back up*.
4. **Restore**: Saves → *Restore…*, then in SaveGame Manager GX use *Install*.

**GameCube saves** (Nintendont): kept on the drive in **saves/** as memory card files.
ReWii backs these up directly – nothing to do on the Wii.
""", link="https://wiki.hacks.guide/wiki/Wii:Transferring_Game_Saves"),
    Guide(
        "online", "Play online again (Wiimmfi / WiiLink WFC)",
        "Nintendo's online service closed in 2014; these replacements bring it back.",
        """\
**Wiimmfi:** ReWii turns on Wiimmfi in USB Loader GX for you when it sets up the drive.
Start the game from USB Loader GX and use its online mode.

**WiiLink WFC:** install the **WiiLink WFC Patcher** app (Homebrew section) and run it from the
Homebrew Channel; it patches your installed games and channels.

For WiiConnect24 channels (Forecast, News, Check Mii Out…) see https://wiilink.ca.
""", link="https://wii.hacks.guide/nintendowfc"),
    Guide(
        "dump", "Rip your own discs (CleanRip)",
        "Make backups of Wii and GameCube discs you own.",
        """\
1. Homebrew Channel → **CleanRip**. Choose **USB**, FAT32, and *chunk size: max*.
2. Insert the disc, answer the questions, and let it dump (can take ~1 hour).
3. On the computer: Games → **Add games**, pick the *.part0.iso* – ReWii joins the parts and
   checks the dump.

GameCube discs can't be ripped on a Wii mini, Family Edition or Wii U.
""", prepare="cleanrip", link="https://wii.hacks.guide/dump-games"),
    Guide(
        "recovery", "If something goes wrong",
        "What to do if the Wii won't start normally.",
        """\
- Black screen after installing a channel: if you have **Priiloader**, hold RESET while
  turning the Wii on → Homebrew Channel → YAWMME → uninstall that WAD.
- A game won't start: check it isn't marked *damaged* in Games, and that the cIOS is
  installed (guide above).
- A real brick: restore the NAND backup you made while softmodding, with **BootMii** from
  the SD card - see https://wii.hacks.guide/bricks. Never restore another Wii's backup.
""", link="https://wii.hacks.guide/bricks"),
    Guide(
        "credits", "Credits",
        "The projects ReWii is built on. Thank you!",
        """ReWii uses these people's work. Each project is theirs, under its own licence
([third-party notices](https://github.com/AndyAnderson8/rewii/blob/main/NOTICE.md)).

**In the channels ReWii makes**
- **Configurable USB Loader** (cfg-loader) by oggzee and contributors. The loader each Wii
  game channel starts its game with. [github.com/jayfen7/cfg-loader](https://github.com/jayfen7/cfg-loader)
- **CRAP** (later WiiGSC) by WiiCrazy. ReWii's channel layout, its loader builds and the
  ticket and TMD templates come from it. [gamebrew.org/wiki/WiiGSC](https://gamebrew.org/wiki/WiiGSC)
- **NAND loader**, as included with CRAP. The small program that starts a channel. Its
  author isn't confirmed. [wiibrew.org/wiki/NANDLoader](https://wiibrew.org/wiki/NANDLoader)
- **USB Loader GX** by Dimok, blackb0x and contributors. The banner template for GameCube
  channels, and the loader ReWii sets the drive up for. [github.com/wiidev/usbloadergx](https://github.com/wiidev/usbloadergx)
- **Nintendont** by FIX94 and contributors. Plays GameCube games, and starts every
  GameCube channel. [github.com/FIX94/Nintendont](https://github.com/FIX94/Nintendont)

**Tools ReWii runs**
- **nod** by Luke Street (encounter). Converts RVZ, WIA and other disc images.
  [github.com/encounter/nod](https://github.com/encounter/nod)
- **libWiiPy** by NinjaCheetah. Reads and writes WADs, tickets and TMDs.
  [github.com/NinjaCheetah/libWiiPy](https://github.com/NinjaCheetah/libWiiPy)
- **d2x cIOS** by davebaol and contributors. The cIOS USB games need, installed with the
  apps ReWii puts on the drive. [github.com/davebaol/d2x-cios](https://github.com/davebaol/d2x-cios)

**Where ReWii gets things from**
- **Open Shop Channel**. Every homebrew app and the app list.
  [github.com/OpenShopChannel](https://github.com/OpenShopChannel)
- **GameTDB**. Cover art, game titles and details. [gametdb.com](https://www.gametdb.com)
- **RiiConnect24**. The cheat code database. [github.com/RiiConnect24](https://github.com/RiiConnect24)
- **Wii Hacks Guide**. The softmod guide everything here starts from, and the cIOS
  installer for the Wii mini. [github.com/hacks-guide/Guide_Wii](https://github.com/hacks-guide/Guide_Wii)

**What ReWii's formats are based on**
- **Riivolution** by AerialX. The mod format ReWii installs. [github.com/AerialX/rawksd](https://github.com/AerialX/rawksd)
- **Dolphin** by the Dolphin team. Save formats (data.bin, GameCube memory cards) and disc
  details. [github.com/dolphin-emu/dolphin](https://github.com/dolphin-emu/dolphin)
- **WiiBrew**. The Wii's file formats and title IDs. [wiibrew.org](https://wiibrew.org)
"""),
]


def get(gid: str) -> Guide:
    for g in GUIDES:
        if g.id == gid:
            return g
    raise UnknownGuide(gid)
