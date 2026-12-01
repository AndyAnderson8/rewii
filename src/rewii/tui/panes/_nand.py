"""NAND backups (the Wii's internal memory - unbrick insurance), used by Wii System:
saving a dump nanddumper made into a folder the user picks, and putting one on an SD
card for BootMii to restore."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core import nand as NA
from ..base import FAILED, Pane


async def save_nand_backup(pane: Pane) -> None:
    """Find a NAND dump (on the Wii's drive or in a folder), check it and keep it in a
    folder the user picks."""
    lay = pane.live_layout
    opts = []
    if lay is not None:
        opts.append(("drive", "From the Wii's drive", "Where nanddumper@ios saved it."))
    opts.append(("folder", "From another folder…", "For example an SD card (BootMii's nand.bin + keys.bin)."))
    where = await pane.options("Save a NAND backup", "Where is the NAND backup the Wii made?", opts)
    if where is None:
        return
    if where == "drive" and lay is not None:
        root = lay.root
    else:
        picked = await pane.pick("Folder containing nand.bin and keys.bin", folder=True)
        if not picked:
            return
        root = picked[0]

    def look(progress: Any, cancel: Any) -> tuple[list[NA.NandDump], list[NA.VwiiDump], list[str]]:
        # hashing a 512 MB nand.bin takes a while: do it here, with a progress bar
        dumps = NA.find_nand_dumps(root)
        vdumps = NA.find_vwii_dumps(root)
        lines = []
        for d in dumps:
            v = NA.validate_dump(d, progress=progress, cancel=cancel)
            lines.append(f"{d.nand.name} ({d.tool}): {'OK' if v.ok else 'PROBLEM'} – console {v.console_label}")
            lines += [f"   ✖ {e}" for e in v.errors] + [f"   ! {w}" for w in v.warnings]
        for vd in vdumps:
            errs = NA.verify_vwii_dump(vd)
            lines.append(f"Wii U NAND dump: {'OK' if not errs else 'PROBLEM'}")
            lines += [f"   ✖ {e}" for e in errs]
        return dumps, vdumps, lines

    found = await pane.job("Checking the NAND backup", look, quiet=True)
    if found is FAILED:
        return
    dumps, vdumps, lines = found
    if not dumps and not vdumps:
        await pane.message("No NAND backup found", f"Nothing found in {root}. Run nanddumper@ios on the Wii "
                           "first (Guides → Back up your Wii's NAND).")
        return
    if not await pane.confirm("Save NAND backup", "\n".join(lines) + "\n\nNext, choose where on this "
                              "computer to keep it.", yes="Continue"):
        return
    dest = await pane.pick("Folder to keep the NAND backup in", folder=True)
    if not dest:
        return
    into = dest[0]

    def run(progress: Any, cancel: Any) -> list[tuple[NA.ArchivedNand, bool]]:
        out = []
        for d in dumps:
            out.append(NA.archive_dump(d, None, progress=progress, cancel=cancel, root=into))
        for vd in vdumps:
            out.append((NA.archive_vwii_dump(vd, None, progress=progress, cancel=cancel, root=into), True))
        return out

    res = await pane.job("Saving NAND backup", run, quiet=True)
    if res is not FAILED:
        new = sum(1 for _, created in res if created)
        await pane.message("NAND backup saved",
                           (f"{new} backup(s) saved" if new else "Already saved there before") +
                           f" in {into}.\n\nKeep a second copy somewhere else too "
                           "(cloud storage or another disk).")


async def make_rescue_kit(pane: Pane) -> None:
    """Put a saved NAND backup and BootMii on an SD card, so BootMii can restore it."""
    src = await pane.pick("Where you saved the NAND backup", folder=True)
    if not src:
        return
    where = src[0]
    archives = await pane.bg("Reading the NAND backups", lambda: NA.find_archives(where))
    if archives is FAILED:
        return
    wii = [a for a in archives if a.kind != "vwii"]
    if not wii:
        await pane.message("No NAND backup there", f"ReWii found no NAND backup it saved in {where}. "
                           "Save one first (Save NAND backup…); Guides → Back up your Wii's NAND "
                           "explains how to make one on the Wii.")
        return
    a = wii[0]
    if len(wii) > 1:
        pick = await pane.options("Which backup?", "Choose the NAND backup to put on the SD card.",
                                  [(str(i), f"Console {x.console_id}, {x.created[:16]}", x.tool or "")
                                   for i, x in enumerate(wii)])
        if pick is None:
            return
        a = wii[int(pick)]
    if not await pane.confirm(
            "SD rescue kit",
            f"This puts the NAND backup of console {a.console_id} and BootMii on an SD card, so BootMii can "
            "restore it.\n\nONLY use it on that same Wii. Restoring another Wii's backup bricks it.\n\n"
            "Next: choose the SD card.", danger=True):
        return
    picked = await pane.pick("Choose the SD card", folder=True)
    if not picked:
        return
    target: Path = picked[0]
    bootmii_dir = None
    if a.bootmii_dir is None:
        if not await pane.confirm("BootMii files", "This backup has no BootMii files. Download them "
                                  "(from wii.hacks.guide, checked against known hashes)?"):
            return
        from ...core.config import cache_dir
        dl = cache_dir() / "bootmii"
        bootmii_dir = await pane.job("Downloading BootMii", lambda p, c: NA.fetch_bootmii_sd_files(
            dl, progress=p, cancel=c))
        if bootmii_dir is FAILED:
            return
    # a keys.bin already on the card tells us which Wii the card belongs to: let the
    # kit builder refuse if it is a different console than this backup
    tk = target / "keys.bin"
    kit = await pane.job("Making rescue kit", lambda p, c: NA.build_rescue_kit(
        a, target, bootmii_dir=bootmii_dir, target_keys=tk if tk.is_file() else None,
        progress=p, cancel=c))
    if kit is not FAILED:
        await pane.message("Rescue kit ready", "\n".join(str(f) for f in kit.files) + "\n\n" +
                           "\n".join(kit.warnings) + "\n\nSee Guides → If something goes wrong.")
