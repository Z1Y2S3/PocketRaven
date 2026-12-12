"use strict";

const el = selector => document.querySelector(selector);
const svg = d3.select("svg"), world = d3.select("#world");
const zoom = d3.zoom().scaleExtent([.12,8]).on("zoom", event => world.attr("transform", event.transform));
svg.call(zoom).on("dblclick.zoom",null);
const duration = matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 340;
let records = [], titles = new Map(), current = [], page = 0, requestId = 0;
let demo = false, lazy = false, explicitOnly = false;
let simulation, nodes = [], links = [], dots, wires, summary = "";

function send(message) {
  parent.postMessage(message,location.origin === "null" ? "*" : location.origin);
}

function focus(node) {
  const panel = el("aside");
  panel.hidden = !node;
  panel.scrollTop = 0;
  el("aside div").replaceChildren();
  el("aside p").textContent = "";
  el("#open-source").onclick = null;
  dots.attr("opacity",n => !node || n === node || node.neighbors.has(n) ? 1 : .15);
  wires.style("stroke",l => node && (l.source === node || l.target === node) ? "#2465f3" : null)
    .style("opacity",l => !node || l.source === node || l.target === node ? 1 : .1);
  if (!node) return;
  const names = {turn:"对话",note:"资料",topic:"关键词共现"};
  el("#context").textContent = node.scene + " · " + names[node.type];
  el("h3").textContent = node.title;
  el("aside p").textContent = node.body + (node.clipped ? "…" : "");
  el("#open-source").hidden = demo || node.type === "topic";
  el("#open-source").onclick = () => send({openSource:node.id});
  for (const [other,reason] of node.neighbors) {
    const button = document.createElement("button");
    button.textContent = reason+" · "+other.title.slice(0,40);
    button.onclick = () => locate(other);
    el("aside div").append(button);
  }
}

function locate(node) {
  focus(node);
  const origin = d3.zoomIdentity.translate(innerWidth*(innerWidth>800 ? .36 : .5),innerHeight*.38);
  svg.transition().duration(duration).call(zoom.transform,origin.scale(1.25).translate(-node.x,-node.y));
}

function fit() {
  if (!nodes.length || !innerWidth) return;
  const [left,right] = d3.extent(nodes,n => n.x), [top,bottom] = d3.extent(nodes,n => n.y);
  const k = Math.min(1.4,innerWidth/(right-left+180),(innerHeight-185)/(bottom-top+95));
  const origin = d3.zoomIdentity.translate(innerWidth/2,innerHeight/2);
  svg.transition().duration(duration).call(zoom.transform,origin.scale(Math.max(.12,k)).translate(-(left+right)/2,-(top+bottom)/2));
}

function render() {
  simulation?.stop();
  svg.interrupt();
  el("#explicit").disabled = false;
  world.selectAll("*").remove();
  ({nodes,links} = buildGraph(current,titles,el("#source").value,explicitOnly));
  summary = nodes.length ? nodes.length+" 个节点 · "+links.length+" 条关联" : "此范围内暂无记录";
  if (demo) summary = "示例 · " + summary;
  if (current.some(n => n.clipped)) summary += " · 长文取前 4096 字";
  el("footer").textContent = summary;
  wires = world.append("g").selectAll("line").data(links).join("line")
    .attr("stroke-dasharray",l => l.reason === "双链" ? null : "4 3");
  dots = world.selectAll(".node").data(nodes).join("g").attr("class","node").attr("tabindex",0)
    .attr("role","button").attr("aria-label",n => n.title).on("click",(e,n) => focus(n))
    .on("keydown",(e,n) => {if (e.key === "Enter") locate(n);});
  dots.append("circle").attr("r",n => n.r).attr("fill",n => ({note:"var(--blue)",turn:"var(--turn)",topic:"var(--muted)"})[n.type]);
  dots.append("text").attr("text-anchor","middle").attr("y",n => n.r+16)
    .text(n => n.title.length>13 ? n.title.slice(0,12)+"…" : n.title);
  function tick() {
    dots.attr("transform",n => "translate("+n.x+","+n.y+")");
    wires.attr("x1",l => l.source.x).attr("y1",l => l.source.y).attr("x2",l => l.target.x).attr("y2",l => l.target.y);
  }
  const groups = new Map();
  for (const node of nodes) {
    if (!groups.has(node.scene)) groups.set(node.scene,groups.size);
  }
  const columns = Math.ceil(Math.sqrt(groups.size));
  simulation = d3.forceSimulation(nodes).force("link",d3.forceLink(links).distance(100))
    .force("charge",d3.forceManyBody().strength(-410))
    .force("x",d3.forceX(n => groups.get(n.scene)%columns*360).strength(.075))
    .force("y",d3.forceY(n => Math.floor(groups.get(n.scene)/columns)*300).strength(.075))
    .force("collision",d3.forceCollide(47)).on("tick",tick);
  simulation.tick(duration ? 35 : 120);
  if (!duration) simulation.stop();
  tick();
  fit();
  focus(null);
  dots.call(d3.drag().clickDistance(3).on("start",(e,n) => {
    simulation.alphaTarget(.25).restart();
    n.fx=n.x;
    n.fy=n.y;
  }).on("drag",(e,n) => {
    n.fx=e.x;
    n.fy=e.y;
  }).on("end",e => {if (!e.active) simulation.alphaTarget(0);}));
  search();
}

function scoped() {
  const scene = el("#scene").value, type = el("#kind").value;
  return records.filter(r => (!scene || sceneOf(r) === scene) && (!type || (r.type || "note") === type));
}

function loadPage() {
  const matches = scoped();
  const source = el("#source");
  const selected = matches.find(r => r.id === source.value);
  // Keep the selected item pinned while moving through pages of possible neighbors.
  const pool = selected ? matches.filter(r => r !== selected) : matches;
  const limit = selected ? graphPageSize-1 : graphPageSize;
  const total = Math.max(1,Math.ceil(pool.length/limit));
  page = Math.min(page,total-1);
  const batch = pool.slice(page*limit,(page+1)*limit);
  if (selected) batch.unshift(selected);
  el("#pages").hidden = total === 1;
  el("#pages span").textContent = (page+1)+" / "+total;
  el("#prev").disabled = page === 0;
  el("#next").disabled = page === total-1;
  source.replaceChildren(new Option("全部条目",""));
  for (const r of batch) source.add(new Option(recordTitle(r).slice(0,64),r.id));
  if (selected) source.value = selected.id;
  requestId++;
  if (lazy && batch.length) {
    simulation?.stop();
    svg.interrupt();
    current = [];
    dots = null;
    nodes = [];
    el("#explicit").disabled = true;
    world.selectAll("*").remove();
    el("aside").hidden = true;
    el("footer").textContent = "载入中…";
    send({graphRequest:batch.map(r => r.id),requestId});
  } else {
    current = batch;
    render();
  }
}

function search() {
  const q = el("input").value.trim().toLowerCase();
  el("footer").textContent = summary;
  if (!q) return;
  const match = nodes.find(n => n.title.toLowerCase().includes(q)) || nodes.find(n => n.body.toLowerCase().includes(q));
  if (match) locate(match);
  else {
    focus(null);
    dots.attr("opacity",.15);
    el("footer").textContent = "当前视图未找到匹配节点";
  }
}

el("#reset").onclick = () => {
  el("input").value = "";
  el("footer").textContent = summary;
  nodes.forEach(n => {n.fx=n.fy=null;});
  simulation?.alpha(.4).restart();
  if (dots) focus(null);
  fit();
};
el("#plus").onclick = () => svg.transition().duration(duration).call(zoom.scaleBy,1.35);
el("#minus").onclick = () => svg.transition().duration(duration).call(zoom.scaleBy,1/1.35);
el("#close").onclick = () => focus(null);
svg.on("click",e => {if (dots && e.target === svg.node()) focus(null);});
for (const selector of ["#scene","#kind","#source"]) {
  el(selector).onchange = () => {
    if (selector !== "#source") el("#source").value = "";
    page = 0;
    el("input").value = "";
    loadPage();
  };
}
el("#prev").onclick = () => {page--;loadPage();};
el("#next").onclick = () => {page++;loadPage();};
el("#explicit").onclick = () => {
  explicitOnly = !explicitOnly;
  el("#explicit").setAttribute("aria-pressed",String(explicitOnly));
  render();
};
el("input").oninput = () => {
  if (!dots) return;
  focus(null);
  if (!el("input").value.trim()) fit();
  search();
};
el("#import").onclick = () => send({importFiles:true,scene:el("#scene").value});
window.onresize = fit;
window.onmessage = e => {
  if (e.source !== parent || e.origin !== location.origin) return;
  if (e.data?.theme) { displayTheme(e.data.theme); return; }
  if (Array.isArray(e.data?.graphPage)) {
    if (!lazy || e.data.requestId !== requestId) return;
    current = e.data.graphPage;
    render();
    return;
  }
  if (!Array.isArray(e.data?.records)) return;
  demo = !e.data.records.length;
  lazy = !!e.data.lazy && !demo;
  records = demo ? (e.data.demo || []).map((r,i) => ({...r,id:"demo-"+i})) : e.data.records;
  records.sort((a,b) => (b.time || 0)-(a.time || 0));
  titles = graphTitles(records);
  const scenes = new Set(records.map(sceneOf));
  const scene = el("#scene"), previous = scene.value;
  scene.replaceChildren(new Option("全部场景",""));
  for (const name of scenes) scene.add(new Option(name,name));
  if (scenes.has(previous)) scene.value = previous;
  loadPage();
};
