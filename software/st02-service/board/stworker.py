"""Single service owner for the TSF2 S/T static shell."""
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (APP, BOOT_ID, HERE, HWH, LAUNCH, MAINT, OWNER, RF, SERVICE,
                    SLOT, Tree, check_files, encode, expect, lock, platform, prop, put, run)
from runtime import Lease, MMIO, installed
from t_stream import MediaError, TsRing
from transaction import Switch
from zynq_manager import ZynqManager
import stloop as s

IIOD = "iiod.service"


class Controller:
    def __init__(self):
        expect(HERE == Path("/") / APP and sys.flags.isolated, "not installed")
        self.board = platform()
        self.tree = Tree(Path("/"))
        self.boot = BOOT_ID.read_text().strip()
        self.images = installed(self.tree, self.boot)
        self.hwh_digest = json.loads(self.tree.data(APP + "/manifest.json"))["next"][HWH]
        self.owner = int(os.environ["YURI_DFX_FD"])
        self.mode = "s"
        self.iiod_stopped = False
        self.poisoned = False
        self.verify_owner()
        with lock(RF) as fd, MMIO() as bus:
            self.ready(fd, bus, "s")

    def verify_owner(self):
        parent = os.getppid()
        target = os.fstat(self.owner)
        info = Path("/proc/self/fdinfo",str(self.owner)).read_text()
        args = (Path("/proc")/str(parent)/"cmdline").read_bytes().decode().rstrip("\0").split("\0")
        expect(prop("MainPID") == str(parent) and args == LAUNCH and
               os.path.samestat(target, os.lstat(OWNER)) and
               any(line.startswith("lock:") and "FLOCK" in line and "WRITE" in line
                   for line in info.splitlines()) and
               os.environ["YURI_DFX_FULL"] == self.images.full_id and
               self.boot == BOOT_ID.read_text().strip(), "lost DFX service ownership")

    def ready(self, rf, bus, mode):
        self.verify_owner()
        check_files(self.tree,{HWH:self.hwh_digest})
        obj = json.loads(self.tree.data(SLOT))
        expect(obj["boot_id"] == self.boot and obj["full"] == self.images.full_id and
               obj["state"] == "ready" and obj["mode"] == mode, "invalid or interrupted DFX session")
        lease = ServiceLease(self, rf)
        ctrl = Switch(bus, ZynqManager(lease, self.images), self.images, resume=mode)
        return ctrl, lease

    @staticmethod
    def iiod():
        return run("systemctl","show","--value","-p","ActiveState",IIOD)

    @staticmethod
    def exclusive():
        # Same physical ownership checks as the authorized Fit-01 live cycle:
        # cooperating locks are not evidence against an unrelated mmap.
        forbidden=("/dev/iio:","/dev/uio","/dev/mem","/dev/xdevcfg","/dev/dri/render",
                   "/fpga_manager/fpga0/")
        ours=str(os.getpid())
        for proc in Path("/proc").glob("[0-9]*"):
            if proc.name==ours:
                continue
            try:
                command=(proc/"comm").read_text(errors="replace").strip()
                expect(command not in {"openocd","hw_server","xsdb","xsct","fpgautil","xmutil"},
                       "other hardware tool")
                for fd in (proc/"fd").iterdir():
                    try:
                        path=os.readlink(fd)
                    except FileNotFoundError:
                        continue
                    expect(not any(ref in path for ref in forbidden),"hardware descriptor in use")
                with (proc/"maps").open(errors="replace") as maps:
                    expect(not any(ref in line for line in maps for ref in forbidden),"hardware mapping in use")
            except (FileNotFoundError,ProcessLookupError):
                pass
        overlays=Path("/sys/kernel/config/device-tree/overlays")
        expect(not overlays.is_dir() or not any(overlays.iterdir()),"active overlay")

    def switch(self, mode):
        expect(not self.poisoned and mode in ("s", "t"), "DFX session blocked; cold recovery required")
        if mode == self.mode:
            return
        with lock(MAINT), lock(RF) as rf, MMIO() as bus:
            self.board.require_idle()
            self.exclusive()
            ctrl,lease = self.ready(rf,bus,self.mode)
            state = self.iiod()
            expect(state in ("active","inactive"), "iiod changing state")
            if state == "active":
                run("systemctl","stop",IIOD)
                self.iiod_stopped = True
            self.poisoned = True
            self.board.require_idle()
            self.exclusive()
            expect(self.iiod() == "inactive", "iiod did not stop")
            marker = dict(boot_id=self.boot, full=self.images.full_id)
            put(self.tree,SLOT,encode(dict(marker,state="pending")),replace=True,mode=0o600)
            expect(ctrl.switch(mode) == "ready", "module not ready")
            # Reuse the existing resume gate after release and before
            # committing the new identity or starting an IIO consumer.
            Switch(bus,ctrl.port,self.images,resume=mode)
            put(self.tree,SLOT,encode(dict(marker,state="ready",mode=mode,events=ctrl.events,
                                         writes=lease.transfers)),replace=True,mode=0o600)
            self.mode = mode
            if mode == "s" and self.iiod_stopped:
                run("systemctl","start",IIOD)
                expect(self.iiod() == "active", "iiod did not restart")
                self.iiod_stopped = False
            self.poisoned = False


class ServiceLease(Lease):
    def __init__(self, ctl, rf):
        super().__init__(ctl.tree,ctl.boot,ctl.images,ctl.owner,rf,ctl.board,True)
        self.ctl = ctl

    def maintenance_ready(self):
        self.ctl.verify_owner()
        expect(self.ctl.iiod() == "inactive", "iiod must be inactive")
        # Connected service clients are expected (control active; old stream
        # already retired by the daemon). IIO clients are not.
        self.board.require_idle()


def satellite_hardware():
    s.FIRST_PICTURE = Path(SERVICE).parent / "first-picture"
    return s.hardware()


class Hardware:
    def __init__(self, emit):
        self.emit = emit
        self.sat = s.Hardware(emit, factory=satellite_hardware)
        self.ctl = Controller()
        self.radio = self.rx = self.ring = None
        self.t_running = False
        self.t_emitted = self.t_failed = False
        self.terminal = False

    @property
    def running(self):
        return self.t_running or self.sat.running

    def failed(self):
        self.terminal = True

    def ready(self, mode):
        with lock(RF) as fd, MMIO() as bus:
            self.ctl.ready(fd,bus,mode)

    def switch(self,hz,tsid,epoch):
        expect(not self.terminal, "service blocked after previous failure")
        return self.sat.switch(hz,tsid,epoch) if self.ctl.mode == "s" else None

    def tune(self,hz,tsid):
        expect(not self.terminal, "service blocked after previous failure")
        self.close_t()
        self.ctl.switch("s")
        if self.sat.board is None:
            self.ready("s")
        return self.sat.tune(hz,tsid)

    def tune_t(self,hz,tsid):
        expect(not self.terminal and tsid,"T requires a receiver service")
        # Validate the on-disk pairing and aperture before stopping iiod or
        # programming the RP. HWH is a Tree key, not a process-relative file.
        # Imports here do not open PYNQ, allocate DDR or touch AD9361.
        sys.path.insert(0,str(Path(SERVICE).parent/"first-picture/ps"))
        import dma_st
        from trf import Radio
        check_files(self.ctl.tree,{HWH:self.ctl.hwh_digest})
        hwh = self.ctl.tree.root / HWH
        expect(hwh.is_absolute() and dma_st.inspect_dma_hwh(hwh) == ("isdb_pynq_0",0x43c00000),
               "unexpected TST2 device tree aperture")
        self.sat.close()
        self.close_t()
        self.ctl.switch("t")
        self.ready("t")
        self.rx = dma_st.DmaReceiver.from_static_hwh(hwh,instance="isdb_pynq_0")
        self.radio = Radio(bandwidth_hz=6_500_000)
        self.radio.__enter__()
        self.rx.allocate_buffer()
        actual = self.radio.tune(hz)
        self.ring = TsRing(self.rx)
        self.rx.start()
        self.t_emitted = self.t_failed = False
        self.t_running = True
        return actual["if_hz"]

    def status(self, snap=None):
        if not self.t_running:
            return self.sat.status(snap)
        from dma_st import DEBUG_FIELDS
        raw = self.rx.debug_snapshot() if snap is None else snap
        # T source readiness means validated TST2 records exist; the daemon
        # additionally requires the requested CRC-valid PAT and PMT.
        raw["flags"] = (raw["flags"] & 1) | (2 if self.t_emitted else 0)
        self.emit(b"S", (" ".join(str(raw[k]) for k in DEBUG_FIELDS)+" "+
                  s.measurement(self.radio,self.radio.phy/"in_voltage0_rssi")+" "+
                  s.measurement(self.radio,self.radio.paths["gain_db"])).encode("ascii"))
        return raw["flags"] == 3

    def step(self):
        if not self.t_running:
            return self.sat.step()
        if self.t_failed:
            return False
        try:
            progressed = self.ring.step(lambda data:self.emit(b"T",data))
        except MediaError:
            self.t_failed = True
            self.emit(b"Z")
            return False
        self.t_emitted |= progressed
        return progressed

    def stop(self):
        if self.t_running:
            snap = self.rx.debug_snapshot()
            self.status(snap)
            fifo = self.ring.drain()
            self.emit(b"F"," ".join(map(str,fifo)).encode("ascii"))
            self.t_running = False
        else:
            self.sat.stop()

    def close_t(self):
        if self.rx is not None:
            if self.t_running:
                # Abort is allowed to discard complete records explicitly,
                # but cannot free DDR until the committed writer is idle.
                self.ring.drain()
                self.t_running = False
            if self.rx._buffer is not None:
                expect(not any(self.rx._read(a) for a in (0x10,0x5c,0x204)) and
                       self.rx._read(0x48)==self.rx._read(0x4c), "DDR is not safe to unbind")
            self.rx.close()
            self.rx = self.ring = None
        if self.radio is not None:
            self.radio.close(keep_on_error=True)
            self.radio = None

    def close(self):
        self.sat.close()
        try:
            self.close_t()
        except Exception as exc:
            # Preserve the PYNQ buffer and RF ownership on uncertain teardown.
            # Do not retry firmware or exit while an AXI owner may still write.
            self.terminal = True
            print("ISDB-T HELD; requires controlled cold recovery:",exc,file=sys.stderr,flush=True)
            while True:
                time.sleep(10)
        if self.ctl.mode == "t" and not self.terminal:
            self.ctl.switch("s")


if __name__=="__main__":
    if sys.argv[1:] != ["--hardware","--symbols"]:
        sys.exit("DFX S/T worker requires fixed service flags")
    sys.exit(s.main(Hardware))
