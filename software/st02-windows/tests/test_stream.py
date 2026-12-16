"""Exercise the native BonDriver on loopback with generated PSI; no broadcast assets."""
from pathlib import Path
import json
import socketserver
import subprocess
import sys
import tempfile
import threading

P = 188
N = 73_728
S = "TUNE 1049480000 16400 151"
T = "TUNE T 557154590 32736 1024 TS188"
T2 = "TUNE T 557154590 32736 1025 TS188"
NULL = b"\x47\x1f\xff\x10" + b"\xff"*184

def section(table, extension, payload):
    tail = extension.to_bytes(2, "big") + b"\xc1\x00\x00" + payload
    length = len(tail) + 4
    buf = bytes((table, 0xb0 | length>>8, length&255)) + tail
    crc = 0xffffffff
    for byte in buf:
        crc ^= byte<<24
        for _ in range(8):
            crc = ((crc<<1) ^ (0x04c11db7 if crc>>31 else 0)) & 0xffffffff
    return buf + crc.to_bytes(4,"big")

def packet(pid, counter, payload, start=False):
    return bytes((71,(pid>>8)|(64 if start else 0),pid&255,16|(counter&15)))+payload.ljust(184,b"\xff")

def cat(i):
    return packet(1,i,bytes([i&255])*184,start=i%2==0)

def psi(pid,i,sec):
    return packet(pid,i,b"\x00"+sec,start=True)

def t_stream():
    tsid=32736
    pat=section(0,tsid,b"\x04\x00\xe1\xf0\x04\x01\xe1\xf1")
    pmt=[section(2,sid,b"\xe1\x00\xf0\x00\x1b\xe1\x00\xf0\x00")
         for sid in (1024,1025)]
    original=bytearray()
    expected=bytearray()
    for i in range(N):
        r=i%32
        if r==0: p=psi(0,i//32,pat)
        elif r in (12,20): p=psi(496+(r==20),i//32,pmt[r==20])
        elif r in (1,2,23): p=cat(i)
        else: p=packet(256,i,bytes([i&255])*184)
        original.extend(p)
        expected.extend(NULL if r in (1,2,23) else p)
    return bytes(original),bytes(expected)

def s_stream(viewer):
    pat=section(0,16400,b"\x00\x97\xe1\xf0")
    return b"".join(cat(i) if viewer and i%3==1 else psi(0,i,pat)[:-1]+bytes([16])
                    for i in range(64))

class Backend(socketserver.ThreadingTCPServer):
    daemon_threads = True
    def handle_error(self, request, address):
        self.errors.append(repr(sys.exc_info()[1]))

class Client(socketserver.StreamRequestHandler):
    def handle(self):
        b=self.server
        self.connection.settimeout(10)
        for line in self.rfile:
            cmd=line.decode("ascii").strip()
            key=self.client_address[1]
            with b.lock:
                b.calls.append((cmd,key))
                if cmd in (S,T,T2):
                    b.sid+=1
                    b.t=cmd!=S
                sid,is_t=b.sid,b.t
            if cmd in (S,T,T2):
                r={"ok":True,"session":sid}
                if is_t:r.update(standard="ISDB-T",transport="TS188")
            elif cmd==f"STREAM {sid}":
                self.wfile.write(b'{"ok":true}\n')
                if is_t:
                    # Deliberately split inside packets, not just at frame boundaries.
                    for i in range(0,len(b.ts),25005):
                        self.wfile.write(b.ts[i:i+25005])
                else:
                    self.wfile.write(s_stream(b.viewer))
                    self.connection.recv(1)
                return
            elif cmd=="STATUS":r={"ok":True,"signal_db":None}
            elif cmd=="STOP":
                self.wfile.write(b'{"ok":true}\n')
                if not is_t:return
                continue
            else:raise RuntimeError(cmd)
            self.wfile.write(json.dumps(r).encode()+b"\n")

def replay(native,root,source,expected,viewer):
    exe=native/("viewer-abi-test/Release/TVTest.exe" if viewer else "Release/b2-abi.exe")
    root.mkdir()
    dll=root/"BonDriver_YuriTuner.dll"
    dll.write_bytes((native/"Release"/dll.name).read_bytes())
    with Backend(("127.0.0.1",0),Client) as b:
        b.calls=[]; b.errors=[]; b.sid=0; b.t=False; b.viewer=viewer; b.ts=source; b.lock=threading.Lock()
        dll.with_suffix(".ini").write_text(f"[Receiver]\nHost=127.0.0.1\nPort={b.server_address[1]}\n",encoding="ascii")
        dll.with_suffix(".tsv").write_text("standard\thz\ttsid\tsid\tname\n"
            "ISDB-S\t1049480000\t16400\t151\tSynthetic S\n"
            "ISDB-T\t557154590\t32736\t1024\tSynthetic T1\n"
            "ISDB-T\t557154590\t32736\t1025\tSynthetic T2\n", encoding="utf-8")
        worker=threading.Thread(target=b.serve_forever)
        worker.start()
        out=root/"received.ts"
        try:
            result=subprocess.run([exe,dll,"st",out],capture_output=True,text=True,timeout=45)
        finally:
            b.shutdown()
            worker.join()
        if result.returncode: raise RuntimeError(result.stdout+result.stderr+repr(b.calls))
        commands=[cmd for cmd,_ in b.calls]
        assert not b.errors,b.errors
        assert commands==[S,"STREAM 1","STATUS","STATUS",T,"STREAM 2","STATUS",T2,"STREAM 3","STOP",S,"STREAM 4","STATUS","STOP"],commands
        for i in (5,8):
            assert b.calls[i][1]==b.calls[i-2][1]!=b.calls[i-1][1],b.calls
        for item in (out,root/"received-alternate.ts"):
            assert item.read_bytes()==expected,item

if __name__=="__main__":
    if len(sys.argv)!=2 or not __debug__:raise SystemExit("Usage: python -B tests/test_stream.py <CMake build directory>")
    native=Path(sys.argv[1]).resolve()
    ts,sanitized=t_stream()
    with tempfile.TemporaryDirectory(dir=native,prefix="st02-synthetic-") as d:
        replay(native,Path(d)/"raw",ts,ts,False)
        replay(native,Path(d)/"viewer",ts,sanitized,True)
    print("PASS: raw TS188; TVTest CAT replaced; S/T retune and STOP")
