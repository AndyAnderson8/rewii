"""Command-line interface for scripting (``rewii <command> ...``). Running ``rewii``
with no arguments opens the full-screen app instead.

Exit codes: 0 = done, 1 = the operation failed (or found problems), 2 = the
command was used wrongly (bad arguments, missing drive, needs ``-y``), 130 = Ctrl+C.
Mistakes a user can make (wrong path, not a game, drive missing...) print one
``error:`` line - never a traceback.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Optional
from collections.abc import Callable

from . import __version__
from .core.config import FORWARDER_STYLES, Settings
from .core.console import CONSOLE_TYPES
from .core.fileops import user_path
from .core.layout import DriveLayout
from .core.progress import Cancelled, ProgressEvent


class _Bar:
    def __init__(self) -> None:
        self.last = ""

    def __call__(self, ev: ProgressEvent) -> None:
        if not sys.stderr.isatty():
            return
        pct = f"{ev.fraction * 100:5.1f}%" if ev.total else "     "
        line = f"\r{pct} {ev.message[:70]:<70}"
        if line != self.last:
            sys.stderr.write(line)
            sys.stderr.flush()
            self.last = line

    def done(self) -> None:
        if self.last and sys.stderr.isatty():
            sys.stderr.write("\r" + " " * 80 + "\r")


class CliError(Exception):
    """A problem to report as ``error: ...`` with an exit code (2 = wrong usage)."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def is_user_error(e: BaseException) -> bool:
    """Errors that describe the user's files/drive rather than a bug: anything the OS
    refuses (missing file, no permission, disk full) and every :class:`ReWiiError`.
    (A cancelled operation is neither: :func:`main` reports it as ``Cancelled.``)"""
    from .core.errors import ReWiiError

    return isinstance(e, (OSError, ReWiiError))


def _say(e: BaseException, drive: Any = None) -> str:
    """One plain line for an error (``drive``: the DriveLayout or root it happened on)."""
    from .core.fileops import DriveNotConnected, explain_os_error

    root = getattr(drive, "root", drive)
    if isinstance(e, DriveNotConnected):
        return str(e)
    if isinstance(e, FileNotFoundError) and e.filename and (root is None or Path(root).is_dir()):
        return f"{e.filename}: no such file or folder"
    if isinstance(e, PermissionError) and e.filename:
        raw = str(e.filename).startswith(("\\\\.\\", "/dev/"))  # a disk read directly
        return f"{e.filename}: permission denied" + (" (reading a disk directly needs admin rights)" if raw else "")
    return explain_os_error(e, root)


def _fail(what: object, e: BaseException, drive: Any = None) -> None:
    print(f"{what}: {_say(e, drive)}", file=sys.stderr)


def drive_at(path: str) -> DriveLayout:
    """The drive at a path the user gave; a CliError (plain words) if nothing is there."""
    p = user_path(path)
    if not p.is_dir():
        raise CliError(f"the drive {p} isn't there (is it plugged in and mounted?)")
    return DriveLayout(p)


def _drive(args: Any) -> DriveLayout:
    d = args.drive or Settings.load().last_drive
    if not d:
        raise CliError("give --drive PATH (the Wii drive's mount point / drive letter)")
    return drive_at(d)


def _title_db(settings: Settings) -> Any:
    """The GameTDB title database (may download it once), or None when it isn't available.
    The one place the CLI loads it."""
    try:
        from .core.gametdb import TitleDB

        return TitleDB.load(settings)
    except Exception:  # noqa: BLE001 - titles then come from the discs
        return None


def _titles(settings: Settings) -> Optional[Callable[[str], Optional[str]]]:
    db = _title_db(settings)
    if db is None:
        return None

    def look(gid: str) -> Optional[str]:
        g = db.get(gid)
        return g.title if g else None

    return look


def cmd_info(a: Any) -> int:
    from .core.disc import NeedsConversion, disc_info

    rc = 0
    for p in a.files:
        try:
            i = disc_info(user_path(p))
            print(f"{p}: {i.title} [{i.game_id}] {i.platform} disc {i.disc_number + 1} {i.region} {i.fmt}")
        except NeedsConversion as e:
            print(f"{p}: {e}")
        except Exception as e:  # noqa: BLE001 - whatever it is, it isn't a readable game
            print(f"{p}: not a game ({_say(e)})", file=sys.stderr)
            rc = 1
    return rc


def cmd_games_list(a: Any) -> int:
    from .core import games as G

    s = Settings.load()
    lay = _drive(a)
    rows = G.scan_drive(lay, _titles(s))
    for g in rows:
        print(
            f"{g.game_id}  {'Wii' if g.is_wii else 'GC '}  {g.size / 1e9:6.2f} GB  {g.title}"
            f"{'  [' + g.problem + ']' if g.problem else ''}"
        )
    return 0


def cmd_games_add(a: Any) -> int:
    from .core import games as G

    s = Settings.load()
    lay = _drive(a)
    look = _titles(s)
    bar = _Bar()
    rc = 0
    for p in a.files:
        try:
            g = G.install_game(lay, user_path(p), scrub=s.scrub_games, lookup=look, progress=bar)
            bar.done()
            print(f"added {g.title} [{g.game_id}] -> {g.path}")
        except Exception as e:  # noqa: BLE001
            bar.done()
            if not is_user_error(e):
                raise
            _fail(p, e, lay)
            rc = 1
    return rc


def cmd_games_remove(a: Any) -> int:
    from .core import games as G

    lay = _drive(a)
    if not a.yes and not sys.stdin.isatty():
        raise CliError("removing games asks for confirmation; pass -y to remove without asking")
    games = G.scan_drive(lay)
    rc = 0
    for gid in a.ids:
        hits = [g for g in games if g.game_id == gid.upper()]
        if not hits:
            print(f"{gid}: not on the drive", file=sys.stderr)
            rc = 1
            continue
        for g in hits:
            if not a.yes:
                try:
                    answer = input(f"Delete {g.title} from the drive? [y/N] ")
                except EOFError:
                    raise CliError("no answer; pass -y to remove without asking") from None
                if answer.strip().lower() not in ("y", "yes"):
                    print(f"kept {g.title}")
                    continue
            try:
                G.remove_game(lay, g)
                print(f"removed {g.title}")
            except Exception as e:  # noqa: BLE001
                if not is_user_error(e):
                    raise
                _fail(g.title, e, lay)
                rc = 1
    return rc


def cmd_verify(a: Any) -> int:
    from .core.games import verify_game

    bar = _Bar()
    rc = 0
    for p in a.files:
        r = verify_game(user_path(p), bar)
        bar.done()
        print(f"{'OK ' if r.ok else 'BAD'} {p}: {r.message}")
        if not r.ok:
            rc = 1
    return rc


def cmd_channel(a: Any) -> int:
    from .core.channels import build_channel

    s = Settings.load()
    if a.style:
        s.forwarder_style = a.style
    drive = drive_at(a.drive) if a.drive else None
    drive_root = drive.root if drive else None
    out = user_path(a.out) if a.out else None
    if out is not None and not out.parent.is_dir():
        # --out is usually a folder on the Wii drive: if the drive isn't mounted, creating the
        # whole path would quietly write the channels onto this computer instead
        raise CliError(f"{out.parent} doesn't exist. Is the USB drive plugged in?", 2)
    if out is None and drive is None:
        raise CliError("say where to put the channels: --drive (its wad/ folder) or --out FOLDER")
    info_db = _title_db(s)
    rc = 0
    from .core.disc import disc_info

    for p in a.files:
        try:
            gid = disc_info(user_path(p)).game_id
            info = info_db.get(gid) if info_db else None
            # written under a temp name, checked, synced and then renamed, so a full or
            # unplugged drive never leaves a cut-off WAD (or loses the old one)
            ci = build_channel(
                user_path(p),
                s,
                layout=drive,
                out_dir=out,
                title=info.title if info else None,
                info=info,
                fat=not a.wbfs_partition,
            )
            print(f"{ci.path}  ({ci.channel_id}, {ci.style})")
        except Exception as e:  # noqa: BLE001
            if not is_user_error(e):
                raise
            _fail(p, e, out or drive_root)
            rc = 1
    return rc


def _fix_moved_channels(lay: DriveLayout, settings: Settings) -> int:
    """GameCube channels open their game by its folder path: after games were moved,
    rebuild the channels that now look in the old place. Returns the number of problems."""
    from .core import channels as CH

    moved = CH.find_moved_gamecube_channels(lay)
    if not moved:
        return 0
    db = _title_db(settings) if any(m.can_rebuild for m in moved) else None
    built, problems = CH.rebuild_moved_channels(settings, lay, moved, (lambda gid: db.get(gid)) if db else None)
    for c in built:
        print(
            f"rebuilt channel {c.path.name} ({c.channel_id}) and put it in wad/. "
            "Install it with YAWMME to replace the old one"
        )
    for p in problems:
        print(f"channel not fixed: {p}", file=sys.stderr)
    return len(problems)


def cmd_normalize(a: Any) -> int:
    from .core.games import normalize_drive

    s = Settings.load()
    lay = _drive(a)
    # the same titles "games add" uses (GameTDB when available), so folder names agree
    msgs = normalize_drive(lay, _titles(s))
    for m in msgs:
        print(m)
    bad = _fix_moved_channels(lay, s) if any(m.startswith("moved") for m in msgs) else 0
    return 1 if bad or any(m.startswith("skipped") for m in msgs) else 0


def cmd_migrate(a: Any) -> int:
    from .core.games import migrate_wbfs_partition
    from .core.wbfs import WbfsPartition, find_wbfs_partition

    src = user_path(a.source)
    lay = drive_at(a.drive) if a.drive else None
    out = user_path(a.out) if a.out else None
    off = find_wbfs_partition(src)
    if off is None:
        raise CliError(f"{src}: no WBFS partition found", 1)
    if not a.list and lay is None and out is None:
        raise CliError("say where to copy the games: --out FOLDER and/or --drive")
    if out is not None and not out.is_dir():
        raise CliError(f"{out} isn't a folder")
    if a.list:
        part = WbfsPartition(src, off)
        try:
            for g in part.games():
                print(f"{g.slot:3}  {g.game_id}  {g.size / 1e9:6.2f} GB  {g.title}")
        finally:
            part.close()
        return 0
    s = Settings.load()
    bar = _Bar()
    try:
        res = migrate_wbfs_partition(src, lay, out, None, off, _titles(s), bar)
    finally:
        bar.done()
    print("\n".join(res) if res else "Nothing new to copy.")
    if res.problems:
        print(f"{res.skipped} skipped, {res.damaged} copied but damaged (see above).", file=sys.stderr)
        return 1
    return 0


def cmd_drives(a: Any) -> int:
    from .core.drives import list_drives

    ds = list_drives(include_fixed=a.all)
    if not ds:
        print("No removable drives found.")
    for d in ds:
        print(
            f"{d.display_name}\n    id={d.id}  fs={d.filesystem}  {d.partition_style}  "
            f"mount={d.mount_point or '-'}" + (f"  notes={', '.join(d.notes)}" if d.notes else "")
        )
    return 0


def cmd_health(a: Any) -> int:
    from .core import health
    from .core.drives import drive_for_path

    lay = _drive(a)
    # leftovers of an interrupted copy: ReWii's own folders always, the drive only with --fix
    # (without it they are reported below, as a finding)
    from .core.games import purge_stale_temp

    purged = purge_stale_temp(lay if a.fix else None)
    if purged:
        print(f"Removed {len(purged)} unfinished file(s) left by an interrupted copy.")
    drv = drive_for_path(lay.root)
    findings = health.check(lay, drv)
    for f in findings:
        print(f"[{f.severity.short:5}] {f.message}" + (f"  (fix: {f.fix_id})" if f.fix_id else ""))
    if not findings:
        print("Everything looks good.")
    failed = 0
    if a.fix and any(f.auto_fixable for f in findings):
        look = (
            _titles(Settings.load())
            if any(f.fix_id in (health.Fix.MOVE_WII_GAME, health.Fix.MOVE_GC_GAME) for f in findings)
            else None
        )
        for f in findings:
            if not f.auto_fixable:
                continue
            try:
                for line in health.fix(lay, f, lookup=look):
                    if line.startswith(health.NOT_FIXED):
                        failed += 1
                        print(" ", line, file=sys.stderr)
                    else:
                        print("  fixed:", line)
            except Exception as e:  # noqa: BLE001
                if not is_user_error(e):
                    raise
                failed += 1
                print(f"  {health.NOT_FIXED} {_say(e, lay)}", file=sys.stderr)
        if any(f.fix_id == health.Fix.MOVE_GC_GAME for f in findings):
            failed += _fix_moved_channels(lay, Settings.load())
        findings = health.check(lay, drv)  # the exit code describes the drive as it is now
        left = [f for f in findings if f.severity == "error"]
        print(
            f"After fixing: {len(findings)} finding(s) left, {len(left)} of them errors."
            + (f" {failed} fix(es) failed." if failed else "")
        )
    return 1 if failed or any(f.severity == "error" for f in findings) else 0


def cmd_setup(a: Any) -> int:
    """Make the ReWii folders and install the essential apps (what Drive → Use drive sets up in the app)."""
    from .core import osc, setup

    lay = _drive(a)
    s = Settings.load()
    if a.console:
        s.console_type = a.console
        s.save()
    elif not s.console_type:
        raise CliError(
            "which console is this drive for? Add --console " + "|".join(CONSOLE_TYPES) + " (remembered for next time)"
        )
    which: Any = "essential"
    if a.all:
        which = "all"
    elif a.apps:
        which = [x.strip() for x in a.apps.split(",") if x.strip()]
        known = {i.slug.lower() for i in osc.STARTER_KIT}
        unknown = [x for x in which if x.lower() not in known]
        if unknown:
            raise CliError(
                f"not in ReWii's app list: {', '.join(unknown)}. Choose from: "
                + ", ".join(i.slug for i in osc.STARTER_KIT),
                2,
            )
    apps = osc.starter_kit(which)
    if not a.yes:
        print(f"This creates the ReWii folders on {lay.root} and installs:")
        for item in apps:
            print(f"  {item.slug}: {item.why}")
        raise CliError("add -y to go ahead")
    bar = _Bar()
    try:
        rep = setup.setup_drive(lay, s, bar, which=which)
    finally:
        bar.done()
    lines, bad = rep.lines()
    print("\n".join(lines), file=sys.stderr if bad else sys.stdout)
    return 1 if bad else 0


def cmd_selftest(a: Any) -> int:
    """Check that this build works (bundled files, libraries, building channels). Hidden:
    it is for the packaged app's smoke test, not for users."""
    from .core import selftest

    ok = selftest.run(print)
    print("selftest passed" if ok else "selftest FAILED", file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


def cmd_format_drive(a: Any) -> int:
    """Non-interactive formatter; the app runs this elevated (admin/root)."""
    from .core import formatting
    from .core.drives import list_drives

    def refuse(why: str, code: int) -> int:
        formatting.write_result(a.result_file, why)  # the app shows this to the user
        print(why, file=sys.stderr)
        return code

    if a.confirm != a.drive_id:
        return refuse("refusing: --confirm must equal --drive-id", 2)
    drive = next((d for d in list_drives(include_fixed=a.force) if d.id == a.drive_id), None)
    if drive is None:
        return refuse("The drive is no longer connected (or has changed). Nothing was changed.", 2)
    bar = _Bar()
    try:
        plan = formatting.plan_format(drive, a.label, a.cluster_size, force=a.force)
        # from here on the drive is being worked on: if this process is stopped, the app must
        # not conclude that nothing was changed
        formatting.write_result(a.result_file, formatting.HELPER_STARTED)
        res = formatting.execute_plan(plan, a.confirm, progress=bar)
    except (formatting.FormatRefused, formatting.FormatFailed, OSError) as e:
        bar.done()
        return refuse(f"format failed: {e}", 1)
    except BaseException as e:  # anything else, Ctrl+C included: say so, then let it show
        formatting.write_result(
            a.result_file,
            f"format failed unexpectedly ({e or type(e).__name__}). The "
            "drive may not be usable until it is formatted again.",
        )
        raise
    bar.done()
    formatting.write_result(a.result_file, "")
    print(f"formatted {drive.display_name}: FAT32, {res.cluster_size // 1024} KB clusters, label {res.label}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="rewii",
        description="ReWii, the all-in-one terminal toolkit for softmodded Wiis. "
        "Run without arguments (or with just --drive PATH) for the full app.",
        epilog="Exit codes: 0 done, 1 failed or problems found, 2 wrong usage.",
    )
    ap.add_argument("--version", action="version", version=f"ReWii {__version__}")
    # metavar: list the commands by hand so the hidden ones (selftest) stay out of --help
    sub = ap.add_subparsers(
        dest="cmd", required=True, metavar="{info,games,drives,health,setup,format-drive,verify,channel}"
    )

    p = sub.add_parser("info", help="show what game a file is")
    p.add_argument("files", nargs="+")
    p.set_defaults(fn=cmd_info)

    g = sub.add_parser("games", help="manage games").add_subparsers(dest="sub", required=True)
    p = g.add_parser("list", help="list the games on the drive")
    p.add_argument("--drive")
    p.set_defaults(fn=cmd_games_list)
    p = g.add_parser("add", help="put game files on the drive (converted and split as the Wii needs)")
    p.add_argument("files", nargs="+")
    p.add_argument("--drive")
    p.set_defaults(fn=cmd_games_add)
    p = g.add_parser("remove", help="remove games (by ID) from the drive")
    p.add_argument("ids", nargs="+")
    p.add_argument("--drive")
    p.add_argument(
        "-y", "--yes", action="store_true", help="don't ask before deleting (required when not run from a terminal)"
    )
    p.set_defaults(fn=cmd_games_remove)
    p = g.add_parser("fix-layout", help="move misplaced games into the right folders")
    p.add_argument("--drive")
    p.set_defaults(fn=cmd_normalize)
    p = g.add_parser("migrate", help="copy games out of an old WBFS-formatted drive or disk image")
    p.add_argument("source")
    p.add_argument("--out", help="copy them as .wbfs files into this folder")
    p.add_argument("--drive", help="copy them onto this (FAT32) Wii drive")
    p.add_argument("--list", action="store_true")
    p.set_defaults(fn=cmd_migrate)

    p = sub.add_parser("drives", help="list removable drives")
    p.add_argument("--all", action="store_true", help="include fixed (non-system) disks")
    p.set_defaults(fn=cmd_drives)
    p = sub.add_parser("health", help="check the drive for problems")
    p.add_argument("--drive")
    p.add_argument("--fix", action="store_true", help="apply the safe automatic fixes")
    p.set_defaults(fn=cmd_health)
    p = sub.add_parser("selftest")  # not in --help: see cmd_selftest
    p.set_defaults(fn=cmd_selftest)
    p = sub.add_parser("setup", help="make the ReWii folders on the drive and install the essential apps")
    p.add_argument("--drive")
    p.add_argument("-y", "--yes", action="store_true", help="don't ask, go ahead")
    p.add_argument(
        "--console",
        choices=CONSOLE_TYPES,
        help="the console the drive is for (needed once; picks the apps that run on it)",
    )
    kit = p.add_mutually_exclusive_group()
    kit.add_argument("--all", action="store_true", help="install the optional apps too")
    kit.add_argument(
        "--apps", metavar="SLUG,…", help="install exactly these apps from ReWii's list (e.g., wiixplorer,CleanRip)"
    )
    p.set_defaults(fn=cmd_setup)
    from .core.fat32 import DEFAULT_CLUSTER, DEFAULT_LABEL

    p = sub.add_parser("format-drive", help="erase and format a drive FAT32 (needs admin)")
    p.add_argument("--drive-id", required=True)
    p.add_argument("--confirm", required=True, help="must repeat the drive id")
    p.add_argument("--label", default=DEFAULT_LABEL)
    p.add_argument("--cluster-size", type=int, default=DEFAULT_CLUSTER)
    p.add_argument("--result-file", help=argparse.SUPPRESS)  # the app reads the outcome from it
    p.add_argument(
        "--force", action="store_true", help="allow an internal (non-USB) disk; system disks are always refused"
    )
    p.set_defaults(fn=cmd_format_drive)

    p = sub.add_parser("verify", help="check game files for damage")
    p.add_argument("files", nargs="+")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("channel", help="make a Wii Menu channel (WAD) for a game")
    p.add_argument("files", nargs="+")
    p.add_argument("--style", choices=list(FORWARDER_STYLES))
    p.add_argument("--out")
    p.add_argument("--wbfs-partition", action="store_true", help="for old WBFS-formatted drives instead of FAT32")
    p.add_argument("--drive", help="the Wii's drive (channels go into its wad/ folder; GameCube games must be on it)")
    p.set_defaults(fn=cmd_channel)
    return ap


def main(argv: list[str]) -> int:
    ap = build_parser()
    a = ap.parse_args(argv)
    try:
        return int(a.fn(a) or 0)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    except Cancelled:
        print("Cancelled.", file=sys.stderr)
        return 130
    except CliError as e:
        print(f"error: {e}", file=sys.stderr)
        return e.code
    except BrokenPipeError:
        return 1
    except Exception as e:  # noqa: BLE001 - user errors become one line; bugs still show a traceback
        if not is_user_error(e):
            raise
        print(f"error: {_say(e, getattr(a, 'drive', None) or None)}", file=sys.stderr)
        return 1
