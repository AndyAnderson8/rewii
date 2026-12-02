"""Install, list and remove Riivolution mods on a drive.

Riivolution reads ``<device>/riivolution/*.xml`` on SD or USB (format:
https://riivolution.github.io/wiki/Patch_Format/ ; path rules from
github.com/AerialX/rawksd ``launcher/source/riivolution_config.cpp``):

* the XML's own folder (``/riivolution``) is the starting root;
* ``<wiidisc root=...>`` then ``<patch root=...>`` are combined onto it -
  a value starting with ``/`` is absolute from the drive root, otherwise relative;
* every ``external`` / ``valuefile`` is combined onto its patch root the same way;
* ``{$name}`` in those paths is replaced when the game boots: ``__gameid``,
  ``__region`` and ``__maker`` come from the game's ID, other names from the
  ``<param>`` values of the chosen options, and anything unset becomes empty.

ReWii copies the mod's XMLs to ``riivolution/`` and each referenced data
folder to where those rules point, and records what it placed in
``rewii/riivolution.json`` so the mod can be updated and removed again.
"""
from __future__ import annotations

import fnmatch
import glob
import itertools
import json
import math
import posixpath
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from collections.abc import Callable, Sequence
from typing import Optional

from . import archive, fileops
from .errors import ReWiiError
from .fileops import copy_atomic, same_content
from .layout import BOOTMII_DIR, GAME_DIR_NAMES, REWII_DIR, RIIVOLUTION_DIR, WAD_DIR, DriveLayout, safe_name
from .progress import CancelToken, ProgressFn, Reporter

RECORD = "riivolution.json"
JUNK = {"__macosx", ".ds_store", "thumbs.db", "desktop.ini"}
MAX_MOD_BYTES = 8 * 1024 ** 3          # largest unpacked mod ReWii accepts
MAX_EXPANSIONS = 256                   # most spellings of one ``{$name}`` path that are listed
PROTECTED_TOPS = {REWII_DIR, BOOTMII_DIR, WAD_DIR}
PROTECTED_PREFIXES = (("private", "wii", "title"),)
"""Drive folders a mod may not put files into: ReWii's own records, BootMii files,
staged WADs and Wii saves. (``apps/`` and the rest of ``private/`` are allowed - mod
packs legitimately ship there - but a mod can never replace a different file that
already exists.)"""


class ModError(ReWiiError):
    """A mod is invalid or can't be installed/removed."""


# --------------------------------------------------------------------------- XML
@dataclass
class GameTarget:
    """One ``<id>`` element: game prefix (3-6 chars) and allowed region letters."""
    game: str
    regions: list[str] = field(default_factory=list)
    developer: str = ""

    def matches(self, game_id: str) -> bool:
        """Riivolution's rule: prefix match on ``game``, region = 4th char of the id."""
        gid = game_id.upper()
        if self.game and not gid.startswith(self.game.upper()):
            return False
        if self.regions and (len(gid) < 4 or gid[3] not in self.regions):
            return False
        if self.developer and len(gid) >= 6 and gid[4:6] != self.developer.upper():
            return False
        return True


@dataclass
class RiivoXml:
    """Parsed Riivolution XML."""
    path: Optional[Path]
    targets: list[GameTarget]
    externals: list[str]                          # resolved drive paths (POSIX, absolute)
    param_externals: list[list[str]] = field(default_factory=list)
    """Paths that use ``{$params}``: for each, every way it can expand (a name
    whose value can't be known in advance is left as ``{$name}``). The mod
    needs at least one of them."""

    @property
    def game_ids(self) -> list[str]:
        """Human-readable target list, e.g. ``['RMCE', 'RMCP']`` or ``['RMC']``."""
        out = []
        for t in self.targets:
            if t.regions:
                out += [t.game + r for r in t.regions]
            else:
                out.append(t.game or "*")
        return out

    def targets_game(self, game_id: str) -> bool:
        return not self.targets or any(t.matches(game_id) for t in self.targets)


def combine(root: str, attr: str) -> str:
    """Riivolution ``AbsolutePathCombine``: absolute if ``attr`` starts with '/'."""
    attr = attr.replace("\\", "/")
    joined = attr if attr.startswith("/") else posixpath.join(root, attr)
    norm = posixpath.normpath("/" + joined.lstrip("/"))
    return "/" if norm in (".", "//") else norm


def parse_xml(source: Path | str | bytes, xml_dir: str = "/riivolution") -> RiivoXml:
    """Parse a Riivolution XML file (path) or its text; raises :class:`ModError`."""
    path: Optional[Path] = None
    try:
        if isinstance(source, Path):
            path = source
            root = ET.parse(source).getroot()
        else:
            root = ET.fromstring(source)
    except (ET.ParseError, OSError, ValueError, LookupError) as e:
        raise ModError(f"XML doesn't parse: {e}") from e
    if root.tag != "wiidisc":
        raise ModError("not a Riivolution XML (root element must be <wiidisc>)")
    if root.get("version", "1") != "1":
        raise ModError("unsupported Riivolution XML version")
    xmlroot = combine(xml_dir, root.get("root", "")) if root.get("root") else xml_dir
    targets = []
    for idel in root.findall("id"):
        regions = [r.get("type", "").upper() for r in idel.findall("region") if r.get("type")]
        targets.append(GameTarget(idel.get("game", ""), regions, idel.get("developer", "")))
    values = _param_values(root, targets)
    externals: list[str] = []
    param_externals: list[list[str]] = []
    for p in root.findall("patch"):
        proot = combine(xmlroot, p.get("root", "")) if p.get("root") else xmlroot
        for el in p:
            for attr in ("external", "valuefile"):
                v = el.get(attr)
                if not v:
                    continue
                full = combine(proot, v)
                if el.tag in ("savegame", "dlc"):
                    continue      # folders the game creates/writes at runtime, not files the mod ships
                if "{$" in full:
                    param_externals.append(_expand(full, values))
                else:
                    externals.append(full)
    return RiivoXml(path, targets, externals, param_externals)


_PARAM = re.compile(r"\{\$([^}]*)\}")


def _param_values(root: ET.Element, targets: list[GameTarget]) -> dict[str, set[str]]:
    """Every value each ``{$name}`` can take for this XML. Missing names (and
    ``__ngid``, which differs per console) can't be known in advance."""
    vals: dict[str, set[str]] = {}
    for t in targets:
        g = t.game.upper()
        if len(g) >= 3:
            vals.setdefault("__gameid", set()).add(g[:3])
        regions = t.regions or ([g[3]] if len(g) >= 4 else [])
        if regions:
            vals.setdefault("__region", set()).update(regions)
        maker = t.developer.upper() or (g[4:6] if len(g) >= 6 else "")
        if maker:
            vals.setdefault("__maker", set()).add(maker)
    if targets and not all(len(t.game) >= 3 for t in targets):
        vals.pop("__gameid", None)        # a target matching any game: unknown
    if targets and not all(t.regions or len(t.game) >= 4 for t in targets):
        vals.pop("__region", None)
    if targets and not all(t.developer or len(t.game) >= 6 for t in targets):
        vals.pop("__maker", None)
    for prm in root.iter("param"):
        name = prm.get("name")
        if name and not name.startswith("__"):
            vals.setdefault(name, set()).add(prm.get("value", ""))
    return vals


def _replacer(sub: dict[str, str]) -> Callable[[re.Match[str]], str]:
    return lambda m: sub.get(m.group(1), m.group(0))


def _expand(path: str, values: dict[str, set[str]]) -> list[str]:
    """All the drive paths ``path`` can become; unknown names stay ``{$name}``
    (as do all of them when there would be too many spellings to list)."""
    names = sorted({n for n in _PARAM.findall(path) if n in values})
    if math.prod(len(values[n]) for n in names) > MAX_EXPANSIONS:
        names = []
    out: list[str] = []
    for combo in itertools.product(*(sorted(values[n]) for n in names)):
        sub = dict(zip(names, combo))
        p = combine("/", _PARAM.sub(_replacer(sub), path))
        if p not in out:
            out.append(p)
    return out


# --------------------------------------------------------------------------- sources
def _safe_extract(zpath: Path, dest: Path, progress: ProgressFn | None = None,
                  cancel: CancelToken | None = None) -> None:
    """Unpack a mod zip with :func:`rewii.core.archive.extract_zip` (path tricks,
    reserved names, duplicate names and oversized archives raise :class:`ModError`)."""
    try:
        archive.extract_zip(zpath, dest, max_total=MAX_MOD_BYTES, progress=progress, cancel=cancel)
    except archive.ArchiveError as e:
        raise ModError(str(e)) from e


def _find_base(folder: Path) -> tuple[Path, Path]:
    """Return ``(base, xml_folder)``: base is the folder treated as the drive root."""
    cands = [p for p in folder.rglob("*") if p.is_dir() and p.name.lower() == RIIVOLUTION_DIR
             and not any(x.lower() in JUNK for x in p.relative_to(folder).parts)
             and any(q.suffix.lower() == ".xml" for q in p.iterdir())]
    if cands:
        cands.sort(key=lambda p: len(p.parts))
        return cands[0].parent, cands[0]
    xmls = [p for p in folder.rglob("*.xml")
            if not any(x.lower() in JUNK for x in p.relative_to(folder).parts)]
    if not xmls:
        raise ModError("no Riivolution XML found in the mod")
    xmls.sort(key=lambda p: len(p.parts))
    return xmls[0].parent, xmls[0].parent


def _child_ci(folder: Path, name: str) -> Optional[Path]:
    """``folder/name``, matching ``name`` case-insensitively like FAT32 does."""
    p = folder / name
    if p.exists():
        return p
    try:
        low = name.lower()
        return next((c for c in folder.iterdir() if c.name.lower() == low), None)
    except OSError:
        return None


def _walk_ci(base: Path, parts: tuple[str, ...]) -> Optional[Path]:
    p: Optional[Path] = base
    for part in parts:
        p = _child_ci(p, part) if p is not None and p.is_dir() else None
        if p is None:
            return None
    return p


def _resolve_src(base: Path, xml_folder: Path, drive_path: str) -> Optional[Path]:
    """Map a drive path like ``/mymod/files`` to the mod source.

    Names are matched case-insensitively (the Wii reads them from FAT32, so mods
    made on Windows often disagree with their XML about case)."""
    rel = PurePosixPath(drive_path).relative_to("/")
    p = _walk_ci(base, rel.parts)
    if p is not None:
        return p
    # mods packed without the riivolution/ wrapper: relative to the XML's folder
    if rel.parts and rel.parts[0].lower() == RIIVOLUTION_DIR:
        return _walk_ci(xml_folder, rel.parts[1:])
    return None


def _match_ci(folder: Path, parts: tuple[str, ...]) -> list[tuple[tuple[str, ...], Path]]:
    """Entries under ``folder`` matching ``parts``, where an unknown ``{$name}``
    matches anything (it can be any text, even nothing, on the console)."""
    if not parts:
        return [((), folder)]
    head, rest = parts[0], parts[1:]
    if "{$" not in head:
        c = _child_ci(folder, head) if folder.is_dir() else None
        return [((c.name,) + r, q) for r, q in _match_ci(c, rest)] if c is not None else []
    # the text between the names, with "*" for each name (fnmatch never backtracks badly)
    rx = re.compile(fnmatch.translate("*".join(glob.escape(x) for x in _PARAM.split(head)[0::2])),
                    re.IGNORECASE)
    out: list[tuple[tuple[str, ...], Path]] = []
    if folder.is_dir():
        for c in sorted(folder.iterdir()):
            if c.name.lower() not in JUNK and rx.match(c.name):
                out += [((c.name,) + r, q) for r, q in _match_ci(c, rest)]
    return out


def _resolve_pattern(base: Path, xml_folder: Path, drive_path: str) -> list[tuple[str, Path]]:
    """``(drive path, source)`` for each entry in the mod a ``{$name}`` path can mean."""
    if "{$" not in drive_path:
        src = _resolve_src(base, xml_folder, drive_path)
        return [(drive_path, src)] if src is not None else []
    parts = PurePosixPath(drive_path).parts[1:]
    found = {"/" + "/".join(r): q for r, q in _match_ci(base, parts)}
    if parts and parts[0].lower() == RIIVOLUTION_DIR:
        for r, q in _match_ci(xml_folder, parts[1:]):
            found.setdefault("/" + "/".join((RIIVOLUTION_DIR,) + r), q)
    return sorted(found.items())


def _refuse_protected(parts: Sequence[str]) -> None:
    """Refuse a drive path (its components) that lies in a protected folder."""
    low = tuple(x.lower() for x in parts)
    hit = next((pre for pre in [(t,) for t in sorted(PROTECTED_TOPS)] + list(PROTECTED_PREFIXES)
                if low[:len(pre)] == pre), None)
    if hit is not None:
        raise ModError(f"the mod wants to put files into /{'/'.join(hit)}, which ReWii doesn't allow "
                       f"(/{'/'.join(parts)})")


def _check_drive_path(drive_path: str) -> None:
    """Refuse XML paths that leave the drive or point into protected folders."""
    parts = PurePosixPath(drive_path).parts[1:]
    try:
        if parts and archive.safe_parts("/".join(parts)) is None:
            raise archive.ArchiveError("empty")
    except archive.ArchiveError:
        raise ModError(f"the mod refers to an unsafe path: {drive_path!r}") from None
    _refuse_protected(parts)


# --------------------------------------------------------------------------- install
@dataclass
class InstallResult:
    """What :func:`install_mod` did."""
    name: str
    xmls: list[RiivoXml]
    placed: list[str]                  # drive paths (POSIX, relative to the root)
    warnings: list[str]


def _record_path(drive_root: Path) -> Path:
    return DriveLayout(drive_root).rewii / RECORD


def _load_record(drive_root: Path) -> dict:
    try:
        data = json.loads(_record_path(drive_root).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}


def _save_record(drive_root: Path, data: dict) -> None:
    p = _record_path(drive_root)
    fileops.write_atomic(p, json.dumps(data, indent=2))


def _record_paths(entry: object) -> list[str]:
    paths = entry.get("paths", []) if isinstance(entry, dict) else []
    return [x for x in paths if isinstance(x, str)] if isinstance(paths, list) else []


def _inside_drive(drive_root: Path, rel: str) -> Optional[Path]:
    """The file a record path names, or None if it isn't a plain path inside the drive."""
    try:
        parts = archive.safe_parts(rel)
    except archive.ArchiveError:
        return None
    if parts is None:
        return None
    p = drive_root.joinpath(*parts)
    root = drive_root.resolve()
    return p if p.resolve().is_relative_to(root) and p.resolve() != root else None


def _plan_tree(src: Path, dst: Path) -> list[tuple[Path, Path]]:
    """``(source file, target file)`` pairs for copying ``src`` (file or folder) to ``dst``."""
    if src.is_file():
        return [] if src.name.lower() in JUNK else [(src, dst)]
    return [(f, dst / f.relative_to(src)) for f in sorted(src.rglob("*"))
            if f.is_file() and not any(x.lower() in JUNK for x in f.relative_to(src).parts)]


def _check_conflicts(plan: list[tuple[Path, Path]], root: Path, rec: dict, name: str) -> None:
    """Raise before anything is written if the plan leaves the drive, enters a protected
    folder, or would replace a different file that isn't this mod's own.

    A file another installed mod put there is never replaced: that mod would stay listed
    but be broken (and removing this one later would take the shared file with it). The
    mod's own recorded files may be: adding it again updates it. FAT32 ignores case, so
    "MODA.XML" is another mod's "ModA.xml"."""
    rroot = root.resolve()
    own = {q.casefold() for q in _record_paths(rec.get(name))}
    owners = {q.casefold(): n for n, d in rec.items() if n != name for q in _record_paths(d)}
    for f, target in plan:
        if not target.resolve().is_relative_to(rroot):
            raise ModError(f"the mod refers to a path outside the drive: {target}")
        rel = target.relative_to(root)
        # every file is checked, not just the XML's paths: whole folders are copied
        _refuse_protected(rel.parts)
        if not target.exists() or (target.is_file() and same_content(f, target)):
            continue
        owner = owners.get(rel.as_posix().casefold())
        if owner:
            raise ModError(f"{rel.as_posix()} belongs to the installed mod \"{owner}\" and is "
                           f"different in this one. Remove \"{owner}\" first if you want this mod instead.")
        if rel.as_posix().casefold() not in own:
            raise ModError(f"{rel.as_posix()} is already on the drive and is different. Remove or "
                           "rename it first if you want this mod's version.")


def _copy_plan(plan: list[tuple[Path, Path]], root: Path, rep: Reporter | None = None) -> list[str]:
    """Copy every pair of ``plan`` (already checked by :func:`_check_conflicts`). If a copy
    fails or is cancelled midway, the files this call created are removed again.
    Returns the drive-relative POSIX paths placed."""
    placed: list[str] = []
    created: list[Path] = []
    try:
        for f, target in plan:
            if not target.exists():
                created.append(target)
            copy_atomic(f, target, rep, message=f"Copying {target.name}")
            placed.append(target.relative_to(root).as_posix())
    except BaseException:
        fileops.remove_quietly(created)
        raise
    return placed


def _open_mod(source: Path, scratch: Path, progress: ProgressFn | None = None,
              cancel: CancelToken | None = None) -> Path:
    """The folder holding the mod's files: ``source`` itself, or its zip unpacked into ``scratch``."""
    if source.is_file():
        if not zipfile.is_zipfile(source):
            raise ModError(f"{source.name} isn't a zip file or folder")
        _safe_extract(source, scratch, progress, cancel)
        return scratch
    if source.is_dir():
        return source
    raise ModError(f"{source} doesn't exist")


def _resolve_externals(xmls: list[RiivoXml], base: Path, xml_folder: Path) -> tuple[dict[str, Path], list[str]]:
    """Where each file the XMLs refer to is inside the mod: ``({drive path: source}, [missing])``."""
    copies: dict[str, Path] = {}
    missing: list[str] = []
    for x in xmls:
        for ext in x.externals:
            src = _resolve_src(base, xml_folder, ext)
            if src is None:
                missing.append(ext)
            else:
                _check_drive_path(ext)
                copies[ext] = src
        for group in x.param_externals:
            hits = [h for cand in group for h in _resolve_pattern(base, xml_folder, cand)]
            if not hits:
                missing.append(group[0])
            for ext, src in hits:
                _check_drive_path(ext)
                copies.setdefault(ext, src)
    return copies, missing


def _build_plan(layout: DriveLayout, base: Path, xml_folder: Path, xml_files: list[Path],
                copies: dict[str, Path]) -> list[tuple[Path, Path]]:
    """Every ``(file in the mod, target on the drive)`` pair to copy, one per drive path."""
    drive_root = layout.root
    plan: list[tuple[Path, Path]] = []
    for p in xml_files:
        try:
            archive.safe_parts(p.name)
        except archive.ArchiveError as e:
            raise ModError(str(e)) from e
        plan += _plan_tree(p, layout.riivolution / p.name)
    # copy whole top-level referenced folders when the mod ships them (keeps
    # files the XML reaches in ways we don't follow, e.g. from a game's own code)
    done: set[str] = set()
    for ext, src in sorted(copies.items()):
        parts = PurePosixPath(ext).parts
        top = "/" + parts[1] if len(parts) > 1 else ext
        if top.lower() == "/riivolution":
            top = "/" + "/".join(parts[1:3]) if len(parts) > 2 else ext
        top_src = _resolve_src(base, xml_folder, top)
        unit, unit_src = (top, top_src) if top_src is not None else (ext, src)
        if unit in done or any(unit.startswith(d + "/") for d in done):
            continue
        done.add(unit)
        dst = drive_root.joinpath(*PurePosixPath(unit).parts[1:])
        if dst.resolve() == drive_root.resolve():
            continue
        plan += _plan_tree(unit_src, dst)
    # one target per (case-insensitive) drive path
    uniq: dict[str, tuple[Path, Path]] = {}
    for f, target in plan:
        uniq.setdefault(str(target).lower(), (f, target))
    return list(uniq.values())


def _same_mod(entry: object, xml_names: list[str]) -> bool:
    """Is an installed mod (its record entry) the same mod as one with these XML files?
    Reinstalling or updating a mod replaces it; a different mod that merely came in a
    zip of the same name must not."""
    return isinstance(entry, dict) and {x.lower() for x in _strs(entry.get("xmls"))} == \
        {x.lower() for x in xml_names}


def _unique_mod_name(name: str, rec: dict, xml_names: list[str]) -> str:
    """The name to record the mod under: the existing entry's when this mod is already
    installed (whatever the case), else ``name``, or ``name (2)``, ``name (3)``... if a
    *different* mod already uses it - many mods ship as ``riivolution.zip`` or ``mod.zip``."""
    lowered = {k.lower(): k for k in rec}
    candidate, n = name, 1
    while True:
        key = lowered.get(candidate.lower())
        if key is None:
            return candidate
        if _same_mod(rec[key], xml_names):
            return key
        n += 1
        candidate = f"{name} ({n})"


def install_mod(source: Path, layout: DriveLayout | Path, *, progress: ProgressFn | None = None,
                cancel: CancelToken | None = None) -> InstallResult:
    """Install a Riivolution mod (zip or folder) onto a drive; adding a mod that is already
    installed updates it (files it no longer has are removed).

    Every XML must parse. Missing referenced files are warned about, not fatal.

    Nothing is written when the mod would replace a different file that isn't its own, or
    put a file into a protected folder (see :data:`PROTECTED_TOPS`); a copy that fails or is
    cancelled midway is rolled back.
    """
    layout = DriveLayout.of(layout)
    source, drive_root = Path(source), layout.require_root()
    with tempfile.TemporaryDirectory(prefix="rewii-mod-") as td:
        folder = _open_mod(source, Path(td), progress, cancel)
        base, xml_folder = _find_base(folder)
        xml_files = sorted(p for p in xml_folder.iterdir()
                           if p.is_file() and p.suffix.lower() == ".xml")
        xml_names = [p.name for p in xml_files]
        xmls = [parse_xml(p) for p in xml_files]
        warnings: list[str] = []
        copies, missing = _resolve_externals(xmls, base, xml_folder)
        if missing:
            warnings.append(f"{len(missing)} file(s) the XML refers to aren't in the mod, e.g. "
                            + ", ".join(sorted(missing)[:3]))
        plan = _build_plan(layout, base, xml_folder, xml_files, copies)
        rec = _load_record(drive_root)
        name = _unique_mod_name(safe_name(source.stem), rec, xml_names)
        before = _record_paths(rec.get(name))
        _check_conflicts(plan, drive_root, rec, name)
        rep = Reporter(progress, cancel, total=sum(f.stat().st_size for f, _ in plan))
        placed = sorted(set(_copy_plan(plan, drive_root, rep)))
        # record what is on the drive before anything else can fail
        rec[name] = {"xmls": xml_names, "paths": placed,
                     "games": sorted({g for x in xmls for g in x.game_ids})}
        _save_record(drive_root, rec)
        now = {q.casefold() for q in placed}
        _delete_recorded(drive_root, rec, name, [q for q in before if q.casefold() not in now])
    return InstallResult(name, xmls, placed, warnings)


# --------------------------------------------------------------------------- list / remove
def _strs(v: object) -> list[str]:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


@dataclass
class InstalledMod:
    """A mod on the drive. ``managed`` = installed by ReWii (removable)."""
    name: str
    xmls: list[str]
    games: list[str]
    paths: list[str]
    managed: bool


def list_installed_mods(layout: DriveLayout | Path) -> list[InstalledMod]:
    """Mods installed by ReWii plus any other XMLs found in ``riivolution/``."""
    drive_root = DriveLayout.of(layout).root
    rec = _load_record(drive_root)
    out = [InstalledMod(n, _strs(d.get("xmls")), _strs(d.get("games")), _record_paths(d), True)
           for n, d in sorted(rec.items())]
    known = {x.lower() for m in out for x in m.xmls}
    rdir = DriveLayout(drive_root).riivolution
    if rdir.is_dir():
        for p in sorted(rdir.iterdir()):
            if p.is_file() and p.suffix.lower() == ".xml" and p.name.lower() not in known:
                try:
                    games = parse_xml(p).game_ids
                except ModError:
                    games = []
                out.append(InstalledMod(p.stem, [p.name], games, [f"{RIIVOLUTION_DIR}/{p.name}"],
                                        False))
    return out


#: Drive folders holding the user's games and saves: a mod never puts files there
NEVER_MOD_TOPS = frozenset({*GAME_DIR_NAMES, "savegames", "saves"})


def _mod_could_own(rel: str) -> bool:
    """Could a mod's install have written ``rel``? (Not into a protected folder, a game
    folder or a save folder.)"""
    parts = PurePosixPath(rel).parts
    if not parts or parts[0].lower() in NEVER_MOD_TOPS:
        return False
    try:
        _refuse_protected(parts)
    except ModError:
        return False
    return True


def _delete_recorded(drive_root: Path, rec: dict, name: str, paths: list[str]) -> list[str]:
    """Delete ``paths`` (recorded for the mod ``name``) unless another mod uses them too,
    then prune the folders that became empty. Returns the removed paths."""
    # compared without regard to case, as FAT32 does: "modshared/FILES/A.BIN" recorded
    # by another mod is this mod's "ModShared/files/a.bin"
    others = {p.casefold() for n, d in rec.items() if n != name for p in _record_paths(d)}
    removed = []
    dirs: set[Path] = set()
    for rel in paths:
        if rel.casefold() in others:
            continue
        # the record lives on the drive, so it is untrusted: only ever delete plain
        # relative paths that stay inside the drive, and never anything a mod can't
        # have put there (games, saves, ReWii's and BootMii's files)
        if not _mod_could_own(rel):
            continue
        p = _inside_drive(drive_root, rel)
        if p is not None and p.is_file():
            p.unlink()
            removed.append(rel)
            dirs.update(p.parents)
    root = drive_root.resolve()
    riiv = DriveLayout(drive_root).riivolution.resolve()
    for d in sorted(dirs, key=lambda x: -len(x.parts)):
        rd = d.resolve()
        if rd == root or rd == riiv or root not in rd.parents:
            continue
        try:
            d.rmdir()
        except OSError:
            pass
    return removed


def remove_mod(layout: DriveLayout | Path, name: str) -> list[str]:
    """Remove a ReWii-installed mod's files (shared files used by other mods stay).

    Returns the removed paths. Empty folders left behind are pruned.
    """
    drive_root = DriveLayout.of(layout).root
    rec = _load_record(drive_root)
    if name not in rec:
        raise ModError(f"{name} wasn't installed by ReWii")
    removed = _delete_recorded(drive_root, rec, name, _record_paths(rec[name]))
    del rec[name]
    _save_record(drive_root, rec)
    return removed
