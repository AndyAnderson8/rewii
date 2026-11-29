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
folder to where those rules point, records what it placed in
``rewii/riivolution.json`` and keeps a copy of the mod in ``settings.mods_dir``.
"""
from __future__ import annotations

import filecmp
import json
import itertools
import posixpath
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from . import archive, fileops
from .config import Settings
from .fileops import copy_atomic
from .layout import BOOTMII_DIR, REWII_DIR, RIIVOLUTION_DIR, WAD_DIR, DriveLayout, safe_name
from .errors import ReWiiError

RECORD = "riivolution.json"
JUNK = {"__macosx", ".ds_store", "thumbs.db", "desktop.ini"}
MAX_MOD_BYTES = 8 * 1024 ** 3          # largest unpacked mod ReWii accepts
PROTECTED_TOPS = {REWII_DIR, BOOTMII_DIR, WAD_DIR}
PROTECTED_PREFIXES = (("private", "wii", "title"),)
"""Drive folders a mod's XML may not point into: ReWii's own records, BootMii/NAND
backups, staged WADs and Wii saves. (``apps/`` and the rest of ``private/`` are
allowed - mod packs legitimately ship there - but a mod can never replace a
different file that already exists.)"""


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
    patches: dict[str, str]                       # patch id -> resolved root (drive path)
    externals: list[str]                          # resolved drive paths (POSIX, absolute)
    savegame_paths: list[str] = field(default_factory=list)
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

    def top_dirs(self) -> set[str]:
        """First path components of all external paths (folders the mod needs)."""
        return {PurePosixPath(p).parts[1] for p in self.externals
                if len(PurePosixPath(p).parts) > 1}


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
    patches: dict[str, str] = {}
    externals: list[str] = []
    saves: list[str] = []
    param_externals: list[list[str]] = []
    for p in root.findall("patch"):
        proot = combine(xmlroot, p.get("root", "")) if p.get("root") else xmlroot
        patches[p.get("id", "")] = proot
        for el in p:
            for attr in ("external", "valuefile"):
                v = el.get(attr)
                if not v:
                    continue
                full = combine(proot, v)
                if el.tag in ("savegame", "dlc"):
                    # folders the game creates/writes at runtime, not files the mod ships
                    if "{$" not in full:
                        saves.append(full)
                elif "{$" in full:
                    param_externals.append(_expand(full, values))
                else:
                    externals.append(full)
    return RiivoXml(path, targets, patches, externals, saves, param_externals)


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
    """All the drive paths ``path`` can become; unknown names stay ``{$name}``."""
    names = sorted({n for n in _PARAM.findall(path) if n in values})
    out: list[str] = []
    for combo in itertools.product(*(sorted(values[n]) for n in names)):
        sub = dict(zip(names, combo))
        p = combine("/", _PARAM.sub(_replacer(sub), path))
        if p not in out:
            out.append(p)
    return out


# --------------------------------------------------------------------------- sources
def _safe_extract(zpath: Path, dest: Path) -> None:
    """Unpack a mod zip with :func:`rewii.core.archive.extract_zip` (path tricks,
    reserved names, duplicate names and oversized archives raise :class:`ModError`)."""
    try:
        archive.extract_zip(zpath, dest, max_total=MAX_MOD_BYTES)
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
    rx = re.compile("".join(".*" if i % 2 else re.escape(x)
                            for i, x in enumerate(_PARAM.split(head))), re.IGNORECASE | re.DOTALL)
    out: list[tuple[tuple[str, ...], Path]] = []
    if folder.is_dir():
        for c in sorted(folder.iterdir()):
            if c.name.lower() not in JUNK and rx.fullmatch(c.name):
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


def _check_drive_path(drive_path: str) -> None:
    """Refuse XML paths that leave the drive or point into protected folders."""
    parts = PurePosixPath(drive_path).parts[1:]
    try:
        if parts and archive.safe_parts("/".join(parts)) is None:
            raise archive.ArchiveError("empty")
    except archive.ArchiveError:
        raise ModError(f"the mod refers to an unsafe path: {drive_path!r}") from None
    low = tuple(x.lower() for x in parts)
    if parts and (low[0] in PROTECTED_TOPS or any(low[:len(pre)] == pre for pre in PROTECTED_PREFIXES)):
        raise ModError(f"the mod wants to write into /{parts[0]}, which ReWii doesn't allow "
                       f"({drive_path})")


# --------------------------------------------------------------------------- install
@dataclass
class InstallResult:
    """What :func:`install_mod` did."""
    name: str
    xmls: list[RiivoXml]
    placed: list[str]                  # drive paths (POSIX, relative to the root)
    warnings: list[str]
    library_copy: Optional[Path]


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


def _copy_plan(plan: list[tuple[Path, Path]], overwrite: bool, root: Path) -> list[str]:
    """Copy every pair of ``plan``. All conflicts are found *before* anything is
    written; if a copy fails midway the files this call created are removed again.
    Returns the drive-relative POSIX paths placed."""
    rroot = root.resolve()
    for _f, target in plan:
        if not target.resolve().is_relative_to(rroot):
            raise ModError(f"the mod refers to a path outside the drive: {target}")
    if not overwrite:
        for f, target in plan:
            if target.exists() and not (target.is_file() and filecmp.cmp(f, target, shallow=False)):
                raise ModError(f"{target.relative_to(root).as_posix()} already exists and is "
                               "different (another mod?); use overwrite to replace it")
    placed: list[str] = []
    created: list[Path] = []
    try:
        for f, target in plan:
            existed = target.exists()
            if not existed:
                created.append(target)
            copy_atomic(f, target)
            placed.append(target.relative_to(root).as_posix())
    except BaseException:
        fileops.remove_quietly(created)
        raise
    return placed


def _store_in_library(source: Path, lib: Path) -> Path:
    """Keep a copy of the mod at ``lib`` (replacing an older copy only once the new
    one is complete). A mod installed *from* its library copy is left untouched."""
    rs, rl = source.resolve(), lib.resolve()
    if rs == rl or rl in rs.parents:
        return lib
    lib.parent.mkdir(parents=True, exist_ok=True)
    tmp = lib.with_name(lib.name + fileops.NEW_SUFFIX)
    old = lib.with_name(lib.name + fileops.OLD_SUFFIX)
    for junk in (tmp, old):
        if junk.exists():
            shutil.rmtree(junk, ignore_errors=True)
    try:
        if source.is_file():
            tmp.mkdir()
            shutil.copyfile(source, tmp / source.name)
        else:
            shutil.copytree(source, tmp, copy_function=shutil.copyfile)
        if lib.exists():
            lib.rename(old)
        tmp.rename(lib)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        if old.exists() and not lib.exists():
            old.rename(lib)
        raise
    shutil.rmtree(old, ignore_errors=True)
    return lib


def _open_mod(source: Path, scratch: Path) -> Path:
    """The folder holding the mod's files: ``source`` itself, or its zip unpacked into ``scratch``."""
    if source.is_file():
        if not zipfile.is_zipfile(source):
            raise ModError(f"{source.name} isn't a zip file or folder")
        _safe_extract(source, scratch)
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


def _refuse_other_mods_files(plan: list[tuple[Path, Path]], drive_root: Path, rec: dict, name: str) -> None:
    """Files another installed mod put there are never replaced, not even with
    ``overwrite``: that mod would stay listed but be broken (and removing this
    one later would take the shared file with it). FAT32 ignores case, so
    "MODA.XML" is another mod's "ModA.xml"."""
    owners = {q.casefold(): n for n, d in rec.items() if n != name for q in _record_paths(d)}
    for f, target in plan:
        owner = owners.get(target.relative_to(drive_root).as_posix().casefold())
        if owner and target.exists() and not (target.is_file() and filecmp.cmp(f, target, shallow=False)):
            raise ModError(f"{target.relative_to(drive_root).as_posix()} belongs to the installed "
                           f"mod \"{owner}\" and is different in this one. Remove \"{owner}\" "
                           "first if you want this mod instead.")


def _same_mod(entry: object, xml_names: list[str]) -> bool:
    """Is an installed mod (its record entry) the same mod as one with these XML files?
    Reinstalling or updating a mod replaces it; a different mod that merely came in a
    zip of the same name must not."""
    return isinstance(entry, dict) and {x.lower() for x in _strs(entry.get("xmls"))} == \
        {x.lower() for x in xml_names}


def _library_xmls(lib: Path) -> list[str]:
    """XML file names in a mod's library copy (a zip or a folder)."""
    names: list[str] = []
    try:
        for p in lib.rglob("*"):
            if p.suffix.lower() == ".xml":
                names.append(p.name)
            elif p.suffix.lower() == ".zip":
                with zipfile.ZipFile(p) as z:
                    names += [PurePosixPath(n).name for n in z.namelist() if n.lower().endswith(".xml")]
    except (OSError, zipfile.BadZipFile):
        pass
    return names


def _unique_mod_name(name: str, rec: dict, xml_names: list[str], settings: Settings | None) -> str:
    """``name``, or ``name (2)``, ``name (3)``... if a *different* mod already uses it -
    many mods ship as ``riivolution.zip`` or ``mod.zip``."""
    lowered = {k.lower(): k for k in rec}
    candidate, n = name, 1
    while True:
        key = lowered.get(candidate.lower())
        taken_on_drive = key is not None and not _same_mod(rec[key], xml_names)
        lib = settings.mods_dir / candidate if settings is not None else None
        taken_in_library = (key is None and lib is not None and lib.exists()
                            and {x.lower() for x in _library_xmls(lib)} != {x.lower() for x in xml_names})
        if not taken_on_drive and not taken_in_library:
            return candidate
        n += 1
        candidate = f"{name} ({n})"


def install_mod(source: Path, layout: DriveLayout | Path, settings: Settings | None = None, *,
                name: str | None = None, game_id: str | None = None,
                overwrite: bool = False) -> InstallResult:
    """Install a Riivolution mod (zip or folder) onto a drive.

    Every XML must parse. With ``game_id`` (e.g. ``RMCE01``), a warning is added
    when no XML targets that game/region. Missing referenced files are warned
    about, not fatal. A copy of the mod is kept in ``settings.mods_dir``.

    Nothing is written when the mod conflicts with existing files (unless
    ``overwrite``) or points into a protected folder (``rewii/``, ``apps/``,
    ``bootmii/``, ``private/``, ``wad/``); a copy that fails midway is rolled back.
    """
    layout = DriveLayout.of(layout)
    source, drive_root = Path(source), layout.require_root()
    explicit_name = name is not None
    name = safe_name(name or source.stem)
    with tempfile.TemporaryDirectory(prefix="rewii-mod-") as td:
        folder = _open_mod(source, Path(td))
        base, xml_folder = _find_base(folder)
        xml_files = sorted(p for p in xml_folder.iterdir()
                           if p.is_file() and p.suffix.lower() == ".xml")
        xmls = [parse_xml(p) for p in xml_files]
        warnings: list[str] = []
        if game_id and not any(x.targets_game(game_id) for x in xmls):
            want = ", ".join(sorted({g for x in xmls for g in x.game_ids})) or "?"
            warnings.append(f"This mod is for {want}, not {game_id.upper()} (wrong game or "
                            "region); Riivolution won't offer it for that disc.")
        copies, missing = _resolve_externals(xmls, base, xml_folder)
        if missing:
            warnings.append(f"{len(missing)} file(s) the XML refers to aren't in the mod, e.g. "
                            + ", ".join(sorted(missing)[:3]))
        plan = _build_plan(layout, base, xml_folder, xml_files, copies)
        rec = _load_record(drive_root)
        if not explicit_name:
            name = _unique_mod_name(name, rec, [p.name for p in xml_files], settings)
        _refuse_other_mods_files(plan, drive_root, rec, name)
        placed = _copy_plan(plan, overwrite, drive_root)
        # record what is on the drive before anything else can fail
        rec[name] = {"xmls": [p.name for p in xml_files], "paths": sorted(set(placed)),
                     "games": sorted({g for x in xmls for g in x.game_ids}),
                     "source": str(source)}
        _save_record(drive_root, rec)
        lib: Optional[Path] = None
        if settings is not None:
            lib = _store_in_library(source, settings.mods_dir / name)
    return InstallResult(name, xmls, sorted(set(placed)), warnings, lib)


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


def remove_mod(layout: DriveLayout | Path, name: str) -> list[str]:
    """Remove a ReWii-installed mod's files (shared files used by other mods stay).

    Returns the removed paths. Empty folders left behind are pruned.
    """
    drive_root = DriveLayout.of(layout).root
    rec = _load_record(drive_root)
    if name not in rec:
        raise ModError(f"{name} wasn't installed by ReWii")
    # compared without regard to case, as FAT32 does: "modshared/FILES/A.BIN" recorded
    # by another mod is this mod's "ModShared/files/a.bin"
    others = {p.casefold() for n, d in rec.items() if n != name for p in _record_paths(d)}
    removed = []
    dirs: set[Path] = set()
    for rel in _record_paths(rec[name]):
        if rel.casefold() in others:
            continue
        # the record lives on the drive, so it is untrusted: only ever delete
        # plain relative paths that stay inside the drive
        p = _inside_drive(drive_root, rel)
        if p is None:
            continue
        if p.is_file():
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
    del rec[name]
    _save_record(drive_root, rec)
    return removed
