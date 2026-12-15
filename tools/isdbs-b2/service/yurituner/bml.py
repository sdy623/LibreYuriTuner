"""One-way DSM-CC to bounded drawing instructions. No browser DOM, CA or return channel."""
from base64 import b64encode
import json
from pathlib import Path
import re
import struct
import sys
import xml.etree.ElementTree as ET
import zlib

SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}")
PNG = b"\x89PNG\r\n\x1a\n"


def parts(data):
    header, _, payload = data.partition(b"\r\n\r\n")
    m = re.fullmatch(rb'Content-Type:\s*multipart/mixed;\s*boundary="([a-zA-Z0-9_.-]{1,70})"',header,re.I)
    if not m:
        return
    delimiter = b"--"+m[1]
    if not payload.startswith(delimiter) or payload.count(delimiter)>512:
        return
    for raw in payload.split(delimiter)[1:-1]:
        head, _, body = raw.partition(b"\r\n\r\n")
        if len(head)>2048 or not body.endswith(b"\r\n"):
            continue
        fields = {}
        for field in head.strip().split(b"\r\n"):
            key,_,val=field.partition(b":")
            fields[key.lower()]=val.strip()
        name=fields.get(b"content-location",b"").decode("ascii","replace")
        if SAFE_NAME.fullmatch(name) and fields.get(b"content-length")==str(len(body)-2).encode():
            yield name,fields.get(b"content-type",b"").lower().split(b";")[0],body[:-2]


def colors(clut):
    palette=[(0,0,0,0)]*256
    for i in range(8):
        palette[i]=tuple(255 if i & b else 0 for b in (1,2,4))+(255,)
    if len(clut)>=3 and clut[0]==0x28 and len(clut)==3+4*(1+clut[2]-clut[1]):
        def channel(x):
            return max(0,min(255,round(x)))
        for i,(y,cb,cr,a) in enumerate(struct.iter_unpack("4B",clut[3:]),clut[1]):
            l=1.164*(y-16)
            palette[i]=(channel(l+1.793*(cr-128)), channel(l-.213*(cb-128)-.533*(cr-128)),
                        channel(l+2.112*(cb-128)),a)
    return palette


def chunk(tag,payload):
    return struct.pack(">I",len(payload))+tag+payload+struct.pack(">I",zlib.crc32(tag+payload))


def image(raw,palette):
    if raw.startswith(PNG) and raw[8:16]==b"\0\0\0\rIHDR" and len(raw)>=45:
        width,height=struct.unpack_from(">II",raw,16)
        if raw[24:26]==b"\x08\x03" and raw[37:41]==b"IDAT":
            rgb=bytes(c for item in palette for c in item[:3])
            alpha=bytes(item[3] for item in palette)
            raw=raw[:33]+chunk(b"PLTE",rgb)+chunk(b"tRNS",alpha)+raw[33:]
        mime="image/png"
    elif raw.startswith(b"\xff\xd8"):
        pos=2
        while pos+9<len(raw) and raw[pos]==255 and raw[pos+1] not in (192,193,194):
            size=int.from_bytes(raw[pos+2:pos+4],"big")
            if size<2 or raw[pos+1]==218:
                return
            pos+=2+size
        if pos+9>=len(raw) or raw[pos]!=255 or raw[pos+1] not in (192,193,194):
            return
        height,width=struct.unpack_from(">HH",raw,pos+5)
        mime="image/jpeg"
    else:
        return
    if 0<width<=1920 and 0<height<=1080:
        return width,height,"data:"+mime+";base64,"+b64encode(raw).decode("ascii")


def properties(text):
    fields={}
    for prop in text.split(";"):
        k,_,v=prop.partition(":")
        k,v=k.strip(),v.strip()
        if k in ("left","top","width","height","font-size","color-index") and re.fullmatch(r"-?\d{1,4}(?:px)?",v):
            fields[k]=int(v.removesuffix("px"))
        if k=="visibility" and v in ("hidden","visible"):
            fields[k]=v
        if k=="display" and v=="none":
            fields[k]=v
        if k=="clut" and (m:=re.fullmatch(r"""url\(["']?([\w.-]{1,96})["']?\)""",v)):
            fields[k]=m[1]
    return fields


def document(data):
    if len(data)>256*1024 or b"\x00" in data:
        raise ValueError("invalid document")
    enc="euc_jp" if b"euc-jp" in data[:160].lower() else "utf-8"
    text=data.decode(enc)
    text=re.sub(r"^\s*<\?xml[^>]*\?>","",text,count=1)
    text=re.sub(r'^\s*<!DOCTYPE bml PUBLIC "[^"<>]*" "[^"<>]*"\s*>',"",text,count=1)
    if re.search(r"<!\s*(ENTITY|DOCTYPE)",text,re.I):
        raise ValueError("DTD denied")
    root=ET.fromstring(text)
    if root.tag!="bml" or root.find("body") is None or sum(1 for _ in root.iter())>4096:
        raise ValueError("unsupported BML")
    return root


def page(root,assets,images,budget):
    css="\n".join(node.text or "" for node in root.findall("./head/style"))
    css=re.sub(r"/\*.*?\*/","",css,flags=re.S)
    rules={}
    for match in re.finditer(r"([.#]?[\w-]{1,80})\s*\{([^{}]*)\}",css):
        rules.setdefault(match[1],{}).update(properties(match[2]))
    palette=colors(assets.get(rules.get("body",{}).get("clut"),b""))
    items=[]
    def visit(node,x,y,depth):
        if node.tag not in {"body","div","p","span","object","br"} or depth>24 or len(items)>=256:
            return
        style=rules.get(node.tag,{}).copy()
        for cls in node.get("class","").split():
            style.update(rules.get("."+cls,{}))
        style.update(rules.get("#"+node.get("id",""),{}))
        style.update(properties(node.get("style","")))
        if style.get("visibility")=="hidden" or style.get("display")=="none":
            return
        x+=style.get("left",0)
        y+=style.get("top",0)
        w,h=style.get("width"),style.get("height")
        if node.tag=="object":
            name=node.get("data")
            if name not in assets:
                return
            key=(id(assets[name]),rules.get("body",{}).get("clut"),id(assets))
            if key not in budget["cache"]:
                result=image(assets[name],palette)
                if not result:
                    return
                iw,ih,url=result
                if budget["bytes"]+len(url)>10_000_000 or budget["pixels"]+iw*ih>20_000_000:
                    return
                budget["pixels"]+=iw*ih
                budget["bytes"]+=len(url)
                budget["cache"][key]=(len(images),iw,ih)
                images.append(url)
            index,iw,ih=budget["cache"][key]
            items.append(dict(x=x,y=y,w=w or iw,h=h or ih,image=index))
        elif node.tag in ("p","span"):
            text=(node.text or "").strip()
            if text:
                idx=style.get("color-index",7)
                items.append(dict(x=x,y=y,w=w or 960,h=h or 48,text=text[:300],
                                  rgb=palette[idx if 0<=idx<256 else 7][:3],
                                  size=max(10,min(72,style.get("font-size",20)))))
        for child in node:
            visit(child,x,y,depth+1)
    visit(root.find("body"),0,0,0)
    return items


def news_rows(data):
    """BS-01 local table profile: 2,S:14B,S:1V,I:1B,I:1B,S:1V,S:2V,I:1B,S:1V."""
    rows=[]
    pos=0
    while pos<len(data) and len(rows)<64:
        if pos+2>len(data):
            return []
        length=int.from_bytes(data[pos:pos+2],"big")
        pos+=2
        row=data[pos:pos+length]
        pos+=length
        if not 22<=length<=8192 or len(row)!=length or not row[:14].isdigit():
            return []
        cursor=15+row[14]+2
        if cursor>=length:
            return []
        end=cursor+1+row[cursor]
        if end+2>length:
            return []
        tail=end+2+int.from_bytes(row[end:end+2],"big")
        if tail+2>length or tail+2+row[tail+1]!=length:
            return []
        try:
            rows.append(dict(date=row[:14].decode("ascii"),title=row[cursor+1:end].decode("euc_jp"),
                             body=row[end+2:tail].decode("euc_jp")))
        except UnicodeDecodeError:
            continue
    return rows


def render(carousel,sid):
    images,pages=[],[]
    budget=dict(cache={},bytes=0,pixels=0)
    valid=invalid=0
    for pid,modules in carousel.complete.items():
        news=[]
        if sid==151:
            for name,_,payload in parts(modules.get(2,b"")):
                if name=="news.btb":
                    news=news_rows(payload)
        for mid,raw in sorted(modules.items()):
            assets={}
            docs=[]
            for name,kind,content in parts(raw):
                if kind==b"text/x-arib-bml":
                    docs.append((name,content))
                elif kind in (b"image/jpeg",b"image/x-arib-png",b"image/png",b"application/x-arib-bmlclut"):
                    assets[name]=content
            budget["cache"].clear()
            for name,content in docs:
                if valid+invalid>=64:
                    break
                try:
                    root=document(content)
                    items=page(root,assets,images,budget)
                except (ValueError,ET.ParseError):
                    invalid+=1
                    continue
                valid+=1
                if items:
                    visible=news if mid==0 and name in ("top.bml","news.bml") else []
                    pages.append(dict(name=name,pid=pid,module=mid,items=items,news=visible))
    pages.sort(key=lambda item:(item["name"]!="top.bml",-len(item["items"])))
    return dict(sid=sid,parsed=valid,rejected=invalid,pages=pages,images=images)


def read_ts(path,sid):
    from .transport import Transport
    t=Transport(sid)
    with (path.open("rb") if path is not None else sys.stdin.buffer) as f:
        for _ in range(96):
            block=f.read(8192*188)
            if not block:
                break
            t.feed(block)
    return dict(render(t.carousel,sid),carousel=t.carousel.report(),tsid=t.report()["tsid"])


if __name__=="__main__":
    # This program takes only a user-selected local transport stream, never an
    # address, script or path supplied by a broadcast object.
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from yurituner.bml import read_ts
    source=None if sys.argv[1]=="-" else Path(sys.argv[1])
    print(json.dumps(read_ts(source,int(sys.argv[2])),ensure_ascii=True,separators=(",",":")))
