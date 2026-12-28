/* netfish topology editor - model (0.3.3).
 *
 * No DOM here: this file also runs in Node, where the tests compare it with the Python
 * implementation (topology/workspace.py, topology/filters.py). The original topology is
 * never modified: every edit goes to the workspace document. The constants (presets,
 * categories, styles, link types) come from Python in `meta`, so both sides share them.
 */
(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.NFCore = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  const SECTIONS = ['devices', 'links', 'manual_devices', 'manual_links', 'groups', 'policies',
    'views', 'positions', 'preferences'];
  const SCALARS = ['active_view', 'title', 'layout', 'layer'];
  const MARK = {hide: 'hidden', remove: 'removed', exclude: 'excluded'};
  const NUMERIC = ['speed_mbps', 'mtu', 'native_vlan'];
  const KINDS = {devices: 'device', manual_devices: 'device', links: 'link',
    manual_links: 'link', positions: 'position', groups: 'group', views: 'view',
    policies: 'policy', preferences: 'preference'};
  const MAX_HISTORY = 5000, MAX_TEXT = 4000;
  const W = 150, H = 62, DX = 210, DY = 170, WRAP = 24;

  class EditorError extends Error {}
  const dict = () => Object.create(null);
  /* Deep copy. Objects have no prototype, so a device called "__proto__" is only a key. */
  function clone(v) {
    if (Array.isArray(v)) return v.map(clone);
    if (v && typeof v === 'object') {
      const o = dict();
      for (const k of Object.keys(v)) o[k] = clone(v[k]);
      return o;
    }
    return v;
  }
  function canonical(v) {
    if (Array.isArray(v)) return '[' + v.map(canonical).join(',') + ']';
    if (v && typeof v === 'object') {
      return '{' + Object.keys(v).sort().map(k => JSON.stringify(k) + ':' + canonical(v[k]))
        .join(',') + '}';
    }
    return v === undefined ? 'null' : JSON.stringify(v);
  }
  const equal = (a, b) => canonical(a) === canonical(b);

  function sha256(text) {
    const K = [], H0 = [];
    let n = 2;
    while (K.length < 64) {
      let prime = true;
      for (let i = 2; i * i <= n; i++) if (n % i === 0) { prime = false; break; }
      if (prime) {
        const frac = x => ((x - Math.floor(x)) * 4294967296) | 0;
        if (H0.length < 8) H0.push(frac(Math.sqrt(n)));
        K.push(frac(Math.cbrt(n)));
      }
      n++;
    }
    const src = new TextEncoder().encode(text);
    const len = ((src.length + 9 + 63) >> 6) << 6;
    const buf = new Uint8Array(len);
    buf.set(src);
    buf[src.length] = 0x80;
    const view = new DataView(buf.buffer);
    view.setUint32(len - 8, Math.floor(src.length / 536870912));
    view.setUint32(len - 4, (src.length << 3) >>> 0);
    const w = new Int32Array(64), h = Int32Array.from(H0);
    const rr = (x, k) => (x >>> k) | (x << (32 - k));
    for (let off = 0; off < len; off += 64) {
      for (let i = 0; i < 16; i++) w[i] = view.getInt32(off + i * 4);
      for (let i = 16; i < 64; i++) {
        const a = w[i - 15], b = w[i - 2];
        w[i] = (w[i - 16] + (rr(a, 7) ^ rr(a, 18) ^ (a >>> 3)) + w[i - 7]
          + (rr(b, 17) ^ rr(b, 19) ^ (b >>> 10))) | 0;
      }
      let [a, b, c, d, e, f, g, x] = h;
      for (let i = 0; i < 64; i++) {
        const t1 = (x + (rr(e, 6) ^ rr(e, 11) ^ rr(e, 25)) + ((e & f) ^ (~e & g)) + K[i]
          + w[i]) | 0;
        const t2 = ((rr(a, 2) ^ rr(a, 13) ^ rr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        x = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      [a, b, c, d, e, f, g, x].forEach((v, i) => { h[i] = (h[i] + v) | 0; });
    }
    return Array.from(h, v => (v >>> 0).toString(16).padStart(8, '0')).join('');
  }
  const checksum = doc => sha256(canonical(doc));

  // ------------------------------------------------------------------ filters
  const slug = t => String(t === null || t === undefined ? '' : t).toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  function glob(text, pattern) {
    const rx = pattern.toLowerCase().replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*')
      .replace(/\?/g, '.');
    return new RegExp('^(?:' + rx + ')$', 's').test(String(text).toLowerCase());
  }
  function ipBits(text) { // -> [version, BigInt] or null
    let t = String(text);
    if (/^\d{1,3}(\.\d{1,3}){3}$/.test(t)) {
      const p = t.split('.').map(Number);
      return p.some(x => x > 255) ? null
        : [4, p.reduce((a, x) => (a << 8n) | BigInt(x), 0n)];
    }
    if (!/^[0-9a-f:.]+$/i.test(t) || !t.includes(':')) return null;
    const v4 = t.match(/(\d+\.\d+\.\d+\.\d+)$/);
    if (v4) {
      const b = ipBits(v4[1]);
      if (!b) return null;
      t = t.slice(0, -v4[1].length) + (b[1] >> 16n).toString(16) + ':'
        + (b[1] & 65535n).toString(16);
    }
    const halves = t.split('::');
    if (halves.length > 2) return null;
    const left = halves[0] ? halves[0].split(':') : [];
    const right = halves.length > 1 && halves[1] ? halves[1].split(':') : [];
    const fill = 8 - left.length - right.length;
    if (halves.length === 1 ? fill !== 0 : fill < 1) return null;
    const all = [...left, ...Array(halves.length > 1 ? fill : 0).fill('0'), ...right];
    if (all.some(x => !/^[0-9a-f]{1,4}$/i.test(x))) return null;
    return [6, all.reduce((a, x) => (a << 16n) | BigInt(parseInt(x, 16)), 0n)];
  }
  function inSubnet(address, cidr) {
    const [net, len] = String(cidr).split('/');
    const a = ipBits(address), n = ipBits(net);
    if (!a || !n || a[0] !== n[0]) return false;
    const size = a[0] === 4 ? 32 : 128, bits = len === undefined ? size : Number(len);
    if (!(bits >= 0 && bits <= size)) return false;
    const shift = BigInt(size - bits);
    return (a[1] >> shift) === (n[1] >> shift);
  }

  class Filters {
    constructor(meta) { this.meta = meta; }
    category(text) {
      const s = slug(text), m = this.meta;
      if (Object.hasOwn(m.categories, s)) return s;
      if (Object.hasOwn(m.category_aliases, s)) return m.category_aliases[s];
      for (const key of Object.keys(m.categories)) {
        if (m.categories[key].some(x => slug(x) === s)) return key;
      }
      return s || 'unknown';
    }
    categoryLabel(cat, plural) {
      const known = Object.hasOwn(this.meta.categories, cat || 'unknown')
        ? this.meta.categories[cat || 'unknown'] : null;
      return known ? known[plural ? 1 : 0]
        : String(cat).replace(/-/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
    }
    field(node, name, wanted) {
      const value = node[this.meta.fields[name]], text = String(wanted);
      const has = value !== null && value !== undefined && value !== '';
      if (name === 'id') return String(value) === text;
      if (name === 'hostname') {
        return [node.id, node.hostname, node.display_name].some(v => v && glob(v, text));
      }
      if (name === 'subnet') return has && inSubnet(value, text);
      if (name === 'category') return this.category(value) === this.category(text);
      if (name === 'depth') return has && String(value) === text;
      if (name === 'family' || name === 'model') {
        if (has && /[*?]/.test(text)) return glob(value, text);
        const have = slug(value) || 'unknown', want = slug(text);
        return have === want || have.startsWith(want + '-');
      }
      return (slug(value) || 'unknown') === slug(text);
    }
    matches(node, cond) {
      const fields = Object.keys(cond || {});
      return fields.length > 0
        && fields.every(f => cond[f].some(v => this.field(node, f, v)));
    }
    excludedBy(node, cond) {
      return Object.keys(cond || {}).some(f => cond[f].some(v => this.field(node, f, v)));
    }
    viewIds(nodes, links, view) {
      const inc = view.include, exc = view.exclude;
      let keep = new Set();
      for (const n of nodes.values()) {
        if (!inc || !Object.keys(inc).length || this.matches(n, inc)) keep.add(n.id);
      }
      if (view.neighbors) {
        const core = new Set(keep);
        for (const lk of links) {
          if (core.has(lk.a.device) || core.has(lk.b.device)) {
            keep.add(lk.a.device);
            keep.add(lk.b.device);
          }
        }
      }
      if (exc && Object.keys(exc).length) {
        keep = new Set([...keep].filter(i => !this.excludedBy(nodes.get(i), exc)));
      }
      return keep;
    }
    checkConditions(cond, where) {
      if (!cond || typeof cond !== 'object' || Array.isArray(cond)) {
        throw new EditorError(where + ': expected fields and values');
      }
      const out = dict();
      for (const k of Object.keys(cond)) {
        if (!Object.hasOwn(this.meta.fields, k)) {
          throw new EditorError(`${where}: unknown field "${k}"`);
        }
        const v = Array.isArray(cond[k]) ? cond[k] : [cond[k]];
        if (!v.every(x => typeof x === 'string' || typeof x === 'number')) {
          throw new EditorError(`${where}.${k}: values must be text or numbers`);
        }
        if (v.length) out[k] = v.slice();
      }
      return out;
    }
  }

  // ------------------------------------------------------------------ model
  class Model {
    constructor(original, workspace, meta) {
      this.meta = meta;
      this.filters = new Filters(meta);
      this.setOriginal(original);
      this.data = this.validate(workspace);
      this.undoStack = [];
      this.redoStack = [];
      this.cache = null;
      this.unsaved = 0;
    }

    setOriginal(original) {
      if (!original || original.schema !== this.meta.topology_schema
          || !Array.isArray(original.nodes) || !Array.isArray(original.links)) {
        throw new EditorError('not a netfish topology document');
      }
      this.original = original; // never modified
      this.originalSum = null;
    }

    checksum() {
      if (!this.originalSum) this.originalSum = checksum(this.original);
      return this.originalSum;
    }

    // -------------------------------------------------------------- validation
    validate(data) {
      const bad = m => { throw new EditorError(m); };
      if (!data || typeof data !== 'object' || data.schema !== this.meta.workspace_schema) {
        bad('This file is not a netfish workspace.');
      }
      if (!(data.schema_version >= 1)) bad('The workspace has no valid schema version.');
      if (data.schema_version > this.meta.workspace_version) {
        bad(`The workspace was written by a newer netfish (schema ${data.schema_version}).`);
      }
      const map = name => {
        const v = data[name];
        if (v !== undefined && v !== null && (typeof v !== 'object' || Array.isArray(v))) {
          bad(`${name}: expected an object`);
        }
        return v || {};
      };
      const text = (v, d) => (typeof v === 'string' && v ? v.slice(0, MAX_TEXT) : d);
      const now = new Date().toISOString();
      const out = dict();
      Object.assign(out, {schema: this.meta.workspace_schema,
        schema_version: this.meta.workspace_version,
        netfish_version: text(data.netfish_version, null), title: text(data.title,
          'Network Topology'), created_at: text(data.created_at, now),
        updated_at: text(data.updated_at, now),
        layer: ['physical', 'logical', 'both'].includes(data.layer) ? data.layer : 'physical',
        layout: text(data.layout, 'automatic')});
      out.original_ref = clone(map('original_ref'));
      const overlay = (entry, allowed, where) => {
        if (!entry || typeof entry !== 'object') bad(where + ': expected an object');
        const o = dict();
        for (const k of Object.keys(entry)) {
          if (k === 'set') {
            o.set = dict();
            for (const f of Object.keys(entry.set || {})) {
              if (!allowed.includes(f)) bad(`${where}: unknown field "${f}"`);
              o.set[f] = this.check(f, entry.set[f]);
            }
          } else if (Object.values(MARK).includes(k)) o[k] = this.checkMark(entry[k], k, where);
          else if (k === 'locked') o[k] = !!entry[k];
          else bad(`${where}: unknown key "${k}"`);
        }
        return o;
      };
      const record = (name, allowed, needs) => {
        const o = dict(), src = map(name);
        for (const id of Object.keys(src)) {
          const rec = dict();
          for (const f of Object.keys(src[id] || {})) {
            if (!allowed.includes(f)) bad(`${name}.${id}: unknown field "${f}"`);
            const v = this.check(f, src[id][f]);
            if (v !== null) rec[f] = v;
          }
          if (needs.some(f => !rec[f])) bad(`${name}.${id}: needs ${needs.join(' and ')}`);
          o[id] = rec;
        }
        return o;
      };
      const m = this.meta;
      for (const [name, allowed] of [['devices', m.device_fields], ['links', m.link_fields]]) {
        out[name] = dict();
        const src = map(name);
        for (const id of Object.keys(src)) {
          out[name][id] = overlay(src[id], allowed, `${name}.${id}`);
        }
      }
      out.manual_devices = record('manual_devices', [...m.device_fields, 'created_at'], []);
      out.manual_links = record('manual_links',
        [...m.link_fields, 'created_at', 'a_device', 'b_device'], ['a_device', 'b_device']);
      out.groups = dict();
      for (const g of Object.keys(map('groups'))) {
        const c = data.groups[g] && data.groups[g].color;
        out.groups[g] = c ? {color: this.check('color', c)} : {};
      }
      if (data.policies && !Array.isArray(data.policies)) bad('policies: expected a list');
      out.policies = (data.policies || []).map((p, i) => {
        if (!p || !MARK[p.action]) bad(`policies[${i}]: unknown action`);
        const cond = this.filters.checkConditions(p.conditions || {}, `policies[${i}]`);
        if (!Object.keys(cond).length) bad(`policies[${i}]: no conditions`);
        const o = {action: p.action, conditions: cond};
        if (p.formats && p.formats.length) {
          o.formats = this.checkMark(p.formats.slice(), 'excluded', `policies[${i}]`);
        }
        return o;
      });
      out.views = dict();
      for (const v of Object.keys(map('views'))) out.views[v] = this.checkView(data.views[v], v);
      const active = String(data.active_view || 'complete');
      out.active_view = out.views[active] || Object.hasOwn(m.presets, active) ? active
        : 'complete';
      out.positions = dict();
      for (const id of Object.keys(map('positions'))) {
        out.positions[id] = this.checkPos(data.positions[id], id);
      }
      out.preferences = dict();
      for (const k of Object.keys(map('preferences'))) {
        if (['string', 'number', 'boolean'].includes(typeof data.preferences[k])) {
          out.preferences[k] = data.preferences[k];
        }
      }
      if (data.history && !Array.isArray(data.history)) bad('history: expected a list');
      out.history = (data.history || []).slice(-MAX_HISTORY).map(clone);
      return out;
    }
    checkView(view, name) {
      if (!view || typeof view !== 'object') throw new EditorError(`view ${name}: not valid`);
      const out = dict();
      out.label = String(view.label || name);
      for (const side of ['include', 'exclude']) {
        if (view[side] && Object.keys(view[side]).length) {
          out[side] = this.filters.checkConditions(view[side], `view ${name}`);
        }
      }
      if (view.neighbors) out.neighbors = true;
      if (Array.isArray(view.link_kinds) && view.link_kinds.length) {
        out.link_kinds = view.link_kinds.map(String);
      }
      return out;
    }
    checkPos(p, where) {
      if (!p || !Number.isFinite(p.x) || !Number.isFinite(p.y) || Math.abs(p.x) >= 1e7
          || Math.abs(p.y) >= 1e7) throw new EditorError(`position of ${where} is not valid`);
      return {x: Math.round(p.x * 10) / 10, y: Math.round(p.y * 10) / 10};
    }
    checkMark(v, name, where) {
      if (name === 'excluded' && Array.isArray(v)) {
        if (v.some(x => !this.meta.formats.includes(x))) {
          throw new EditorError(`${where}: unknown export format`);
        }
        return [...new Set(v)].sort();
      }
      if (typeof v !== 'boolean') throw new EditorError(`${where}: ${name} must be true or false`);
      return v;
    }
    /* A checked property value; null when it is empty. */
    check(name, value) {
      if (value === null || value === undefined || String(value).trim() === '') return null;
      if (NUMERIC.includes(name)) {
        const n = Number(value);
        if (!Number.isFinite(n) || n < 0 || n >= 1e9) {
          throw new EditorError(`${name.replace(/_/g, ' ')} must be a positive number`);
        }
        return n;
      }
      if (typeof value === 'object') throw new EditorError(`${name}: expected text`);
      const text = String(value);
      if (text.length > MAX_TEXT) throw new EditorError(`${name}: too long`);
      if (name === 'color' && !/^#[0-9a-f]{6}$/i.test(text)) {
        throw new EditorError('A color looks like #1a7f37');
      }
      if (name === 'icon' && !this.meta.icons.includes(text)) {
        throw new EditorError(`Unknown icon "${text}"`);
      }
      if (name === 'link_type' && !Object.hasOwn(this.meta.link_types, text)) {
        throw new EditorError(`Unknown link type "${text}"`);
      }
      return name === 'category' ? this.filters.category(text) : text;
    }

    // -------------------------------------------------------------- final topology
    merged() {
      if (this.cache) return this.cache;
      const d = this.data, nodes = new Map(), links = [];
      for (const n of this.original.nodes) nodes.set(n.id, Object.assign({}, n));
      for (const id of Object.keys(d.manual_devices)) {
        const rec = d.manual_devices[id];
        const n = Object.assign({}, this.meta.empty_node, {id, hostname: rec.hostname || id,
          provenance: 'MANUAL', discovery_status: 'DOCUMENTED', reachability: 'DOCUMENTED',
          role_source: rec.role ? 'user' : 'default', first_seen: rec.created_at || null,
          evidence: ['manual documentation']});
        this.apply(n, rec);
        n.classification_source = 'manual';
        n.classification_confidence = rec.category ? 'HIGH' : 'NONE';
        n.manual_fields = [];
        if (!n.management_ip) n.access_status = 'NO_MANAGEMENT_IP';
        nodes.set(id, n);
      }
      for (const lk of this.original.links) links.push(lk);
      for (const id of Object.keys(d.manual_links)) {
        const rec = d.manual_links[id];
        if (!nodes.has(rec.a_device) || !nodes.has(rec.b_device)) continue;
        const end = dev => Object.assign({}, this.meta.empty_end, {device: dev});
        const lk = Object.assign({}, this.meta.empty_link, {id, a: end(rec.a_device),
          b: end(rec.b_device), status: 'UNVERIFIED', provenance: 'MANUAL',
          evidence: ['manual documentation'], discovery_status: 'DOCUMENTED'});
        const type = rec.link_type || 'physical';
        [lk.layer, lk.kind] = this.meta.link_types[type];
        this.applyLink(lk, rec);
        lk.link_type = type;
        lk.manual_fields = [];
        links.push(lk);
      }
      for (const id of Object.keys(d.devices)) {
        const n = nodes.get(id);
        if (!n) continue;
        n.manual_fields = (n.manual_fields || []).slice();
        this.apply(n, d.devices[id].set || {});
        n.locked = !!d.devices[id].locked;
      }
      links.forEach((lk, i) => {
        const e = d.links[lk.id];
        if (e && e.set) {
          const c = Object.assign({}, lk, {a: Object.assign({}, lk.a),
            b: Object.assign({}, lk.b), manual_fields: (lk.manual_fields || []).slice()});
          this.applyLink(c, e.set);
          links[i] = c;
        }
      });
      const states = new Map();
      for (const n of nodes.values()) {
        n.position = d.positions[n.id] || n.position || {x: 0, y: 0};
        states.set(n.id, this.stateOf(n));
      }
      this.cache = {nodes, links, states, byLink: new Map(links.map(l => [l.id, l]))};
      return this.cache;
    }
    apply(n, values) {
      const must = {hostname: n.id, category: 'unknown', role: 'unknown'};
      for (const k of Object.keys(values)) {
        if (!this.meta.device_fields.includes(k)) continue;
        n[k] = values[k] === null && must[k] ? must[k] : values[k];
        (n.manual_fields = n.manual_fields || []).push(k);
      }
      if ('category' in values) {
        const routed = (n.capabilities || []).some(c => this.meta.router_caps.includes(
          String(c).toLowerCase()));
        n.device_type = n.category === 'switch' ? (routed ? 'l3-switch' : 'switch')
          : (this.meta.type_of[n.category] || n.category || 'unknown');
        n.classification_source = 'manual';
        n.classification_confidence = 'HIGH';
      }
      if ('role' in values) {
        n.role_source = 'user';
        n.role_evidence = ['set in the workspace'];
      }
    }
    applyLink(lk, values) {
      for (const k of Object.keys(values)) {
        if (!this.meta.link_fields.includes(k)) continue;
        if (k === 'a_interface') lk.a.interface = values[k];
        else if (k === 'b_interface') lk.b.interface = values[k];
        else if (['speed_mbps', 'duplex', 'mtu', 'port_channel', 'native_vlan',
          'allowed_vlans'].includes(k)) { lk.a[k] = values[k]; lk.b[k] = values[k]; }
        else lk[k] = values[k];
        (lk.manual_fields = lk.manual_fields || []).push(k);
      }
    }
    stateOf(n) {
      const e = this.data.devices[n.id] || {};
      const out = {hidden: false, removed: false, excluded: []};
      for (const p of this.data.policies) {
        if (!this.filters.matches(n, p.conditions)) continue;
        if (p.action === 'exclude') {
          out.excluded = [...new Set([...out.excluded, ...(p.formats || this.meta.formats)])]
            .sort();
        } else out[MARK[p.action]] = true;
      }
      if ('hidden' in e) out.hidden = e.hidden;
      if ('removed' in e) out.removed = e.removed;
      if ('excluded' in e) {
        out.excluded = e.excluded === true ? this.meta.formats.slice()
          : e.excluded === false ? [] : e.excluded.slice();
      }
      return out;
    }
    linkMark(lk, mark) { return !!(this.data.links[lk.id] || {})[mark]; }
    view(name) {
      const v = name || this.data.active_view;
      if (this.data.views[v]) return this.data.views[v];
      if (Object.hasOwn(this.meta.presets, v)) return this.meta.presets[v];
      throw new EditorError(`Unknown view "${v}"`);
    }
    activeIds() {
      const s = this.merged().states;
      return new Set([...s.keys()].filter(i => !s.get(i).removed));
    }
    visibleIds(name) {
      const c = this.merged();
      if (!name && c.visible) return c.visible;
      const ids = this.filters.viewIds(c.nodes, c.links, this.view(name));
      const out = new Set([...ids].filter(i => !c.states.get(i).hidden
        && !c.states.get(i).removed));
      if (!name) c.visible = out;
      return out;
    }
    linkOk(lk, scope, view) {
      if (scope === 'original') return true;
      if (this.linkMark(lk, 'removed')) return false;
      if (view && view.link_kinds && !view.link_kinds.includes(lk.kind)) return false;
      return scope === 'complete' || !this.linkMark(lk, 'hidden');
    }
    /* {nodes: Map, links: []} of an export scope; no dangling links. */
    select(scope, opts) {
      const o = opts || {};
      if (scope === 'original') {
        return {nodes: new Map(this.original.nodes.map(n => [n.id, n])),
          links: this.original.links.slice()};
      }
      const c = this.merged();
      let ids = this.activeIds(), view = null;
      if (scope === 'selected') {
        const want = new Set(o.selected || []);
        if (!want.size) throw new EditorError('No devices are selected.');
        ids = new Set([...ids].filter(i => want.has(i)));
      } else if (scope === 'visible' || scope === 'view') {
        ids = this.visibleIds(scope === 'view' ? o.view : null);
        view = this.view(scope === 'view' ? o.view : null);
      }
      if (o.format && !o.includeExcluded) {
        ids = new Set([...ids].filter(i => !c.states.get(i).excluded.includes(o.format)));
      }
      const nodes = new Map([...c.nodes].filter(([i]) => ids.has(i)));
      const links = c.links.filter(lk => ids.has(lk.a.device) && ids.has(lk.b.device)
        && this.linkOk(lk, scope, view));
      return {nodes, links};
    }
    /* Links on the canvas (visible devices, layer of the diagram). */
    drawn() {
      const s = this.select('visible'), layer = this.data.layer;
      return {nodes: s.nodes, links: layer === 'both' ? s.links
        : s.links.filter(lk => lk.layer === layer)};
    }
    counts() {
      const c = this.merged(), vis = this.visibleIds(), all = [...c.nodes.values()];
      if (c.counts) return c.counts;
      const removed = all.filter(n => c.states.get(n.id).removed).length;
      const act = this.activeIds();
      c.counts = {total_devices: all.length, visible_devices: vis.size,
        hidden_devices: all.length - vis.size - removed, removed_devices: removed,
        total_links: c.links.length, visible_links: this.select('visible').links.length,
        active_devices: act.size,
        active_links: c.links.filter(lk => act.has(lk.a.device) && act.has(lk.b.device)
          && !this.linkMark(lk, 'removed')).length,
        manual_devices: all.filter(n => n.provenance === 'MANUAL').length,
        manual_links: c.links.filter(lk => lk.provenance === 'MANUAL').length,
        collected_devices: all.filter(n => n.reachability === 'COLLECTED').length,
        unverified_devices: all.filter(n => n.reachability !== 'COLLECTED').length};
      return c.counts;
    }
    linksOf(ids) {
      const set = new Set(ids), act = this.activeIds();
      return this.merged().links.filter(lk => (set.has(lk.a.device) || set.has(lk.b.device))
        && act.has(lk.a.device) && act.has(lk.b.device) && !this.linkMark(lk, 'removed'));
    }

    // -------------------------------------------------------------- transactions
    tx(operation, mutate, extra) {
      const before = dict();
      for (const k of SECTIONS) before[k] = clone(this.data[k]);
      for (const k of SCALARS) before[k] = this.data[k];
      try {
        mutate(this.data);
      } catch (e) {
        Object.assign(this.data, before);
        throw e;
      }
      const changed = Object.keys(before).filter(k => !equal(before[k], this.data[k]));
      this.cache = null;
      if (!changed.length) return null;
      const old = dict(), now = dict();
      for (const k of changed) { old[k] = before[k]; now[k] = clone(this.data[k]); }
      this.undoStack.push([operation, old, now]);
      this.redoStack = [];
      return this.log(operation, this.diff(old, now, changed), extra);
    }
    diff(before, after, keys) {
      const out = [];
      for (const s of keys) {
        const b = before[s], a = after[s];
        if (b && a && typeof b === 'object' && !Array.isArray(b)) {
          for (const k of [...new Set([...Object.keys(b), ...Object.keys(a)])].sort()) {
            const p = k in b ? b[k] : null, n = k in a ? a[k] : null;
            if (!equal(p, n)) {
              out.push({object_type: KINDS[s] || s, object_id: k, previous: clone(p),
                new: clone(n)});
            }
          }
        } else if (!equal(b, a)) {
          out.push({object_type: KINDS[s] || s, object_id: s, previous: clone(b),
            new: clone(a)});
        }
      }
      return out;
    }
    log(operation, changes, extra) {
      const h = this.data.history;
      const entry = Object.assign({n: h.length ? (h[h.length - 1].n || 0) + 1 : 1, operation,
        timestamp: new Date().toISOString(), source: 'editor',
        objects: new Set(changes.map(c => c.object_type + ':' + c.object_id)).size, changes},
      extra || {});
      h.push(entry);
      if (h.length > MAX_HISTORY) h.splice(0, h.length - MAX_HISTORY);
      this.data.updated_at = entry.timestamp;
      this.unsaved++;
      return entry;
    }
    undo() { return this.step(this.undoStack, this.redoStack, 1, 'undo'); }
    redo() { return this.step(this.redoStack, this.undoStack, 2, 'redo'); }
    step(from, to, side, word) {
      const t = from.pop();
      if (!t) return null;
      to.push(t);
      const keys = Object.keys(t[side]), before = dict();
      for (const k of keys) { before[k] = this.data[k]; this.data[k] = clone(t[side][k]); }
      this.cache = null;
      this.log(`${word}: ${t[0]}`, this.diff(before, this.data, keys));
      return t[0];
    }
    entry(d, id, change) { // edits devices[id] and drops it when it is empty
      const e = d.devices[id] || dict();
      change(e);
      if (e.set && !Object.keys(e.set).length) delete e.set;
      if (Object.keys(e).length) d.devices[id] = e;
      else delete d.devices[id];
    }

    // -------------------------------------------------------------- operations
    /* action: hide | remove | exclude. `conditions` makes it a persistent rule. */
    mark(action, ids, opts) {
      const o = opts || {}, list = [...ids], key = MARK[action];
      const value = action === 'exclude' && o.formats
        ? this.checkMark(o.formats.slice(), 'excluded', 'formats') : true;
      const links = this.linksOf(list).length;
      return this.tx(`${action} ${list.length === 1 ? 'device' : 'devices'}`, d => {
        if (o.conditions) {
          const p = {action, conditions: this.filters.checkConditions(o.conditions, 'rule')};
          if (action === 'exclude' && o.formats) p.formats = value;
          if (!d.policies.some(x => equal(x, p))) d.policies.push(p);
        }
        for (const id of list) {
          this.entry(d, id, e => {
            if (o.conditions) delete e[key];
            else e[key] = value;
          });
        }
      }, Object.assign({affected_devices: list.length, affected_links: links},
        o.reason ? {reason: o.reason} : {}));
    }
    restore(ids, actions) {
      const acts = actions || ['hide', 'remove', 'exclude'], all = ids === null;
      const nodes = this.merged().nodes, list = all ? [...nodes.keys()] : [...ids];
      return this.tx('restore devices', d => {
        if (all) d.policies = d.policies.filter(p => !acts.includes(p.action));
        for (const id of list) {
          this.entry(d, id, e => {
            for (const act of acts) {
              delete e[MARK[act]];
              if (d.policies.some(p => p.action === act
                  && this.filters.matches(nodes.get(id), p.conditions))) e[MARK[act]] = false;
            }
          });
        }
      }, {affected_devices: list.length});
    }
    isolate(ids) {
      const keep = new Set(ids);
      const others = [...this.activeIds()].filter(i => !keep.has(i));
      return this.tx('isolate devices', d => {
        for (const id of others) this.entry(d, id, e => { e.hidden = true; });
        for (const id of keep) this.entry(d, id, e => { if (e.hidden) e.hidden = false; });
      }, {affected_devices: others.length});
    }
    dropPolicy(index) {
      return this.tx('delete rule', d => { d.policies.splice(index, 1); });
    }
    setDevices(ids, values) {
      const clean = dict();
      for (const k of Object.keys(values)) {
        if (!this.meta.device_fields.includes(k)) throw new EditorError(`Cannot edit ${k}`);
        clean[k] = this.check(k, values[k]);
      }
      return this.tx('change ' + Object.keys(clean).sort().join(', ').replace(/_/g, ' '), d => {
        for (const id of ids) {
          if (d.manual_devices[id]) {
            for (const k of Object.keys(clean)) {
              if (clean[k] === null) delete d.manual_devices[id][k];
              else d.manual_devices[id][k] = clean[k];
            }
          } else {
            this.entry(d, id, e => { e.set = Object.assign(e.set || dict(), clean); });
          }
        }
      }, {affected_devices: [...ids].length});
    }
    resetFields(id, fields) {
      return this.tx('reset properties', d => this.entry(d, id, e => {
        for (const f of fields || Object.keys(e.set || {})) if (e.set) delete e.set[f];
      }));
    }
    newId(prefix, section) {
      const used = new Set([...Object.keys(this.data[section]),
        ...this.original.nodes.map(n => n.id), ...this.original.links.map(l => l.id)]);
      let n = 1;
      while (used.has(`${prefix}-${n}`)) n++;
      return `${prefix}-${n}`;
    }
    addDevice(values, position) {
      const id = this.newId('manual', 'manual_devices'), rec = dict();
      for (const k of Object.keys(values)) {
        if (!this.meta.device_fields.includes(k)) throw new EditorError(`Unknown field ${k}`);
        const v = this.check(k, values[k]);
        if (v !== null) rec[k] = v;
      }
      if (!rec.hostname) throw new EditorError('The device needs a hostname.');
      rec.created_at = new Date().toISOString();
      const pos = this.checkPos(position || {x: 0, y: 0}, 'the new device');
      this.tx('add device', d => { d.manual_devices[id] = rec; d.positions[id] = pos; });
      return id;
    }
    addLink(a, b, values) {
      const nodes = this.merged().nodes;
      if (!nodes.has(a) || !nodes.has(b)) throw new EditorError('Unknown device.');
      if (a === b) throw new EditorError('A link needs two different devices.');
      const id = this.newId('manual-link', 'manual_links');
      const rec = Object.assign(dict(), {a_device: a, b_device: b,
        created_at: new Date().toISOString(), link_type: 'physical'});
      for (const k of Object.keys(values || {})) {
        if (!this.meta.link_fields.includes(k)) throw new EditorError(`Unknown field ${k}`);
        const v = this.check(k, values[k]);
        if (v !== null) rec[k] = v;
      }
      this.tx('add link', d => { d.manual_links[id] = rec; });
      return id;
    }
    setLink(id, values) {
      const clean = dict();
      for (const k of Object.keys(values)) {
        if (!this.meta.link_fields.includes(k)) throw new EditorError(`Cannot edit ${k}`);
        clean[k] = this.check(k, values[k]);
      }
      return this.tx('change link', d => {
        if (d.manual_links[id]) {
          for (const k of Object.keys(clean)) {
            if (clean[k] === null) delete d.manual_links[id][k];
            else d.manual_links[id][k] = clean[k];
          }
        } else {
          const e = d.links[id] || dict();
          e.set = Object.assign(e.set || dict(), clean);
          d.links[id] = e;
        }
      });
    }
    markLink(id, removed) {
      return this.tx(removed ? 'remove link' : 'restore link', d => {
        const e = d.links[id] || dict();
        if (removed) e.removed = true;
        else delete e.removed;
        if (Object.keys(e).length) d.links[id] = e;
        else delete d.links[id];
      });
    }
    move(positions, operation) {
      const clean = dict();
      for (const id of Object.keys(positions)) clean[id] = this.checkPos(positions[id], id);
      return this.tx(operation || 'move devices', d => Object.assign(d.positions, clean));
    }
    lock(ids, locked) {
      return this.tx(locked ? 'lock devices' : 'unlock devices', d => {
        for (const id of ids) {
          this.entry(d, id, e => { if (locked) e.locked = true; else delete e.locked; });
        }
      });
    }
    group(ids, name) {
      const g = name === null ? null : String(name).trim();
      if (g === '') throw new EditorError('The group needs a name.');
      return this.tx(g === null ? 'ungroup devices' : 'group devices', d => {
        const nodes = this.merged().nodes;
        for (const id of ids) {
          if (d.manual_devices[id]) {
            if (g === null) delete d.manual_devices[id].group;
            else d.manual_devices[id].group = g;
          } else if ((nodes.get(id).group || null) !== g) {
            this.entry(d, id, e => { e.set = e.set || dict(); e.set.group = g; });
          }
        }
        if (g !== null && !d.groups[g]) d.groups[g] = {};
      });
    }
    setGroupColor(name, color) {
      const c = this.check('color', color);
      return this.tx('change group', d => { d.groups[name] = c ? {color: c} : {}; });
    }
    saveView(name, view) {
      const n = String(name).trim();
      if (!n || Object.hasOwn(this.meta.presets, slug(n))) {
        throw new EditorError('Choose another name: this one is empty or built in.');
      }
      const checked = this.checkView(Object.assign({label: n}, view), n);
      return this.tx('save view', d => { d.views[n] = checked; d.active_view = n; });
    }
    deleteView(name) {
      return this.tx('delete view', d => {
        delete d.views[name];
        if (d.active_view === name) d.active_view = 'complete';
      });
    }
    useView(name) {
      const view = this.view(name);
      return this.tx('change view', d => {
        d.active_view = name;
        if (view.link_kinds && d.layer === 'physical') d.layer = 'logical';
      });
    }
    setLayer(layer) { return this.tx('change layer', d => { d.layer = layer; }); }
    relayout(name, ids) {
      const topo = {nodes: new Map([...this.merged().nodes].filter(([i]) =>
        !this.merged().states.get(i).removed)), links: this.select('complete').links};
      const only = new Set(ids || this.visibleIds());
      const res = Layout.relayout(topo, name, only, this.meta);
      this.tx('auto layout', d => {
        for (const id of Object.keys(res.pos)) d.positions[id] = this.checkPos(res.pos[id], id);
        d.layout = res.name;
      });
      return res;
    }
    /* Back to the positions netfish computed; locked and manual devices stay. */
    resetLayout() {
      const pos = dict(), n = this.merged().nodes;
      for (const o of this.original.nodes) {
        if (o.position && !n.get(o.id).locked) pos[o.id] = this.checkPos(o.position, o.id);
      }
      return this.tx('reset layout', d => {
        Object.assign(d.positions, pos);
        d.layout = this.original.layout || 'automatic';
      });
    }
    align(ids, how) {
      const n = this.merged().nodes, free = [...ids].filter(i => !n.get(i).locked);
      const all = [...ids].map(i => n.get(i).position), pos = dict();
      const xs = all.map(p => p.x), ys = all.map(p => p.y);
      const mid = v => (Math.min(...v) + Math.max(...v)) / 2;
      const set = {left: ['x', Math.min(...xs)], right: ['x', Math.max(...xs)],
        top: ['y', Math.min(...ys)], bottom: ['y', Math.max(...ys)],
        center: ['x', mid(xs)], middle: ['y', mid(ys)]}[how];
      for (const i of free) {
        const p = n.get(i).position;
        pos[i] = {x: p.x, y: p.y};
        pos[i][set[0]] = set[1];
      }
      return this.move(pos, `align ${how}`);
    }
    distribute(ids, axis) {
      const n = this.merged().nodes;
      const list = [...ids].map(i => ({i, p: n.get(i).position}))
        .sort((a, b) => a.p[axis] - b.p[axis]);
      if (list.length < 3) throw new EditorError('Select at least three devices.');
      const first = list[0].p[axis], step = (list[list.length - 1].p[axis] - first)
        / (list.length - 1), pos = dict();
      list.forEach((e, k) => {
        if (!n.get(e.i).locked) {
          pos[e.i] = {x: e.p.x, y: e.p.y};
          pos[e.i][axis] = first + step * k;
        }
      });
      return this.move(pos, axis === 'x' ? 'distribute horizontally' : 'distribute vertically');
    }
    /* Conditions that select exactly these devices, by category, family or vendor. */
    describe(ids) {
      const set = new Set(ids), nodes = [...this.merged().nodes.values()];
      for (const field of ['category', 'family', 'vendor', 'role']) {
        const attr = this.meta.fields[field];
        const values = new Set();
        for (const n of nodes) if (set.has(n.id)) values.add(n[attr] || null);
        if (values.has(null) || !values.size) continue;
        const cond = dict();
        cond[field] = [...values].sort();
        if (nodes.every(n => this.filters.matches(n, cond) === set.has(n.id))) return cond;
      }
      return null;
    }

    // -------------------------------------------------------------- documents
    document() {
      const doc = clone(this.data);
      doc.original_ref = Object.assign(doc.original_ref || {}, {sha256: this.checksum()});
      doc.original = this.original;
      return doc;
    }
    /* Replace everything with a workspace file. */
    open(doc) {
      const next = doc && doc.original ? doc.original : this.original;
      const probe = new Model(next, doc, this.meta);
      const want = (doc.original_ref || {}).sha256;
      if (want && probe.checksum() !== want) {
        throw new EditorError(doc.original
          ? 'The collected evidence inside this file was changed: its checksum does not match.'
          : 'This workspace belongs to another topology and does not contain it. Open the '
            + 'file saved by the editor, or use "netfish topology edit --workspace".');
      }
      this.setOriginal(next);
      this.data = probe.data;
      this.undoStack = [];
      this.redoStack = [];
      this.cache = null;
      this.unsaved = 0;
    }
    topologyDocument(scope, opts) {
      const s = this.select(scope, opts), o = this.original;
      const ids = new Set(s.nodes.keys()), linkIds = new Set(s.links.map(l => l.id));
      const count = (list, f) => {
        const c = {};
        for (const x of list) c[f(x)] = (c[f(x)] || 0) + 1;
        return c;
      };
      const nodes = [...s.nodes.values()].sort((a, b) => (a.id < b.id ? -1 : 1));
      const phys = s.links.filter(l => l.layer === 'physical');
      const a = o.assurance ? clone(o.assurance) : null;
      if (a) {
        for (const k of ['checks', 'findings', 'risks']) {
          a[k] = (a[k] || []).filter(f => (f.devices || []).every(x => ids.has(x))
            && (!f.link || linkIds.has(f.link)));
        }
        for (const k of ['port_channels', 'redundancy']) {
          a[k] = (a[k] || []).filter(x => ids.has(x.device));
        }
        a.filtered = nodes.length !== o.nodes.length;
      }
      return {schema: o.schema, schema_version: o.schema_version, topology_id: o.topology_id,
        collected_at: o.collected_at, source: Object.assign({}, o.source, {editor_scope: scope}),
        layout: this.data.layout,
        summary: {devices: nodes.length,
          collected_devices: nodes.filter(n => n.reachability === 'COLLECTED').length,
          discovered_devices: nodes.filter(n => n.reachability === 'DISCOVERED').length,
          physical_links: phys.length, logical_links: s.links.length - phys.length,
          links_by_status: count(phys, l => l.status), roles: count(nodes, n => n.role),
          categories: count(nodes, n => n.category),
          manual_devices: nodes.filter(n => n.provenance === 'MANUAL').length,
          manual_links: s.links.filter(l => l.provenance === 'MANUAL').length,
          sites: [...new Set(nodes.map(n => n.site).filter(Boolean))].sort(),
          warnings: (o.warnings || []).length},
        nodes, links: s.links, redundancy_groups: {}, warnings: o.warnings || [], assurance: a,
        layouts: {}, identity_conflicts: (o.identity_conflicts || []).filter(
          c => (c.devices || []).every(x => ids.has(x)))};
    }
  }

  // ------------------------------------------------------------------ layouts
  /* The same families of layouts as topology/layout.py. Nothing is ever placed on top of a
   * locked device or of a device that was not part of the operation. */
  const Layout = (function () {
    const cmp = (a, b) => { // arrays, element by element
      for (let i = 0; i < a.length; i++) {
        if (a[i] < b[i]) return -1;
        if (a[i] > b[i]) return 1;
      }
      return 0;
    };
    const by = key => (a, b) => cmp(key(a), key(b));
    function graph(topo) {
      const adj = new Map([...topo.nodes.keys()].map(i => [i, new Set()]));
      for (const lk of topo.links) {
        const a = adj.get(lk.a.device), b = adj.get(lk.b.device);
        if (lk.layer !== 'physical' || !a || !b || a === b) continue;
        a.add(lk.b.device);
        b.add(lk.a.device);
      }
      return adj;
    }
    const name = n => String(n.hostname || n.id);
    const key = n => [n.site || '', n.group || '', name(n).toLowerCase()];
    function twins(topo, adj) {
      const out = new Map(), stems = new Map();
      const pair = (a, b) => {
        if (!out.has(a) && !out.has(b)) { out.set(a, b); out.set(b, a); }
      };
      for (const lk of topo.links) {
        if (['hsrp', 'vrrp'].includes(lk.kind) && topo.nodes.has(lk.a.device)
            && topo.nodes.has(lk.b.device)) pair(lk.a.device, lk.b.device);
      }
      for (const n of topo.nodes.values()) {
        if (!['switch', 'router', 'firewall', 'wireless-controller', 'load-balancer']
          .includes(n.category)) continue;
        const m = name(n).match(/^(.*?)(\d+)(\D*)$/);
        if (!m) continue;
        const stem = `${n.site || ''}|${m[1]}|${m[3]}`.toLowerCase();
        if (!stems.has(stem)) stems.set(stem, []);
        stems.get(stem).push([Number(m[2]), n.id]);
      }
      for (const list of stems.values()) {
        list.sort((a, b) => a[0] - b[0]);
        for (let i = 0; i + 1 < list.length; i++) {
          const [na, a] = list[i], [nb, b] = list[i + 1];
          if (nb - na !== 1 || na % 2 === 0) continue;
          const shared = adj.get(a).has(b) || [...adj.get(a)].some(x => adj.get(b).has(x));
          if (shared) pair(a, b);
        }
      }
      return out;
    }
    function tiers(topo, meta, pair) {
      const t = new Map();
      for (const n of topo.nodes.values()) {
        let role = n.role;
        const twin = topo.nodes.get(pair.get(n.id));
        if (role === 'unknown' && twin && ['switch', 'unknown'].includes(n.category)) {
          role = twin.role;
        }
        const v = meta.role_tier[role];
        t.set(n.id, role === 'unknown' && ['internet', 'isp', 'wan', 'cloud']
          .includes(n.category) ? 0 : v === undefined ? 3 : v);
      }
      return t;
    }
    function crossings(rows, adj) {
      let total = 0;
      for (let r = 0; r + 1 < rows.length; r++) {
        const rank = new Map(rows[r + 1].map((n, i) => [n, i]));
        const size = rows[r + 1].length + 1, tree = new Int32Array(size + 1);
        let k = 0;
        for (const u of rows[r]) {
          for (const e of [...adj.get(u)].filter(m => rank.has(m)).map(m => rank.get(m))
            .sort((a, b) => a - b)) {
            let below = 0;
            for (let i = e + 1; i > 0; i -= i & -i) below += tree[i];
            total += k++ - below;
            for (let i = e + 1; i <= size; i += i & -i) tree[i]++;
          }
        }
      }
      return total;
    }
    function rowsLayout(topo, tier, adj, pair) {
      const groups = new Map();
      for (const n of topo.nodes.values()) {
        const t = tier.get(n.id);
        if (!groups.has(t)) groups.set(t, []);
        groups.get(t).push(n);
      }
      let rows = [...groups.keys()].sort((a, b) => a - b).map(t => groups.get(t)
        .sort(by(key)).map(n => n.id));
      let best = rows, score = crossings(rows, adj);
      for (let k = 0; k < 6 && score; k++) {
        rows = rows.map(r => r.slice());
        const seq = rows.map((_, i) => i);
        if (k % 2) seq.reverse();
        const at = new Map();
        rows.forEach(r => r.forEach((n, i) => at.set(n, (i + 0.5) / r.length)));
        for (let s = 1; s < seq.length; s++) {
          const near = new Set(rows[seq[s - 1]]), row = rows[seq[s]];
          const rank = new Map(row.map((n, i) => [n, i]));
          const val = new Map(row.map(n => {
            let xs = [...adj.get(n)].filter(m => near.has(m));
            if (!xs.length) xs = [...adj.get(n)];
            return [n, xs.length ? xs.reduce((a, m) => a + at.get(m), 0) / xs.length : at.get(n)];
          }));
          row.sort(by(n => [topo.nodes.get(n).site || '', val.get(n), rank.get(n)]));
          row.forEach((n, i) => at.set(n, (i + 0.5) / row.length));
        }
        const c = crossings(rows, adj);
        if (c < score) { best = rows; score = c; }
      }
      const lines = [];
      for (const row of best) {
        const done = new Set(), inside = new Set(row), names = [];
        for (const n of row) {
          if (done.has(n)) continue;
          names.push(n);
          done.add(n);
          const mate = pair.get(n);
          if (inside.has(mate) && !done.has(mate)) { names.push(mate); done.add(mate); }
        }
        const cols = names.length <= WRAP ? names.length
          : Math.max(WRAP, Math.ceil(Math.sqrt(names.length * 3)));
        for (let i = 0; i < names.length; i += cols) {
          lines.push([names.slice(i, i + cols), i + cols < names.length ? DY * 0.6 : DY]);
        }
      }
      const width = Math.max(1, ...lines.map(l => l[0].length)), pos = dict();
      let y = 0;
      for (const [names, gap] of lines) {
        const off = (width - names.length) * DX / 2;
        names.forEach((n, i) => { pos[n] = {x: off + i * DX, y}; });
        y += gap;
      }
      return pos;
    }
    function part(topo, keep) {
      return {nodes: new Map([...topo.nodes].filter(([, n]) => keep(n))),
        links: topo.links.filter(lk => keep(topo.nodes.get(lk.a.device))
          && keep(topo.nodes.get(lk.b.device)))};
    }
    function hierarchical(topo, meta) {
      const sites = [...new Set([...topo.nodes.values()].map(n => n.site || ''))].sort();
      const pos = dict();
      let x0 = 0;
      const pairAll = twins(topo, graph(topo)), tier = tiers(topo, meta, pairAll);
      const rank = new Map([...new Set(tier.values())].sort((a, b) => a - b)
        .map((t, i) => [t, i * DY]));
      for (const s of sites) {
        const block = sites.length === 1 ? topo : part(topo, n => (n.site || '') === s);
        const p = rowsLayout(block, tier, graph(block), pairAll);
        let max = x0;
        const min = Math.min(...Object.values(p).map(v => v.x));
        for (const id of Object.keys(p)) {
          pos[id] = {x: p[id].x - min + x0,
            y: sites.length === 1 ? p[id].y : Math.max(p[id].y, rank.get(tier.get(id)) || 0)};
          max = Math.max(max, pos[id].x);
        }
        x0 = max + DX * 1.5;
      }
      return pos;
    }
    function tiered(topo, meta, tierOf) {
      const adj = graph(topo), pair = twins(topo, adj), base = tiers(topo, meta, pair);
      return rowsLayout(topo, new Map([...topo.nodes.values()].map(n =>
        [n.id, tierOf(n, base.get(n.id), adj)])), adj, pair);
    }
    function dualCore(topo, meta) {
      const adj = graph(topo);
      let cores = [...topo.nodes.values()].filter(n => n.role === 'core').map(n => n.id);
      if (cores.length < 2) {
        cores = [...topo.nodes.values()].filter(n => ['switch', 'router'].includes(n.category))
          .sort(by(n => [-adj.get(n.id).size, n.id])).slice(0, 2).map(n => n.id);
      }
      return tiered(topo, meta, (n, t) => (cores.includes(n.id) ? 1 : t ? Math.max(2, t) : 0));
    }
    const spineLeaf = (topo, meta) => tiered(topo, meta, n => (n.role === 'spine' ? 1
      : ['leaf', 'border-leaf'].includes(n.role) ? 2
        : ['wan-router', 'router', 'firewall'].includes(n.role) ? 0 : 3));
    const roleOrder = (topo, meta) => [...topo.nodes.values()].sort(by(n =>
      [meta.role_tier[n.role] === undefined ? 3 : meta.role_tier[n.role], ...key(n)]))
      .map(n => n.id);
    function grid(topo, meta) {
      const names = roleOrder(topo, meta), cols = Math.max(1, Math.ceil(Math.sqrt(names.length)));
      const pos = dict();
      names.forEach((n, i) => { pos[n] = {x: (i % cols) * DX, y: Math.floor(i / cols) * DY}; });
      return pos;
    }
    function circle(names, pos, r, turn) {
      names.forEach((n, i) => {
        const a = 2 * Math.PI * i / Math.max(names.length, 1) + turn;
        pos[n] = {x: r * Math.cos(a), y: r * Math.sin(a)};
      });
      return pos;
    }
    const radius = count => (count > 1 ? Math.max(250, count * DX / (2 * Math.PI)) : 0);
    function ring(topo, meta) {
      const adj = graph(topo), order = [], done = new Set();
      for (const start of roleOrder(topo, meta)) {
        let cur = start;
        while (cur !== undefined && !done.has(cur)) {
          done.add(cur);
          order.push(cur);
          cur = [...adj.get(cur)].filter(m => !done.has(m))
            .sort(by(m => [adj.get(m).size, m]))[0];
        }
      }
      return circle(order, dict(), radius(order.length), -Math.PI / 2);
    }
    function mesh(topo, meta) {
      const adj = graph(topo), order = roleOrder(topo, meta);
      const inner = order.filter(n => adj.get(n).size > 1);
      const outer = order.filter(n => adj.get(n).size <= 1);
      if (!inner.length || !outer.length) {
        return circle(order, dict(), radius(order.length), -Math.PI / 2);
      }
      const pos = circle(inner, dict(), radius(inner.length), -Math.PI / 2);
      const angle = n => Math.min(9, ...[...adj.get(n)].filter(m => pos[m])
        .map(m => Math.atan2(pos[m].y, pos[m].x)));
      const turn = new Map(outer.map(n => [n, angle(n)]));
      outer.sort(by(n => [turn.get(n), n]));
      return circle(outer, pos, Math.max(radius(inner.length) + 1.6 * DX, radius(outer.length)),
        -Math.PI);
    }
    function radial(topo, meta) {
      const adj = graph(topo);
      const center = [...topo.nodes.keys()].sort(by(n => [-adj.get(n).size, n]))[0];
      const level = new Map([[center, 0]]), queue = [center];
      for (let q = 0; q < queue.length; q++) {
        for (const m of [...adj.get(queue[q])].sort()) {
          if (!level.has(m)) { level.set(m, level.get(queue[q]) + 1); queue.push(m); }
        }
      }
      const far = Math.max(...level.values()) + 1, rings = new Map();
      for (const n of [...topo.nodes.keys()].sort()) if (!level.has(n)) level.set(n, far);
      for (const [n, lv] of level) rings.set(lv, [...(rings.get(lv) || []), n]);
      const pos = dict(), turn = new Map();
      let r = 0;
      for (const lv of [...rings.keys()].sort((a, b) => a - b)) {
        const at = new Map(rings.get(lv).map(n => [n, Math.min(1, ...[...adj.get(n)].filter(m =>
          level.get(m) < lv && turn.has(m)).map(m => turn.get(m)))]));
        const names = rings.get(lv).sort(by(n => [at.get(n), ...key(topo.nodes.get(n))]));
        names.forEach((n, i) => turn.set(n, i / names.length));
        r = lv ? Math.max(r + DY * 1.3, names.length * DX / (2 * Math.PI)) : 0;
        circle(names, pos, r, 0);
      }
      return pos;
    }
    function force(topo, meta) {
      const start = hierarchical(topo, meta), names = Object.keys(start).sort();
      const n = names.length;
      if (n > 400) return start;
      const adj = graph(topo), idx = new Map(names.map((v, i) => [v, i]));
      const x = names.map(v => start[v].x), y = names.map(v => start[v].y);
      const k = DX * 0.9;
      let temp = DX;
      for (let s = 0; s < (n <= 100 ? 60 : 25); s++, temp *= 0.92) {
        const dx = new Float64Array(n), dy = new Float64Array(n);
        for (let i = 0; i < n; i++) {
          for (let j = i + 1; j < n; j++) {
            const ax = x[i] - x[j], ay = y[i] - y[j];
            const f = k * k / (ax * ax + ay * ay || 0.01);
            dx[i] += ax * f; dy[i] += ay * f; dx[j] -= ax * f; dy[j] -= ay * f;
          }
        }
        for (let i = 0; i < n; i++) {
          for (const m of adj.get(names[i])) {
            const j = idx.get(m);
            if (j <= i) continue;
            const ax = x[i] - x[j], ay = y[i] - y[j];
            const f = Math.sqrt(ax * ax + ay * ay) / k;
            dx[i] -= ax * f; dy[i] -= ay * f; dx[j] += ax * f; dy[j] += ay * f;
          }
        }
        for (let i = 0; i < n; i++) {
          const d = Math.hypot(dx[i], dy[i]) || 0.01, st = Math.min(d, temp);
          x[i] += dx[i] / d * st;
          y[i] += dy[i] / d * st;
        }
      }
      const pos = dict();
      names.forEach((v, i) => { pos[v] = {x: x[i], y: y[i]}; });
      return pos;
    }
    class Occupied {
      constructor(list) { this.cells = new Map(); for (const p of list) this.add(p.x, p.y); }
      cell(x, y) { return [Math.floor(x / 170), Math.floor(y / 90)]; }
      add(x, y) {
        const k = this.cell(x, y).join();
        if (!this.cells.has(k)) this.cells.set(k, []);
        this.cells.get(k).push([x, y]);
      }
      free(x, y) {
        const [cx, cy] = this.cell(x, y);
        for (let i = cx - 1; i <= cx + 1; i++) {
          for (let j = cy - 1; j <= cy + 1; j++) {
            for (const [px, py] of this.cells.get(i + ',' + j) || []) {
              if (Math.abs(px - x) < 170 && Math.abs(py - y) < 90) return false;
            }
          }
        }
        return true;
      }
      nearest(x, y) {
        if (this.free(x, y)) return {x, y};
        for (let r = 1; r < 400; r++) {
          const spots = [];
          for (let a = -r; a <= r; a++) {
            for (let b = -r; b <= r; b++) {
              if (Math.max(Math.abs(a), Math.abs(b)) === r) spots.push([a, b]);
            }
          }
          spots.sort(by(s => [s[0] * s[0] * 1.2 + s[1] * s[1], s[1] < 0 ? 1 : 0, s[0]]));
          for (const [a, b] of spots) {
            if (this.free(x + a * 180, y + b * 100)) return {x: x + a * 180, y: y + b * 100};
          }
        }
        return {x, y};
      }
    }
    const FUNCS = {hierarchical, 'core-distribution-access': hierarchical,
      'spine-leaf': spineLeaf, 'dual-core': dualCore, 'force-directed': force, radial,
      'hub-and-spoke': radial, ring, mesh, grid};
    function choose(topo) {
      const roles = new Set([...topo.nodes.values()].map(n => n.role));
      if (roles.has('spine')) return 'spine-leaf';
      if (['core', 'distribution', 'access', 'wan-router', 'firewall'].some(r => roles.has(r))) {
        return 'hierarchical';
      }
      return topo.nodes.size <= 200 ? 'force-directed' : 'grid';
    }
    function relayout(topo, layout, only, meta) {
      const sub = part(topo, n => n && only.has(n.id));
      const move = [...sub.nodes.keys()].filter(i => !topo.nodes.get(i).locked);
      const nameOf = layout === 'automatic' ? choose(sub) : layout;
      if (!FUNCS[nameOf]) throw new EditorError(`Unknown layout "${layout}"`);
      if (!move.length) return {pos: dict(), name: nameOf};
      const fresh = FUNCS[nameOf](sub, meta), moving = new Set(move);
      const fixed = [...topo.nodes.values()].filter(n => !moving.has(n.id)).map(n => n.position);
      // keep the drawing where it was: anchored on the locked devices, else on its center
      const anchor = [...sub.nodes.keys()].filter(i => !moving.has(i));
      const ref = anchor.length ? anchor : move;
      const avg = (f, k) => ref.reduce((s, i) => s + f(i)[k], 0) / ref.length;
      const partial = anchor.length || only.size < topo.nodes.size;
      const old = i => topo.nodes.get(i).position, now = i => fresh[i];
      const sx = partial ? avg(old, 'x') - avg(now, 'x') : -Math.min(...move.map(i => fresh[i].x));
      const sy = partial ? avg(old, 'y') - avg(now, 'y') : -Math.min(...move.map(i => fresh[i].y));
      const taken = new Occupied(fixed), pos = dict();
      for (const i of move) {
        const p = taken.nearest(fresh[i].x + sx, fresh[i].y + sy);
        taken.add(p.x, p.y);
        pos[i] = p;
      }
      return {pos, name: nameOf};
    }
    return {relayout, choose, names: ['automatic', ...Object.keys(FUNCS)], Occupied};
  })();

  return {Model, Filters, Layout, EditorError, clone, canonical, checksum, sha256, slug, glob,
    inSubnet, W, H};
});
