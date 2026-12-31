/* netfish topology editor - exports made in the browser (0.3.3).
 *
 * Draw.io, SVG, Excel and Visio files written from the same selection the canvas draws.
 * One page each; "netfish topology export" writes the multi-page versions. No DOM, no
 * network: also runs in Node, where the tests check the files with the Python validators.
 */
(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) {
    module.exports = factory(require('./editor_core.js'));
  } else root.NFExport = factory(root.NFCore);
})(typeof self !== 'undefined' ? self : this, function (Core) {
  'use strict';
  const {W, H, slug} = Core;

  const clean = (v, n) => String(v === null || v === undefined ? '' : v)
    .replace(/[\u0000-\u0008\u000b\u000c\u000d-\u001f\u007f\ufffe\uffff]/g, '')
    .replace(/[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/g, '')
    .slice(0, n || 2000).replace(/[\ud800-\udbff]$/, '');
  const esc = v => clean(v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const attr = v => '"' + esc(v).replace(/"/g, '&quot;').replace(/\n/g, '&#10;')
    .replace(/\t/g, '&#9;') + '"';
  const num = v => (Math.abs(v) < 1e-9 ? '0' : String(Number(v.toPrecision(6))));

  // ------------------------------------------------------------------ looks
  function lighten(c) {
    return '#' + [1, 3, 5].map(i => {
      const v = parseInt(c.slice(i, i + 2), 16);
      return Math.floor(v + (255 - v) * 0.85 + 0.5).toString(16).padStart(2, '0');
    }).join('');
  }
  function nodeVisual(n, meta) {
    const has = Object.hasOwn(meta.type_style, n.device_type);
    const kind = has ? n.device_type : n.category;
    const style = Object.hasOwn(meta.type_style, kind) ? meta.type_style[kind]
      : meta.type_style.unknown;
    const own = /^#[0-9a-f]{6}$/i.test(n.color || '') ? n.color.toLowerCase() : null;
    return {fill: own ? lighten(own) : style[0], line: own || style[1],
      shape: meta.icons.includes(n.icon) ? n.icon
        : Object.hasOwn(meta.type_shape, kind) ? meta.type_shape[kind] : 'rounded'};
  }
  function linkColor(lk, meta) {
    const c = meta.status_color;
    if (/^#[0-9a-f]{6}$/i.test(lk.color || '')) return lk.color.toLowerCase();
    if (lk.provenance === 'MANUAL') return meta.manual_color;
    if (lk.status === 'CONFLICT') return c.FAIL;
    if (lk.validation) return c[lk.validation] || c.default;
    if ([lk.a.oper_status, lk.b.oper_status].some(s => s && s !== 'up')) return c.FAIL;
    return lk.status === 'UNVERIFIED' ? c.UNVERIFIED : c.default;
  }
  const linkDashed = lk => ['STALE', 'NOT_OBSERVED'].includes(lk.discovery_status)
    || ['INFERRED', 'UNVERIFIED'].includes(lk.status)
    || (lk.layer === 'logical' && lk.kind !== 'port-channel');
  const label = n => n.display_name || n.hostname || n.id;
  function nodeLines(n, meta) {
    let model = n.model || meta.type_label[n.device_type]
      || new Core.Filters(meta).categoryLabel(n.category);
    if ((n.stack_members || []).length > 1) model += ` (stack x${n.stack_members.length})`;
    return [label(n), model, n.management_ip].filter(Boolean).map(v => clean(v, 80));
  }
  function shortIf(name, meta) {
    if (!name) return '';
    for (const [full, abbr] of meta.short_interfaces) {
      if (name.startsWith(full)) return abbr + name.slice(full.length);
    }
    return name;
  }
  function linkLabels(lk, meta) { // [at a, at b, middle]
    const a = shortIf(lk.a.interface, meta), b = shortIf(lk.b.interface, meta);
    if (lk.label) return lk.kind === 'port-channel' ? ['', '', lk.label] : [a, b, lk.label];
    if (lk.kind === 'port-channel') return ['', '', `${a} / ${b}`];
    return [a, b, lk.layer === 'logical' ? lk.kind.toUpperCase() : ''];
  }
  function parallel(links) {
    const pairs = new Map(), out = new Map();
    for (const lk of links) {
      const k = JSON.stringify([lk.a.device, lk.b.device].sort());
      if (!pairs.has(k)) pairs.set(k, []);
      pairs.get(k).push(lk.id);
    }
    for (const ids of pairs.values()) ids.forEach((id, i) => out.set(id, [i, ids.length]));
    return out;
  }
  /* Quadratic curve of a link: [x1, y1, cx, cy, x2, y2]. */
  function curve(pa, pb, i, count) {
    const x1 = pa.x + W / 2, y1 = pa.y + H / 2, x2 = pb.x + W / 2, y2 = pb.y + H / 2;
    let off = (i - (count - 1) / 2) * 18;
    if (Math.abs(y2 - y1) < 1 && Math.abs(x2 - x1) > W * 1.6) {
      off += Math.min(70, Math.abs(x2 - x1) / 8) * (x2 > x1 ? -1 : 1);
    }
    const dx = x2 - x1, dy = y2 - y1, ln = Math.hypot(dx, dy) || 1;
    return [x1, y1, (x1 + x2) / 2 - dy / ln * off * 2, (y1 + y2) / 2 + dx / ln * off * 2, x2, y2];
  }
  const along = (c, t) => [0, 1].map(k => (1 - t) ** 2 * c[k] + 2 * (1 - t) * t * c[2 + k]
    + t * t * c[4 + k]);
  function groups(nodes) {
    const out = new Map();
    for (const n of nodes) {
      if (!n.group) continue;
      if (!out.has(n.group)) out.set(n.group, []);
      out.get(n.group).push(n);
    }
    return [...out.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([name, members]) => {
      const xs = members.map(m => m.position.x), ys = members.map(m => m.position.y);
      const x = Math.min(...xs) - 20, y = Math.min(...ys) - 34;
      return {name, members, x, y, w: Math.max(...xs) + W + 20 - x,
        h: Math.max(...ys) + H + 20 - y};
    });
  }

  // ------------------------------------------------------------------ data of a shape
  function nodeProps(n, meta) {
    return {'Hostname': n.hostname, 'Management IP': n.management_ip, 'Vendor': n.vendor,
      'Model': n.model, 'OS': n.os, 'OS version': n.os_version, 'Serial': n.serial,
      'Role': n.role, 'Device type': n.device_type, 'Site': n.site, 'Group': n.group,
      'Identity': n.identity_status, 'Reachability': n.reachability,
      'Category': new Core.Filters(meta).categoryLabel(n.category), 'Family': n.family,
      'Access status': n.access_status, 'Access reason': n.access_reason,
      'Collection status': n.collection_status, 'Validation status': n.validation_status,
      'Discovery status': n.discovery_status, 'Provenance': n.provenance,
      'Manually edited': (n.manual_fields || []).join(', '), 'Notes': n.notes};
  }
  function linkProps(lk) {
    const e = k => (lk.a[k] === null || lk.a[k] === undefined ? lk.b[k] : lk.a[k]);
    return {'Link ID': lk.id, 'Layer': lk.layer, 'Kind': lk.kind, 'Link type': lk.link_type,
      'Discovery': lk.status, 'Validation': lk.validation,
      'Protocols': (lk.protocols || []).join(', '), 'A device': lk.a.device,
      'A interface': lk.a.interface, 'B device': lk.b.device, 'B interface': lk.b.interface,
      'Speed (Mb/s)': e('speed_mbps'), 'Duplex': e('duplex'), 'MTU': e('mtu'),
      'Port-channel': e('port_channel'), 'Native VLAN': e('native_vlan'),
      'Allowed VLANs': e('allowed_vlans'), 'A status': lk.a.oper_status,
      'B status': lk.b.oper_status, 'Provenance': lk.provenance,
      'Discovery status': lk.discovery_status,
      'Manually edited': (lk.manual_fields || []).join(', '), 'Notes': lk.comment};
  }
  const safeName = l => {
    const s = l.toLowerCase().replace(/[^a-z0-9]/g, '_').replace(/^_+|_+$/g, '');
    return /^\d/.test(s) || !s ? 'p_' + s : s;
  };
  const empty = v => v === null || v === undefined || v === '';
  const prepare = sel => {
    const nodes = [...sel.nodes.values()].sort((a, b) => (a.id < b.id ? -1 : 1));
    if (!nodes.length) throw new Core.EditorError('There are no devices to export.');
    return {nodes, links: sel.links.filter(l => l.a.device !== l.b.device)};
  };

  // ------------------------------------------------------------------ SVG
  function svgShape(kind, x, y) {
    if (kind === 'ellipse' || kind === 'cloud') {
      return `<ellipse cx="${num(x + W / 2)}" cy="${num(y + H / 2)}" rx="${W / 2}" ry="${H / 2}"`;
    }
    const pts = {hexagon: [[0.12, 0], [0.88, 0], [1, 0.5], [0.88, 1], [0.12, 1], [0, 0.5]],
      diamond: [[0.5, 0], [1, 0.5], [0.5, 1], [0, 0.5]]}[kind];
    if (pts) {
      return `<polygon points="${pts.map(p => num(x + W * p[0]) + ',' + num(y + H * p[1]))
        .join(' ')}"`;
    }
    return `<rect x="${num(x)}" y="${num(y)}" width="${W}" height="${H}" rx="${
      kind === 'rect' ? 0 : 8}"`;
  }
  function svg(sel, meta, title) {
    const {nodes, links} = prepare(sel), at = new Map(nodes.map(n => [n.id, n.position]));
    const xs = nodes.map(n => n.position.x), ys = nodes.map(n => n.position.y);
    const x0 = Math.min(...xs) - 50, y0 = Math.min(...ys) - 80;
    const w = Math.max(...xs) + W + 50 - x0, h = Math.max(...ys) + H + 50 - y0;
    const out = [`<svg xmlns="http://www.w3.org/2000/svg" width="${num(w)}" height="${num(h)}" `
      + `viewBox="${num(x0)} ${num(y0)} ${num(w)} ${num(h)}" `
      + 'font-family="Segoe UI, Arial, sans-serif" font-size="11">',
    `<title>${esc(title)}</title>`, `<text x="${num(x0 + 30)}" y="${num(y0 + 28)}" `
      + `font-size="16" font-weight="bold">${esc(title)}</text>`];
    for (const g of groups(nodes)) {
      out.push(`<rect x="${num(g.x)}" y="${num(g.y)}" width="${num(g.w)}" height="${num(g.h)}" `
        + 'rx="10" fill="#8c959f" fill-opacity="0.07" stroke="#8c959f" stroke-dasharray="6 4"/>'
        + `<text x="${num(g.x + 10)}" y="${num(g.y + 16)}" font-weight="bold" fill="#57606a">${
          esc(g.name)}</text>`);
    }
    const par = parallel(links);
    for (const lk of links) {
      const c = curve(at.get(lk.a.device), at.get(lk.b.device), ...par.get(lk.id));
      out.push(`<path d="M${num(c[0])},${num(c[1])} Q${num(c[2])},${num(c[3])} ${num(c[4])},${
        num(c[5])}" fill="none" stroke="${linkColor(lk, meta)}" stroke-width="${
        lk.kind === 'port-channel' ? 3.5 : 1.8}"${linkDashed(lk) ? ' stroke-dasharray="6 4"' : ''
      }><title>${esc(lk.id)}</title></path>`);
      linkLabels(lk, meta).forEach((t, i) => {
        if (!t) return;
        const [px, py] = along(c, [0.2, 0.8, 0.5][i]);
        out.push(`<text x="${num(px)}" y="${num(py)}" text-anchor="middle" font-size="9" `
          + 'fill="#24292f" stroke="#fff" stroke-width="3" paint-order="stroke">'
          + `${esc(t)}</text>`);
      });
    }
    for (const n of nodes) {
      const v = nodeVisual(n, meta), p = n.position;
      const dash = n.provenance === 'MANUAL' ? ' stroke-dasharray="1.5 3"'
        : n.reachability === 'COLLECTED' ? '' : ' stroke-dasharray="4 3"';
      out.push(`<g>${svgShape(v.shape, p.x, p.y)} fill="${v.fill}" stroke="${v.line}" `
        + `stroke-width="1.5"${dash}/>` + nodeLines(n, meta).map((t, i) =>
        `<text x="${num(p.x + W / 2)}" y="${num(p.y + 18 + i * 14)}" text-anchor="middle"${
          i ? '' : ' font-weight="bold"'}>${esc(t.slice(0, 28))}</text>`).join('')
        + `<title>${esc(n.id)}</title></g>`);
    }
    out.push('</svg>');
    return out.join('\n') + '\n';
  }

  // ------------------------------------------------------------------ Draw.io
  const DRAWIO = {ellipse: 'ellipse;', cloud: 'ellipse;shape=cloud;', rect: 'rounded=0;',
    hexagon: 'shape=hexagon;perimeter=hexagonPerimeter2;size=0.12;', diamond: 'rhombus;',
    rounded: 'rounded=1;arcSize=12;'};
  function drawio(sel, meta, title) {
    const {nodes, links} = prepare(sel), at = new Map(nodes.map(n => [n.id, n.position]));
    const data = props => Object.keys(props).filter(k => !empty(props[k])).map(k => {
      const n = safeName(k);
      return `${['id', 'label', 'placeholders', 'tooltip', 'link'].includes(n) ? 'nf_' : ''}${n}=${
        attr(props[k])}`;
    }).join(' ');
    const out = ['<?xml version="1.0" encoding="UTF-8"?>',
      '<mxfile host="netfish" agent="netfish editor" type="device" version="24.0.0" pages="1">',
      `  <diagram id="page-0" name=${attr(title)}>`,
      '    <mxGraphModel grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="0" '
        + 'fold="1" page="0" pageScale="1" math="0" shadow="0">', '      <root>',
      '        <mxCell id="0"/>',
      '        <mxCell id="layer-physical" value="Physical" parent="0"/>',
      '        <mxCell id="layer-logical" value="Logical" parent="0"/>'];
    const parent = new Map();
    groups(nodes).forEach((g, i) => {
      out.push(`        <object id="group-${i}" label=${attr(g.name)} netfish_kind="group" `
        + `group=${attr(g.name)}><mxCell style="swimlane;container=1;collapsible=1;html=0;`
        + 'startSize=24;fillColor=none;dashed=1;strokeColor=#8c959f;fontStyle=1;" vertex="1" '
        + `parent="layer-physical"><mxGeometry x="${num(g.x)}" y="${num(g.y)}" width="${
          num(g.w)}" height="${num(g.h)}" as="geometry"/></mxCell></object>`);
      for (const m of g.members) parent.set(m.id, ['group-' + i, g.x, g.y]);
    });
    for (const n of nodes) {
      const v = nodeVisual(n, meta), [par, ox, oy] = parent.get(n.id) || ['layer-physical', 0, 0];
      const dash = n.provenance === 'MANUAL' ? 'dashed=1;dashPattern=1 3;'
        : n.reachability === 'COLLECTED' ? '' : 'dashed=1;';
      out.push(`        <object id=${attr('n:' + n.id)} label=${attr(nodeLines(n, meta)
        .join('\n'))} netfish_kind="device" netfish_id=${attr(n.id)} ${data(nodeProps(n, meta))}>`
        + `<mxCell style="${DRAWIO[v.shape]}whiteSpace=wrap;html=0;fillColor=${v.fill};`
        + `strokeColor=${v.line};strokeWidth=1.5;fontSize=11;${dash}" vertex="1" parent="${par}">`
        + `<mxGeometry x="${num(n.position.x - ox)}" y="${num(n.position.y - oy)}" width="${W}" `
        + `height="${H}" as="geometry"/></mxCell></object>`);
    }
    const par = parallel(links);
    for (const lk of links) {
      const [i, count] = par.get(lk.id), id = 'e:' + lk.id;
      const c = curve(at.get(lk.a.device), at.get(lk.b.device), i, count);
      const [px, py] = along(c, 0.5), [la, lb, mid] = linkLabels(lk, meta);
      const points = count > 1
        ? `<Array as="points"><mxPoint x="${num(px)}" y="${num(py)}"/></Array>` : '';
      out.push(`        <object id=${attr(id)} label=${attr(mid)} netfish_kind="link" ${
        data(linkProps(lk))}><mxCell style="endArrow=none;startArrow=none;html=0;rounded=0;`
        + `edgeStyle=none;strokeColor=${linkColor(lk, meta)};strokeWidth=${
          lk.kind === 'port-channel' ? 3 : 1.5};${linkDashed(lk) ? 'dashed=1;' : ''}fontSize=9;" `
        + `edge="1" parent="layer-${lk.layer === 'physical' ? 'physical' : 'logical'}" source=${
          attr('n:' + lk.a.device)} target=${attr('n:' + lk.b.device)}><mxGeometry relative="1" `
        + `as="geometry">${points}</mxGeometry></mxCell></object>`);
      for (const [side, text, x] of [['a', la, -0.7], ['b', lb, 0.7]]) {
        if (!text) continue;
        out.push(`        <mxCell id=${attr(id + ':' + side)} value=${attr(text)} style="edgeLabel;`
          + 'html=0;fontSize=9;labelBackgroundColor=#ffffff;align=center;" vertex="1" '
          + `connectable="0" parent=${attr(id)}><mxGeometry x="${x}" relative="1" as="geometry">`
          + '<mxPoint as="offset"/></mxGeometry></mxCell>');
      }
    }
    out.push('      </root>', '    </mxGraphModel>', '  </diagram>', '</mxfile>');
    return out.join('\n') + '\n';
  }

  // ------------------------------------------------------------------ ZIP (stored)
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
  function workbook(model, sel, title, scope) {
    const {nodes, links} = prepare(sel), f = model.filters, c = model.counts();
    const m = model.merged(), all = [...m.nodes.values()].sort((a, b) => (a.id < b.id ? -1 : 1));
    const sheets = [], add = (name, headers, rows) => {
      if (rows.length) sheets.push([name, headers, rows]);
    };
    const inv = ['Device', 'Hostname', 'Display name', 'Management IP', 'Category', 'Family',
      'Vendor', 'Model', 'OS', 'OS version', 'Serial', 'Role', 'Site', 'Group', 'Access status',
      'Collection status', 'Validation status', 'Discovery status', 'Source', 'Manually edited',
      'User notes'];
    const row = n => [n.id, n.hostname, n.display_name, n.management_ip,
      f.categoryLabel(n.category), n.family, n.vendor, n.model, n.os, n.os_version, n.serial,
      n.role, n.site, n.group, n.access_status, n.collection_status, n.validation_status,
      n.discovery_status, n.provenance, (n.manual_fields || []).join(', '), n.notes];
    add('Overview', ['Field', 'Value'], [['Title', title],
      ['Topology ID', model.original.topology_id], ['Scope of this export', scope],
      ['Devices discovered (original evidence)', model.original.nodes.length],
      ['Devices in the workspace', c.total_devices], ['Devices hidden', c.hidden_devices],
      ['Devices removed', c.removed_devices], ['Manual devices', c.manual_devices],
      ['Manual links', c.manual_links], ['Devices in this export', nodes.length],
      ['Links in this export', links.length],
      ['Written by', 'netfish editor ("netfish topology export -F xlsx" has more sheets)']]);
    add('Device Inventory', inv, nodes.map(row));
    const cats = new Map();
    for (const n of nodes) cats.set(n.category, [...(cats.get(n.category) || []), n]);
    add('Device Categories', ['Category', 'Devices', 'Collected'], [...cats.entries()]
      .sort((a, b) => b[1].length - a[1].length).map(([k, v]) => [f.categoryLabel(k, true),
        v.length, v.filter(n => n.reachability === 'COLLECTED').length]));
    add('Interfaces', ['Device', 'Interface', 'Oper', 'Admin', 'Speed (Mb/s)', 'Duplex', 'MTU',
      'Mode', 'Access VLAN', 'Native VLAN', 'Allowed VLANs', 'Port-channel', 'IPv4',
      'Description'], nodes.flatMap(n => Object.keys(n.interfaces || {}).sort().map(k => {
      const d = n.interfaces[k];
      return [n.id, k, d.oper_status, d.admin_status, d.speed_mbps, d.duplex, d.mtu, d.mode,
        d.access_vlan, d.native_vlan, d.allowed_vlans, d.port_channel, d.ipv4, d.description];
    })));
    const lh = ['Link ID', 'Device A', 'Interface A', 'Device B', 'Interface B', 'Kind',
      'Link type', 'Discovery', 'Validation', 'Source', 'Speed (Mb/s)', 'Label', 'User notes'];
    const lr = l => [l.id, l.a.device, l.a.interface, l.b.device, l.b.interface, l.kind,
      l.link_type, l.status, l.validation, l.provenance, l.a.speed_mbps || l.b.speed_mbps,
      l.label, l.comment];
    add('Physical Links', lh, links.filter(l => l.layer === 'physical').map(lr));
    add('Logical Links', lh, links.filter(l => l.layer !== 'physical').map(lr));
    add('Unverified Devices', inv, nodes.filter(n => n.reachability !== 'COLLECTED').map(row));
    add('Manual Devices', inv, all.filter(n => n.provenance === 'MANUAL').map(row));
    add('Manual Links', lh, m.links.filter(l => l.provenance === 'MANUAL').map(lr));
    const vis = model.visibleIds(), st = n => m.states.get(n.id);
    add('Hidden Devices', inv, all.filter(n => !st(n).removed && !vis.has(n.id)).map(row));
    add('Removed Devices', inv, all.filter(n => st(n).removed).map(row));
    add('Export Exclusions', ['Device', 'Category', 'Left out of'], all.filter(n =>
      st(n).excluded.length).map(n => [n.id, f.categoryLabel(n.category),
      st(n).excluded.join(', ')]));
    const flat = v => (v === null || v === undefined ? null : typeof v === 'string' ? v
      : JSON.stringify(v).slice(0, 1000));
    add('Change History', ['N', 'Timestamp', 'Operation', 'Made with', 'Object type',
      'Object ID', 'Previous value', 'New value', 'Reason'], model.data.history.flatMap(h =>
      (h.changes && h.changes.length ? h.changes : [{}]).map(x => [h.n, h.timestamp, h.operation,
        h.source, x.object_type, x.object_id, flat(x.previous), flat(x.new), h.reason]))
      .slice(-20000));
    const ids = new Set(nodes.map(n => n.id));
    add('Findings', ['Status', 'Category', 'Check', 'Devices', 'Message'],
      ((model.original.assurance || {}).checks || []).filter(x => (x.devices || [])
        .every(i => ids.has(i))).map(x => [x.status, x.category, x.check,
        (x.devices || []).join(', '), x.message]));
    return workbookSheets(sheets);
  }

  // Reuse the same native, formula-safe XLSX writer for individual report tables.
  function tableWorkbook(name, headers, rows) {
    return workbookSheets([[name, headers, rows]]);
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

  // ------------------------------------------------------------------ Visio
  const S = 100, MG = 0.75, WI = W / S, HI = H / S;
  const cell = (n, v, f, u) => `<Cell N="${n}" V="${typeof v === 'number' ? num(v) : v}"${
    u ? ` U="${u}"` : ''}${f ? ` F="${f}"` : ''}/>`;
  function shapeData(props) {
    const seen = new Set();
    const rows = Object.keys(props).map((k, i) => {
      if (empty(props[k])) return '';
      let n = slug(k).split('-').map(w => w[0].toUpperCase() + w.slice(1)).join('');
      if (!/^[A-Za-z]/.test(n) || seen.has(n)) n = 'Prop' + i;
      seen.add(n);
      return `<Row N="${n}"><Cell N="Value" V=${attr(clean(props[k], 1000))} U="STR"/><Cell `
        + `N="Label" V=${attr(k)}/>${cell('Prompt', '')}${cell('Type', 0)}${cell('Format', '')}${
          cell('SortKey', String(i).padStart(3, '0'))}${cell('Invisible', 0)}${cell('Verify', 0)}${
          cell('DataLinked', 0)}${cell('LangID', 'en-US')}${cell('Calendar', 0)}</Row>`;
    }).join('');
    return rows ? `<Section N="Property">${rows}</Section>` : '';
  }
  const char = (pt, bold) => `<Section N="Character"><Row IX="0">${cell('Color', '#24292F')}${
    cell('Style', bold ? 1 : 0)}${cell('Size', pt / 72, null, 'PT')}</Row></Section>`;
  const geoHead = fill => `<Section N="Geometry" IX="0">${cell('NoFill', fill ? 0 : 1)}${
    cell('NoLine', 0)}${cell('NoShow', 0)}${cell('NoSnap', 0)}${cell('NoQuickDrag', 0)}`;
  function geometry(kind) {
    if (kind === 'ellipse' || kind === 'cloud') {
      return geoHead(true) + `<Row T="Ellipse" IX="1">${cell('X', WI / 2, 'Width*0.5')}${
        cell('Y', HI / 2, 'Height*0.5')}${cell('A', WI, 'Width*1')}${cell('B', HI / 2,
        'Height*0.5')}${cell('C', WI / 2, 'Width*0.5')}${cell('D', HI, 'Height*1')}</Row></Section>`;
    }
    const pts = {hexagon: [[0.12, 0], [0.88, 0], [1, 0.5], [0.88, 1], [0.12, 1], [0, 0.5],
      [0.12, 0]], diamond: [[0.5, 0], [1, 0.5], [0.5, 1], [0, 0.5], [0.5, 0]]}[kind]
      || [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]];
    return geoHead(kind !== 'none') + pts.map((p, i) => `<Row T="${i ? 'RelLineTo' : 'RelMoveTo'}" `
      + `IX="${i + 1}">${cell('X', p[0])}${cell('Y', p[1])}</Row>`).join('') + '</Section>';
  }
  const shape = (id, u, name, type) => `<Shape ID="${id}" NameU=${attr(u)} Name=${attr(name)} `
    + `Type="${type}" LineStyle="0" FillStyle="0" TextStyle="0">`;
  function vsdx(sel, meta, title) {
    const {nodes, links} = prepare(sel);
    const xs = nodes.map(n => n.position.x), ys = nodes.map(n => n.position.y);
    const minx = Math.min(...xs), miny = Math.min(...ys), maxy = Math.max(...ys) + H;
    const width = (Math.max(...xs) + W - minx) / S + 2 * MG;
    const height = (maxy - miny) / S + 2 * MG + 0.4;
    let sid = 0;
    const at = new Map(nodes.map(n => [n.id, {n, id: ++sid, points: [], px: 0, py: 0,
      x: MG + (n.position.x - minx + W / 2) / S, y: MG + (maxy - n.position.y - H / 2) / S}]));
    const slots = new Map(), rows = new Map();
    for (const lk of links) {
      for (const [a, b] of [[lk.a.device, lk.b.device], [lk.b.device, lk.a.device]]) {
        const k = JSON.stringify([a, b]);
        if (!slots.has(k)) slots.set(k, [a, b, []]);
        slots.get(k)[2].push(lk.id);
      }
    }
    for (const [a, b, ids] of slots.values()) {
      const me = at.get(a), other = at.get(b);
      ids.forEach((id, i) => {
        const dx = other.x - me.x, dy = other.y - me.y, t = (i + 1) / (ids.length + 1);
        me.points.push(Math.abs(dy) * WI >= Math.abs(dx) * HI ? [WI * t, dy > 0 ? HI : 0]
          : [dx > 0 ? WI : 0, HI * t]);
        rows.set(JSON.stringify([id, a]), me.points.length - 1);
      });
    }
    const device = s => {
      const v = nodeVisual(s.n, meta);
      const conn = s.points.length ? `<Section N="Connection">${s.points.map((p, i) =>
        `<Row T="Connection" IX="${i}">${cell('X', p[0], `Width*${num(p[0] / WI)}`)}${
          cell('Y', p[1], `Height*${num(p[1] / HI)}`)}${cell('DirX', 0)}${cell('DirY', 0)}${
          cell('Type', 0)}${cell('AutoGen', 0)}</Row>`).join('')}</Section>` : '';
      const line = s.n.provenance === 'MANUAL' ? 3 : s.n.reachability === 'COLLECTED' ? 1 : 2;
      return shape(s.id, 'Device.' + s.n.id, s.n.hostname || s.n.id, 'Shape')
        + cell('PinX', s.x - s.px) + cell('PinY', s.y - s.py) + cell('Width', WI)
        + cell('Height', HI) + cell('LocPinX', WI / 2, 'Width*0.5')
        + cell('LocPinY', HI / 2, 'Height*0.5') + cell('Angle', 0) + cell('FlipX', 0)
        + cell('FlipY', 0) + cell('LineWeight', 1.5 / 72, null, 'PT')
        + cell('LineColor', v.line.toUpperCase()) + cell('LinePattern', line)
        + cell('FillForegnd', v.fill.toUpperCase()) + cell('FillPattern', 1)
        + cell('Rounding', v.shape === 'rounded' ? 0.08 : 0) + cell('VerticalAlign', 1)
        + cell('ObjType', 1) + char(8) + shapeData(Object.assign({'Netfish ID': s.n.id},
        nodeProps(s.n, meta))) + conn + geometry(v.shape)
        + `<Text>${esc(nodeLines(s.n, meta).join('\n'))}</Text></Shape>`;
    };
    const body = [], grouped = new Set();
    for (const g of groups(nodes)) {
      const gid = ++sid, x0 = MG + (g.x - minx) / S, y0 = MG + (maxy - g.y - g.h) / S;
      const gw = g.w / S, gh = g.h / S;
      const kids = g.members.map(m => {
        const s = at.get(m.id);
        s.px = x0;
        s.py = y0;
        grouped.add(m.id);
        return device(s);
      }).join('');
      body.push(shape(gid, 'Group.' + g.name, g.name, 'Group') + cell('PinX', x0 + gw / 2)
        + cell('PinY', y0 + gh / 2) + cell('Width', gw) + cell('Height', gh)
        + cell('LocPinX', gw / 2, 'Width*0.5') + cell('LocPinY', gh / 2, 'Height*0.5')
        + cell('LineColor', '#8C959F') + cell('LinePattern', 2)
        + cell('LineWeight', 1 / 72, null, 'PT') + cell('FillPattern', 0)
        + cell('VerticalAlign', 0) + cell('SelectMode', 1) + cell('ObjType', 8) + char(9, true)
        + shapeData({Group: g.name}) + geometry('none')
        + `<Text>${esc(clean(g.name, 120))}</Text><Shapes>${kids}</Shapes></Shape>`);
    }
    for (const s of at.values()) if (!grouped.has(s.n.id)) body.push(device(s));
    const connects = [];
    for (const lk of links) {
      const id = ++sid, a = at.get(lk.a.device), b = at.get(lk.b.device);
      const ra = rows.get(JSON.stringify([lk.id, lk.a.device]));
      const rb = rows.get(JSON.stringify([lk.id, lk.b.device]));
      const bx = a.x - WI / 2 + a.points[ra][0], by = a.y - HI / 2 + a.points[ra][1];
      const ex = b.x - WI / 2 + b.points[rb][0], ey = b.y - HI / 2 + b.points[rb][1];
      const glue = (s, r) => `PAR(PNT(Sheet.${s.id}!Connections.X${r + 1},Sheet.${s.id
      }!Connections.Y${r + 1}))`;
      const [la, lb, mid] = linkLabels(lk, meta);
      body.push(shape(id, 'Link.' + lk.id, 'Link ' + lk.id, 'Shape')
        + cell('PinX', (bx + ex) / 2, 'GUARD((BeginX+EndX)/2)')
        + cell('PinY', (by + ey) / 2, 'GUARD((BeginY+EndY)/2)')
        + cell('Width', ex - bx, 'GUARD(EndX-BeginX)')
        + cell('Height', ey - by, 'GUARD(EndY-BeginY)')
        + cell('LocPinX', (ex - bx) / 2, 'GUARD(Width*0.5)')
        + cell('LocPinY', (ey - by) / 2, 'GUARD(Height*0.5)')
        + cell('BeginX', bx, glue(a, ra)) + cell('BeginY', by, glue(a, ra))
        + cell('EndX', ex, glue(b, rb)) + cell('EndY', ey, glue(b, rb)) + cell('ObjType', 2)
        + cell('ShapeRouteStyle', 2) + cell('ConLineRouteExt', 1)
        + cell('LineWeight', (lk.kind === 'port-channel' ? 3 : 1.5) / 72, null, 'PT')
        + cell('LineColor', linkColor(lk, meta).toUpperCase())
        + cell('LinePattern', linkDashed(lk) ? 2 : 1) + cell('BeginArrow', 0)
        + cell('EndArrow', 0) + cell('FillPattern', 0) + cell('TxtPinX', (ex - bx) / 2, 'Width*0.5')
        + cell('TxtPinY', (ey - by) / 2, 'Height*0.5') + cell('TxtWidth', 1.6)
        + cell('TxtHeight', 0.25) + cell('TxtLocPinX', 0.8, 'TxtWidth*0.5')
        + cell('TxtLocPinY', 0.125, 'TxtHeight*0.5') + cell('TxtAngle', 0) + char(7)
        + shapeData(linkProps(lk)) + geoHead(false) + `<Row T="MoveTo" IX="1">${cell('X', 0)}${
        cell('Y', 0)}</Row><Row T="LineTo" IX="2">${cell('X', ex - bx, 'Width')}${
        cell('Y', ey - by, 'Height')}</Row></Section><Text>${esc([la, mid, lb].filter(Boolean)
        .join(' - ').slice(0, 200))}</Text></Shape>`);
      connects.push(`<Connect FromSheet="${id}" FromCell="BeginX" FromPart="9" ToSheet="${a.id}" `
        + `ToCell="Connections.X${ra + 1}" ToPart="${100 + ra}"/>`
        + `<Connect FromSheet="${id}" FromCell="EndX" FromPart="12" ToSheet="${b.id}" `
        + `ToCell="Connections.X${rb + 1}" ToPart="${100 + rb}"/>`);
    }
    const tw = Math.max(width - 1, 1);
    body.push(shape(++sid, 'Title', 'Title', 'Shape') + cell('PinX', width / 2)
      + cell('PinY', height - 0.3) + cell('Width', tw) + cell('Height', 0.4)
      + cell('LocPinX', tw / 2, 'Width*0.5') + cell('LocPinY', 0.2, 'Height*0.5')
      + cell('LinePattern', 0) + cell('FillPattern', 0) + char(14, true)
      + `<Text>${esc(clean(title, 200))}</Text></Shape>`);
    const fill = {'@@WIDTH@@': num(width), '@@HEIGHT@@': num(height), '@@CX@@': num(width / 2),
      '@@CY@@': num(height / 2), '@@TITLE@@': esc(clean(title, 200)).replace(/"/g, '&quot;'),
      '@@DATE@@': new Date().toISOString().slice(0, 19) + 'Z',
      '@@SHAPES@@': body.join(''),
      '@@CONNECTS@@': connects.length ? `<Connects>${connects.join('')}</Connects>` : ''};
    return zip(meta.vsdx_parts.map(([name, text]) => [name,
      text.replace(/@@[A-Z]+@@/g, k => fill[k])]));
  }

  return {svg, drawio, workbook, tableWorkbook, vsdx, zip, nodeVisual, linkColor, linkDashed, linkLabels,
    nodeLines, parallel, curve, along, groups, label, shortIf, clean, esc};
});
