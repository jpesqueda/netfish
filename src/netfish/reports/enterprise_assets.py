# ruff: noqa: E501
"""Embedded assets for the report, including Netfish's native XLSX writer."""

XLSX_JS = r'''
const empty = v => v === null || v === undefined || v === '';
const clean = (v,n) => String(v ?? '').replace(/[\u0000-\u0008\u000b\u000c\u000d-\u001f\u007f\ufffe\uffff]/g,'').slice(0,n||32000).replace(/[\ud800-\udbff]$/,'');
const esc = v => clean(v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  const CRC = new Uint32Array(256).map((_, n) => {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    return c >>> 0;
  });
  function zip(files) { // [[name, text]] -> Uint8Array
    const te = new TextEncoder(), parts = [], dir = [];
    let offset = 0;
    for (const [name, text] of files) {
      const nm = te.encode(name), body = te.encode(text);
      let crc = 0xffffffff;
      for (let i = 0; i < body.length; i++) crc = CRC[(crc ^ body[i]) & 255] ^ (crc >>> 8);
      crc = (crc ^ 0xffffffff) >>> 0;
      const head = (sig, extra) => {
        const v = new DataView(new ArrayBuffer(extra ? 46 : 30));
        let p = 0;
        const u16 = x => { v.setUint16(p, x, true); p += 2; };
        const u32 = x => { v.setUint32(p, x, true); p += 4; };
        u32(sig);
        if (extra) u16(20);
        [20, 0x0800, 0, 0, 0x5a21].forEach(u16); // UTF-8 names, stored, 2025-01-01
        [crc, body.length, body.length].forEach(u32);
        [nm.length, 0].forEach(u16);
        if (extra) { [0, 0, 0].forEach(u16); u32(0); u32(offset); }
        return new Uint8Array(v.buffer);
      };
      const local = head(0x04034b50, false);
      dir.push(head(0x02014b50, true), nm);
      parts.push(local, nm, body);
      offset += local.length + nm.length + body.length;
    }
    const size = dir.reduce((a, x) => a + x.length, 0);
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true);
    end.setUint16(8, files.length, true);
    end.setUint16(10, files.length, true);
    end.setUint32(12, size, true);
    end.setUint32(16, offset, true);
    const all = [...parts, ...dir, new Uint8Array(end.buffer)];
    const out = new Uint8Array(offset + size + 22);
    let p = 0;
    for (const a of all) { out.set(a, p); p += a.length; }
    return out;
  }

  // ------------------------------------------------------------------ Excel
  const colName = i => (i >= 26 ? colName(Math.floor(i / 26) - 1) : '')
    + String.fromCharCode(65 + i % 26);
  function sheetXml(headers, rows) {
    const cell = (v, r, c, style) => {
      const ref = colName(c) + r, s = style ? ` s="${style}"` : '';
      if (empty(v)) return '';
      if (typeof v === 'number' && Number.isFinite(v)) return `<c r="${ref}"${s}><v>${v}</v></c>`;
      let t = clean(v, 32000);
      if (/^[=+\-@\t]/.test(t)) t = "'" + t; // never a formula
      return `<c r="${ref}"${s} t="inlineStr"><is><t xml:space="preserve">${esc(t)}</t></is></c>`;
    };
    const line = (vals, r, s) => `<row r="${r}">${vals.map((v, c) => cell(v, r, c, s)).join('')}`
      + '</row>';
    const widths = headers.map((h, i) => Math.min(60, Math.max(9, h.length + 4,
      ...rows.slice(0, 500).map(r => (empty(r[i]) ? 0 : String(r[i]).length + 1)))));
    const last = colName(headers.length - 1) + (rows.length + 1);
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
      + '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
      + `<dimension ref="A1:${last}"/><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" `
      + 'topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
      + `<cols>${widths.map((w, i) => `<col min="${i + 1}" max="${i + 1}" width="${w}" `
        + 'customWidth="1"/>').join('')}</cols><sheetData>${line(headers, 1, 1)}${
        rows.map((r, i) => line(r, i + 2)).join('')}</sheetData>`
      + `<autoFilter ref="A1:${last}"/></worksheet>`;
  }
  function workbookSheets(sheets) {
    const X = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n';
    const M = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
    const R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
    const T = 'application/vnd.openxmlformats-officedocument.spreadsheetml.';
    const P = 'http://schemas.openxmlformats.org/package/2006/';
    return zip([
      ['[Content_Types].xml', `${X}<Types xmlns="${P}content-types"><Default Extension="rels" `
        + 'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default '
        + 'Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" '
        + `ContentType="${T}sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="${
          T}styles+xml"/>${sheets.map((_, i) => `<Override PartName="/xl/worksheets/sheet${
          i + 1}.xml" ContentType="${T}worksheet+xml"/>`).join('')}</Types>`],
      ['_rels/.rels', `${X}<Relationships xmlns="${P}relationships"><Relationship Id="rId1" `
        + `Type="${R}/officeDocument" Target="xl/workbook.xml"/></Relationships>`],
      ['xl/workbook.xml', `${X}<workbook xmlns="${M}" xmlns:r="${R}"><sheets>${sheets.map((s, i) =>
        `<sheet name="${s[0]}" sheetId="${i + 1}" r:id="rId${i + 1}"/>`).join('')}</sheets>`
        + `<definedNames>${sheets.map((s, i) => '<definedName name="_xlnm._FilterDatabase" '
          + `localSheetId="${i}" hidden="1">'${s[0]}'!$A$1:$${colName(s[1].length - 1)}$${
            s[2].length + 1}</definedName>`).join('')}</definedNames></workbook>`],
      ['xl/_rels/workbook.xml.rels', `${X}<Relationships xmlns="${P}relationships">${
        sheets.map((_, i) => `<Relationship Id="rId${i + 1}" Type="${R}/worksheet" Target="`
          + `worksheets/sheet${i + 1}.xml"/>`).join('')}<Relationship Id="rId${sheets.length + 1}" `
        + `Type="${R}/styles" Target="styles.xml"/></Relationships>`],
      ['xl/styles.xml', `${X}<styleSheet xmlns="${M}"><fonts count="2"><font><sz val="11"/><name `
        + 'val="Calibri"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name '
        + 'val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/>'
        + '</fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill '
        + 'patternType="solid"><fgColor rgb="FF1F4E79"/></patternFill></fill></fills><borders '
        + 'count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs '
        + 'count="2"><xf xfId="0"/><xf xfId="0" fontId="1" fillId="2" applyFont="1" '
        + 'applyFill="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" '
        + 'builtinId="0"/></cellStyles></styleSheet>'],
      ...sheets.map((s, i) => [`xl/worksheets/sheet${i + 1}.xml`, sheetXml(s[1], s[2])])]);
  }


'''

CSS = """
*{box-sizing:border-box}body{margin:0;background:#f4f6fa;color:#17243a;font:14px system-ui,Arial,sans-serif}
header{background:#152b45;color:white;padding:24px 32px;display:flex;align-items:center;justify-content:space-between;gap:16px}
.brand{font-size:11px;letter-spacing:2px;color:#99c3e7;font-weight:700}h1{font-size:25px;margin:6px 0}h2{font-size:19px;margin:0 0 14px}h3{margin:16px 0 8px}#meta{color:#d4e0ed;font-size:13px}
nav,.toolbar,footer{background:white;padding:12px 32px;display:flex;align-items:center;gap:10px;flex-wrap:wrap;border-bottom:1px solid #dce3eb}
nav{padding-top:8px;padding-bottom:8px}button,select,input{font:inherit}button,select,input[type=search]{border:1px solid #c4d0dd;border-radius:6px;padding:9px 12px;background:white;color:#182c43}button{cursor:pointer}button:hover{background:#e6eef9}button.active{background:#195a9b;color:white;border-color:#195a9b}button:disabled{opacity:.45;cursor:default}#excel{font-weight:700;color:#144777}#search{min-width:230px}#result-count{margin-left:auto;color:#536780}
main{padding:22px 32px;min-height:350px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px;margin-bottom:20px}.card,.panel{background:white;border:1px solid #dbe3ec;border-radius:9px;padding:16px}.card strong{display:block;font-size:29px;margin-top:8px}.muted{color:#536780}.scroll{overflow:auto;max-height:68vh;background:white;border:1px solid #dbe3ec;border-radius:8px}table{width:100%;border-collapse:collapse;text-align:left}td,th{padding:9px 12px;border-bottom:1px solid #e4e9ef;vertical-align:top;white-space:pre-wrap;overflow-wrap:anywhere}th{background:#edf2f7;position:sticky;top:0;z-index:1;font-size:12px}tr:hover td{background:#f5f8fc}.matrix th,.matrix td{min-width:110px;text-align:center}.matrix td:first-child,.matrix th:first-child{position:sticky;left:0;background:#edf2f7;min-width:150px;text-align:left}.matrix th:first-child{z-index:3}.matrix button{padding:4px 7px}
.badge{display:inline-block;border-radius:5px;padding:3px 7px;background:#e4e9ef;color:#425369;font-size:11px;font-weight:700;white-space:nowrap}.pass,.success{background:#d4f1df;color:#126335}.change,.expected{background:#ffedbf;color:#795200}.warning,.partial,.unverified{background:#ffe2be;color:#914600}.fail,.error{background:#ffd9d9;color:#a22020}.info{background:#d8eaff;color:#235d97}
.grid2{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:10px}.code{margin:0;padding:12px;background:#101f31;color:#e8eff8;font:12px/1.65 Consolas,monospace;white-space:pre;overflow:auto;height:56vh;border-radius:0 0 6px 6px}.caption{background:#e4ebf4;padding:10px;font-weight:700}.comparebar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:0 0 14px}.comparebar select{max-width:46%}.removed{background:#ffe0e0}.added{background:#daf5e4}.diffcode{font:12px Consolas,monospace;white-space:pre-wrap}.note{margin:9px 0;color:#526077;font-size:13px}footer{border-top:1px solid #dce3eb;justify-content:flex-end} @media(max-width:740px){header,nav,.toolbar,main,footer{padding:12px}.grid2{gap:4px}.code{font-size:10px}.comparebar select{max-width:100%}}
"""

JS = r'''
(() => {
'use strict';
const D=JSON.parse(document.getElementById('payload').textContent);
const $=id=>document.getElementById(id);
const el=(tag,text,cls)=>{const x=document.createElement(tag);if(text!==undefined&&text!==null)x.textContent=String(text);if(cls)x.className=cls;return x};
const val=x=>x===null||x===undefined?'—':typeof x==='object'?JSON.stringify(x):String(x);
const badge=s=>el('span',s||'—','badge '+String(s||'').toLowerCase().replace(/[^a-z_]/g,''));
const append=(p,...children)=>{for(const child of children)p.append(child instanceof Node?child:el('span',val(child)));return p};
const button=(label,fn,active=false)=>{const b=el('button',label,active?'active':'');b.addEventListener('click',fn);return b};
const statusOrder=['FAIL','ERROR','UNVERIFIED','PARTIAL','WARNING','CHANGE','EXPECTED','PASS','NOT_APPLICABLE'];
const R=D.results||[], byDevice=new Map(), byKey=new Map();
for(const r of R){if(!byDevice.has(r.device))byDevice.set(r.device,[]);byDevice.get(r.device).push(r);byKey.set(JSON.stringify([r.device,r.command]),r)}
const semantic=D.assurance||{}, comparison=D.comparison||{};
const findings=[...(semantic.findings||[]).map(f=>({...f,command:f.feature,detail:f.message})),
 ...(comparison.issues||[]).map(f=>({...f,command:f.name,status:'UNVERIFIED',detail:f.message||f.text})),
 ...(comparison.changes||[]).filter(f=>f.scope!=='command').map(f=>({...f,command:f.name,status:'CHANGE',object:f.path,pre:f.before,post:f.after,detail:f.kind})),
 ...R.filter(r=>!['PASS','NOT_APPLICABLE'].includes(r.status)||r.changed).map(r=>({device:r.device,command:r.command,status:r.status,detail:(r.reasons||[]).join('; ')||r.method,ref:r})),
 ...((D.validation||{}).results||[]).filter(f=>!['PASS','NOT_APPLICABLE'].includes(f.status)).map(f=>({...f,command:f.feature,detail:f.message}))];
const isFinding=r=>!['PASS','NOT_APPLICABLE'].includes(r.status)||r.changed;
const count=rs=>rs.reduce((a,r)=>(a[r.status]=(a[r.status]||0)+1,a),{});
let tab='Overview',page=0,size=25,selected=R[0],mode='RAW';
const tabs=['Overview','Devices','Command Matrix','Findings','Comparison','Configuration'];
const query=()=> $('search').value.toLowerCase().trim();
function matches(r){const q=query(),s=$('status').value;return (!q||[r.device,r.command,r.object,r.detail].some(v=>String(v||'').toLowerCase().includes(q)))&&(!s||r.status===s)&&(!$('only').checked||isFinding(r))}
function filtered(){return R.filter(matches)}
function go(t){tab=t;page=0;draw()}
function open(r){if(!r)return;selected=r;mode=isFinding(r)?'Diff':'RAW';go('Comparison')}
function table(headers,rows,cls=''){const wrap=el('div',null,'scroll');const t=el('table',null,cls);const tr=el('tr');headers.forEach(h=>tr.append(el('th',h)));const head=el('thead');head.append(tr);t.append(head);const body=el('tbody');for(const row of rows){const line=el('tr');for(const v of row){const cell=el('td');append(cell,v);line.append(cell)}body.append(line)}t.append(body);wrap.append(t);return wrap}
function paginate(items){const n=Math.max(1,Math.ceil(items.length/size));page=Math.min(page,n-1);const bar=$('paging');bar.append(el('span',items.length+' results · Page '+(page+1)+' / '+n));const prev=button('Previous',()=>{page--;draw()});prev.disabled=page===0;const next=button('Next',()=>{page++;draw()});next.disabled=page>=n-1;const choice=el('select');for(const s of [25,50,100]){const o=el('option',s);o.value=s;choice.append(o)}choice.value=size;choice.setAttribute('aria-label','Rows per page');choice.addEventListener('change',()=>{size=+choice.value;page=0;draw()});bar.append(prev,next,choice);return items.slice(page*size,(page+1)*size)}
function heading(v,s){v.append(el('h2',s))}
function snapshotRows(){return ['pre','post'].map(side=>{const s=(D.snapshots||{})[side]||{};return [side.toUpperCase(),s.label,s.taken_at,s.path,badge(s.status)]})}
function overview(v){heading(v,'Overview');const cards=el('div',null,'cards');const c=count(R);for(const [label,n] of [['Devices',(D.devices||[]).length],['Command comparisons',R.length],['PASS',c.PASS||0],['CHANGE',c.CHANGE||0],['Warnings / failures',(c.WARNING||0)+(c.FAIL||0)],['Unverified',c.UNVERIFIED||0],['RAW / unverified validation',R.filter(r=>r.validation_status==='UNVERIFIED').length],['Telemetry fields',R.reduce((n,r)=>n+(r.telemetry||[]).length+(r.counts?.counter_changes||0)+(r.counts?.dynamic||0),0)]]){const box=el('div',null,'card');box.append(el('span',label,'muted'),el('strong',n));cards.append(box)}v.append(cards,table(['Snapshot','Label','Captured','Path','Capture status'],snapshotRows()),el('h3','Command assurance status'),table(['Status','Commands'],Object.entries(c).map(([s,n])=>[badge(s),n])),el('p','PASS on a RAW comparison means no significant text difference, not semantic validation. Review UNVERIFIED and collection issues before approving changes.','note'))}
function devices(v){heading(v,'Devices');const f=filtered();const map=new Map();for(const r of f){if(!map.has(r.device))map.set(r.device,[]);map.get(r.device).push(r)}const rows=(D.devices||[]).filter(d=>map.has(d.device)||(!query()&&!$('status').value&&!$('only').checked));v.append(table(['Device','OS','PRE capture','POST capture','Commands','Findings','Action'],paginate(rows).map(d=>{const rs=map.get(d.device)||[],all=byDevice.get(d.device)||[];return [d.device,d.os,badge(d.pre_status),badge(d.post_status),rs.length,rs.filter(isFinding).length,button('Compare',()=>open(rs[0]||all[0]))]})))}
function matrix(v){heading(v,'Command Matrix');const f=filtered(), allowed=new Set(f), devs=[...new Set(f.map(r=>r.device))],cmds=[...new Set(f.map(r=>r.command))].sort();v.append(table(['Device',...cmds],paginate(devs).map(d=>[d,...cmds.map(c=>{const r=byKey.get(JSON.stringify([d,c]));if(!r||!allowed.has(r))return '—';const b=button(r.status,()=>open(r));b.className=badge(r.status).className;return b})]),'matrix'))}
function findingView(v){heading(v,'Findings');const f=findings.filter(matches);f.sort((a,b)=>statusOrder.indexOf(a.status)-statusOrder.indexOf(b.status));v.append(table(['Status','Device','Command / feature','Object','PRE','POST','Details','Review'],paginate(f).map(x=>[badge(x.status),x.device,x.command,x.object,x.pre,x.post,x.detail,x.ref?button('Compare',()=>open(x.ref)):'—'])))}
function pair(v,pre,post){const grid=el('div',null,'grid2');const panes=[];for(const [label,value] of [['PRE / GOLDEN',pre],['POST',post]]){const panel=el('div');const cap=el('div',label,'caption');const p=el('pre',val(value),'code');panel.append(cap,p);grid.append(panel);panes.push(p)}let locked=false;for(const [i,p] of panes.entries())p.addEventListener('scroll',()=>{if(locked)return;locked=true;panes[1-i].scrollTop=p.scrollTop;panes[1-i].scrollLeft=p.scrollLeft;requestAnimationFrame(()=>locked=false)});v.append(grid)}
function choose(options,value,fn,label){const s=el('select');s.setAttribute('aria-label',label);for(const x of options){const o=el('option',x);o.value=x;s.append(o)}s.value=value;s.addEventListener('change',()=>fn(s.value));return s}
function detail(v){heading(v,'Comparison');const f=filtered();if(!f.length){v.append(el('p','No matching commands.'));return}if(!selected||!f.includes(selected))selected=f[0];const r=selected;const bar=el('div',null,'comparebar');bar.append(choose([...new Set(f.map(x=>x.device))],r.device,d=>{selected=f.find(x=>x.device===d);draw()},'Device'),choose(f.filter(x=>x.device===r.device).map(x=>x.command),r.command,c=>{selected=byKey.get(JSON.stringify([r.device,c]));draw()},'Command'),badge(r.status),badge(r.method),badge(r.validation_status));v.append(bar);const controls=el('div',null,'comparebar');for(const m of ['RAW','Parsed','Diff','Telemetry'])controls.append(button(m,()=>{mode=m;draw()},mode===m));v.append(controls);v.append(el('p',[...(r.reasons||[]),...(r.warnings||[]),'Execution: '+val(r.execution),'Parser: '+val(r.parser)].join(' · '),'note'));
if(mode==='RAW'||mode==='Parsed'){const key=mode==='RAW'?'raw':'parsed';pair(v,r['pre_'+key]??r.pre_raw_note??'Not available',r['post_'+key]??r.post_raw_note??'Not available');return}
const fields=(r.objects||[]).flatMap(o=>(o.fields?.length?o.fields:[{before:o.before,after:o.after,field:o.change,significance:o.status}]).map(x=>({...x,object:o.key,note:x.note||o.note})));
if(mode==='Telemetry'){const t=[...(r.telemetry||[]),...fields.filter(x=>['counter','dynamic','ignored'].includes(x.significance)).map(x=>({object:x.object,field:x.field,pre:x.before,post:x.after,delta:typeof x.before==='number'&&typeof x.after==='number'?x.after-x.before:null,status:'INFO',note:x.note||x.significance}))];v.append(table(['Object','Metric','PRE','POST','Delta','Status','Note'],t.map(x=>[x.object,x.field,x.pre,x.post,x.delta,badge(x.status),x.note])));if(!t.length)v.append(el('p','No recorded telemetry deltas.','note'));return}
const significant=fields.filter(x=>!['counter','dynamic','ignored'].includes(x.significance));
if(significant.length)v.append(table(['Object','Field','PRE','POST','Significance','Note'],significant.map(x=>[x.object,x.field,x.before,x.after,x.significance,x.note])));
if(r.config?.length)v.append(table(['Section','PRE','POST','Change','Status'],r.config.map(x=>[x.key,(x.removed||[]).join('\n'),(x.added||[]).join('\n'),x.change,badge(x.status)])));
if(r.raw_diff?.length){v.append(el('h3','Normalized RAW differences'));const rows=[];let a=[],b=[];const flush=()=>{for(let i=0;i<Math.max(a.length,b.length);i++)rows.push([el('span',a[i]||'','diffcode removed'),el('span',b[i]||'','diffcode added')]);a=[];b=[]};for(const l of r.raw_diff){if(l.startsWith('@@')){flush();continue}if(l[0]==='-')a.push(l.slice(1));else if(l[0]==='+')b.push(l.slice(1))}flush();v.append(table(['PRE','POST'],rows))}
if(!significant.length&&!r.raw_diff?.length&&!r.config?.length)v.append(el('p',r.status==='PASS'?'No significant differences.':'No evaluated difference; review status and evidence.','note'))}
function configView(v){heading(v,'Configuration');const rs=filtered().filter(r=>r.method==='CONFIG');const rows=rs.flatMap(r=>r.config?.length?r.config.map(x=>({r,x})): [{r,x:null}]);if(!rows.length){v.append(el('p','No configuration backup comparisons. Enable configuration backup in both snapshots.','note'));return}v.append(table(['Device','Section','PRE','POST','Change','Status','Review'],paginate(rows).map(({r,x})=>[r.device,x?.key||'Running configuration',el('pre',(x?.removed||[]).join('\n')),el('pre',(x?.added||[]).join('\n')),x?.change||'—',badge(x?.status||r.status),button('Compare',()=>open(r))])))}
function draw(){const v=$('view');v.replaceChildren();$('paging').replaceChildren();$('nav').replaceChildren();for(const t of tabs)$('nav').append(button(t,()=>go(t),t===tab));$('result-count').textContent=filtered().length+' / '+R.length+' commands';({Overview:overview,Devices:devices,'Command Matrix':matrix,Findings:findingView,Comparison:detail,Configuration:configView})[tab](v)}
function excel(){const rows=R.map(r=>[r.device,r.command,r.status,r.method,r.validation_status,r.execution?.pre,r.execution?.post,(r.reasons||[]).join('; ')]);const fs=findings.map(f=>[f.device,f.command,f.status,f.object,val(f.pre),val(f.post),f.detail]);const tele=R.flatMap(r=>(r.telemetry||[]).map(t=>[r.device,r.command,t.object,t.field,t.pre,t.post,t.delta,t.status,t.note]));const obj=R.flatMap(r=>(r.objects||[]).flatMap(o=>(o.fields||[{}]).map(f=>[r.device,r.command,o.key,o.status,f.field,val(f.before??o.before),val(f.after??o.after),f.significance,f.note||o.note])));const sheets=[['Overview',['Field','Value'],[['Status',D.status],['Change ID',D.change_id],['Generated',D.generated_at],['Devices',(D.devices||[]).length],['Commands',R.length]]],['Devices',['Device','OS','PRE','POST'],(D.devices||[]).map(d=>[d.device,d.os,d.pre_status,d.post_status])],['Commands',['Device','Command','Status','Method','Validation','PRE execution','POST execution','Reasons'],rows],['Findings',['Device','Command','Status','Object','PRE','POST','Details'],fs],['Object changes',['Device','Command','Object','Status','Field','PRE','POST','Significance','Note'],obj],['Telemetry',['Device','Command','Object','Field','PRE','POST','Delta','Status','Note'],tele]];sheets.push(['Configuration',['Device','Section','Kind','Change','Status','PRE','POST','Expected','Note'],R.flatMap(r=>(r.config||[]).map(x=>[r.device,x.key,x.kind,x.change,x.status,(x.removed||[]).join('\n'),(x.added||[]).join('\n'),x.expected,x.note]))]);const u=URL.createObjectURL(new Blob([workbookSheets(sheets)],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}));const a=el('a');a.href=u;a.download='netfish-assurance.xlsx';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),1000)}
$('meta').textContent='Status: '+D.status+'  |  Change ID: '+(D.change_id||'—')+'  |  '+D.generated_at+'  |  Netfish '+D.netfish_version;
for(const s of [...new Set([...statusOrder,...R.map(r=>r.status)])]){const o=el('option',s);o.value=s;$('status').append(o)}
for(const id of ['search','status','only'])$(id).addEventListener(id==='search'?'input':'change',()=>{page=0;draw()});$('excel').addEventListener('click',excel);draw();
})();
'''
