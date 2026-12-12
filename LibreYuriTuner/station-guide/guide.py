"""Read-only station / programme queries for PS Python 3.10+ (standard library only)."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

JST = timezone(timedelta(hours=9))
HERE = Path(__file__).resolve().parent


def jst(value):
    t = datetime.fromisoformat(value.replace("Z","+00:00"))
    if not t.tzinfo:
        raise ValueError("include an explicit time offset, e.g. +09:00")
    return t.astimezone(JST).isoformat(timespec="seconds")


def reader(path):
    db = sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def station(db, system, onid, tsid, sid, *, at=None):
    """Exact identity only. 'recorded_lock' is historical, never a live status."""
    key = system,onid,tsid,sid
    stamp = jst(at) if at else None
    fallback = dict(system=system,onid=onid,tsid=tsid,sid=sid,name=f"SID {sid}",
                    evidence="sid-only",recorded_lock=False)
    rows = db.execute("""SELECT s.system,s.onid,s.tsid,s.sid,s.name,s.evidence,s.carrier,
             c.band,c.rf_hz,c.lo_hz,c.if_hz
        FROM services s JOIN carriers c USING(carrier)
        WHERE s.system=? AND s.onid=? AND s.tsid=? AND s.sid=?
        AND (? IS NULL OR s.valid_from IS NULL OR s.valid_from<=?)
        AND (s.valid_until IS NULL OR ?<s.valid_until)""",(*key,stamp,stamp,stamp)).fetchall()
    if len(rows)!=1:
        return fallback
    r = dict(rows[0])
    r["name"] = r["name"] or fallback["name"]
    local = db.execute("SELECT value FROM metadata WHERE key='scope'").fetchone()[0]=="private"
    r["recorded_lock"] = local and bool(db.execute(
        "SELECT 1 FROM received WHERE system=? AND onid=? AND tsid=? AND sid=?",key).fetchone())
    return r


def channel(db, band, number):
    """Human-facing search. Never feed an unbound hit into an exact lookup."""
    result = []
    for row in db.execute("""WITH entries AS (
             SELECT system,onid,tsid,sid,name,carrier,evidence FROM catalog WHERE valid_until IS NULL
             UNION ALL
             SELECT s.system,s.onid,s.tsid,s.sid,s.name,s.carrier,s.evidence FROM services s
             WHERE s.valid_until IS NULL AND NOT EXISTS (SELECT 1 FROM catalog c
                 WHERE (c.system,c.onid,c.carrier,c.sid)=(s.system,s.onid,s.carrier,s.sid)
                       AND c.valid_until IS NULL))
             SELECT c.*,a.band,a.rf_hz,a.lo_hz,a.if_hz FROM entries c JOIN carriers a USING(carrier)
             WHERE a.band=? AND c.sid=? ORDER BY c.onid,c.carrier""",
             (band,number)):
        keys = db.execute("SELECT system,onid,tsid,sid FROM services WHERE system=? AND onid=? "
                          "AND carrier=? AND sid=? AND valid_until IS NULL",
                          (row["system"],row["onid"],row["carrier"],row["sid"])).fetchall()
        if len(keys)==1:
            result.append(station(db,*keys[0]))
        else:
            choices = db.execute("SELECT tsid FROM transports WHERE system=? AND onid=? AND carrier=? "
                                 "ORDER BY tsid",(row["system"],row["onid"],row["carrier"]))
            result.append(dict(row,tsid=None,tsid_candidates=[r[0] for r in choices],
                               recorded_lock=False,evidence="external:needs-nit"))
    return result


def _events(db, feed, key, where, params, limit=None):
    sql = """SELECT event_id,start_jst,end_jst,duration_s,title,description,text_complete,kind,actual,
         table_id,section_number,src_tsid,version,priority,copies FROM events
         WHERE feed=? AND system=? AND onid=? AND tsid=? AND sid=? AND """+where
    sql += " ORDER BY start_jst,priority DESC,event_id"
    if limit is not None:
        sql += " LIMIT ?"
        params = (*params,limit)
    return [dict(r) for r in db.execute(sql,(feed,*key,*params))]


def schedule(db, feed, key, start, end, limit=50):
    """Overlaps with [start, end), plus events starting in it without a known end."""
    a,b = jst(start),jst(end)
    if b<=a or not 1<=limit<=500:
        raise ValueError("use a positive range and a limit from 1 to 500")
    return _events(db,feed,key,"start_jst<? AND (end_jst>? OR (end_jst IS NULL AND start_jst>=?))",
                   (b,a,a),limit)


def _best(rows, issues, slot):
    if not rows:
        return None
    level = max(r["priority"] for r in rows)
    winners = [r for r in rows if r["priority"]==level]
    if len(winners)>1:
        issues.append(slot+": conflicting events")
        return None
    return winners[0]


def now_next(db, feed, key, at=None):
    """None uses *that feed's* last verified clock. No host time or other-feed borrowing."""
    row = db.execute("SELECT broadcast_jst,time_source FROM feeds WHERE feed=?",(feed,)).fetchone()
    if not row:
        return dict(feed=feed,at=None,clock="unknown",now=None,next=None,issues=["unknown feed"])
    time = jst(at) if at else row[0]
    out = dict(feed=feed,at=time,clock="explicit" if at else row[1],now=None,next=None,issues=[])
    if not time:
        out["issues"].append("no broadcast clock; supply an explicit --at")
        return out
    if row[0] and time<row[0]:
        out["issues"].append("before cache watermark")
        return out
    current = _events(db,feed,key,"start_jst<=? AND end_jst>?",(time,time))
    present = out["now"] = _best(current,out["issues"],"now")
    # Only a labelled following section, or an adjacent schedule interval.
    # A random later listing across a gap is not necessarily the next show.
    future = _events(db,feed,key,"start_jst>? AND ((kind='pf' AND section_number=1) OR start_jst=?)",
                     (time,present["end_jst"] if present else None))
    out["next"] = _best([r for r in future if not present or r["start_jst"]>=present["end_jst"]],
                        out["issues"],"next")
    return out


def describe(folder, row, *, feed="field", at=None, with_epg=False):
    """For a Receiver Service LIST row or ReceiverLab selection; never touches the daemon."""
    folder = Path(folder)
    key = (row.get("system","ISDB-S"), row.get("onid"), row.get("tsid"), row.get("sid"))
    with closing(reader(folder/"stations.db")) as db:
        result = station(db,*key,at=at)
    if result.get("if_hz") and row.get("if_hz") is not None and row["if_hz"] != result["if_hz"]:
        result["recorded_lock"] = False
        result["if_mismatch"] = True
    if with_epg:
        cache = folder/"epg.db"
        result["epg"] = None
        if cache.is_file():
            with closing(reader(cache)) as db:
                result["epg"] = now_next(db,feed,key,at)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dir",default=HERE/"private/default",type=Path)
    cmd = p.add_subparsers(dest="action",required=True)
    find = cmd.add_parser("channel")
    find.add_argument("band",choices=("BS","CS110"))
    find.add_argument("number",type=int)
    for action in ("station","now","schedule"):
        a = cmd.add_parser(action)
        for name in ("onid","tsid","sid"):
            a.add_argument(name,type=lambda x:int(x,16) if x.lower().startswith("0x") else int(x))
        if action!="station":
            a.add_argument("--feed",default="field")
        if action=="schedule":
            a.add_argument("start")
            a.add_argument("end")
            a.add_argument("--limit",type=int,default=50)
        else:
            a.add_argument("--at")
    args = p.parse_args()
    if args.action=="channel":
        with closing(reader(args.dir/"stations.db")) as db:
            out = channel(db,args.band,args.number)
    elif args.action=="schedule":
        with closing(reader(args.dir/"epg.db")) as db:
            out = schedule(db,args.feed,("ISDB-S",args.onid,args.tsid,args.sid),args.start,args.end,args.limit)
    else:
        out = describe(args.dir,vars(args),feed=getattr(args,"feed","field"),at=args.at,with_epg=args.action=="now")
    print(json.dumps(out,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
