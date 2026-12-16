"use strict";
const $ = id => document.getElementById(id);
let ja = location.hash !== "#en", mode = "t", zoom = 1, dx = 0, dy = 0, drag, cells;
const tr = (jp, en) => ja ? jp : en;
const canvas = $("chip"), ctx = canvas.getContext("2d");
const fmt = n => n.toLocaleString("en-US");
function init(reset) {
  const board = chips[mode], stats = route[mode], last = reset ? -1 : +$("filter").value;
  document.documentElement.lang = ja ? "ja" : "en";
  $("lang").textContent = tr("English", "日本語");
  $("heading").textContent = tr("復調器を切り替えると、何が変わる？", "What moves when the receiver changes?");
  $("lead").textContent = tr("青い領域が共通の再構成区画です。モジュールを選択し、ホイールで拡大、ドラッグで移動できます。", "Blue marks the shared reconfigurable partition. Pick a group, scroll to zoom, then drag to pan.");
  $("which").textContent = tr("配置グループ", "Placement group");
  $("use").textContent = tr("デバイス全体の使用量", "Whole-device utilization");
  $("timing").textContent = tr("配線後の最小スラック", "Post-route worst slack");
  $("note").textContent = tr("各タイルで最も多いグループを表示。選択時はそのグループを含む全タイルを表示します。左上の PS 領域は空き PL ではありません。配置図は配線密度や動作中の状態を示しません。", "Each tile shows its largest group. Filtering reveals all tiles containing the selected group. The PS region at upper left is not spare PL. This is a placement map, not routing density or live telemetry.");
  $("home").textContent = tr("全体", "Fit");
  for (const k of ["s", "t"]) $(k).setAttribute("aria-pressed", String(k === mode));
  $("filter").replaceChildren(new Option(tr("すべて", "All groups"), "-1"));
  cells = Array.from({length:board.w * board.h}, () => []);
  board.groups.forEach(({label, tiles}, i) => {
    $("filter").add(new Option(label, i));
    for (const [tile, n] of tiles) cells[tile].push({i, n});
  });
  for (const entries of cells) entries.sort((a,b) => b.n-a.n);
  $("filter").value = last;
  $("metrics").innerHTML = [["LUT",stats.lut,53200],["FF",stats.ff,106400],["BRAM36",stats.bram36,140],["DSP",stats.dsp,220],["Slice",stats.slices,13300]].map(([name,n,max]) =>
    '<div class="line"><span>'+name+'</span><span>'+fmt(n)+' / '+fmt(max)+'</span></div><div class="bar"><i style="width:'+n/max*100+'%"></i></div>').join("");
  $("slack").innerHTML = [["80 MHz",stats.rx_wns_ns],["WNS",stats.wns_ns],["WHS",stats.whs_ns]].map(([name,v]) =>
    '<div class="line"><span>'+name+'</span><b>+'+Math.round(v*1000)+' ps</b></div>').join("") +
    "<p>"+tr("全体の最小 WNS は固定部の 250 MHz 経路です。外部 I/O 遅延は一部未指定です。", "The limiting path is in the static 250 MHz domain. Some external I/O delays are unspecified.")+"</p>";
  $("probe").textContent = tr("タイルに触れると内訳を表示します。", "Point to a tile for a breakdown.");
  if(reset) fit(); else draw();
}
function draw() {
  const {w,h,groups,part,colors} = chips[mode], chosen = +$("filter").value;
  const g = groups[chosen];
  $("count").textContent = fmt(g ? g.count : route[mode].instances) + " instances";
  $("count").style.color = g ? colors[chosen] : "#fff";
  dx = Math.max(w*(1-zoom),Math.min(dx,0));
  dy = Math.max(h*(1-zoom),Math.min(dy,0));
  ctx.setTransform(8*zoom,0,0,8*zoom,8*dx,8*dy);
  ctx.fillStyle = "#0e1e31"; ctx.fillRect(0,0,w,h);
  const tile = i => ctx.fillRect(i%w, Math.floor(i/w), .9,.9);
  ctx.fillStyle = "#1c3851"; part.forEach(tile);
  cells.forEach((entries,i) => {
    if (!entries.length) return;
    ctx.fillStyle = !g ? colors[entries[0].i] : entries.some(e=>e.i===chosen) ? colors[chosen] : "#2a4056";
    tile(i);
  });
}
function fit(){ zoom=1; dx=dy=0; draw(); }
function scale(factor,x=93.5,y=78.5){
  const next = Math.max(1, Math.min(16, zoom*factor));
  dx = x-(x-dx)*next/zoom; dy = y-(y-dy)*next/zoom; zoom=next; draw();
}
function coords(e) {
  const r=canvas.getBoundingClientRect();
  return [(e.clientX-r.left)*187/r.width,(e.clientY-r.top)*157/r.height];
}
function probe(e) {
  const [x,y] = coords(e);
  if(drag) { dx+=x-drag[0]; dy+=y-drag[1]; drag=[x,y]; draw(); }
  const col=Math.floor((x-dx)/zoom), row=Math.floor((y-dy)/zoom);
  if(col<0 || row<0 || col>=187 || row>=157) return;
  $("probe").textContent="["+col+", "+row+"]  "+(cells[row*187+col].map(({i,n})=>chips[mode].groups[i].label+" × "+n).join("  /  ") || "—");
}
canvas.onpointerdown = e => {canvas.setPointerCapture(e.pointerId); drag=coords(e); probe(e);};
canvas.onpointermove = probe;
canvas.onlostpointercapture = () => {drag=null;};
canvas.onwheel = e => {e.preventDefault(); scale(e.deltaY>0 ? .8 : 1.25,...coords(e));};
$("home").onclick=fit;
$("plus").onclick=()=>scale(1.6);
$("minus").onclick=()=>scale(.625);
$("filter").onchange=draw;
for(const k of ["s","t"]) $(k).onclick=()=>{mode=k;init(true);};
$("lang").onclick=()=>{ja=!ja; init(false);};
init(true);
document.body.dataset.ready="yes";
