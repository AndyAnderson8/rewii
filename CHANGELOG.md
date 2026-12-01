# Changelog

All notable changes to ReWii. Versions follow [Semantic Versioning](https://semver.org/);
while the version is 0.x, releases are marked as pre-releases.

## [Unreleased]

### Added
- ReWii updates itself: Settings → "Check for updates" and "Update now" download the new
  version for your computer, check it against the release's checksums and replace the
  app (restart to use it). At start ReWii says when a new version is out; a release marked
  urgent (a serious fix) is shown in a dialog that offers to update right away.
- Click a column header to sort any list by it (again to reverse); sizes sort as sizes.
- A "Cheats & mods" section: the games on the drive with their cheats (click a game to
  choose them, tick games to turn cheats off), and Riivolution mods (add, or tick and
  remove), with what each one is and how it's used on the Wii.
- ReWii has an icon (shown on the Windows app and in the README).

### Changed
- The title bar shows just "ReWii" and the drive; the version is on Home and in Settings.
- Shorter text everywhere at first glance: one-line section intros, shorter drive-check
  messages (the button says what the fix does; hover it for more), plain drive formats.
- One button style everywhere, dialogs included: plain one-line buttons, no tall boxes.
- Settings is back to plain rows, with Save at the top like the other sections' buttons.
- Every list starts right under its buttons; the number ticked is shown at the end of the
  button row.
- Homebrew has a "Recommended" column instead of an unexplained star.
- The drive list is as tall as the drive check below it. Drive backup's two cards are the
  same height.
- Double-click a row (or press Enter) to open it: a game's details (with "Choose cheats…"
  and, when it has saves on the drive, "Show its saves"), an app's details, a game's
  cheats. The Details buttons are gone; a single click still only highlights.
- Cheats has no checkboxes or buttons: a column shows whether each game's cheats are On.
- Adding games shows "2 of 5" as it goes. Cancel says "Cancelling…", stops after the game
  being copied (nothing of it is left) and keeps the ones already added - then says what
  was added and what wasn't started. A game already on the drive is skipped before any
  conversion, and the message says so.
- Saves has a filter. The drive list shows free space as a percentage too. The file
  picker's buttons are normal size.
- ReWii is now about the USB drive only. Setting up a drive also puts the files the d2x
  cIOS installer needs on it (from Nintendo's servers; the d2xl installer on a Wii mini),
  so the Wii is ready for the cIOS step with nothing else to click.
- First start asks only which console you have. The region is optional (it's only used to
  warn about WADs from another region); the Korean question is gone.
- The guides start after the softmod and point to wii.hacks.guide for the softmod and its
  NAND backup. Set-up's essential apps are USB Loader GX, Nintendont, YAWMME, SaveGame
  Manager GX and the cIOS installer; Priiloader, WiiXplorer and CleanRip are optional.
- Wii System has tabs, most important first: "Check & protect" (SysCheck, NAND backup,
  SD rescue kit), "System software" (cIOS, 4.3 update, Priiloader patches) and "Wii Menu
  themes". Each is a card that says what it is. After adding a theme ReWii offers to
  install csm-installer, the app that applies it.
- Settings, Wii System, Drive backup and Guides share one look: bordered cards with a
  title, a short explanation and full-width buttons. Settings is two compact cards.
- Lists: checkboxes look like checkboxes ([ ] / [✓]), the number ticked is shown once
  above the list instead of in every button, and clicking a row no longer opens anything -
  the buttons act on the ticked rows ("Details" for one ticked item).
- Games: new games are checked for damage right after they're added (no "Check for damage"
  button); a damaged game is shown in yellow. "Make channels" is "Create channels".
- Cheats and Mods are two sections. "Choose cheats…" works on one ticked game.
- Drive: the list shows the drive letter (or folder), its name, format and "free / size".
  Each problem in the drive check has its own button saying what it does ("Delete them",
  "Format…", "Install apps…") instead of "Fix this" and "Fix all".
- Drive backup no longer claims there are no backups when it simply hasn't seen any.
- Homebrew: "Install recommended apps…" is gone. Recommended apps have a ★ in the list
  and a "★ Recommended" category; "Update Homebrew Channel…" moved here from Wii System.
- Wii System only has what's installed inside the Wii itself (NAND backup, cIOS, 4.3
  update, Priiloader, BootMii settings, themes), each explained. Riivolution mods moved
  to Cheats & mods.
- Drive list: just the drive's name (with where it's mounted), its format and
  "X free of Y". Partition style and notes are left to the drive check.
- An SD card in a card reader is no longer called a USB flash stick.
- No backups folder any more: every backup (drive, saves, NAND) asks where to put it, and
  every restore asks where to restore from. Settings no longer has a backups folder.
- Saves: tick saves, then "Back up" into a folder you choose (backing up into the same
  folder keeps every version), or "Restore…" from such a folder - each game's newest
  backup is ticked. "Back up all / selected", the list of backups on this computer, "Open
  backups folder" and "Delete version" are gone. "Export .gci" works on ticked memory cards.
- Drive backup has two cards that explain backing up and restoring, plus the last backup.
- Settings no longer mentions USB Loader GX: ReWii sets the loader up for its drive layout
  itself (Nintendont for GameCube games, the right folders, Wiimmfi for online play).
  The loader editor and the online server choice are gone.
- Copying, converting and downloading run in a bar at the bottom of the window with a
  Cancel button, instead of a window that blocked the app - you can keep looking around
  meanwhile (one job at a time; quitting asks first).
- The file picker is a list like the rest of ReWii: tick several files with their boxes
  (the top box ticks all), click a folder to open it, "Up" goes back, and a path can be
  typed or pasted. It starts in the folder you last picked from.
- The cheat list and the app checklist tick only with their checkboxes too.
- Games: "Verify" is now "Check for damage" (it reads the whole file against the game's
  own checksums). Buttons that show a count are sized to their label.
- WiiWare and Virtual Console WADs no longer get a "not properly signed" warning:
  their partly fakesigned tickets are normal, and YAWMME installs them through the d2x
  cIOS. Their details just say how they're signed. Warning dialogs use Continue / Skip.
- "Backups" is now "Drive backup" with two buttons: "Back up drive…" copies the drive
  into a folder you choose (again into the same folder only copies what changed), and
  "Restore drive…" copies a backup back. The backup list, Compare, Verify, Delete and
  "Copy drive to new drive" are gone.
- NAND backups moved to Wii System: "Save NAND backup…" (from the drive or another
  folder, checked on the way) and "Make SD rescue kit…".
- Lists work like a file explorer: every row has a checkbox, the one in the header ticks
  all, and only the checkbox ticks - clicking a row shows its details. Buttons act on the
  ticked rows, say how many ("Delete (3)") and are greyed out until something is ticked.
- Games: one "Add games…" takes Wii/GameCube games and channel WADs (Virtual Console,
  WiiWare) together. Cover art is downloaded automatically, and the drive check offers to
  get any that are missing. Cheats are in a game's details. "Add WADs…", "Covers",
  "Cheats…" and "Rename…" are gone (USB Loader GX shows the official title anyway).
- Homebrew: "Install recommended apps…", and Install / Update / Uninstall for the ticked
  apps. "Reinstall", "Send to Wii", "Details" and "Refresh list" are gone; the app list
  refreshes by itself.
- Drive has just "Use drive" and "Rescan". Using a drive the Wii can't read offers to
  format it (a mounted NTFS/exFAT drive can also be used as it is), and a drive without
  the Wii's apps offers the app checklist. "Use a folder…", "Prepare" and "Set up" are
  gone, and newly plugged-in drives show up by themselves.
- On first start ReWii asks which Wii you have and its region, instead of leaving them
  unset; anything that needs them also asks if they're missing.
- "Korean Wii, region changed" is no longer a setting. A SysCheck report fills it in, and
  otherwise ReWii asks once, right before preparing the 4.3 update (the one thing that
  bricks such a Wii).
- No more "library" to set up: Settings has a "Backups folder" instead, and ReWii asks
  where to keep backups the first time you back up saves, the drive or a NAND. If your old
  library folder already holds backups, ReWii keeps using it. Exporting GameCube saves
  (.gci) asks where to put them each time.

### Removed
- The Wii System section: SysCheck reports, NAND backups and the SD rescue kit, the 4.3
  update files, Priiloader patches, themes, BootMii settings and updating the Homebrew
  Channel. The softmod guide (wii.hacks.guide) covers these, and its BootMii NAND backup
  is what undoes a brick; ReWii only keeps your drive in order.
- "BootMii settings (SD)": it edited BootMii's start-up options on an SD card, which ReWii
  otherwise doesn't use. The SD rescue kit (needed to undo a brick) stays.
- The "Classic loader screen" channel style. Channels show the cover art or a black
  screen; a setting of "classic" becomes "cover art".

### Fixed
- The update check only looked at full releases, so it never saw ReWii's (pre-)releases.
- The Windows app's icon: it's now stored the classic way, so Explorer shows it on the
  .exe. ReWii also names its window "ReWii" and gives the classic console window its icon
  (Windows Terminal keeps its own icon for its tab and taskbar button).
- Cheats that need a value (✎) showed up unticked when the cheat list was opened again, so
  saving dropped them. They're now ticked, with the values they were saved with.
- "Set up" left out the cIOS installer, saying the console type wasn't set, without ever
  asking for it. It now asks which console you have first (and remembers it);
  `rewii setup` asks for `--console`.
- Two games whose IDs share characters 2–4 (for example Mario Kart Wii `RMCE01` and a
  mod of it, `RMCEA2`) got the same channel ID, so installing one channel replaced the
  other on the Wii Menu. Every game now gets a channel ID no other game in the library
  uses: the usual one when it's free (`UMCE`), otherwise the next free one (`VMCE`...).
  A game keeps its ID when its channel is rebuilt, and channels that already exist in
  the library or the drive's `wad/` folder keep theirs.
- Renaming or moving a GameCube game broke its Wii Menu channel without any sign (the
  channel opens the game by its folder). Now, after a rename, "Fix drive layout", a
  drive health fix, `rewii games fix-layout` or `rewii health --fix`, ReWii rebuilds the
  affected channels for the game's new place, with the same channel ID, and puts them
  in `wad/` - installing them with YAWMME replaces the broken ones. The Channels screen
  marks such channels "game moved" and has a "Fix moved GameCube channels" button.
- Building a GameCube channel took about 12 seconds (slow banner compression); it now
  takes well under a second.
- Putting a new copy of a game on the drive deleted the old copy first, so a failure
  half-way left neither. The old copy is now moved aside and only removed once the new
  one is in place; if anything fails it comes back.
- Two different Riivolution mods that came in zips with the same name (many are just
  `riivolution.zip`) overwrote each other's record and library copy. The second now gets
  its own name ("riivolution (2)"); reinstalling the same mod still replaces it.
- Covers GameTDB doesn't have were asked for again on every run. They are now
  remembered for a week.
- On Linux without a graphical admin prompt (pkexec), sudo's password prompt and the app
  fought over the terminal. ReWii now steps aside while sudo asks. The admin helper also
  no longer loads Python modules from the current folder.
- Drives with 4096-byte sectors would have been formatted with a broken layout. ReWii now
  reads each drive's sector size and explains how to format such a drive instead.
- `rewii channel --out` created missing folders, which could write the channels onto
  the computer when the drive wasn't mounted. It now stops if the folder's parent is missing.
- The HackMii installer files are written atomically, so an unplugged drive can't leave a
  cut-off `boot.elf`.
- Downloads check for enough free space before they start.
- Two cheats with the same name shared their typed-in values; each keeps its own now.
- On Windows and macOS, reading games off a drive that still uses the old WBFS
  partition format (to move them to the FAT32 layout) failed, because raw disks there
  only allow reads in whole sectors. Raw reads are now always sector-aligned.
- Listing channels and finding moved GameCube channels unpacked and decrypted every WAD
  in the library and `wad/` folder each time. ReWii now reads only each WAD's header and
  opens the loader only for channels it doesn't already know.
- Riivolution mods whose XML uses `{$__region}`, `{$__gameid}`, `{$__maker}` or option
  `<param>` values in file paths (Newer Super Mario Bros. Wii, CTGP-style packs) could be
  installed without those files and with no warning. ReWii now works out every path the
  target games can use, copies what the mod ships, and warns only when none of them are
  in it. Save-game and DLC folders are no longer reported as missing files.

### - Games go straight onto the drive: "Add games…" converts and copies them there in one
  step. ReWii no longer keeps its own copy of your games on the computer, so "Put on
  drive", "Copy to PC" and "Delete from library" are gone - keep your original game files.
- The Channels & WADs section is part of Games. The list has a Channel column ("ready
  to install", "made before", "needs rebuild"), "Make channel…" builds channels straight
  into the drive's wad/ folder (for one game or every game without one), and "Add
  WADs…" puts Virtual Console/WiiWare WADs there. Other WADs in wad/ are listed with the
  games; Remove deletes them, and removing a game also removes its waiting channel WAD.
- "Fix drive layout" and "Fix moved GameCube channels" moved into the drive check, which
  now finds GameCube channels whose game was renamed or moved and rebuilds them.
- "Cheats" and "Pick cheats…" are one "Cheats…" button: one game opens the picker,
  several ticked games download their cheat lists. Details (Enter) works for games too.
- A drive in the old WBFS format just needs formatting; "Import old WBFS drive" left the
  app (`rewii games migrate SOURCE --out FOLDER` still copies games out of one).
- `rewii games add` and `rewii channel` need `--drive` (or `--out` for channels).

### - Homebrew has two tabs, "Installed on the drive" and "Browse all apps", instead of a
  dropdown that was easy to miss; it opens on your installed apps (or the shop when there
  are none). The install button says what it will do ("Install…", "Update…",
  "Reinstall…") and always shows the apps, versions and sizes before anything happens;
  "Update all" shows how many updates there are and each version change.
- Search boxes and dropdowns in toolbars are the same height.
- "Set up" (and Homebrew's "Recommended apps…", formerly "Starter kit") shows a checklist
  of apps with what each is for: the essential ones are ticked, the extras aren't, and you
  can change any of them. `rewii setup` takes `--all` or `--apps`.

### - "Set up" (and Homebrew's "Recommended apps…", formerly "Starter kit") shows a checklist
  of apps with what each is for: the essential ones are ticked, the extras aren't, and you
  can change any of them. `rewii setup` takes `--all` or `--apps`.

### - The drive check is easier to read: problems are listed worst first, with wrapped text
  instead of a table you scroll sideways, and each says in plain words what its fix does.
  The check runs whenever you open the Drive section or pick a drive (no "Check drive"
  button). "Fix selected" is now "Fix this" (it takes you to the right place when the
  fix is elsewhere, e.g. formatting); "Fix everything safe" is "Fix all" and lists what
  it will do first.

### - "System & Guides" is now two sections. **Wii System** has the tools (read a SysCheck
  report, get cIOS files, update the Homebrew Channel, Priiloader hacks, themes, mods…),
  each with a short note on what it does. **Guides** has the step-by-step walkthroughs;
  a guide that needs files on the drive has a "Get the files" button. Press `?` to open
  Guides from anywhere.
- Help buttons no longer sit among the action buttons. Saves and Backups now have one
  small "How do I…?" button next to the title that opens the matching guide (it replaces
  "How to get saves off the Wii" and "How to make one").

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

[Unreleased]: https://github.com/AndyAnderson8/rewii/compare/v0.1.0...dev
[0.1.0]: https://github.com/AndyAnderson8/rewii/releases/tag/v0.1.0
