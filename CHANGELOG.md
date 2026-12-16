# Changelog

All notable changes to ReWii. Versions follow [Semantic Versioning](https://semver.org/);
while the version is 0.x, releases are marked as pre-releases.

## [Unreleased]

### Added
- GameCube channels show the game's box art on the Wii Menu. The tile is the game's case
  in 3D, made from its full cover, swaying gently. Every few seconds it turns to its spine
  and the game's disc turns in and spins, then the case comes back. The screen you see
  after clicking the tile shows the box art too, and the tile no longer fades to a
  "homebrew" logo.
- GameCube channels get a loading screen too. "Cover art and title" is the very picture a
  Wii channel shows, with none of Nintendont's progress lines over it (its errors still
  show, in white). Black is black, also without the lines. Loader default keeps
  Nintendont's light grey and its lines, with the box art, title and details in a band
  along the bottom. Create channels offers the styles and a preview for GameCube games
  as well.
- ReWii Sync (in `sync/`), a Wii app that makes the Wii's channels match the drive with
  one button: it installs and updates the drive's channel WADs and removes channels ReWii
  made for games deleted from the drive. Each sync also backs up the Wii's saves to the
  drive's `savegames/` folder, and a save can be put back from the Saves page. It saves
  the Wii's details to `rewii/wii.json` too. On a Wii set to 16:9 it uses the whole
  width of the TV without stretching. Not released yet: it still has to be tested on a real Wii.
- Setting up a drive puts ReWii Sync on it, with Sync's own channel. Opened from the
  Homebrew Channel, Sync offers to add that channel to the Wii Menu, and to update it
  later (also when the Wii's copy is just different from the drive's). It won't install a
  channel WAD that was made for a different Sync than the one on the drive, and says to
  open ReWii, which remakes it. The channel has an animated tile and banner in ReWii's colours and a short music
  loop. The drive check notices when Sync is missing or older than ReWii's copy, or its
  channel on the drive is out of date. Homebrew lists Sync with the core apps, to
  install, update or uninstall like the others.
- When Sync has run, Games marks channels it saw on the Wii as "on the Wii" and counts
  the WADs that are safe to delete (the Wii has exactly what's in them), and Drive shows the Wii's menu version, cIOS and
  free space.

### Fixed
- Wii channels stopped with "Custom IOS 222 could not be loaded" on a Wii set up with
  today's guide. The loader in them now always uses d2x cIOS in slot 249.
- Wii channels then stopped with "Invalid partition: 'FAT1'". The loader's USB driver
  counted every read from d2x cIOS as failed, because d2x reports a good read
  differently than the cIOS the loader was written for. ReWii now fixes that check in the
  loader of each channel.
- Homebrew's "Core apps" filter was missing when the Open Shop Channel couldn't be reached.
- Wii channels with the "Cover art and title" loading screen showed black and white
  stripes on a real Wii. The loader inside a channel can't read palette PNGs, which is
  what ReWii put in it. The cover screen is now full colour, with the cover's real
  colours, and too big for the loader's own picture slot, so ReWii gives it a place of its
  own in the loader. "Loader default" is the default until it's been tried on a Wii.
- The "Black" style had the same flaw in its backgrounds. They are full colour now.
- On a Wii set to 16:9, the cover loading screen was stretched sideways. A channel now
  carries a 16:9 copy as well, and the loader picks the one that matches the Wii's
  setting, so the cover keeps its shape on any TV.
- The loader printed its version and IOS in the corner of the cover loading screen. It
  now prints nothing over it except errors, and the cover and title sit in the middle of
  the screen.

### Changed
- When the drive check finds nothing, "Everything looks good" shows in the box where
  problems are listed, not on its own above it.
- In Create channels the dropdown is "Loading screen style", and "Original" is now called
  "Loader default", the start-up screen of the loader the channel carries.

## [0.2.0] - 2026-12-02

ReWii is now a tool for the Wii's USB drive only, and nearly every screen was reworked
to be simpler. Everything below is compared with 0.1.0.

### Added
- ReWii updates itself: Settings → "Check for updates" and "Update now" download the new
  version for your computer, check it against the release's checksums and replace the
  app (restart to use it). At start ReWii says when a new version is out; a release marked
  urgent (a serious fix) is shown in a dialog that offers to update right away.
- Copying, converting and downloading run in a banner at the bottom of the window with a
  Cancel button, so you can keep looking around meanwhile (one job at a time). Adding
  games shows "2 of 5"; cancelling keeps the games already added and says what wasn't.
- New games are checked for damage right after they're added; a damaged one shows in
  yellow. Their cover art is downloaded automatically, and the drive check offers to get
  any that are missing.
- Cheats and Mods have their own sections: the games on the drive with whether their
  cheats are on (double-click to choose them), and Riivolution mods (add, or check and
  remove). Adding a mod that is already there updates it.
- Click a column header to sort any list by it (again to reverse); sizes sort as sizes.
- The apps a ReWii drive uses ("core" apps) are listed first, under their own heading, in
  Homebrew and in the app checklist, which also says which apps are already on the drive and
  checks only the missing core ones. A "Core apps" category lists just them.
- ReWii keeps a plain-text history of what it did to a drive in `rewii/history.log` on the
  drive (with the version and time), notes in `rewii/drive.json` which version set the drive
  up and last used it, and its own log on the computer is kept to a few MB.
- ReWii has an icon, and names its window "ReWii".

### Changed
- Channels use Configurable USB Loader v55, oggzee's own release build, and every release
  includes its source code (and its DIP plugin's). NOTICE.md names the exact versions ReWii
  ships and what is still unverified.
- New tagline: "ReWii, the all-in-one terminal toolkit for softmodded Wiis" (README, `rewii --help`).
- Games and channels go straight onto the drive: "Add games…" takes Wii and GameCube
  games and channel WADs together, converts what needs converting and copies them there.
  "Create channels" builds channels into the drive's wad/ folder, and the list shows each
  game's channel. ReWii keeps no copy of your games on the computer, so keep your originals.
- Lists work like a file explorer: check rows with their checkboxes (the one in the header
  checks all), double-click a row (or press Enter) for its details, and the buttons act on
  the checked rows. The number checked is shown once, at the end of the button row.
- Drive has just "Use drive" and "Rescan"; newly plugged-in drives show up by themselves.
  Using a drive the Wii can't read offers to format it, and a drive without the Wii's apps
  offers a checklist of them. The drive check runs by itself, lists problems worst first,
  and each problem has its own button that says what it does.
- Homebrew has two tabs, "Installed on the drive" and "Browse all apps", and Install /
  Update / Uninstall / Update all for the checked apps; it always shows what will happen
  first.
- Saves: check saves and "Back up" into a folder you choose (the same folder keeps every
  version), "Restore…" from such a folder, or "Export .gci" from memory cards. A game's
  details link to its saves.
- "Backups" is now "Backup/Restore": back the drive up into a folder you choose (again into the
  same folder only copies what changed) and restore it. Every file's checksum is stored,
  a restore reads back what it wrote, and free space is checked before a backup starts.
- Settings is a short list: channel launch screen, cover language, shrinking games, console
  and region.
- The file picker is a list like the rest of ReWii, takes a typed or pasted path, and
  starts in the folder you last picked from.
- Guides are their own section and start after the softmod (wii.hacks.guide covers that);
  a guide that needs files on the drive has a "Get the files" button.
- The essential apps are USB Loader GX, Nintendont, YAWMME and SaveGame Manager GX;
  WiiXplorer, CleanRip and the WiiLink apps are optional.
- The d2x cIOS is now a prerequisite, like the softmod (wii.hacks.guide covers it): ReWii no
  longer puts the cIOS installer or its files on the drive, and the cIOS guide is gone.
- WiiWare and Virtual Console WADs no longer get a "not properly signed" warning (that is
  normal for them); a WAD's details say how it is signed.
- The title bar shows the version and the drive ("ReWii (v0.2.0) - Drive E:\"); the version and
  drive are dimmed. The window is named "ReWii".
- Moving through the sidebar with the arrow keys shows each section right away; Enter or a
  click moves into it.
- The sidebar's current section stays highlighted the same way when you move into it (it
  flashed bright on a click, then dimmed).
- Sections that work on the drive (Games, Saves, Cheats, Mods, Homebrew, Backup/Restore)
  show "No drive chosen yet" with a Choose drive button until one is chosen, and are dimmed in
  the sidebar meanwhile.
- ReWii opens on Drive. The first start has one window that says what ReWii needs (a
  softmodded Wii with the Homebrew Channel and the d2x cIOS, with a link to wii.hacks.guide)
  and asks for your console, its region and your USB drive, then carries on as if Use drive
  was pressed (format and set-up offers). The Home section is gone.
- Settings' Save button is under the settings; the version reads "Current version: v0.2.0".
- Guides has a Credits page naming the projects ReWii uses, each with its authors and link.
- Every list starts sorted by its first column (drive, title, game, mod, app), with the arrow
  showing; ties keep a sensible order. Games are grouped under headings (Wii games, GameCube
  games, WiiWare, Virtual Console and other channels waiting in wad/) instead of a Type
  column, and Homebrew lists the core apps first under their own heading. Sorting sorts
  within each group, and the keyboard cursor steps over the headings.
- When ReWii sets up a drive, USB Loader GX opens in its Channel grid, which shows games
  as channels with their banner animations like the Wii Menu (a layout you already chose is
  kept).
- Cheats also come from the Internet Archive's copy of GeckoCodes.org (what USB Loader GX
  uses) when codes.rc24.xyz can't be reached.
- Changes made to the drive outside ReWii (e.g., files copied, renamed or deleted in
  Explorer or Finder) show up by themselves: the section on screen is read again a moment
  after the drive changes. ReWii looks every few seconds, only while its window is in front,
  and without keeping anything on the drive open, so it can still be ejected safely.
- After a drive is chosen, Games, Saves, Cheats, Mods and Homebrew are read in the
  background, so switching to them shows them at once; they're only read again when the
  drive has changed since.
- The drive list shows the drive in use first (marked "in use"), then drives that already
  have Wii folders, then the rest.
- Uninstalling a core app (USB Loader GX, Nintendont, YAWMME, SaveGame Manager GX) asks
  first, saying what stops working without it.
- Group headings in lists (e.g., Wii games and Core apps) have their own checkbox, which
  selects everything under them, with a blank row (never highlighted) between groups, and a quiet grey style.
- The drive check uses three levels, each with one meaning: Error (the Wii can't use the
  drive), Warning (something on it won't work, like a game or a missing core app) and Info
  (works, but good to know). Their icons are the same width.
- Homebrew lists softmod tools (e.g., cIOS installers, SysCheck, Priiloader and NAND
  dumpers) in their own group, so it's clear they aren't needed day to day. Priiloader is no longer
  offered when setting up a drive (the softmod guide installs it).
- Text says "USB drive" where it first mentions the Wii's drive, and "check" and "select"
  in lists.
- The guides are rewritten to read more naturally: steps only for what you do, extra
  notes after them, and fewer colons throughout the app's text. The flash-stick note
  ("a hard drive or SSD is faster") is gone; the Wii's USB 2.0 port is the limit either way.
- List group headings are drawn as their own band and the stripes start again under each
  one. Games' Channel column says "ready" for a channel waiting to be installed.
- A guide that needs an app on the drive (CleanRip) shows it in a banner at the top, with an
  "Install CleanRip" button.
- The channel loading screen is picked in the "Create channels" dialog ("Cover art and
  title", "Black" or "Original (the loader's own)", the loader's start-up screen as CRAP and
  WiiGSC channels show it). It starts on the one you picked last time, and is no longer in
  Settings. Creating a game's channel again replaces the old one.
- Regions are named with the letter Wii Settings shows after the version: Americas (U),
  Europe, Australia (E), Japan (J) and Korea (K).
- "Shrink games" (on by default) now covers GameCube games too: they're stored as CISO,
  which Nintendont plays, leaving out the unused part of the disc (Kirby Air Ride: 1.46 GB
  to 0.70 GB). The drive check offers to shrink full-size GameCube images already on the
  drive, then to rebuild any GameCube channels that pointed at the old file.
- Games has no Cover column any more. Cover art is downloaded by itself for every game on
  the drive that has none, including games copied on outside ReWii (Settings → "Download
  cover art", on by default).
- "Create channels" has a Preview… button that opens the cover art loading screen in the
  computer's image viewer, and says when cover art will be downloaded.
- A "Cover art and title" channel is never made without the cover art. The game gets no
  channel and you're told why (it used to get a title-only screen without a word).
- In the classic Windows console window (Windows 10, or started from cmd) ReWii shows its own
  icon, and symbols the console's font lacks (they showed as "?" boxes) are drawn with
  ones it has.
- One plain button style everywhere, and shorter text at first glance.
- Command line: `rewii games add` puts games on the drive (`--drive`, or the last drive
  used); `rewii channel` needs `--drive` or `--out`; `rewii setup` takes `--console`,
  `--all` or `--apps` (unknown app names are refused).

### Removed
- The Wii System tools: SysCheck reports, NAND backups and the SD rescue kit, the 4.3
  update files, Priiloader patches, themes, BootMii settings and updating the Homebrew
  Channel. The softmod guide (wii.hacks.guide) covers these, and its BootMii NAND backup
  is what undoes a brick; ReWii keeps your drive in order.
- The library on the computer, and what depended on it: "Put on drive", "Copy to PC", the
  lists of backups on this computer, the library and backups-folder settings. Settings an
  older version saved for these are ignored, and channel IDs noted in the old library
  folder are no longer read (the drive's own list and its wad/ folder are).
- Renaming games (USB Loader GX shows the official title anyway), "Send to Wii", the
  USB Loader GX settings editor and online-server choice (set-up writes sensible loader
  settings), comparing, verifying and cloning drive backups, "Use a folder…", importing
  an old WBFS drive from the app (`rewii games migrate` still does it), the "classic"
  channel loading screen, and the Korean-console setting.

### Fixed
- A game the old damage check wrongly flagged (e.g., Wii Sports Resort) no longer stays
  marked damaged. Results from the old check are forgotten.
- The damage check flagged healthy games (e.g., Wii Sports Resort) as damaged: copying
  tools keep whole 2 MB blocks, and unused parts of them may hold junk. Only the data the
  game uses is checked now. Run the check again to clear a wrong "damaged".
- The Wii mini is only offered the regions it was sold in (Americas and Europe).
- On Windows a FAT16 drive (often an old SD card or small stick) was taken for FAT32, so
  the drive check didn't say the Wii can't use it. The same for a FAT16 card on a Mac.
- Backups made on Windows were all named "drive"; they're named after the drive's volume.
  Choosing one to restore lists each by date and time, drive name, number of games and
  size (to the second when two were made in the same minute).
- Moving an app up a folder could leave files the outer folder already had hidden for good.
- A damaged drive.json made every job's history note fail.
- A ReWii update without a checksum list, or whose download didn't match it, now says so.
- The "cover art" loading screen crushed covers to a few washed-out colors. It is now a
  loading screen: the cover on the left at one standard size for every game, the title, publisher and
  year beside it from the cover's top edge, and "Loading…" on a line level with its bottom
  edge. The cover keeps its real colors, and the background and text are always exact.
- Homebrew offered updates for apps that were already the newest version (the shop repacks
  its zips without a new release, and writes versions its own way).
- Clicking a column header sorted the list but clicking it again didn't reverse it (every
  click was handled twice), and some columns, like Cheats' On/Off, seemed not to sort at all.
  Narrow columns (Format) had no room to show the sort arrow.
- The drive check was always about the drive in use, even with another drive highlighted,
  without saying which drive it meant. It now checks the drive you highlight, names it, and
  says whether it is the drive in use; fixing something on another drive asks to use it first.
- Settings' dropdowns and switch were three lines tall; each setting is one line now.
- A game's details show its information with one row of buttons (Cheats…, Saves, Close),
  instead of button-like lines that read as labels. Mods made for the game are listed.
- Starting another action while games were being copied could cancel ReWii's wait for
  the copy: it carried on untracked, a second job could then write to the drive at the
  same time, and the first never reported what it did. A second action is now refused
  until the first has finished (looking at details still works).
- Quitting while a job runs waits until the job has really stopped and cleaned up, and a
  job that can't be stopped half-way is waited for instead of being cut off.
- An unexpected error in an action shows a message instead of closing ReWii.
- After switching drives, a slow read of the old drive could replace the new drive's list.
- Saves: a check mark could move to a different save when the list was read again. "Export
  .gci" failed on a memory card with a deleted save, and one damaged save hid the whole
  card.
- A Riivolution mod could put files into protected folders (Wii saves, ReWii's own
  records) by shipping them next to the folder its XML names. Every file a mod places is
  now checked. Mods with unusual `{$...}` paths can no longer make ReWii hang.
- A WAD whose ticket is for a different title than its contents (a "game" carrying a Wii
  Menu ticket, say) is blocked. A huge file merely named .wad is no longer read into memory.
- Downloads never continue over an unencrypted redirect. Nintendo's certificates are
  checked to be genuine before they are used in channels. The disc converter ReWii
  downloads is only run when it matches the checksum built into ReWii.
- With no internet, getting cover art gave up only after trying every region of every
  cover; it now stops at the first failure and says why.
- Windows: a drive whose name has non-English letters showed up garbled (so its name
  couldn't be typed to confirm formatting), or made every drive vanish from the list.
- Linux: after formatting, the new drive could end up opened as the administrator, so
  nothing could be copied to it. A working FAT32 drive the computer simply hadn't opened
  was only offered formatting. A laptop's built-in eMMC storage could be listed as a
  removable card. When formatting fails, ReWii now says why.
- macOS: a card in the Mac's built-in SD slot never appeared in the drive list.
- Drive check: moving a misplaced game is all-or-nothing (a failure half-way no longer
  leaves it split across two folders), "Clean up" leaves your own `.partial` folders
  alone, and a failed split of an oversized file can't double its data.
- Cheats that need a value (✎) showed up unchecked when the cheat list was opened again, so
  saving dropped them. Two cheats with the same name shared their typed-in values.
- Two games whose IDs share characters 2-4 (Mario Kart Wii `RMCE01` and a mod of it,
  `RMCEA2`) got the same channel ID, so installing one channel replaced the other. Every
  game now gets its own, and keeps it when its channel is rebuilt. Game IDs with lower-case
  letters and titles with emoji no longer stop a channel from being built.
- A GameCube channel stops working when its game is moved or its folder renamed; the
  drive check now finds such channels and rebuilds them with the same channel ID.
  Building a GameCube channel takes under a second instead of about twelve.
- A folder named like `Mario Kart Wii [Europe] [RMCE01]` was read as the game "Europe".
- Putting a new copy of a game on the drive deleted the old copy first, so a failure
  half-way left neither. The old copy is now kept until the new one is in place.
- Riivolution mods whose XML uses `{$__region}`, `{$__gameid}`, `{$__maker}` or option
  values in file paths (Newer Super Mario Bros. Wii, CTGP-style packs) were installed
  without those files. Two different mods in zips of the same name overwrote each other.
- Settings forgot a choice you hadn't saved yet when you left the section and came back.
  Homebrew jumped to the "Installed" tab after an install, and F5 didn't fetch the app
  list again. In the file picker, "Select" could return the first file of a folder
  instead of the folder; a path starting with an unknown `~user` crashed it.
- After the list was sorted, refreshing it moved the highlight to a different row.
- On Linux without a graphical admin prompt, sudo's password prompt and the app fought
  over the terminal; ReWii now steps aside while sudo asks. The admin helper no longer
  loads Python modules, or PowerShell, from the current folder.
- Drives with 4096-byte sectors would have been formatted with a broken layout; ReWii now
  explains how to format such a drive instead. Formatting a drive over 2 TB left an old
  partition table's backup copy at its end.
- `rewii channel --out` created missing folders, which could write channels onto the
  computer when the drive wasn't mounted. Downloads check for free space before starting.
- On Windows and macOS, reading games off a drive in the old WBFS format failed.
- Covers GameTDB doesn't have were asked for again on every run (now remembered for a week).

## [0.1.0] - 2026-11-27

First release. **Pre-release:** everything is tested automatically on Windows, macOS
and Linux, but nothing has been tried on a real Wii yet, and drive formatting has
only been tested on disk images. Keep Priiloader installed and a NAND backup at hand.

### Games
- Add Wii and GameCube games from ISO, WBFS, CISO, RVZ, WIA, NKit and CleanRip dumps;
  correct `wbfs/` / `games/` layout, automatic 4 GB splitting, optional scrubbing.
- Verify games (Wii cluster hashes; refuses truncated or incomplete images), copy
  back to the PC, rename, fix misplaced games, import from old WBFS-formatted drives.
- Cover art from GameTDB; cheat codes with a picker that builds `.gct` files.

### Channels and WADs
- Wii Menu channels for Wii games with a cover-art, black or classic launch screen.
- Wii Menu channels for GameCube games (start straight in Nintendont).
- WAD inspection and staging for YAWMME; WADs that can brick a Wii (wrong region or
  console, stub or modified system files, System Menu downgrades) are blocked.

### Homebrew, saves, backups
- Open Shop Channel browser with install/update/remove and a one-click starter kit.
- Wii and GameCube save backups with version history; restore any version.
- Whole-drive snapshots, compare, restore and clone; verified NAND backups and an SD
  rescue kit for BootMii.

### Drive and system
- Drive health check with safe automatic fixes; FAT32 formatting at any size.
- Step-by-step guides for the parts done on the Wii, SysCheck reports, cIOS and 4.3
  update files from Nintendo's servers, HackMii installer, Priiloader hacks,
  bootmii.ini and USB Loader GX settings, Riivolution mods, themes.

### Downloads
Single-file apps for Windows (x86-64), macOS (Apple silicon and Intel) and Linux
(x86-64). `SHA256SUMS.txt` lists their checksums. On macOS the first launch needs
right-click → Open (the app isn't signed).

[Unreleased]: https://github.com/AndyAnderson8/rewii/compare/v0.2.0...dev
[0.2.0]: https://github.com/AndyAnderson8/rewii/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/AndyAnderson8/rewii/releases/tag/v0.1.0
