"""Notebook helpers. Nothing is opened or tuned on import."""
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from html import escape
from pathlib import Path
import io
import json
import sys

from board import Board
from receiver import Replay, Tuner
from psi import Tables, _packet


def table(headers, rows):
    """Display untrusted service names as text, including in Jupyter."""
    rows = list(rows)
    if 'IPython' in sys.modules:
        from IPython import get_ipython
        if get_ipython() is not None:
            from IPython.display import HTML, display
            def tr(row, heading=False):
                tag = 'th' if heading else 'td'
                return '<tr>' + ''.join(
                    '<{0} style="padding:6px 12px;text-align:left">{1}</{0}>'.format(
                        tag, escape(str(value))) for value in row) + '</tr>'
            display(HTML('<div style="overflow:auto"><table style="font-variant-numeric:tabular-nums">'
                         '<thead style="background:#13465a;color:white">' + tr(headers, True)
                         + '</thead><tbody>' + ''.join(map(tr, rows)) + '</tbody></table></div>'))
            return
    for row in [headers] + rows:
        print(' | '.join(map(str,row)))


@contextmanager
def session(mode, *, records=None, if_hz=None, text_mode='arib', hwh=None,
            confirmed=False, radio=None, end_flags=None, expected_records=None):
    """One action per context; never leave a board active between cells."""
    if mode == 'board':
        with Board(hwh, confirmed=confirmed, **(radio or {})) as tv:
            try:
                yield tv
            except Exception:
                if 'status' in tv.last:
                    diagnostics(tv.last)
                raise
    elif mode in ('replay','iq'):
        r = Replay(records, if_hz=if_hz,end_flags=end_flags,expected_records=expected_records)
        yield Tuner(r,r,text_mode=text_mode)
    else:
        raise ValueError('mode: replay / iq / board')


def stages(debug):
    def fmt(*keys):
        return ' / '.join(str(debug.get(k,'—')) for k in keys)
    flags = debug.get('flags')
    return [
        ('输入','在线 / 锁定', '—' if flags is None else
         ' / '.join('是' if flags & mask else '否' for mask in (1,2))),
        ('ADC / CDC','丢样 / 重启 / RX 溢出',fmt('adc_losses','adc_restarts','rx_overruns')),
        ('同步与纠错','错误 / TMCC 错误 / RS 不可纠',fmt('errors','tmcc_errors','rs_bad')),
        ('TS','输出包 / 丢弃 / 错误',fmt('packets_or_tmcc','ts_drops','ts_errors')),
        ('硬件选流','接纳 / 主动过滤 / 格式错误',fmt('accepted','filtered','malformed')),
        ('FIFO','峰值 / 当前 / 满丢',fmt('peak','level','dropped')),
        ('DDR','写指针 / 读指针 / 周期',fmt('head','tail','cycles'))]


def diagnostics(row):
    rf = row['radio']
    print('IF %.6f MHz · %.2f MS/s' % (rf['if_hz']/1e6,rf['sample_rate_hz']/1e6),
          '虚拟调谐' if rf.get('simulated') else
          '带宽 %.2f MHz · %s · %s dB · %s' %
          (rf['bandwidth_hz']/1e6,rf['gain_mode'],rf['gain_db'],rf['rf_port']))
    if 'iq' in rf:
        table(['IIO 预采','位宽','最小','最大','直流均值','RMS','触及量程端点'],
              [(k,x['bits'],x['low'],x['high'],x['dc'],x['rms'],x['rails'])
               for k,x in rf['iq'].items()])
        if any(x['low']==x['high'] for x in rf['iq'].values()):
            print('I 或 Q 预采为常数，检查输入与采样通路。')
    table(['位置','观测量','读数'],stages(row['debug']) + [
        ('接收记录','读入 / 坏包 / RS 修正字节', (row['read_packets'],row['bad_packets'],row['corrected'])),
        ('边界','超帧结束标记 / 源序号缺口', (row['superframe_ends'],row['sequence_omissions']))])
    if 'dma' in row['status']:
        print('停止前 DMA：',row['status']['dma'])
    d=row['debug']
    if d.get('dropped') or d.get('rx_overruns') or d.get('adc_losses') or d.get('ts_drops'):
        print('检测到丢失：分别定位输入、解调输出与 DDR 排空速度。')
    if not d['flags']&2:
        print('未锁定：先确认 IQ 持续有效，再检查 IF、制式、增益和驻留时间。')
    elif not row['read_packets']:
        print('已锁但无记录：检查 TS_ID、TMCC、DDR 和队列状态。')
    elif not any(s['services'] for s in row.get('streams',[{'services':1}])):
        print('已锁定，但没有通过校验的完整节目表。请核对 RS 坏包、PAT/PMT 和驻留时间。')


def choose(catalog, index=0, *, sid=None, tsid=None, if_hz=None):
    channels=catalog['channels']
    if any(v is not None for v in (sid,tsid,if_hz)):
        matches=[ch for ch in channels if
                 (sid is None or sid==ch['service_id']) and
                 (tsid is None or tsid==ch['tsid']) and
                 (if_hz is None or if_hz==ch['carrier']['if_hz'])]
        if len(matches)!=1:
            raise ValueError('匹配到 %d 个节目，请核对 IF、TS_ID 和 SID' % len(matches))
        return matches[0]
    if type(index) is not int or not 0<=index<len(channels):
        raise ValueError('请使用本次搜台结果中的节目序号')
    return channels[index]


def audit(stream, channel):
    """One sequential check after DMA has stopped. Memory bounded by PID count."""
    counts, errors, last = Counter(),Counter(),{}
    scrambled=0
    psi=Tables(channel['name_encoding'])
    while True:
        p=stream.read(188)
        if not p:
            break
        pid,cc,_,payload,reset=_packet(p)
        counts[pid]+=1
        if p[1]&128:
            errors['TEI']+=1
        if p[3]&192:
            scrambled+=1
        if reset:
            last.pop(pid,None)
        if payload and pid!=8191:
            if pid in last:
                prev,old=last[pid]
                if old==p:
                    errors['duplicate']+=1
                elif cc!=(prev+1)%16:
                    errors['CC']+=1
            last[pid]=cc,p
        psi.feed(p)
    if (psi.tsid!=channel['tsid'] or set(psi.programs)!={channel['service_id']}
            or channel['service_id'] not in psi.pmts):
        raise ValueError('输出 PAT / PMT 与所选节目不一致')
    return dict(packets=sum(counts.values()),bytes=188*sum(counts.values()),
                pids=dict(counts),errors=dict(errors),scrambled=scrambled,psi=dict(psi.stats))


def export_json(path, data):
    with Path(path).open('x',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2)


def receive(config, channel, save_as=None, *, seconds=2, acquire=2, hd_preview=False):
    """Use a fresh file for long captures. A failed run never overwrites a TS."""
    path=Path(save_as) if save_as is not None else None
    # Only the known 20 MB offline fixture needs more than the live preview limit.
    limit_mib=32 if hd_preview and config['mode']=='replay' else 16
    memory=io.BytesIO() if path is None else None
    if path is not None:
        log=path.with_suffix(path.suffix+'.json')
        if log.exists():
            raise FileExistsError(log)
    with (memory if memory is not None else path.open('x+b')) as out:
        def write(data):
            if memory is not None and out.tell()+len(data)>limit_mib*1024**2:
                raise BufferError(f'预览超过 {limit_mib} MiB，请设置 SAVE_AS 后重新录制')
            out.write(data)
        with session(**config) as tv:
            report=tv.receive(channel,write,seconds=seconds,acquire=acquire)
        out.seek(0)
        report['audit']=audit(out,channel)
        if report['output_packets']!=report['audit']['packets']:
            raise ValueError('TS 输出包数和读回不符')
        report.update(mode=config['mode'],channel=channel,
                      completed_utc=datetime.now(timezone.utc).isoformat(),
                      source=str(config.get('hwh') if config['mode']=='board' else config.get('records')))
        if path is not None:
            export_json(log,report)
        return report, memory.getvalue() if memory is not None else None


def grab(config, carrier, directory, *, seconds=1, tsid=None):
    """Explicit second acquisition; keep original sequence/tag for replay."""
    dest=Path(directory)
    dest.mkdir(exist_ok=False)
    with (dest/'records.bin').open('xb') as out, session(**config) as tv:
        report=tv.capture(carrier,out.write,seconds=seconds,tsid=tsid)
    report.update(mode=config['mode'],format='<II188s',sample_if=carrier.if_hz,
                  text_mode='arib' if config['mode']=='board' else tv.text_mode,
                  completed_utc=datetime.now(timezone.utc).isoformat())
    export_json(dest/'capture.json',report)
    return report


def read_json(p):
    return json.loads(p.read_text(encoding='utf-8'))


def hd_fixture():
    here = Path(__file__).resolve().parent
    if (here/'fixtures').is_dir():return here/'fixtures/hd10'
    return here.parents[2]/'analysis/isdbs-b2/highrate/hd10'


def prepare(mode, *, case='full', records_file=None, replay_if=None, iq_file=None,
            confirmed=False, hwh=None, radio=None, describe=None):
    """Resolve the input independently from the live capture lifecycle."""
    say, draw = (print, table) if describe is None else ((lambda *a, **k: None), (lambda *a: None))
    if mode not in ('iq','replay','board'):
        raise ValueError('未知模式')
    if mode=='board' and confirmed is not True:
        raise PermissionError('实板未确认，未访问设备')
    src = Path(__file__).resolve().parent
    bundled = (src/'fixtures').is_dir()
    base = src/'fixtures' if bundled else src.parents[2]/'analysis/isdbs-b2/sim'
    reference_case='snr7'
    meta, rust, records, reference = {}, None, None, False
    virtual_if = replay_if
    text_mode = 'arib'
    if mode == 'iq':
        if bundled:
            raise RuntimeError('IQ 仿真需要工程内已有的 Verilator 与 SigMF 文件，请使用源码版 Notebook')
        import iq_lab
        info = iq_lab.inspect_input(iq_file)
        say(info['iq'], info['description'], flush=True)
        meta = iq_lab.demodulate(iq_lab.OUTPUT_ROOT/datetime.now().strftime('%Y%m%d-%H%M%S-%f'), iq_file)
        records = Path(meta['records'])
        reference = info['default_fixture']
        say('本次 RTL 输出：',records)
        if reference:
            draw(['TS_ID','输出包数','Rust 跳过','逐字节一致'],
                  [(hex(t['tsid']),t['packets'],t['warmup_packets_skipped'],t['rust_equal_after_warmup'])
                   for t in meta['streams']])
            if not meta['baseline_records_equal'] or not all(t['rust_equal_after_warmup'] for t in meta['streams']):
                raise RuntimeError('本次 RTL 与基准不一致，请保留输出排查')
    elif mode == 'replay':
        if records_file is None:
            if case not in ('full','overflow','snr5','snr6','hd10'):
                raise ValueError('回放案例：full / hd10 / overflow / snr5 / snr6')
            records = base/case/'records.bin'
            if case=='hd10':
                records = hd_fixture()/'rtl/records.bin'
                if not (hd_fixture()/'comparison.json').is_file():
                    raise FileNotFoundError('此目录没有完整的 hd10 实验报告。请使用含高清回放的便携目录或在源码工程完成十秒验收。')
            if case in ('snr5','snr6'):
                reference_case=case
                if not bundled:
                    records=base.parent/'iq-lab'/('notebook-'+case+'-01')/'records.bin'
            meta = read_json(records.with_name('results.json'))
            reference = case!='hd10'
            if case=='hd10':
                meta['highrate']=read_json(hd_fixture()/'comparison.json')
        else:
            records = Path(records_file)
            sidecar = records.with_name('capture.json')
            if sidecar.exists():
                cap = read_json(sidecar)
                if cap['format']!='<II188s' or cap['records']*196!=records.stat().st_size:
                    raise ValueError('记录与采集说明不匹配')
                if virtual_if is None:
                    virtual_if = cap['sample_if']
                text_mode = cap['text_mode']
                meta = dict(snapshot=cap['debug'], packets=cap['records'])
                if 'iq' in cap.get('radio',{}):
                    meta['prime_iq']=cap['radio']['iq']
                say('记录来源：',cap['mode'],cap['completed_utc'])
    if mode != 'board':
        if virtual_if is None:
            virtual_if = 1_049_480_000
        if reference:
            text_mode = 'ascii'
            rust = read_json(base/(reference_case+'-rust.json') if bundled else
                             src.parents[2]/'analysis/isdbs-samples'/reference_case/'rust.json')
        size = records.stat().st_size
        if (not size and (meta.get('packets')!=0 or 'flags' not in meta.get('snapshot',{}))) or size % 196 or meta.get('packets',size//196)*196!=size:
            raise ValueError('输入不是完整的 B2 记录')
        say(records.name, '·',size//196,'条 · 虚拟 IF',virtual_if,'Hz')
        if rust:
            draw(['Rust 参考','载波偏差 Hz','符号率 MSym/s','MER dB','帧头正确 / 帧','TMCC / 超帧','滑移'],
                  [(reference_case,round(rust['carrier_offset_hz'],2),round(rust['symbol_rate_hz']/1e6,3),
                    round(rust['main_mer_db'],2),f"{rust['headers_ok']} / {rust['frames']}",
                    f"{rust['tmcc_ok']} / {rust['superframes']}",rust['slips'])])
        if 'snapshot' in meta:
            draw(['源记录 · 停机前','观测量','原始快照'],stages(meta['snapshot']))
            if meta['snapshot'].get('dropped'):
                say('注意：源 FIFO 满丢',meta['snapshot']['dropped'],'包；重新回放不会补回。')
    else:
        say('等待扫频时绑定 HWH，先核对参数：',hwh, radio)
    if describe is not None:
        describe(meta, rust)
    return dict(mode=mode, records=records, if_hz=virtual_if, text_mode=text_mode,
                hwh=hwh, confirmed=confirmed, radio=dict(radio or {}),
                end_flags=meta.get('snapshot',{}).get('flags'),expected_records=meta.get('packets'))


def show_catalog(catalog):
    channels = catalog['channels']
    rows = catalog['attempts']
    print('锁定 %d / %d 个频点 · %d 路 TS · %d 个节目' %
          (sum(r['locked'] for r in rows),len(rows),sum(len(r['streams']) for r in rows),len(channels)))
    table(['扫频序号','IF MHz','状态','读包','TS_ID','节目数'],
          [(i,f"{r['radio']['if_hz']/1e6:.6f}",'锁定' if r['locked'] else '未锁定',r['read_packets'],
            ', '.join('0x%04X'%s['tsid'] for s in r['streams']) or '—',
            sum(s['services'] for s in r['streams'])) for i,r in enumerate(rows)])
    table(['节目序号','名称','IF MHz','网络 ID','TS_ID','SID','PMT PID','加扰提示'],
          [(i,ch['name'],ch['actual_if_hz']/1e6,ch['original_network_id'] if ch['original_network_id'] is not None else '—',
            '0x%04X'%ch['tsid'],ch['service_id'],hex(ch['pmt_pid']),'CA' if ch['scrambled'] else '未标记')
            for i,ch in enumerate(channels)])
    if not channels:
        print('没有完整节目。请看第 7 节；实板可增加 DWELL，回放需换更长记录。')


def show_channel(chosen):
    print('%s  ·  %.6f MHz  →  TS 0x%04X  →  SID %d' %
          (chosen['name'],chosen['actual_if_hz']/1e6,chosen['tsid'],chosen['service_id']))
    print('PAT v%d · PMT v%d · PCR %s · CA PID %s' %
          (chosen['pat_version'],chosen['pmt_version'],hex(chosen['pcr_pid']),chosen['ca_pids']))
    kinds = {2:'MPEG-2 视频',15:'AAC',27:'H.264',36:'HEVC',6:'私有数据'}
    table(['ES PID','类型码','内容'],[(hex(x['pid']),hex(x['stream_type']),
          kinds.get(x['stream_type'],'其他')) for x in chosen['streams']])


def show_audit(check, save_as):
    errors=check['errors']
    print('输出：',save_as or '内存 payload','·',check['packets'],'包 ·',check['bytes'],'字节')
    table(['188 字节同步与节目表','CC 跳变','重复','TEI','加扰包','PSI 异常'],
          [('已核对',*(errors.get(k,0) for k in ('CC','duplicate','TEI')),check['scrambled'],check['psi'] or '无')])
    table(['输出 PID','包数'],[(hex(k),v) for k,v in sorted(check['pids'].items())])
    if check['scrambled']:
        print('含加扰载荷，已保留原包；不作解密或播放判定。')
    if errors or check['psi']:
        print('检测到传输或表异常，请核对第 7 节的输入和丢包计数。')
