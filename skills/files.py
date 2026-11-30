"""Find, open, move, delete files; cleanup helpers."""
import hashlib
import os
import shutil
import tempfile
import time
from pathlib import Path

from send2trash import send2trash

from core.tools import tool

HOME = Path.home()
SKIP_DIRS = {"appdata", ".venv", "venv", "node_modules", "__pycache__", ".git", ".cache", "site-packages",
             "$recycle.bin", ".vscode", ".claude"}


def _known_folders() -> dict[str, Path]:
    out = {}
    for name in ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]:
        for base in [HOME / "OneDrive", HOME]:
            p = base / name
            if p.exists():
                out[name.lower()] = p
                break
    out["home"] = HOME
    return out


def search_roots() -> list[Path]:
    """Every user folder worth searching - both the OneDrive copies and the local ones."""
    roots = []
    for name in ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]:
        for base in [HOME / "OneDrive", HOME]:
            p = base / name
            if p.exists() and p not in roots:
                roots.append(p)
    return roots


def _resolve(path: str) -> Path:
    p = path.strip().strip('"')
    folders = _known_folders()
    if p.lower() in folders:
        return folders[p.lower()]
    first, _, rest = p.replace("\\", "/").partition("/")
    if first.lower() in folders:
        return folders[first.lower()] / rest
    return Path(os.path.expandvars(os.path.expanduser(p)))


def _walk(root: Path, max_files=200_000):
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
        for f in filenames:
            n += 1
            if n > max_files:
                return
            yield Path(dirpath) / f


def _size(n: float) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


@tool("find_files", "Search for files or folders by name in the user's folders (Desktop, Documents, Downloads, etc.).",
      {"name": {"type": "string", "description": "Part of the file name, e.g. 'resume' or '.pdf'"},
       "folder": {"type": "string", "description": "Optional folder to search, e.g. 'downloads' or a full path"}},
      ["name"])
def find_files(name: str, folder: str | None = None):
    roots = [_resolve(folder)] if folder else search_roots()
    needle = name.lower()
    hits = []
    for root in roots:
        for f in _walk(root):
            if needle in f.name.lower():
                try:
                    hits.append((f.stat().st_mtime, f))
                except OSError:
                    continue
    hits.sort(reverse=True)
    if not hits:
        return f"No files matching '{name}'."
    return "Found (newest first):\n" + "\n".join(
        f"{i + 1}. {f}  ({_size(f.stat().st_size)}, modified {time.strftime('%d %b %Y', time.localtime(m))})"
        for i, (m, f) in enumerate(hits[:15])) + (f"\n...and {len(hits) - 15} more." if len(hits) > 15 else "")


@tool("open_file", "Open a file or folder with its default program.",
      {"path": {"type": "string"}}, ["path"],
      confirm=lambda path: (f"I'll open {Path(path).name or path}.", f"Path: {path}"))
def open_file(path: str):
    p = _resolve(path)
    if not p.exists():
        return f"{p} does not exist."
    os.startfile(p)
    return f"Opened {p}"


@tool("move_file", "Move or rename a file/folder.",
      {"source": {"type": "string"}, "destination": {"type": "string", "description": "Target folder or new full path"}},
      ["source", "destination"],
      confirm=lambda source, destination: (f"I'll move {Path(source).name} to {destination}.",
                                           f"{source}  ->  {destination}"))
def move_file(source: str, destination: str):
    src, dst = _resolve(source), _resolve(destination)
    if not src.exists():
        return f"{src} does not exist."
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        return f"{dst} already exists; not overwriting."
    shutil.move(str(src), str(dst))
    return f"Moved to {dst}"


@tool("delete_file", "Delete a file or folder by sending it to the Recycle Bin (recoverable).",
      {"path": {"type": "string"}}, ["path"],
      confirm=lambda path: (f"I'll move {Path(path).name} to the Recycle Bin.", f"Path: {path}"))
def delete_file(path: str):
    p = _resolve(path)
    if not p.exists():
        return f"{p} does not exist."
    if p in _known_folders().values() or p == p.anchor or len(p.parts) <= 2:
        return "Refusing to delete a top-level or system folder."
    send2trash(str(p))
    return f"Sent {p} to the Recycle Bin."


@tool("create_folder", "Create a new folder.",
      {"path": {"type": "string", "description": "e.g. 'documents/Projects/New'"}}, ["path"],
      confirm=lambda path: f"I'll create the folder {path}.")
def create_folder(path: str):
    p = _resolve(path)
    p.mkdir(parents=True, exist_ok=True)
    return f"Created {p}"


# ---------------------------------------------------------------- cleanup
@tool("find_large_files", "Find the biggest files, to help free up disk space.",
      {"folder": {"type": "string", "description": "Folder to scan; default = all user folders"},
       "min_mb": {"type": "number", "description": "Minimum size in MB (default 100)"}})
def find_large_files(folder: str | None = None, min_mb: float = 100):
    roots = [_resolve(folder)] if folder else search_roots()
    big = []
    for root in roots:
        for f in _walk(root):
            try:
                s = f.stat().st_size
            except OSError:
                continue
            if s >= min_mb * 2**20:
                big.append((s, f))
    big.sort(reverse=True)
    if not big:
        return f"No files over {min_mb:g} MB found."
    total = sum(s for s, _ in big)
    return f"{len(big)} files over {min_mb:g} MB, {_size(total)} total. Largest:\n" + \
        "\n".join(f"{i + 1}. {f} ({_size(s)})" for i, (s, f) in enumerate(big[:15]))


@tool("find_duplicate_files", "Find duplicate files (identical content) in a folder.",
      {"folder": {"type": "string", "description": "e.g. 'downloads' or 'pictures'"}}, ["folder"])
def find_duplicate_files(folder: str):
    by_size: dict[int, list[Path]] = {}
    for f in _walk(_resolve(folder)):
        try:
            s = f.stat().st_size
        except OSError:
            continue
        if s > 1024:
            by_size.setdefault(s, []).append(f)
    groups = []
    for s, files in by_size.items():
        if len(files) < 2:
            continue
        by_hash: dict[str, list[Path]] = {}
        for f in files:
            try:
                h = hashlib.md5()
                with open(f, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        h.update(chunk)
                by_hash.setdefault(h.hexdigest(), []).append(f)
            except OSError:
                continue
        groups += [(s, g) for g in by_hash.values() if len(g) > 1]
    if not groups:
        return "No duplicates found."
    groups.sort(key=lambda x: -x[0] * (len(x[1]) - 1))
    wasted = sum(s * (len(g) - 1) for s, g in groups)
    lines = [f"{len(groups)} sets of duplicates, {_size(wasted)} could be freed:"]
    for s, g in groups[:10]:
        lines.append(f"- {_size(s)} each: " + " | ".join(str(p) for p in g))
    return "\n".join(lines)


def _temp_size():
    total = 0
    for f in _walk(Path(tempfile.gettempdir())):
        try:
            total += f.stat().st_size
        except OSError:
            pass
    return total


@tool("clear_temp_files", "Delete temporary files older than a day from the Windows temp folder to free space.",
      confirm=lambda: f"I'll delete old temporary files, about {_size(_temp_size())}. Files in use will be skipped.")
def clear_temp_files():
    root = Path(tempfile.gettempdir())
    cutoff = time.time() - 86400
    freed = 0
    for f in list(_walk(root)):
        try:
            if "claude" in str(f).lower():
                continue
            st = f.stat()
            if st.st_mtime < cutoff:
                f.unlink()
                freed += st.st_size
        except OSError:
            continue
    return f"Freed {_size(freed)}."


@tool("empty_recycle_bin", "Permanently empty the Recycle Bin.",
      confirm="I'll permanently empty the Recycle Bin. This can't be undone.")
def empty_recycle_bin():
    import subprocess
    subprocess.run(["powershell", "-NoProfile", "-Command", "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"],
                   capture_output=True, creationflags=0x08000000)
    return "Recycle Bin emptied."
