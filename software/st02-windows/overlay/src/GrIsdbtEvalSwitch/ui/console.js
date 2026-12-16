(function () {
  'use strict';
  const $=id=>document.getElementById(id), i18n=window.ReceiverI18n, t=(key,values)=>i18n.t(key,values);
  const bridge=window.chrome?.webview;
  const yuriMode=document.body.dataset.receiver==='b2';
  const plot=new window.ReceiverConstellation.Plot($('constellation'));
  const transport=new window.ReceiverTransportMetrics.Panel($('desPanel'));
  const history=new window.ReceiverHistory.Panel($('debugDialog'),t);
  let rapidRate=window.ReceiverTransportMetrics.DEFAULT_RAPID_RATE;
  try { const saved=localStorage.getItem('libresdr.console.rapidRate');if(saved!==null)rapidRate=window.ReceiverTransportMetrics.threshold(Number(saved)); } catch {}
  $('rapidThreshold').value=rapidRate;
  const finite=value=>typeof value==='number'&&Number.isFinite(value);
  const number=(value,digits=2)=>finite(value)?value.toFixed(digits):'—';
  const count=value=>finite(value)?Math.max(0,Math.trunc(value)).toLocaleString('en-US'):'—';
  const text=(id,value)=>{const el=$(id),next=String(value ?? '—');if(el.textContent!==next)el.textContent=next;};
  const validPhases=new Set(['off','starting','running','tuning','waiting','recovering','stopping','scanning','error']);
  let snapshot=null, receivedAt=0, held=null, channelKey=null, mode='density', reference=true, actionPendingUntil=0, scanPendingAt=0;
  let deviceDraftDirty=false,deviceRevision=null,deviceCandidatesSignature='';

  // Keep the native dialog focus trap and restore focus only after the exit finishes.
  const reducedMotion=window.matchMedia('(prefers-reduced-motion: reduce)');
  function openDialog(dialog) {
    if(dialog.open)return;
    delete dialog.dataset.closing;
    document.body.classList.add('utility-open');
    dialog.showModal();
  }
  for(const dialog of [$('receiverSetupDialog'),$('helpDialog'),$('debugDialog')]) {
    let closingTimer=null,backdropPointer=null;
    const finish=()=>{clearTimeout(closingTimer);closingTimer=null;dialog.close();};
    const close=()=>{
      if(!dialog.open||dialog.dataset.closing==='true')return;
      if(reducedMotion.matches){finish();return;}
      dialog.dataset.closing='true';
      // A fallback also covers interrupted animations and backgrounded WebViews.
      closingTimer=setTimeout(finish,220);
    };
    dialog.addEventListener('cancel',event=>{event.preventDefault();close();});
    dialog.addEventListener('submit',event=>{
      if(event.target.matches('form[method="dialog"]')){event.preventDefault();close();}
    });
    dialog.addEventListener('animationend',event=>{
      if(event.target===dialog&&event.animationName==='utility-window-out'&&dialog.dataset.closing==='true')finish();
    });
    const outside=event=>{const r=dialog.getBoundingClientRect();return event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom;};
    dialog.addEventListener('pointerdown',event=>{backdropPointer=event.target===dialog&&outside(event)?event.pointerId:null;});
    dialog.addEventListener('pointerup',event=>{if(event.pointerId===backdropPointer&&event.target===dialog&&outside(event))close();backdropPointer=null;});
    dialog.addEventListener('pointercancel',()=>{backdropPointer=null;});
    dialog.addEventListener('close',()=>{
      clearTimeout(closingTimer);closingTimer=null;backdropPointer=null;
      if(!dialog.open)delete dialog.dataset.closing;
      if(!document.querySelector('.utility-dialog[open]'))document.body.classList.remove('utility-open');
    });
    reducedMotion.addEventListener('change',()=>{if(reducedMotion.matches&&dialog.dataset.closing==='true')finish();});
  }

  function isDemo(s) { return s.demo===true||s.fault?.deviceEvidence==='demo_only'; }
  function timing(s) {
    const stamp=typeof s.telemetryUpdatedAt==='string'?Date.parse(s.telemetryUpdatedAt):NaN;
    const age=Number.isFinite(stamp)?Math.max(0,Date.now()-stamp):null;
    const disconnected=!!receivedAt&&Date.now()-receivedAt>8000;
    const stale=!isDemo(s)&&s.phase!=='off'&&s.phase!=='scanning'&&(disconnected||(age!==null&&age>5000));
    return {age,disconnected,stale};
  }
  function stage(id,on,label,attention) {
    const el=$(id);el.className='stage-state'+(attention?' stale':on?' on':'');
    const labelElement=el.querySelector('span'),value=t(attention|| (on?label:'pending'));
    if(labelElement.textContent!==value)labelElement.textContent=value;
  }
  function faultLabel(fault) {
    const key='domain_'+String(fault.domain||'none'), label=t(key);
    return label===key?String(fault.domain):label;
  }
  function qualityMeter(value,label,level,digits=0) {
    text('qualityScore',number(value,digits));
    text('qualityLabel',label);
    $('qualityScore').closest('.quality').dataset.level=level;
    $('qualityBar').style.width=(value??0)+'%';
  }
  function post(action,values={}) {
    if(!snapshot||isDemo(snapshot)||!bridge||Date.now()<actionPendingUntil)return;
    // Wait for the controller's next snapshot; never display an optimistic RX state.
    actionPendingUntil=Date.now()+(action==='scanChannels'?5000:1800);
    if(action==='scanChannels')scanPendingAt=Date.now();
    try { bridge.postMessage({action,...values}); }
    catch { actionPendingUntil=0;scanPendingAt=0;text('notice',t('disconnectedMessage'));$('notice').hidden=false; }
    render();
  }
  function renderDevice(device,deviceBusy,yuri=false) {
    if(deviceRevision!==device.configurationRevision){deviceRevision=device.configurationRevision;deviceDraftDirty=false;}
    if(!deviceDraftDirty&&$('deviceUri').value!==(device.uri||''))$('deviceUri').value=device.uri||'';
    for(const id of ['deviceUri','applyDevice','discoverDevices','deviceCandidates'])$(id).disabled=!snapshot||!bridge||deviceBusy;
    const candidateSignature=JSON.stringify([i18n.locale,device.candidates||[]]);
    if(candidateSignature!==deviceCandidatesSignature){
      deviceCandidatesSignature=candidateSignature;$('deviceCandidates').replaceChildren();
      const prompt=document.createElement('option');prompt.value='';prompt.textContent=t('deviceChoose');$('deviceCandidates').append(prompt);
      for(const candidate of device.candidates||[]){const option=document.createElement('option');option.value=candidate.uri;const advertised=candidate.discoveredUri&&candidate.discoveredUri!==candidate.uri?' ('+candidate.discoveredUri+')':'';option.textContent=candidate.name+advertised+' · '+candidate.uri;$('deviceCandidates').append(option);}
    }
    $('deviceCandidates').hidden=!(device.candidates?.length>1||device.candidates?.length===1&&(yuri||device.status==='deviceAddressResolutionPartial'));
    text('deviceStatus',t(device.status||(yuri?'b2Unchecked':'deviceNotConfigured'))+(device.detail?' · '+device.detail:''));
  }
  let yuriReportSignature='', yuriLibrarySignature='';
  let yuriPlanSignature='';
  function setupYuriLabels() {
    const set=(selector,key)=>{const el=document.querySelector(selector);el.dataset.i18n=key;};
    set('.brand > span','b2Title');
    set('.channel-block > .eyebrow','b2Target');
    set('.receiver-status > .eyebrow','b2Status');
    set('.device-config > label','b2Device');
    set('#discoverDevices','b2Find');
    set('#focus span','b2Check');
    set('#sampleReadout > .eyebrow','b2LastIf');
    set('.readout.quality > .eyebrow','b2RsQuality');
    set('#qualityHistory h3 b','b2RsQuality');
    document.querySelector('.readout.quality .unit').textContent='%';
    document.querySelector('#qualityHistory h3 span').textContent='%';
    set('footer > span:first-child','b2Footer');
    document.querySelector('.brand-dtv').textContent='Tuner';
    document.querySelector('.platform strong').textContent='LibreSDR · DFX';
    document.querySelector('.device-config').setAttribute('aria-label','Yuri');
    $('deviceUri').placeholder='libresdr-yuri.local';
    document.querySelector('#sampleReadout .unit').textContent='MHz';
    $('toggle').querySelector('path').setAttribute('d','M7 4l10 6-10 6z');
    $('focus').querySelector('path').setAttribute('d','M3 10l5 5 9-9');
    $('scan').setAttribute('aria-controls','yuriScanConfirm');
    $('scan').setAttribute('aria-expanded','false');
    $('yuriFullScan').hidden=false;
    $('yuriNhkPolicy').hidden=false;
    $('yuriLibrary').hidden=false;
  }
  const b2Mhz=hz=>finite(hz)&&hz>0?number(hz/1e6,3):'—';
  function renderYuriPlan(plan) {
    const signature=JSON.stringify([i18n.locale,plan]);
    if(yuriPlanSignature===signature)return;
    yuriPlanSignature=signature;
    if(plan.length)text('yuriPlanSummary',t('b2PlanRange',{n:plan.length,first:b2Mhz(plan[0].ifHz),last:b2Mhz(plan.at(-1).ifHz)}));
    const list=$('yuriPlanFrequencies');list.replaceChildren();
    for(const row of plan){const li=document.createElement('li');li.textContent=row.carrier+' · '+b2Mhz(row.ifHz);list.append(li);}
  }
  function renderYuriReport(report,plan) {
    const signature=JSON.stringify([i18n.locale,report,plan]);
    if(yuriReportSignature===signature)return;
    yuriReportSignature=signature;
    const attempts=report?.attempts||[], services=report?.channels||[], perf=report?.performance||{}, c=perf.counters||{};
    const names=new Map(plan.map(row=>[row.ifHz,row.carrier]));
    function renderMetrics(id,metrics){
      const dl=$(id);dl.replaceChildren();
      for(const [label,value] of metrics){
        const box=document.createElement('div'), dt=document.createElement('dt'), dd=document.createElement('dd');
        dt.textContent=t(label);dd.textContent=value;box.append(dt,dd);dl.append(box);
      }
    }
    renderMetrics('yuriScanSummary',[
      ['b2Completed',finite(perf.completed)?count(perf.completed)+' / '+attempts.length:'—'],
      ['b2LockedCount',count(perf.locked)],['b2ServiceCount',count(services.length)],
      ['b2Elapsed',finite(perf.elapsed_ms)?number(perf.elapsed_ms/1000,2)+' s':'—'],
      ['b2Release',perf.drained===true?t('b2Drained'):perf.drained===false?t('b2NotDrained'):'—']
    ]);
    const body=$('yuriScanAttempts');body.replaceChildren();
    for(const row of attempts){
      const tr=document.createElement('tr');
      tr.dataset.lock=row.locked===true?'locked':row.locked===false?'unlocked':'unreported';
      for(const value of [names.get(row.if_hz)||'—',b2Mhz(row.if_hz),finite(row.actual_if_hz)&&row.actual_if_hz>0?number(row.actual_if_hz/1e6,6):'—',
        t(row.locked===true?'locked':row.locked===false?'b2NoLock':'b2NoResult'),count(row.first_lock_ms),number(row.rssi_db,2),count(row.services),count(row.read_packets),count(row.rs_bad)]){
        const td=document.createElement('td');td.textContent=value;tr.append(td);
      }
      body.append(tr);
    }
    $('yuriMonitorError').hidden=!perf.monitor_error;
    text('yuriMonitorError',perf.monitor_error?t('b2MonitorUnavailable')+' · '+perf.monitor_error:'');
    renderMetrics('yuriScanCounters',[
      ['b2Cc',count(c.cc)],['b2Tei',count(c.tei)],['b2FifoDrops',count(c.fifo_drops)],['b2TsDrops',count(c.ts_drops)],
      ['b2DdrWritten',count(c.ddr_written)],['b2DdrRead',count(c.ddr_read)],['b2AdcLosses',count(c.adc_losses)],
      ['b2TmccErrors',count(c.tmcc_errors)],['b2BadRs',count(c.rs_bad)]
    ]);
    text('yuriNhkExcluded',report?.excluded_nhk_services>0?t('b2NhkExcluded',{n:report.excluded_nhk_services}):'');
  }
  const b2Hex=id=>Number.isSafeInteger(id)?'0x'+id.toString(16).toUpperCase().padStart(4,'0'):'—';
  const b2Filter=value=>String(value??'').normalize('NFKC').toLocaleLowerCase();
  const serviceKey=row=>[row.standard||'ISDB-S',row.if_hz,row.tsid,row.sid].join(':');
  const serviceName=item=>item.referenceName||item.row.name||'SID '+item.row.sid;
  let pendingSignalSelection=null;
  function clearForYuriSelection(row){
    if(!snapshot?.yuriB2||!['watch','signal'].includes(snapshot.yuriB2.operation))return;
    const prior=snapshot.yuriB2.telemetry?.session;
    pendingSignalSelection={target:row?serviceKey(row):null,prior};
    held=null;
    snapshot={...snapshot,yuriB2:{...snapshot.yuriB2,switching:true,telemetry:null,observedAt:null}};
    renderYuri(snapshot);
  }
  const playYuri=row=>{
    clearForYuriSelection(row);
    post('yuriPlayChannel',{ifHz:row.if_hz,tsid:row.tsid,sid:row.sid,standard:row.standard||"ISDB-S"});
  };
  let pickerSignature='', pickerRows=new Map(), selectedKey='';
  function renderYuriPicker(b,watch,enabled) {
    const menu=$('yuriChannel');
    const entries=(b.channels||[]).filter(item=>item.playable===true&&item.row&&
      (b.operation!=='signal'||item.row.standard!=='ISDB-T'));
    const signature=JSON.stringify(entries.map(item=>[serviceKey(item.row),serviceName(item)]));
    // Keep the native menu (and keyboard focus) intact across periodic snapshots.
    if(signature!==pickerSignature){
      pickerSignature=signature;
      pickerRows=new Map(entries.map(item=>[serviceKey(item.row),item]));
      menu.replaceChildren(...['ISDB-S','ISDB-T'].flatMap(standard=>{
        const options=entries.filter(item=>(item.row.standard||'ISDB-S')===standard).map(item=>{
          const name=serviceName(item),sid='SID '+item.row.sid;
          return new Option(name===sid?name:name+'  ·  '+sid,serviceKey(item.row));
        });
        if(!options.length)return [];
        const group=document.createElement('optgroup');
        group.label=standard;
        group.append(...options);
        return [group];
      }));
    }
    const requested=watch&&b.requestedChannel;
    if(requested)selectedKey=serviceKey(requested);
    else if(!pickerRows.has(selectedKey))selectedKey=menu.options[0]?.value||'';
    const item=pickerRows.get(selectedKey);
    const name=item?serviceName(item):requested?.name||t('b2IdleChannel');
    const row=item?.row||requested;
    const sid=row?'SID '+row.sid:'';
    text('channel',name);text('yuriSid',sid);
    text('yuriStandard',row?(row.standard||'ISDB-S'):'');
    $('yuriStandard').hidden=!row;
    $('yuriSid').hidden=!sid||name===sid;
    menu.hidden=!menu.length;
    $('yuriArrow').toggleAttribute('hidden',menu.hidden);
    $('channelDisplay').classList.toggle('picker',!!menu.length);
    menu.disabled=!enabled||!menu.length;
    if(menu.value!==selectedKey)menu.value=selectedKey;
  }
  function renderYuriLibrary(b,plan,canPlay) {
    const channels=Array.isArray(b.channels)?b.channels:[];
    const query=b2Filter($('yuriChannelFilter').value.trim());
    const signature=JSON.stringify([i18n.locale,channels,plan,query,b.libraryStatus,b.libraryError,canPlay,b.operation]);
    if(yuriLibrarySignature===signature)return;
    yuriLibrarySignature=signature;
    const names=new Map(plan.map(carrier=>[carrier.ifHz,carrier.carrier]));
    const list=$('yuriServices');list.replaceChildren();
    let shown=0;
    for(const item of channels){
      const service=item?.row;
      if(!Number.isSafeInteger(service?.sid)||!Number.isSafeInteger(service.tsid))continue;
      const carrier=service.standard==='ISDB-T'?'T · '+b2Mhz(service.if_hz)+' MHz':names.get(service.if_hz)||(b2Mhz(service.if_hz)+' MHz');
      const name=serviceName(item);
      if(query&&![name,service.standard,service.name,service.sid,'SID '+service.sid,service.tsid,b2Hex(service.tsid),service.onid,carrier,b2Mhz(service.if_hz)]
        .some(value=>b2Filter(value).includes(query)))continue;
      const row=document.createElement('tr');
      const source=({scan:'b2LibraryScanSource',receipt:'b2LibraryReceiptSource',yuri_list:'b2LibraryYuriSource',historical_t:'b2LibraryHistorySource'})[service.source];
      const time=new Date(service.received_at);
      const cells=[name,carrier,b2Hex(service.tsid),service.sid,service.onid??'—',source?t(source):'—'];
      for(const [index,value] of cells.entries()){
        const cell=document.createElement('td');cell.textContent=String(value);
        const label=index===0&&item.referenceName?t('b2LibraryReference'):index===5&&Number.isFinite(time.getTime())
          ?time.toLocaleString(i18n.locale,{dateStyle:'medium',timeStyle:'short'}):null;
        if(label){const detail=document.createElement('small');detail.textContent=label;cell.append(detail);}
        row.append(cell);
      }
      const select=document.createElement('td'), play=document.createElement('button');
      play.type='button';play.className='button';
      play.textContent=t(b.operation==='watch'?'b2SwitchChannel':'b2PlayChannel');
      play.setAttribute('aria-label',play.textContent+' · '+name);
      play.disabled=!canPlay||item.playable!==true||b.operation==='signal'&&service.standard==='ISDB-T';
      play.addEventListener('click',()=>playYuri(service));
      select.append(play);row.append(select);
      list.append(row);shown++;
    }
    text('yuriLibraryCount',t(query?'b2LibraryFiltered':'b2LibrarySaved',{shown,n:channels.length}));
    $('yuriChannelScroll').hidden=!shown;
    $('yuriLibraryEmpty').hidden=!!shown;
    text('yuriLibraryEmpty',t(channels.length?'b2LibraryNoMatch':'b2LibraryEmpty'));
    $('yuriLibraryStatus').hidden=!b.libraryStatus;
    $('yuriLibraryStatus').dataset.state=b.libraryError?'error':'';
    text('yuriLibraryStatus',b.libraryStatus?t(b.libraryStatus)+(b.libraryError?' · '+b.libraryError:''):'');
    $('yuriTerrestrialHint').hidden=b.terrestrialAvailable||!channels.some(item=>item.row?.standard==='ISDB-T');
  }
  function renderCard(report, options, yuri=false) {
    const cas=yuri||report?.presenceOnly===true?window.ReceiverTransportMetrics.assessReaderPresence(report,options):
      window.ReceiverTransportMetrics.assessCas(report,options);
    $('casState').dataset.state=cas.state;text('casLabel',t(cas.label));
    $('casState').setAttribute('aria-label','B-CAS · '+t(cas.label));$('casStatus').title=t(cas.hint);
  }
  function renderYuri(s) {
    const b=s.yuriB2||{}, status=b.status||'b2Unchecked', operation=b.operation;
    const syncing=b.libraryStatus==='b2LibrarySyncing';
    const commandBusy=Date.now()<actionPendingUntil, busy=!!operation||commandBusy||syncing;
    const ready=status==='b2Ready', commandable=!!(snapshot&&bridge&&!busy);
    const current=b.telemetry||{}, watch=operation==='watch'||operation==='signal', allowNhk=b.allowNhk===true;
    const canSwitch=watch&&b.watchReady&&!b.switching&&!commandBusy&&!syncing;
    const failed=status==='b2Error'||!!b.playbackError;
    const waiting=watch?(!b.watchReady||b.switching):!!operation||status==='b2Busy';
    const plan=Array.isArray(b.bsPlan)?b.bsPlan:[];
    const statusKey=({probe:'b2Checking',discover:'b2Discovering',watch:'b2Watching',scan:'b2Scanning'})[operation]||status;
    document.body.dataset.phase=s.phase;
    $('connection').className='connection '+(failed?'error':waiting?'stale':watch||ready?'live':'');
    text('connectionText',t(!snapshot?'connecting':operation==='scan'?'scanning':watch?'running':ready?'ready':status==='b2Error'?'error':'off'));
    renderYuriPicker(b,watch,commandable||canSwitch);
    text('message',watch&&b.switching?t('b2Switching'):t(ready&&!operation&&!b.canOpenTv?'b2LibraryEmpty':statusKey));
    $('receptionSummary').dataset.state=failed?'error':waiting?'waiting':watch||ready?'ok':'unknown';
    text('receptionState',t(failed?'error':waiting?'pending':watch?'running':ready&&current.locked===true?'locked':ready?'ready':'pending'));
    renderCard(s.conditionalAccess,{running:operation==='watch'},true);
    text('toggleLabel',t('b2Watch'));text('scanLabel',t('b2Scan'));
    $('focus').classList.toggle('primary',!ready&&!busy);
    $('toggle').classList.toggle('primary',ready&&!!b.canOpenTv);
    for(const id of ['focus','toggle','scan'])$(id).disabled=!commandable||(id!=='focus'&&!ready);
    const terrestrialSelected=pickerRows.get(selectedKey)?.row?.standard==='ISDB-T';
    $('scan').disabled||=terrestrialSelected;
    $('scan').title=terrestrialSelected?t('b2TerrestrialScanUnavailable'):'';
    if(terrestrialSelected&&!$('yuriScanConfirm').hidden)hideYuriScan('single');
    $('toggle').disabled||=!b.canOpenTv;
    $('yuriFullScan').disabled=!commandable||!ready||!plan.length;
    $('yuriConfirmPlan').disabled=$('yuriFullScan').disabled;
    $('yuriAllowNhk').disabled=!commandable;
    $('yuriAllowNhk').checked=allowNhk;
    $('yuriSyncChannels').disabled=!(snapshot&&bridge)||commandBusy||syncing||!!operation&&!watch;
    renderYuriPlan(plan);
    renderYuriLibrary(b,plan,commandable&&ready||canSwitch);
    renderDevice(s.device||{},busy,true);
    if(operation==='watch')text('deviceStatus',t('b2InUse'));
    if(operation==='signal')text('deviceStatus',({zh:'仅监测信号，不启动 TVTest。',ja:'信号のみ測定中。TVTest は起動しません。'})[i18n.locale]||'Signal monitor · TVTest not started');
    $('notice').hidden=status!=='b2Error'&&!b.playbackError;
    $('notice').className='notice error';
    text('notice',b.playbackError||(status==='b2Error'?b.detail||t(status):''));
    const positive=value=>Number.isSafeInteger(value)&&value>0;
    text('inputRate',positive(current.actual_if_hz)?number(current.actual_if_hz/1e6,3):'—');
    text('dataAge',typeof current.sampled_at==='string'?new Date(current.sampled_at).toLocaleTimeString(i18n.locale):'—');
    const signal=window.Satellite.view(b);
    const rs=signal.rs;
    qualityMeter(rs?.good??null, rs?t('b2RsWindow',{bad:count(rs.bad),total:count(rs.packets)}):t('waitingData'),
      !rs?'unknown':rs.bad===0?'good':rs.bad<rs.packets?'weak':'bad',3);
    text('mer',finite(signal.mer)?number(signal.mer,2):'—');
    text('evm',finite(signal.evm)?number(signal.evm,2):'—');
    text('lockText',t(signal.active?'locked':'pending'));
    stage('iqBadge',signal.active,'detected',null);
    stage('ofdmBadge',signal.active,'locked',null);
    stage('tsBadge',signal.active&&current.transport?.packets>0,'flowing',null);
    transport.update(signal.transport,{hasData:signal.active},t);
    text('sourceIntegrity',signal.active?[signal.transport?.interval?.inputD,'—',signal.transport?.interval?.inputE].map(v=>v??'—').join(' / '):'— / — / —');
    text('queueDrops','—');
    history.observe({phase:signal.active?'running':b.switching?'tuning':'off',
      currentChannel:signal.key,telemetryUpdatedAt:b.observedAt,
      quality:{merDb:signal.mer,evmPercent:signal.evm,score:rs?.good}},{now:Date.now()});
    history.render();
    if(!signal.available || signal.key!==channelKey)held=null;
    channelKey=signal.key;
    renderPlot({phase:signal.available?'running':'off',constellation:signal},{stale:false},signal.available);
    text('plotSource',signal.source);
    text('plotEmptyDetail',signal.reason);

    const scan=window.ReceiverScanProgress.view(s,scanPendingAt);
    const report=b.scanReport, scanned=operation==='scan'||scan.visible||!!report;
    $('scanProgress').hidden=!scanned;$('scanProgress').dataset.state=scan.state;
    $('scanProgress').setAttribute('aria-busy',String(scan.busy));
    $('scanBar').hidden=!scan.busy;$('scanBar').removeAttribute('value');
    text('scanCount',finite(s.scan?.centerHz)?b2Mhz(s.scan.centerHz)+' MHz':b.planCount>1?t('b2CarrierCount',{n:b.planCount}):'—');
    text('scanStage',t(scan.busy?'scanBusy':report&&!report.failure?'scanComplete':'error'));
    text('scanMessage',scan.busy?t('b2Scanning'):report?(report.failure||t('b2ReportReady')):b.detail||t(status));
    $('scanDetail').hidden=true;
    $('yuriScanResults').hidden=!report||scan.busy;
    renderYuriReport(report,plan);
  }
  function renderPlot(s,tm,hasData) {
    const con=s.constellation||{};
    const stopped=s.phase==='off'||s.phase==='scanning';
    const points=stopped?[]:(Array.isArray(con.points)?con.points:[]);
    const frame=held||{points,modulation:stopped?'':con.modulation||'',layer:con.layer||'B'};
    const stats=plot.update(frame.points,{mode,reference,modulation:frame.modulation,dim:tm.stale||s.phase==='error'});
    text('plotSource',t('layerModulation',{layer:frame.layer,modulation:frame.modulation||'—'}));
    const haveReference=['64QAM','TC8PSK'].includes(frame.modulation);
    $('reference').disabled=!haveReference;
    $('referenceLegend').hidden=!reference||!haveReference;
    $('constellation').setAttribute('aria-label',t('plotDescription',{n:stats.points.length,mode:t(mode)}));
    text('pointCount',t('sampleCount',{n:count(stats.points.length)}));
    const details=[t('range')];
    if(stats.outside)details.push(t('outside',{n:count(stats.outside)}));
    if(stats.invalid)details.push(t('invalid',{n:count(stats.invalid)}));
    if(held)details.push(t('heldAt',{time:held.time}));
    text('plotDetail',details.join(' · '));
    $('plotOverlay').hidden=stats.points.length>0;
    text('plotEmptyTitle',t(s.phase==='scanning'?'scanPlot':stats.invalid?'invalidData':hasData?'acquiring':'noData'));
    text('plotEmptyDetail',t(s.phase==='scanning'?'scanPlotDetail':stats.invalid?'invalidDetail':hasData?'acquiringDetail':'noDataDetail'));
    $('plotFlag').hidden=!held&&!tm.stale;
    text('plotFlag',held&&tm.stale?t('held')+' · '+t('stale'):t(held?'held':'stale'));
    $('hold').disabled=stats.points.length===0&&!held;
    $('hold').setAttribute('aria-pressed',String(!!held));text('hold',t(held?'resume':'hold'));
    $('densityMode').setAttribute('aria-pressed',String(mode==='density'));
    $('pointsMode').setAttribute('aria-pressed',String(mode==='points'));
  }
  function render() {
    const s=snapshot||{phase:'off'}, phase=validPhases.has(s.phase)?s.phase:'error';
    if(yuriMode){renderYuri(s);return;}
    const demo=isDemo(s),tm=timing(s),q=s.quality||{},sig=s.signal||{},sync=s.synchronization||{},response=s.channelResponse||{};
    const rt=s.realtime||{},tuner=s.tunerTransport||{},interval=tuner.interval||{},rec=s.recording||{},fault=s.fault||{},timeline=s.qualityTimeline||{};
    const hasData=!['off','scanning'].includes(phase)&&(demo||tm.age!==null||finite(sig.adcRmsDbfs)||finite(q.merDb));
    const service=s.serviceActive===true || (s.serviceActive===undefined&&['running','starting','tuning','waiting','recovering'].includes(phase));
    const unhealthy=tm.stale||phase==='error';
    const stageAttention=hasData&&unhealthy?(tm.stale?'stale':'error'):null;
    const tunerAvailable=hasData&&tuner.available;
    const faultActive=!!fault.domain&&fault.domain!=='none';
    document.body.dataset.phase=phase;document.body.dataset.stale=String(tm.stale);document.body.classList.toggle('recording',rec.active===true);

    let state=phase==='running'?(sync.tsFlowing?'live':'ready'):phase==='stopping'?'stopped':phase;
    if(!snapshot)state='connecting';else if(tm.disconnected&&!demo)state='disconnected';else if(demo)state='preview';else if(phase==='error')state='error';else if(tm.stale)state='stale';
    $('connection').className='connection '+(['live','preview','stale','error'].includes(state)?state:'');text('connectionText',t(state));
    let messageKey=phase+'Message';
    if(!snapshot)messageKey=bridge?'connectingMessage':'standalone';else if(demo)messageKey='previewMessage';else if(tm.disconnected)messageKey='disconnectedMessage';else if(tm.stale)messageKey='staleMessage';else if(phase==='running'&&!sync.tsFlowing)messageKey='readyMessage';
    text('message',t(messageKey));
    const noticeKey=demo?null:phase==='error'?'errorMessage':tm.disconnected?'disconnectedMessage':tm.stale?'staleMessage':null;
    $('notice').hidden=!noticeKey;$('notice').className='notice'+(phase==='error'&&!demo?' error':'');text('notice',noticeKey?t(noticeKey):'');

    const channel=s.currentChannel;
    text('channel',demo?t('previewChannel'):phase==='off'||!channel||channel==='Waiting for TVTest channel selection'?t('waitingChannel'):finite(s.channelFrequencyHz)?window.ReceiverSetup.describeChannel(s):channel);
    const reception=window.ReceiverTransportMetrics.assess(s,{hasData,attention:stageAttention,preview:demo,rapidRate});
    $('receptionSummary').dataset.state=reception.state;
    $('receptionSummary').title=t('receptionHelp',{threshold:rapidRate});text('receptionState',t(reception.label));text('receptionExplanation',t('receptionHelp',{threshold:rapidRate}));
    for(const metric of ['D','E','S']) {
      const rate=reception.rates[metric];
      text('reception'+metric,window.ReceiverTransportMetrics.formatRate(rate));
      document.getElementById('reception'+metric).parentElement.dataset.state=rate===null?'unknown':rate===0?'ok':metric==='S'||rate<rapidRate?'warning':'error';
    }
    text('receptionCfo',number(hasData?sync.frequencyErrorHz:null,1));
    renderCard(s.conditionalAccess,{preview:demo,running:phase==='running',disconnected:tm.disconnected});
    $('casNotice').hidden=!(reception.rates.S>0);text('casNotice',t('casAttention'));
    $('antennaNotice').hidden=reception.label!=='healthErrors';text('antennaNotice',t('antennaAttention'));
    text('toggleLabel',t(phase==='stopping'?'stopping':service?'stop':'start'));
    $('toggle').classList.toggle('active',service&&!demo);
    const scanState=window.ReceiverScanProgress.view(s,scanPendingAt),commandBusy=Date.now()<actionPendingUntil,scanPending=scanState.pending;
    const device=s.device||{},deviceBusy=service||s.scanRunning===true||device.discovering===true||commandBusy;
    renderDevice(device,deviceBusy||demo);
    $('toggle').disabled=!snapshot||!bridge||demo||s.scanRunning===true||scanPending||phase==='stopping'||commandBusy||!service&&device.configured!==true;
    $('focus').disabled=!snapshot||!bridge||demo||commandBusy;
    $('open').disabled=!snapshot||!bridge||demo||commandBusy;
    const recordingReady=rec.canStart===true;
    $('record').disabled=!snapshot||!bridge||demo||(!rec.active&&!recordingReady)||commandBusy;
    $('scan').disabled=!snapshot||!bridge||demo||s.scanRunning===true||scanPending||!['off','error'].includes(phase)||commandBusy||device.configured!==true;
    text('scanLabel',t(s.scanRunning||scanPending?'scanBusy':'scanChannels'));
    for(const id of ['toggle','focus','open','record','scan'])$(id).title=demo?t('previewNotice'):id==='scan'?t('scanHint'):'';
    if(!demo&&!rec.active&&!recordingReady)$('record').title=String(rec.canStartReason||'Open TVTest and select a channel first.');
    const scan=s.scan||{},scanView=scanState.progress;
    $('scanProgress').hidden=!scanState.visible;
    $('scanProgress').dataset.state=scanState.state;
    $('scanProgress').setAttribute('aria-busy',String(scanState.busy));
    const stageKey={spectrum:'scanSpectrum',demod:'scanDemod',import:'scanImport',finalizing:'scanImport',complete:'scanComplete',failed:'error'}[scanView.stage]||'scanPreparing';
    text('scanStage',t(stageKey));
    const percent=scanState.percent;
    if(percent===null)$('scanBar').removeAttribute('value');else $('scanBar').value=percent;
    text('scanCount',(scanView.total>0?`${count(scanView.current)} / ${count(scanView.total)} · `:'')+(percent===null?'—':number(percent,0)+'%'));
    text('scanMessage',scanPending?t('scanPreparing'):i18n.source(scanView.message)||t(stageKey));
    text('scanDetail',[finite(scanView.centerHz)?number(scanView.centerHz/1e6,6)+' MHz':null,t('scanFound',{n:count(scanView.found)}),t('scanWeak',{n:count(scanView.weak)})].filter(Boolean).join(' · '));

    text('mer',number(hasData?q.merDb:null));text('evm',number(hasData?q.evmPercent:null));text('inputRate',number(hasData&&finite(s.measuredInputRate)?s.measuredInputRate/1e6:null,3));
    text('inputRatio',hasData&&finite(rt.inputRateRatio)?t('measuredRatio',{n:number(rt.inputRateRatio*100,1)}):t('waitingData'));
    $('sampleReadout').title=t('sampleRateInfo',{n:number(finite(s.targetSampleRateHz)?s.targetSampleRateHz/1e6:null,6)});
    const score=hasData&&finite(q.score)?Math.max(0,Math.min(100,q.score)):null;
    qualityMeter(score,stageAttention?t(stageAttention):hasData?i18n.source(q.label||t('qualityUnavailable')):t('waitingData'),
      unhealthy||score===null?'unknown':score>=70?'good':score>=40?'weak':'bad');
    stage('iqBadge',hasData&&finite(sig.adcRmsDbfs),'detected',stageAttention);
    stage('ofdmBadge',hasData&&sync.ofdmLock===true,'locked',stageAttention);
    stage('tsBadge',hasData&&sync.tsFlowing===true,'flowing',stageAttention);
    text('lockText',stageAttention?t(stageAttention):hasData?i18n.source(sync.lockState||t('pending')):t('pending'));
    for(const [id,value,digits] of [['rms',sig.adcRmsDbfs,1],['clip',sig.adcClipPercent,4],['cfo',sync.frequencyErrorHz,1],['sfo',sync.sampleErrorPpm,2],['ripple',response.rippleDb,2],['delay',response.delaySpreadUs,2]])text(id,number(hasData?value:null,digits));
    renderPlot(s,tm,hasData);

    const triple=values=>values.map(count).join(' / ');
    const sourceValues=hasData?[rt.ccBreaksInterval,rt.syncErrorsInterval,rt.teiPacketsInterval]:[];
    text('sourceIntegrity',sourceValues.length?triple(sourceValues):'— / — / —');
    $('sourceIntegrity').classList.toggle('fault',sourceValues.some(v=>finite(v)&&v>0));
    transport.update(tuner,{hasData,attention:stageAttention,rapidRate,postDescramble:s.tvtestTransport,preview:demo},t);
    text('desInterval',stageAttention?t(stageAttention):t('desInterval'));
    text('queueDrops',tunerAvailable?count(interval.queueDroppedDatagrams):'—');$('queueDrops').classList.toggle('fault',tunerAvailable&&interval.queueDroppedDatagrams>0);
    const trend=s.sustainedTransport||{};
    text('continuityStats',hasData?(trend.state?String(trend.state)+' · ':'')+t('continuitySummary',{d:count(trend.postWarmupCcBreaks),ppm:number(trend.ccPerMillionPackets),bad:count(trend.rollingBadWindows),windows:count(trend.rollingWindows),attempts:count(trend.reacquireAttempts),max:count(trend.maximumReacquireAttempts)}):'—');
    $('continuityStats').parentElement.classList.toggle('fault',trend.degraded===true);

    text('recording',rec.active?t('recordingTime',{time:rec.timecode||'00:00:00.000'}):t('noRecording'));
    text('recordingDetail',rec.active?rec.fileObserved?t('recordingConfirmed',{n:count(rec.badEvents)}):t('recordingPending'):'');
    text('recordLabel',t(rec.active?'recordStop':'recordStart'));
    const domain=faultLabel(fault);
    text('faultSummary',!snapshot?t('controllerWaiting'):faultActive?domain:demo?t('synthetic'):fault.deviceEvidence==='not_checked'?t('notChecked'):t('noFault'));
    $('faultSummary').classList.toggle('fault',faultActive);
    text('fault',`${domain} · ${String(fault.code||'—')}`);text('faultDetail',i18n.source(fault.detail));text('plan',window.ReceiverSetup.describePlan(s));
    text('qualityEvent',`${t('eventCount',{n:count(timeline.badEvents)})} · ${i18n.source(timeline.lastEvent||t('noEvents'))}`);
    text('stats',`B-RS ${hasData&&finite(s.layerBRs)?s.layerBRs.toExponential(2):'—'} · TS ${hasData&&finite(rt.outputRateRatio)?number(rt.outputRateRatio*100,1):'—'}% · ${tuner.available?t('queuePeak',{n:count(tuner.queue?.highWaterDatagrams)}):t('noTuner')}`);
    text('controllerMessage',i18n.controller(s)+(s.scanRunning&&scan.message?' · '+i18n.source(scan.message):''));
    const lines=(Array.isArray(s.log)?s.log:[]).map(value=>{try{const item=JSON.parse(value);return typeof item.message==='string'?item.message:String(value);}catch{return String(value);}});
    text('log',lines.length?lines.join('\n'):t('controllerWaiting'));
    text('dataAge',demo?t('synthetic'):tm.age!==null?t('freshAge',{n:Math.floor(tm.age/1000)}):hasData?t('noSourceTime'):t('noTelemetry'));
    history.render();
  }
  function receive(event) {
    let s=event.data;if(!s||typeof s!=='object'||Array.isArray(s)||typeof s.phase!=='string')return;
    if(yuriMode&&pendingSignalSelection&&s.yuriB2){
      const b=s.yuriB2,r=b.telemetry,p=pendingSignalSelection;
      const target=b.requestedChannel&&serviceKey(b.requestedChannel);
      if(!['watch','signal'].includes(b.operation)||b.playbackError||
          p.target&&target===p.target&&r?.session>0&&r.session!==p.prior&&!b.switching)
        pendingSignalSelection=null;
      else s={...s,yuriB2:{...b,switching:true,telemetry:null,observedAt:null}};
    }
    const nextKey=s.phase==='off'?'off':String(s.channelFrequencyHz??s.currentChannel??'');
    if(!yuriMode){
      if(channelKey!==nextKey||s.phase==='off'||s.phase==='tuning'||s.phase==='scanning')held=null;
      channelKey=nextKey;
    }
    snapshot=s;receivedAt=Date.now();actionPendingUntil=0;
    if(window.ReceiverScanProgress.acknowledges(s,scanPendingAt))scanPendingAt=0;
    if(!yuriMode)history.observe(s,{preview:isDemo(s),now:receivedAt});
    render();
  }
  for(const [id,action] of [['toggle','toggle'],['focus','focusTv'],['record','toggleRecording'],['open','openOutput'],['scan','scanChannels']])$(id).addEventListener('click',()=>{
    if(id==='toggle'&&yuriMode&&pickerRows.has(selectedKey)){playYuri(pickerRows.get(selectedKey).row);return;}
    if(id==='scan'&&yuriMode){openYuriScan('single');return;}
    post(action);
  });
  function hideYuriScan(mode,restore=false){
    const full=mode==='bs', form=$(full?'yuriFullConfirm':'yuriScanConfirm'), button=$(full?'yuriFullScan':'scan');
    form.hidden=true;button.setAttribute('aria-expanded','false');if(restore)button.focus();
  }
  function openYuriScan(mode){
    const full=mode==='bs';hideYuriScan(full?'single':'bs');
    $(full?'yuriFullConfirm':'yuriScanConfirm').hidden=false;
    $(full?'yuriFullScan':'scan').setAttribute('aria-expanded','true');
    $(full?'yuriConfirmPlan':'yuriScanIf').focus();
  }
  if(yuriMode){
    setupYuriLabels();
    $('yuriSignalOnly').addEventListener('click',()=>{
      const row=pickerRows.get(selectedKey)?.row;
      if(snapshot?.yuriB2?.operation==='signal'){
        clearForYuriSelection();post('toggleYuriSignal');
      }else if(row&&row.standard!=='ISDB-T')post('toggleYuriSignal',{ifHz:row.if_hz,tsid:row.tsid,sid:row.sid,standard:row.standard||"ISDB-S"});
    });
    $('yuriChannel').addEventListener('change',event=>{
      const menu=event.target, item=pickerRows.get(menu.value);
      if(menu.disabled||!item)return;
      // During playback the controller confirms the new selection or restores the old one.
      if(['watch','signal'].includes(snapshot.yuriB2.operation))playYuri(item.row);
      else {selectedKey=menu.value;render();}
    });
    const setExpanded=expanded=>{
      $('yuriLibraryBody').hidden=!expanded;
      $('yuriLibraryToggle').setAttribute('aria-expanded',String(expanded));
    };
    const libraryKey='libreyurituner.libraryExpanded';
    try {setExpanded(localStorage.getItem(libraryKey)==='true');} catch {}
    $('yuriLibraryToggle').addEventListener('click',()=>{
      setExpanded($('yuriLibraryBody').hidden);
      try {localStorage.setItem(libraryKey,String(!$('yuriLibraryBody').hidden));} catch {}
    });
    $('yuriSyncChannels').addEventListener('click',()=>post('syncYuriChannels'));
    $('yuriChannelFilter').addEventListener('input',()=>render());
    $('yuriAllowNhk').addEventListener('change',()=>post('setB2Nhk',{allowNhk:$('yuriAllowNhk').checked}));
    $('yuriFullScan').addEventListener('click',()=>openYuriScan('bs'));
    for(const [mode,form,button,cancel] of [['single','yuriScanConfirm','scan','yuriScanCancel'],['bs','yuriFullConfirm','yuriFullScan','yuriPlanCancel']]){
      $(cancel).addEventListener('click',()=>hideYuriScan(mode,true));
      $(form).addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();hideYuriScan(mode,true);}});
      $(form).addEventListener('submit',event=>{
        event.preventDefault();
        if($(button).disabled||$(form).hidden)return;
        hideYuriScan(mode,true);
        post('scanChannels',{mode,standard:'ISDB-S',confirmed:true,...(mode==='single'?{ifMhz:$('yuriScanIf').value}:{})});
      });
    }
  }
  $('deviceUri').addEventListener('input',()=>{deviceDraftDirty=true;});
  $('deviceUri').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();post('setDeviceUri',{uri:$('deviceUri').value});}});
  $('applyDevice').addEventListener('click',()=>post('setDeviceUri',{uri:$('deviceUri').value}));
  $('discoverDevices').addEventListener('click',()=>post('discoverDevices'));
  $('deviceCandidates').addEventListener('change',()=>{if($('deviceCandidates').value){$('deviceUri').value=$('deviceCandidates').value;deviceDraftDirty=true;}});
  for(const [id,lang] of [['langEn','en'],['langZh','zh'],['langJa','ja']])$(id).addEventListener('click',()=>{i18n.set(lang);i18n.apply();render();bridge?.postMessage({action:'setLocale',locale:lang});});
  $('help').addEventListener('click',()=>openDialog($('helpDialog')));
  $('advancedDebug').addEventListener('click',()=>{openDialog($('debugDialog'));history.render();});
  for(const [id,full] of [['fitArchitecture',false],['actualArchitecture',true]])$(id).addEventListener('click',()=>{$('architectureStage').classList.toggle('actual-size',full);$('fitArchitecture').setAttribute('aria-pressed',String(!full));$('actualArchitecture').setAttribute('aria-pressed',String(full));});
  $('rapidThreshold').addEventListener('change',()=>{rapidRate=window.ReceiverTransportMetrics.threshold(Number($('rapidThreshold').value));$('rapidThreshold').value=rapidRate;try{localStorage.setItem('libresdr.console.rapidRate',String(rapidRate));}catch{}render();});
  for(const [id,value] of [['densityMode','density'],['pointsMode','points']])$(id).addEventListener('click',()=>{mode=value;render();});
  $('reference').addEventListener('change',()=>{reference=$('reference').checked;render();});
  $('hold').addEventListener('click',()=>{
    if(held)held=null;
    else if(snapshot){const con=yuriMode?window.Satellite.view(snapshot.yuriB2||{}):snapshot.constellation||{};held={points:Array.isArray(con.points)?con.points.map(pair=>Array.isArray(pair)?pair.slice():pair):[],modulation:con.modulation||'',layer:con.layer||'B',time:new Date().toLocaleTimeString('en-GB',{hour12:false})};}
    render();
  });
  i18n.apply();render();
  if(bridge)bridge.addEventListener('message',receive);
  setInterval(()=>{if(snapshot)render();},1000);
})();
