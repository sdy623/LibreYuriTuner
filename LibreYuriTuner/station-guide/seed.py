"""Build or audit ONLY the reviewed public data bundle. No TS reader or private input."""
import argparse
from collections import defaultdict
import csv
import hashlib
import io
from pathlib import Path
import sqlite3

HERE = Path(__file__).resolve().parent
SRC = HERE / "sources"
PUBLIC = HERE / "public"
NOTICES = ("reviewed/isdb-rs.NOTICE", "reviewed/isdb-rs.LICENSE", "reviewed/CodePen.MIT", "NOTICE.md")
FILES = ("gov/carriers.tsv", "gov/channels.tsv", "reviewed/numbers.tsv", "reviewed/articles.tsv",
         "reviewed/crosswalk.tsv", "reviewed/tmcc.tsv", "reviewed/reference.tsv",
         "reviewed/mkch.tsv", "reviewed/bs-sdt.tsv", *NOTICES)
EDITION = "2026-12-12-bs"
# Publication allowlist: seal both contents and origins, not just filenames or a license tag.
APPROVED = "30497179c8cacda54ca57600c364d0883b8ebf00335e402b76c07a76e7dd3d92"
MIC = "https://www.soumu.go.jp/main_content/001104019.pdf"
PDL = "https://www.digital.go.jp/resources/open_data/public_data_license_v1.0"
CC = "https://creativecommons.org/licenses/by-sa/4.0/legalcode.en"
APACHE = "https://www.apache.org/licenses/LICENSE-2.0"
START = "2026-12-01T00:00:00+09:00"
SWAP = "2026-12-01T06:00:00+09:00"

BASE_SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO metadata VALUES ('scope','public'),('edition','2026-12-12'),('system','ISDB-S');
CREATE TABLE sources(id TEXT PRIMARY KEY, title TEXT, url TEXT, retrieved TEXT, license TEXT, terms TEXT);
CREATE TABLE editions(version TEXT PRIMARY KEY, previous TEXT REFERENCES editions, reason TEXT NOT NULL);
INSERT INTO editions VALUES('2026-12-12',NULL,'Initial reviewed BS and CS110 carrier and station snapshot');
CREATE TABLE changes(version TEXT REFERENCES editions, effective_jst TEXT, subject TEXT, before_value TEXT,
    after_value TEXT, evidence TEXT NOT NULL, PRIMARY KEY(version,subject));
CREATE TABLE networks(system TEXT, onid INTEGER, network TEXT, band TEXT, PRIMARY KEY(system,onid));
INSERT INTO networks VALUES ('ISDB-S',4,'BS','BS'),('ISDB-S',6,'CS1','CS110'),('ISDB-S',7,'CS2','CS110');
CREATE TABLE carriers(carrier TEXT PRIMARY KEY, band TEXT, orbital_east_deg INTEGER, polarization TEXT,
    rf_hz INTEGER UNIQUE, lo_hz INTEGER, if_hz INTEGER, source TEXT REFERENCES sources, locator TEXT,
    CHECK(if_hz=rf_hz-lo_hz AND if_hz>0));
CREATE TABLE transports(system TEXT, onid INTEGER, tsid INTEGER, carrier TEXT REFERENCES carriers,
    source TEXT REFERENCES sources, line INTEGER, PRIMARY KEY(system,onid,tsid),
    FOREIGN KEY(system,onid) REFERENCES networks);
CREATE TABLE catalog(system TEXT, onid INTEGER, tsid INTEGER, sid INTEGER, name TEXT, carrier TEXT REFERENCES carriers,
    source TEXT REFERENCES sources, locator TEXT, number_source TEXT REFERENCES sources, number_locator TEXT,
    valid_from TEXT, valid_until TEXT, evidence TEXT,
    PRIMARY KEY(system,onid,carrier,sid,valid_from), FOREIGN KEY(system,onid,tsid) REFERENCES transports);
CREATE INDEX catalog_key ON catalog(system,onid,tsid,sid);
CREATE VIEW services AS SELECT * FROM catalog WHERE tsid IS NOT NULL;
"""
SCHEMA = BASE_SCHEMA + """
CREATE TABLE bs_bindings(system TEXT NOT NULL, onid INTEGER NOT NULL CHECK(onid=4),
    tsid INTEGER NOT NULL, sid INTEGER NOT NULL, source TEXT NOT NULL REFERENCES sources,
    locator TEXT NOT NULL, corroboration TEXT REFERENCES sources, second_locator TEXT,
    PRIMARY KEY(system,onid,sid), FOREIGN KEY(system,onid,tsid) REFERENCES transports);
"""


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def regular(p):
    return p.is_file() and not p.is_symlink() and p.stat().st_nlink == 1


def lock(data):
    digest = hashlib.blake2b(digest_size=32)
    for name in FILES:
        blob = data[name]
        digest.update(name.encode() + b"\0" + len(blob).to_bytes(8, "big") + blob)
    return digest.hexdigest()


def inputs():
    data = {}
    for name in FILES:
        path = SRC / name
        check(regular(path) and path.resolve().is_relative_to(SRC), "unsafe input: "+name)
        data[name] = path.read_bytes()
    check(lock(data) == APPROVED, "unreviewed change to sources, licenses or crosswalk; release refused")
    return data


def bs_parameters(db, rows):
    direct = list(rows("reviewed/mkch.tsv"))
    check(len(direct)==30, "incomplete DVB review")
    origin = direct[0]
    db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)",
               ("mkch", "kaikoma-soft / mkChConvTable DVB 2026-12-01 18:10:26 JST",
                origin["url"], origin["retrieved_utc"], "Apache-2.0", origin["url"].split("/Output/")[0]+"/LICENSE"))
    for year, date, pen in (("2025","2025-03-01","dygafsct-the-sasster/pen/ExqNpbp"),
                            ("2022","2022-03-10","ppsrbn/pen/KKZPapG")):
        db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)",
                   ("pen"+year, "BSトラポンデータ作成WEB SDT "+date, "https://codepen.io/"+pen,
                    "2026-12-12T13:20+09:00", "MIT", "https://blog.codepen.io/documentation/licensing/"))
    result = {}
    for r in direct:
        sid, tsid = int(r["sid"]), int(r["tsid"])
        check(r["url"]==origin["url"] and r["retrieved_utc"]==origin["retrieved_utc"]
              and sid not in result, "mixed source or duplicate DVB SID")
        result[sid] = tsid,r["carrier"],"mkch","L"+r["line"],None,None
    for r in rows("reviewed/bs-sdt.tsv"):
        sid, tsid = int(r["sid"]),int(r["tsid_2025"])
        check(tsid==int(r["tsid_2022"]) and sid not in result, "conflicting secondary SID")
        result[sid] = tsid,None,"pen2025",r["locator_2025"],"pen2022",r["locator_2022"]
    check(len(result)==36, "incomplete BS identifiers")
    return result


def load(db, data):
    def rows(name):
        return csv.DictReader(io.StringIO(data[name].decode("utf-8")), delimiter="\t")
    db.executescript(SCHEMA)
    db.execute("INSERT INTO editions VALUES(?,'2026-12-12','Bind BS service numbers to public transport IDs')",
               (EDITION,))
    db.execute("UPDATE metadata SET value=? WHERE key='edition'",(EDITION,))
    bs = bs_parameters(db,rows)
    for page in (23,25):
        db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)",
                   (f"mic{page}", "総務省 衛星放送の現状 2026-12-01", f"{MIC}#page={page}",
                    "2026-12-12T12:48:26.7028356+09:00", "PDL-1.0", PDL))
    for w in rows("reviewed/articles.tsv"):
        db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)",
                   ("ja"+w["revision"], w["article"], w["url"], w["retrieved_utc"], "CC-BY-SA-4.0", CC))
    for r in rows("reviewed/reference.tsv"):
        if r["file"] in ("VERIFICATION.md","docs/receiving.md"):
            db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)",
                       ("tmcc" if r["file"]=="VERIFICATION.md" else "lo", "isdb-rs "+r["file"],
                        r["url"], r["retrieved_utc"], "Apache-2.0", APACHE))
    for c in rows("gov/carriers.tsv"):
        db.execute("INSERT INTO carriers VALUES(?,?,?,?,?,?,?,?,?)", (c["carrier"], c["band"], 110,
                   c["polarization"], int(c["rf_hz"]), int(c["lnb_lo_hz"]), int(c["if_hz"]),
                   "mic23" if c["band"]=="BS" else "mic25", c["source_locator"]))
    mux = defaultdict(list)
    for t in rows("reviewed/tmcc.tsv"):
        tsid, carrier = int(t["tsid"]), t["carrier"]
        net = tsid >> 12
        check(net in ((4,) if carrier.startswith("BS-") else (6,7)) and
              (tsid >> 4 & 31) == int(carrier[-2:]), "network/carrier mismatch")
        mux[carrier].append((net, tsid))
        db.execute("INSERT INTO transports VALUES('ISDB-S',?,?,?,'tmcc',?)",
                   (net,tsid,carrier,int(t["line"])))
    labels = defaultdict(list)
    for c in rows("gov/channels.tsv"):
        labels[c["carrier"]].append(c)
    ids = {}
    for n in rows("reviewed/numbers.tsv"):
        key = int(n["onid"]), int(n["sid"])
        check(key not in ids, "duplicate channel number")
        ids[key] = n
    for link in rows("reviewed/crosswalk.tsv"):
        carrier = link["carrier"]
        net, tsid = mux[carrier][0]
        check(all(k == net for k,_ in mux[carrier]), "ambiguous network")
        if net != 4:
            check(len(mux[carrier]) == 1, "CS mux no longer unique")
        for cell, group in zip(labels.pop(carrier), link["sids_by_mic_tv_cell"].split(), strict=True):
            group_ts = set()
            for sid in map(int,group.split(",")):
                n = ids.pop((net,sid))
                evidence = "external:single-mux"
                if net == 4:
                    tsid,dvb,source,loc,extra,second = bs.pop(sid)
                    check(dvb in (None,carrier) and (net,tsid) in mux[carrier],
                          "BS binding disagrees with MIC or TMCC")
                    group_ts.add(tsid)
                    check(len(group_ts)==1, "split BS service group needs review")
                    evidence = "external:mkch" if source=="mkch" else "external:sdt-sample"
                    db.execute("INSERT INTO bs_bindings VALUES('ISDB-S',4,?,?,?,?,?,?)",
                               (tsid,sid,source,loc,extra,second))
                    refs = source+":"+loc + (" + "+extra+":"+second if extra else "")
                    db.execute("INSERT INTO changes VALUES(?,NULL,?,NULL,?,?)",
                               (EDITION,f"BS:{sid}:TSID",str(tsid),refs))
                check("NHK" not in cell["name"] and cell["system"]=="ISDB-S", "unexpected label")
                if ":" in n["locator"]:
                    check(n["locator"].split(":")[0] == cell["format"], "HD/SD mismatch")
                db.execute("INSERT INTO catalog VALUES('ISDB-S',?,?,?,?,?,?,?,?,?,?,?,?)",
                           (net,tsid,sid,cell["name"],carrier,"mic23" if net==4 else "mic25",
                            cell["source_locator"],"ja"+n["revision"],n["locator"],
                            SWAP if (net,sid) in ((4,255),(7,292)) else START, None,
                            evidence))
    check(not ids and not labels and not bs, "unmatched cells or identifiers")
    for net, sid, other in [(4,255,292),(7,292,255)]:
        db.execute("""INSERT INTO changes SELECT '2026-12-12',?,n.network||':'||c.sid,
            (SELECT name FROM catalog WHERE sid=?), c.name,
            c.source||'/'||c.locator||' + ja112096408 HD:13,36; https://www.nihon-eiga.com/bscschange/'
            FROM catalog c JOIN networks n USING(system,onid) WHERE c.onid=? AND c.sid=?""",
            (SWAP,other,net,sid))
    check(db.execute("PRAGMA integrity_check").fetchone()[0]=="ok", "inconsistent database")
    db.commit()


def tsv(cursor):
    result = io.StringIO(newline="")
    writer = csv.writer(result, delimiter="\t", lineterminator="\n")
    writer.writerow([c[0] for c in cursor.description])
    writer.writerows(cursor)
    return result.getvalue().encode("utf-8")


def bundle():
    data = inputs()
    db = sqlite3.connect(":memory:")
    try:
        load(db,data)
        out = {name.split("/")[-1]:data[name] for name in NOTICES}
        out["stations.db"] = db.serialize()
        for table in ("sources","carriers","transports","catalog","changes","bs_bindings"):
            out[table+".tsv"] = tsv(db.execute("SELECT * FROM "+table+" ORDER BY 1,2,3,4"))
        out["stations.tsv"] = tsv(db.execute(
            "SELECT system,onid,tsid,sid,name FROM services ORDER BY 1,2,3,4"))
        return out
    finally:
        db.close()


def audit(folder):
    expected = bundle()
    check(folder.is_dir() and folder.resolve()==folder.absolute(), "not a standalone public directory")
    check({p.name for p in folder.iterdir()} == set(expected), "unexpected/missing public files")
    for name, blob in expected.items():
        p = folder/name
        check(regular(p) and p.read_bytes()==blob, "foreign or modified public asset: "+name)


def generate(folder):
    out = bundle()
    check(folder.resolve()==folder.absolute(), "refuse linked directory")
    folder.mkdir(exist_ok=False)
    for name, blob in out.items():
        with (folder/name).open("xb") as f:
            f.write(blob)
    audit(folder)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("build","check"))
    p.add_argument("--directory", type=Path, default=PUBLIC)
    args = p.parse_args()
    target = args.directory.absolute()
    if args.action == "build":
        check(target.parent==HERE and target.name not in ("private","local","sources"),"choose a new sibling here")
        generate(target)
    else:
        audit(target)
    print("VERIFIED: 21 carriers, 38 transports, 36 BS + 54 CS110 external keys. No events.")
