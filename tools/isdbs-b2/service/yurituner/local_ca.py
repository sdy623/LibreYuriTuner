"""Local, receive-only B-CAS adapter for the Windows Media Bridge.

Use one Windows x64 libarib25 session for one transport stream. Set
YURITUNER_CA_LIBRARY (or pass library=) to an installed, trusted libarib25.dll
with the create_arib_std_b25/create_b_cas_card C API. In the development
workspace the existing pinned x64 build is used if present. No DLL, card
identifiers, keys or raw card responses are distributed by this module.

Only the user's local physical card is used. EMM and null-packet stripping
are disabled. Feed whole 188-byte packets; startup can return no data while
the decoder collects PAT/PMT/ECM. At clean EOF, write finish() to the same
destination before closing. On retune or error, close and create a new
session. Do not use TVTest's card processor while this path owns the card;
point the TVTest bridge client at the already-processed TS instead.
"""
import ctypes as ct
import os
from pathlib import Path
from threading import Lock


_PACKET = 188
_OWNER = Lock()
_WORKSPACE_DLL = (
    "analysis/gr-isdbt-p0-20260905/offline-bcas-20260907"
    "/prefix/win64-release-pinned/bin/libarib25.dll"
)


class LocalCAError(RuntimeError):
    """Card, native library or selected-service CA failure."""


class _Buffer(ct.Structure):
    _fields_ = [("data", ct.c_void_p), ("size", ct.c_int32)]


class _ProgramInfo(ct.Structure):
    # ARIB_STD_B25_PROGRAM_INFO: only program counters, not card state.
    _fields_ = [("sid", ct.c_int32), ("unpurchased", ct.c_int32),
                ("last_error", ct.c_int32), ("padding", ct.c_int32),
                ("total", ct.c_int64), ("uncleared", ct.c_int64)]


_Release = ct.CFUNCTYPE(None, ct.c_void_p)
_Operation = ct.CFUNCTYPE(ct.c_int, ct.c_void_p)
_Setting = ct.CFUNCTYPE(ct.c_int, ct.c_void_p, ct.c_int32)
_PacketBuffer = ct.CFUNCTYPE(ct.c_int, ct.c_void_p, ct.POINTER(_Buffer))


class _Card(ct.Structure):
    _fields_ = [("private", ct.c_void_p), ("release", _Release), ("init", _Operation)]


class _Decoder(ct.Structure):
    _fields_ = [
        ("private", ct.c_void_p), ("release", _Release),
        ("rounds", _Setting), ("strip", _Setting), ("emm", _Setting),
        ("attach", ct.CFUNCTYPE(ct.c_int, ct.c_void_p, ct.POINTER(_Card))),
        ("reset", _Operation), ("flush", _Operation),
        ("put", _PacketBuffer), ("get", _PacketBuffer),
        ("program_count", _Operation),
        ("program_info", ct.CFUNCTYPE(ct.c_int, ct.c_void_p,
                                     ct.POINTER(_ProgramInfo), ct.c_int32)),
    ]


_B25_ERRORS = {
    -3: "not a transport stream", -4: "PAT missing", -5: "PMT missing",
    -6: "ECM missing", -7: "no B-CAS card", -8: "card initialization failed",
    -9: "ECM/card transaction failed", -10: "decode failed",
}
_CARD_ERRORS = {
    -3: "no PC/SC reader found; connect the smart-card reader",
    -4: "cannot open a B-CAS card; insert the card and close card users such as TVTest",
}


def _checked(n, operation, reasons=None):
    if n < 0:
        detail = (reasons if reasons is not None else _B25_ERRORS).get(n, f"code {n}")
        raise LocalCAError(f"B-CAS {operation}: {detail}.")
    return n


def _library_path(path):
    if path is None:
        path = os.environ.get("YURITUNER_CA_LIBRARY")
    if path is None:
        for root in Path(__file__).resolve().parents:
            candidate = root / _WORKSPACE_DLL
            if candidate.is_file():
                return candidate
        raise LocalCAError("Set YURITUNER_CA_LIBRARY to a trusted Windows x64 libarib25.dll.")
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise LocalCAError(f"B-CAS library not found: {p}")
    return p


class _Native:
    def __init__(self, library):
        if os.name != "nt" or ct.sizeof(ct.c_void_p) != 8:
            raise LocalCAError("Physical B-CAS requires a 64-bit Windows Python process.")
        path = _library_path(library)
        self.card = self.decoder = None
        try:
            self.dll = ct.CDLL(str(path))
            make_decoder = self.dll.create_arib_std_b25
            make_card = self.dll.create_b_cas_card
        except (OSError, AttributeError) as exc:
            raise LocalCAError(f"Cannot load the libarib25 C API from {path}.") from exc
        make_decoder.argtypes, make_decoder.restype = [], ct.POINTER(_Decoder)
        make_card.argtypes, make_card.restype = [], ct.POINTER(_Card)
        try:
            self.card = make_card()
            self.decoder = make_decoder()
            if not self.card or not self.decoder:
                raise LocalCAError("Cannot allocate the libarib25 session.")
            _checked(self.card.contents.init(self.card), "card open", _CARD_ERRORS)
            decoder = self.decoder.contents
            _checked(decoder.rounds(self.decoder, 4), "configure decoder")
            _checked(decoder.strip(self.decoder, 0), "keep null packets")
            _checked(decoder.emm(self.decoder, 0), "disable EMM")
            _checked(decoder.attach(self.decoder, self.card), "attach card")
        except BaseException:
            self.close()
            raise

    def put(self, data):
        source = ct.c_char_p(data)
        buf = _Buffer(ct.cast(source, ct.c_void_p), len(data))
        return _checked(self.decoder.contents.put(self.decoder, ct.byref(buf)), "decode")

    def get(self):
        buf = _Buffer()
        _checked(self.decoder.contents.get(self.decoder, ct.byref(buf)), "read output")
        if buf.size < 0 or (buf.size and not buf.data):
            raise LocalCAError("libarib25 returned an invalid output buffer.")
        # The native buffer belongs to the decoder and is reused on the next call.
        return ct.string_at(buf.data, buf.size) if buf.size else b""

    def flush(self):
        return _checked(self.decoder.contents.flush(self.decoder), "flush")

    def program(self, sid):
        decoder = self.decoder.contents
        count = _checked(decoder.program_count(self.decoder), "list services")
        for i in range(count):
            info = _ProgramInfo()
            _checked(decoder.program_info(self.decoder, ct.byref(info), i), "read service counters")
            if info.sid == sid:
                return info
        return None

    def close(self):
        if self.decoder:
            self.decoder.contents.release(self.decoder)
            self.decoder = None
        if self.card:
            self.card.contents.release(self.card)
            self.card = None


def _packet_flags(data):
    if len(data) % _PACKET or data[::_PACKET].count(0x47) != len(data) // _PACKET:
        raise ValueError("Expected complete, aligned 188-byte TS packets.")
    return sum(h >= 0x40 for h in data[3::_PACKET])


class LocalCA:
    """One local-card decoder, keeping every packet and the original TS tables.

    With sid=None, any scrambled output is an error. With a selected SID,
    check the decoder's per-service counters; the full multiplex may still
    include unrelated scrambled packets. Map the same SID into the player.
    """

    def __init__(self, sid=None, *, library=None):
        if sid is not None and (type(sid) is not int or not 1 <= sid <= 65535):
            raise ValueError("SID must be an integer in 1..65535.")
        self._sid, self._library = sid, library
        self._native = None
        self._state = "idle"
        self._error = None
        self._in = self._out = self._before = self._after = self._warnings = 0
        self._selected = None

    def __enter__(self):
        if self._state != "idle":
            raise LocalCAError("Create a new LocalCA for each source.")
        if not _OWNER.acquire(blocking=False):
            raise LocalCAError("Another Media Bridge session already holds this card interface.")
        try:
            self._native = _Native(self._library)
        except BaseException:
            _OWNER.release()
            raise
        self._state = "waiting"
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self._native is not None:
            try:
                self._native.close()
            finally:
                self._native = None
                _OWNER.release()
                if self._state in ("waiting", "active"):
                    self._state = "closed"

    def status(self):
        """JSON-ready telemetry; global flag counts and SID status are separate."""
        return dict(state=self._state, sid=self._sid, packets_in=self._in,
                    packets_out=self._out, scrambled_in=self._before,
                    scrambled_out=self._after, decoder_warnings=self._warnings,
                    selected_uncleared=self._selected, error=self._error, emm=False)

    def _require_open(self):
        if self._state not in ("waiting", "active"):
            raise LocalCAError("Open a fresh LocalCA session before decoding.")

    def _failed(self, exc):
        self._state, self._error = "failed", str(exc)

    def _read(self, *, finished=False):
        output = self._native.get()
        try:
            flagged = _packet_flags(output)
        except ValueError as exc:
            raise LocalCAError("libarib25 produced an unaligned transport stream.") from exc
        self._after += flagged
        if self._sid is None:
            if flagged:
                raise LocalCAError("B-CAS output contains scrambled packets.")
        elif output:
            info = self._native.program(self._sid)
            if info is None:
                raise LocalCAError(f"Selected SID {self._sid} is not in the transport stream.")
            self._selected = info.uncleared
            if info.unpurchased or info.uncleared:
                raise LocalCAError(f"Selected SID {self._sid} still needs authorized B-CAS decoding.")
        written = self._out + len(output) // _PACKET
        if (finished and written != self._in) or written > self._in:
            raise LocalCAError(f"B-CAS packet count mismatch: {self._in} input, {written} output.")
        self._out = written
        if output:
            self._state = "active"
        return output

    def feed(self, data):
        """Decode aligned bytes. An empty result is normal during startup."""
        self._require_open()
        if not isinstance(data, bytes):
            raise TypeError("Expected bytes.")
        if len(data) >= 2**31:
            raise ValueError("Feed TS in smaller batches.")
        flagged = _packet_flags(data)
        if not data:
            return data
        self._before += flagged
        self._in += len(data) // _PACKET
        try:
            self._warnings += self._native.put(data) > 0
            return self._read()
        except LocalCAError as exc:
            self._failed(exc)
            raise

    def finish(self):
        """Flush a clean EOF and check that all input packets were preserved."""
        self._require_open()
        try:
            if self._in:
                self._warnings += self._native.flush() > 0
            tail = self._read(finished=True)
            self._state = "finished"
            return tail
        except LocalCAError as exc:
            self._failed(exc)
            raise
