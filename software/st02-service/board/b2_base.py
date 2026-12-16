"""Runtime subset of the LibreYuriTuner B2 tree and board guards. No installer."""
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import json
import os
from pathlib import Path, PurePosixPath
import platform
import stat
import struct
import subprocess
import uuid

STATE = "var/lib/libresdr/b2-online"
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
class Stop(ValueError):
    """An actionable refusal; never substitute a different baseline."""


@dataclass(frozen=True)
class Entry:
    uid: int
    gid: int
    mode: int
    data: bytes | None  # None means a directory

    @property
    def metadata(self):
        return self.uid, self.gid, self.mode

    @property
    def directory(self):
        return self.data is None


@dataclass(frozen=True)
class Snapshot:
    entry: Entry
    device: int
    inode: int


def path_parts(name):
    value = PurePosixPath(name)
    if not value.parts or value.is_absolute() or ".." in value.parts or "\\" in name or str(value) != name:
        raise Stop("unsafe managed path: " + name)
    return value.parts


def invoke(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=15, env={**os.environ, "LC_ALL": "C"})
    if result.returncode:
        raise Stop(f"{args[0]} failed ({result.returncode}): {result.stderr.strip()}")
    return result.stdout.strip()


class LiveBoard:
    def identify(self):
        info = json.loads(Path("/etc/pynq-libresdr-release").read_bytes())
        expected = {"project": "PYNQ-LibreSDR", "version": "0.1.0-rc.1", "codename": "Yuri",
                    "board": "LibreSDR Rev.5", "architecture": "armhf", "rf_profile": "ad9361",
                    "kernel_release": "5.15.36-libresdr-pynq"}
        release = platform.freedesktop_os_release()
        if any(info.get(k) != v for k, v in expected.items()) or (
            release.get("ID"), release.get("VERSION_ID"), release.get("BUILD_ID"),
            release.get("UBUNTU_CODENAME")
        ) != ("pynqlinux", "3.0", "0.1.0-rc.1", "jammy"):
            raise Stop("this package is only for Yuri 0.1.0-rc.1 / AD9361")
        if (platform.machine(), struct.calcsize("P"), platform.release()) != (
                "armv7l", 4, expected["kernel_release"]):
            raise Stop("wrong running kernel/architecture")
        if b"libresdr,rev5" not in Path("/proc/device-tree/compatible").read_bytes().split(b"\0"):
            raise Stop("running device tree does not identify LibreSDR Rev.5")
        if not Path("/run/systemd/system").is_dir():
            raise Stop("requires the running Yuri system (not a host or chroot)")

    def mount_info(self):
        def read_mount(path, source, fstype):
            device = Path(source).stat()
            if not stat.S_ISBLK(device.st_mode):
                raise Stop("Not an SD block device: " + source)
            device_id = f"{os.major(device.st_rdev)}:{os.minor(device.st_rdev)}"
            mounts = json.loads(invoke(["/usr/bin/findmnt", "--json", "--target", path,
                                       "-o", "TARGET,SOURCE,FSTYPE,OPTIONS,MAJ:MIN"]))["filesystems"]
            # The running root may be named /dev/root rather than /dev/mmcblk0p2.
            if (len(mounts) != 1 or tuple(mounts[0].get(k) for k in ("target", "fstype", "maj:min"))
                    != (path, fstype, device_id)):
                raise Stop(path + " is not the expected SD partition")
            flags = set(mounts[0]["options"].split(","))
            if len(flags & {"ro", "rw"}) != 1:
                raise Stop("cannot determine the mount state of " + path)
            return "ro" in flags
        self.root_read_only = read_mount("/", "/dev/mmcblk0p2", "ext4")
        return read_mount("/boot", "/dev/mmcblk0p1", "vfat")

    def require_idle(self):
        # Same read-only IIO checks as the existing Yuri RF updater.
        if invoke(["/usr/bin/ss", "-Htn", "state", "established", "(", "sport", "=", ":30431", ")"]):
            raise Stop("close SDR++ / LibreYuriDTV and all remote IIO clients first")
        expected = {"cf-ad9361-dds-core-lpc", "cf-ad9361-lpc"}
        found = set()
        for device in Path("/sys/bus/iio/devices").glob("iio:device*"):
            if not (device / "name").is_file():
                continue
            name = (device / "name").read_text().strip()
            if name in expected:
                if name in found or (device / "buffer/enable").read_text().strip() != "0":
                    raise Stop("IIO buffer is active or ambiguous: " + name)
                found.add(name)
        if found != expected:
            raise Stop("cannot verify both local IIO buffers are inactive")

class Tree:
    """Operate relative to opened directories, never follow managed symlinks."""
    def __init__(self, root):
        self.root = root

    @contextmanager
    def parent(self, name):
        *parents, leaf = path_parts(name)
        fd = os.open(self.root, DIR)
        try:
            for dirname in parents:
                next_fd = os.open(dirname, DIR, dir_fd=fd)
                os.close(fd)
                fd = next_fd
            yield fd, leaf
        finally:
            os.close(fd)

    @staticmethod
    def at(fd, leaf):
        info = os.stat(leaf, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            data = None
        elif stat.S_ISREG(info.st_mode):
            with os.fdopen(os.open(leaf, FILE, dir_fd=fd), "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise Stop("managed file changed type: " + leaf)
                data = stream.read()
        else:
            raise Stop("managed path is not a normal directory or file: " + leaf)
        return Snapshot(Entry(info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode), data),
                        info.st_dev, info.st_ino)

    def snapshot(self, name):
        try:
            with self.parent(name) as (fd, leaf):
                return self.at(fd, leaf)
        except FileNotFoundError:
            return None

    def data(self, name):
        node = self.snapshot(name)
        if node is None or node.entry.directory:
            raise Stop("required file is missing: " + name)
        return node.entry.data

    def mkdir(self, name, entry, published):
        with self.parent(name) as (fd, leaf):
            os.mkdir(leaf, 0o700, dir_fd=fd)
            published(name, os.stat(leaf, dir_fd=fd, follow_symlinks=False))
            child = os.open(leaf, DIR, dir_fd=fd)
            try:
                os.fchown(child, entry.uid, entry.gid)
                os.fchmod(child, entry.mode)
                os.fsync(child)
            finally:
                os.close(child)
            os.fsync(fd)
        self.require_entry(name, entry)

    def write(self, name, data, *, attrs=None, replace=False, published=lambda *_: None):
        with self.parent(name) as (fd, leaf):
            tmp = ".b2-" + uuid.uuid4().hex
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(tmp, flags, 0o600, dir_fd=fd), "wb") as stream:
                try:
                    stream.write(data)
                    stream.flush()
                    if attrs is not None:
                        os.fchown(stream.fileno(), attrs.uid, attrs.gid)
                        os.fchmod(stream.fileno(), attrs.mode)
                    os.fsync(stream.fileno())
                    info = os.fstat(stream.fileno())
                    # Reopen instead of trusting the bytes accepted by write().
                    staged = self.at(fd, tmp)
                    if (staged.device, staged.inode, staged.entry.data) != (info.st_dev, info.st_ino, data):
                        raise OSError("staged readback differs: " + name)
                    if replace:
                        os.replace(tmp, leaf, src_dir_fd=fd, dst_dir_fd=fd)
                    else:
                        os.link(tmp, leaf, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                    published(name, info)
                    os.fsync(fd)
                    actual = self.at(fd, leaf).entry
                    if actual.data != data or attrs is not None and actual.metadata != attrs.metadata:
                        raise OSError("installed readback differs: " + name)
                finally:
                    try:
                        os.unlink(tmp, dir_fd=fd)
                    except FileNotFoundError:
                        pass

    def require_entry(self, name, wanted):
        current = self.snapshot(name)
        if current is None or current.entry != wanted:
            raise Stop("installed readback differs: " + name)

    def remove(self, name, *, directory, keep_nonempty):
        with self.parent(name) as (fd, leaf):
            if directory:
                try:
                    os.rmdir(leaf, dir_fd=fd)
                except OSError as exc:
                    if keep_nonempty and exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
                        return False
                    raise
            else:
                os.unlink(leaf, dir_fd=fd)
            os.fsync(fd)
        if self.snapshot(name) is not None:
            raise Stop("rollback removal did not verify: " + name)
        return True
