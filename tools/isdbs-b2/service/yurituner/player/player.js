"use strict";
const $ = id => document.getElementById(id);
const video = document.querySelector("video");
const put = (id, value) => $(id).textContent = value;
const number = x => x == null ? "—" : x.toLocaleString("en-US");
const fixed = (x,n=2) => x == null ? "—" : x.toFixed(n);
const pair = (a,b) => number(a)+" / "+number(b);
let zh = false, tab = "stream", data, hls, fatal, started = false;
const t = (en,cn) => zh ? cn : en;
let prev, at, historyRates = [];
function rate(bytes) {
  const now = performance.now();
  if(prev !== undefined && now > at) {
    historyRates.push((bytes-prev)*.008/(now-at));
    if (historyRates.length>60) historyRates.shift();
    const scale = 40/Math.max(1,...historyRates);
    const line = historyRates.map((x,i)=>(i?"L":"M")+(240-(historyRates.length-i-1)*4)+" "+(44-scale*x)).join(" ");
    $("line").setAttribute("d",line);
    $("area").setAttribute("d",line+" L240 45 L"+(240-(historyRates.length-1)*4)+" 45Z");
  }
  prev = bytes;
  at = now;
}
function rows(id, entries) {
  const el = $(id);
  const tag = id==="summary"?"row":"cell";
  if(el.children.length!==entries.length) {
    el.replaceChildren(...entries.map(()=> {
      const d = document.createElement("div");
      d.className=tag;
      d.append(document.createElement("span"),document.createElement("b"));
      return d;
    }));
  }
  entries.forEach(([key,val,warn],i)=>{
    const [a,b] = el.children[i].children;
    a.textContent=key;
    b.textContent=val;
    b.className=warn?"bad":"";
  });
}
function attach() {
  started = true;
  if(window.Hls && Hls.isSupported()) {
    hls=new Hls({enableWorker:false,liveSyncDurationCount:3,backBufferLength:10});
    hls.on(Hls.Events.ERROR,(_,e)=>{if(e.fatal) fatal="HLS · "+e.details;});
    hls.on(Hls.Events.MANIFEST_PARSED,()=>video.play().catch(()=>{}));
    hls.loadSource("live.m3u8");
    hls.attachMedia(video);
  } else if(video.canPlayType("application/vnd.apple.mpegurl")) {
    video.src="live.m3u8";
  } else fatal=t("Use Edge or Chrome with H.264 / AAC.","请使用支持 H.264 / AAC 的 Edge 或 Chrome。");
}
for(const event of ["playing","pause","ended","waiting"]) video.addEventListener(event,()=>{
  if(data) paint(data);
});
function paint(s) {
  zh = s.lang==="zh";
  document.documentElement.lang=zh?"zh-CN":"en";
  const raw=s.before||{}, out=s.after||{}, tv=s.receiver||{}, fpga=tv.fpga||{};
  const fresh=fpga.valid && fpga.age_ms!=null && fpga.age_ms>=0 && fpga.age_ms<=1000;
  const run=fresh ? fpga.run||{} : {};
  const replay=s.source==="replay", q=video.getVideoPlaybackQuality?.();
  const failed=s.error||s.hls_error||fatal||(video.error&&video.error.message);
  let state=video.ended?t("Finished","播放结束"):!s.ready?t("Preparing","准备中"):
    video.paused?t("Paused","已暂停"):video.readyState<3?t("Buffering","缓冲中"):t("Playing","播放中");
  put("state",failed?t("Check input","请检查输入"):state);
  put("source",replay?t("File replay","文件回放"):s.source==="mock"?t("Service replay","服务回放"):"ISDB-S · B2");
  put("channel","SID "+s.sid+"   /   TS "+(raw.tsid==null?"—":"0x"+raw.tsid.toString(16).toUpperCase()));
  put("rate",fixed(raw.bitrate_mbps));
  put("meter",t("PCR bitrate · flow below","PCR 码率 · 下图为入流速率"));
  rows("summary",[
    [t("Input packets","输入包"),number(raw.packets)],
    ["CC / TEI",pair(raw.cc,raw.tei)],
    [t("A/V scrambled","音视频加扰包"),number(raw.av_encrypted)+" → "+number(out.av_encrypted)]
  ]);
  put("stream",t("Transport","传输流"));
  put("hardware",t("Demodulator","解调与 DDR"));
  put("playback",t("Player","播放诊断"));
  const pid = role => (raw.pids||[]).filter(r=>r.role===role).map(r=>"0x"+r.pid.toString(16)).join(" ") || "—";
  let fields, hint;
  if(tab==="stream") {
    fields=[
      [t("Video PID","视频 PID"),pid("video")],[t("Audio PID","音频 PID"),pid("audio")],
      [t("PCR time · s","PCR 时长 · 秒"),fixed(raw.pcr_duration_s)],
      [t("Max PCR gap · ms","PCR 最大间隔 · ms"),fixed(raw.pcr_max_gap_s==null?null:raw.pcr_max_gap_s*1000,1)],
      [t("Continuity errors","CC 异常"),number(raw.cc),raw.cc],
      [t("Transport errors","TEI 错误"),number(raw.tei),raw.tei],
      [t("Duplicate packets","重复包"),number(raw.duplicates),raw.duplicates],
      [t("A/V after CA","解扰后剩余加扰"),s.card?number(out.av_encrypted):t("Bypass","直通"),out.av_encrypted]
    ];
    hint=s.card?t("Local card · compare scrambled A/V counts before and after the reader.","本地实体卡 · 箭头左右是送卡前和解扰后的累计音视频加扰包。"):
      t("Clear input · no card opened. The counters follow input, ahead of the buffered picture.","明流直通 · 未启用读卡器。计数来自输入端，比缓冲后的画面更早。");
  } else if(tab==="hardware") {
    fields=[
      [t("Lock","锁定"),tv.locked==null?"—":!fresh?"STALE":tv.locked?"LOCK":"LOSS",tv.locked===false],
      ["RSSI · dB",fixed(tv.signal_db,1)],["TMCC / RS bad",pair(run.tmcc_errors,run.rs_bad),run.tmcc_errors||run.rs_bad],
      ["FPGA D / E",pair(run.d,run.e),run.d||run.e],
      ["FIFO drop",number(run.fifo_drops),run.fifo_drops],
      [t("DDR written / read","DDR 写 / 读"),pair(run.head,run.tail)],
      [t("DDR pending","DDR 待取"),number(fresh?fpga.ddr_occupancy:null)],
      ["TCP · MiB",fixed(tv.stream?.payload_bytes_sent==null?null:tv.stream.payload_bytes_sent/1048576)]
    ];
    hint=replay?t("Files have no FPGA telemetry. Use the service input for lock, FIFO and DDR.","文件回放没有实板遥测。接入接收服务后才显示锁定、FIFO 和 DDR。"):
      t("Service snapshot · RSSI is not C/N. FPGA D/E and player losses are independent.","服务快照 · RSSI 不是载噪比。FPGA D/E 和播放器丢帧分开统计。");
  } else {
    const buf=video.buffered, left=buf.length?Math.max(0,buf.end(buf.length-1)-video.currentTime):null;
    fields=[
      [t("HLS segments","累计 HLS 分片"),number(s.segments)],
      [t("Playhead · s","播放位置 · 秒"),fixed(video.currentTime,1)],
      [t("Buffered · s","已缓冲 · 秒"),fixed(left,1)],
      [t("Preview","预览分辨率"),video.videoWidth?video.videoWidth+"×"+video.videoHeight:"—"],
      [t("Frames / dropped","总帧 / 丢帧"),pair(q?.totalVideoFrames,q?.droppedVideoFrames),q?.droppedVideoFrames],
      [t("Decode errors / corrupt","解码报错 / 损坏帧"),pair(s.decode_errors,s.corrupt_frames),s.decode_errors||s.corrupt_frames],
      ["TVTest · UDP",number(s.tvtest?.sent_packets)],
      [t("UDP dropped","UDP 未发出"),number(s.tvtest?.dropped_packets),s.tvtest?.dropped_packets]
    ];
    hint=t("Unmute in the video controls. UDP counts are local sends, not a receipt from TVTest.","点击视频喇叭打开声音。UDP 统计是本机发送计数，不代表 TVTest 已收到。");
  }
  rows("metrics",fields);
  $("wait").hidden=!!(s.ready&&!failed);
  put("wait",failed||t("Preparing the first HLS segment…","正在生成首个 HLS 分片…"));
  $("hint").className=failed?"bad":"";
  put("hint",failed||hint);
}
for(const el of document.querySelectorAll("button")) el.onclick=()=>{
  tab=el.id;
  document.querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed",String(b===el)));
  if(data) paint(data);
};
async function refresh() {
  try {
    const response = await fetch("status.json",{cache:"no-store"});
    if(!response.ok) throw Error(response.status);
    data=await response.json();
    if(data.before && data.state==="receiving") rate(data.before.packets*188);
    if(data.ready&&!started) attach();
    paint(data);
  } catch (e) {
    put("state",t("Disconnected","连接中断"));
    put("hint",t("Session closed or unavailable. Run the start cell again.","会话已关闭或不可用，请重新运行启动格。"));
    return;
  }
  setTimeout(refresh,500);
}
window.addEventListener("pagehide",()=>hls?.destroy());
refresh();
