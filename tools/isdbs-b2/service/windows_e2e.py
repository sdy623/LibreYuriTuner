"""Run the real x64 BonDriver ABI against the ARM service under WSL / QEMU.

Only mock_worker.py is launched. No IIO, PC/SC, SSH, or TVTest required.
"""
import argparse
import json
from pathlib import Path
import subprocess
import time
from yurituner import Tuner, write_channels, lab
from windows.channels import prepare

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parents[2] / "analysis/isdbs-b2"
# Closing stdin (including after a failed test) releases only our own daemon.
HOST = """
import os, subprocess, sys
from pathlib import Path
home = Path.home()
q = home/'workspaces/PYNQ-LibreSDR/bootkit/work/host-deps/ubuntu-jammy-amd64/local/usr/bin/qemu-arm-static'
r = home/'pynq-libresdr/userspace/rootfs'
s = Path.cwd()
exe = s.parents[2]/sys.argv[1]
stations = s.parents[2]/sys.argv[2] if len(sys.argv)>2 else 'stations/stations.tsv'
p = subprocess.Popen([str(q),'-cpu','cortex-a9','-L',str(r),str(exe),
    '--mock',str(s/'board/mock_worker.py'),'--stations',str(stations),'--port','0'],
    stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,text=True)
try:
    print(p.stdout.readline().strip(),flush=True)
    sys.stdin.buffer.read(1)
finally:
    p.terminate()
    sys.exit(p.wait(timeout=10))
"""


def test(out, build, arm):
    exe = arm.resolve(strict=True).relative_to(HERE.parents[2]).as_posix()
    out.mkdir(parents=True, exist_ok=False)
    host = subprocess.Popen(["wsl.exe","-d","Ubuntu-22.04","--exec","python3","-B","-c",HOST,exe],
                            stdin=subprocess.PIPE,stdout=subprocess.PIPE,cwd=HERE)
    try:
        ready = host.stdout.readline().decode().split()
        assert len(ready)==2 and ready[0]=="READY",ready
        port=int(ready[1])
        for attempt in range(6):
            try:
                tv = Tuner(port)
                break
            except ConnectionError:
                if attempt==5:
                    raise
                time.sleep(.5)
        with tv:
            assert tv.status()["backend"] == "mock"
            scan = tv.scan([1049480000,1126200000,1087840000])
            assert [a["services"] for a in scan["attempts"]] == [9,0,9], scan
            assert tv.channels()==scan["channels"]
            tsv = out/"scan.tsv"
            assert write_channels(tsv,scan["channels"])==18
            dll=prepare(tsv,build/"BonDriver_YuriTuner.dll",out/"player",port=port)
            result=subprocess.run([build/"b2-abi.exe",dll,"0","16400","1","16401",
                                   "5","16402","0","16400"],capture_output=True,
                                  timeout=90,text=True)
            print(result.stdout,flush=True)
            assert result.returncode==0,result.stderr
            status=tv.status()
            assert status["state"]=="idle" and status["drained"],status
            assert status["stream_total"]["slow_disconnects"]==0
            assert status["stream_total"]["payload_bytes_sent"]>status["stream"]["payload_bytes_sent"]
            assert "stream_errors=0" in result.stdout
            probe=lab.receive(port=port,if_hz=1049480000,tsid=0x4010,sid=151,packets=8193)
            assert probe["ts"]["packets"]==8193 and probe["ts"]["tsid"]==0x4010
            assert probe["ts"]["cc"]==probe["ts"]["tei"]==0,probe["ts"]
            assert probe["live"]["locked"] and probe["stopped"]["drained"]
            assert "FPGA D / E" in lab.dashboard(probe["live"])._repr_html_()
            with Tuner(port) as owner:
                owner.tune(1049480000,0x4010,151)
                assert owner.read_packets(128)[0]==0x47
                samples=list(lab.watch(port=port,count=2,interval=.3))
                assert all(s.locked for s in samples)
                assert owner.read_packets(128)[0]==0x47 and tv.status()["state"]=="playing"
            assert tv.status()["drained"]
            with (out/"run.json").open("x",encoding="utf-8") as f:
                json.dump(dict(python_probe=probe,virtual_scan=scan,abi=result.stdout,after_close=status),
                          f,ensure_ascii=False,indent=2)
    finally:
        host.stdin.close()
        assert host.wait(timeout=18)==0,"WSL service did not exit cleanly"


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("out",type=Path)
    p.add_argument("--build",type=Path,default=RESULTS/"libreyurituner-win/native/Release")
    p.add_argument("--arm",type=Path,required=True)
    args=p.parse_args()
    if not __debug__:
        p.error("keep Python assertions enabled")
    test(args.out.resolve(),args.build.resolve(),args.arm)
