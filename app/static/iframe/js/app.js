'use strict';

// ============================================================
// Safe DOM helpers
// ============================================================
function el(tag, attrs, children) {
  var node = document.createElement(tag);
  if (attrs) {
    Object.keys(attrs).forEach(function (k) {
      if (k === 'className') node.className = attrs[k];
      else if (k === 'style') node.setAttribute('style', attrs[k]);
      else node.setAttribute(k, attrs[k]);
    });
  }
  if (children) {
    if (!Array.isArray(children)) children = [children];
    children.forEach(function (c) {
      if (c === null || c === undefined) return;
      if (typeof c === 'string') node.appendChild(document.createTextNode(c));
      else node.appendChild(c);
    });
  }
  return node;
}

function text(str) { return document.createTextNode(String(str || '')); }

function clearEl(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

// ============================================================
// API helper
// ============================================================
var API = (function () {
  var _token = '';

  function request(method, path, data) {
    var opts = {
      method: method,
      headers: { 'Content-Type': 'application/json' }
    };
    if (_token) opts.headers.Authorization = 'Bearer ' + _token;
    if (data !== undefined) opts.body = JSON.stringify(data);

    return fetch(path, opts)
      .then(function (res) {
        // no valid session: replace the page with the "open again from Ecwid" message
        if (res.status === 401 || res.status === 403) {
          App.lock();
          return Promise.reject(new Error('locked'));
        }
        return res.json().then(function (json) {
          if (!res.ok) throw new Error('request failed');
          return json;
        });
      })
      .catch(function (err) {
        if (err.message !== 'locked') Toast.show(i18n('common.error'), 'error');
        throw err;
      });
  }

  return {
    setToken: function (token) { _token = token; },
    get: function (path) { return request('GET', path); },
    post: function (path, data) { return request('POST', path, data); },
    put: function (path, data) { return request('PUT', path, data); },
    del: function (path) { return request('DELETE', path); }
  };
})();

// ============================================================
// Toast notifications
// ============================================================
var Toast = (function () {
  function show(msg, type) {
    type = type || 'success';
    var container = document.getElementById('toast-container');
    var node = el('div', { className: 'toast toast-' + type }, String(msg));
    container.appendChild(node);
    setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); }, 3500);
  }
  return { show: show };
})();

// ============================================================
// i18n
// ============================================================
var _i18nData = {};

function i18n(key) { return _i18nData[key] || key; }

// translated text with {name} slots
function tf(key, values) {
  return i18n(key).replace(/\{(\w+)\}/g, function (m, name) { return name in values ? values[name] : m; });
}

// words a send or login failure in the page language, from the code the server returns
function errorText(data) {
  var code = data && (data.error_code || data.code);
  if (data && data.error_code === 'rejected') return tf('error.rejected', { code: data.code || '-' });
  return code && _i18nData['error.' + code] ? i18n('error.' + code) : i18n('common.error');
}

var TEST_MESSAGES = ['Test SMS from kwtSMS for Ecwid', 'رسالة تجريبية من kwtSMS لـ Ecwid'];

function applyI18n() {
  document.querySelectorAll('[data-i18n]').forEach(function (node) {
    var val = _i18nData[node.getAttribute('data-i18n')];
    if (val) node.textContent = val;
  });
  // the sample test message follows the language until the user writes their own
  var sample = document.getElementById('test_sms_message');
  if (sample && TEST_MESSAGES.indexOf(sample.value) !== -1 && _i18nData['gateway.test_message']) {
    sample.value = _i18nData['gateway.test_message'];
  }
}

// ============================================================
// App - Core
// ============================================================
var App = (function () {
  var _lang = 'en';

  function init() {
    var params = new URLSearchParams(window.location.search);
    var payload = params.get('payload');

    if (typeof EcwidApp !== 'undefined') {
      var appId = document.querySelector('meta[name="ecwid-app-id"]').content;
      EcwidApp.init({ app_id: appId, autoloadedflag: true, autoheight: true });
    }

    loadI18n(_lang).then(function () {
      // without a payload the first API call is refused, except in local development
      var login = payload
        ? API.post('/auth/session', { payload: payload }).then(function (res) {
          API.setToken(res.token);
          if (res.lang === 'ar') return switchLang('ar');
        })
        : API.get('/api/settings');
      login.then(function () {
        showApp();
        Settings.load();
        Gateway.loadSenderIDs();
        Logs.loadStats();
      }).catch(lock);
    });
  }

  function showApp() {
    document.getElementById('app-loading').style.display = 'none';
    document.getElementById('app-root').style.display = 'block';
  }

  function lock() {
    API.setToken('');
    document.getElementById('app-loading').style.display = 'none';
    document.getElementById('app-root').style.display = 'none';
    document.getElementById('app-locked').style.display = 'block';
  }

  function switchTab(name) {
    document.querySelectorAll('.tab-btn').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-tab') === name);
    });
    document.querySelectorAll('.tab-content').forEach(function (c) {
      c.classList.toggle('active', c.id === 'tab-' + name);
    });
    if (name === 'templates') Templates.load();
    if (name === 'logs') { Logs.load(); Logs.loadStats(); }
    if (name === 'integrations') Integrations.load();
    if (name === 'gateway') Gateway.loadCoverage();
  }

  function switchLang(lang) {
    _lang = lang;
    document.documentElement.setAttribute('lang', lang);
    document.documentElement.setAttribute('dir', lang === 'ar' ? 'rtl' : 'ltr');
    document.getElementById('btn-lang-en').classList.toggle('active', lang === 'en');
    document.getElementById('btn-lang-ar').classList.toggle('active', lang === 'ar');
    return loadI18n(lang).then(refresh);
  }

  // redraw what scripts build, data-i18n nodes are already done
  function refresh() {
    Integrations.redraw();
    Gateway.redraw();
    Templates.updateCounter();
    if (document.getElementById('app-root').style.display !== 'none') {
      Logs.loadStats();
      Logs.load();
    }
  }

  function loadI18n(lang) {
    return fetch('/static/i18n/' + lang + '.json')
      .then(function (r) { return r.json(); })
      .then(function (d) { _i18nData = d; applyI18n(); })
      .catch(function () {});
  }

  function getCurrentLang() { return _lang; }

  return { init: init, lock: lock, switchTab: switchTab, switchLang: switchLang, loadI18n: loadI18n, getCurrentLang: getCurrentLang };
})();

// ============================================================
// Settings
// ============================================================
var Settings = (function () {
  function load() {
    API.get('/api/settings').then(function (res) {
      var s = {};
      (res.settings || []).forEach(function (item) { s[item.key] = item.value; });
      setField('plugin_enabled', s.plugin_enabled === '1' || s.plugin_enabled === 'true');
      setField('test_mode', s.test_mode !== '0');
      setField('default_language', s.default_language || 'en');
      setField('admin_phones', s.admin_phones || '');
      setField('debug_enabled', s.debug_enabled === '1');
      Gateway.selectSender(s.kwtsms_sender_id || '');
      if (s.kwtsms_username) {
        showGatewayConnected();
        Gateway.loadStoredBalance();
      }
    }).catch(function () {});
  }

  function save() {
    API.put('/api/settings', {
      settings: [
        { key: 'plugin_enabled', value: getField('plugin_enabled') ? '1' : '0' },
        { key: 'test_mode', value: getField('test_mode') ? '1' : '0' },
        { key: 'default_language', value: getField('default_language') },
        { key: 'admin_phones', value: getField('admin_phones') }
      ]
    }).then(function () { Toast.show(i18n('common.success')); });
  }

  function saveSenderID() {
    var val = document.getElementById('kwtsms_sender_id').value;
    if (!val) return;
    API.put('/api/settings/kwtsms_sender_id', { value: val })
      .then(function () { Toast.show(i18n('common.success')); });
  }

  function showGatewayConnected() {
    var form = document.getElementById('gateway-form');
    var conn = document.getElementById('gateway-connected');
    if (form) form.style.display = 'none';
    if (conn) conn.style.display = 'flex';
  }

  function showGatewayForm() {
    var form = document.getElementById('gateway-form');
    var conn = document.getElementById('gateway-connected');
    if (form) form.style.display = 'block';
    if (conn) conn.style.display = 'none';
  }

  return { load: load, save: save, saveSenderID: saveSenderID, showGatewayForm: showGatewayForm };
})();

// ============================================================
// Gateway
// ============================================================
var Gateway = (function () {
  function login() {
    var username = document.getElementById('kwtsms_username').value.trim();
    var password = document.getElementById('kwtsms_password').value;
    if (!username || !password) { showError(i18n('gateway.missing_login')); return; }

    var btn = document.getElementById('btn-login');
    var label = btn.querySelector('span');
    btn.disabled = true;
    label.textContent = i18n('common.loading');

    API.post('/api/gateway/login', { username: username, password: password })
      .then(function (res) {
        if (res.success) {
          populateSenderIDs(res.sender_ids || []);
          updateBalance(res.balance);
          // Clear credential fields so username is not left visible in plain text (OBS-001)
          document.getElementById('kwtsms_username').value = '';
          document.getElementById('kwtsms_password').value = '';
          Settings.load();
          loadCoverage();
          hideError();
          Toast.show(i18n('gateway.connected'));
        } else {
          showError(errorText(res));
        }
      })
      .finally(function () {
        btn.disabled = false;
        label.textContent = i18n('gateway.login');
      });
  }

  function disconnect() {
    if (!confirm(i18n('common.confirm_delete'))) return;
    API.put('/api/settings/kwtsms_username', { value: '' })
      .then(function () { return API.put('/api/settings/kwtsms_password', { value: '' }); })
      .then(function () {
        Settings.showGatewayForm();
        updateBalance(undefined);
        showRefused(false);
        populateSenderIDs([]);
        var coverageEl = document.getElementById('coverage-list');
        if (coverageEl) { clearEl(coverageEl); coverageEl.appendChild(text(i18n('gateway.coverage_not_loaded'))); }
        Toast.show(i18n('gateway.disconnected'));
      });
  }

  function loadSenderIDs() {
    API.get('/api/gateway/senderids').then(function (res) {
      if (res.success && res.data) populateSenderIDs(res.data.sender_ids || []);
    }).catch(function () {});
  }

  var _sender = '';   // saved on the server
  var _balance;       // last figure shown
  var _coverage;      // last coverage answer

  function populateSenderIDs(ids) {
    var sel = document.getElementById('kwtsms_sender_id');
    if (!sel) return;
    var current = sel.value || _sender;
    clearEl(sel);
    sel.appendChild(el('option', { value: '', 'data-i18n': 'gateway.select_senderid' }, i18n('gateway.select_senderid')));
    ids.forEach(function (id) {
      sel.appendChild(el('option', { value: id }, String(id)));
    });
    selectSender(current);
  }

  // settings and the sender list arrive in any order, so both call this
  function selectSender(id) {
    var sel = document.getElementById('kwtsms_sender_id');
    if (id) _sender = id;
    var wanted = id || _sender;
    var found = Array.prototype.some.call(sel.options, function (o) { return o.value === wanted; });
    sel.value = found ? wanted : '';
  }

  function loadStoredBalance() {
    API.get('/api/gateway/balance/stored').then(function (res) {
      if (res.success && res.data) updateBalance(res.data.balance);
      showRefused(!!(res.data && res.data.login_refused));
    }).catch(function () {});
  }

  function showRefused(on) {
    document.getElementById('login-refused').style.display = on ? 'block' : 'none';
    document.getElementById('gateway-state').style.display = on ? 'none' : '';
    document.getElementById('gateway-connected').classList.toggle('success', !on);
  }

  function refreshBalance() {
    API.get('/api/gateway/balance').then(function (res) {
      if (res.balance !== undefined) updateBalance(res.balance);
      else Toast.show(i18n('common.error'), 'error');
      loadStoredBalance();
    }).catch(function () {});
  }

  function updateBalance(bal) {
    _balance = bal;
    var value = bal === undefined ? '--' : tf('gateway.credits', { n: bal });
    ['balance-display', 'gateway-balance-display'].forEach(function (id) {
      var node = document.getElementById(id);
      if (node) node.textContent = value;
    });
  }

  function loadCoverage() {
    API.get('/api/gateway/coverage').then(function (res) {
      _coverage = res;
      drawCoverage();
    }).catch(function () {});
  }

  function drawCoverage() {
    var container = document.getElementById('coverage-list');
    var res = _coverage;
    if (!container || !res) return;
    container.removeAttribute('data-i18n');
    clearEl(container);
    if (!res.success || !res.data || !res.data.coverage) {
      container.appendChild(text(i18n('gateway.coverage_not_loaded')));
      return;
    }
    var items = res.data.coverage;
    if (!items.length) {
      container.appendChild(text(i18n('gateway.coverage_empty')));
      return;
    }
    items.slice(0, 50).forEach(function (c) {
      var prefix = String(c.prefix || '');
      var name = _i18nData['country.' + prefix] || c.name || c.country || '';
      if (prefix && name === prefix) name = '+' + prefix;
      var cost = c.cost || c.price || '';
      container.appendChild(el('div', { className: 'coverage-item' }, [
        el('span', { dir: 'auto' }, String(name)),
        cost ? el('span', null, String(cost)) : null
      ]));
    });
  }

  function redraw() {
    updateBalance(_balance);
    drawCoverage();
    clearEl(document.getElementById('test-sms-result'));
  }

  function testSMS() {
    var phone = document.getElementById('test_sms_phone').value.trim();
    var message = document.getElementById('test_sms_message').value.trim();
    var senderEl = document.getElementById('kwtsms_sender_id');
    var sender_id = senderEl ? senderEl.value : '';
    if (!phone || !message || !sender_id) { Toast.show(i18n('gateway.missing_test'), 'error'); return; }

    var btn = document.getElementById('btn-test-sms');
    var resultEl = document.getElementById('test-sms-result');
    function show(ok, msg) {
      clearEl(resultEl);
      // token colours instead of named colours (follows theme override)
      var colour = ok ? 'var(--kwtsms-ok-text, #2e7d32)' : 'var(--kwtsms-danger-text, #c62828)';
      resultEl.appendChild(el('span', { style: 'color:' + colour }, msg));
    }
    btn.disabled = true;   // a second click must not send a second message
    clearEl(resultEl);
    resultEl.appendChild(text(i18n('gateway.sending')));

    API.post('/api/gateway/test-sms', { phone: phone, message: message, sender_id: sender_id })
      .then(function (res) {
        var data = res.data || {};
        if (res.success) show(true, i18n('gateway.sent_test'));
        else if (data.unknown) show(false, i18n('error.no_answer'));
        else show(false, tf('gateway.failed', { reason: errorText(data) }));
      })
      // the app itself did not answer, so whether the message left is not known
      .catch(function () { show(false, i18n('error.no_answer')); })
      .finally(function () { btn.disabled = false; loadStoredBalance(); });
  }

  function showError(msg) {
    var node = document.getElementById('gateway-error');
    if (node) { node.textContent = msg; node.style.display = 'block'; }
  }
  function hideError() {
    var node = document.getElementById('gateway-error');
    if (node) node.style.display = 'none';
  }

  return {
    login: login, disconnect: disconnect, loadSenderIDs: loadSenderIDs, selectSender: selectSender,
    loadStoredBalance: loadStoredBalance, refreshBalance: refreshBalance, loadCoverage: loadCoverage,
    redraw: redraw, testSMS: testSMS
  };
})();

// ============================================================
// Templates
// ============================================================
var Templates = (function () {
  var _currentLang = 'en';
  var _currentTemplateId = null;

  function load() {
    var eventType = document.getElementById('template-event-type').value;
    API.get('/api/templates?event_type=' + encodeURIComponent(eventType) + '&lang=' + _currentLang)
      .then(function (res) {
        var tpl = (res.templates || []).find(function (t) { return t.lang === _currentLang; });
        _currentTemplateId = tpl ? tpl.id : null;
        var ta = document.getElementById('template-body');
        ta.value = tpl ? tpl.body : '';
        updateCounter();
        document.getElementById('template-preview').style.display = 'none';
      }).catch(function () {});
  }

  function switchLang(lang) {
    _currentLang = lang;
    document.getElementById('tmpl-lang-en').classList.toggle('active', lang === 'en');
    document.getElementById('tmpl-lang-ar').classList.toggle('active', lang === 'ar');
    var dir = lang === 'ar' ? 'rtl' : 'ltr';
    document.getElementById('template-body').setAttribute('dir', dir);
    document.getElementById('preview-text').setAttribute('dir', dir);
    load();
  }

  function save() {
    var eventType = document.getElementById('template-event-type').value;
    var body = document.getElementById('template-body').value;
    if (!body.trim()) { Toast.show(i18n('templates.empty'), 'error'); return; }
    var fn = _currentTemplateId
      ? API.put('/api/templates/' + _currentTemplateId, { body: body })
      : API.post('/api/templates', { event_type: eventType, lang: _currentLang, body: body });
    fn.then(function (res) {
      if (res.success !== false) { Toast.show(i18n('common.success')); load(); }
      else { Toast.show(i18n('common.error'), 'error'); }
    });
  }

  function preview() {
    var body = document.getElementById('template-body').value;
    API.post('/api/templates/preview', { body: body, lang: _currentLang, event_type: document.getElementById('template-event-type').value }).then(function (res) {
      var previewEl = document.getElementById('template-preview');
      var previewText = document.getElementById('preview-text');
      previewText.textContent = res.preview || '';
      previewEl.style.display = 'block';
    });
  }

  function insertPlaceholder(ph) {
    var ta = document.getElementById('template-body');
    var s = ta.selectionStart, e = ta.selectionEnd, v = ta.value;
    ta.value = v.slice(0, s) + ph + v.slice(e);
    ta.selectionStart = ta.selectionEnd = s + ph.length;
    ta.focus();
    updateCounter();
  }

  function updateCounter() {
    var text = document.getElementById('template-body').value;
    var isAr = _currentLang === 'ar' || /[\u0600-\u06FF]/.test(text);
    var first = isAr ? 70 : 160;
    var concat = isAr ? 67 : 153;
    var len = text.length;
    var pages = len <= first ? (len > 0 ? 1 : 0) : Math.ceil(len / concat);
    var remaining = len <= first ? (first - len) : (concat - (len % concat)) % concat;

    var counterEl = document.getElementById('char-counter');
    counterEl.textContent = tf('templates.counter',
      { len: len, max: pages <= 1 ? first : pages * concat, pages: pages || 1 });
    counterEl.className = 'char-counter' + (remaining <= 10 && remaining > 0 ? ' near-limit' : '') +
      (pages > 7 ? ' over-limit' : '');
  }

  return { load: load, switchLang: switchLang, save: save, preview: preview, insertPlaceholder: insertPlaceholder, updateCounter: updateCounter };
})();

// ============================================================
// Integrations
// ============================================================
var Integrations = (function () {
  var _events = [
    { key: 'order.created', label: 'integrations.order_created' },
    { key: 'order.payment_updated', label: 'integrations.payment_updated' },
    { key: 'order.fulfillment_updated', label: 'integrations.fulfillment_updated' }
  ];
  var _configs = {};

  // keep unsaved choices when the language changes
  function redraw() {
    _events.forEach(function (ev) {
      var enabledEl = document.getElementById('int-enabled-' + ev.key);
      var recipientEl = document.getElementById('int-recipient-' + ev.key);
      if (!enabledEl || !recipientEl) return;
      _configs[ev.key] = { enabled: enabledEl.checked, recipient: recipientEl.value };
    });
    if (document.getElementById('int-enabled-' + _events[0].key)) render();
  }

  function load() {
    API.get('/api/settings').then(function (res) {
      var s = {};
      (res.settings || []).forEach(function (item) { s[item.key] = item.value; });
      _events.forEach(function (ev) {
        try { _configs[ev.key] = s['integration_' + ev.key] ? JSON.parse(s['integration_' + ev.key]) : {}; }
        catch (e) { _configs[ev.key] = {}; }
      });
      render();
    });
  }

  function makeRecipientSelect(evKey, current) {
    var opts = [
      { value: 'customer', label: 'integrations.recipient_customer' },
      { value: 'admin', label: 'integrations.recipient_admin' },
      { value: 'both', label: 'integrations.recipient_both' }
    ];
    var sel = el('select', { className: 'field-select', id: 'int-recipient-' + evKey });
    opts.forEach(function (o) {
      var opt = el('option', { value: o.value }, i18n(o.label));
      if (o.value === current) opt.setAttribute('selected', '');
      sel.appendChild(opt);
    });
    return sel;
  }

  function render() {
    var container = document.getElementById('integrations-list');
    if (!container) return;
    clearEl(container);

    _events.forEach(function (ev) {
      var cfg = _configs[ev.key] || {};
      // no saved choice = the app sends nothing for this event, so show it off
      var enabled = cfg.enabled === true;
      var recipient = cfg.recipient || 'both';

      var checkbox = el('input', { type: 'checkbox', id: 'int-enabled-' + ev.key });
      if (enabled) checkbox.setAttribute('checked', '');

      var toggle = el('label', { className: 'toggle-switch' }, [checkbox, el('span', { className: 'toggle-slider' })]);

      var header = el('div', { className: 'integration-card-header' }, [
        el('span', { className: 'integration-title' }, i18n(ev.label)),
        toggle
      ]);

      var recipientRow = el('div', { className: 'fieldset-row' }, [
        el('label', { className: 'field-label' }, i18n('integrations.recipient')),
        makeRecipientSelect(ev.key, recipient)
      ]);

      container.appendChild(el('div', { className: 'integration-card' }, [header, recipientRow]));
    });
  }

  function save() {
    Promise.all(_events.map(function (ev) {
      var enabledEl = document.getElementById('int-enabled-' + ev.key);
      var recipientEl = document.getElementById('int-recipient-' + ev.key);
      var config = JSON.stringify({
        enabled: enabledEl ? enabledEl.checked : true,
        recipient: recipientEl ? recipientEl.value : 'both'
      });
      return API.put('/api/settings/integration_' + ev.key, { value: config });
    })).then(function () { Toast.show(i18n('common.success')); });
  }

  return { load: load, save: save, redraw: redraw };
})();

// ============================================================
// Logs
// ============================================================
var Logs = (function () {
  var _offset = 0;
  var _limit = 25;

  function load(reset) {
    if (reset !== false) _offset = 0;
    var status = document.getElementById('filter-status').value;
    var evType = document.getElementById('filter-event').value;
    var params = '?limit=' + _limit + '&offset=' + _offset;
    if (status) params += '&status=' + encodeURIComponent(status);
    if (evType) params += '&event_type=' + encodeURIComponent(evType);

    API.get('/api/logs' + params).then(function (res) {
      var logs = res.logs || [];
      var total = res.total || 0;
      var tbody = document.getElementById('logs-tbody');

      if (_offset === 0) clearEl(tbody);
      if (!logs.length && _offset === 0) {
        document.getElementById('logs-empty').style.display = 'block';
        document.getElementById('btn-load-more').style.display = 'none';
        return;
      }
      document.getElementById('logs-empty').style.display = 'none';
      logs.forEach(function (log) { tbody.appendChild(buildRow(log)); });

      _offset += logs.length;
      document.getElementById('btn-load-more').style.display = _offset < total ? 'block' : 'none';
    });
  }

  function eventName(type) {
    var key = type === 'test' ? 'event.test' : 'integrations.' + String(type || '').replace('order.', '');
    if (type === 'order.created') key = 'integrations.order_created';
    return _i18nData[key] || String(type || '');
  }

  function statusName(status) {
    return _i18nData['status.' + status] || String(status || '');
  }

  // The server stores UTC; show the time of the person's own device
  function localTime(utc) {
    var d = new Date(String(utc || '').replace(' ', 'T') + 'Z');
    if (isNaN(d)) return String(utc || '');
    function two(n) { return (n < 10 ? '0' : '') + n; }
    return d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate()) + ' ' + two(d.getHours()) + ':' + two(d.getMinutes());
  }

  function buildRow(log) {
    var badge = el('span', { className: 'badge badge-' + (log.status || 'pending') }, statusName(log.status));
    var date = localTime(log.created_at);
    var msg = String(log.message || '');
    if (msg.length > 50) msg = msg.slice(0, 50) + '...';

    function cell(key, child) {
      return el('td', { 'data-label': i18n(key) }, [child]);
    }
    var tr = el('tr', { style: 'cursor:pointer' }, [
      cell('logs.date', el('bdi', { dir: 'ltr' }, date)),
      cell('logs.recipient', el('bdi', { dir: 'ltr' }, String(log.recipient || ''))),
      cell('logs.event', el('span', null, eventName(log.event_type))),
      cell('logs.status', badge),
      cell('logs.message', el('div', null, [
        el('div', { dir: 'auto' }, msg),
        log.status === 'unknown' ? el('div', { className: 'log-note' }, i18n('error.no_answer')) : null
      ]))
    ]);
    tr.addEventListener('click', function () { expand(log); });
    return tr;
  }

  function expand(log) {
    var note = log.status === 'unknown' ? i18n('error.no_answer') + '\n\n' : '';
    var info = note + i18n('logs.message') + ':\n' + (log.message || '') +
      '\n\n' + i18n('logs.api_response') + ':\n' + (log.api_response || '-') +
      '\n\n' + i18n('logs.msg_id') + ': ' + (log.msg_id || '-') +
      '\n' + i18n('logs.points') + ': ' + (log.points_charged || 0) +
      '\n' + i18n('logs.balance_after') + ': ' + (log.balance_after || 0);
    alert(info);
  }

  function loadMore() { load(false); }

  function loadStats() {
    API.get('/api/logs/stats').then(function (res) {
      var container = document.getElementById('logs-stats');
      if (!container) return;
      clearEl(container);
      [
        { label: i18n('stats.total'), val: res.total },
        { label: i18n('status.sent'), val: res.sent },
        { label: i18n('status.test'), val: res.test },
        { label: i18n('status.failed'), val: res.failed },
        { label: i18n('status.unknown'), val: res.unknown },
        { label: i18n('stats.today'), val: res.today }
      ].forEach(function (s) {
        container.appendChild(el('div', { className: 'stat-item' }, [
          el('span', { className: 'stat-value' }, String(s.val)),
          el('span', { className: 'stat-label' }, s.label)
        ]));
      });
    }).catch(function () {});
  }

  function clear() {
    if (!confirm(i18n('common.confirm_delete'))) return;
    API.del('/api/logs?older_than_days=0').then(function () {
      Toast.show(i18n('logs.cleared'));
      load();
      loadStats();
    });
  }

  function toggleDebug() {
    var enabled = document.getElementById('debug_enabled').checked;
    API.put('/api/settings/debug_enabled', { value: enabled ? '1' : '0' })
      .then(function () { Toast.show(i18n('common.success')); });
  }

  return { load: load, loadMore: loadMore, loadStats: loadStats, clear: clear, expand: expand, toggleDebug: toggleDebug };
})();

// ============================================================
// Help
// ============================================================
var Help = (function () {
  function toggle(id) {
    var body = document.getElementById('acc-' + id);
    if (body) body.classList.toggle('open');
  }
  return { toggle: toggle };
})();

// ============================================================
// Field helpers
// ============================================================
function getField(id) {
  var node = document.getElementById(id);
  if (!node) return '';
  return node.type === 'checkbox' ? node.checked : (node.value || '');
}

function setField(id, val) {
  var node = document.getElementById(id);
  if (!node) return;
  if (node.type === 'checkbox') node.checked = !!val;
  else node.value = val || '';
}
