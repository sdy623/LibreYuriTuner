// Receiver overlay. Never interpret broadcast markup in the WebView.
(() => {
  if(document.body.dataset.receiver!=='b2')return;
  const $=id=>document.getElementById(id);
  const tr=(en,zh,ja)=>({zh,ja})[window.ReceiverI18n.locale]||en;
  const panel=document.createElement('details');
  panel.className='sat-monitor';
  panel.id='satDiagnostics';
  panel.open=true;
  const grid=document.querySelector('.analysis-grid');
  grid.before(panel);
  const summary=document.createElement('summary');
  panel.append(summary,grid);
  const signalButton=document.createElement('button');
  signalButton.id='yuriSignalOnly';
  signalButton.type='button';signalButton.className='button';
  const signalTools=document.createElement('div');signalTools.className='sat-tools';
  signalTools.append(signalButton);grid.before(signalTools);
  const side=grid.querySelector('.signal-panel');
  const note=side.querySelector('.signal-footnote');
  delete note.dataset.i18n;
  const syncLabel=$('ofdmBadge').previousElementSibling;
  delete syncLabel.dataset.i18n;
  const debug=document.createElement('details'), debugTitle=document.createElement('summary');
  const diagnostics=document.createElement('div');
  diagnostics.className='sat-counters';
  debug.open=true;
  debug.append(debugTitle,diagnostics);$('debugDialog').querySelector('.history-grid').before(debug);
  const groups=Array.from({length:5},(_,group)=>{
    const list=document.createElement('dl'),header=document.createElement('h3');
    list.className='metric-list';
    const box=document.createElement('section');box.append(header,list);diagnostics.append(box);
    const cells=Array.from({length:group===4?7:group===3?6:5},()=>{
      const row=document.createElement('div'),k=document.createElement('dt'),v=document.createElement('dd');
      row.append(k,v);list.append(row);return [k,v];
    });
    return (name,pairs)=>{
      header.textContent=name;
      cells.forEach(([k,v],index)=>{
        k.textContent=pairs[index][0];v.textContent=pairs[index][1]??'—';
      });
    };
  });
  const inputSource=document.querySelector('[data-des-stage=input] .des-stage-heading span');
  diagnostics.prepend(diagnostics.lastElementChild);
  const errorRateNote=document.createElement('p');errorRateNote.className='dialog-note';debug.append(errorRateNote);
  const desPosition=$('desPosition');
  const inputHelp=document.querySelector('[data-i18n=desErrorHelp]');
  const alertHelp=$('receptionExplanation');
  delete desPosition.dataset.i18n;delete inputHelp.dataset.i18n;
  inputSource.textContent='Yuri · MPEG-TS';
  alertHelp.hidden=true;
  const data=document.createElement('details');
  data.className='sat-monitor';data.id='yuriDataBroadcast';
  panel.after(data);
  const heading=document.createElement('summary'), toolbar=document.createElement('div');
  const label=document.createElement('label'), sid=document.createElement('input'), open=document.createElement('button');
  const select=document.createElement('select'), caption=document.createElement('p'), canvas=document.createElement('canvas');
  canvas.width=960;canvas.height=540;canvas.hidden=true;
  canvas.setAttribute('role','img');canvas.setAttribute('aria-label','BML');
  const fileSidLabel=document.createElement('span');
  label.append(fileSidLabel,sid);sid.type='number';sid.min=1;sid.max=65535;sid.value=151;
  toolbar.className='sat-tools';select.hidden=true;select.setAttribute('aria-label','BML');
  open.className='button';
  const live=document.createElement('button');
  live.id='yuriLiveBml';
  open.id='yuriOpenBml';
  caption.id='yuriBmlStatus';
  live.className='button primary';
  let session=null,liveSid=null,bookKey='',currentDataKey='',pendingLive='';
  live.onclick=()=>bridge?.postMessage({action:'liveBml',sid:liveSid});
  toolbar.append(live,label,open,select);data.append(heading,toolbar,caption,canvas);
  const keys=document.createElement('div'), articles=document.createElement('select');
  const article=document.createElement('article');
  keys.className='sat-tools sat-keys';
  keys.hidden=articles.hidden=article.hidden=true;
  article.className='sat-article';
  articles.setAttribute('aria-label','ANN');
  canvas.before(keys);canvas.after(article);
  // Local shortcuts for the recorded BS-01 profile, never a broadcast URL.
  const target=(name)=>book?.pages.findIndex(p=>p.name===name+'.bml'&&
    p.pid===book.pages[0].pid+(name==='weather'?1:0));
  const remote=['top','recommend','event','news','weather'].map((name,i)=>{
    const key=document.createElement('button');
    key.className='button';key.dataset.page=name;
    key.style.setProperty('--key',['var(--line)','#488afb','#ef5054','#47cf75','#efbd36'][i]);
    key.onclick=()=>{
      const index=target(name);
      if(index>=0){select.selectedIndex=index;changePage();}
    };
    keys.append(key);return key;
  });
  keys.append(articles);
  heading.setAttribute('aria-keyshortcuts','D');
  document.addEventListener('keydown',event=>{
    if(event.defaultPrevented||event.isComposing||event.repeat||event.ctrlKey||event.altKey||event.metaKey||
       event.target.closest?.('input,select,textarea,[contenteditable=true]')||document.querySelector('dialog[open]'))return;
    if(event.key.toLowerCase()==='d'){
      event.preventDefault();data.open=!data.open;
      heading.focus({preventScroll:true});
      if(data.open){
        data.scrollIntoView({block:'start'});
        if(!book&&!live.disabled)live.click();
      }
    }else if(data.open&&!keys.hidden&&data.contains(event.target)){
      const color=['ColorF0Red','ColorF1Green','ColorF2Yellow','ColorF3Blue'].indexOf(event.key);
      if(color>=0){event.preventDefault();remote[[2,3,4,1][color]].click();}
    }
  });
  const bridge=window.chrome?.webview;
  let book=null, generation=0, phase='idle', previous='',rs=null, service=null, dataStatus='off';
  async function paint(){
    const page=book?.pages[select.selectedIndex], version=++generation;
    canvas.hidden=true;
    article.hidden=true;article.textContent='';
    if(!page)return;
    const box=Array.isArray(page.viewport)&&page.viewport.length===2&&
      page.viewport.every(Number.isInteger)&&page.viewport[0]>=24&&page.viewport[0]<=960&&
      page.viewport[1]>=24&&page.viewport[1]<=540?page.viewport:null;
    canvas.width=box?.[0]||960;canvas.height=box?.[1]||540;
    canvas.style.width=box?'min(100%, '+Math.min(box[0]*2,960)+'px)':'';
    const ctx=canvas.getContext('2d');
    ctx.fillStyle=page.news?.length?'#edf1f5':'#050a11';ctx.fillRect(0,0,canvas.width,canvas.height);
    for(const item of page.items.slice(0,256)){
      const {x,y,w,h}=item;
      if(![x,y,w,h].every(Number.isFinite)||w<=0||h<=0)continue;
      if(Array.isArray(item.fill)&&item.fill.length===3&&item.fill.every(v=>Number.isInteger(v)&&v>=0&&v<=255)){
        ctx.fillStyle='rgb('+item.fill.join(',')+')';ctx.fillRect(x,y,w,h);
      }else if(Number.isInteger(item.image)){
        const url=book.images[item.image];
        if(typeof url!=='string'||!/^data:image\/(png|jpeg|gif);base64,[A-Za-z0-9+/]+=*$/.test(url))continue;
        const img=new Image();
        img.src=url;
        try {await img.decode();} catch {continue;}
        if(version!==generation)return;
        ctx.drawImage(img,x,y,w,h);
      } else if(typeof item.text==='string'){
        ctx.save();ctx.beginPath();ctx.rect(x,y,w,h);ctx.clip();
        ctx.font=item.size+'px "Yu Gothic", sans-serif';ctx.textBaseline='top';
        ctx.fillStyle='rgb('+item.rgb.join(',')+')';
        let line='',offset=0;
        for(const ch of item.text){
          if(ch==='\n'||ctx.measureText(line+ch).width>w){
            ctx.fillText(line,x,y+offset);offset+=item.size*1.2;line='';
          }
          if(ch!=='\n')line+=ch;
        }
        ctx.fillText(line,x,y+offset);ctx.restore();
      }
    }
    if(version!==generation)return;
    if(page.news?.length){
      ctx.textBaseline='top';
      ctx.font='bold 16px "Yu Gothic", sans-serif';
      if(page.name==='top.bml'){
        ctx.fillStyle='#fff';ctx.fillText(page.news[0].title,392,362,532);
      }else if(page.name==='news.bml'){
        const at=Math.max(0,articles.selectedIndex),row=page.news[at];
        ctx.fillStyle='#152f51';ctx.fillRect(432,26,479,268);
        ctx.textAlign='center';ctx.fillStyle='#dbe8ff';ctx.fillText('TV  ·  SID '+book.sid,672,150);
        ctx.textAlign='start';
        for(let j=0,first=Math.floor(at/5)*5;j<5&&first+j<page.news.length;j++){
          ctx.fillStyle=first+j===at?'#075ea4':'#253752';
          ctx.fillText((first+j===at?'▶ ':'   ')+page.news[first+j].title,52,110+j*35,356);
        }
        ctx.fillStyle='#122e49';ctx.font='bold 20px "Yu Gothic", sans-serif';
        ctx.fillText(row.title,58,314,814);
        ctx.font='17px "Yu Gothic", sans-serif';
        const excerpt=Array.from(row.body.replace(/\s+/g,' '));
        for(let j=0;j<5;j++)ctx.fillText(excerpt.slice(j*48,j*48+48).join(''),58,352+j*24,832);
        article.textContent=row.body;article.hidden=false;
      }
    }
    canvas.hidden=false;
  }
  function changePage(){
    const page=book?.pages[select.selectedIndex];
    keys.hidden=!(book?.sid===151&&book.pages[0]?.name==='top.bml'&&book.pages[0].news?.length);
    for(const key of remote){
      const name=key.dataset.page+'.bml';
      key.disabled=keys.hidden||target(key.dataset.page)<0;
      key.setAttribute('aria-pressed',String(page?.name===name));
    }
    articles.replaceChildren();
    if(page?.name==='news.bml')for(const [i,row] of (page.news||[]).entries()){
      articles.add(new Option((i+1)+' · '+row.title));
    }
    articles.hidden=!articles.length;
    paint();
  }
  select.onchange=changePage;articles.onchange=paint;
  open.onclick=()=>{
    if(!sid.checkValidity()||!Number.isInteger(sid.valueAsNumber))return;
    bridge?.postMessage({action:'viewBml',sid:sid.valueAsNumber});
  };
  function broadcast(){
    const names=tr(['Home','Picks','Events','News','Weather'],['首页','推荐','活动','新闻','天气'],['トップ','イチオシ','イベント','ニュース','天気']);
    remote.forEach((key,i)=>{if(key.textContent!==names[i])key.textContent=names[i];});
    heading.textContent='[d]  '+tr('Data broadcast','数据广播','データ放送')+'  ·  BML'+(service?'  /  '+service:'');
    fileSidLabel.textContent=tr('File SID ','文件 SID ','ファイル SID ');
    open.textContent=tr('Open local TS','打开本地 TS','ローカル TS を開く');
    open.disabled=['loading','capturing'].includes(phase)||!bridge;
    live.disabled=open.disabled||!liveSid;
    live.textContent=tr('Read current service','接收当前台','現在の放送を受信');
    caption.textContent=phase==='capturing'?tr('Reading carousel · Up to 30 s','接收轮播中 · 最长 30 秒','受信中 · 最大 30 秒'):
      phase==='loading'?tr('Reading…','正在解析…','解析中…'):
      phase==='failed'?tr('Unable to read TS','无法解析该 TS','TS を解析できません'):
      book?(book.pages.length?'SID '+book.sid+' · '+book.pages.length+' / '+book.parsed+' BML · '+
        (session?tr('Static snapshot · Scripts off','静态快照 · 脚本已禁用','静的な受信画面 · スクリプト無効'):tr('Static replay · Scripts off','静态回放 · 脚本已禁用','静的再生 · スクリプト無効')):
        book.carousel?.scrambled>0?tr('Data packets are scrambled; no readable page in this sample.',
          '本段数据包有加扰，没有可读页面。','このサンプルはデータがスクランブルされ、表示可能なページがありません。'):
        tr('No drawable BML for this service.','该 SID 没有可绘制的 BML 页面。','表示できる BML がありません。')):
      dataStatus==='warming'?tr('Waiting for the TVTest data tap','等待 TVTest 数据接收模块就绪','TVTest データ取得の準備を待機中'):
      dataStatus==='scrambled'?tr('Data carousel signalled · only scrambled packets observed',
        '当前节目有数据广播，但只观察到加扰的数据包','データカルーセルあり · スクランブルされたパケットのみを確認'):
      dataStatus==='no-carousel'?tr('No data carousel signalled by this service','当前节目没有通报数据广播轮播','このサービスにはデータカルーセルがありません'):
      dataStatus==='off'?tr('Open TVTest from this console, then press d here','从本控制台打开 TVTest，选台后回这里按 d','この画面から TVTest を起動し、選局後ここで d を押してください'):
      tr('Clear packets only · No card or return channel','仅读取明流 · 数据页不访问卡或网络','平文のみ · データ画面からカード・通信へのアクセスなし');
  }
  bridge?.addEventListener('message',({data:msg})=>{
    if(!msg?.bml&&!msg?.bmlState)return;
    pendingLive=msg.live&&['capturing','loading'].includes(msg.bmlState)?currentDataKey:'';
    phase=msg.bmlState||'ready';book=msg.bml||null;session=msg.session||null;
    bookKey=session?currentDataKey:'';
    select.replaceChildren();
    for(const page of book?.pages||[]){
      const option=document.createElement('option');
      option.textContent=page.name+'  ·  '+page.pid+' / '+page.module;
      select.append(option);
    }
    select.hidden=!select.length;broadcast();changePage();
  });
  // Report RS integrity on newly received packets only. Never apply terrestrial
  // quality thresholds or infer RF quality from RSSI or a stale counter.
  let base=null,interval=null;
  function view(b){
    const r=b.telemetry||{}, f=r.fpga||{}, s=r.symbols||{}, ts=r.transport||{};
    const age=Date.now()-Date.parse(b.observedAt);
    const inSignal=b.operation==='signal';
    signalButton.textContent=inSignal?tr('Stop signal monitor','停止信号监测','信号測定を停止'):
      tr('Monitor signal only','仅监测信号','信号のみ測定');
    signalButton.disabled=!bridge||b.switching||!!b.operation&&!inSignal||!inSignal&&
      (!b.canOpenTv||document.querySelector('#yuriChannel')?.value.startsWith('ISDB-T:'));
    const terrestrial=r.standard==='ISDB-T'||b.requestedChannel?.standard==='ISDB-T';
    const tracked=(b.operation==='watch'||inSignal)&&!b.switching&&r.state==='playing'&&r.session>0&&r.locked&&age>=0&&age<1800;
    const tReady=terrestrial&&r.standard==='ISDB-T'&&r.t_transport==='TS188';
    const active=tracked&&(terrestrial?tReady:f.valid&&f.age_ms>=0&&f.age_ms<550);
    const key=active?[r.session,r.actual_if_hz,r.tsid,r.sid,f.epoch].join(':'):'';
    const available=!!(active&&!terrestrial&&s.source==='SYM1'&&s.epoch===f.epoch&&Number.isFinite(r.symbol_age_ms)&&
      r.symbol_age_ms>=0&&r.symbol_age_ms+age<1500&&Array.isArray(s.points)&&s.points.length===1024);
    if(key!==previous){base=null;interval=null;rs=null;previous=key;}
    if(active&&base?.at!==b.observedAt){
      const packets=ts.packets-base?.packets,bad=ts.rs_bad_tags-base?.bad;
      rs=Number.isSafeInteger(packets)&&packets>0&&Number.isSafeInteger(bad)&&bad>=0&&bad<=packets
        ? {packets,bad,good:100*(1-bad/packets),ppm:1e6*bad/packets}:null;
      const delta=(value,prior)=>Number.isSafeInteger(value)&&value>=0&&(!base||Number.isSafeInteger(prior)&&value>=prior)
        ? value-(base?prior:0):null;
      interval={inputD:delta(ts.cc,base?.cc),inputE:delta(ts.tei,base?.tei),inputS:delta(ts.encrypted,base?.encrypted),
        durationSeconds:base?(Date.parse(b.observedAt)-Date.parse(base.at))/1000:null};
      base={at:b.observedAt,packets:ts.packets,bad:ts.rs_bad_tags,cc:ts.cc,tei:ts.tei,encrypted:ts.encrypted};
    }
    const lanes=active?(ts.pids||[]).filter(row=>row.role==='dsmcc'):[];
    currentDataKey=active?[r.session,r.requested_if_hz,r.tsid,r.sid,terrestrial?'T':f.epoch].join(':'):'';
    if(pendingLive&&pendingLive!==currentDataKey){phase='idle';pendingLive='';}
    if(session&&(!active||session!==r.session||bookKey!==currentDataKey)){
      session=null;book=null;phase='idle';select.replaceChildren();select.hidden=true;changePage();
    }
    const encryptedOnly=lanes.length>0&&lanes.every(row=>row.packets>0&&row.encrypted>=row.packets);
    dataStatus=b.operation!=='watch'?'off':!active||!b.dataReady?'warming':encryptedOnly?'scrambled':lanes.length?'live':'no-carousel';
    liveSid=dataStatus==='live'&&Number.isInteger(ts.pmt_pid)&&r.backend==='b2'?r.sid:null;
    service=lanes.length?lanes.length+' DSM-CC PID'+(lanes.some(x=>x.encrypted>0)?' · '+tr('Scrambled','加扰','スクランブル'):''):null;
    broadcast();
    const metric=(v,n=0)=>Number.isFinite(v)?v.toFixed(n):'—';
    const stage=active?r.switch||{}:{}, run=active?f.run||{}:{}, mux=active?ts:{};
    debugTitle.textContent=tr('Counters & switching','接收计数与换台耗时','受信カウンター・選局時間');
    groups[0]('RF / FPGA',[['Epoch',active?f.epoch:null],['ADC loss',run.adc_losses],
      ['ADC restart',run.adc_restarts],['Sync loss',run.sync_losses],['RX overrun',run.rx_overruns]]);
    groups[1]('FIFO / DDR',[['Peak',active?f.fifo_peak:null],['Queued',active?f.ddr_occupancy:null],
      ['Accepted',run.accepted],['Filtered',run.filtered],['TS drops',run.ts_drops]]);
    groups[2]('TS / FEC',[['Packets',mux.packets],['RS corrected',mux.rs_corrected_packets],
      ['RS bad',mux.rs_bad_tags],['PSI CRC',mux.psi_crc_errors],['Malformed',mux.malformed]]);
    const path=['sid','tsid','tune'].includes(stage.path)?stage.path.toUpperCase():'—';
    const streamWait=Number.isFinite(stage.first_send_ms)&&Number.isFinite(stage.pmt_ready_ms)&&
      stage.first_send_ms>=stage.pmt_ready_ms?stage.first_send_ms-stage.pmt_ready_ms:null;
    groups[3](path+' · ms',[['ACK',stage.worker_ack_ms],['First TS',stage.first_ts_ms],
      ['PAT',stage.pat_ms],['PMT',stage.pmt_ready_ms],['First send',stage.first_send_ms],
      [tr('PMT → send','PMT → 首包发送','PMT → 初回送信'),streamWait]]);
    groups[4](tr('RF details','射频详情','RF 詳細'),[['RSSI · dB',active?metric(r.rf?.rssi_db,1):null],
      [tr('Gain · dB','增益 · dB','利得 · dB'),active?metric(r.rf?.gain_db,1):null],
      ['C/N · dB',active?metric(r.rf?.cn_db,1):null],
      ['BER',active&&Number.isFinite(r.rf?.ber)&&r.rf.ber>=0&&r.rf.ber<=1?r.rf.ber.toExponential(2):null],
      ['TSID',active&&Number.isSafeInteger(r.tsid)?'0x'+r.tsid.toString(16).toUpperCase():null],
      [tr('RS bad packets · ppm','RS 坏包率 · ppm','RS 不良パケット率 · ppm'),rs&&metric(rs.ppm,1)],
      [tr('Sample age · ms','样本年龄 · ms','経過時間 · ms'),available?metric(r.symbol_age_ms+age):null]]);
    errorRateNote.textContent=tr('RS counts packets in the current TS, not bit errors. C/N and BER are shown only if measured.',
      'RS 统计当前 TS 的坏包，不是误码率。C/N 和 BER 只有实测值才显示。','RS は選択 TS の不良パケット数です。C/N と BER は実測時のみ表示します。');
    const standard=terrestrial?'ISDB-T':'ISDB-S';
    summary.textContent=tr('Demodulation','解调监测','復調モニター')+'  ·  '+standard+(active?' · SID '+r.sid:'');
    syncLabel.textContent=standard+' '+tr('lock','同步','同期');
    note.textContent=terrestrial?tr('T streams the full multiplex. No T constellation measurement is available.',
      'T 输出完整传输流，当前没有地面波星座图测量。','T は多重 TS を送出します。地デジ星座図は未計測です。'):
      tr('MER/EVM estimates use the nearest ideal unit 8PSK point.','MER／EVM 以最近的理想单位幅度 8PSK 点估算。','MER／EVM は最も近い理想 8PSK 点からの推定値。');
    desPosition.textContent=tr('Yuri input: D = CC events, E = TEI, ENC = encrypted packets. TVTest output is unavailable without verified post-descramble counters.',
      'Yuri 输入：D＝连续计数异常，E＝TEI，ENC＝加扰包。没有确认的解扰后计数时，TVTest 输出显示 —。',
      'Yuri 入力：D＝CC 不連続、E＝TEI、ENC＝暗号化パケット。復号後の実測値がない場合、TVTest 出力は —。');
    inputHelp.textContent=tr('Yuri input E is the number of TS packets flagged TEI.','Yuri 输入 E 是带 TEI 标记的 TS 包数。','Yuri の入力 E は TEI フラグ付き TS パケット数。');
    return {key,active,available,rs,transport:{available:active&&!!interval,interval},mer:available?s.mer_db:null,
            evm:available?s.evm_percent:null,points:available?s.points:[],modulation:terrestrial?null:'TC8PSK',
            source:available?'SYM1 · TC8PSK · '+f.epoch:standard,
            reason:terrestrial?tr('T constellation not measured','未测量 T 星座图','地デジ星座図は未計測'):
              tr('Waiting for a fresh SYM1 snapshot','等待本次选台的 SYM1 快照','新しい SYM1 を待機中')};
  }
  window.Satellite={view};
})();
