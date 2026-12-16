"""Native or QEMU ARM service, with generated TS and no RF device."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from fixture import RF, TSID, SID_A, SID_B, mux
TUNE=f"TUNE T {RF} {TSID}"
S="TUNE 1049480000 16400"


def need(x,why):
    if not x:
        raise AssertionError(why)


def connect(port):
    return socket.create_connection(("127.0.0.1",port),timeout=20)


def ask(s,f,command):
    s.sendall((command+"\n").encode())
    data=f.readline()
    need(data,"empty reply: "+command)
    return json.loads(data)


def tune_t(s,f,sid):
    t=ask(s,f,f"{TUNE} {sid} TS188")
    need(t["ok"] and t["standard"]=="ISDB-T" and t["transport"]=="TS188" and t["sid"]==sid and
         0<t["session"]<=4294967295,t)
    return t


def scan(port):
    with connect(port) as control,control.makefile("rb") as replies:
        z=ask(control,replies,"STATUS")
        need(z["standards"]==["ISDB-S","ISDB-T"] and z["t_transport"]=="TS188",z)
        for cmd in (f"{TUNE} {SID_A}",f"{TUNE} {SID_A} TLR1","SOFT 1"):
            need(ask(control,replies,cmd)=={"ok":False,"error":"unsupported_transport"},cmd)
        a=ask(control,replies,S+" 151")
        need(a["ok"] and "standard" not in a,a)
        with connect(port) as out,out.makefile("rb") as data:
            need(ask(out,data,"STREAM "+str(a["session"]))=={"ok":True},a)
            packets=data.read(188*64)
            need(len(packets)==188*64 and all(packets[i]==0x47 for i in range(0,len(packets),188)),"legacy S payload")
        b=ask(control,replies,S+" 152")
        need(b["ok"] and b["session"]!=a["session"],b)
        z=ask(control,replies,"STATUS")
        need(z["switch"]["path"]=="sid",z)
        reference=mux()
        from io import BytesIO
        with connect(port) as out,out.makefile("rb") as data,BytesIO(reference) as golden:
            need(ask(out,data,"STATUS")["ok"],"preconnected data status")
            t=tune_t(control,replies,SID_A)
            need(ask(out,data,"STREAM "+str(t["session"]))=={"ok":True},"T stream ack")
            status=ask(control,replies,"OBSERVE")
            need(status["standard"]=="ISDB-T" and status["requested_rf_hz"]==status["requested_if_hz"]==RF and
                 status["t_transport"]=="TS188" and status["locked"] and status["session"]==t["session"],status)
            need(status["transport"]["pmt_pid"]>0 and status["transport"]["pids"],status["transport"])
            n=0
            counter=Counter()
            scrambled=0
            now=time.monotonic()
            while True:
                want=golden.read(188*512)
                if not want:
                    break
                got=data.read(len(want))
                need(got==want,"full TST2 stream differs at byte "+str(n))
                n+=len(got)
                for i in range(0,len(got),188):
                    counter[(got[i+1]&31)*256+got[i+2]]+=1
                    scrambled+=bool(got[i+3]&192)
            elapsed=time.monotonic()-now
        with connect(port) as out,out.makefile("rb") as data:
            need(ask(out,data,"STATUS")["ok"],"preconnected data status")
            u=tune_t(control,replies,SID_B)
            need(u["session"]!=t["session"],u)
            with connect(port) as old,old.makefile("rb") as discarded:
                need(ask(old,discarded,f"STREAM {t['session']}")=={"ok":False,"error":"invalid_stream"},"old session")
            need(ask(out,data,f"STREAM {u['session']}")=={"ok":True},"replacement session")
            need(data.read(188*64)==reference[:188*64],"T→T stale prefix")
        stop=ask(control,replies,"STOP")
        need(stop["ok"],stop)
        idle=ask(control,replies,"STATUS")
        need(idle["state"]=="idle" and idle["drained"] and not idle["session"],idle)
        missing=ask(control,replies,f"TUNE T {RF} {TSID-1} {SID_A} TS188")
        need(not missing["ok"] and missing["error"]=="pat_tsid_mismatch",missing)
        a=ask(control,replies,S+" 151")
        need(a["ok"] and "transport" not in a,a)
        need(ask(control,replies,"STOP")["ok"],"second stop")
        tune_t(control,replies,SID_A)
        deadline=time.monotonic()+5
        while True:
            z=ask(control,replies,"STATUS")
            if z["state"]=="idle":
                need(z["reason"]=="isdbt_preroll_overflow" and z["drained"],z)
                break
            need(time.monotonic()<deadline,"unsubscribed T did not stop at backlog")
            time.sleep(.05)
    need(n==len(reference) and counter[8191]>0 and scrambled>0,"fixture did not exercise full multiplex forwarding")
    return dict(bytes=n,packets=n//188,pid_count=len(counter),null_packets=counter[8191],scrambled_packets=scrambled,
                read_seconds=elapsed,
                results=["legacy TLR1 and SOFT rejected","legacy S TUNE/STREAM and SID hot switch",
                         "S→TTS188","full T exact","T→T same-mux fresh generation","wrong T TSID rejected",
                         "STOP drained","S restored","T no-reader backlog fails closed"],pmt_pid=status["transport"]["pmt_pid"])


def media_failure(port):
    with connect(port) as s,s.makefile("rb") as rf:
        error=ask(s,rf,f"{TUNE} {SID_A} TS188")
        need(error=={"ok":False,"error":"isdbt_media_error"},error)
        q=ask(s,rf,"STATUS")
        need(q["state"]=="idle" and q["drained"] and not q["session"],q)
        a=ask(s,rf,S+" 151")
        need(a["ok"],a)
        need(ask(s,rf,"STOP")["ok"],"legacy S remains usable")
    return dict(reason=error["error"],drained=q["drained"],satellite_recovered=True)


def run(a, inject):
    cmd=[]
    if a.qemu:
        cmd=[a.qemu,"-cpu","cortex-a9","-L",a.sysroot]
    cmd.extend([str(a.daemon.resolve()),"--mock",str(HERE/"fixture_worker.py"),"--fast-switch","--dfx-st","--port","0"])
    env={**os.environ}
    env.pop("YURI_T_FAULT_AFTER", None)
    if inject:
        env["YURI_T_FAULT_AFTER"]="0"
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,text=True,env=env) as proc:
        try:
            ready=proc.stdout.readline().strip().split()
            need(len(ready)==2 and ready[0]=="READY",ready)
            port=int(ready[1])
            result=media_failure(port) if inject else scan(port)
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)
    need(proc.returncode==0,proc.returncode)
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("daemon",type=Path)
    p.add_argument("--qemu")
    p.add_argument("--sysroot")
    a=p.parse_args()
    print(json.dumps(dict(hardware=False,armhf=bool(a.qemu),normal=run(a,False),
                          media_failure=run(a,True)),indent=2))
    print("PASS ST-02 synthetic S/T to TS188, stop/drain")
