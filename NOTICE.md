# Third-party components

## Files shipped inside ReWii

ReWii ships these files unmodified in `src/rewii/assets/forwarder/` (modified copies are generated
at run time when a channel is built). The SHA-256 of each file as shipped is given so the exact
binary can be identified. The two loader DOLs are byte for byte the ones in CRAP v3.0b and v3.2b by
WiiCrazy (the tool later renamed WiiGSC), and the NAND loader is the program inside CRAP's
`NandLoaders/marcan-base.wxd`.

| File | What | License | SHA-256 |
|---|---|---|---|
| `ConfUsbLoader.dol` | Configurable USB Loader (cfg-loader) by oggzee and contributors, version **55b2** (beta 2 of v55, 7 March 2010), standard build | GPLv2 | `6f97f62a693ad3ce8fbf959e84f27232fe8bd0c9e6a559599c086fa3591a20c9` |
| `ConfUsbLoaderFat.dol` | The same loader and version, `-222` build (`BUILD_222=1`, default partition FAT1) | GPLv2 | `21d6d3ab198205effd2ea4567c60dbfe35a8c3dceeaf67352ed24b8d8d6699b7` |
| `nand_loader.app` | NAND loader that boots the channel's DOL, the one CRAP calls `marcan-base` (by marcan, built with libogc 1.5.0 in April 2008) | **unknown**, see below | `b2034ac3b46bc10d8de702830d7c3f79ffd0d6cfd78f4548a73ca20e65ae1fd8` |
| `gc_banner_template.bnr` | GameCube channel banner template, `data/binary/custom_banner.bnr` from USB Loader GX by Dimok and contributors (unchanged there since commit `070b775`, May 2012) | GPLv3 | `40ff3bb76cca1d7c0e9c9c9cc13250f9dca1c62263b18be57bbd800a71b8b31c` |
| `ticket_template.tik`, `tmd_template.tmd` | Fakesigned ticket and TMD templates in the layout of CRAP's base WADs (data structures, no program code) | no license stated | `e4e9285cd760b411472491f9d2ae67f9bb661dca29da2532d58b2910d6d27f90`, `237121d170b07a323bf744ef53879263865da87685a418788ff06e8cd4c4aa36` |

### Source code for the GPL files

Every ReWii release on GitHub has these archives attached next to the apps, fetched by
`tools/third_party_sources.sh` and checked against pinned SHA-256 hashes:

- `cfg-loader-v55-src.zip`: oggzee's own source archive for cfg-loader v55 (`cfg55-src.zip`, with
  its Makefile, libraries and the GPLv2 text). Upstream copy:
  https://storage.googleapis.com/google-code-archive-downloads/v2/code.google.com/cfg-loader/cfg55-src.zip
  (SHA-1 `53a23f3603ebbdb7f4e95fbce6d5944108589a70`, as recorded by the Google Code Archive).
- `cfg-loader-dip-plugin-v55b2-src.zip`: oggzee's source for the DIP plugin built into 55b2
  (`dip-plugin-cfg55b2.zip`, same place).

The same source is in the project's history at https://github.com/jayfen7/cfg-loader (an export of
the Google Code repository). Its commit `b2693cf` ("v55 src") has the same source as
`cfg55-src.zip` apart from two helper files.

The banner template is a data file that is its own source; USB Loader GX is at
https://github.com/wiidev/usbloadergx.

### How the versions were identified

- The version string inside the files is `55b2` and `55b2-222`, and their DIP plugin carries the
  build stamp `Mar  7 2010 11:54:26`. oggzee published 55b2 on 7 March 2010 (commits `44f651e` and
  `af8b427` in the repository above); 55b3 followed the same evening and v55 two days later.
- Compared with oggzee's own `cfg55b3.dol` (from the Wayback Machine) and `cfg55.dol` (from the
  Google Code Archive), the data sections are the same apart from the version string and addresses
  that moved, and the code section is 32 bytes shorter. Every embedded data file of the v55 source
  (fonts, images, DIP plugins, the EHC module) is present byte for byte. Nothing suggests CRAP
  changed the files after oggzee built them.

### What is not verified, stated plainly

- **No source archive exists for exactly 55b2.** oggzee committed source only for releases, so
  the published source closest to these binaries is v55. By oggzee's changelog, the only change
  between 55b2 and v55 is 55b3's fix for an occasional hang when starting games from FAT/NTFS with
  cIOS 249 rev19, plus the version number. Nobody has rebuilt either version to compare byte for byte (it needs the 2010
  devkitPPC and libogc 1.7.1). Replacing the two DOLs with oggzee's v55 release builds
  (`cfg55.dol`, `cfg55-222.dol`, same archive) would make `cfg-loader-v55-src.zip` their exact
  source; that hasn't been done yet because it would need testing on a Wii.
- **`nand_loader.app` has no known source or license.** It is byte for byte the file CRAP calls
  `marcan-base` and ModMii calls `marcan.app`, and CRAP thanks "Comex, Marcan (for their nand
  loaders)". No source for it has been found (it is not in the Homebrew Channel's published
  source), so it is not known to be GPL, and no corresponding source can be offered. Open NAND
  loaders with published GPLv2 source exist (for example
  https://github.com/OpenShopChannel/nandloader and https://github.com/FIX94/tiny-vwii-nand-loader)
  and could replace it.
- **The ticket and TMD templates** carry no license statement of their own.
- CRAP and WiiGSC bundled these loaders without their source or license texts, and no source for
  CRAP or WiiGSC themselves has been found. ReWii uses none of CRAP's own code.

## Downloaded at run time (not shipped)

- Nintendo's certificate chain: Nintendo's update servers (NUS)
- Homebrew apps: Open Shop Channel (https://oscwii.org)
- Cover art and the title database: GameTDB (https://www.gametdb.com)
- Cheat codes: https://codes.rc24.xyz
- Nintendont (embedded in GameCube channels when they're built; GPLv2): https://github.com/FIX94/Nintendont via the Open Shop Channel
- `nodtool` (disc conversion): https://github.com/encounter/nod (MIT/Apache-2.0), verified against a pinned SHA-256

## Python libraries

ReWii's own dependencies (`pyproject.toml`) and everything they pull in. All of these are inside
the single-file app built with PyInstaller (exact versions: `uv.lock`):

| Library | License |
|---|---|
| libWiiPy | MIT |
| requests (used by libWiiPy) | Apache-2.0 |
| urllib3, charset-normalizer (used by requests) | MIT |
| certifi (CA bundle; used by requests and httpx) | MPL-2.0 |
| idna (used by requests and httpx) | BSD-3-Clause |
| httpx, httpcore | BSD-3-Clause |
| h11, anyio | MIT |
| Textual, Rich | MIT |
| markdown-it-py, mdurl, mdit-py-plugins, linkify-it-py (used by Textual/Rich) | MIT |
| Pygments (used by Rich) | BSD-2-Clause |
| typing_extensions | PSF-2.0 |
| Pillow | MIT-CMU (HPND) |
| pycryptodome | BSD-2-Clause, Unlicense (public domain) and MIT parts |
| psutil | BSD-3-Clause |
| platformdirs | MIT |

The packaged app also contains the Python interpreter and standard library (PSF-2.0) and the
PyInstaller bootloader (GPLv2-or-later with an exception that permits distributing the bundled
application under any license). The single-file app does not currently carry these libraries'
license texts inside it; they are available from each project, and from the `*.dist-info` folders
of a normal `uv sync` install.
