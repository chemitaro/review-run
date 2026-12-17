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
        return stream.read()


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
        require(owner["series"] == m["series"] and owner["id"] == parent.name and
                owner["version"] == m["version"] == 1, "stale_preview", 20)
        hashes = dict(m["snapshots"], **{"prompt.md": m["prompt_hash"]})
        require(set(m["snapshots"]) <= {"campaign.json", "prior.json"} and
                m["prompt"] == str(parent / "input/prompt.md"), "input_changed", 20)
        for i, item in enumerate(m["files"]):
            name = f"read-{i}.txt"
            require(item["id"] == i and item["path"] == str(parent / "input" / name), "input_changed", 20)
            hashes[name] = item["sha256"]
        require(set(os.listdir(src)) == hashes.keys() | {"manifest.json"}, "snapshot_contents", 20)
        for name, expected in hashes.items():
            require(digest(get(src, name)) == expected, "input_changed", 20)
        return m
