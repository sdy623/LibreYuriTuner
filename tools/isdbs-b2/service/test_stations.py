"""No receiver or private recordings required."""
from contextlib import closing
import csv
from pathlib import Path
import tempfile
from unittest import TestCase

from yurituner import stations


class StationTests(TestCase):
    def test_programme_snapshot_is_escaped_and_keeps_gaps(self):
        from unittest.mock import patch
        epg = dict(at="2026-12-12T00:51:46+09:00", now=None, issues=[],
                   next=dict(title="<test>", start_jst="2026-12-12T01:00:00+09:00"))
        with patch.object(stations, "describe", return_value=dict(name="A&B", epg=epg)):
            html = stations.programmes({}, epg="example", feed="field").data
        for item in ("No listing", "&lt;test&gt;", "A&amp;B", epg["at"], "01:00 JST"):
            self.assertIn(item, html)

    def test_every_receiver_key_matches(self):
        with (stations.PUBLIC/"stations.tsv").open(encoding="utf8") as f:
            rows = list(csv.DictReader(f,delimiter="\t"))
        self.assertEqual(len(rows),90)
        for row in rows:
            band = "BS" if row["onid"]=="4" else "CS110"
            self.assertEqual(stations.describe(row)["name"],row["name"])
            hit = stations.channel(band,int(row["sid"]))
            self.assertEqual((hit["onid"],hit["tsid"]),(int(row["onid"]),int(row["tsid"])))
            self.assertFalse(hit["recorded_lock"])

    def test_missing_names_only_and_no_phantom_services(self):
        records=[dict(sid=161,tsid=tsid,onid=onid,name="SID 161")
                 for onid,tsid in [(4,0x4011),(7,0x7160),(4,0x4010),(None,0x4011)]]
        records.append(dict(records[0],name="SDT label"))
        labels=stations.enrich(records)
        self.assertEqual([r["name"] for r in labels],
                         ["BS-TBS","QVC（キュー・ヴィー・シー）","SID 161","SID 161","SDT label"])
        self.assertEqual(records[0]["name"],"SID 161")
        self.assertEqual(stations.enrich([]),[])

    def test_optional_cache_and_known_channel(self):
        bs=stations.channel("BS",161)
        self.assertEqual(bs["if_hz"],1049480000)
        self.assertEqual(stations.channel("CS110",161)["if_hz"],2013000000)
        with tempfile.TemporaryDirectory() as d:
            cache=Path(d)/"epg.db"
            self.assertIsNone(stations.describe(bs,epg=cache,feed="example")["epg"])
            self.assertFalse(cache.exists())
        with self.assertRaises(LookupError):
            stations.channel("BS",101)
        with closing(stations.guide.reader(stations.PUBLIC/"stations.db")) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(db.execute("SELECT value FROM metadata WHERE key='scope'").fetchone()[0],"public")
