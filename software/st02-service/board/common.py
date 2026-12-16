"""Shared fixed paths and integrity checks for the R5 Fit-01 single-card kit."""
from contextlib import contextmanager
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess

from transaction import Stop, expect
from b2_base import Tree, Entry, LiveBoard, STATE

UNIT = "libreyurituner-b2.service"
BASE = "etc/systemd/system/" + UNIT
DROP = BASE + ".d/"
MON = DROP + "70-monitor-02.conf"
SYM = DROP + "71-symbols-live.conf"
GATE = DROP + "80-dfx2-fit01.conf"
OLD = "opt/libreyurituner/b2-monitor-02"
SERVICE = "/" + OLD + "/service"
STATIONS = "/opt/libreyurituner/b2-v1/ps/service/stations/stations.tsv"
APP = "opt/libreyurituner/dfx-st-02"
FW_ID = "yuri-dfx-st-02"
FW = "usr/lib/firmware/" + FW_ID
BACKUP = STATE + "/dfx-st-02"
STATEFILE = BACKUP + "/state.json"
BOOT, HWH = "boot/BOOT.BIN", "opt/libreyuridtv/b2/system.hwh"
HOLD = "run/yuri-monitor-02-boot-pending"
OWNER = "/run/yuri-dfx2-owner.lock"
RF = "/run/lock/libreyuridtv-rf.lock"
MAINT = "/run/lock/yuri-monitor-02-maintenance.lock"
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
SLOT = "run/yuri-dfx2-state.json"
MANAGER = Path("/sys/class/fpga_manager/fpga0")
FLAGS = ["--stations", STATIONS, "--nhk-opt-in", "--fast-switch", "--symbols"]
RECEIVER = [SERVICE + "/yuritunerd", "--hardware", SERVICE + "/board/worker.py", *FLAGS]
LAUNCH = ["/" + APP + "/yuritunerd", "--hardware", "/" + APP + "/stworker.py", *FLAGS, "--dfx-st"]
HERE = Path(__file__).resolve().parent


def digest(data):
    return sha256(data).hexdigest()


def encode(record):
    return (json.dumps(record, sort_keys=True, indent=2) + "\n").encode()


def run(*args):
    result = subprocess.run(args, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
                            capture_output=True, text=True, timeout=30)
    expect(result.returncode == 0, f"{args[0]}: {result.stderr.strip()}")
    return result.stdout.strip()


def prop(key):
    return run("systemctl", "show", "--value", "-p", key, UNIT)


@contextmanager
def lock(path):
    # O_RDONLY is intentional: the pre-existing RF lock can belong to the platform's regular user.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        info = os.fstat(fd)
        expect(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        expect(os.path.samestat(info, os.lstat(path)), "lock changed")
        yield fd
    finally:
        os.close(fd)


def check_files(tree, entries):
    for name, want in entries.items():
        item = tree.snapshot(name)
        expect(item and not item.entry.directory and digest(item.entry.data) == want, "mismatch: " + name)
        if not name.startswith("boot/"):
            expect(item.entry.uid == 0 and not item.entry.mode & 0o022, "writable by non-root: " + name)


def secure_dir(tree, path, *, create=False, mode=0o755):
    name = ""
    for part in path.split("/"):
        name = (name + "/" if name else "") + part
        item = tree.snapshot(name)
        if item is None and create and name == path:
            tree.mkdir(path, Entry(0, 0, mode, None), lambda *_: None)
            item = tree.snapshot(name)
        expect(item and item.entry.directory and item.entry.uid == 0 and not item.entry.mode & 0o022,
               "unsafe directory: " + name)


def put(tree, name, data, replace=False, mode=0o644):
    tree.write(name, data, attrs=Entry(0, 0, mode, data), replace=replace)


def check_layout(tree, manifest, gate):
    check_files(tree, manifest["unchanged"])
    directory = tree.root / DROP
    allowed = {Path(p).name for p in ([MON, SYM, GATE] if gate else [MON, SYM])}
    expect({p.name for p in directory.glob("*.conf")} == allowed, "unexpected service overrides")
    expect((tree.root / STATIONS[1:]).is_file(), "missing original station library")


def platform():
    expect(os.geteuid() == 0 and sys_isolated(), "use isolated root interpreter")
    board = LiveBoard()
    board.identify()
    expect(board.mount_info() and not board.root_read_only, "need original RO boot and RW root")
    expect(Path("/lib/firmware").resolve(strict=True) == Path("/usr/lib/firmware"), "firmware layout")
    return board


def sys_isolated():
    import sys
    return sys.flags.isolated and sys.flags.dont_write_bytecode


def idle_clients(board):
    board.require_idle()
    expect(not run("ss", "-Htn", "state", "established", "(", "sport", "=", ":21520", ")"),
           "receiver client still connected")
