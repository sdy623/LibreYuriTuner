"""Bounded local TS inspection via FFmpeg libaribcaption. Never open a tuner."""
from binascii import crc_hqx
from html import escape, unescape
import json
from pathlib import Path
import re
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory

from .transport import psi


def _run(args):
    return subprocess.run(args, capture_output=True, timeout=45, encoding="utf8", errors="replace")


def decode(path, sid, *, seconds=60):
    """Probe one local TS; report cue starts, not synthesized cue end times."""
    if type(sid) is not int or not 1<=sid<=65535 or type(seconds) is not int or not 1<=seconds<=300:
        raise ValueError("Check service number and 1..300 second duration")
    f = Path(path).resolve(strict=True)
    if not f.is_file():
        raise ValueError("Choose a local TS file")
    result=dict(sid=sid,pid=None,lines=[],state="unsupported")
    probe, exe = shutil.which("ffprobe"), shutil.which("ffmpeg")
    if not (probe and exe):
        return result
    params=["-protocol_whitelist","file","-f","mpegts","-i",str(f)]
    info=_run([probe,"-v","error",*params,"-show_entries","program=program_id:stream=index,id,codec_name",
               "-of","json"])
    if info.returncode:
        return dict(result,state="invalid")
    program=next((p for p in json.loads(info.stdout).get("programs",[]) if p["program_id"]==sid),None)
    if not program:
        return dict(result,state="no_service")
    matches=[s for s in program.get("streams",[]) if s.get("codec_name")=="arib_caption"]
    if not matches:
        return dict(result,state="no_pid")
    stream=matches[0]
    result["pid"]=int(stream["id"],0)
    if "libaribcaption" not in _run([exe,"-hide_banner","-decoders"]).stdout:
        return result
    # Demux only this program's caption PID. Do not assume subtitle index zero
    # or treat every private stream / superimpose component as dialogue.
    job=_run([exe,"-v","error","-nostdin","-c:s","libaribcaption",*params,
              "-map",f"0:{stream['index']}","-t",str(seconds),"-c:s","srt","-f","srt","pipe:1"])
    for cue in re.split(r"\n\s*\n",job.stdout.strip()):
        parts=cue.splitlines()
        if len(parts)<3 or " --> " not in parts[1]:
            continue
        body=unescape(re.sub(r"<[^>]*>|\{\\[^}]*\}",""," ".join(parts[2:]))).strip()
        if body:
            result["lines"].append((parts[1].split()[0],body))
    broken=job.returncode or "Error decoding subtitles" in job.stderr or "aribcc_decoder_decode" in job.stderr
    if result["lines"]:
        result["state"]="partial" if broken else "decoded"
    else:
        result["state"]="error" if broken else "empty"
    return result


def panel(result, lang="en"):
    from IPython.display import HTML
    zh=lang=="zh"
    messages={
        "decoded":("已解出字幕","Decoded"),
        "partial":("部分字幕解码失败","Some captions failed"),
        "no_pid":("未识别到 ARIB 字幕流","No ARIB caption stream identified"),
        "no_service":("未找到指定 SID","Service not found"),
        "empty":("发现字幕流，本段无可显示文字","Caption PID, no displayable cues"),
        "unsupported":("需要 FFprobe 和含 libaribcaption 的 FFmpeg","Install FFprobe and FFmpeg with libaribcaption"),
        "invalid":("无法解析文件","Unreadable TS"),
        "error":("发现字幕流，解码失败，请检查完整性及加扰状态","Decode failed; check truncation and scrambling")}
    state=messages[result["state"]][0 if zh else 1]
    pid=hex(result["pid"]) if result["pid"] is not None else "—"
    source=("合成教材" if zh else "SYNTHETIC") if result.get("demo") else "TS"
    rows="".join(f'<p><code>{escape(ts)}</code>　{escape(line)}</p>' for ts,line in result["lines"])
    return HTML(f'<div style="max-width:908px;background:#102e45;color:white;padding:16px">'
                f'<b style="color:#8fe3d5">ARIB STD-B24 · {source} · SID {result["sid"]} · PID {pid}</b>'
                f'<div>{state} · {len(result["lines"])}</div>'
                f'<div style="max-height:260px;overflow:auto">{rows}</div></div>')


def demo():
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/"lesson.ts"
        path.write_bytes(_demo_bytes())
        return dict(decode(path,171),demo=True)


def _demo_bytes():
    """Synthetic one-program TS with a Japanese B24 subtitle and clear command."""
    pat = psi.section(0,0x4012,0,pack(">HH",171,0xe101))
    es = bytes.fromhex("520130fd0300083d")
    pmt = psi.section(2,171,0,pack(">HHBHH",0xe130,0xf000,6,0xe130,0xf000|len(es))+es)
    def statement(text):
        unit = b"\x1f\x20"+len(text).to_bytes(3,"big")+text
        return b"\x3f"+len(unit).to_bytes(3,"big")+unit
    def pes(group, body, ticks, cc):
        data=pack(">BBBH",group,0,0,len(body))+body
        packet=b"\x80\xff\xf0"+data+pack(">H",crc_hqx(data,0xffff))
        pts=bytes([0x21])+pack(">HH",1|(ticks>>15)<<1,1|(ticks&32767)<<1)
        pes=b"\0\0\1\xbd"+pack(">H",len(packet)+8)+b"\x80\x80\x05"+pts+packet
        n=183-len(pes)
        return bytes([0x47,0x41,0x30,0x30|cc,n,0])+b"\xff"*(n-1)+pes
    # Independent text in JIS X 0208. 0x0c clears the screen.
    title="テスト字幕".encode("iso2022_jp")[3:-3]
    mgmt=b"\x3f\x01\x1ajpn\x80\0\0\0"
    result=bytearray()
    for i in range(20):
        result+=psi.packetize(0,pat,i%16)[0]+psi.packetize(257,pmt,i%16)[0]
        group,body = {1:(4,statement(b"\x0c"+title)),4:(4,statement(b"\x0c"))}.get(i,(0,mgmt))
        result+=pes(group,body,90000+i*45000,i%16)
    return bytes(result)
