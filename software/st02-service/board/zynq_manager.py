"""Yuri 5.15 Zynq FPGA Manager *partial-only* protocol, with injected I/O.

An exclusive platform owner supplies read_attr, write_attr and staged_bytes.
It must pin immutable firmware, own the manager, and attest the current full
configuration for the lifetime of the lease. This module opens no devices.
"""
from transaction import PARTIAL, expect


class ZynqManager:
    def __init__(self, lease, images):
        self.io = lease
        self.images = images

    def require_session(self, full):
        expect(full == self.images.full_id and self.io.owns_full(full), "foreign boot or lost lease")
        expect(self.io.read_attr("name").strip() == b"Xilinx Zynq FPGA Manager", "wrong FPGA manager")

    def flags(self):
        return int(self.io.read_attr("flags").strip(), 16)

    def state(self):
        return self.io.read_attr("state").strip().decode("ascii")

    def _write(self, key, data):
        count = self.io.write_attr(key, data)
        expect(count == len(data), "short sysfs write: " + key)

    def set_flags(self, value):
        self.require_session(self.images.full_id)
        expect(value in (0, 1) and self.flags() in ((0,) if value else (0, 1)), "foreign flags")
        self._write("flags", b"1\n" if value else b"0\n")
        expect(self.flags() == value, "flag readback")

    def program(self, name, payload):
        self.require_session(self.images.full_id)
        # Only this build's three fixed basenames are eligible. The broker must
        # resolve them in a private staging area, not a caller-provided path.
        target = next((m for m, f in PARTIAL.items() if f == name), None)
        expect(target and self.images.partials[target] == payload, "partial pairing")
        expect(self.io.staged_bytes(name) == payload, "staged firmware changed")
        self.require_session(self.images.full_id)
        expect(self.state() == "operating" and self.flags() == 1, "manager not in partial mode")
        self._write("firmware", name.encode("ascii") + b"\n")
