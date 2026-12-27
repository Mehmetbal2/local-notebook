import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent


_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _looks_absolute(raw: str) -> bool:
    """True for absolute paths written on any OS.

    On Windows, a POSIX path such as ``/Users/me/...`` (stored on a Mac) is not
    "absolute" for pathlib because it has no drive; treat it as absolute anyway so it
    is rebased instead of being glued onto the project root.
    """
    return raw.startswith(("/", "\\")) or bool(_WINDOWS_DRIVE_RE.match(raw)) or Path(raw).is_absolute()


def _resolve_from_root(raw_path: str | Path) -> Path:
    path = Path(raw_path).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (PROJECT_ROOT / path).resolve()


def safe_join(base: str | Path, *parts: str) -> Path:
    """Join untrusted path parts (an id, a file name) under `base`.

    Raises ValueError when the result would land outside `base`, e.g. through
    `..`, an absolute part or a symlink.
    """
    root = os.path.realpath(base)
    candidate = os.path.realpath(os.path.join(root, *[str(p) for p in parts]))
    if candidate != root and not candidate.startswith(root + os.sep):
        raise ValueError("path escapes its base directory")
    return Path(candidate)


_restricted: set[str] = set()


def _restrict_once(directory: Path) -> None:
    """Make a data folder owner-only (700), however it was created.

    The database (with API keys), uploads and backups live here. A folder that
    Docker or a file manager created is usually readable by every local user;
    closing it hides everything inside. Only done for folders this process owns.
    """
    key = str(directory)
    if key in _restricted:
        return
    _restricted.add(key)
    try:
        info = directory.stat()
        if hasattr(os, "getuid") and info.st_uid == os.getuid() and info.st_mode & 0o077:
            directory.chmod(0o700)
    except OSError:
        pass


def get_data_dir() -> Path:
    raw = os.getenv("LOCAL_NOTEBOOK_DATA_DIR", "").strip()
    if raw:
        data_dir = _resolve_from_root(raw)
    else:
        data_dir = (PROJECT_ROOT / "local-notebook-data").resolve()
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)  # owner-only when created
    _restrict_once(data_dir)
    return data_dir


def get_upload_dir() -> Path:
    raw = os.getenv("UPLOAD_DIR", "").strip()
    if raw and raw not in {"./uploads", "uploads"}:
        upload_dir = _resolve_from_root(raw)
    else:
        upload_dir = (get_data_dir() / "uploads").resolve()
    upload_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    _restrict_once(upload_dir)
    return upload_dir


def get_database_url() -> str:
    raw = os.getenv("DATABASE_URL", "").strip()
    if not raw or raw in {
        "sqlite+aiosqlite:///./local_notebook.db",
        "sqlite+aiosqlite:///local_notebook.db",
    }:
        db_file = (get_data_dir() / "local_notebook.db").resolve()
        return f"sqlite+aiosqlite:///{db_file.as_posix()}"

    if raw.startswith("sqlite") and "///" in raw:
        prefix, db_path_str = raw.split("///", 1)
        if not _looks_absolute(db_path_str):
            resolved_db = _resolve_from_root(db_path_str)
            resolved_db.parent.mkdir(parents=True, exist_ok=True)
            return f"{prefix}///{resolved_db.as_posix()}"
    return raw


def get_sqlite_db_path() -> str:
    db_url = get_database_url()
    if "///" in db_url:
        raw_path = db_url.split("///", 1)[-1]
        return str(_resolve_from_root(raw_path))
    return str((get_data_dir() / "local_notebook.db").resolve())


def get_milvus_uri() -> str:
    raw = os.getenv("MILVUS_URI", "").strip()
    if not raw:
        milvus_path = (get_data_dir() / "milvus.db").resolve()
        milvus_path.parent.mkdir(parents=True, exist_ok=True)
        return milvus_path.as_posix()

    if raw.startswith(("http://", "https://", "unix:")):
        return raw

    milvus_path = _resolve_from_root(raw)
    milvus_path.parent.mkdir(parents=True, exist_ok=True)
    return milvus_path.as_posix()


def to_portable_path(path: str | Path) -> str:
    """Convert a filesystem path into a universal path relative to PROJECT_ROOT."""
    resolved = _resolve_from_root(path)
    try:
        return resolved.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        try:
            return Path("local-notebook-data") .joinpath(
                resolved.relative_to(get_data_dir())
            ).as_posix()
        except ValueError:
            return resolved.as_posix()


def resolve_stored_path(
    stored_path: str | Path | None,
    project_id: str | None = None,
    file_name: str | None = None,
) -> str:
    """Resolve a stored file path universally across directories and machines."""
    if not stored_path:
        if project_id and file_name:
            return (get_upload_dir() / project_id / file_name).as_posix()
        return ""

    raw_str = str(stored_path).strip()
    if "\\" in raw_str:
        # Paths written on Windows use backslashes. Elsewhere a backslash can be part of a
        # file's own name, so an existing file with exactly this name is what was meant.
        for base in (PROJECT_ROOT, get_data_dir(), get_upload_dir(), BACKEND_DIR):
            literal = base / raw_str
            if literal.is_file():
                return literal.as_posix()
        raw_str = raw_str.replace("\\", "/")
    if ".." in raw_str.split("/"):
        # The app never stores such a path. Following it would leave the project's folder and
        # let a file name reach another user's documents or the app's own files.
        logger.warning("Refused a stored file path that points outside its folder")
        return (get_upload_dir() / ".refused").as_posix()
    candidate = Path(raw_str)

    # 1. Relative path -> resolve against PROJECT_ROOT, then DATA_DIR, then UPLOAD_DIR
    if not _looks_absolute(raw_str):
        for base in (PROJECT_ROOT, get_data_dir(), get_upload_dir(), BACKEND_DIR):
            resolved = (base / candidate).resolve()
            if resolved.exists():
                return resolved.as_posix()
        return (PROJECT_ROOT / candidate).resolve().as_posix()

    # 2. Absolute path that exists on this machine
    if candidate.is_absolute() and candidate.exists():
        return candidate.resolve().as_posix()

    # 3. Absolute path from a moved project directory or another machine -> rebase
    for marker in ("/local-notebook-data/", "/uploads/"):
        if marker in raw_str:
            suffix = raw_str.split(marker, 1)[1].lstrip("/")
            base = get_data_dir() if marker == "/local-notebook-data/" else get_upload_dir()
            rebased = (base / suffix).resolve()
            if rebased.exists():
                return rebased.as_posix()

    if project_id and file_name:
        fallback = (get_upload_dir() / project_id / Path(file_name).name).resolve()
        if fallback.exists():
            return fallback.as_posix()

    return candidate.as_posix()

