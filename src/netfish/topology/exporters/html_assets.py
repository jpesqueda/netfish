# ruff: noqa: E501  (embedded CSS/JavaScript asset)
"""Static CSS and JavaScript of the offline topology viewer (no CDN, no third party)."""

CSS = r"""
:root{--bg:#ffffff;--fg:#1f2328;--muted:#656d76;--panel:#f6f8fa;--line:#d0d7de;--accent:#0969da;
--hit:#fff8c5;--canvas:#fbfcfd}
body.dark{--bg:#0d1117;--fg:#e6edf3;--muted:#8d96a0;--panel:#161b22;--line:#30363d;--accent:#4493f8;
--hit:#3b2e00;--canvas:#0b0f14}
*{box-sizing:border-box}
body{margin:0;font:13px/1.4 "Segoe UI",Arial,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:10px 16px;border-bottom:1px solid var(--line);display:flex;flex-wrap:wrap;gap:12px;
align-items:center}
header h1{font-size:18px;margin:0 12px 0 0}
.chip{display:inline-block;padding:2px 8px;border-radius:10px;border:1px solid var(--line);
background:var(--panel);margin:0 4px 0 0;font-size:12px}
.st{font-weight:600;padding:1px 6px;border-radius:4px;color:#fff;font-size:11px}
.st-PASS{background:#1a7f37}.st-EXPECTED{background:#0969da}.st-CHANGE{background:#9a6700}
.st-WARNING{background:#bc4c00}.st-FAIL{background:#cf222e}.st-UNVERIFIED,.st-NOT_APPLICABLE,
.st-INFO,.st-NA,.st-UNKNOWN{background:#6e7781}
.st-CONFIRMED{background:#1a7f37}.st-INFERRED{background:#9a6700}.st-CONFLICT{background:#cf222e}
#toolbar{display:flex;flex-wrap:wrap;gap:8px;padding:8px 16px;border-bottom:1px solid var(--line);
background:var(--panel);align-items:center}
#toolbar label{white-space:nowrap}
#toolbar input[type=search]{width:220px}
button,select,input{font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--line);
border-radius:6px;padding:3px 8px}
button{cursor:pointer}button:hover{border-color:var(--accent)}
details.filters{position:relative}
details.filters>div{position:absolute;z-index:5;background:var(--bg);border:1px solid var(--line);
border-radius:6px;padding:8px;min-width:200px;max-height:320px;overflow:auto}
details.filters label{display:block}
#main{display:flex;height:68vh;min-height:420px;border-bottom:1px solid var(--line)}
#canvas{flex:1;background:var(--canvas);cursor:grab;user-select:none}
#canvas.panning{cursor:grabbing}
#side{width:380px;overflow:auto;border-left:1px solid var(--line);padding:10px 12px;background:var(--bg)}
#side h2{font-size:15px;margin:4px 0 8px}
#side table{width:100%}
.node rect,.node ellipse,.node polygon{stroke-width:1.6}
.node text{fill:#1f2328;font-size:11px;pointer-events:none}
.node .h{font-weight:700}
.node{cursor:pointer}
.node.dim,.edge.dim{opacity:.18}
.node.hit rect,.node.hit ellipse,.node.hit polygon{stroke:#bf8700;stroke-width:4}
.node.sel rect,.node.sel ellipse,.node.sel polygon{stroke:var(--accent);stroke-width:4}
.edge{cursor:pointer;fill:none}
.edge.sel{stroke-width:5}
.edge-hit{stroke:transparent;stroke-width:12;fill:none;cursor:pointer}
.elabel{font-size:9px;fill:var(--fg);paint-order:stroke;stroke:var(--canvas);stroke-width:3px}
.gbox{fill:none;stroke:var(--muted);stroke-dasharray:6 4}
.glabel{fill:var(--muted);font-size:12px;font-weight:600;cursor:pointer}
.gnode rect{fill:var(--panel);stroke:var(--muted);stroke-width:2;stroke-dasharray:5 3}
.gnode text{fill:var(--fg)}
section{padding:8px 16px}
section h2{font-size:16px;border-bottom:1px solid var(--line);padding-bottom:4px}
table{border-collapse:collapse;font-size:12px}
th,td{border:1px solid var(--line);padding:3px 6px;text-align:left;vertical-align:top}
th{background:var(--panel);position:sticky;top:0}
.tables table{width:100%}
.tables h2{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.table-export{margin-left:auto;font-weight:600}
#nf-visio{font-weight:600}
#nf-export-status{max-width:340px}
.legend span{margin-right:12px;white-space:nowrap}
.sw{display:inline-block;width:26px;height:0;border-top:3px solid;vertical-align:middle;margin-right:4px}
.sw.d{border-top-style:dashed}
.sw-pass{border-color:#1a7f37}.sw-fail{border-color:#cf222e}.sw-warn{border-color:#d4710b}
.sw-unv{border-color:#8c959f}
.muted{color:var(--muted)}
.hidden{display:none}
.warn{color:#bc4c00}
code{font-size:12px}
"""

JS = r"""
(function(){
'use strict';
var D=JSON.parse(document.getElementById('nf-data').textContent);
var X=JSON.parse(document.getElementById('nf-export').textContent);
var rawNodes=new Map(X.nodes.map(function(n){return [n.id,n];}));
var rawLinks=new Map(X.links.map(function(l){return [l.id,l];}));
var SVGNS='http://www.w3.org/2000/svg';
var W=150,H=62;
var svg=document.getElementById('canvas');
var root=document.createElementNS(SVGNS,'g');svg.appendChild(root);
var nodeById=Object.create(null);D.nodes.forEach(function(n){nodeById[n.id]=n;});
var linkById=Object.create(null);D.links.forEach(function(l){linkById[l.id]=l;});
var st={view:D.view||'physical',layout:D.layout,pos:{},showIf:true,showIp:true,groupBy:'',collapsed:{},
  sel:null,t:{x:40,y:40,k:1},roles:{},categories:Object.create(null),disc:{},val:{},conf:{},redOnly:false,q:''};
function el(tag,attrs,parent,ns){var e=ns===false?document.createElement(tag):document.createElementNS(SVGNS,tag);
  if(attrs){for(var k in attrs){if(attrs[k]!==null&&attrs[k]!==undefined)e.setAttribute(k,String(attrs[k]));}}
  if(parent)parent.appendChild(e);return e;}
function hel(tag,text,parent,cls){var e=document.createElement(tag);if(text!==undefined&&text!==null)e.textContent=String(text);
  if(cls)e.className=cls;if(parent)parent.appendChild(e);return e;}
function setLayout(name){st.layout=name;var src=D.layouts[name]||{};st.pos={};
  D.nodes.forEach(function(n){var p=src[n.id]||{x:0,y:0};st.pos[n.id]={x:p.x,y:p.y};});}
function allOn(map,vals){vals.forEach(function(v){map[v]=true;});}
allOn(st.roles,D.roles);allOn(st.categories,D.categories);allOn(st.disc,['CONFIRMED','INFERRED','UNVERIFIED','CONFLICT']);
allOn(st.val,['PASS','EXPECTED','CHANGE','WARNING','FAIL','UNVERIFIED','NONE']);allOn(st.conf,['HIGH','MEDIUM','LOW']);
setLayout(st.layout);
var vsel=document.getElementById('nf-view');if(vsel)vsel.value=st.view;
function groupOf(n){if(!st.groupBy)return null;var v=n[st.groupBy];return v?String(v):null;}
function categoryVisible(id){var n=nodeById[id];return !n||!!st.categories[n.category];}
function visible(){
  var links=D.links.filter(function(l){
    if(st.view==='physical'&&l.layer!=='physical')return false;
    if(st.view==='logical'&&l.layer!=='logical')return false;
    if(!st.disc[l.status])return false;if(!st.val[l.val||'NONE'])return false;
    if(st.redOnly&&!l.red)return false;return true;});
  var used={};links.forEach(function(l){used[l.a]=1;used[l.b]=1;});
  var nodes=D.nodes.filter(function(n){return (n.inv||used[n.id])&&st.roles[n.role]&&st.conf[n.conf]&&categoryVisible(n.id);});
  var ok={};nodes.forEach(function(n){ok[n.id]=1;});
  links=links.filter(function(l){return ok[l.a]&&ok[l.b];});
  return {nodes:nodes,links:links};}
function shape(g,n,fill,line,dash){var s=n.shape;var a={fill:fill,stroke:line};if(dash)a['stroke-dasharray']='5 3';
  if(s==='ellipse'||s==='cloud'){a.cx=W/2;a.cy=H/2;a.rx=W/2;a.ry=H/2;el('ellipse',a,g);}
  else if(s==='diamond'){a.points=[[W/2,0],[W,H/2],[W/2,H],[0,H/2]].map(function(p){return p.join(',');}).join(' ');el('polygon',a,g);}
  else if(s==='hexagon'){a.points=[[18,0],[W-18,0],[W,H/2],[W-18,H],[18,H],[0,H/2]].map(function(p){return p.join(',');}).join(' ');el('polygon',a,g);}
  else{a.width=W;a.height=H;a.rx=s==='rect'?2:9;el('rect',a,g);}}
function render(){
  while(root.firstChild)root.removeChild(root.firstChild);
  root.setAttribute('transform','translate('+st.t.x+','+st.t.y+') scale('+st.t.k+')');
  var v=visible(),nodes=v.nodes,links=v.links;
  // groups and collapse
  var groups={},alias={},gpos={};
  if(st.groupBy){nodes.forEach(function(n){var g=groupOf(n);if(g){(groups[g]=groups[g]||[]).push(n);}});}
  var shown=[];
  nodes.forEach(function(n){var g=groupOf(n);if(g&&st.collapsed[g]){alias[n.id]='group:'+g;}else{shown.push(n);}});
  Object.keys(groups).forEach(function(g){var m=groups[g],x0=1e9,y0=1e9,x1=-1e9,y1=-1e9;
    m.forEach(function(n){var p=st.pos[n.id];x0=Math.min(x0,p.x);y0=Math.min(y0,p.y);x1=Math.max(x1,p.x+W);y1=Math.max(y1,p.y+H);});
    gpos[g]={x0:x0,y0:y0,x1:x1,y1:y1,cx:(x0+x1)/2-W/2,cy:(y0+y1)/2-H/2,n:m.length};});
  var gl=el('g',null,root);
  Object.keys(groups).sort().forEach(function(g){var b=gpos[g];
    if(!st.collapsed[g]){el('rect',{x:b.x0-14,y:b.y0-30,width:b.x1-b.x0+28,height:b.y1-b.y0+44,rx:10,'class':'gbox'},gl);}
    var t=el('text',{x:b.x0-10,y:b.y0-36+(st.collapsed[g]?0:0),'class':'glabel'},gl);
    t.textContent=(st.collapsed[g]?'[+] ':'[-] ')+st.groupBy+': '+g;
    t.addEventListener('click',function(ev){ev.stopPropagation();st.collapsed[g]=!st.collapsed[g];render();});});
  function P(id){if(alias[id]){var g=alias[id].slice(6);return {x:gpos[g].cx,y:gpos[g].cy};}return st.pos[id];}
  function key(id){return alias[id]||id;}
  // parallel index
  var pair={},drawn=[];
  links.forEach(function(l){var a=key(l.a),b=key(l.b);if(a===b)return;var k=a<b?a+'|'+b:b+'|'+a;(pair[k]=pair[k]||[]).push(l);drawn.push(l);});
  var el2=el('g',null,root);
  var q=st.q.toLowerCase(),hits={};
  if(q){D.nodes.forEach(function(n){if(n.search.indexOf(q)>=0)hits[n.id]=1;});}
  Object.keys(pair).forEach(function(k){var arr=pair[k];arr.forEach(function(l,i){
    var a=P(l.a),b=P(l.b),x1=a.x+W/2,y1=a.y+H/2,x2=b.x+W/2,y2=b.y+H/2;
    var off=(i-(arr.length-1)/2)*36,dx=x2-x1,dy=y2-y1,ln=Math.sqrt(dx*dx+dy*dy)||1;
    if(Math.abs(dy)<1&&Math.abs(dx)>W*1.6)off+=Math.min(140,Math.abs(dx)/4)*(dx>0?-1:1);
    var cx=(x1+x2)/2-dy/ln*off,cy=(y1+y2)/2+dx/ln*off;
    var d='M'+x1+','+y1+' Q'+cx+','+cy+' '+x2+','+y2;
    var path=el('path',{d:d,stroke:l.color,'stroke-width':l.kind==='port-channel'?4:2,'class':'edge'+(st.sel===l.id?' sel':'')},el2);
    if(l.dashed)path.setAttribute('stroke-dasharray',l.layer==='logical'&&l.kind!=='port-channel'?'2 4':'7 5');
    if(q&&!(hits[l.a]||hits[l.b]))path.classList.add('dim');
    var hit=el('path',{d:d,'class':'edge-hit'},el2);var tt=el('title',null,hit);
    tt.textContent=l.id+' ['+l.status+(l.val?', '+l.val:'')+']';
    hit.addEventListener('click',function(ev){ev.stopPropagation();select(l.id);});
    if(st.showIf){[[l.al,0.18],[l.bl,0.82],[l.ml,0.5]].forEach(function(x){if(!x[0])return;var t=x[1];
      var px=(1-t)*(1-t)*x1+2*(1-t)*t*cx+t*t*x2,py=(1-t)*(1-t)*y1+2*(1-t)*t*cy+t*t*y2;
      var te=el('text',{x:px,y:py,'text-anchor':'middle','class':'elabel'},el2);te.textContent=x[0];});}
  });});
  var nl=el('g',null,root);
  shown.forEach(function(n){var p=st.pos[n.id];
    var g=el('g',{transform:'translate('+p.x+','+p.y+')','class':'node'+(st.sel===n.id?' sel':'')+(hits[n.id]?' hit':'')+(q&&!hits[n.id]?' dim':'')},nl);
    shape(g,n,n.fill,n.line,!n.verified);
    var lines=[n.h,n.model];if(st.showIp&&n.ip)lines.push(n.ip);
    lines.forEach(function(s,j){if(!s)return;var t=el('text',{x:W/2,y:18+j*14,'text-anchor':'middle','class':j===0?'h':''},g);t.textContent=String(s).slice(0,28);});
    var tt=el('title',null,g);tt.textContent=n.id+' - '+n.role+' ('+n.reach+')';
    g.addEventListener('mousedown',function(ev){startDrag(ev,n.id);});
    g.addEventListener('click',function(ev){ev.stopPropagation();});});
  Object.keys(groups).forEach(function(g){if(!st.collapsed[g])return;var b=gpos[g];
    var gg=el('g',{transform:'translate('+b.cx+','+b.cy+')','class':'gnode'},nl);
    el('rect',{width:W,height:H,rx:10},gg);var t=el('text',{x:W/2,y:26,'text-anchor':'middle','class':'h'},gg);t.textContent=g;
    var t2=el('text',{x:W/2,y:42,'text-anchor':'middle'},gg);t2.textContent=b.n+' devices (collapsed)';
    gg.addEventListener('click',function(ev){ev.stopPropagation();st.collapsed[g]=false;render();});});
  var ng=Object.keys(groups).filter(function(g){return st.collapsed[g];}).length;
  document.getElementById('nf-count').textContent=shown.length+' devices'+(ng?' + '+ng+' collapsed groups':'')+', '+drawn.length+' links shown';
}
// details panel
function row(tb,k,v){if(v===null||v===undefined||v==='')return;var tr=hel('tr',null,tb);hel('th',k,tr);hel('td',v,tr);}
function select(id){st.sel=id;render();var side=document.getElementById('side');while(side.firstChild)side.removeChild(side.firstChild);
  if(!id){hel('h2','Details',side);hel('p','Click a device or a link.',side,'muted');return;}
  var n=nodeById[id],l=linkById[id];
  if(n){hel('h2',n.h,side);var t=hel('table',null,side);var tb=hel('tbody',null,t);
    n.props.forEach(function(kv){row(tb,kv[0],kv[1]);});
    if(n.evidence.length){hel('h3','Role evidence',side);var ul=hel('ul',null,side);n.evidence.forEach(function(e){hel('li',e,ul);});}
    var ls=D.links.filter(function(x){return (x.a===id||x.b===id)&&categoryVisible(x.a)&&categoryVisible(x.b);});
    hel('h3','Links ('+ls.length+')',side);var ul2=hel('ul',null,side);
    ls.forEach(function(x){var li=hel('li',null,ul2);var a=hel('a',x.id,li);a.href='#';
      a.addEventListener('click',function(ev){ev.preventDefault();select(x.id);});
      hel('span',' '+x.status+(x.val?' / '+x.val:''),li,'muted');});
    if(n.ifs.length){hel('h3','Interfaces ('+n.ifs.length+')',side);var f=hel('input',null,side);f.type='search';f.placeholder='filter interfaces';
      var it=hel('table',null,side);var th=hel('thead',null,it);var hr=hel('tr',null,th);
      ['Interface','Status','Speed','Mode','VLAN','Po','Err','Description'].forEach(function(h){hel('th',h,hr);});
      var ib=hel('tbody',null,it);n.ifs.forEach(function(r){var tr=hel('tr',null,ib);r.forEach(function(c){hel('td',c,tr);});});
      f.addEventListener('input',function(){var q=f.value.toLowerCase();Array.prototype.forEach.call(ib.rows,function(r){r.classList.toggle('hidden',q&&r.textContent.toLowerCase().indexOf(q)<0);});});}
  } else if(l){hel('h2',l.kind+' link',side);hel('p',l.id,side,'muted');
    var t2=hel('table',null,side);var tb2=hel('tbody',null,t2);
    row(tb2,'Discovery',l.status);row(tb2,'Validation',l.val||'-');row(tb2,'Layer',l.layer);row(tb2,'Protocols',l.protocols);
    hel('h3','Ends (side by side)',side);var et=hel('table',null,side);var eh=hel('thead',null,et);var er=hel('tr',null,eh);
    hel('th','',er);hel('th',l.a,er);hel('th',l.b,er);var eb=hel('tbody',null,et);
    l.ends.forEach(function(r){if(!r[1]&&!r[2])return;var tr=hel('tr',null,eb);hel('th',r[0],tr);
      var c1=hel('td',r[1],tr),c2=hel('td',r[2],tr);if(r[1]&&r[2]&&r[1]!==r[2]){c1.className='warn';c2.className='warn';}});
    if(l.findings.length){hel('h3','Findings',side);var ul3=hel('ul',null,side);l.findings.forEach(function(f){var li=hel('li',null,ul3);
      hel('span',f[0],li,'st st-'+f[0]);hel('span',' '+f[1],li);});}
    if(l.notes.length){hel('h3','Notes',side);var ul4=hel('ul',null,side);l.notes.forEach(function(x){hel('li',x,ul4);});}
    if(l.evidence.length){hel('h3','Evidence',side);hel('p',l.evidence.join(', '),side,'muted');}
  }}
// pan, zoom, drag
var drag=null;
function svgPoint(ev){var r=svg.getBoundingClientRect();return {x:(ev.clientX-r.left-st.t.x)/st.t.k,y:(ev.clientY-r.top-st.t.y)/st.t.k};}
function startDrag(ev,id){ev.stopPropagation();var p=svgPoint(ev);drag={id:id,dx:p.x-st.pos[id].x,dy:p.y-st.pos[id].y,moved:false};}
svg.addEventListener('mousedown',function(ev){if(drag)return;drag={pan:true,x:ev.clientX-st.t.x,y:ev.clientY-st.t.y};svg.classList.add('panning');});
var pending=false;function later(){if(!pending){pending=true;requestAnimationFrame(function(){pending=false;render();});}}
window.addEventListener('mousemove',function(ev){if(!drag)return;
  if(drag.pan){st.t.x=ev.clientX-drag.x;st.t.y=ev.clientY-drag.y;root.setAttribute('transform','translate('+st.t.x+','+st.t.y+') scale('+st.t.k+')');return;}
  var p=svgPoint(ev);st.pos[drag.id]={x:Math.round(p.x-drag.dx),y:Math.round(p.y-drag.dy)};drag.moved=true;later();});
window.addEventListener('mouseup',function(){if(drag&&drag.id&&!drag.moved)select(drag.id);drag=null;svg.classList.remove('panning');});
svg.addEventListener('wheel',function(ev){ev.preventDefault();var r=svg.getBoundingClientRect();var mx=ev.clientX-r.left,my=ev.clientY-r.top;
  var k=Math.max(0.05,Math.min(4,st.t.k*(ev.deltaY<0?1.15:1/1.15)));st.t.x=mx-(mx-st.t.x)*k/st.t.k;st.t.y=my-(my-st.t.y)*k/st.t.k;st.t.k=k;render();},{passive:false});
function zoom(f){var r=svg.getBoundingClientRect();var mx=r.width/2,my=r.height/2;var k=Math.max(0.05,Math.min(4,st.t.k*f));
  st.t.x=mx-(mx-st.t.x)*k/st.t.k;st.t.y=my-(my-st.t.y)*k/st.t.k;st.t.k=k;render();}
function fit(){var v=visible().nodes;if(!v.length)return;var x0=1e9,y0=1e9,x1=-1e9,y1=-1e9;
  v.forEach(function(n){var p=st.pos[n.id];x0=Math.min(x0,p.x);y0=Math.min(y0,p.y);x1=Math.max(x1,p.x+W);y1=Math.max(y1,p.y+H);});
  var r=svg.getBoundingClientRect();var k=Math.min(2,Math.min((r.width-60)/(x1-x0||1),(r.height-80)/(y1-y0+40||1)));
  st.t.k=k;st.t.x=(r.width-(x1-x0)*k)/2-x0*k;st.t.y=(r.height-(y1-y0)*k)/2-y0*k+10;render();}
// toolbar
function on(id,evn,fn){var e=document.getElementById(id);if(e)e.addEventListener(evn,fn);return e;}
on('nf-search','input',function(e){st.q=e.target.value.trim();render();filterTables(st.q);});
on('nf-search','keydown',function(e){if(e.key!=='Enter')return;var q=st.q.toLowerCase();
  var n=visible().nodes.find(function(x){return x.search.indexOf(q)>=0;});if(!n)return;var r=svg.getBoundingClientRect();var p=st.pos[n.id];
  st.t.x=r.width/2-(p.x+W/2)*st.t.k;st.t.y=r.height/2-(p.y+H/2)*st.t.k;select(n.id);});
on('nf-view','change',function(e){st.view=e.target.value;render();});
on('nf-layout','change',function(e){setLayout(e.target.value);fit();});
on('nf-group','change',function(e){st.groupBy=e.target.value;st.collapsed={};render();});
on('nf-ifs','change',function(e){st.showIf=e.target.checked;render();});
on('nf-ip','change',function(e){st.showIp=e.target.checked;render();});
on('nf-red','change',function(e){st.redOnly=e.target.checked;render();});
on('nf-fit','click',fit);on('nf-zin','click',function(){zoom(1.25);});on('nf-zout','click',function(){zoom(0.8);});
on('nf-expand','click',function(){st.collapsed={};render();});
on('nf-collapse','click',function(){D.nodes.forEach(function(n){var g=groupOf(n);if(g)st.collapsed[g]=true;});render();});
on('nf-theme','click',function(){document.body.classList.toggle('dark');});
on('nf-reset','click',function(){setLayout(st.layout);fit();});
on('nf-save','click',function(){var out={};Object.keys(st.pos).sort().forEach(function(k){out[k]=st.pos[k];});
  var b=new Blob([JSON.stringify(out,null,2)],{type:'application/json'});var a=document.createElement('a');
  a.href=URL.createObjectURL(b);a.download='positions.json';document.body.appendChild(a);a.click();a.remove();});
function updateCategoryFilters(){
  var count=D.categories.filter(function(c){return st.categories[c];}).length;
  document.getElementById('nf-category-count').textContent='('+count+'/'+D.categories.length+')';
  if(st.sel){
    var l=linkById[st.sel];
    if(!categoryVisible(st.sel)||(l&&(!categoryVisible(l.a)||!categoryVisible(l.b))))select(null);
  }
  filterTables(st.q);render();
}
Array.prototype.forEach.call(document.querySelectorAll('input[data-f]'),function(c){c.addEventListener('change',function(){
  var f=c.getAttribute('data-f');st[f][c.value]=c.checked;
  if(f==='categories')updateCategoryFilters();else render();});});
function setCategories(value){
  document.querySelectorAll('input[data-f="categories"]').forEach(function(c){
    c.checked=value;st.categories[c.value]=value;});
  updateCategoryFilters();
}
on('nf-category-all','click',function(){setCategories(true);});
on('nf-category-none','click',function(){setCategories(false);});
function filterTables(q){q=(q||'').toLowerCase();
  document.querySelectorAll('.tables').forEach(function(section){
    var count=0;
    section.querySelectorAll('tbody tr:not([data-empty])').forEach(function(r){
      var ids=r.dataset.devices?JSON.parse(r.dataset.devices):[];
      var hide=ids.some(function(id){return !categoryVisible(id);})||
        (!!q&&r.textContent.toLowerCase().indexOf(q)<0);
      r.classList.toggle('hidden',hide);if(!hide)count++;
    });
    var label=section.querySelector('[data-table-count]');
    if(label)label.textContent='('+count+')';
  });
}
function exportStatus(message){document.getElementById('nf-export-status').textContent=message;}
function download(name,data,type){
  var url=URL.createObjectURL(new Blob([data],{type:type})),a=document.createElement('a');
  a.href=url;a.download=name;document.body.appendChild(a);a.click();a.remove();
  setTimeout(function(){URL.revokeObjectURL(url);},10000);
}
on('nf-visio','click',function(){
  try{
    var v=visible(),nodes=new Map(v.nodes.map(function(n){
      var raw=rawNodes.get(n.id);
      return [n.id,Object.assign({},raw,{position:st.pos[n.id],
        group:groupOf(n),management_ip:st.showIp?raw.management_ip:null})];}));
    if(!nodes.size){exportStatus('No visible devices to export.');return;}
    var links=v.links.map(function(l){return rawLinks.get(l.id);});
    download('Network_Topology.vsdx',NFExport.vsdx({nodes:nodes,links:links},X.meta,D.title),
      'application/vnd.ms-visio.drawing');
    exportStatus('Visio exported: '+nodes.size+' devices, '+links.length+' links.');
  }catch(e){exportStatus('Visio export failed: '+e.message);}
});
var sheets={devices:'Device Inventory',physical:'Physical Links',logical:'Logical Links'};
document.querySelectorAll('[data-excel]').forEach(function(button){
  button.addEventListener('click',function(){
    try{
      var key=button.dataset.excel,section=document.getElementById(key);
      var headers=Array.from(section.querySelectorAll('thead th'),function(c){return c.textContent.trim();});
      var rows=Array.from(section.querySelectorAll('tbody tr:not(.hidden):not([data-empty])'),
        function(r){return Array.from(r.cells,function(c){return c.textContent.trim();});});
      if(!rows.length){exportStatus('No visible rows in '+sheets[key]+'.');return;}
      download(sheets[key].replace(/ /g,'_')+'.xlsx',NFExport.tableWorkbook(sheets[key],headers,rows),
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
      exportStatus(sheets[key]+' exported: '+rows.length+' rows.');
    }catch(e){exportStatus('Excel export failed: '+e.message);}
  });
});
updateCategoryFilters();
svg.addEventListener('click',function(){});
window.addEventListener('resize',function(){render();});
fit();
})();
"""
