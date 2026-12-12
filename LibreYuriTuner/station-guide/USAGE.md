# Station Guide · LibreYuriTuner Preview

**2026-12-12-bs** · 36 BS and 54 right-hand 110°CS reference services on 21 carriers / 38 transports. For first-generation ISDB-S only. No NHK opt-in data, EPG, personal scans, reception evidence or media are included. Keep the complete [public directory](public/NOTICE.md) including source and license notices. See [bindings](public/bs_bindings.tsv) for the six historically sourced secondary BS IDs.

### Offline queries · 离线查台

Run from StationGuide with Python 3.10+ / SQLite. No receiver or network is used.

```sh
python -X utf8 -B guide.py --dir public channel BS 161
python -X utf8 -B guide.py --dir public channel CS110 161
python -X utf8 -B guide.py --dir public station 4 0x4011 161
```

BS 161 → BS-TBS / 4 / 0x4011 / 1049.480 MHz. CS110 161 → QVC / 7 / 0x7160 / 2013 MHz. Never join by SID alone. Check the actual input IF against the LNB used. The external names are brand hints, not proof of lock. Do not send these frequencies to a tuner automatically.

**PS interface.** Receiver Service v1 can read the five-column UTF-8 [public/stations.tsv](public/stations.tsv) via its existing `--stations` startup option. It loads once on process start. Keep the current file and option as a rollback pair. This snapshot contains satellite rows only; do not overwrite the combined terrestrial/satellite table. The package has no installer and no effect on a running daemon.

**ReceiverLab**: run section 0 without a board. Use `stations.channel("BS", 151)` to inspect IF and IDs. For a real row selected in C, `stations.describe(desk.selected)` requires exact network, TS and service IDs. A private cache is optional:

```python
from yurituner import stations
row = stations.channel("BS", 151)
info = stations.describe(row, epg="my-local/epg.db", feed="field")
print(info["name"], (info["epg"] or {}).get("at"))
```

In section 0, set `EPG` to your own epg.db path for the Now/Next panel. Match `feed` to your capture. Keep private guide data outside this directory and clear outputs before sharing. The clock is from that feed, not necessarily the current time. No cache is created by this query.

**中文**：打开 ReceiverLab 第 0 节查台，台号不等于频点。BS 161 和 CS110 161 是不同服务。B 格仅按本次发现的完整标识补缺失名称，保留已有台名。卫星表是采集候选，不会触发搜台。设备侧旧合并台表不要覆盖；本包不安装、不切换服务。EPG 由本机单独维护，缺库也能查台。
