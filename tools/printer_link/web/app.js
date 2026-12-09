/* Infinium 3idea tablet app: the printer's Duet board (RepRapFirmware) through the app (/printer/…),
   the laptop's farm for reports (/laptop/8180/…). Plain ES2017: old tablet web views run it too. */
'use strict';

var tablet = !!window.InfiniumApp;   // in the tablet app; otherwise a browser or the slicer's Device tab (Printer Link)
var chosenFile = null;
var App = window.InfiniumApp || {
  settings: function () { return JSON.stringify({ printer: location.host, password: '', laptop: '', camera: '', version: '' }); },
  saveSettings: function () {},
  pickGcode: function () { var i = $('#gcode-input'); i.value = ''; i.click(); },
  upload: function (start) { browserUpload(start); },
  download: function (u, name) { var a = document.createElement('a'); a.href = u; a.download = name || ''; document.body.appendChild(a); a.click(); document.body.removeChild(a); },
  find: function () {}, checkUpdate: function () {}, toast: function (s) { toast(s); }
};
var cfg = JSON.parse(App.settings());
var model = { state: {}, job: {}, heat: {}, move: {}, fans: [], tools: [] };
var tab = 'printer', step = 10, eStep = 10, polls = 0, online = null, newFirmware = true, farmId = null;

function $(s) { return document.querySelector(s); }
function $$(s) { return Array.prototype.slice.call(document.querySelectorAll(s)); }
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
function toast(s) { var t = $('#toast'); t.textContent = s; t.classList.remove('hidden'); clearTimeout(toast.t); toast.t = setTimeout(function () { t.classList.add('hidden'); }, 3500); }
function num(v, d) { return typeof v === 'number' && isFinite(v) ? v.toFixed(d) : '—'; }
function clock(s) { if (s == null || !isFinite(s)) return ''; s = Math.round(s); var h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return h ? h + 'h ' + m + 'm' : m + 'm ' + (s % 60) + 's'; }
function size(b) { return b > 1048576 ? (b / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1024)) + ' KB'; }

// ------------------------------------------------------------------ talking to the printer
function rr(path) {
  return fetch('/printer/' + path, { cache: 'no-store' }).then(function (r) {
    return r.text().then(function (t) {
      var j; try { j = JSON.parse(t); } catch (e) { j = t; }
      if (!r.ok) throw new Error((j && j.error) || ('The printer answered ' + r.status));
      return j;
    });
  });
}
function key(k) { return rr('rr_model?key=' + k + '&flags=d99vno').then(function (j) { return j && j.result; }); }
function log(line) { var l = $('#log'); l.textContent += line + '\n'; var lines = l.textContent.split('\n'); if (lines.length > 300) l.textContent = lines.slice(-300).join('\n'); l.scrollTop = l.scrollHeight; }
function readReply() { return fetch('/printer/rr_reply', { cache: 'no-store' }).then(function (r) { return r.text(); }).then(function (t) { t = t.trim(); if (t && t.charAt(0) !== '{') log('← ' + t); }).catch(function () {}); }
function gcode(code, quiet) {
  if (!quiet) log('→ ' + code.replace(/\n/g, ' | '));
  return rr('rr_gcode?gcode=' + encodeURIComponent(code)).then(function () { setTimeout(readReply, 500); setTimeout(poll1, 700); })
    .catch(function (e) { toast(e.message); throw e; });
}

// ------------------------------------------------------------------ status
var WORDS = { idle: 'Ready', processing: 'Printing', simulating: 'Simulating', paused: 'Paused', pausing: 'Pausing…',
  resuming: 'Resuming…', cancelling: 'Stopping…', busy: 'Busy', changingTool: 'Changing tool', halted: 'Emergency stop',
  off: 'Power off', updating: 'Updating firmware', starting: 'Starting', disconnected: 'Disconnected' };
function status() { return model.state.status || 'idle'; }
function printing() { return ['processing', 'paused', 'pausing', 'resuming', 'cancelling', 'simulating'].indexOf(status()) >= 0; }

function heaterOf(i) { var h = (model.heat.heaters || [])[i]; return h || null; }
function bedIndex() { var b = (model.heat.bedHeaters || []).filter(function (x) { return x >= 0; }); return b.length ? b[0] : -1; }
function nozzleIndex() {
  var t = (model.tools || [])[0];
  if (t && t.heaters && t.heaters.length) return t.heaters[0];
  var beds = model.heat.bedHeaters || [], ch = model.heat.chamberHeaters || [];
  var hs = model.heat.heaters || [];
  for (var i = 0; i < hs.length; i++) if (hs[i] && beds.indexOf(i) < 0 && ch.indexOf(i) < 0) return i;
  return -1;
}
function target(h) { if (!h) return 0; return h.state === 'active' ? h.active : h.state === 'standby' ? h.standby : 0; }

function render() {
  var st = status(), job = model.job || {}, file = job.file || {};
  var el = $('#state'); el.textContent = WORDS[st] || st;
  el.className = 'state ' + (st === 'processing' ? 'printing' : st === 'paused' || st === 'pausing' ? 'paused' : st === 'halted' ? 'error' : '');
  var name = file.fileName ? file.fileName.split('/').pop() : '';
  $('#file').textContent = name || (job.lastFileName ? 'Last: ' + job.lastFileName.split('/').pop() : 'No print');
  var p = printing() && file.size ? Math.min(1, (job.filePosition || 0) / file.size) : 0;
  $('#progress-bar').style.width = (p * 100).toFixed(1) + '%';
  $('#progress').textContent = (p * 100).toFixed(1) + '%';
  var left = job.timesLeft || {}, l = left.slicer || left.file || left.filament;
  $('#times').textContent = printing() ? clock(job.duration) + ' printed' + (l ? ' · ' + clock(l) + ' left' : '') : '';
  $('#layer').textContent = printing() && job.layer ? 'Layer ' + job.layer + (file.numLayers ? ' of ' + file.numLayers : '') : '';
  var axes = model.move.axes || [];
  function ax(letter) { for (var i = 0; i < axes.length; i++) if (axes[i].letter === letter) return axes[i]; return null; }
  var z = ax('Z');
  $('#zpos').textContent = z ? 'Z ' + num(z.userPosition, 2) + ' mm' : '';
  $('#pos').textContent = ['X', 'Y', 'Z'].map(function (L) { var a = ax(L); return L + ' ' + (a ? num(a.userPosition, 1) : '—'); }).join('   ');
  var notHomed = ['X', 'Y', 'Z'].filter(function (L) { var a = ax(L); return a && !a.homed; });
  $('#homed').textContent = notHomed.length ? '(' + notHomed.join(' ') + ' not homed)' : '';
  $('#speed').textContent = Math.round((model.move.speedFactor || 1) * 100) + '%';
  $('#baby').textContent = z && typeof z.babystep === 'number' ? (z.babystep >= 0 ? '+' : '') + z.babystep.toFixed(2) : '0.00';
  var n = heaterOf(nozzleIndex()), b = heaterOf(bedIndex());
  $('#t-nozzle').textContent = n ? num(n.current, 1) + '°' : '—';
  $('#t-nozzle-target').textContent = n ? (target(n) ? '→ ' + Math.round(target(n)) + '°' : 'off') : '';
  $('#t-bed').textContent = b ? num(b.current, 1) + '°' : '—';
  $('#t-bed-target').textContent = b ? (target(b) ? '→ ' + Math.round(target(b)) + '°' : 'off') : '';
  var fan = (model.fans || [])[0];
  $('#fan').textContent = fan ? Math.round((fan.requestedValue || 0) * 100) + '%' : '';
  $('#pause').disabled = st !== 'processing';
  $('#resume').disabled = st !== 'paused';
  $('#cancel').disabled = !printing();
  $$('.move').forEach(function (btn) { btn.disabled = printing(); });
  var msg = (model.state.messageBox && model.state.messageBox.message) || model.state.displayMessage || '';
  banner(st === 'halted' ? 'Emergency stop: the printer is halted. Press STOP again (it resets the board) or reset it on the printer.' : msg);
}

function banner(text) { var b = $('#banner'); b.textContent = text || ''; b.classList.toggle('hidden', !text); }
function setOnline(ok, why) {
  if (ok === online && ok) return;
  online = ok;
  var c = $('#conn');
  c.className = 'conn ' + (ok ? 'ok' : 'off');
  c.textContent = ok ? 'Printer connected' : 'Printer offline';
  if (!ok) banner(why || ('Can\'t reach the printer at ' + cfg.printer + '. Is this tablet on the printer\'s Wi-Fi?'));
}

function poll1() {
  return key('state').then(function (s) {
    model.state = s || {};
    return key('job');
  }).then(function (j) {
    model.job = j || {};
    return key('heat');
  }).then(function (h) {
    model.heat = h || {};
    return key('move');
  }).then(function (m) {
    model.move = m || {};
    if (polls++ % 5 === 0) {
      return key('fans').then(function (f) { model.fans = f || []; return key('tools'); })
        .then(function (t) { model.tools = t || []; return polls === 1 ? key('boards') : null; })
        .then(function (b) {
          if (b && b[0] && b[0].firmwareVersion) {
            var v = String(b[0].firmwareVersion).split(/[.b-]/).map(Number);
            newFirmware = v[0] > 3 || (v[0] === 3 && v[1] >= 3);
            log('Printer: ' + (b[0].name || b[0].shortName || 'Duet') + ', RepRapFirmware ' + b[0].firmwareVersion);
          }
        });
    }
  }).then(function () { setOnline(true); render(); }, function (e) { setOnline(false, e.message); });
}
function loop() { poll1().then(function () { setTimeout(loop, tab === 'printer' ? 1500 : 4000); }); }

// ------------------------------------------------------------------ printer buttons
function on(sel, fn) { $$(sel).forEach(function (el) { el.addEventListener('click', function () { fn(el); }); }); }
function setNozzle(t) { return gcode(newFirmware ? (t > 0 ? 'M568 P0 S' + t + ' A2' : 'M568 P0 A0') : 'G10 P0 S' + t + ' R' + t + (t > 0 ? '\nT0 P0' : '')); }

on('[data-nozzle]', function (el) {
  var v = el.getAttribute('data-nozzle'), now = target(heaterOf(nozzleIndex()));
  var t = /^[+-]/.test(v) ? Math.max(0, now + Number(v)) : Number(v);
  setNozzle(t);
});
on('[data-bed]', function (el) {
  var v = el.getAttribute('data-bed'), now = target(heaterOf(bedIndex()));
  var t = /^[+-]/.test(v) ? Math.max(0, now + Number(v)) : Number(v);
  gcode('M140 S' + t);
});
on('[data-fan]', function (el) { gcode('M106 S' + (Number(el.getAttribute('data-fan')) / 100)); });
on('[data-home]', function (el) { gcode('G28' + (el.getAttribute('data-home') ? ' ' + el.getAttribute('data-home') : '')); });
on('#motors-off', function () { gcode('M18'); });
on('#steps button', function (el) { step = Number(el.getAttribute('data-step')); $$('#steps button').forEach(function (b) { b.classList.toggle('on', b === el); }); });
on('#esteps button', function (el) { eStep = Number(el.getAttribute('data-e')); $$('#esteps button').forEach(function (b) { b.classList.toggle('on', b === el); }); });
on('[data-jog]', function (el) {
  var j = el.getAttribute('data-jog'), axis = j.charAt(0), d = (j.charAt(1) === '-' ? -step : step);
  gcode('M120\nG91\nG1 ' + axis + d + ' F' + (axis === 'Z' ? 600 : 6000) + '\nG90\nM121');
});
function extrude(sign) {
  var n = heaterOf(nozzleIndex());
  if (!n || n.current < 170) { toast('Heat the nozzle first (at least 170°).'); return; }
  gcode('M120\nM83\nG1 E' + (sign * eStep) + ' F300\nM121');
}
on('#extrude', function () { extrude(1); });
on('#retract', function () { extrude(-1); });
on('[data-speed]', function (el) { var now = Math.round((model.move.speedFactor || 1) * 100); gcode('M220 S' + Math.max(10, now + Number(el.getAttribute('data-speed')))); });
on('[data-baby]', function (el) { gcode('M290 R1 S' + el.getAttribute('data-baby')); });
on('#pause', function () { gcode('M25'); });
on('#resume', function () { gcode('M24'); });
on('#cancel', function () {
  if (!confirm('Stop this print? It can\'t be continued afterwards.')) return;
  // RepRapFirmware stops a print only once it is paused: pause, wait, then M0 (runs cancel.g).
  var tries = 0;
  (status() === 'paused' ? Promise.resolve() : gcode('M25')).then(function wait() {
    return key('state').then(function (s) {
      if (s && s.status === 'paused') return gcode('M0').then(function () { toast('Print stopped.'); });
      if (++tries > 30) { toast('The printer did not pause. Stop it on the printer.'); return; }
      return new Promise(function (ok) { setTimeout(ok, 1000); }).then(wait);
    });
  });
});
on('#estop', function () {
  if (!confirm('EMERGENCY STOP: everything stops at once and the board restarts. Continue?')) return;
  gcode('M112\nM999');
});
on('#send', function () { var c = $('#cmd').value.trim(); if (c) { gcode(c); $('#cmd').value = ''; } });
$('#cmd').addEventListener('keydown', function (e) { if (e.key === 'Enter') $('#send').click(); });
on('#clear-log', function () { $('#log').textContent = ''; });

// ------------------------------------------------------------------ files
function listDir(dir) {
  var out = [];
  function page(first) {
    return rr('rr_filelist?dir=' + encodeURIComponent(dir) + '&first=' + first).then(function (j) {
      out = out.concat((j && j.files) || []);
      return j && j.next ? page(j.next) : out;
    });
  }
  return page(0);
}
function loadFiles() {
  $('#files').innerHTML = '<div class="muted">Loading…</div>';
  listDir('0:/gcodes').then(function (files) {
    files = files.filter(function (f) { return f.type === 'f'; }).sort(function (a, b) { return String(b.date).localeCompare(String(a.date)); });
    $('#files').innerHTML = files.length ? files.map(function (f) {
      return '<div class="item"><div class="name"><b>' + esc(f.name) + '</b><span class="muted">' + size(f.size || 0) + ' · ' + esc(String(f.date || '').replace('T', ' ')) +
        '</span></div><button class="btn sm primary" data-print="' + esc(f.name) + '">Print</button><button class="btn sm danger" data-delete="' + esc(f.name) + '">Delete</button></div>';
    }).join('') : '<div class="muted">No G-code files on the SD card.</div>';
    on('#files [data-print]', function (el) {
      var n = el.getAttribute('data-print');
      if (printing()) { toast('The printer is busy printing.'); return; }
      if (confirm('Print ' + n + ' now?')) gcode('M32 "0:/gcodes/' + n + '"').then(function () { showTab('printer'); });
    });
    on('#files [data-delete]', function (el) {
      var n = el.getAttribute('data-delete');
      if (confirm('Delete ' + n + ' from the printer?')) rr('rr_delete?name=' + encodeURIComponent('0:/gcodes/' + n)).then(loadFiles, function (e) { toast(e.message); });
    });
  }, function (e) { $('#files').innerHTML = '<div class="muted">' + esc(e.message) + '</div>'; });
}
function loadMacros() {
  listDir('0:/macros').then(function (files) {
    files = files.filter(function (f) { return f.type === 'f'; });
    $('#macros').innerHTML = files.length ? files.map(function (f) {
      return '<div class="item"><div class="name"><b>' + esc(f.name) + '</b></div><button class="btn sm" data-macro="' + esc(f.name) + '">Run</button></div>';
    }).join('') : '<div class="muted">No macros on the printer.</div>';
    on('#macros [data-macro]', function (el) { gcode('M98 P"0:/macros/' + el.getAttribute('data-macro') + '"'); });
  }, function (e) { $('#macros').innerHTML = '<div class="muted">' + esc(e.message) + '</div>'; });
}
on('#files-refresh', loadFiles);
on('#macros-refresh', loadMacros);
on('#pick', function () { App.pickGcode(); });
window.onGcodePicked = function (f) {
  if (!f) return;
  $('#picked-name').textContent = f.name;
  $('#picked-size').textContent = f.size > 0 ? size(f.size) : '';
  $('#picked').classList.remove('hidden');
  if (!/\.(gcode|g|gco|nc)$/i.test(f.name)) toast('That doesn\'t look like a G-code file (.gcode).');
};
function send(start) {
  if (start && printing()) { toast('The printer is busy printing. Use "Send only".'); return; }
  $('#upload').classList.remove('hidden');
  $('#upload-bar').style.width = '0';
  $('#upload-text').textContent = 'Sending…';
  $('#upload-print').disabled = $('#upload-only').disabled = true;
  App.upload(!!start);
}
on('#upload-print', function () { send(true); });
on('#upload-only', function () { send(false); });
window.onUpload = function (p) {
  if (p >= 0) { $('#upload-bar').style.width = p + '%'; $('#upload-text').textContent = 'Sending… ' + p + '%'; }
};
window.onUploadDone = function (ok, msg) {
  $('#upload-print').disabled = $('#upload-only').disabled = false;
  $('#upload-text').textContent = msg;
  if (ok) { $('#upload-bar').style.width = '100%'; loadFiles(); toast(msg); if (/^Printing/.test(msg)) setTimeout(function () { showTab('printer'); }, 1200); }
  else toast(msg);
};

// ------------------------------------------------------------------ camera
var camTimer = null;
function findWebcam(o) {
  if (!o || typeof o !== 'object') return null;
  if (o.webcam && typeof o.webcam.url === 'string' && o.webcam.url) return o.webcam.url;
  for (var k in o) { var r = findWebcam(o[k]); if (r) return r; }
  return null;
}
function startCamera() {
  clearInterval(camTimer);
  var img = $('#cam'), msg = $('#cam-msg');
  function show(url) {
    if (!url) { img.classList.add('hidden'); msg.textContent = 'No camera set. Put the camera\'s address in Settings (or set a webcam in Duet Web Control).'; $('#cam-src').textContent = ''; return; }
    url = url.replace('[HOSTNAME]', cfg.printer);
    $('#cam-src').textContent = url;
    msg.textContent = '';
    img.classList.remove('hidden');
    img.onerror = function () { msg.textContent = 'The camera does not answer at ' + url; img.classList.add('hidden'); };
    var still = /snapshot|\.jpe?g($|\?)|action=snapshot/i.test(url);
    function tick() { img.src = url + (url.indexOf('?') < 0 ? '?' : '&') + '_t=' + Date.now(); }
    if (still) { tick(); camTimer = setInterval(function () { if (tab === 'camera') tick(); }, 1000); } else img.src = url;
  }
  if (cfg.camera) show(cfg.camera);
  else rr('rr_download?name=' + encodeURIComponent('0:/sys/dwc-settings.json')).then(function (j) { show(findWebcam(j)); }, function () { show(null); });
}
function stopCamera() { clearInterval(camTimer); $('#cam').removeAttribute('src'); }

// ------------------------------------------------------------------ reports (laptop farm)
var farmPort = 8180;
function laptop(path) {
  return fetch('/laptop/' + farmPort + path, { cache: 'no-store' }).then(function (r) {
    if (!r.ok) throw new Error('laptop ' + r.status);
    return r.json();
  });
}
function laptopUrl(path) { return 'http://' + cfg.laptop + ':' + farmPort + path; }
function loadReports() {
  if (!cfg.laptop) { $('#rep-status').textContent = 'Set the laptop\'s address in Settings.'; return; }
  $('#rep-status').textContent = 'Asking the laptop…';
  laptop('/api/farm').catch(function () { farmPort = farmPort === 8180 ? 8190 : 8180; return laptop('/api/farm'); }).then(function (farm) {
    var ps = (farm.printers || []).filter(function (p) { return p.kind === 'reprapfirmware'; });
    var mine = ps.filter(function (p) { return String(p.url || '').indexOf(cfg.printer) >= 0; })[0] || ps[0];
    farmId = mine ? mine.id : null;
    $('#rep-status').textContent = 'Laptop ' + cfg.laptop + (mine ? ' · printer "' + mine.name + '"' : ' · your printer is not in its farm yet');
    return Promise.all([laptop('/api/farm/reports'), farmId ? laptop('/api/farm/log?limit=150&printer=' + farmId) : { rows: [] }]);
  }).then(function (both) {
    var files = both[0].reports || [];
    $('#rep-files').innerHTML = files.length ? files.map(function (f) {
      return '<div class="item"><div class="name"><b>' + esc(f.name) + '</b><span class="muted">' + size(f.bytes) + '</span></div><button class="btn sm" data-report="' + esc(f.name) + '">Download</button></div>';
    }).join('') : '<div class="muted">No daily reports yet (one is made every day at ' + (both[0].hour || 19) + ':00).</div>';
    on('#rep-files [data-report]', function (el) { var n = el.getAttribute('data-report'); App.download(laptopUrl('/api/farm/reports/file/' + encodeURIComponent(n)), n); });
    var rows = both[1].rows || [];
    $('#rep-log tbody').innerHTML = rows.length ? rows.map(function (r) {
      var t = new Date(r.at * 1000);
      return '<tr><td>' + t.toLocaleDateString() + ' ' + t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + '</td><td>' + esc(r.state) + '</td><td class="file">' + esc(r.file || '') +
        '</td><td>' + (r.progress ? Math.round(r.progress * 100) : '') + '</td><td>' + (r.nozzle != null ? Math.round(r.nozzle) + '°' : '') + '</td><td>' + (r.bed != null ? Math.round(r.bed) + '°' : '') + '</td></tr>';
    }).join('') : '<tr><td colspan="6" class="muted">Nothing logged yet.</td></tr>';
  }).catch(function () { $('#rep-status').textContent = 'Can\'t reach the laptop at ' + cfg.laptop + '. Is it on, on the same Wi-Fi?'; });
}
on('#rep-refresh', loadReports);
on('#rep-day', function () { App.download(laptopUrl('/api/farm/reports/live/day.xlsx'), 'Printer report last 24 hours.xlsx'); });
on('#rep-all', function () { App.download(laptopUrl('/api/farm/reports/live/all.xlsx'), 'Printer report all prints.xlsx'); });
on('#rep-csv', function () {
  App.download(laptopUrl('/api/farm/log.csv?tz=' + (-new Date().getTimezoneOffset()) + (farmId ? '&printer=' + farmId : '')), 'Printer log.csv');
});

// ------------------------------------------------------------------ settings
function fillSettings() {
  $('#s-printer').value = cfg.printer || '';
  $('#s-password').value = cfg.password || '';
  $('#s-laptop').value = cfg.laptop || '';
  $('#s-camera').value = cfg.camera || '';
  $('#s-version').textContent = cfg.version || '';
}
on('#s-save', function () {
  cfg.printer = $('#s-printer').value.trim().replace(/^https?:\/\//, '').replace(/\/.*$/, '');
  cfg.password = $('#s-password').value;
  cfg.laptop = $('#s-laptop').value.trim().replace(/^https?:\/\//, '').replace(/[:\/].*$/, '');
  cfg.camera = $('#s-camera').value.trim();
  App.saveSettings(JSON.stringify(cfg));
  online = null;
  $('#s-msg').textContent = 'Saved.';
  toast('Saved.');
});
on('[data-find]', function (el) {
  var what = el.getAttribute('data-find');
  $('#s-msg').textContent = what === 'printer' ? 'Looking for the printer on this Wi-Fi…' : 'Looking for the laptop on this Wi-Fi…';
  App.find(what);
});
window.onFound = function (what, host) {
  if (!host) { $('#s-msg').textContent = what === 'printer' ? 'No printer found on this Wi-Fi. Is the tablet on the printer\'s Wi-Fi?' : 'No laptop found. Is the slicer running on it, on this Wi-Fi?'; return; }
  $(what === 'printer' ? '#s-printer' : '#s-laptop').value = host;
  $('#s-msg').textContent = 'Found at ' + host + '. Press Save.';
};
on('#s-update', function () { App.checkUpdate(true); });

// ------------------------------------------------------------------ tabs
function showTab(name) {
  tab = name;
  $$('#tabs button').forEach(function (b) { b.classList.toggle('on', b.getAttribute('data-tab') === name); });
  $$('.tab').forEach(function (s) { s.classList.toggle('on', s.id === 'tab-' + name); });
  if (name === 'files') { loadFiles(); loadMacros(); }
  if (name === 'camera') startCamera(); else stopCamera();
  if (name === 'reports') loadReports();
  if (name === 'settings') fillSettings();
}
on('#tabs button', function (el) { showTab(el.getAttribute('data-tab')); });
window.goBack = function () { if (tab !== 'printer') { showTab('printer'); return true; } return false; };


// ------------------------------------------------------------------ in a browser / the Device tab (Printer Link)
function browserUpload(start) {
  if (!chosenFile) return;
  var name = chosenFile.name.replace(/[\\/:*?"<>|]+/g, '_'), target = '0:/gcodes/' + name;
  var x = new XMLHttpRequest();
  x.open('POST', '/printer/rr_upload?name=' + encodeURIComponent(target) + '&time=' + encodeURIComponent(new Date().toISOString().slice(0, 19)));
  x.upload.onprogress = function (e) { if (e.lengthComputable) onUpload(Math.round(100 * e.loaded / e.total)); };
  x.onload = function () {
    var j = {}; try { j = JSON.parse(x.responseText); } catch (e) { /* not JSON */ }
    if (x.status >= 400 || (j.err || 0) !== 0) { onUploadDone(false, j.error || 'The printer could not save the file (is its SD card in, with space?).'); return; }
    var usb = link && link.settings && link.settings.mode === 'usb';
    (start ? gcode('M32 "' + target + '"', true) : Promise.resolve()).then(function () {
      onUploadDone(true, usb ? (start ? 'Going to the printer over USB; it prints when it is there: ' : 'Going to the printer over USB: ') + name
                             : (start ? 'Printing ' : 'Saved on the printer: ') + name);
    }, function () { onUploadDone(false, 'The file is on the printer, but the print did not start.'); });
  };
  x.onerror = function () { onUploadDone(false, 'Sending failed: can\'t reach Printer Link.'); };
  x.send(chosenFile);
}

var link = null;
function linkStatus() {
  return fetch('/api/link', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (l) {
    link = l;
    cfg.camera = l.settings.camera || '';
    var s = l.sending;
    if (s) banner('Sending ' + s.name + ' to the printer over USB: ' + s.progress + '% (it prints when it is there, if you chose "Send and print").');
    else if (l.error) banner('Last USB send failed: ' + l.error);
    return l;
  }).catch(function () { return null; });
}
function setMode(mode) {
  $$('#c-mode button').forEach(function (b) { b.classList.toggle('on', b.getAttribute('data-mode') === mode); });
  $('#c-usb').classList.toggle('hidden', mode !== 'usb');
  $('#c-net').classList.toggle('hidden', mode !== 'network');
}
function loadPorts(selected) {
  return fetch('/api/ports', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (j) {
    var list = j.ports || [];
    $('#c-port').innerHTML = '<option value="">Find the Duet board by itself</option>' + list.map(function (p) {
      return '<option value="' + esc(p.port) + '"' + (p.port === selected ? ' selected' : '') + '>' + esc(p.port + ' · ' + p.name + (p.duet ? ' (Duet board)' : '')) + '</option>';
    }).join('');
  });
}
function fillConnection() {
  linkStatus().then(function (l) {
    if (!l) { $('#c-msg').textContent = 'Printer Link does not answer.'; return; }
    setMode(l.settings.mode || 'usb');
    $('#c-address').value = l.settings.address || '';
    $('#c-password').value = '';
    $('#c-password').placeholder = l.settings.password ? 'Saved (leave empty to keep it)' : 'Leave empty if there is none';
    $('#c-camera').value = l.settings.camera || '';
    loadPorts(l.settings.port);
    var ips = l.addresses || [];
    $('#c-addresses').innerHTML = ips.length ? ips.map(function (ip) {
      return '<div>Tablet app: printer address <b>' + esc(ip) + ':8195</b> · any browser: <b>http://' + esc(ip) + ':8195</b></div>';
    }).join('') : 'This computer is on no network now.';
  });
}
if (!tablet) {
  $('#tablet-settings').classList.add('hidden');
  $('#connection').classList.remove('hidden');
  $$('#tabs button').forEach(function (b) {
    if (b.getAttribute('data-tab') === 'reports') b.classList.add('hidden');
    if (b.getAttribute('data-tab') === 'settings') b.textContent = 'Connection';
  });
  $('#gcode-input').addEventListener('change', function () {
    chosenFile = this.files && this.files[0];
    if (chosenFile) onGcodePicked({ name: chosenFile.name, size: chosenFile.size });
  });
  on('#c-mode button', function (el) { setMode(el.getAttribute('data-mode')); });
  on('#c-ports', function () { loadPorts($('#c-port').value); });
  on('#c-save', function () {
    var mode = $('#c-mode button.on') ? $('#c-mode button.on').getAttribute('data-mode') : 'usb';
    var body = { mode: mode, port: $('#c-port').value, address: $('#c-address').value, camera: $('#c-camera').value };
    if ($('#c-password').value) body.password = $('#c-password').value;
    $('#c-msg').textContent = 'Saving…';
    fetch('/api/link', { method: 'POST', body: JSON.stringify(body) }).then(function (r) { return r.json(); }).then(function () {
      online = null;
      return poll1();
    }).then(function () {
      $('#c-msg').textContent = online ? 'Connected to the printer.' : 'Saved, but the printer does not answer yet.';
      fillConnection();
    });
  });
  var oldShow = showTab;
  showTab = function (name) { oldShow(name); if (name === 'settings') fillConnection(); };
  linkStatus();
  setInterval(function () { if (!document.hidden) linkStatus(); }, 2000);
}

fillSettings();
if (location.hash.length > 1 && $('#tab-' + location.hash.slice(1))) showTab(location.hash.slice(1));
loop();
if (cfg.laptop) setTimeout(function () { App.checkUpdate(false); }, 3000);
