// BonDriver input and TVTest post-descrambler intervals have distinct sources.
// Raw encrypted input is activity (ENC); S means residual scrambling in TVTest.
(function (root, factory) {
  'use strict';
  const api=factory();
  if(typeof module==='object'&&module.exports)module.exports=api;
  else root.ReceiverTransportMetrics=api;
})(typeof window==='object'?window:globalThis, function () {
  'use strict';
  const metrics=['D','E','S'];
  const DEFAULT_RAPID_RATE=5;
  const threshold=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0.1&&value<=1000?value:DEFAULT_RAPID_RATE;
  const labels={D:'desDrop',E:'desError',S:'desScrambled'};
  const states={unknown:'qualityUnavailable',ok:'desZero',error:'desRapid',activity:'desActivity',encrypted:'desEncrypted',scrambled:'desScrambled',stale:'stale',attention:'error'};

  function readout(metric, raw, available, attention, seconds=null, rapidRate=DEFAULT_RAPID_RATE) {
    const value=available&&Number.isSafeInteger(raw)&&raw>=0?raw:null;
    const rapid=Number.isFinite(seconds)&&seconds>0&&value/seconds>=threshold(rapidRate);
    const state=value===null?'unknown':attention?(attention==='stale'?'stale':'attention'):value===0?'ok':metric==='S'?'scrambled':rapid?'error':'activity';
    return {metric,value,state,text:value===null?'—':value.toLocaleString('en-US')};
  }

  function postIsFresh(post,{preview=false,now=Date.now()}={}) {
    if(post?.available!==true||post.fresh!==true||post.synthetic===true&&!preview)return false;
    const stamp=typeof post.updatedAt==='string'?Date.parse(post.updatedAt):NaN;
    return (preview||Number.isFinite(stamp)&&now-stamp<=3000&&stamp-now<=1000)&&
      Number.isFinite(post.durationSeconds)&&post.durationSeconds>0;
  }

  function select(tuner, {hasData=false,attention=null,rapidRate=DEFAULT_RAPID_RATE,postDescramble=null,preview=false,now=Date.now()}={}) {
    const available=hasData&&tuner?.available===true;
    const postAvailable=hasData&&postIsFresh(postDescramble,{preview,now});
    return ['input','output'].map(stage=>({stage,metrics:metrics.map(metric=>{
      const result=stage==='input'
        ?readout(metric,tuner?.interval?.['input'+metric],available,attention,tuner?.interval?.durationSeconds,rapidRate)
        :readout(metric,postDescramble?.[metric.toLowerCase()],postAvailable,attention,postDescramble?.durationSeconds,rapidRate);
      if(stage==='input'&&metric==='S'&&result.value!==null&&!attention)result.state='encrypted';
      return result;
    })}));
  }

  function formatRate(value) {
    return value===null?'—':value===0?'0':value<0.01?'<0.01':value.toLocaleString('en-US',{maximumFractionDigits:2});
  }

  function assessReaderPresence(report,{now=Date.now(),preview=false}={}) {
    const unknown={state:'unknown',label:'b2ReaderUnknown',hint:'b2ReaderUnknownHelp'};
    if(report?.presenceOnly!==true||report.synthetic===true&&!preview)return unknown;
    const stamp=typeof report.updatedAt==='string'?Date.parse(report.updatedAt):NaN;
    if(!Number.isFinite(stamp)||stamp-now>1000)return unknown;
    if(now-stamp>5000)return {...unknown,label:'casStale',hint:'casStaleHelp'};
    if(report.available!==true)return unknown;
    if(report.readerConnected===false)return {...unknown,label:'b2NoReader',hint:'b2NoReaderHelp'};
    if(report.readerConnected!==true)return unknown;
    if(report.cardPresent===false)return {...unknown,label:'b2NoCard',hint:'b2NoCardHelp'};
    if(report.cardPresent===true)return {state:'present',label:'b2CardInserted',hint:'b2CardPresenceHelp'};
    return unknown;
  }

  function assessCas(report,{now=Date.now(),preview=false,running=false,disconnected=false}={}) {
    const unknown={state:'unknown',label:'casNotChecked',hint:'casNotCheckedHelp'};
    if(disconnected||report?.available!==true||report.synthetic===true&&!preview)return unknown;
    const stamp=typeof report.updatedAt==='string'?Date.parse(report.updatedAt):NaN;
    if(!Number.isFinite(stamp)||stamp-now>1000)return unknown;
    if(now-stamp>5000)return {...unknown,label:'casStale',hint:'casStaleHelp'};
    const inserted=hint=>({state:'warning',label:'casVerify',hint});
    if(report.readerConnected===false)return {state:'error',label:'casNoReader',hint:'casNoReaderHelp'};
    if(report.readerConnected!==true)return unknown;
    if(report.cardPresent===false)return {state:'error',label:'casNoCard',hint:'casNoCardHelp'};
    if(report.cardPresent!==true)return unknown;
    if(report.code==='not_bcas'||report.cardInitialized===false&&report.code!=='bcas_protocol_unsupported')
      return {state:'error',label:'casNotBcas',hint:'casUnsupportedHelp'};
    if(report.code==='bcas_protocol_unsupported')
      return {state:'error',label:'casProtocolUnsupported',hint:'casProtocolHelp'};
    if(report.cardType==='B-CAS'&&report.cardInitialized===true)
      return {state:'ok',label:'casCardReady',hint:'casCardReadyHelp'};
    const diagnostics={
      multiple_cards:['casMultiple','casMultipleHelp'],card_busy:['casBusy','casBusyHelp'],
      card_query_timeout:['casTimeout','casQueryFailedHelp'],card_query_unavailable:['casCheckFailed','casQueryFailedHelp'],
      card_communication_failed:['casReadError','casCommunicationHelp'],card_removed:['casNoCard','casNoCardHelp'],
      bcas_response_invalid:['casInvalidResponse','casResponseHelp'],
      bcas_command_rejected:['casCommandRejected','casResponseHelp'],bcas_initialization_rejected:['casInitFailed','casResponseHelp']
    };
    if(Object.hasOwn(diagnostics,report.code)) {
      const [label,hint]=diagnostics[report.code];return {state:'warning',label,hint};
    }
    if(report.descrambling==='error')return {state:'warning',label:'casReadError',hint:'casDescramblingHelp'};
    if(report.descrambling==='working')return inserted('casVerifyHelp');
    return {state:'warning',label:'casChecking',hint:'casCheckingHelp'};
  }

  function assess(snapshot, {hasData=false,attention=null,preview=false,now=Date.now(),rapidRate=DEFAULT_RAPID_RATE}={}) {
    const result={state:'unknown',label:'healthWaiting',rates:{D:null,E:null,S:null}};
    if(snapshot.phase==='off'||snapshot.phase==='stopping')return {...result,label:'healthStandby'};
    if(snapshot.phase==='scanning')return {...result,label:'scanning'};
    if(snapshot.phase==='error')return {...result,state:'error',label:'error'};
    if(attention)return {...result,state:attention==='stale'?'unknown':'error',label:attention==='stale'?'healthStale':'error'};
    if(!hasData)return result;
    const tuner=snapshot.tunerTransport||{};
    const stamp=typeof tuner.updatedAt==='string'?Date.parse(tuner.updatedAt):NaN;
    if(!preview&&(!Number.isFinite(stamp)||now-stamp>3000||stamp-now>1000))return {...result,label:Number.isFinite(stamp)?'healthStale':'healthWaiting'};
    const seconds=tuner.interval?.durationSeconds;
    const interval=tuner.interval||{};
    if(tuner.available!==true||tuner.readError||!Number.isFinite(seconds)||seconds<=0||
      ['inputD','inputE','outputD','outputE'].some(key=>!Number.isSafeInteger(interval[key])||interval[key]<0))return result;
    const post=snapshot.tvtestTransport;
    const validPost=postIsFresh(post,{preview,now});
    const rates={D:Math.max(interval.inputD,interval.outputD)/seconds,E:Math.max(interval.inputE,interval.outputE)/seconds,S:null};
    for(const metric of metrics) {
      const raw=post?.[metric.toLowerCase()];
      if(validPost&&Number.isSafeInteger(raw)&&raw>=0) {
        const rate=raw/post.durationSeconds;
        rates[metric]=metric==='S'?rate:Math.max(rates[metric],rate);
      }
    }
    if(snapshot.phase!=='running'||snapshot.synchronization?.ofdmLock!==true||snapshot.synchronization?.tsFlowing!==true)
      return {...result,state:'waiting',label:'healthAcquiring',rates};
    const transportFault=['queueDroppedDatagrams','invalidDatagrams','socketErrors'].some(key=>tuner.interval[key]>0)||snapshot.sustainedTransport?.degraded===true;
    if(rates.D>=threshold(rapidRate)||rates.E>=threshold(rapidRate))return {state:'error',label:'healthErrors',rates};
    if(rates.D>0||rates.E>0||transportFault)return {state:'warning',label:'healthMinorErrors',rates};
    if(rates.S>0)return {state:'warning',label:'healthScrambled',rates};
    if(rates.S===null)return {...result,rates};
    return {state:'ok',label:'healthOk',rates};
  }

  class Panel {
    constructor(element) {
      this.stages=new Map(Array.from(element.querySelectorAll('[data-des-stage]'),stage=>[
        stage.dataset.desStage,new Map(Array.from(stage.querySelectorAll('[data-des-metric]'),cell=>[
          cell.dataset.desMetric,{cell,value:cell.querySelector('dd strong')}
        ]))
      ]));
    }

    update(tuner, options, t) {
      for(const stage of select(tuner,options))for(const result of stage.metrics) {
        const {cell,value}=this.stages.get(stage.stage).get(result.metric);
        if(value.textContent!==result.text)value.textContent=result.text;
        cell.dataset.state=result.state;
        const encoded=stage.stage==='input'&&result.metric==='S';
        value.setAttribute('aria-label',`${encoded?'ENC':result.metric} · ${t(encoded?'desEncrypted':labels[result.metric])}: ${result.text} · ${t(states[result.state])}`);
      }
    }
  }
  return {readout,select,formatRate,assess,assessCas,assessReaderPresence,postIsFresh,threshold,DEFAULT_RAPID_RATE,Panel};
});
