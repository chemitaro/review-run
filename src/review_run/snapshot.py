"""Private distribution directories. All child operations are relative to pinned descriptors."""

import ctypes
import os
import re
import stat
import sys
from contextlib import contextmanager
from pathlib import Path

from .backends.gemini_web import digest, encode, require, strict


def check(fd, mode, *, directory=False):
    info = os.fstat(fd)
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == mode and
            (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1),
            "snapshot_permissions", 20)
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        libc.acl_get_fd_np.restype = ctypes.c_void_p
        acl = ctypes.c_void_p(libc.acl_get_fd_np(fd, 0x00000100))  # ACL_TYPE_EXTENDED
        if acl:
            try:
                entry = ctypes.c_void_p()
                require(libc.acl_get_entry(acl, 0, ctypes.byref(entry)) != 0, "snapshot_acl", 20)
            finally:
                libc.acl_free(acl)
        else:
            import errno
            require(ctypes.get_errno() in (errno.ENOENT, errno.ENOTSUP), "snapshot_acl", 20)
    elif hasattr(os, "listxattr"):
        require(not any("posix_acl" in x for x in os.listxattr(fd)), "snapshot_acl", 20)


@contextmanager
def folder(path, parent=None, mode=None):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    path = Path(path)
    fd = os.open(path.anchor or ".", flags, dir_fd=parent)
    try:
        for part in path.parts[bool(path.anchor):]:
            require(part != "..", "unsafe_path", 20)
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        if mode is not None:
            check(fd, mode, directory=True)
        yield fd
    finally:
        os.close(fd)


def put(fd, name, raw):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags, 0o400, dir_fd=fd), "wb") as stream:
        check(stream.fileno(), 0o400)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def get(fd, name):
    require(Path(name).name == name, "unsafe_path", 20)
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd), "rb") as stream:
        check(stream.fileno(), 0o400)
        size = os.fstat(stream.fileno()).st_size
        require(size <= 4 * MIB, "snapshot_limit", 20)
        data = stream.read(size + 1)
        require(len(data) == size, "input_changed", 20)
        return data


def move(fd, src, dst):
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename, flag = libc.renameatx_np, 4  # RENAME_EXCL
    else:
        rename, flag = libc.renameat2, 1  # RENAME_NOREPLACE
    if rename(fd, os.fsencode(src), fd, os.fsencode(dst), flag):
        raise OSError(ctypes.get_errno(), "exclusive rename")
    os.fsync(fd)


@contextmanager
def building(parent, owner):
    with folder(parent.parent.parent) as root:
        try:
            os.mkdir("previews", 0o700, dir_fd=root)
            os.fsync(root)
        except FileExistsError:
            pass
        with folder("previews", root, 0o700) as previews:
            os.mkdir(parent.name, 0o700, dir_fd=previews)
            os.fsync(previews)
            with folder(parent.name, previews, 0o700) as fd:
                put(fd, "owner.json", encode(owner))
                os.mkdir("building", 0o700, dir_fd=fd)
                os.fsync(fd)
                with folder("building", fd, 0o700) as dest:
                    yield fd, dest
                    os.fchmod(dest, 0o500)
                    os.fsync(dest)
                move(fd, "building", "input")


def verify(parent, token):
    require(re.fullmatch("[a-f0-9]{32}", parent.name), "stale_preview", 20)
    with folder(parent, mode=0o700) as fd, folder("input", fd, 0o500) as src:
        raw = get(src, "manifest.json")
        require(digest(raw) == token, "input_changed", 20)
        m = strict(raw)
        owner = strict(get(fd, "owner.json"))
        require(digest(encode(owner)) == m["owner_hash"], "snapshot_owner", 20)
        require(owner["series"] == m["series"] and owner["id"] == parent.name and
                owner["version"] == m["version"] == 1, "stale_preview", 20)
        hashes = dict(m["snapshots"], **{"prompt.md": m["prompt_hash"]})
        for n, item in enumerate(m.get("followups", []), 2):
            require(item["prompt"] == str(parent / f"input/prompt-{n}.md"), "input_changed", 20)
            hashes[f"prompt-{n}.md"] = item["prompt_hash"]
        require(set(m["snapshots"]) <= {"campaign.json", "prior.json"} and
                m["prompt"] == str(parent / "input/prompt.md"), "input_changed", 20)
        name, end = "", 0
        for i, item in enumerate(m["files"]):
            if item.get("first_line", 2) == 2:  # It starts a file. Later copies in a bundle share that file.
                name, end = f"read-{i}.txt", 0
            require(item["id"] == i and item["path"] == str(parent / "input" / name)
                    and item.get("first_line", 2) == end + 2
                    and hashes.get(name, item["sha256"]) == item["sha256"], "input_changed", 20)
            end = item.get("last_line", 0)
            hashes[name] = item["sha256"]
        require(set(os.listdir(src)) == hashes.keys() | {"manifest.json"}, "snapshot_contents", 20)
        for name, expected in hashes.items():
            require(digest(get(src, name)) == expected, "input_changed", 20)
        return m


MIB = 1024**2
RESERVE = 20 * MIB


@contextmanager
def allocations(home):
    import fcntl
    import secrets

    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with folder(home) as fd:
        # Separate exclusive creation from opening a concurrent winner. On Darwin
        # simultaneous O_CREAT | O_NOFOLLOW opens can return ENOENT to a loser.
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            lock = os.open("snapshot.lock", flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
        except (FileExistsError, FileNotFoundError):
            lock = os.open("snapshot.lock", flags, dir_fd=fd)
        with os.fdopen(lock, "r+"):
            check(lock, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                raw = get(fd, "snapshots.json")
            except FileNotFoundError:
                raw = b"{}"
            entries = strict(raw)
            yield entries
            data = encode(entries)
            if data != raw:
                tmp = ".alloc-" + secrets.token_hex(16)
                try:
                    put(fd, tmp, data)
                    os.replace(tmp, "snapshots.json", src_dir_fd=fd, dst_dir_fd=fd)
                    os.fsync(fd)
                finally:
                    try:
                        os.unlink(tmp, dir_fd=fd)
                    except FileNotFoundError:
                        pass


def reserve(cfg, series, home):
    import secrets
    import shutil
    import time

    device = cfg.review_dir.stat().st_dev
    with allocations(home) as entries:
        rows = list(entries.values())
        require(len(rows) < 32 and sum(e["series"] == series for e in rows) < 4 and
                sum(e["state"] == "building" for e in rows) < 4, "snapshot_busy", 20)
        held = sum(RESERVE - e.get("bytes", 0) for e in rows if e["device"] == device)
        require(shutil.disk_usage(cfg.review_dir).free >= 1024 * MIB + held + RESERVE, "snapshot_space", 20)
        while True:
            key = secrets.token_hex(16)
            if key not in entries and not os.path.lexists(cfg.review_dir / "previews" / key):
                break
        entries[key] = dict(id=key, version=1, series=series, repo=str(cfg.repo_root),
                            review_dir=str(cfg.review_dir), device=device, created=time.time(), state="building")
        return entries[key].copy()


def remove_input(parent, owner, *, partial=False):
    with folder(parent, mode=0o700) as fd:
        require(strict(get(fd, "owner.json")) == owner, "snapshot_owner", 20)
        names = set(os.listdir(fd)) & {"building", "input", "deleting"}
        if not names:
            return
        require(len(names) == 1, "snapshot_contents", 20)
        name = names.pop()
        require(partial or name != "building", "snapshot_conflict", 20)
        with folder(name, fd) as src:
            mode = stat.S_IMODE(os.fstat(src).st_mode)
            require(mode == 0o500 or (mode == 0o700 and name != "input"), "snapshot_permissions", 20)
            check(src, mode, directory=True)
            files = os.listdir(src)
            for file in files:
                require(file in {"prompt.md", "manifest.json", "campaign.json", "prior.json"} or
                        re.fullmatch(r"read-[0-9]{1,3}\.txt|prompt-[0-9]\.md", file), "snapshot_contents", 20)
                get(src, file)
            if name != "deleting":
                move(fd, name, "deleting")
            os.fchmod(src, 0o700)
            for file in files:
                os.unlink(file, dir_fd=src)
            os.fsync(src)
        os.rmdir("deleting", dir_fd=fd)
        os.fsync(fd)


@contextmanager
def allocation(cfg, series):
    from .review_queue import home
    from .backends.gemini_web import Stop

    try:
        location = home()
        owner = reserve(cfg, series, location)
        key = owner["id"]
        parent = cfg.review_dir / "previews" / key
        result = {}
        try:
            yield owner, result
            with allocations(location) as entries:
                require(entries[key] == owner, "snapshot_owner", 20)
                entries[key].update(state="sealed", **result)
        except BaseException:
            if os.path.lexists(parent):
                remove_input(parent, owner, partial=True)
            with allocations(location) as entries:
                if entries.get(key) == owner:
                    del entries[key]
            raise
    except OSError:
        raise Stop("snapshot_io") from None
