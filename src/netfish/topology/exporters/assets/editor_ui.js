/* netfish topology editor - user interface (0.3.3).
 *
 * Everything on screen is a function of the model (editor_core.js) and of the small `ui`
 * state below. Device text only reaches the page through textContent and setAttribute.
 */
(function () {
  'use strict';
  const C = window.NFCore, X = window.NFExport;
  const read = id => JSON.parse(document.getElementById(id).textContent);
  const meta = read('nf-meta');
  const model = new C.Model(read('nf-original'), read('nf-workspace'), meta);
  const F = model.filters, W = C.W, H = C.H, GRID = 10;
  const NS = 'http://www.w3.org/2000/svg';
  const ui = {sel: new Set(), link: null, tool: 'select', from: null, x: 0, y: 0, k: 1,
    grid: true, snap: true, names: true, ifs: true, ips: true, map: true, lasting: false,
    query: '', conds: [], mouse: {x: 0, y: 0}};
  for (const k of ['grid', 'snap', 'names', 'ifs', 'ips', 'map']) {
    if (typeof model.data.preferences[k] === 'boolean') ui[k] = model.data.preferences[k];
  }

  // ------------------------------------------------------------------ helpers
  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const k of Object.keys(attrs || {})) {
      const v = attrs[k];
      if (v === null || v === undefined || v === false) continue;
      if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else if (k in {value: 1, checked: 1, indeterminate: 1, disabled: 1, open: 1}) e[k] = v;
      else e.setAttribute(k, v === true ? '' : v);
    }
    e.append(...kids.flat(9).filter(c => c !== null && c !== undefined && c !== false));
    return e;
  }
  function s(tag, attrs, parent, text) {
    const e = document.createElementNS(NS, tag);
    for (const k of Object.keys(attrs || {})) {
      if (attrs[k] !== null && attrs[k] !== undefined) e.setAttribute(k, attrs[k]);
    }
    if (text !== undefined) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  }
  const plural = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`;
  const node = id => model.merged().nodes.get(id);
  const selected = () => [...ui.sel];
  /* Run an edit: errors become a message, the screen follows the model. */
  function act(fn, done) {
    try {
      const r = fn();
      refresh();
      if (done) toast(typeof done === 'function' ? done(r) : done);
      return r;
    } catch (e) {
      if (!(e instanceof C.EditorError)) throw e;
      toast(e.message, true);
      refresh();
      return undefined;
    }
  }
  let toastTimer;
  function toast(text, bad) {
    const t = document.getElementById('toast');
    t.textContent = text;
    t.className = bad ? 'show bad' : 'show';
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.className = ''; }, bad ? 7000 : 3500);
  }
  function needSelection() {
    if (ui.sel.size) return true;
    toast('Select one or more devices first.', true);
    return false;
  }

  // ------------------------------------------------------------------ dialogs
  function dialog(title, body, buttons) {
    const d = h('dialog', {'aria-label': title});
    const close = () => { d.close(); d.remove(); };
    const form = h('form', {method: 'dialog', onsubmit: e => {
      e.preventDefault();
      const main = buttons.find(b => b.main);
      if (main) run(main);
    }}, h('h2', {}, title), h('div', {class: 'dialog-body'}, body));
    function run(b) {
      if (!b.run) { close(); return; }
      try {
        if (b.run() !== false) close();
      } catch (e) {
        if (!(e instanceof C.EditorError)) { close(); throw e; }
        err.textContent = e.message;
      }
    }
    const err = h('p', {class: 'error', role: 'alert'});
    form.append(err, h('div', {class: 'buttons'}, buttons.map(b => h('button', {
      type: b.main ? 'submit' : 'button', class: b.main ? 'main' : b.danger ? 'danger' : '',
      onclick: b.main ? null : () => run(b)}, b.text))));
    d.append(form);
    d.addEventListener('cancel', () => d.remove());
    document.body.append(d);
    d.showModal();
    return close;
  }
  function field(label, name, opts) {
    const o = opts || {}, id = 'f-' + name + '-' + Math.random().toString(36).slice(2, 7);
    let input;
    if (o.options) {
      input = h('select', {id, name}, o.options.map(([v, t]) => h('option', {value: v}, t)));
      input.value = o.value === undefined || o.value === null ? '' : o.value;
    } else if (o.area) input = h('textarea', {id, name, rows: 3});
    else input = h('input', {id, name, type: o.type || 'text', placeholder: o.placeholder,
      list: o.list});
    if (!o.options && o.value !== undefined && o.value !== null) input.value = o.value;
    return {input, row: h('label', {class: 'field', for: id}, h('span', {}, label), input)};
  }
  const categoryOptions = (extra) => {
    const known = Object.keys(meta.categories);
    const own = [...new Set([...model.merged().nodes.values()].map(n => n.category))]
      .filter(c => !known.includes(c));
    return [...(extra || []), ...[...known, ...own].map(c => [c, F.categoryLabel(c)])];
  };
  const roleOptions = extra => [...(extra || []), ...meta.roles.map(r => [r, r])];
  const typeNames = {physical: 'Physical', fiber: 'Fiber', copper: 'Copper', trunk: 'Trunk',
    'port-channel': 'Port-channel', access: 'Access', routed: 'Routed', wan: 'WAN',
    logical: 'Logical', vpn: 'VPN', custom: 'Custom'};
  const typeOptions = extra => [...(extra || []),
    ...Object.keys(meta.link_types).map(t => [t, typeNames[t] || t])];

  function newDevice(at) {
    const f = {category: field('Type', 'category', {options: categoryOptions(), value: 'switch'}),
      hostname: field('Hostname', 'hostname'), vendor: field('Vendor', 'vendor'),
      model: field('Model', 'model'),
      management_ip: field('Management IP', 'management_ip'),
      role: field('Role', 'role', {options: roleOptions([['', '-']]), value: ''}),
      site: field('Site', 'site'), notes: field('Notes', 'notes', {area: true})};
    dialog('New device', [h('p', {class: 'hint'}, 'Manual devices are marked as documentation: '
      + 'they never count as discovered or verified.'), Object.values(f).map(v => v.row)], [
      {text: 'Cancel'}, {text: 'Add device', main: true, run: () => {
        const v = {};
        for (const k of Object.keys(f)) if (f[k].input.value.trim()) v[k] = f[k].input.value.trim();
        const p = at || center();
        const id = model.addDevice(v, snap({x: p.x - W / 2, y: p.y - H / 2}));
        ui.sel = new Set([id]);
        ui.link = null;
        refresh();
        toast(`${v.hostname} was added.`);
      }}]);
    f.hostname.input.focus();
  }
  function newLink(a, b) {
    const ends = [a, b].map(id => Object.keys(node(id).interfaces || {}).sort());
    const lists = ends.map((names, i) => h('datalist', {id: 'if-list-' + i},
      names.map(n => h('option', {value: n}))));
    const f = {link_type: field('Type', 'link_type', {options: typeOptions(), value: 'physical'}),
      a_interface: field(`Interface on ${X.label(node(a))}`, 'a_interface', {list: 'if-list-0'}),
      b_interface: field(`Interface on ${X.label(node(b))}`, 'b_interface', {list: 'if-list-1'}),
      speed_mbps: field('Speed (Mb/s)', 'speed_mbps', {type: 'number'}),
      label: field('Label', 'label'), comment: field('Notes', 'comment', {area: true})};
    dialog(`New link: ${X.label(node(a))} to ${X.label(node(b))}`, [lists,
      h('p', {class: 'hint'}, 'A manual link is documentation: it is drawn in purple and stays '
        + 'unverified.'), Object.values(f).map(v => v.row)], [
      {text: 'Cancel'}, {text: 'Add link', main: true, run: () => {
        const v = {};
        for (const k of Object.keys(f)) if (f[k].input.value.trim()) v[k] = f[k].input.value.trim();
        ui.link = model.addLink(a, b, v);
        ui.sel.clear();
        if (meta.link_types[v.link_type][0] === 'logical' && model.data.layer === 'physical') {
          model.setLayer('both');
        }
        refresh();
      }}]);
  }
  /* "Apply to later discoveries": the conditions that describe the selection. */
  function lastingRow(ids) {
    const cond = model.describe(ids);
    const box = h('input', {type: 'checkbox', checked: !!cond && ui.lasting, disabled: !cond});
    return {cond: () => (box.checked && cond ? cond : null), row: h('label', {class: 'check'},
      box, h('span', {}, cond ? `Also apply to devices found by later discoveries (${
        condText(cond)})` : 'Later discoveries: select whole categories, families, vendors or '
        + 'roles to make this a rule'))};
  }
  const condText = c => Object.keys(c).map(k => `${k}: ${c[k].map(v => (k === 'category'
    ? F.categoryLabel(v, true) : v)).join(', ')}`).join('; ');
  function removeDialog() {
    if (ui.link && !ui.sel.size) {
      const id = ui.link;
      ui.link = null;
      act(() => model.markLink(id, true), 'Link removed. Undo or "Removed" brings it back.');
      return;
    }
    if (!needSelection()) return;
    const ids = selected().filter(i => !model.merged().states.get(i).removed);
    if (!ids.length) { toast('These devices are already removed.', true); return; }
    const count = new Map();
    for (const i of ids) count.set(node(i).category, (count.get(node(i).category) || 0) + 1);
    const links = model.linksOf(ids).length, lasting = lastingRow(ids);
    dialog('Remove devices from the workspace', [
      h('p', {}, 'Selected categories:'),
      h('ul', {}, [...count].sort((a, b) => b[1] - a[1]).slice(0, 12).map(([c, n]) =>
        h('li', {}, `${F.categoryLabel(c, true)} (${n})`))),
      h('p', {}, h('b', {}, `Affected devices: ${ids.length}`), h('br'),
        h('b', {}, `Affected links: ${links}`)),
      h('p', {class: 'note'}, 'Original evidence will be preserved.'), lasting.row], [
      {text: 'Remove from workspace', danger: true, run: () => {
        const c = lasting.cond();
        ui.sel.clear();
        act(() => model.mark('remove', ids, {conditions: c}),
          `${plural(ids.length, 'device')} removed. "Removed devices" or Undo restores them.`);
      }},
      {text: 'Hide instead', run: () => { doHide(ids, lasting.cond()); }},
      {text: 'Cancel', main: true}]);
  }
  function doHide(ids, cond) {
    act(() => model.mark('hide', ids, {conditions: cond}), `${plural(ids.length, 'device')} hidden.`);
  }
  function hide() {
    if (!needSelection()) return;
    const ids = selected().filter(i => !model.merged().states.get(i).removed);
    const cond = ui.lasting ? model.describe(ids) : null;
    if (ui.lasting && !cond) {
      toast('A rule for later discoveries needs whole categories, families, vendors or roles.',
        true);
      return;
    }
    doHide(ids, cond);
  }
  function show() {
    if (!needSelection()) return;
    const ids = selected();
    act(() => model.restore(ids, ['hide']), () => {
      const out = ids.filter(i => !model.visibleIds().has(i)).length;
      return out ? `${plural(out, 'device')} still outside the view "${viewLabel(
        model.data.active_view)}" or removed.` : `${plural(ids.length, 'device')} shown.`;
    });
  }
  function restore() {
    if (needSelection()) act(() => model.restore(ui.sel), 'Hidden, removed and excluded marks cleared.');
  }
  function excludeDialog() {
    if (!needSelection()) return;
    const ids = selected(), names = {vsdx: 'Visio', drawio: 'Draw.io', xlsx: 'Excel', svg: 'SVG',
      json: 'JSON', html: 'HTML report', graphml: 'GraphML', png: 'PNG'};
    const boxes = meta.formats.map(f => [f, h('input', {type: 'checkbox', checked: true})]);
    const lasting = lastingRow(ids);
    dialog('Exclude from export', [h('p', {}, `${plural(ids.length, 'device')} will stay visible `
      + 'in the editor and be left out of:'), h('div', {class: 'checks'}, boxes.map(([f, b]) =>
      h('label', {class: 'check'}, b, h('span', {}, names[f] || f)))), h('p', {class: 'hint'},
      'Excel still lists them in the sheet "Export Exclusions".'), lasting.row], [
      {text: 'Cancel'}, {text: 'Exclude', main: true, run: () => {
        const formats = boxes.filter(([, b]) => b.checked).map(([f]) => f);
        if (!formats.length) throw new C.EditorError('Choose at least one format.');
        act(() => model.mark('exclude', ids, {conditions: lasting.cond(),
          formats: formats.length === meta.formats.length ? null : formats}),
        `${plural(ids.length, 'device')} excluded from the exports.`);
      }}]);
  }
  function groupDialog() {
    if (!needSelection()) return;
    const ids = selected(), names = Object.keys(model.data.groups);
    const f = field('Group name', 'group', {list: 'group-names'});
    const col = field('Color', 'color', {type: 'color', value: '#8c959f'});
    dialog('Group devices', [h('datalist', {id: 'group-names'}, names.map(n => h('option',
      {value: n}))), f.row, col.row, h('p', {class: 'hint'}, 'Groups become containers in Visio '
      + 'and Draw.io.')], [{text: 'Cancel'}, {text: 'Group', main: true, run: () => {
      model.group(ids, f.input.value);
      if (col.input.value !== '#8c959f') {
        model.setGroupColor(f.input.value.trim(), col.input.value);
      }
      refresh();
    }}]);
    f.input.focus();
  }
  function saveViewDialog(view) {
    const f = field('View name', 'view');
    dialog('Save view', [h('p', {class: 'hint'}, view.include
      ? `Shows: ${condText(view.include)}` : `Leaves out: ${condText(view.exclude)}`), f.row], [
      {text: 'Cancel'}, {text: 'Save view', main: true, run: () => {
        model.saveView(f.input.value, view);
        refresh();
        fit();
      }}]);
    f.input.focus();
  }
  const SCOPES = [['visible', 'Visible devices'], ['selected', 'Selected devices'],
    ['complete', 'Complete workspace (hidden devices too)'],
    ['original', 'Original discovery (no edits)']];
  function exportDialog() {
    const formats = [['drawio', 'Draw.io (.drawio)'], ['vsdx', 'Visio (.vsdx)'],
      ['xlsx', 'Excel (.xlsx)'], ['svg', 'SVG image (.svg)'], ['json', 'Topology JSON (.json)']];
    const fmt = field('Format', 'format', {options: formats, value: 'drawio'});
    const scope = field('Devices', 'scope', {options: SCOPES,
      value: ui.sel.size > 1 ? 'selected' : 'visible'});
    const inc = h('input', {type: 'checkbox'}), info = h('p', {class: 'note'});
    const pick = () => model.select(scope.input.value, {selected: selected(),
      format: fmt.input.value, includeExcluded: inc.checked});
    const update = () => {
      try {
        const r = pick();
        info.textContent = `${plural(r.nodes.size, 'device')} and ${plural(r.links.length,
          'link')} will be exported.`;
      } catch (e) { info.textContent = e.message; }
    };
    [fmt.input, scope.input, inc].forEach(i => i.addEventListener('change', update));
    update();
    dialog('Export', [fmt.row, scope.row, h('label', {class: 'check'}, inc, h('span', {},
      'Include devices marked "exclude from export"')), info, h('p', {class: 'hint'},
      'One page is written here. For multi-page Visio and Draw.io files and the full Excel '
      + 'workbook, save the workspace and run: netfish topology export --workspace FILE -F all')],
    [{text: 'Cancel'}, {text: 'Export', main: true, run: () => {
      const r = pick(), kind = fmt.input.value, title = model.data.title;
      const sel = kind === 'json' || kind === 'xlsx' ? r : {nodes: r.nodes, links: layerOf(r.links)};
      const make = {drawio: () => [X.drawio(sel, meta, title), 'application/xml'],
        svg: () => [X.svg(sel, meta, title), 'image/svg+xml'],
        vsdx: () => [X.vsdx(sel, meta, title), 'application/vnd.ms-visio.drawing.main+xml'],
        xlsx: () => [X.workbook(model, sel, title, scope.input.value),
          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'],
        json: () => [JSON.stringify(model.topologyDocument(scope.input.value, {
          selected: selected(), format: 'json', includeExcluded: inc.checked}), null, 1),
        'application/json']}[kind];
      download(`Network_Topology.${kind}`, ...make());
      toast(`Exported ${plural(r.nodes.size, 'device')}.`);
    }}]);
  }
  const layerOf = links => (model.data.layer === 'both' ? links
    : links.filter(l => l.layer === model.data.layer));
  function download(name, data, type) {
    const url = URL.createObjectURL(new Blob([data], {type}));
    const a = h('a', {href: url, download: name});
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }
  function save() {
    for (const k of ['grid', 'snap', 'names', 'ifs', 'ips', 'map']) {
      model.data.preferences[k] = ui[k];
    }
    download('topology_workspace.json', JSON.stringify(model.document(), null, 1),
      'application/json');
    model.unsaved = 0;
    refreshStatus();
    toast('Workspace saved to your downloads folder (topology_workspace.json).');
  }
  function open() {
    const input = h('input', {type: 'file', accept: '.json,application/json'});
    input.addEventListener('change', () => { if (input.files[0]) load(input.files[0]); });
    input.click();
  }
  async function load(file) {
    if (file.size > 300e6) { toast('This file is too large for a workspace.', true); return; }
    let doc;
    try {
      doc = JSON.parse(await file.text());
    } catch (e) { toast('This file is not valid JSON.', true); return; }
    const go = () => {
      const ok = act(() => { model.open(doc); return true; }, `${file.name} opened.`);
      if (!ok) return;
      ui.sel.clear();
      ui.link = null;
      document.title = `${model.data.title} - netfish topology editor`;
      refresh();
      fit();
    };
    if (!model.unsaved) { go(); return; }
    dialog('Open workspace', h('p', {}, `There are ${plural(model.unsaved, 'unsaved change')}. `
      + 'Opening another workspace discards them.'), [{text: 'Discard and open', danger: true,
      run: go}, {text: 'Cancel', main: true}]);
  }
  function shortcuts() {
    dialog('Keyboard shortcuts', h('table', {class: 'keys'}, [['Ctrl+Z / Ctrl+Y', 'Undo / redo'],
      ['Ctrl+S', 'Save workspace'], ['Ctrl+A', 'Select every visible device'],
      ['Delete', 'Remove the selection'], ['H', 'Hide the selection'],
      ['V / M', 'Select tool / multi-select tool'], ['N', 'New device'], ['L', 'New link'],
      ['G', 'Group the selection'], ['F', 'Fit to screen'], ['+ / -', 'Zoom'],
      ['Arrow keys', 'Move the selection'], ['Shift+click', 'Add to the selection'],
      ['Shift+drag', 'Selection rectangle'], ['Esc', 'Cancel / clear selection']].map(([k, t]) =>
      h('tr', {}, h('th', {}, k), h('td', {}, t)))), [{text: 'Close', main: true}]);
  }

  // ------------------------------------------------------------------ page
  const btn = (text, title, onclick, cls) => h('button', {type: 'button', title, onclick,
    class: cls, 'aria-label': /[a-z]/i.test(text) ? null : title}, text);
  function menu(text, title, items) { // a <details> drop-down
    const d = h('details', {class: 'menu'}, h('summary', {title, role: 'button'}, text));
    d.append(h('div', {class: 'drop'}, items.map(([t, fn, tip]) => btn(t, tip || t, () => {
      d.open = false;
      fn();
    }))));
    d.addEventListener('toggle', () => {
      if (d.open) document.querySelectorAll('details.menu[open]').forEach(o => {
        if (o !== d) o.open = false;
      });
    });
    return d;
  }
  function setTool(t) {
    ui.tool = t;
    ui.from = null;
    document.querySelectorAll('[data-tool]').forEach(b => b.setAttribute('aria-pressed',
      b.dataset.tool === t));
    svg.setAttribute('data-tool', t);
    rubber.setAttribute('d', '');
    if (t === 'link') toast('Click the first device, then the second one.');
  }
  const tool = (text, title, name, fn) => {
    const b = btn(text, title, fn || (() => setTool(name)));
    b.dataset.tool = name;
    b.setAttribute('aria-pressed', name === ui.tool);
    return b;
  };
  function startLink() {
    const v = selected().filter(i => model.visibleIds().has(i));
    if (v.length === 2) newLink(v[0], v[1]);
    else setTool('link');
  }
  const aligned = how => () => { if (needSelection()) act(() => model.align(ui.sel, how)); };
  const spread = axis => () => { if (needSelection()) act(() => model.distribute(ui.sel, axis)); };
  const layoutNames = {automatic: 'Automatic', hierarchical: 'Hierarchical',
    'core-distribution-access': 'Core / distribution / access', 'dual-core': 'Dual core',
    'spine-leaf': 'Spine-leaf', 'hub-and-spoke': 'Hub and spoke', ring: 'Ring', mesh: 'Mesh',
    'force-directed': 'Force-directed', radial: 'Radial', grid: 'Grid'};
  function layout(name) {
    const some = ui.sel.size > 1 ? selected().filter(i => model.visibleIds().has(i)) : null;
    act(() => model.relayout(name, some), r => `Layout: ${layoutNames[r.name] || r.name}${some
      ? ` on ${plural(some.length, 'selected device')}` : ''}. Locked devices did not move.`);
    if (!some) fit();
  }
  const undoB = btn('Undo', 'Undo (Ctrl+Z)', () => undo());
  const redoB = btn('Redo', 'Redo (Ctrl+Y)', () => redo());
  function undo() {
    const t = model.undo();
    refresh();
    toast(t ? `Undone: ${t}` : 'Nothing to undo.');
  }
  function redo() {
    const t = model.redo();
    refresh();
    toast(t ? `Done again: ${t}` : 'Nothing to redo.');
  }
  const layerSel = h('select', {title: 'Links on the canvas', 'aria-label': 'Links', onchange:
    e => act(() => model.setLayer(e.target.value))}, [['physical', 'Physical links'],
    ['logical', 'Logical links'], ['both', 'All links']].map(([v, t]) => h('option', {value: v}, t)));
  const viewSel = h('select', {title: 'Network view', 'aria-label': 'Network view', onchange:
    e => { act(() => model.useView(e.target.value)); fit(); }});
  const toggle = (key, text) => h('label', {class: 'check'}, h('input', {type: 'checkbox',
    checked: ui[key], onchange: e => { ui[key] = e.target.checked; applyToggles(); }}),
  h('span', {}, text));
  const display = h('details', {class: 'menu'}, h('summary', {role: 'button', title:
    'Grid, labels and mini-map'}, 'Display'), h('div', {class: 'drop'}, toggle('grid', 'Grid'),
  toggle('snap', 'Snap to grid'), toggle('names', 'Device labels'),
  toggle('ips', 'Management IPs'), toggle('ifs', 'Interface labels'), toggle('map', 'Mini-map')));
  const toolbar = h('div', {id: 'toolbar', role: 'toolbar', 'aria-label': 'Editor'},
    h('div', {class: 'set'}, tool('Select', 'Select tool: drag the background to pan (V)', 'select'),
      tool('Multi-select', 'Multi-select tool: drag a rectangle, click to add or take out (M)',
        'multi')),
    h('div', {class: 'set'}, btn('+ Device', 'New device (N)', () => newDevice()),
      tool('+ Link', 'New link (L): click two devices', 'link', startLink),
      btn('Delete', 'Remove the selection from the workspace (Delete)', removeDialog)),
    h('div', {class: 'set'}, undoB, redoB),
    h('div', {class: 'set'}, btn('−', 'Zoom out (-)', () => zoom(1 / 1.25)),
      btn('+', 'Zoom in (+)', () => zoom(1.25)), btn('Fit', 'Fit to screen (F)', () => fit())),
    h('div', {class: 'set'}, menu('Layout', 'Automatic layout of the selection or of everything',
      [...C.Layout.names.map(n => [layoutNames[n] || n, () => layout(n)]),
        ['Reset layout', () => { act(() => model.resetLayout(), 'Positions reset.'); fit(); },
          'Back to the positions computed by netfish']]),
    menu('Align', 'Align and distribute the selection', [['Left', aligned('left')],
      ['Center', aligned('center')], ['Right', aligned('right')], ['Top', aligned('top')],
      ['Middle', aligned('middle')], ['Bottom', aligned('bottom')],
      ['Distribute horizontally', spread('x')], ['Distribute vertically', spread('y')]]),
    btn('Lock', 'Lock the position of the selection', () => {
      if (needSelection()) act(() => model.lock(ui.sel, true), 'Positions locked.');
    }), btn('Unlock', 'Unlock the position of the selection', () => {
      if (needSelection()) act(() => model.lock(ui.sel, false), 'Positions unlocked.');
    }), btn('Group', 'Group the selection (G)', groupDialog),
    btn('Ungroup', 'Take the selection out of its group', () => {
      if (needSelection()) act(() => model.group(ui.sel, null));
    })),
    h('div', {class: 'set'}, viewSel, layerSel, display),
    h('div', {class: 'set end'}, btn('Open', 'Open a workspace file', open),
      btn('Save', 'Save the workspace (Ctrl+S)', save),
      btn('Export', 'Export the diagram', exportDialog, 'main'),
      btn('?', 'Keyboard shortcuts', shortcuts)));

  const svg = s('svg', {id: 'canvas', tabindex: 0, 'aria-label': 'Network diagram', role:
    'application', 'data-tool': 'select'});
  const defs = s('defs', {}, svg);
  const pattern = s('pattern', {id: 'dots', width: 20, height: 20, patternUnits:
    'userSpaceOnUse'}, defs);
  s('circle', {cx: 1, cy: 1, r: 1, class: 'dot'}, pattern);
  const paper = s('rect', {width: '100%', height: '100%', fill: 'url(#dots)', class: 'paper'}, svg);
  const view = s('g', {}, svg);
  const gGroups = s('g', {}, view), gLinks = s('g', {}, view), gNodes = s('g', {}, view);
  const rubber = s('path', {class: 'rubber'}, view);
  const lasso = s('rect', {class: 'lasso', width: 0, height: 0}, view);
  const mini = h('canvas', {id: 'minimap', width: 200, height: 130, title:
    'Mini-map: click to move'});
  const empty = h('p', {id: 'empty'}, '');
  const left = h('aside', {id: 'left', 'aria-label': 'Inventory'});
  const right = h('aside', {id: 'right', 'aria-label': 'Properties'});
  const status = h('footer', {id: 'status', role: 'status'});
  document.getElementById('app').append(h('header', {}, h('h1', {id: 'title'}), toolbar),
    h('main', {}, left, h('div', {id: 'stage'}, svg, mini, empty), right), status,
    h('div', {id: 'toast', role: 'status', 'aria-live': 'polite'}));

  // ------------------------------------------------------------------ canvas
  const shown = {nodes: new Map(), links: new Map(), groups: new Map(), drawn: null,
    of: new Map()};
  const snap = p => (ui.snap ? {x: Math.round(p.x / GRID) * GRID, y: Math.round(p.y / GRID) * GRID}
    : {x: Math.round(p.x), y: Math.round(p.y)});
  const place = (g, p) => g.setAttribute('transform', `translate(${p.x},${p.y})`);
  function buildNode(n) {
    const g = s('g', {class: 'node'}), v = X.nodeVisual(n, meta);
    g.nf = {node: n.id};
    g.classList.toggle('manual', n.provenance === 'MANUAL');
    g.classList.toggle('loose', n.reachability !== 'COLLECTED' && n.provenance !== 'MANUAL');
    const a = {class: 'shape', fill: v.fill, stroke: v.line};
    if (v.shape === 'ellipse' || v.shape === 'cloud') {
      s('ellipse', Object.assign(a, {cx: W / 2, cy: H / 2, rx: W / 2, ry: H / 2}), g);
    } else if (v.shape === 'hexagon' || v.shape === 'diamond') {
      s('polygon', Object.assign(a, {points: v.shape === 'hexagon'
        ? `18,0 ${W - 18},0 ${W},${H / 2} ${W - 18},${H} 18,${H} 0,${H / 2}`
        : `${W / 2},0 ${W},${H / 2} ${W / 2},${H} 0,${H / 2}`}), g);
    } else s('rect', Object.assign(a, {width: W, height: H, rx: v.shape === 'rect' ? 0 : 8}), g);
    const lines = X.nodeLines(n, meta);
    if (n.management_ip && !ui.ips) lines.pop();
    if (ui.names) {
      lines.forEach((t, i) => s('text', {x: W / 2, y: 20 + i * 15, class: i ? 'sub' : 'name'}, g,
        t.length > 25 ? t.slice(0, 24) + '…' : t));
    }
    if (n.locked) s('path', {class: 'lock', d: 'M136 13v-3a4 4 0 0 1 8 0v3h1.5v8h-11v-8z'}, g);
    if (model.merged().states.get(n.id).excluded.length) {
      s('path', {class: 'noexport', d: 'M5 8a6 6 0 1 0 12 0a6 6 0 1 0-12 0M7 4l8 8'}, g);
    }
    s('title', {}, g, `${X.label(n)}\n${F.categoryLabel(n.category)}${n.family ? ', ' + n.family
      : ''}\nRole: ${n.role}\nAccess: ${n.access_status}`);
    return g;
  }
  const linkGeometry = lk => {
    const [i, count] = shown.par.get(lk.id);
    return X.curve(posOf(lk.a.device), posOf(lk.b.device), i, count);
  };
  const posOf = id => (drag && drag.pos && drag.pos[id]) || node(id).position;
  function drawLink(e, lk) {
    const c = linkGeometry(lk), d = `M${c[0]},${c[1]} Q${c[2]},${c[3]} ${c[4]},${c[5]}`;
    e.hit.setAttribute('d', d);
    e.line.setAttribute('d', d);
    e.labels.forEach(([t, at]) => {
      const p = X.along(c, at);
      t.setAttribute('x', p[0]);
      t.setAttribute('y', p[1]);
    });
  }
  function buildLink(lk) {
    const g = s('g', {class: 'link'}), e = {g, labels: []};
    g.nf = {link: lk.id};
    e.line = s('path', {class: 'line', stroke: X.linkColor(lk, meta), 'stroke-width':
      lk.kind === 'port-channel' ? 3.5 : 1.8, 'stroke-dasharray': X.linkDashed(lk) ? '6 4'
      : null}, g);
    e.hit = s('path', {class: 'hit'}, g);
    X.linkLabels(lk, meta).forEach((t, i) => {
      if (t && (ui.ifs || (i === 2 && lk.label))) {
        e.labels.push([s('text', {class: 'iface'}, g, t), [0.22, 0.78, 0.5][i]]);
      }
    });
    s('title', {}, g, `${lk.a.device} ${lk.a.interface || ''} - ${lk.b.device} ${
      lk.b.interface || ''}\n${lk.provenance === 'MANUAL' ? 'manual documentation'
      : lk.status}${lk.validation ? ', ' + lk.validation : ''}`);
    return e;
  }
  /* Bring the SVG in line with the model, touching only what changed. */
  function refreshCanvas() {
    const d = shown.drawn = model.drawn(), st = model.merged().states;
    shown.par = X.parallel(d.links);
    const opts = `${ui.names}${ui.ips}`;
    for (const [id, e] of shown.nodes) {
      if (!d.nodes.has(id)) { e.g.remove(); shown.nodes.delete(id); }
    }
    let add = document.createDocumentFragment();
    for (const n of d.nodes.values()) {
      const sig = [n.display_name, n.hostname, n.model, n.management_ip, n.color, n.icon,
        n.category, n.device_type, n.family, n.role, n.locked, n.provenance, n.reachability,
        n.access_status, st.get(n.id).excluded.length > 0, opts].join('\u0001');
      let e = shown.nodes.get(n.id);
      if (!e || e.sig !== sig) {
        const g = buildNode(n);
        if (e) e.g.replaceWith(g);
        else add.append(g);
        e = {g, sig};
        shown.nodes.set(n.id, e);
      }
      place(e.g, n.position);
    }
    gNodes.append(add);
    const ids = new Set(d.links.map(l => l.id));
    for (const [id, e] of shown.links) {
      if (!ids.has(id)) { e.g.remove(); shown.links.delete(id); }
    }
    add = document.createDocumentFragment();
    shown.of = new Map();
    for (const lk of d.links) {
      const sig = JSON.stringify([lk.a.interface, lk.b.interface, lk.label, lk.color, lk.status,
        lk.validation, lk.kind, lk.discovery_status, ui.ifs, lk.a.oper_status, lk.b.oper_status]);
      let e = shown.links.get(lk.id);
      if (!e || e.sig !== sig) {
        const fresh = buildLink(lk);
        if (e) e.g.replaceWith(fresh.g);
        else add.append(fresh.g);
        e = Object.assign(fresh, {sig});
        shown.links.set(lk.id, e);
      }
      drawLink(e, lk);
      for (const dev of [lk.a.device, lk.b.device]) {
        if (!shown.of.has(dev)) shown.of.set(dev, []);
        shown.of.get(dev).push(lk);
      }
    }
    gLinks.append(add);
    gGroups.replaceChildren();
    for (const g of X.groups([...d.nodes.values()])) drawGroup(g);
    empty.textContent = d.nodes.size ? '' : 'No device is visible in this view. Choose another '
      + 'view, or restore hidden devices in the left panel.';
    refreshSelection();
    drawMap();
  }
  function drawGroup(g) {
    const color = (model.data.groups[g.name] || {}).color || '#8c959f';
    const e = s('g', {class: 'group'}, gGroups);
    e.nf = {group: g.name};
    s('rect', {class: 'box', x: g.x, y: g.y, width: g.w, height: g.h, rx: 10, fill: color,
      stroke: color}, e);
    s('rect', {class: 'handle', x: g.x, y: g.y, width: g.w, height: 24, rx: 10}, e);
    s('text', {x: g.x + 12, y: g.y + 17}, e, g.name);
  }
  function refreshSelection() {
    for (const [id, e] of shown.nodes) e.g.classList.toggle('sel', ui.sel.has(id));
    for (const [id, e] of shown.links) e.g.classList.toggle('sel', ui.link === id);
  }
  function applyView() {
    view.setAttribute('transform', `translate(${ui.x},${ui.y}) scale(${ui.k})`);
    pattern.setAttribute('patternTransform', `translate(${ui.x},${ui.y}) scale(${ui.k})`);
    svg.classList.toggle('far', ui.k < 0.32);
    svg.classList.toggle('mid', ui.k < 0.55);
    drawMap();
  }
  function applyToggles() {
    paper.classList.toggle('off', !ui.grid);
    mini.hidden = !ui.map;
    refreshCanvas();
  }
  const box = () => svg.getBoundingClientRect();
  const toWorld = e => {
    const r = box();
    return {x: (e.clientX - r.left - ui.x) / ui.k, y: (e.clientY - r.top - ui.y) / ui.k};
  };
  const center = () => {
    const r = box();
    return {x: (r.width / 2 - ui.x) / ui.k, y: (r.height / 2 - ui.y) / ui.k};
  };
  function zoom(f, at) {
    const r = box(), p = at || {x: r.width / 2, y: r.height / 2};
    const k = Math.min(4, Math.max(0.02, ui.k * f));
    ui.x = p.x - (p.x - ui.x) * k / ui.k;
    ui.y = p.y - (p.y - ui.y) * k / ui.k;
    ui.k = k;
    applyView();
  }
  function fit(ids) {
    const list = ids ? [...ids].filter(i => shown.nodes.has(i)) : [...shown.nodes.keys()];
    if (!list.length) return;
    const ps = list.map(i => node(i).position), r = box();
    const x0 = Math.min(...ps.map(p => p.x)) - 30, x1 = Math.max(...ps.map(p => p.x)) + W + 30;
    const y0 = Math.min(...ps.map(p => p.y)) - 45, y1 = Math.max(...ps.map(p => p.y)) + H + 30;
    ui.k = Math.min(1.5, Math.max(0.02, Math.min(r.width / (x1 - x0), r.height / (y1 - y0))));
    ui.x = r.width / 2 - (x0 + x1) / 2 * ui.k;
    ui.y = r.height / 2 - (y0 + y1) / 2 * ui.k;
    applyView();
  }
  let mapScale = null;
  function drawMap() {
    if (!ui.map || !shown.drawn) return;
    const c = mini.getContext('2d'), nodes = [...shown.drawn.nodes.values()];
    c.clearRect(0, 0, 200, 130);
    if (!nodes.length) return;
    const xs = nodes.map(n => n.position.x), ys = nodes.map(n => n.position.y);
    const x0 = Math.min(...xs), y0 = Math.min(...ys);
    const w = Math.max(...xs) + W - x0, hh = Math.max(...ys) + H - y0;
    const k = Math.min(188 / w, 118 / hh);
    mapScale = {k, x: 100 - (x0 + w / 2) * k, y: 65 - (y0 + hh / 2) * k};
    for (const n of nodes) {
      c.fillStyle = ui.sel.has(n.id) ? '#0969da' : X.nodeVisual(n, meta).line;
      c.fillRect(n.position.x * k + mapScale.x, n.position.y * k + mapScale.y,
        Math.max(2, W * k), Math.max(1.5, H * k));
    }
    const r = box();
    c.strokeStyle = '#0969da';
    c.lineWidth = 1.5;
    c.strokeRect(-ui.x / ui.k * k + mapScale.x, -ui.y / ui.k * k + mapScale.y,
      r.width / ui.k * k, r.height / ui.k * k);
  }
  function mapGo(e) {
    if (!mapScale || !(e.buttons & 1)) return;
    const r = mini.getBoundingClientRect(), b = box();
    ui.x = b.width / 2 - ((e.clientX - r.left) - mapScale.x) / mapScale.k * ui.k;
    ui.y = b.height / 2 - ((e.clientY - r.top) - mapScale.y) / mapScale.k * ui.k;
    applyView();
  }
  mini.addEventListener('pointerdown', mapGo);
  mini.addEventListener('pointermove', mapGo);

  // ------------------------------------------------------------------ mouse
  let drag = null;
  function hitOf(e) {
    let t = e.target;
    while (t && t !== svg) {
      if (t.nf) return t.nf;
      t = t.parentNode;
    }
    return {};
  }
  function select(ids, keep) {
    ui.sel = new Set([...(keep ? ui.sel : []), ...ids].filter(i => node(i)));
    ui.link = null;
    refreshSelected();
  }
  svg.addEventListener('pointerdown', e => {
    closeContext();
    svg.focus({preventScroll: true});
    const p = toWorld(e), hit = hitOf(e);
    if (e.button === 1 || (e.button === 0 && !hit.node && !hit.link && !hit.group
        && ui.tool !== 'multi' && !e.shiftKey)) {
      drag = {mode: 'pan', x: e.clientX - ui.x, y: e.clientY - ui.y, moved: false};
    } else if (e.button !== 0) return;
    else if (ui.tool === 'link' && hit.node) {
      if (!ui.from) ui.from = hit.node;
      else if (ui.from !== hit.node) {
        const a = ui.from;
        setTool('select');
        newLink(a, hit.node);
      }
      return;
    } else if (hit.node || hit.group) {
      const many = e.shiftKey || e.ctrlKey || e.metaKey || ui.tool === 'multi';
      if (hit.group) {
        select([...shown.drawn.nodes.values()].filter(n => n.group === hit.group).map(n => n.id));
      } else if (many) {
        if (ui.sel.has(hit.node)) ui.sel.delete(hit.node);
        else ui.sel.add(hit.node);
        ui.link = null;
        refreshSelected();
      } else if (!ui.sel.has(hit.node)) select([hit.node]);
      const start = {};
      for (const i of ui.sel) {
        if (shown.nodes.has(i) && !node(i).locked) start[i] = node(i).position;
      }
      drag = {mode: 'move', p, start, single: !many && hit.node, moved: false};
    } else if (hit.link) {
      ui.sel.clear();
      ui.link = hit.link;
      refreshSelected();
      return;
    } else drag = {mode: 'lasso', p, keep: e.shiftKey || e.ctrlKey ? [...ui.sel] : []};
    svg.setPointerCapture(e.pointerId);
  });
  svg.addEventListener('pointermove', e => {
    const p = ui.mouse = toWorld(e);
    if (ui.from) {
      const a = node(ui.from).position;
      rubber.setAttribute('d', `M${a.x + W / 2},${a.y + H / 2} L${p.x},${p.y}`);
    }
    if (!drag) return;
    if (drag.mode === 'pan') {
      ui.x = e.clientX - drag.x;
      ui.y = e.clientY - drag.y;
      drag.moved = true;
      applyView();
    } else if (drag.mode === 'move') {
      const dx = p.x - drag.p.x, dy = p.y - drag.p.y;
      if (!drag.moved && Math.hypot(dx, dy) * ui.k < 3) return;
      drag.moved = true;
      drag.next = {};
      for (const i of Object.keys(drag.start)) {
        drag.next[i] = snap({x: drag.start[i].x + dx, y: drag.start[i].y + dy});
      }
      if (!drag.frame) drag.frame = requestAnimationFrame(moveFrame);
    } else {
      const x = Math.min(p.x, drag.p.x), y = Math.min(p.y, drag.p.y);
      drag.rect = {x, y, w: Math.abs(p.x - drag.p.x), h: Math.abs(p.y - drag.p.y)};
      for (const [k, v] of [['x', x], ['y', y], ['width', drag.rect.w], ['height', drag.rect.h]]) {
        lasso.setAttribute(k, v);
      }
    }
  });
  function moveFrame() {
    if (!drag || drag.mode !== 'move') return;
    drag.frame = 0;
    drag.pos = drag.next;
    const redraw = new Set();
    for (const i of Object.keys(drag.pos)) {
      place(shown.nodes.get(i).g, drag.pos[i]);
      for (const lk of shown.of.get(i) || []) redraw.add(lk);
    }
    for (const lk of redraw) drawLink(shown.links.get(lk.id), lk);
  }
  function drop() {
    const d = drag;
    drag = null;
    lasso.setAttribute('width', 0);
    lasso.setAttribute('height', 0);
    if (!d) return;
    if (d.mode === 'move') {
      if (d.frame) cancelAnimationFrame(d.frame);
      if (d.moved && d.next && Object.keys(d.next).length) act(() => model.move(d.next));
      else if (d.moved) toast('Locked devices do not move.');
      else if (d.single && ui.sel.size > 1) select([d.single]);
    } else if (d.mode === 'lasso' && d.rect) {
      const r = d.rect, ids = [...shown.drawn.nodes.values()].filter(n => n.position.x < r.x + r.w
        && n.position.x + W > r.x && n.position.y < r.y + r.h && n.position.y + H > r.y)
        .map(n => n.id);
      select([...d.keep, ...ids]);
    } else if (d.mode !== 'move' && !d.moved && (ui.sel.size || ui.link)) select([]);
  }
  svg.addEventListener('pointerup', drop);
  svg.addEventListener('pointercancel', drop);
  svg.addEventListener('wheel', e => {
    e.preventDefault();
    const r = box();
    zoom(Math.exp(-e.deltaY * (e.deltaMode ? 0.05 : 0.0015)), {x: e.clientX - r.left,
      y: e.clientY - r.top});
  }, {passive: false});
  svg.addEventListener('dblclick', e => {
    const hit = hitOf(e);
    if (hit.node) {
      const i = right.querySelector('input[name=display_name]');
      if (i) i.focus();
    }
  });

  // ------------------------------------------------------------------ context menu
  let context = null;
  function closeContext() { if (context) { context.remove(); context = null; } }
  svg.addEventListener('contextmenu', e => {
    e.preventDefault();
    closeContext();
    const hit = hitOf(e), at = toWorld(e);
    let items;
    if (hit.node) {
      if (!ui.sel.has(hit.node)) select([hit.node]);
      const n = node(hit.node), same = (attr, v) => () => select([...model.merged().nodes
        .values()].filter(x => x[attr] === v).map(x => x.id));
      items = [['New link from here', () => { setTool('link'); ui.from = hit.node; }],
        ['Hide', hide], ['Isolate', isolate], ['Remove from workspace…', removeDialog],
        ['Exclude from export…', excludeDialog], ['Clear marks', restore], null,
        [`Select all ${F.categoryLabel(n.category, true)}`, same('category', n.category)],
        n.family && [`Select family ${n.family}`, same('family', n.family)],
        ['Select neighbors', () => select((shown.of.get(hit.node) || []).flatMap(l =>
          [l.a.device, l.b.device]), true)], null,
        ['Group…', groupDialog], [n.locked ? 'Unlock' : 'Lock', () => act(() =>
          model.lock(ui.sel, !n.locked))]];
    } else if (hit.link) {
      ui.sel.clear();
      ui.link = hit.link;
      refreshSelected();
      items = [['Remove link', removeDialog], ['Select both devices', () => {
        const l = model.merged().byLink.get(hit.link);
        select([l.a.device, l.b.device]);
      }]];
    } else {
      items = [['New device here…', () => newDevice(at)], ['Select all visible', selectAll],
        ['Fit to screen', () => fit()], ['Automatic layout', () => layout('automatic')]];
    }
    context = h('div', {id: 'context', role: 'menu'}, items.filter(i => i !== undefined && i !== ''
      && i !== false).map(i => (i === null ? h('hr') : h('button', {type: 'button', role:
      'menuitem', onclick: () => { closeContext(); i[1](); }}, i[0]))));
    document.body.append(context);
    const w = context.offsetWidth, hh = context.offsetHeight;
    context.style.left = Math.min(e.clientX, innerWidth - w - 6) + 'px';
    context.style.top = Math.min(e.clientY, innerHeight - hh - 6) + 'px';
  });
  document.addEventListener('pointerdown', e => {
    if (context && !context.contains(e.target)) closeContext();
    document.querySelectorAll('details.menu[open]').forEach(d => {
      if (!d.contains(e.target)) d.open = false;
    });
  });
  const selectAll = () => select([...shown.drawn.nodes.keys()]);
  function isolate() {
    if (!needSelection()) return;
    act(() => model.isolate(ui.sel), 'Only the selection is shown. Undo or "Restore all" goes back.');
    fit();
  }

  // ------------------------------------------------------------------ keyboard
  document.addEventListener('keydown', e => {
    if (document.querySelector('dialog[open]')) return;
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)
      && !['checkbox', 'color'].includes(e.target.type);
    const ctrl = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
    if (ctrl && k === 's') { e.preventDefault(); save(); return; }
    if (typing) return;
    const go = fn => { e.preventDefault(); fn(); };
    if (ctrl) {
      if (k === 'z' && !e.shiftKey) go(undo);
      else if (k === 'y' || k === 'z') go(redo);
      else if (k === 'a') go(selectAll);
      return;
    }
    const arrow = {arrowleft: [-1, 0], arrowright: [1, 0], arrowup: [0, -1], arrowdown: [0, 1]}[k];
    if (arrow && ui.sel.size && document.activeElement === svg) {
      go(() => {
        const pos = {}, st = ui.snap ? GRID : 1;
        for (const i of ui.sel) {
          const n = node(i);
          if (!n.locked) pos[i] = {x: n.position.x + arrow[0] * st, y: n.position.y + arrow[1] * st};
        }
        act(() => model.move(pos));
      });
      return;
    }
    const keys = {delete: removeDialog, backspace: removeDialog, h: hide, v: () => setTool('select'),
      m: () => setTool('multi'), n: () => newDevice(), l: startLink, g: groupDialog,
      f: () => fit(), '+': () => zoom(1.25), '=': () => zoom(1.25), '-': () => zoom(0.8),
      '?': shortcuts, escape: () => {
        closeContext();
        if (ui.tool === 'link') setTool('select');
        else select([]);
      }};
    if (keys[k] && !e.altKey) go(keys[k]);
  });

  // ------------------------------------------------------------------ left panel
  const sections = [];
  function section(title, open, render) {
    const body = h('div', {class: 'body'}), count = h('span', {class: 'count'});
    const d = h('details', {class: 'section', open}, h('summary', {}, h('span', {}, title), count),
      body);
    const sec = {title, d, body, count, render};
    d.addEventListener('toggle', () => { if (d.open) render(sec); });
    sections.push(sec);
    left.append(d);
    return sec;
  }
  const stat = h('div', {id: 'totals'});
  const lastingBox = h('input', {type: 'checkbox', id: 'lasting', onchange: e => {
    ui.lasting = e.target.checked;
  }});
  left.append(stat, h('div', {id: 'bulk'}, h('div', {class: 'grid3'},
    btn('Select all', 'Select every device of the workspace', () => select(model.activeIds())),
    btn('Deselect all', 'Clear the selection', () => select([])),
    btn('Invert', 'Invert the selection', () => select([...model.activeIds()].filter(i =>
      !ui.sel.has(i)))),
    btn('Show', 'Show the selected devices', show),
    btn('Hide', 'Hide the selected devices (H)', hide),
    btn('Isolate', 'Show only the selected devices', isolate),
    btn('Remove', 'Remove the selected devices from the workspace (Delete)', removeDialog),
    btn('Restore', 'Clear the hidden, removed and excluded marks of the selection', restore),
    btn('No export', 'Exclude the selected devices from exports', excludeDialog),
    btn('Restore all', 'Clear every hidden, removed and excluded mark and rule', () =>
      act(() => model.restore(null), 'Every device was restored.')),
    btn('Fit selected', 'Zoom to the selected devices', () => {
      if (needSelection()) fit(ui.sel);
    }), btn('Fit visible', 'Zoom to the visible devices', () => fit())),
  h('label', {class: 'check'}, lastingBox, h('span', {},
    'Hide also applies to later discoveries (rule)'))));

  // ---- inventory (virtual list)
  const ROW = 26;
  const inv = section('Inventory', true, refreshInventory);
  const search = h('input', {type: 'search', placeholder: 'Search name, IP, model, serial, site…',
    'aria-label': 'Search devices', oninput: e => { ui.query = e.target.value; refreshInventory(); },
    onkeydown: e => {
      if (e.key === 'Enter' && inv.list.length) {
        select(inv.list.length > 200 ? [inv.list[0].id] : inv.list.map(n => n.id));
        fit(ui.sel);
      }
    }});
  const spacer = h('div', {class: 'spacer'}), vlist = h('div', {class: 'vlist', tabindex: 0,
    onscroll: () => drawRows()}, spacer);
  inv.body.append(search, vlist);
  inv.list = [];
  function refreshInventory() {
    const q = ui.query.trim().toLowerCase().split(/\s+/).filter(Boolean), c = model.merged();
    inv.list = [...c.nodes.values()].filter(n => {
      if (c.states.get(n.id).removed) return false;
      if (!q.length) return true;
      const text = [n.id, n.hostname, n.display_name, n.management_ip, n.model, n.serial, n.site,
        n.role, n.family, n.vendor, F.categoryLabel(n.category), n.group,
        ...(n.addresses || [])].join(' ').toLowerCase();
      return q.every(w => text.includes(w));
    }).sort((a, b) => (X.label(a).toLowerCase() < X.label(b).toLowerCase() ? -1 : 1));
    inv.count.textContent = inv.list.length;
    spacer.style.height = inv.list.length * ROW + 'px';
    drawRows();
  }
  function drawRows() {
    const from = Math.max(0, Math.floor(vlist.scrollTop / ROW) - 4), vis = model.visibleIds();
    const rows = inv.list.slice(from, from + Math.ceil(vlist.clientHeight / ROW) + 8);
    spacer.replaceChildren(...rows.map((n, i) => {
      const r = h('div', {class: 'row' + (ui.sel.has(n.id) ? ' sel' : '') + (vis.has(n.id) ? ''
        : ' dim'), title: `${X.label(n)}\n${F.categoryLabel(n.category)}\n${n.management_ip || ''}`,
      onclick: e => {
        const many = e.shiftKey || e.ctrlKey || e.metaKey;
        if (many && ui.sel.has(n.id)) { ui.sel.delete(n.id); refreshSelected(); }
        else select([n.id], many);
      }, ondblclick: () => fit([n.id])}, h('span', {class: 'grow'}, X.label(n)),
      h('span', {class: 'cat'}, F.categoryLabel(n.category)));
      r.style.top = (from + i) * ROW + 'px';
      return r;
    }));
  }

  // ---- facets (categories, families, vendors, ...)
  const cols = [['Tot', 'Total'], ['Vis', 'Visible'], ['Hid', 'Hidden'], ['Sel', 'Selected'],
    ['Col', 'Collected'], ['Unv', 'Unverified']];
  function tally(nodes) {
    const vis = model.visibleIds();
    const v = nodes.filter(n => vis.has(n.id)).length;
    const picked = nodes.filter(n => ui.sel.has(n.id)).length;
    const got = nodes.filter(n => n.reachability === 'COLLECTED').length;
    return [nodes.length, v, nodes.length - v, picked, got, nodes.length - got];
  }
  function facetRow(label, nodes, cls, twist) {
    const t = tally(nodes), cb = h('input', {type: 'checkbox', 'aria-label': `Select ${label}`,
      checked: t[3] === t[0], indeterminate: t[3] > 0 && t[3] < t[0], onchange: e => {
        for (const n of nodes) {
          if (e.target.checked) ui.sel.add(n.id);
          else ui.sel.delete(n.id);
        }
        ui.link = null;
        refreshSelected();
      }});
    return h('tr', {class: cls}, h('td', {class: 'name', title: label}, twist, h('label', {}, cb,
      h('span', {}, label))), t.map(v => h('td', {}, v)));
  }
  const head = () => h('tr', {}, h('th', {}), cols.map(([t, tip]) => h('th', {title: tip}, t)));
  const active = () => {
    const c = model.merged();
    return [...c.nodes.values()].filter(n => !c.states.get(n.id).removed);
  };
  function groupBy(list, attr) {
    const m = new Map();
    for (const n of list) {
      const k = n[attr] === null || n[attr] === undefined || n[attr] === '' ? '' : String(n[attr]);
      if (!m.has(k)) m.set(k, []);
      m.get(k).push(n);
    }
    return m;
  }
  const facet = (title, attr, open, name) => section(title, open, sec => {
    const m = groupBy(active(), attr);
    if (attr === 'group' || attr === 'site') m.delete('');
    const keys = [...m.keys()].sort(attr === 'discovery_depth' ? (a, b) => a - b
      : (a, b) => m.get(b).length - m.get(a).length || (a < b ? -1 : 1));
    sec.count.textContent = keys.length || '';
    sec.body.replaceChildren(keys.length ? h('table', {class: 'facet'}, head(), keys.map(k =>
      facetRow(name ? name(k) : k || 'not known', m.get(k)))) : h('p', {class: 'hint'}, 'None.'));
  });
  facet('Categories', 'category', true, k => F.categoryLabel(k, true));
  const openVendors = new Set();
  section('Families', false, sec => {
    const vendors = groupBy(active(), 'vendor'), rows = [];
    for (const v of [...vendors.keys()].sort((a, b) => vendors.get(b).length
      - vendors.get(a).length)) {
      const list = vendors.get(v), open = openVendors.has(v);
      rows.push(facetRow(v || 'Unknown vendor', list, 'vendor', btn(open ? '▾' : '▸', open
        ? 'Collapse' : 'Expand', () => {
        if (open) openVendors.delete(v);
        else openVendors.add(v);
        sec.render(sec);
      }, 'twist')));
      if (open) {
        const fams = groupBy(list, 'family');
        for (const f of [...fams.keys()].sort()) {
          rows.push(facetRow(f || 'Other models', fams.get(f), 'child'));
        }
      }
    }
    sec.body.replaceChildren(h('table', {class: 'facet'}, head(), rows));
  });
  facet('Vendors', 'vendor');
  facet('Roles', 'role');
  facet('Models', 'model');
  facet('Operating systems', 'os');
  facet('Sites', 'site');
  facet('Groups', 'group');
  facet('Discovery status', 'discovery_status');
  facet('Access status', 'access_status');
  facet('Collection status', 'collection_status');
  facet('Validation status', 'validation_status');
  facet('Source', 'provenance');
  facet('Discovery depth', 'discovery_depth', false, k => (k === '' ? 'not reached'
    : k === '0' ? 'seed device' : plural(Number(k), 'hop')));

  // ---- combined conditions
  section('Select by conditions', false, sec => {
    if (!ui.conds.length) ui.conds.push({f: 'hostname', v: ''});
    const names = {id: 'Device ID', os: 'OS', type: 'Device type', source: 'Source',
      subnet: 'Subnet (CIDR)', hostname: 'Hostname (* and ?)', depth: 'Discovery depth'};
    const build = () => {
      const c = {};
      for (const {f, v} of ui.conds) {
        const vals = v.split(',').map(x => x.trim()).filter(Boolean);
        if (vals.length) c[f] = [...(c[f] || []), ...vals];
      }
      if (!Object.keys(c).length) throw new C.EditorError('Type at least one value.');
      return F.checkConditions(c, 'conditions');
    };
    sec.body.replaceChildren(h('p', {class: 'hint'}, 'Every line must match; several values '
      + 'separated by commas are alternatives.'), ui.conds.map((c, i) => h('div', {class: 'cond'},
      (() => {
        const e = h('select', {'aria-label': 'Field', onchange: x => { c.f = x.target.value; }},
          Object.keys(meta.fields).map(f => h('option', {value: f}, names[f] || f[0].toUpperCase()
            + f.slice(1))));
        e.value = c.f;
        return e;
      })(), h('input', {value: c.v, 'aria-label': 'Values', oninput: x => { c.v = x.target.value; }}),
      btn('×', 'Delete this line', () => { ui.conds.splice(i, 1); sec.render(sec); }))),
    h('div', {class: 'grid3'}, btn('Add line', 'Add a condition', () => {
      ui.conds.push({f: 'category', v: ''});
      sec.render(sec);
    }), btn('Select', 'Select the devices that match', () => act(() => {
      const c = build();
      select(active().filter(n => F.matches(n, c)).map(n => n.id));
    }, () => `${plural(ui.sel.size, 'device')} selected.`)), btn('Save as view',
      'Save a view with only these devices', () => act(() => saveViewDialog({include: build()})))));
  });

  // ---- views, hidden, removed, rules
  const viewLabel = v => (Object.hasOwn(meta.presets, v) ? meta.presets[v].label : v);
  section('Views', false, sec => {
    const row = (v, own) => h('div', {class: 'item' + (v === model.data.active_view ? ' on' : '')},
      h('button', {type: 'button', class: 'plain grow', onclick: () => {
        act(() => model.useView(v));
        fit();
      }}, viewLabel(v)), own && btn('Delete', `Delete the view ${v}`, () =>
        act(() => model.deleteView(v))));
    sec.body.replaceChildren(...Object.keys(meta.presets).map(v => row(v)),
      ...Object.keys(model.data.views).map(v => row(v, true)),
      btn('Save the selection as a view', 'A view with the categories, families, vendors or roles '
        + 'selected', () => {
        const cond = ui.sel.size && model.describe(ui.sel);
        if (cond) saveViewDialog({include: cond});
        else toast('Select whole categories, families, vendors or roles first.', true);
      }));
  });
  function listSection(title, ids, action, text) {
    const sec = section(title, false, () => {
      const list = ids(), by = groupBy(list, 'category');
      sec.body.replaceChildren(...(list.length ? [...by.keys()].sort().map(c => h('details',
        {class: 'sub'}, h('summary', {}, h('span', {}, `${F.categoryLabel(c, true)} (${
          by.get(c).length})`), btn(text, `${text} these devices`, e => {
          e.preventDefault();
          action(by.get(c).map(n => n.id));
        })), by.get(c).slice(0, 300).map(n => h('div', {class: 'item'}, h('span', {class: 'grow'},
        X.label(n)), btn(text, `${text} ${X.label(n)}`, () => action([n.id])))),
        by.get(c).length > 300 && h('p', {class: 'hint'}, `and ${by.get(c).length - 300} more`)))
        : [h('p', {class: 'hint'}, 'None.')]), ...(sec.extra ? sec.extra() : []));
    });
    sec.ids = ids;
    return sec;
  }
  const inState = f => () => {
    const c = model.merged();
    return [...c.nodes.values()].filter(n => f(c.states.get(n.id), n))
      .sort((a, b) => (a.id < b.id ? -1 : 1));
  };
  const lists = [listSection('Hidden devices', inState((t, n) => !t.removed
    && !model.visibleIds().has(n.id)), ids => {
    act(() => model.restore(ids, ['hide']));
    const out = ids.filter(i => !model.visibleIds().has(i)).length;
    if (out) toast(`${plural(out, 'device')} outside the view "${viewLabel(model.data.active_view)}": `
      + 'choose the view Complete Network to see every device.', true);
  }, 'Show'), listSection('Removed devices', inState(t => t.removed), ids =>
    act(() => model.restore(ids, ['remove'])), 'Restore'), listSection('Excluded from export',
    inState(t => t.excluded.length > 0), ids => act(() => model.restore(ids, ['exclude'])),
    'Include')];
  lists[1].extra = () => model.merged().links.filter(l => model.linkMark(l, 'removed')).map(l =>
    h('div', {class: 'item'}, h('span', {class: 'grow'}, `Link ${l.a.device} - ${l.b.device}`),
      btn('Restore', 'Restore this link', () => act(() => model.markLink(l.id, false)))));
  section('Rules', false, sec => {
    sec.body.replaceChildren(h('p', {class: 'hint'}, 'Rules also apply to devices found by later '
      + 'discoveries.'), ...model.data.policies.map((p, i) => h('div', {class: 'item'},
      h('span', {class: 'grow'}, `${p.action} ${condText(p.conditions)}${p.formats
        ? ` (${p.formats.join(', ')})` : ''}`), btn('Delete', 'Delete this rule', () =>
        act(() => model.dropPolicy(i))))));
  });

  // ------------------------------------------------------------------ right panel
  const LINK_ROWS = [['Speed (Mb/s)', 'speed_mbps', 'number'], ['Duplex', 'duplex'],
    ['MTU', 'mtu', 'number'], ['Port-channel', 'port_channel'],
    ['Native VLAN', 'native_vlan', 'number'], ['Allowed VLANs', 'allowed_vlans']];
  const facts = rows => h('dl', {}, rows.filter(r => r[1] !== null && r[1] !== undefined
    && r[1] !== '').flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, String(v))]));
  function editRow(label, name, value, opts, orig, edited, onset, onreset) {
    const f = field(label, name, Object.assign({value}, opts));
    f.input.addEventListener('change', () => {
      const v = f.input.value.trim();
      act(() => onset(name, v === '' ? null : v));
    });
    if (edited) {
      f.row.classList.add('edited');
      f.row.append(h('small', {}, `evidence: ${orig === null || orig === undefined || orig === ''
        ? 'none' : orig} `, h('button', {type: 'button', class: 'plain', onclick: e => {
        e.preventDefault();
        onreset(name);
      }}, 'reset')));
    }
    return f.row;
  }
  function refreshRight() {
    const ids = selected();
    if (ui.link && !ids.length && model.merged().byLink.has(ui.link)) linkPanel();
    else if (ids.length === 1 && node(ids[0])) devicePanel(node(ids[0]));
    else if (ids.length > 1) bulkPanel(ids);
    else {
      const c = model.counts();
      right.replaceChildren(h('h2', {}, model.data.title), facts([['Topology ID',
        model.original.topology_id], ['Evidence collected', model.original.collected_at],
      ['Devices', c.total_devices], ['Links', c.total_links], ['Layout', layoutNames[
        model.data.layout] || model.data.layout], ['View', viewLabel(model.data.active_view)],
      ['Changes in the history', model.data.history.length]]), h('p', {class: 'hint'},
        'Click a device or a link to see and edit its properties. Shift+drag draws a selection '
        + 'rectangle.'), legend());
    }
  }
  function legend() {
    const line = (cls, color, text) => {
      const g = s('svg', {width: 44, height: 12, class: 'sample'});
      s('path', {d: 'M2 6h40', stroke: color, 'stroke-width': 2.5, 'stroke-dasharray': cls}, g);
      return h('div', {class: 'legend'}, g, text);
    };
    const c = meta.status_color;
    return h('div', {}, h('h3', {}, 'Legend'), line(null, c.PASS, 'Both ends validated'),
      line(null, c.default, 'Discovered link'), line(null, c.FAIL, 'Failed, down or conflicting'),
      line('6 4', c.UNVERIFIED, 'Inferred or unverified'),
      line(null, meta.manual_color, 'Manual link (not verified)'),
      h('p', {class: 'hint'}, 'Dashed device: seen, not collected. Dotted device: manual.'));
  }
  function devicePanel(n) {
    const manual = n.provenance === 'MANUAL', orig = model.original.nodes.find(o => o.id === n.id);
    const over = manual ? {} : (model.data.devices[n.id] || {}).set || {};
    const set = (k, v) => model.setDevices([n.id], {[k]: v});
    const reset = k => act(() => model.resetFields(n.id, [k]));
    const row = (label, name, opts) => editRow(label, name, n[name], opts, orig && orig[name],
      name in over, set, reset);
    const st = model.merged().states.get(n.id), pos = n.position;
    const xy = k => {
      const f = field(k.toUpperCase(), 'pos-' + k, {type: 'number', value: Math.round(pos[k])});
      f.input.addEventListener('change', () => act(() => model.move({[n.id]:
        Object.assign({x: pos.x, y: pos.y}, {[k]: Number(f.input.value)})})));
      return f.row;
    };
    const ifs = Object.keys(n.interfaces || {}).sort((a, b) => a.localeCompare(b, 'en',
      {numeric: true}));
    right.replaceChildren(h('h2', {}, X.label(n)), h('p', {class: 'tags'}, h('span', {class:
      'tag' + (manual ? ' manual' : '')}, manual ? 'Manual documentation' : n.reachability),
    st.removed && h('span', {class: 'tag bad'}, 'Removed'), st.hidden && h('span', {class: 'tag'},
      'Hidden'), st.excluded.length > 0 && h('span', {class: 'tag'}, 'Not exported'),
    n.locked && h('span', {class: 'tag'}, 'Locked')),
    row('Display name', 'display_name'), row('Hostname', 'hostname'),
    row('Category', 'category', {options: categoryOptions()}), row('Family', 'family'),
    row('Vendor', 'vendor'), row('Model', 'model'), row('Role', 'role', {options: roleOptions()}),
    row('Management IP', 'management_ip'), row('Operating system', 'os'),
    row('OS version', 'os_version'), row('Serial number', 'serial'), row('Site', 'site'),
    row('Group', 'group'), row('Notes', 'notes', {area: true}),
    row('Icon', 'icon', {options: [['', 'By category'], ...meta.icons.map(i => [i, i])]}),
    colorRow(n.color, v => set('color', v)),
    h('div', {class: 'pair'}, xy('x'), xy('y')),
    h('h3', {}, 'Status'), facts([['Identity', n.identity_status], ['Discovery',
      n.discovery_status], ['Access', n.access_status], ['Reason', n.access_reason],
    ['Collection', n.collection_status], ['Validation', n.validation_status],
    ['Operational', n.operational_status], ['Confidence', n.confidence],
    ['Hops from the seed', n.discovery_depth], ['First seen', n.first_seen],
    ['Last seen', n.last_seen]]),
    more('Evidence', [['Classified by', `${n.classification_source} (${
      n.classification_confidence})`], ...(n.classification_evidence || []).map(t => ['Category', t]),
    ...(n.role_evidence || []).map(t => ['Role', t]), ...(n.evidence || []).map(t =>
      ['Source', t])]),
    ifs.length > 0 && h('details', {class: 'section'}, h('summary', {}, h('span', {},
      'Interfaces'), h('span', {class: 'count'}, ifs.length)), h('table', {class: 'ifs'},
      h('tr', {}, ['Interface', 'State', 'Mode', 'VLAN', 'Description'].map(t => h('th', {}, t))),
      ifs.map(i => {
        const d = n.interfaces[i];
        return h('tr', {}, [X.shortIf(i, meta), d.oper_status, d.mode, d.access_vlan
          || d.native_vlan, d.description].map(v => h('td', {}, v === null || v === undefined ? ''
          : String(v))));
      }))));
  }
  const more = (title, rows) => h('details', {class: 'section'}, h('summary', {}, h('span', {},
    title)), facts(rows));
  function colorRow(value, onset) {
    const f = field('Color', 'color', {type: 'color', value: value || '#64748b'});
    f.input.addEventListener('change', () => act(() => onset(f.input.value)));
    if (value) {
      f.row.append(h('small', {}, h('button', {type: 'button', class: 'plain', onclick: e => {
        e.preventDefault();
        act(() => onset(null));
      }}, 'use the default color')));
    }
    return f.row;
  }
  function linkPanel() {
    const lk = model.merged().byLink.get(ui.link), manual = lk.provenance === 'MANUAL';
    const orig = model.original.links.find(l => l.id === lk.id);
    const over = manual ? {} : (model.data.links[lk.id] || {}).set || {};
    const set = (k, v) => model.setLink(lk.id, {[k]: v});
    const reset = k => act(() => model.tx('reset properties', d => {
      delete d.links[lk.id].set[k];
      if (!Object.keys(d.links[lk.id].set).length) delete d.links[lk.id].set;
      if (!Object.keys(d.links[lk.id]).length) delete d.links[lk.id];
    }));
    const val = (l, k) => (k === 'a_interface' ? l.a.interface : k === 'b_interface'
      ? l.b.interface : LINK_ROWS.some(r => r[1] === k) ? (l.a[k] === null || l.a[k] === undefined
        ? l.b[k] : l.a[k]) : l[k]);
    const row = (label, k, opts) => editRow(label, k, val(lk, k), opts, orig && val(orig, k),
      k in over, set, reset);
    right.replaceChildren(h('h2', {}, `${X.label(node(lk.a.device))} to ${
      X.label(node(lk.b.device))}`), h('p', {class: 'tags'}, h('span', {class: 'tag' + (manual
      ? ' manual' : '')}, manual ? 'Manual documentation' : lk.status), h('span', {class: 'tag'},
      lk.kind), lk.validation && h('span', {class: 'tag'}, lk.validation)),
    facts([['Source device', lk.a.device], ['Destination device', lk.b.device]]),
    row('Source interface', 'a_interface'), row('Destination interface', 'b_interface'),
    row('Link type', 'link_type', {options: typeOptions([['', 'As discovered']])}),
    ...LINK_ROWS.map(([l, k, type]) => row(l, k, {type})), row('Label', 'label'),
    row('Notes', 'comment', {area: true}), colorRow(lk.color, v => set('color', v)),
    h('h3', {}, 'Status'), facts([['Certainty', manual ? 'Documented by you, not verified'
      : lk.status], ['Validation', lk.validation || 'not validated'], ['Operational status',
      `${lk.a.oper_status || 'unknown'} / ${lk.b.oper_status || 'unknown'}`],
    ['Protocols', (lk.protocols || []).join(', ')], ['Reported by',
      (lk.reported_by || []).join(', ')], ['Discovery', lk.discovery_status]]),
    more('Evidence', [...(lk.evidence || []).map(t => ['Source', t]), ...(lk.notes || []).map(t =>
      ['Remark', t]), ...((model.original.assurance || {}).checks || []).filter(c =>
      c.link === lk.id).map(c => [c.status, c.message])]),
    btn('Remove link', 'Remove this link from the workspace', removeDialog, 'danger'));
  }
  function bulkPanel(ids) {
    const list = ids.map(node).filter(Boolean), keep = [['\u0000', 'Keep the current values']];
    const change = (label, name, opts) => {
      const values = new Set(list.map(n => n[name] || ''));
      const o = Object.assign({}, opts);
      if (o.options) o.value = values.size === 1 ? [...values][0] : '\u0000';
      else if (values.size === 1) o.value = [...values][0];
      else o.placeholder = 'different values';
      const f = field(label, 'bulk-' + name, o);
      f.input.addEventListener('change', () => {
        const v = f.input.value.trim();
        if (v !== '\u0000') act(() => model.setDevices(ids, {[name]: v || null}));
      });
      return f.row;
    };
    const by = groupBy(list, 'category');
    right.replaceChildren(h('h2', {}, `${plural(ids.length, 'device')} selected`),
      facts([...by.keys()].map(c => [F.categoryLabel(c, true), by.get(c).length])),
      h('h3', {}, 'Change every selected device'),
      change('Category', 'category', {options: categoryOptions(keep)}),
      change('Role', 'role', {options: roleOptions(keep)}), change('Site', 'site'),
      change('Group', 'group'), change('Icon', 'icon', {options: [...keep, ['', 'By category'],
        ...meta.icons.map(i => [i, i])]}),
      colorRow(null, v => model.setDevices(ids, {color: v})),
      h('div', {class: 'grid3'}, btn('Hide', 'Hide the selection', hide),
        btn('Isolate', 'Show only the selection', isolate),
        btn('Remove', 'Remove the selection', removeDialog),
        btn('Exclude', 'Exclude from export', excludeDialog),
        btn('Export', 'Export the selection', exportDialog),
        btn('Fit', 'Zoom to the selection', () => fit(ui.sel)),
        btn('Layout', 'Automatic layout of the selection', () => layout('automatic')),
        btn('Lock', 'Lock positions', () => act(() => model.lock(ui.sel, true))),
        btn('Unlock', 'Unlock positions', () => act(() => model.lock(ui.sel, false)))));
  }

  // ------------------------------------------------------------------ refresh
  function refreshStatus() {
    const c = model.counts(), t = (k, v, cls) => h('span', {class: cls}, k + ' ', h('b', {}, v));
    status.replaceChildren(t('Devices', c.total_devices), t('Visible', c.visible_devices),
      t('Hidden', c.hidden_devices), t('Removed', c.removed_devices), t('Links', c.total_links),
      t('Visible links', shown.drawn ? shown.drawn.links.length : c.visible_links),
      t('Selected', ui.sel.size), t('Manual devices', c.manual_devices),
      t('Manual links', c.manual_links), t('Collected', c.collected_devices),
      t('Unverified', c.unverified_devices), h('span', {class: 'grow'}),
      model.unsaved ? t('Unsaved changes', model.unsaved, 'warn') : h('span', {}, 'Saved'),
      h('span', {}, `netfish ${meta.version}`));
    stat.replaceChildren(...[['Total', c.total_devices], ['Visible', c.visible_devices],
      ['Hidden', c.hidden_devices], ['Removed', c.removed_devices]].map(([k, v]) =>
      h('div', {}, h('b', {}, v), h('span', {}, k))));
  }
  function refreshPanels() {
    refreshInventory();
    for (const x of sections) if (x !== inv && x.d.open) x.render(x);
    for (const x of lists) x.count.textContent = x.ids().length || '';
    sections[sections.length - 1].count.textContent = model.data.policies.length || '';
  }
  function refreshSelected() { // the selection changed, the model did not
    refreshSelection();
    drawRows();
    for (const x of sections) if (x.d.open && x.body.querySelector('table.facet')) x.render(x);
    refreshRight();
    refreshStatus();
    drawMap();
  }
  function refresh() {
    const c = model.merged();
    ui.sel = new Set(selected().filter(i => c.nodes.has(i)));
    if (ui.link && !c.byLink.has(ui.link)) ui.link = null;
    refreshCanvas();
    refreshStatus();
    refreshPanels();
    refreshRight();
    undoB.disabled = !model.undoStack.length;
    redoB.disabled = !model.redoStack.length;
    document.getElementById('title').textContent = model.data.title;
    viewSel.replaceChildren(...[...Object.keys(meta.presets), ...Object.keys(model.data.views)]
      .map(v => h('option', {value: v}, viewLabel(v))));
    viewSel.value = model.data.active_view;
    layerSel.value = model.data.layer;
  }
  window.addEventListener('beforeunload', e => { if (model.unsaved) e.preventDefault(); });
  window.addEventListener('resize', () => { drawMap(); drawRows(); });
  document.addEventListener('dragover', e => e.preventDefault());
  document.addEventListener('drop', e => {
    e.preventDefault();
    const f = e.dataTransfer && e.dataTransfer.files[0];
    if (f) load(f);
  });

  model.checksum(); // of the evidence, before any edit
  applyToggles();
  refresh();
  fit();
  window.netfishEditor = {model, ui, fit, refresh, select}; // for the browser tests
})();
