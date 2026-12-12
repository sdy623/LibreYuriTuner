"""Read-only BS / 110°CS reference. No receiver, scan or EPG writes."""
from contextlib import closing
from html import escape
import importlib.util
from pathlib import Path

_BASE = Path(__file__).resolve().parents[1] / "StationGuide"
if not _BASE.is_dir():
    _BASE = Path(__file__).resolve().parents[4] / "LibreYuriTuner/station-guide"
_spec = importlib.util.spec_from_file_location("_station_guide", _BASE / "guide.py")
guide = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guide)
PUBLIC = _BASE / "public"


def channel(band, number):
    """Return the single reference for a band and service number, never a tuning command."""
    if band not in ("BS", "CS110") or type(number) is not int:
        raise ValueError("Use BS or CS110 and a numeric service ID")
    with closing(guide.reader(PUBLIC/"stations.db")) as db:
        rows = guide.channel(db, band, number)
    if len(rows) != 1 or rows[0].get("tsid") is None:
        raise LookupError(f"No unique reference for {band} {number}")
    return rows[0]


def describe(row, *, epg=None, feed=None):
    """An optional local EPG is queried by exact identity and its own broadcast clock."""
    result = guide.describe(PUBLIC, row)
    if epg is not None:
        if not feed:
            raise ValueError("Specify the feed of this local EPG")
        result["epg"] = None
        if Path(epg).is_file() and result["evidence"] != "sid-only":
            key = tuple(result[k] for k in ("system","onid","tsid","sid"))
            with closing(guide.reader(epg)) as cache:
                result["epg"] = guide.now_next(cache, feed, key)
    return result


def programmes(row, *, epg, feed, lang="en"):
    """Display a private cache snapshot, never a claim about live reception."""
    from IPython.display import HTML
    info = describe(row, epg=epg, feed=feed)
    data = info.get("epg")
    zh = lang == "zh"
    if data is None:
        return HTML("没有匹配的频道或本机节目缓存。" if zh else "No matching service or local guide cache.")
    label = "录制时的节目 · 广播时间" if zh else "Recorded guide · broadcast time"
    stamp = data["at"] or ("未知" if zh else "unknown")
    head = f'{info["name"]} · {label} · {stamp} ({feed})'
    html = ['<section style="max-width:940px;background:#eff8f6;color:#14354a">',
            f'<div style="padding:10px 14px;background:#102e45;color:white">{escape(head)}</div>']
    for key, title in (("now", "正在播" if zh else "Now"), ("next", "下一档" if zh else "Next")):
        event = data[key]
        text = "暂无数据" if zh else "No listing"
        if event:
            text = event["start_jst"][:16].replace("T", " ") + " JST · " + (
                event["title"] or f'Event {event["event_id"]}')
        html.append(f'<div style="padding:8px 14px"><b>{title}</b>　{escape(text)}</div>')
    if data["issues"]:
        html.append('<div style="padding:8px 14px">'+escape("; ".join(data["issues"]))+'</div>')
    return HTML("".join(html)+"</section>")


def enrich(rows):
    """Label missing names only. Never turn a reference row into a discovered service."""
    if not rows:
        return []
    enriched = []
    with closing(guide.reader(PUBLIC/"stations.db")) as db:
        for row in rows:
            out = dict(row)
            sid = row["sid"]
            if row.get("onid") and row.get("name") in (None, "", f"SID {sid}"):
                ref = guide.station(db, row.get("system","ISDB-S"), row["onid"], row["tsid"], sid)
                if ref["evidence"] != "sid-only":
                    out.update(name=ref["name"], name_source="reference")
            enriched.append(out)
    return enriched


def directory(band=None, number=None, *, lang="en"):
    """A reference browser. Full table is available offline without any tune."""
    from IPython.display import HTML
    if band not in (None, "BS", "CS110") or (number is not None and type(number) is not int):
        raise ValueError("Expected BS, CS110 or None; enter SID as a number")
    with closing(guide.reader(PUBLIC/"stations.db")) as db:
        edition = db.execute("SELECT value FROM metadata WHERE key='edition'").fetchone()[0]
        rows = db.execute("""SELECT c.band,s.sid,s.name,s.carrier,c.if_hz,s.onid,s.tsid
            FROM services s JOIN carriers c USING(carrier)
            WHERE s.valid_until IS NULL AND (? IS NULL OR c.band=?) AND (? IS NULL OR s.sid=?)
            ORDER BY c.band,s.sid,s.tsid""",(band,band,number,number)).fetchall()
    title = "频道参考表 · 未调谐" if lang=="zh" else "Station reference · not tuned"
    headers = (["频段","台号","名称","载波"] if lang=="zh" else ["Band","SID","Station","Carrier"])
    headers += ["IF · MHz","ONID","TS_ID"]
    markup = ['<div style="max-width:940px;color:#18364a">',
              '<div style="background:#102e45;color:white;padding:12px 16px;font-size:17px">',
              f'{title}　·　{len(rows)}　 <small style="color:#8fe3d5">{escape(edition)}</small></div>',
              '<div style="max-height:360px;overflow:auto"><table style="width:100%;white-space:nowrap">',
              '<thead style="position:sticky;top:0;background:#d8e8f0"><tr>']
    markup.extend(f'<th style="padding:8px;text-align:left">{col}</th>' for col in headers)
    markup.append('</tr></thead><tbody>')
    for group,sid,name,carrier,hz,on,ts in rows:
        color = "#eff8f6" if group=="BS" else "#f0f5fa"
        markup.append(f'<tr style="background:{color}">')
        for value in (group,sid,name,carrier,f"{hz/1e6:.3f}",on,f"0x{ts:04X}"):
            markup.append(f'<td style="padding:8px;text-align:left;white-space:nowrap">{escape(str(value))}</td>')
        markup.append("</tr>")
    return HTML("".join(markup)+"</tbody></table></div></div>")
