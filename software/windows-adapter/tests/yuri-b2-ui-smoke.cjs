// Exercise the embedded console with an offline WebView-message fixture, in a temporary Edge profile.
// Run the app's --export-ui first; no actual B2, WSL, IIO or TVTest is opened.
const { spawn } = require('node:child_process');
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const assert = require('node:assert/strict');

const folder = path.resolve(process.argv[2] || 'tests/artifacts/desktop-preview');
const edge = process.env.EDGE_PATH || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

async function run() {
  const profile = await fs.mkdtemp(path.join(folder, 'edge-'));
  const browser = spawn(edge, ['--headless=new', '--remote-debugging-port=0', '--disable-background-networking',
    '--window-size=1120,820', '--user-data-dir='+profile, 'about:blank'], { windowsHide: true, stdio: 'ignore' });
  let socket;
  try {
    let port;
    for (let i=0;i<60&&!port;i++) {
      try { port = (await fs.readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]; }
      catch { await delay(100); }
    }
    assert.ok(port,'Edge debugging endpoint is ready');
    const pages = await fetch('http://127.0.0.1:'+port+'/json/list',{signal:AbortSignal.timeout(5000)}).then(response=>response.json());
    socket = new WebSocket(pages.find(value=>value.type==='page').webSocketDebuggerUrl);
    const calls = new Map();
    let id = 0;
    socket.addEventListener('message',event=>{
      const message=JSON.parse(event.data);
      if(calls.has(message.id)) {
        const [resolve,reject]=calls.get(message.id); calls.delete(message.id);
        if(message.error)reject(Error(message.error.message)); else resolve(message.result);
      }
    });
    await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve);socket.addEventListener('error',reject);});
    const cdp=(method,params={})=>new Promise((resolve,reject)=>{
      const key=++id, timeout=setTimeout(()=>{calls.delete(key);reject(Error(method+' timed out'));},5000);
      calls.set(key,[value=>{clearTimeout(timeout);resolve(value);},error=>{clearTimeout(timeout);reject(error);}]);
      socket.send(JSON.stringify({id:key,method,params}));
    });
    const js=async expression=>{
      const result=await cdp('Runtime.evaluate',{expression,returnByValue:true});
      if(result.exceptionDetails)throw Error(result.exceptionDetails.exception?.description||result.exceptionDetails.text);
      return result.result.value;
    };
    const navigate=async file=>{
      await cdp('Page.navigate',{url:pathToFileURL(path.join(folder,file)).href});
      for (let i=0;i<40;i++) {
        try { if(await js('location.href.endsWith('+JSON.stringify(file)+') && typeof window.fixtureReceive === "function"'))return; }
        catch {}
        await delay(100);
      }
      throw Error('Console did not initialize');
    };
    const screenshot=async name=>{
      const {cssContentSize:{width,height}}=await cdp('Page.getLayoutMetrics');
      const image=await cdp('Page.captureScreenshot',{format:'png',captureBeyondViewport:true,clip:{x:0,y:0,width,height,scale:1}});
      await fs.writeFile(path.join(folder,name),Buffer.from(image.data,'base64'));
    };
    await cdp('Page.enable');
    await cdp('Page.addScriptToEvaluateOnNewDocument',{source:`
      window.fixtureMessages=[];
      window.chrome=window.chrome||{};
      window.chrome.webview={
        postMessage: message=>fixtureMessages.push(message),
        addEventListener: (type, fn)=>{if(type==='message')window.fixtureReceive=value=>fn({data:value});}
      };
    `});
    await navigate('original.html');
    assert.equal(await js('document.querySelector(".brand h1").textContent'),'LibreYuriDTV');
    assert.equal(await js('getComputedStyle(document.querySelector(".analysis-grid")).display'),'grid');
    assert.equal(await js('document.getElementById("yuriScanConfirm").hidden'),true);
    assert.equal(await js('document.getElementById("yuriNhkPolicy").hidden'),true);
    assert.equal(await js('document.getElementById("yuriFullScan").hidden'),true);
    assert.equal(await js('document.getElementById("yuriLibrary").hidden'),true);
    await screenshot('original.png');
    await navigate('yuri-b2.html');
    const device={uri:'libresdr-yuri.local',configured:true,configurationRevision:0,candidates:[]};
    const bsPlan=[['01',1049480000],['03',1087840000],['05',1126200000],['09',1202920000],['13',1279640000],
                  ['15',1318000000],['19',1394720000],['21',1433080000],['23',1471440000]].map(([id,ifHz])=>({carrier:'BS-'+id,ifHz}));
    const state=(status,{yuriB2,...more}={})=>({phase:'off',device:{...device,status},...more,yuriB2:{status,bsPlan,...yuriB2}});
    const emit=async value=>await js('fixtureReceive('+JSON.stringify(value)+')');
    assert.equal(await js('document.querySelector(".brand h1").textContent'),'LibreYuriTuner');
    assert.equal(await js('document.title'),'LibreYuriTuner · ISDB-S FPGA');
    assert.equal(await js('getComputedStyle(document.querySelector(".analysis-grid")).display'),'none');
    await emit(state('b2Unchecked'));
    assert.equal(await js('document.getElementById("toggle").disabled'),true);
    assert.equal(await js('document.getElementById("scan").disabled'),true);
    assert.equal(await js('document.getElementById("yuriFullScan").disabled'),true);
    assert.equal(await js('document.getElementById("yuriAllowNhk").checked'),false);
    await js('document.getElementById("focus").click()');
    assert.deepEqual(await js('fixtureMessages.at(-1)'),{action:'focusTv'});
    await emit(state('b2Busy'));
    assert.equal(await js('document.getElementById("toggle").disabled'),true);
    await emit(state('b2Ready'));
    assert.equal(await js('document.getElementById("toggle").disabled'),true,'Ready alone is not enough to watch NHK');
    assert.equal(await js('document.getElementById("yuriLibrary").hidden'),false);
    await js('document.getElementById("yuriSyncChannels").click()');
    assert.deepEqual(await js('fixtureMessages.at(-1)'),{action:'syncYuriChannels'});
    await emit(state('b2Ready',{yuriB2:{libraryStatus:'b2LibrarySyncing'}}));
    assert.equal(await js('document.getElementById("yuriSyncChannels").disabled'),true);
    await emit(state('b2Ready',{yuriB2:{libraryStatus:'b2LibraryRemoteEmpty'}}));
    assert.ok((await js('document.getElementById("yuriLibraryStatus").textContent')).includes('were kept'));
    await js('document.getElementById("yuriAllowNhk").focus()');
    assert.equal(await js('document.activeElement.id'),'yuriAllowNhk');
    await cdp('Input.dispatchKeyEvent',{type:'keyDown',key:' ',code:'Space',windowsVirtualKeyCode:32});
    await cdp('Input.dispatchKeyEvent',{type:'keyUp',key:' ',code:'Space',windowsVirtualKeyCode:32});
    assert.deepEqual(await js('fixtureMessages.at(-1)'),{action:'setB2Nhk',allowNhk:true});
    await emit(state('b2Ready',{yuriB2:{allowNhk:true,canOpenTv:true}}));
    assert.equal(await js('document.getElementById("yuriAllowNhk").checked'),true);
    await js('document.getElementById("toggle").click()');
    assert.deepEqual(await js('fixtureMessages.at(-1)'),{action:'toggle'});
    await emit(state('b2Ready',{serviceActive:true,yuriB2:{status:'b2Ready',operation:'watch'}}));
    assert.equal(await js('document.getElementById("scan").disabled'),true);
    await emit(state('b2Ready'));
    const before=await js('fixtureMessages.length');
    await js('document.getElementById("scan").click()');
    assert.equal(await js('fixtureMessages.length'),before,'Opening scan confirmation does not send an RF request');
    assert.equal(await js('document.getElementById("yuriScanIf").value'),'');
    await js('document.getElementById("yuriScanIf").value="1318.000";document.getElementById("yuriScanConfirm").requestSubmit()');
    assert.deepEqual(await js('fixtureMessages.at(-1)'),{action:'scanChannels',mode:'single',ifMhz:'1318.000',confirmed:true});
    await emit(state('b2Ready',{phase:'scanning',scanRunning:true,scan:{stage:'demod',centerHz:1318000000},yuriB2:{status:'b2Ready',operation:'scan'}}));
    assert.equal(await js('document.getElementById("scanProgress").getAttribute("aria-busy")'),'true');
    await emit(state('b2Ready'));
    const beforePlan=await js('fixtureMessages.length');
    await js('document.getElementById("yuriFullScan").click()');
    assert.equal(await js('fixtureMessages.length'),beforePlan,'Opening the BS plan does not tune');
    assert.equal(await js('document.activeElement.id'),'yuriConfirmPlan');
    assert.equal(await js('document.getElementById("yuriPlanSummary").textContent'),'9 carriers · 1049.480–1471.440 MHz');
    assert.equal(await js('document.getElementById("yuriPlanFrequencies").children.length'),9);
    await cdp('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    await cdp('Input.dispatchKeyEvent',{type:'keyUp',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    assert.equal(await js('document.getElementById("yuriFullConfirm").hidden'),true);
    assert.equal(await js('document.activeElement.id'),'yuriFullScan');
    assert.equal(await js('fixtureMessages.length'),beforePlan,'Escape does not tune');
    await js('document.getElementById("yuriFullScan").click()');
    await screenshot('yuri-b2-band-plan.png');
    await js('document.getElementById("yuriFullConfirm").requestSubmit()');
    assert.deepEqual(await js('fixtureMessages.at(-1)'),{action:'scanChannels',mode:'bs',confirmed:true});
    const result={attempts:bsPlan.map((p,i)=>({if_hz:p.ifHz,actual_if_hz:i===8?null:p.ifHz-2,locked:i===8?null:i===0,
      first_lock_ms:i===0?162:null,rssi_db:i===0?42.25:null,services:i===8?null:i===0?1:0,read_packets:i===0?28544:i===8?null:0,rs_bad:i===8?null:0})),
      channels:[{if_hz:bsPlan[0].ifHz,tsid:16400,sid:151,name:'Offline BS fixture'}],excluded_nhk_services:2,
      performance:{elapsed_ms:16480,completed:8,locked:1,drained:true,monitor_error:null,counters:{cc:1,tei:0,ts_drops:0,fifo_drops:0,ddr_written:28544,ddr_read:28544,adc_losses:0,tmcc_errors:0,rs_bad:0}}};
    const dated=new Date().toISOString(), card={available:true,readerConnected:true,cardPresent:true,updatedAt:dated,code:'bcas_response_invalid'};
    const channels=Array.from({length:41},(_,i)=>({row:{if_hz:bsPlan[i%9].ifHz,tsid:16400+i,sid:151+i,onid:i%2?4:null,
      name:'SID '+(151+i),source:'receipt',received_at:dated},referenceName:i===0?'BS朝日':null,playable:i!==2}));
    const screen=state('b2Ready',{conditionalAccess:card,scan:{stage:'complete',updatedAt:dated},
      yuriB2:{planCount:9,canOpenTv:true,scanReport:result,channels,telemetry:{tsid:16400,sid:151,requested_if_hz:bsPlan[0].ifHz,stream:{payload_bytes_sent:188000}}}});
    await emit(screen);
    assert.equal(await js('document.getElementById("casLabel").textContent'),'CARD INSERTED');
    assert.equal(await js('document.getElementById("casState").dataset.state'),'warning');
    assert.equal(await js('document.querySelector("#yuriServices").rows.length'),41);
    assert.equal(await js('document.querySelector("#yuriServices tr td").textContent'),'BS朝日Reference name');
    assert.equal(await js('document.querySelector("#yuriServices tr td:nth-child(5)").textContent'),'—');
    assert.equal(await js('document.querySelector("#yuriServices tr button").textContent'),'Watch');
    await js('document.querySelector("#yuriServices tr button").click()');
    assert.deepEqual(await js('fixtureMessages.at(-1)'),{action:'yuriPlayChannel',ifHz:1049480000,tsid:16400,sid:151});
    await emit({...screen,yuriB2:{...screen.yuriB2,operation:'watch',watchReady:false}});
    assert.equal(await js('document.querySelector("#yuriServices tr button").disabled'),true);
    await emit({...screen,yuriB2:{...screen.yuriB2,operation:'watch',watchReady:true}});
    assert.equal(await js('document.querySelector("#yuriServices tr button").textContent'),'Switch');
    assert.equal(await js('document.querySelector("#yuriServices tr:nth-child(3) button").disabled'),true);
    await js('document.querySelector("#yuriServices tr:nth-child(2) button").click()');
    assert.deepEqual(await js('fixtureMessages.at(-1)'),{action:'yuriPlayChannel',ifHz:1087840000,tsid:16401,sid:152});
    await emit(screen);
    assert.ok((await js('document.getElementById("yuriLibraryCount").textContent')).startsWith('41 channels'));
    await js('window.originalYuriRow=document.querySelector("#yuriServices tr");window.originalScanRow=document.querySelector("#yuriScanAttempts tr");document.getElementById("yuriChannelScroll").scrollTop=185;document.getElementById("yuriChannelFilter").focus()');
    await emit({...screen,conditionalAccess:{...card,updatedAt:new Date().toISOString(),cardType:'B-CAS',cardInitialized:true,code:'bcas_ready'}});
    assert.equal(await js('document.getElementById("casLabel").textContent'),'CARD OK');
    assert.equal(await js('window.originalYuriRow===document.querySelector("#yuriServices tr")&&window.originalScanRow===document.querySelector("#yuriScanAttempts tr")'),true);
    assert.equal(await js('document.getElementById("yuriChannelScroll").scrollTop'),185);
    assert.equal(await js('document.activeElement.id'),'yuriChannelFilter');
    await js('const f=document.getElementById("yuriChannelFilter");f.value="BS朝日";f.dispatchEvent(new Event("input"))');
    assert.equal(await js('document.querySelector("#yuriServices").rows.length'),1);
    await js('document.getElementById("yuriChannelFilter").value="";document.getElementById("yuriChannelFilter").dispatchEvent(new Event("input"));document.getElementById("yuriChannelScroll").scrollTop=0');
    assert.equal(await js('document.querySelector("#yuriScanAttempts").rows.length'),9);
    assert.equal(await js('document.querySelector("#yuriScanAttempts tr:nth-child(2) td:nth-child(4)").textContent'),'Not locked');
    assert.equal(await js('document.querySelector("#yuriScanAttempts tr:last-child td:nth-child(4)").textContent'),'No carrier readback');
    assert.equal(await js('document.querySelector("#yuriScanAttempts tr:last-child td:nth-child(7)").textContent'),'—');
    assert.equal(await js('document.querySelector("#yuriScanSummary div:first-child dd").textContent'),'8 / 9');
    assert.equal(await js('document.querySelector("#yuriScanSummary div:last-child dd").textContent'),'Drained');
    assert.equal(await js('document.querySelector("#yuriNhkExcluded").textContent'),'2 NHK services excluded');
    await screenshot('yuri-b2-en.png');
    await js('document.getElementById("langZh").click()');
    assert.equal(await js('document.querySelector(".brand > span").textContent'),'ISDB-S FPGA 接收机');
    await js('document.querySelector(".b2-counters").open=true');
    await screenshot('yuri-b2-zh.png');
    await js('document.getElementById("langJa").click()');
    assert.equal(await js('document.querySelector(".brand > span").textContent'),'ISDB-S FPGA 受信機');
    await screenshot('yuri-b2-ja.png');
    await cdp('Emulation.setDeviceMetricsOverride',{width:460,height:820,deviceScaleFactor:1,mobile:false});
    assert.ok(await js('document.querySelector(".b2-table-scroll").scrollWidth>document.querySelector(".b2-table-scroll").clientWidth'),'Narrow table can be scrolled');
    assert.ok(await js('document.documentElement.scrollWidth<=460'),'No whole-page horizontal overflow at 460 px');
    await screenshot('yuri-b2-narrow.png');
    console.log('PASS original shell; NHK keyboard opt-in; watch, single-IF and confirmed full-band routes; cancel/focus, performance, and EN/ZH/JA rendering.');
  } finally {
    socket?.close(); browser.kill();
  }
}
run().catch(error=>{console.error(error);process.exitCode=1;});
