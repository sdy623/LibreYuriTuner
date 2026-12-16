"""Import the operator's own verified T channel list; no device or network use."""
import argparse
import csv
from datetime import datetime
import json
from pathlib import Path

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("tsv", type=Path, help="Header: rf_hz, tsid, sid, onid, name, received_at (tab separated)")
    p.add_argument("portable",type=Path,help="New ST-02 portable application folder")
    args=p.parse_args()
    if not (args.portable/"LibreYuriTuner.exe").is_file() or not (args.portable/"payload/BonDriver_YuriTuner.dll").is_file():
        p.error("Not the new ST-02 portable application")
    branches=[]
    seen=set()
    with args.tsv.open(encoding="utf-8-sig",newline="") as src:
        rows=csv.DictReader(src,delimiter="\t")
        if rows.fieldnames != ["rf_hz","tsid","sid","onid","name","received_at"]:
            p.error("Use the six required TSV columns in order")
        for line,row in enumerate(rows,start=2):
            try:
                if None in row or None in row.values(): raise ValueError()
                rf,tsid,sid=(int(row[key]) for key in ("rf_hz","tsid","sid"))
                onid=int(row["onid"]) if row["onid"] else None
                at=datetime.fromisoformat(row["received_at"])
                name=row["name"].strip()
                if not 70_000_000<=rf<=6_000_000_000 or not all(1<=v<=65535 for v in (tsid,sid)):
                    raise ValueError()
                if onid is not None and not 1<=onid<=65535: raise ValueError()
                if at.utcoffset() is None or not 1<=len(name)<=128 or name.startswith(";") or any(ord(c)<32 for c in name):
                    raise ValueError()
                if (rf,tsid,sid) in seen or len(branches)>=256: raise ValueError()
            except ValueError:
                p.error(f"Invalid or duplicate terrestrial entry on line {line}. No channel table written.")
            seen.add((rf,tsid,sid))
            branches.append(dict(if_hz=rf,tsid=tsid,sid=sid,onid=onid,name=name,received_at=at.isoformat(),
                                 standard="ISDB-T",source="historical_t",enabled=True))
    if not branches:p.error("The local terrestrial table is empty")
    out=args.portable/"initial-channels"/"terrestrial-history.json"
    out.parent.mkdir(exist_ok=True)
    with out.open("x",encoding="utf-8",newline="\n") as dst:
        json.dump(branches,dst,ensure_ascii=False,indent=2)
        dst.write("\n")
    print(f"Imported {len(branches)} T entries: {out}")

if __name__=="__main__":main()
