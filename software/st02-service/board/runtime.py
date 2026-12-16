"""R5 service gate and root-only PCAP controls. No Linux full-image writes."""
import ctypes
import json
import mmap
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (APP, BOOT_ID, FW, FW_ID, HERE, HOLD, LAUNCH, MANAGER, OWNER, RF,
                    SLOT, STATEFILE, Tree, check_files, check_layout, digest, encode, expect,
                    idle_clients, lock, platform, prop, put, run, secure_dir)
from transaction import Images, MODES, PARTIAL, Switch
from zynq_manager import ZynqManager


class MMIO:
    """Single aligned 32-bit accesses, one known page; no user-supplied address."""
    def __enter__(self):
        fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC | os.O_CLOEXEC)
        try:
            self.page = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE,
                                  offset=0x43c00000)
        finally:
            os.close(fd)
        return self

    def __exit__(self, *exc):
        self.page.close()

    def read(self, offset):
        expect(0 <= offset < 4096 and offset % 4 == 0, "unaligned")
        return ctypes.c_uint32.from_buffer(self.page, offset).value

    def write(self, offset, data):
        expect((offset == 0x400 and data in (0, 1, 2, 3)) or (offset == 16 and data == 0),
               "only isolation and stopped-mode writes")
        ctypes.c_uint32.from_buffer(self.page, offset).value = data


def installed(tree, boot):
    """Check the completed on-disk transaction before any PL access."""
    expect(tree.snapshot(HOLD) is None, "maintenance boot pending")
    secure_dir(tree, APP)
    secure_dir(tree, FW)
    raw = tree.data(APP + "/manifest.json")
    state = json.loads(tree.data(STATEFILE))
    expect(state["phase"] == "installed" and state["package"] == digest(raw) and
           state["boot_id"] != boot, "incomplete install or no cold boot")
    manifest = json.loads(raw)
    expect(manifest.get("schema") == "yuri-r5-dfx-st-v2" and
           set(manifest["next"]) == {"boot/BOOT.BIN", "opt/libreyuridtv/b2/system.hwh",
                                    "etc/systemd/system/libreyurituner-b2.service.d/80-dfx2-fit01.conf"},
           "DFX S/T release pair is not configured")
    check_layout(tree, manifest, True)
    check_files(tree, manifest["next"])
    # Images checks the firmware and retains the verified partials for this session.
    own = {APP + "/" + x for x in (
        "common.py", "runtime.py", "transaction.py", "verify_bits.py", "zynq_manager.py",
        "b2_base.py", "stworker.py", "stloop.py", "dma_st.py", "t_stream.py", "trf.py", "yuritunerd")}
    expect(own <= set(manifest["owned"]), "missing S/T runtime ownership receipts")
    check_files(tree, {p: manifest["owned"][p] for p in own})
    for exe in ("yuritunerd",):
        path = tree.root / APP / exe
        with path.open("rb") as src:
            hdr = src.read(52)
        expect(os.access(path,os.X_OK) and len(hdr)==52 and hdr[:7]==b"\x7fELF\x01\x01\x01"
               and hdr[18:20]==b"\x28\x00" and (int.from_bytes(hdr[36:40],"little") & 0x600)==0x400,
               "DFX S/T requires executable ARMhf: " + exe)
    return Images(tree.root / FW, manifest["record"])


def no_shadow(root, name):
    param = root / "sys/module/firmware_class/parameters/path"
    expect(not param.read_bytes().strip(b"\n\x00"), "custom firmware path")
    for folder in ("updates/" + os.uname().release, "updates", os.uname().release):
        path = root / "usr/lib/firmware" / folder / FW_ID / name
        expect(not os.path.lexists(path), "shadow firmware: " + str(path))


class Lease:
    """The lifetime lock covers daemon + child. Only maintenance mode can program."""
    def __init__(self, tree, boot, images, owner, rf, board, maintenance):
        self.tree, self.boot, self.images = tree, boot, images
        self.owner, self.rf, self.board = owner, rf, board
        self.maintenance = maintenance
        self.transfers = []

    def owns_full(self, full):
        return (full == self.images.full_id and BOOT_ID.read_text().strip() == self.boot and
                os.path.samestat(os.fstat(self.owner), os.lstat(OWNER)) and
                os.path.samestat(os.fstat(self.rf), os.lstat(RF)) and
                self.tree.snapshot(HOLD) is None)

    def read_attr(self, key):
        expect(key in {"state", "name", "flags"}, "manager attribute")
        return (MANAGER / key).read_bytes()

    def staged_bytes(self, name):
        expect(name in PARTIAL.values(), "not a Fit-01 partial")
        no_shadow(self.tree.root, name)
        return self.tree.data(FW + "/" + name)

    def write_attr(self, key, data):
        expect(self.maintenance and self.owns_full(self.images.full_id), "no maintenance lease")
        if key == "flags":
            expect(data in (b"1\n", b"0\n"), "invalid flags")
            return self._write(key, data)
        expect(key == "firmware" and data in [n.encode() + b"\n" for n in PARTIAL.values()],
               "no full or foreign file")
        self.maintenance_ready()
        name = data[:-1].decode("ascii")
        mode, = [m for m in PARTIAL if PARTIAL[m] == name]
        expect(self.staged_bytes(name) == self.images.partials[mode] and
               int(self.read_attr("flags"), 16) == 1 and self.read_attr("state").strip() == b"operating",
               "lost partial precondition")
        payload = FW_ID.encode("ascii") + b"/" + data
        start = time.monotonic_ns()
        expect(self._write(key, payload) == len(payload), "short firmware write")
        self.transfers.append({"mode": mode, "sysfs_ns": time.monotonic_ns() - start})
        return len(data)

    def maintenance_ready(self):
        expect(prop("ActiveState") == "inactive" and prop("MainPID") == "0" and
               run("systemctl", "show", "--value", "-p", "ActiveState", "iiod.service") == "inactive",
               "tuner and iiod must both be inactive")
        idle_clients(self.board)

    @staticmethod
    def _write(key, payload):
        fd = os.open(MANAGER / key, os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            return os.write(fd, payload)  # exactly one synchronous sysfs store, never retry a suffix
        finally:
            os.close(fd)


def operate(tree, lease, route, open_bus=MMIO):
    images, boot = lease.images, lease.boot
    port = ZynqManager(lease, images)
    port.require_session(images.full_id)
    expect(port.state() == "operating" and port.flags() == 0, "manager busy or flags not clear")
    slot = tree.snapshot(SLOT)
    resume = None
    if slot:
        last = json.loads(slot.entry.data)
        expect(last["boot_id"] == boot and last["full"] == images.full_id and last["state"] == "ready"
               and last["mode"] in MODES, "interrupted switch: cold recovery required")
        resume = last["mode"]
    if lease.maintenance:
        expect(resume and route and all(x in MODES for x in route), "require successful startup and valid mode")
        lease.maintenance_ready()
    else:
        expect(not route and resume in (None, "s"), "restore S before receiver start")
    marker = dict(boot_id=boot, full=images.full_id)
    with open_bus() as bus:
        # Any abrupt exit from this point leaves an unambiguous stop marker.
        put(tree, SLOT, encode(dict(marker, state="pending")), replace=bool(slot), mode=0o600)
        ctrl = Switch(bus, port, images, resume=resume)
        for target in route:
            ctrl.switch(target)
        ctrl._preflight()
        expect(ctrl._matches(ctrl.mode) and bus.read(0x404) == (4 | MODES[ctrl.mode]), "not detached")
        result = dict(marker, state="ready", mode=ctrl.mode, events=ctrl.events, writes=lease.transfers)
        put(tree, SLOT, encode(result), replace=True, mode=0o600)
    return result


def main(argv):
    serve = argv == ["serve"]
    if serve:
        route = []
    elif argv == ["cycle"]:
        route = ["loop", "t", "s"]
    elif len(argv) == 2 and argv[0] == "select" and argv[1] in MODES:
        route = argv[1:]
    else:
        raise SystemExit("serve (systemd only) | cycle | select s|loop|t")
    expect(HERE == Path("/") / APP, "not the installed controller")
    board = platform()
    expect(not int(Path("/proc/sys/kernel/tainted").read_text()) & 128, "kernel oops")
    if serve:
        expect(int(prop("MainPID")) == os.getpid() and os.getenv("INVOCATION_ID"), "systemd service only")
    tree = Tree(Path("/"))
    with lock(OWNER) as owner:
        with lock(RF) as rf:
            idle_clients(board)
            boot = BOOT_ID.read_text().strip()
            images = installed(tree, boot)
            lease = Lease(tree, boot, images, owner, rf, board, not serve)
            result = operate(tree, lease, route)
            print(json.dumps(result), flush=True)
        if serve:
            os.set_inheritable(owner, True)
            os.environ["YURI_DFX_FD"] = str(owner)
            os.environ["YURI_DFX_FULL"] = images.full_id
            os.execv(LAUNCH[0], LAUNCH)


if __name__ == "__main__":
    main(sys.argv[1:])
