/* Standalone ASCENT Netrunner widget.
 *
 * Ported from Ascent Control's app.js Netrunner page (renderNetrunner,
 * netrunnerPanel, netrunnerWifiPanel, netrunnerUsbHandoffPanel, nrRtspPanel,
 * netrunnerBootModal, bindNetrunner). It is self-contained: the shared view
 * helpers are inlined, the receiver document is read from this widget's own
 * loopback server at GET /status, and every action posts to /api/netrunner/*.
 */
'use strict';

if(window.parent!==window){
  document.documentElement.dataset.embedded='true';
}

/* --- inlined shared helpers (from app.js) --------------------------------- */
const $ = sel => document.querySelector(sel);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const t = v => v;
const safeErr = v => {
  const x = String(v ?? '').replace(/[A-Z]:\\[^:\r\n]+/gi, '<local-path>')
    .replace(/\\\\[^:\r\n]+/g, '<network-path>');
  if (/failed to fetch/i.test(x)) return 'LOCAL RUNTIME REQUEST FAILED';
  return x.slice(0, 240);
};
const humanError = v => {
  if (v && typeof v === 'object') return humanError(v.message || v.error || '');
  const raw = String(v ?? '').trim();
  return raw ? safeErr(raw) : 'Something went wrong, and no reason was given.';
};
const val = (text, cls = '') => ({ __kv: 'styled', text, cls });
function valText(v, cls) {
  if (v && v.__kv === 'styled') return `<span class="${esc(v.cls || '')}">${esc(t(v.text ?? '—'))}</span>`;
  return `<span class="${esc(cls || '')}">${esc(t(v ?? '—'))}</span>`;
}
function kv(k, v, mono = true) {
  const tag = mono ? 'code' : 'span';
  const inner = (v && v.__kv === 'styled')
    ? `<${tag} class="${esc(v.cls)}">${esc(t(v.text ?? '—'))}</${tag}>`
    : `<${tag}>${esc(t(v ?? '—'))}</${tag}>`;
  return `<div class="kv"><span>${esc(t(k))}</span>${inner}</div>`;
}
function kvControl(k, html) {
  return `<div class="kv"><span>${esc(k)}</span><span class="kv-control">${html}</span></div>`;
}
function panel(title, body) {
  return `<div class="panel"><div class="panel-title">${esc(t(title))}</div><div class="panel-body">${body}</div></div>`;
}
function notice(text, cls = '') { return `<div class="notice ${cls}">${esc(t(text))}</div>`; }
function loadingValues() { return '<div class="empty">LOADING VALUES…</div>'; }
function advancedOn() { return $('#advanced')?.checked === true; }

/* --- widget state --------------------------------------------------------- */
const state = {
  netrunner: null, netrunnerLoading: false, netrunnerRequest: null,
  netrunnerBusy: null, netrunnerSteps: null, netrunnerError: null,
  nrAsk: null, nrAskError: null, nrJoin: null, nrJoinError: null,
  nrScan: null, nrScanNote: null, nrUi: null, nrBoot: null, nrBootError: null,
  nrConfirmReset: false, nrFwdError: null, nrStartupResult: null,
  nrEmbeddedStartup: null, nrEmbeddedStartupBusy: false, nrStartupDraft: null, nrStartupSaveResult: null,
  nrWifiSetupOpen: false, nrWifiSetupMode: null, nrWifiSetupError: null, nrEmbeddedAp: null, nrEmbeddedApChannels: null, nrEmbeddedApChannelError: null, nrClientLinkResult: null, nrClientJoin: null,
  nrRtspSettings: null, nrRtspBusy: null, nrRtspError: null, nrRtspDraft: null, nrRtspResult: null,
  nrHandoffBusy: false, nrHandoffResult: null, epoch: 0,
};
function invalidateNetrunnerRead() {
  state.nrUsbResult = null;
  state.epoch += 1;
  state.netrunner = null; state.netrunnerRequest = null; state.netrunnerLoading = false;
}

/* --- fetch helpers -------------------------------------------------------- */
async function getJson(url, timeout = 45000) {
  const response = await fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(timeout) });
  const data = await response.json();
  return { ok: response.ok, data };
}
async function post(route, body) {
  const response = await fetch('/api/netrunner/' + route, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
  return { ok: response.ok, data: await response.json() };
}

async function reloadNetrunner() {
  if (state.netrunnerLoading || state.nrUsbSaving) return;
  const request = { epoch: state.epoch };
  state.netrunnerRequest = request; state.netrunnerLoading = true;
  try {
    const { ok, data } = await getJson('/status');
    if (state.netrunnerRequest !== request || request.epoch !== state.epoch) return;
    const session = data?.runtime_capabilities?.receiver_session;
    const last = state.nrUsbResult?.session;
    if (ok && last && ((session?.receiver_id && last.receiver_id !== session.receiver_id) ||
        (session?.boot_id && last.boot_id !== session.boot_id)))
      state.nrUsbResult = null;
    state.netrunner = (ok && data && !data.error)
      ? data
      : { reachable: false, reason: data?.reason || data?.message || data?.error || 'Network status could not be read.' };
  } catch {
    if (state.netrunnerRequest === request && request.epoch === state.epoch)
      state.netrunner = { reachable: false, reason: 'Network status could not be read.' };
  } finally {
    if (state.netrunnerRequest === request) {
      state.netrunnerRequest = null; state.netrunnerLoading = false; render();
    }
  }
}

function wifiOperation(status, id, legacy) {
  const contract = status.runtime_capabilities;
  if (!contract) return legacy === true;
  return contract.schema === 'ascent.widget.runtime-capabilities.v1' &&
    !!contract.receiver_session?.receiver_id && !!contract.receiver_session?.boot_id &&
    contract.operations?.[id]?.available === true;
}

/* --- NETWORK + top-level page --------------------------------------------- */
// Caddx's established default access-point passphrase. Pre-filled for a new WAP
// so the receiver works out of the box like the stock product; the operator can
// change it. Client mode never defaults a passphrase -- that belongs to the
// network being joined.
const NR_DEFAULT_AP_PASSPHRASE = '12345678';

function vrxUsbPolicy(d) {
  const profile = d.runtime_capabilities?.receiver_profile;
  return profile?.status === 'matched' && profile.definition_id === 'vrx.classic' &&
    d.device_name === 'Ascent_VRX' && !!d.classic_phone_handoff;
}

function wifiCredentials(ssidId, passwordId, ssid, initial, disabled) {
  return `<label>Network name <input id="${ssidId}" class="text-input" required maxlength="32"
      autocomplete="off" value="${esc(ssid)}"${disabled}></label>
    <label>WPA2 passphrase <input id="${passwordId}" class="text-input" type="password"
      autocomplete="off" minlength="8" maxlength="63" required
      placeholder="${initial || !ssid ? '8 to 63 characters' : 'Re-enter to save changes'}"
      value="${initial ? esc(NR_DEFAULT_AP_PASSPHRASE) : ''}"${disabled}></label>`;
}

function vrxNextTimeout(policy) {
  const seconds = policy?.usb_timeout_seconds;
  return Number.isInteger(seconds) && seconds !== 45 ? seconds : 60;
}

function vrxStartupControls(d, client = false) {
  const policy = d.classic_phone_handoff.automatic_wifi;
  const busy = state.netrunnerBusy ? ' disabled' : '';
  let html = notice(client
    ? 'The computer and Wi-Fi share one USB connection. Enter a 2.4 GHz WPA2 network. The receiver joins after the USB timeout on the next boot. Scanning is unavailable over USB.'
    : 'USB takes priority. When no computer is detected for the selected timeout after boot, the receiver starts its Wi-Fi access point.');
  if (!policy) return html + notice('This desktop build can read the card but cannot configure automatic Wi-Fi.');
  const saved = policy.enabled === true ? 'Enabled' : policy.enabled === false ? 'Disabled' : 'Not verified';
  html += kv('Automatic Wi-Fi', saved, false);
  if (policy.installed && policy.mode)
    html += kv('Saved mode', policy.mode === 'CLIENT' ? 'Client' : 'Access point', false);
  if (policy.installed && Number.isInteger(policy.usb_timeout_seconds))
    html += kv('Saved USB timeout', policy.usb_timeout_seconds + ' s', false);
  if (policy.installed && policy.usb_timeout_seconds === 45)
    html += notice('The next save uses 60 s. Change the timeout in Advanced to override it.');
  else if (policy.installed && policy.usb_timeout_seconds !== 60 && Number.isInteger(policy.usb_timeout_seconds))
    html += notice('To restore the 60 s default, set USB connection timeout to 60 in Advanced before saving.');
  if (!wifiOperation(d, 'wifi.usb.policy'))
    return html + notice(policy.message || 'Refresh Network to verify the receiver and microSD card.');
  const timeout = vrxNextTimeout(policy);
  let fields = wifiCredentials('nrUsbName', 'nrUsbPassword', client ? '' : netrunnerDefaultSsid(),
    !client && (!policy.installed || policy.enabled === false || policy.mode === 'CLIENT'), busy);
  if (client) fields += `<label><input id="nrUsbHidden" type="checkbox"${busy}> Hidden network</label>`;
  if (advancedOn())
    fields += kvControl('USB connection timeout (s)', `<input id="nrUsbSeconds" type="number" min="5" max="600" step="1" value="${timeout}"${busy}>`);
  if (policy.rtsp_supported === true) {
    fields += `<label><input id="nrUsbRtsp" type="checkbox"${policy.rtsp_enabled === true ? ' checked' : ''}${busy}> Start RTSP on the next and subsequent boots</label>`;
    fields += notice('Save and Enable applies this choice with Wi-Fi. Clear it and save again to remove RTSP startup. Use a trusted network. Anyone on it may view the feed. Streaming may interrupt SD recording.');
  }
  html += `<form id="nrUsbPolicy">${fields}
    <button class="action" id="nrUsbSave" type="button"${busy}>SAVE AND ENABLE ON NEXT BOOT</button>
    ${policy.enabled ? `<button class="secondary" id="nrUsbDisable" type="button"${busy}>DISABLE AUTOMATIC WI-FI</button>` : ''}
  </form>`;
  return html;
}

function bindVrxUsbPolicy() {
  const form = $('#nrUsbPolicy');
  const d = state.netrunner;
  if (!form || !d || !vrxUsbPolicy(d) || !wifiOperation(d, 'wifi.usb.policy')) return;
  const boot = d.runtime_capabilities.receiver_session.boot_id;
  const client = state.nrWifiSetupMode === 'CLIENT';
  if (client && !wifiOperation(d, 'wifi.client.startup')) return;
  form.addEventListener('input', () => { form.dataset.edited = '1'; });
  const save = async enabled => {
    if (state.netrunnerBusy || d !== state.netrunner || (enabled && !form.reportValidity())) return;
    const request = {enabled, expected_boot_id:boot};
    if (enabled) {
      const field = $('#nrUsbSeconds');
      Object.assign(request, {usb_timeout_seconds:field ? Number(field.value) : vrxNextTimeout(d.classic_phone_handoff?.automatic_wifi),
        ssid:$('#nrUsbName').value, passphrase:$('#nrUsbPassword').value});
      if (d.classic_phone_handoff.automatic_wifi.rtsp_supported === true) {
        const option = $('#nrUsbRtsp');
        if (!option) return;
        request.rtsp_enabled = option.checked;
      }
      if (client) Object.assign(request, {mode:'CLIENT', hidden:$('#nrUsbHidden').checked});
      else request.channel = 6;
    }
    $('#nrUsbPassword').value = '';
    // A periodic read started before the click must not discard the receipt.
    state.netrunnerRequest = null;
    state.netrunnerLoading = false;
    state.netrunnerBusy = enabled ? 'Saving Wi-Fi startup…' : 'Disabling automatic Wi-Fi…';
    const session = d.runtime_capabilities.receiver_session;
    state.nrUsbSaving = true;
    state.nrUsbResult = null;
    render();
    try {
      const {ok, data} = await post('startup/usb-policy', request);
      if (state.netrunner !== d) return;
      const confirmed = ok && data.ok === true && data.enabled === enabled &&
        (!Object.hasOwn(request,'rtsp_enabled') || data.rtsp_enabled === request.rtsp_enabled) &&
        (!enabled || (data.usb_timeout_seconds === request.usb_timeout_seconds &&
          (client ? data.mode === 'CLIENT' : data.mode == null || data.mode === 'AP')));
      state.nrUsbResult = {session, ok:confirmed, text:confirmed ? (enabled ?
        (client ? 'Client' : 'Access point') + ' saved and enabled. Restart without a USB host. Wi-Fi starts after ' + request.usb_timeout_seconds + ' seconds.'
        + (request.rtsp_enabled === true ? ' RTSP startup saved. Verify after restart.' :
          request.rtsp_enabled === false ? ' RTSP startup is off for next boot.' : '') : 'Automatic Wi-Fi disabled.') :
        (!data.ok && data.message) || 'Save unconfirmed. Refresh Network before retrying.'};
    } catch {
      if (state.netrunner === d) state.nrUsbResult = {session, ok:false, text:'Save unconfirmed. Refresh Network before retrying.'};
    } finally {
      state.nrUsbSaving = false;
      delete request.passphrase;
      state.netrunnerBusy = null;
      if (state.netrunner === d) { render(); await reloadNetrunner(); }
      render();
    }
  };
  // Embedded views disallow native form submission. Dispatch through the
  // reviewed API directly, retaining the same browser validation in save().
  form.addEventListener('submit', event => event.preventDefault());
  $('#nrUsbSave')?.addEventListener('click', () => void save(true));
  $('#nrUsbDisable')?.addEventListener('click', () => void save(false));
}

function netrunnerPanel() {
  const d = state.netrunner;
  if (d === null && !state.netrunnerLoading && !state.netrunnerBusy) reloadNetrunner();
  if (!d) return (state.netrunnerBusy ? panel('NETWORK', kv('Operation', state.netrunnerBusy, false)) : loadingValues());

  let b = `<div class="toolbar"><button class="secondary" id="nrRefresh" ${state.netrunnerLoading || state.netrunnerBusy ? 'disabled' : ''}>REFRESH NETWORK</button></div>`;
  if (state.nrUsbSaving) b += `<p role="status">${esc(state.netrunnerBusy)}</p>`;
  if (state.nrUsbResult) b += notice('Last startup request — ' + state.nrUsbResult.text,
    state.nrUsbResult.ok ? '' : 'error');
  if (!d.reachable) {
    b += kv('Receiver', val('NOT READ', 'warnc'), false)
      + notice(d.reason || 'The receiver could not be read.');
    return panel('NETWORK', b) + netrunnerUsbHandoffPanel(d) + nrRtspPanel();
  }

  const contract = d.runtime_capabilities;
  const profile = contract?.receiver_profile;
  if (contract?.schema === 'ascent.widget.runtime-capabilities.v1' &&
      contract.receiver_session?.receiver_id && contract.receiver_session?.boot_id &&
      profile?.status === 'matched' && [profile.family, profile.definition_id, profile.definition_revision]
        .every(value => typeof value === 'string' && value.length > 0) &&
      (profile.variant == null || (typeof profile.variant === 'string' && profile.variant))) {
    b += kv('Receiver profile', vrxUsbPolicy(d) ? 'Ascent VRX' : [profile.family, profile.variant].filter(Boolean).join(' ').toUpperCase(), false);
  }
  const all = ((d.observed || {}).interfaces) || [];
  const KNOWN = { wlan0: 'Wi-Fi', eth0: 'Wired network', usb0: 'USB to this computer' };
  const ifs = all.filter(i => KNOWN[i.name]);
  if (ifs.length) {
    b += `<table><thead><tr><th>CONNECTION</th><th></th><th>ADDRESS</th></tr></thead><tbody>`
      + ifs.map(i => `<tr><td>${esc(KNOWN[i.name])}</td>`
        + `<td>${valText(i.up ? 'ON' : 'OFF', i.up ? 'okc' : 'muted')}</td>`
        + `<td>${i.address ? esc(i.address.split('/')[0]) : '<span class="muted">none</span>'}</td></tr>`).join('')
      + `</tbody></table>`;
    const hidden = all.length - ifs.length;
    if (hidden > 0 && advancedOn())
      b += `<p class="muted">${hidden} internal interface${hidden === 1 ? '' : 's'} not shown: `
        + `${all.filter(i => !KNOWN[i.name]).map(i => esc(i.name)).join(', ')}.</p>`;
  } else {
    b += notice('No network connections were reported by the receiver.');
  }
  if (d.network_read_only) {
    const modes={AP:'ACCESS POINT',CLIENT:'CLIENT'};
    // A reported AP is evidence for display only. It conveys no ownership or stop permission.
    const observedAp=d.observed_wifi_mode==null && d.observed_access_point?.state==='enabled' &&
      d.observed_access_point.interface==='wlan0' && contract?.schema==='ascent.widget.runtime-capabilities.v1' &&
      contract.receiver_session?.receiver_id && contract.receiver_session?.boot_id;
    const usbStartup = vrxUsbPolicy(d) ? d.classic_phone_handoff.automatic_wifi : null;
    const mode=Object.hasOwn(modes,d.observed_wifi_mode)?modes[d.observed_wifi_mode]:
      observedAp?'ACCESS POINT':usbStartup?.usb_held===true?'OFF · USB connected':usbStartup?.radio_idle===true?'OFF':'NOT READ';
    const wifi=d.observed_wifi||{};
    let details=kv('Mode',mode,false);
    if (usbStartup?.installed && Object.hasOwn(modes,usbStartup.mode)) {
      details += kv('Saved mode',usbStartup.mode==='AP'?'Access point':'Client',false);
      details += kv('Automatic Wi-Fi',usbStartup.enabled?'Enabled':'Disabled',false);
      if (Number.isInteger(usbStartup.usb_timeout_seconds))
        details += kv('Saved USB timeout',usbStartup.usb_timeout_seconds+' s',false);
    }
    if (usbStartup?.message && !state.nrWifiSetupOpen) details += notice(usbStartup.message);
    if (d.observed_wifi_mode === 'CLIENT') {
      const status = wifi.associated === true ? val('CONNECTED', 'okc')
        : wifi.associated === false ? val('DISCONNECTED', 'muted') : val('NOT OBSERVED', 'muted');
      details += kv('Client link', status, false);
      if (wifi.associated === true) {
        const wifiInterface = ifs.find(network => network.name === 'wlan0');
        const ipv4 = (wifiInterface?.addresses || []).map(address => address.split('/')[0])
          .filter(address => {
            const octets = address.split('.');
            return octets.length === 4 && octets.every(part => /^[0-9]{1,3}$/.test(part) && Number(part) <= 255)
              && Number(octets[0]) !== 0 && Number(octets[0]) !== 127 && Number(octets[0]) < 224;
          });
        details += kv('Wi-Fi IPv4', ipv4.length ? ipv4.join(', ') : val('NOT OBSERVED', 'muted'), false);
      }
    }
    if (d.observed_wifi_mode === 'AP') {
      const count = wifi.associated_clients;
      details += kv('Connected clients', Number.isInteger(count) && count >= 0
        ? String(count) : val('NOT OBSERVED', 'muted'), false);
    }
    if(wifi.ssid)details+=kv('Network',wifi.ssid,false);
    if(Number.isInteger(wifi.channel))details+=kv('Channel',String(wifi.channel),false);
    if(Number.isInteger(wifi.width_mhz))details+=kv('Channel width',wifi.width_mhz+' MHz',false);
    const canSetUpWifi = d.wifi_prepare_available || d.ap_channel_read_available || d.client_join_available || d.scan_available ||
      d.client_disconnect_available || d.client_reconnect_available || d.ap_stop_available;
    const usb = vrxUsbPolicy(d);
    if (usb || canSetUpWifi) {
      details += `<div class="toolbar"><button class="secondary" id="nrWifiSetup" type="button"
        aria-expanded="${state.nrWifiSetupOpen}"${state.netrunnerBusy ? ' disabled' : ''}>
        ${state.nrWifiSetupOpen ? 'CLOSE WI-FI SETUP' : 'SET UP WI-FI'}</button></div>`;
    } else {
      details += notice('Wi-Fi setup is unavailable for this receiver.');
    }
    if (state.nrWifiSetupOpen) {
      const busy = state.netrunnerBusy ? ' disabled' : '';
      const startupClient = usb && wifiOperation(d, 'wifi.client.startup');
      const clientAvailable = startupClient || wifiOperation(d, 'wifi.client.prepare', d.wifi_prepare_available) ||
        wifiOperation(d, 'wifi.client.scan', d.scan_available);
      const apAvailable = usb ? wifiOperation(d, 'wifi.usb.policy') :
        wifiOperation(d, 'wifi.ap.channels', d.ap_channel_read_available) &&
        (d.observed_wifi_mode === 'AP' || wifiOperation(d, 'wifi.ap.prepare', d.wifi_prepare_available));
      details += notice('Use a 2.4 GHz Wi-Fi network.');
      details += `<div class="toolbar">
        <button class="secondary" id="nrSetupClient" type="button"
          aria-pressed="${state.nrWifiSetupMode === 'CLIENT'}"${clientAvailable ? busy : ' disabled'}>CLIENT · JOIN A NETWORK</button>
        <button class="secondary" id="nrSetupAp" type="button"
          aria-pressed="${state.nrWifiSetupMode === 'AP'}"${apAvailable ? busy : ' disabled'}>AP · CREATE AN ACCESS POINT</button>
      </div>`;
      if (usb && !clientAvailable && wifiOperation(d, 'wifi.usb.policy'))
        details += notice('This installation supports access point startup only. Joining an existing network is unavailable.');
      if (usb && !apAvailable)
        details += notice(d.classic_phone_handoff.automatic_wifi?.message || 'Refresh Network to verify the receiver and microSD card.');
      if (state.netrunnerBusy && !state.nrUsbSaving) details += `<p role="status">${esc(state.netrunnerBusy)}</p>`;
      if (state.nrWifiSetupError) details += notice(state.nrWifiSetupError, 'error');
      if (state.nrWifiSetupMode === 'CLIENT' && startupClient) {
        details += vrxStartupControls(d, true);
      } else if (state.nrWifiSetupMode === 'CLIENT') {
        if(wifiOperation(d, 'wifi.client.scan', d.scan_available)){
          details+=`<div class="toolbar"><button class="secondary" id="nrScan" type="button"${busy}>RESCAN NETWORKS</button></div>`;
        }
        if(Array.isArray(state.nrScan)){
          details+=state.nrScan.length?nrScanTable(state.nrScan,wifiOperation(d, 'wifi.client.join', d.client_join_available))
            :notice(state.nrScanNote||'No 2.4 GHz networks found.');
        }
        if (wifiOperation(d, 'wifi.client.disconnect', d.client_disconnect_available)) {
          details += `<div class="toolbar"><button class="secondary" id="nrDisconnectClient"${state.netrunnerBusy ? ' disabled' : ''}>DISCONNECT WI-FI CLIENT</button></div>`;
        }
        if (wifiOperation(d, 'wifi.client.reconnect', d.client_reconnect_available)) {
          details += `<div class="toolbar"><button class="secondary" id="nrReconnectClient"${state.netrunnerBusy ? ' disabled' : ''}>RECONNECT WI-FI CLIENT</button></div>`;
        }
        if (wifiOperation(d, 'wifi.client.join', d.client_join_available)) {
          const draft = state.nrClientJoin || {ssid: '', security: 'wpa2', hidden: false};
          const disabled = state.netrunnerBusy ? ' disabled' : '';
          details += `<form id="nrClientJoinForm">
            <label>Network name <input id="nrClientJoinSsid" class="text-input" required value="${esc(draft.ssid)}"${disabled}></label>
            <label>Security <select id="nrClientJoinSecurity" class="text-input"${disabled}>
              <option value="wpa2"${draft.security === 'wpa2' ? ' selected' : ''}>WPA2 Personal</option>
              <option value="open"${draft.security === 'open' ? ' selected' : ''}>Open</option>
            </select></label>
            <label id="nrClientJoinPasswordRow"${draft.security === 'open' ? ' hidden' : ''}>Passphrase
              <input id="nrClientJoinPassword" class="text-input" type="password" autocomplete="off"
                minlength="8" maxlength="63"${draft.security === 'open' ? ' disabled' : ' required' + disabled}></label>
            <label><input id="nrClientJoinHidden" type="checkbox"${draft.hidden ? ' checked' : ''}${disabled}> Hidden network</label>
            <button id="nrClientJoinGo" class="action" type="button"${disabled}>JOIN NETWORK</button>
          </form>`;
        }
      }
      if (state.nrWifiSetupMode === 'AP' && usb) {
        details += vrxStartupControls(d);
      } else if (state.nrWifiSetupMode === 'AP') {
        const apChannels = (wifiOperation(d, 'wifi.ap.start', d.ap_start_available) ||
          wifiOperation(d, 'wifi.ap.update', d.ap_update_available)) && Array.isArray(state.nrEmbeddedApChannels)
          ? state.nrEmbeddedApChannels.filter(channel => Number.isInteger(channel) && channel >= 1 && channel <= 13) : [];
        if (wifiOperation(d, 'wifi.ap.channels', d.ap_channel_read_available)) {
          if (advancedOn() || state.nrEmbeddedApChannelError) details += `<div class="toolbar"><button class="secondary" id="nrReadEmbeddedApChannels"
            type="button"${state.netrunnerBusy ? ' disabled' : ''}>READ AP CHANNELS</button></div>`;
          if (advancedOn() && state.nrEmbeddedApChannels !== null) {
            details += kv('Available AP channels', state.nrEmbeddedApChannels.join(', ') || 'None reported', false);
          }
          if (state.nrEmbeddedApChannelError) details += notice(state.nrEmbeddedApChannelError, 'error');
        }
        if (apChannels.length) {
          const draft = state.nrEmbeddedAp || {ssid: d.observed_wifi_mode === 'AP' ? wifi.ssid || netrunnerDefaultSsid() : netrunnerDefaultSsid(),
                                               channel: apChannels.includes(wifi.channel) ? wifi.channel :
                                                 apChannels.includes(6) ? 6 : apChannels[0]};
          const disabled = state.netrunnerBusy ? ' disabled' : '';
          details += `<form id="nrEmbeddedApForm">
            ${wifiCredentials('nrEmbeddedApSsid', 'nrEmbeddedApPassword', draft.ssid, d.observed_wifi_mode !== 'AP', disabled)}
            <label>Channel <select id="nrEmbeddedApChannel" class="text-input"${disabled}>
              ${apChannels.map(channel => `<option value="${channel}"${channel === draft.channel ? ' selected' : ''}>${channel}</option>`).join('')}
            </select></label>
            <button id="nrEmbeddedApGo" class="action" type="button"${disabled}>
              ${d.ap_update_available ? 'UPDATE ACCESS POINT' : 'TURN ON ACCESS POINT'}
            </button>
          </form>`;
        }
        if (wifiOperation(d, 'wifi.ap.stop', d.ap_stop_available)) {
          details += `<div class="toolbar"><button class="secondary" id="nrEmbeddedApStop" type="button"
            ${state.netrunnerBusy ? 'disabled' : ''}>STOP ACCESS POINT</button></div>`;
        }
      }
      if (state.nrClientLinkResult) {
        const result = state.nrClientLinkResult;
        details += notice(result.text, result.ok ? '' : 'error');
      }
    }
    const startup = state.nrEmbeddedStartup;
    const startupLabels = {absent: 'No saved policy', incomplete: 'Incomplete', unverified: 'Unverified'};
    let startupPanel = '';
    if (advancedOn() && d.startup_policy_available) {
      let body = `<div class="toolbar"><button class="secondary" id="nrReadStartupPolicy" type="button"
        ${state.nrEmbeddedStartupBusy ? 'disabled' : ''}>READ STARTUP POLICY</button></div>`;
      if (state.nrEmbeddedStartupBusy) body += '<p role="status">Reading saved Wi-Fi settings…</p>';
      if (startup?.state === 'saved') {
        const startupModes = {AP: 'Access point', CLIENT: 'Client', OFF: 'Off'};
        body += kv('Saved mode', startupModes[startup.mode] || 'Unverified', false);
      } else if (startup?.state === 'unavailable') {
        body += notice('Could not read saved Wi-Fi settings.', 'error');
      } else if (startup && Object.hasOwn(startupLabels,startup.state)) {
        body += kv('Saved policy', startupLabels[startup.state], false);
      }
      if (d.startup_policy_install_available && startup?.state === 'absent' && startup.install_ready === true) {
        body += `<button class="action" id="nrInstallStartupPolicy" type="button"
          ${state.nrEmbeddedStartupBusy ? 'disabled' : ''}>SET UP STARTUP POLICY</button>`;
      }
      if (d.startup_policy_save_available && startup?.state === 'saved') {
        const draft = state.nrStartupDraft || {mode: startup.mode, ssid: '', channel: ''};
        const disabled = state.nrEmbeddedStartupBusy ? ' disabled' : '';
        const modeOptions = [['AP', 'Access point'], ['CLIENT', 'Client'], ['OFF', 'Off']];
        const channels = state.nrEmbeddedApChannels || [];
        body += `<form id="nrStartupPolicyForm">
          <label>Mode after reboot <select id="nrStartupMode"${disabled}>
            ${modeOptions.map(([value, label]) => `<option value="${value}"${draft.mode === value ? ' selected' : ''}>${label}</option>`).join('')}
          </select></label>
          ${draft.mode === 'OFF' ? '' : `<label>Network name <input id="nrStartupSsid" required value="${esc(draft.ssid)}"${disabled}></label>
            <label>WPA2 passphrase <input id="nrStartupPassword" type="password" autocomplete="off" minlength="8" maxlength="63"
              ${draft.mode === 'AP' ? ' required' : ' placeholder="Leave blank for an open network"'}${disabled}></label>`}
          ${draft.mode === 'AP' ? `<label>Channel <select id="nrStartupChannel" required${disabled}>
            <option value="">Choose a channel</option>
            ${channels.map(channel => `<option value="${esc(channel)}"${String(channel) === draft.channel ? ' selected' : ''}>${esc(channel)}</option>`).join('')}
          </select></label>` : ''}
          <button class="action" id="nrSaveStartupPolicy" type="button"${disabled}>SAVE FOR NEXT REBOOT</button>
        </form>`;
      }
      if (state.nrStartupSaveResult) {
        const result = state.nrStartupSaveResult;
        body += notice(result.text, result.ok ? '' : 'error');
      }
      startupPanel = panel('WI-FI STARTUP', body);
    }
    const handoff = d.classic_phone_handoff;
    if (handoff && advancedOn()) {
      const sd = handoff.sd;
      const supported = sd?.filesystem === 'vfat' || sd?.filesystem === 'exfat';
      let body = kv('SD card', supported && sd.writable === true
        ? 'Mounted · ' + (sd.filesystem === 'vfat' ? 'FAT32' : 'exFAT')
        : supported && sd.writable === false ? 'Mounted read-only'
        : sd?.mounted === false ? 'Insert a writable FAT32 or exFAT SD card' : 'Not observed', false);
      const profiles = {spectator60: '60 fps spectator profile', stock: 'Stock receiver stream'};
      const profile = Object.hasOwn(profiles, handoff.running_profile) ? profiles[handoff.running_profile] : 'Not verified';
      body += kv('Running stream profile', profile, false);
      const assets = {verified: 'Verified', absent: 'Not installed', unverified: 'Not verified'};
      body += kv('Wi-Fi files', Object.hasOwn(assets, handoff.wifi_assets)
        ? assets[handoff.wifi_assets] : 'Not observed', false);
      b += body;
    }
    const rtsp = handoff?.rtsp;
    let diagnostics = '';
    if (rtsp) {
      const observed = (value, yes, no) => value === true ? yes : value === false ? no : 'Unknown';
      diagnostics = panel('RTSP STARTUP',
        kv('Saved startup', observed(handoff.automatic_wifi?.rtsp_enabled, 'Enabled', 'Disabled'), false)
        + kv('Profile running', observed(rtsp.running, 'Yes', 'No'), false)
        + kv('TCP port 554', observed(rtsp.listening, 'Listening', 'No listener'), false)
        + notice((rtsp.failed ? 'Startup failed. The receiver fell back to stock. ' : '')
          + (handoff.automatic_wifi?.rtsp_supported ? 'Select Set Up Wi-Fi, then AP or Client to change RTSP. ' : '')
          + 'Refresh Network to check again. A listening port alone cannot confirm video. Check /live.ch01 with a linked VTX.'));
    }
    return panel('NETWORK', b) + panel('VRX WI-FI', details)
      + startupPanel + diagnostics + (d.rtsp_settings_available ? nrRtspPanel() : '');
  }
  return panel('NETWORK', b) + netrunnerWifiPanel(d) + netrunnerUsbHandoffPanel(d) + nrRtspPanel();
}

/* --- USB / Wi-Fi start-up draft ------------------------------------------- */
function netrunnerUsbHandoffPanel(d) {
  const h = d?.usb_handoff;
  if (!h?.applicable_profile) return '';
  const c = h.config || {};
  let b = notice('Draft only: Wi-Fi driver and USB recovery unavailable.');
  b += kvControl('Desired automatic Wi-Fi', `<input type="checkbox" id="nrHandoffEnabled"${c.enabled ? ' checked' : ''}>`)
    + kvControl('USB connection timeout (s)', `<input class="text-input" id="nrHandoffTimeout" type="number" min="5" max="600" step="1" value="${esc(String(c.usb_timeout_seconds ?? 60))}">`)
    + kvControl('Preferred Wi-Fi mode', `<select id="nrHandoffMode"><option value="AP"${c.wifi_mode === 'AP' ? ' selected' : ''}>Access point</option>`
      + `<option value="CLIENT"${c.wifi_mode === 'CLIENT' ? ' selected' : ''}>Client</option></select>`)
    + kv('Receiver applied', val('NO', 'muted'), false);
  if (h.saved_valid === false) b += kv('Saved draft', val('INVALID — REVIEW BEFORE SAVING', 'warnc'), false);
  if (state.nrHandoffResult) b += notice(safeErr(state.nrHandoffResult.text), state.nrHandoffResult.ok ? '' : 'error');
  b += `<div class="toolbar"><button class="secondary" id="nrHandoffSave"${state.nrHandoffBusy ? ' disabled' : ''}>SAVE ON THIS PC</button></div>`;
  return panel('USB / WI-FI STARTUP DRAFT', b);
}

/* --- RTSP server encoding (separate subsystem in AC+) --------------------- */
function nrRtspPanel() {
  if (state.netrunner?.rtsp_settings_available) {
    let body = `<div class="toolbar"><button class="secondary" id="nrRtspRead"${state.nrRtspBusy ? ' disabled' : ''}>READ SETTINGS</button></div>`;
    if (state.nrRtspBusy) body += `<p role="status">${state.nrRtspBusy === 'save'
      ? 'Saving encoder settings…' : state.nrRtspBusy === 'default'
        ? 'Restoring encoder settings…' : 'Reading saved encoder settings…'}</p>`;
    if (state.nrRtspResult) body += notice(state.nrRtspResult);
    if (state.nrRtspError) body += notice(state.nrRtspError, 'error');
    const fields = state.nrRtspSettings?.fields;
    if (fields) {
      const setting = field => String(field.startup_value)
        + (field.valid ? '' : field.present ? ' (firmware default, saved value invalid)' : ' (firmware default)');
      body += kv('RTSP bitrate (×1024 bit/s)', setting(fields.rtsp_br), false)
        + kv('Shared GOP / keyframe interval (frames)', setting(fields.venc_gop), false)
        + kv('Running encoder', 'Not observed', false);
      if (state.netrunner.rtsp_save_available && state.nrRtspDraft) {
        const disabled = state.nrRtspBusy ? ' disabled' : '';
        const draft = state.nrRtspDraft;
        body += `<form id="nrRtspForm">
          <label>RTSP bitrate (×1024 bit/s) <input id="nrRtspBitrate" class="text-input" type="number"
            min="1024" max="51200" step="1" required value="${esc(draft.rtsp_br)}"${disabled}></label>
          <label>Shared GOP / keyframe interval (frames) <input id="nrRtspGop" class="text-input" type="number"
            min="10" max="120" step="1" required value="${esc(draft.venc_gop)}"${disabled}></label>
          <div class="toolbar"><button class="action" id="nrRtspSave" type="button"${disabled}>SAVE FOR NEXT RESTART</button>
            ${state.netrunner.rtsp_restore_available && state.nrRtspSettings.baseline_available
              ? `<button class="secondary" id="nrRtspDefault" type="button"${disabled}>RESTORE DEFAULT</button>` : ''}
          </div>
        </form>`;
      }
    }
    return panel('RTSP SERVER ENCODING', body);
  }
  return panel('RTSP SERVER ENCODING',
    notice('RTSP server encoding is part of the integrated application and is not '
      + 'exposed by the standalone Netrunner widget.'));
}

/* --- VRX Wi-Fi ------------------------------------------------------------ */
function nrScanTable(rows, selectable=true) {
  return `<table><thead><tr><th>NETWORK</th><th>SIGNAL</th><th>SECURITY</th>${selectable?'<th></th>':''}</tr></thead><tbody>`
    + rows.map(n => `<tr><td>${n.hidden ? `<span class="muted">(hidden) ${esc(n.bssid)}</span>` : esc(n.ssid)}</td>`
      + `<td>${n.signal === null ? '—' : esc(String(n.signal)) + ' dBm'}</td>`
      + `<td>${n.secured ? 'WPA2' : valText(val('OPEN', 'warnc'))}</td>`
      + (selectable?`<td>${n.hidden ? '' : `<button class="secondary" data-nr-join="${esc(n.ssid)}" data-nr-secured="${n.secured ? '1' : '0'}">USE</button>`}</td>`:'')
      + '</tr>').join('')
    + `</tbody></table>`;
}

function nrUi(w) {
  const u = state.nrUi || (state.nrUi = {});
  const m = (w || {}).mode;
  if (u.radio === undefined) u.radio = (m === 'AP' || m === 'CLIENT') ? 'on' : 'off';
  if (u.mode === undefined) u.mode = (m === 'CLIENT') ? 'CLIENT' : 'AP';
  if (u.addressing === undefined) u.addressing = 'DHCP';
  return u;
}

function netrunnerDefaultSsid() {
  const {device_name = 'ASCENT', serial_number} = state.netrunner || {};
  const serial = String(serial_number || '').replace(/[^A-Za-z0-9]/g, '').slice(-12);
  const suffix = serial ? '-' + serial : '';
  return String(device_name).replace(/[^A-Za-z0-9]+/g, '-').toUpperCase().slice(0, 32 - suffix.length) + suffix;
}

function netrunnerWifiPanel(d) {
  const w = d.wifi || {}, p = d.persistence || {}, tools = d.tools || {},
    cm = d.client_mode || {}, hw = d.hardware || {};
  const mode = w.mode, isAp = mode === 'AP', isClient = mode === 'CLIENT';
  const busy = !!state.netrunnerBusy;

  if (hw.wifi === 'ABSENT') {
    return panel('VRX WI-FI', kv('Wi-Fi', val('NOT OBSERVED', 'muted'), false)
      + notice((d.blocker && d.blocker.reason) || ''));
  }

  const seg = (a, b2) => `<div class="segmented">${a}${b2}</div>`;
  const btn = (id, label, active, dis) => `<button id="${id}" class="${active ? 'active' : ''}"${dis ? ' disabled' : ''}>${label}</button>`;

  let b = notice('Wi-Fi is separate from USB, which is never affected. Starting the access point keeps it after reboot too, so it comes back on its own after a power cycle. (Advanced: make it session-only, or forget a saved network.)');
  b += kv('Netrunner controls', d.control_version || 'Not established', false);
  if (p.persistent) {
    b += kv('Receiver startup version', p.startup_installed_version || 'Different or not established', false);
    if (p.startup_matches_shipped !== true) b += '<p>Receiver Wi-Fi startup needs an update. Saved network settings will be retained.</p><button class="secondary" id="nrStartupUpdate"' + (busy ? ' disabled' : '') + '>UPDATE NETRUNNER STARTUP</button>';
    b += '<button class="secondary" id="nrStartupApply"' + (busy ? ' disabled' : '') + '>APPLY SAVED WI-FI POLICY</button>';
  }
  if (state.nrStartupResult) b += notice(state.nrStartupResult);

  if (isAp) {
    b += kv('Network', w.ssid || '—', false) + kv('Address', w.address || '—', false)
      + kv('Channel', w.channel != null ? String(w.channel) : '—', false)
      + kv('Channel width', w.width_mhz ? `${w.width_mhz} MHz` : 'Not reported', false)
      + kv('Clients', (w.clients == null) ? val('NOT READABLE', 'muted') : String(w.clients), false);
  } else if (isClient) {
    b += kv('Network', w.ssid || '—', false) + kv('State', w.wpa_state || '—', false)
      + kv('Address', w.address || '—', false)
      + (w.note ? `<p class="muted">${esc(w.note)}</p>` : '');
  } else {
    b += kv('Status', val('OFF — factory default', 'muted'), false);
  }

  if (d.mode_change_available) {
    const u = nrUi(w);
    const clientSelected = u.mode === 'CLIENT' && cm.available;
    const radioOn = isAp || isClient || u.radio === 'on';
    const sub = inner => `<div class="nr-network-details">${inner}</div>`;
    b += kvControl('Wi-Fi radio', seg(btn('nrRadioOff', 'OFF', !radioOn, busy), btn('nrRadioOn', 'ON', radioOn, busy)));
    b += kvControl('Mode', seg(btn('nrModeApT', 'ACCESS POINT', !clientSelected, busy), btn('nrModeClientT', 'CLIENT', clientSelected, busy || !cm.available)));
    if (!cm.available && cm.reason) b += `<p class="muted">${esc(cm.reason)}</p>`;

    if (!clientSelected) {
      const a = state.nrAsk || {};
      let s = kvControl('Network name', `<input class="text-input" id="nrSsid" maxlength="32" spellcheck="false" value="${esc(a.ssid || (isAp && w.ssid) || netrunnerDefaultSsid())}">`)
        + kvControl('Password', `<input class="text-input" id="nrPsk" maxlength="63" spellcheck="false" placeholder="8 to 63 characters" value="${esc(a.passphrase || (isAp && w.ssid ? '' : NR_DEFAULT_AP_PASSPHRASE))}">`)
        + kvControl('Channel', `<select class="text-input" id="nrChan"${d.ap_channels?.observed ? '' : ' disabled'}>`
          + (d.ap_channels?.observed ? '' : '<option value="">Read receiver channels first</option>')
          + (d.ap_channels?.channels || []).map(c => `<option value="${c}"${Number(a.channel || (isAp && w.channel) || 6) === c ? ' selected' : ''}>${c}</option>`).join('')
          + `</select>`);
      if (!d.ap_channels?.observed) s += '<p class="muted">' + esc(d.ap_channels?.reason || 'Turn the radio on to read available AP channels.') + '</p><button class="secondary" id="nrReadChannels">READ AVAILABLE CHANNELS</button>';
      if (advancedOn()) {
        const net = d.ap_net || {};
        s += notice('Change these only if 192.168.0.x collides with a network you’re on — the defaults are safest.', 'warn')
          + kvControl('AP address', `<input class="text-input" id="nrApAddr" spellcheck="false" value="${esc(a.ap_address || net.address || '192.168.0.1')}">`)
          + kvControl('Subnet mask', `<input class="text-input" id="nrApMask" spellcheck="false" value="${esc(a.netmask || net.netmask || '255.255.255.0')}">`)
          + kvControl('DHCP start', `<input class="text-input" id="nrDhcpStart" spellcheck="false" value="${esc(a.dhcp_start || net.dhcp_start || '192.168.0.20')}">`)
          + kvControl('DHCP end', `<input class="text-input" id="nrDhcpEnd" spellcheck="false" value="${esc(a.dhcp_end || net.dhcp_end || '192.168.0.254')}">`);
      }
      (d.ap_warnings || []).forEach(wn => { s += notice(wn); });
      if (state.nrAskError) s += notice(esc(state.nrAskError), 'error');
      s += `<div class="toolbar"><button class="action" id="nrGo"${busy || !d.ap_channels?.channels?.length ? ' disabled' : ''}>${busy ? 'WORKING…' : (isAp ? 'UPDATE ACCESS POINT' : 'TURN ON ACCESS POINT')}</button></div>`;
      b += sub(s);
    } else {
      const j = state.nrJoin || {};
      let s = `<div class="toolbar"><button class="secondary" id="nrScan"${busy ? ' disabled' : ''}>SCAN FOR NETWORKS</button><span class="muted">pick one below, or type it in</span></div>`;
      if (Array.isArray(state.nrScan))
        s += state.nrScan.length ? nrScanTable(state.nrScan) : notice(state.nrScanNote || 'Nothing was heard.', 'warn');
      s += kvControl('Network name', `<input class="text-input" id="nrJoinSsid" maxlength="32" spellcheck="false" placeholder="SSID" value="${esc(j.ssid || '')}">`)
        + kvControl('Password', `<input class="text-input" id="nrJoinPsk" maxlength="63" spellcheck="false" placeholder="leave empty for an open network" value="${esc(j.passphrase || '')}">`)
        + kvControl('IP address', `<select class="text-input" id="nrJoinAddr"><option value="DHCP"${u.addressing !== 'STATIC' ? ' selected' : ''}>AUTOMATIC (DHCP)</option><option value="STATIC"${u.addressing === 'STATIC' ? ' selected' : ''}>FIXED (SET BY ME)</option></select>`);
      if (u.addressing === 'STATIC') {
        s += kvControl('IP address', `<input class="text-input" id="nrJoinIp" spellcheck="false" value="${esc(j.address || '')}">`)
          + kvControl('Netmask', `<input class="text-input" id="nrJoinMask" spellcheck="false" value="${esc(j.netmask || '255.255.255.0')}">`)
          + kvControl('Gateway', `<input class="text-input" id="nrJoinGw" spellcheck="false" placeholder="optional" value="${esc(j.gateway || '')}">`);
      }
      if (state.nrJoinError) s += notice(esc(state.nrJoinError), 'error');
      s += `<div class="toolbar"><button class="action" id="nrJoinGo"${busy ? ' disabled' : ''}>${busy ? 'WORKING…' : 'CONNECT'}</button></div>`;
      b += sub(s);
    }

    // Persistence is automatic when the AP is applied (see netrunnerEnable). The
    // boot-behaviour override lives under Advanced: make the next apply session-only,
    // or forget a policy that is already saved.
    if (radioOn && advancedOn()) {
      const sessionOnly = !!(state.nrUi || {}).sessionOnly;
      b += kvControl('After reboot', seg(btn('nrBootKeep', 'KEEP (DEFAULT)', !sessionOnly, busy), btn('nrBootSession', 'SESSION ONLY', sessionOnly, busy)));
      if (p.persistent) b += `<div class="toolbar"><button class="secondary" id="nrBootClear"${busy ? ' disabled' : ''}>FORGET SAVED WI-FI (off at next power-up)</button></div>`;
    }
  } else {
    b += notice((d.blocker && d.blocker.reason) || d.banner_detail || '');
  }

  b += `<div class="toolbar"><button class="secondary" id="nrReset"${busy ? ' disabled' : ''}>RESET TO FACTORY DEFAULT</button></div>`;
  if (state.nrConfirmReset)
    b += notice('This turns Wi-Fi off and removes the power-on setting, returning the VRX to factory default (radio off). Press RESET TO FACTORY DEFAULT again to confirm.', 'warn');

  b += kv('Netrunner PC controls', d.control_version || 'Version not reported', false)
    + kv('Receiver client tools', `${tools.version_state === 'CURRENT' ? 'Verified files' : tools.version_state === 'UPDATE_REQUIRED' ? 'Different or partial build' : 'Not verified'} · expected ${d.bundled_tools_version || 'version not reported'}${tools.version ? ' · reported ' + tools.version : ''}`, false);
  if (!cm.available || tools.version_state === 'UPDATE_REQUIRED') {
    const names = Object.keys(tools.files || {});
    const missing = (cm.missing && cm.missing.length) ? cm.missing : names.filter(f => !(tools.files || {})[f]);
    const mismatched = tools.mismatched || [];
    b += notice(
      cm.available ? 'Update tools to read channels.'
        : mismatched.length ? 'The wpa_supplicant on this VRX is not the build this version ships (' + esc(mismatched.join(', ')) + '). Install it again to replace it.'
          : missing.length && missing.length < names.length ? 'Only part of the client software is on this VRX (' + esc(missing.join(', ')) + ' missing). Install it again.'
            : 'Client mode needs wpa_supplicant, which stock firmware does not carry.',
      mismatched.length ? 'warn' : '')
      + `<div class="toolbar"><button class="secondary" id="nrToolsInstall">${cm.available ? 'UPDATE NETRUNNER SOFTWARE' : 'INSTALL NETRUNNER SOFTWARE'}</button></div>`;
    if (advancedOn() && names.length) {
      b += `<table><thead><tr><th>FILE</th><th>ON THE RECEIVER</th></tr></thead><tbody>`
        + names.map(f => `<tr><td class="row-name">${esc(f)}</td><td>${!(tools.files || {})[f] ? valText(val('ABSENT', 'bad'))
          : mismatched.includes(f) ? valText(val('DIFFERENT BUILD', 'warnc')) : valText(val('MATCHES', 'good'))}`
          + `${(tools.files || {})[f] ? ` <code class="muted">${esc(String((tools.files || {})[f]).slice(0, 16))}</code>` : ''}</td></tr>`).join('')
        + `</tbody></table>`;
    }
  }

  if (advancedOn() && d.mode_change_available) {
    const fwd = d.ip_forward;
    b += kvControl('Routing', fwd === null || fwd === undefined ? '<span class="muted">NOT READ</span>'
      : seg(btn('nrFwdOff', 'OFF', fwd === false, busy), btn('nrFwdOn', 'ON', fwd === true, busy)));
    const paths = d.cot_paths;
    if (paths && paths.summary) b += kv('CoT path', paths.summary, false);
    if (state.nrFwdError) b += notice(safeErr(state.nrFwdError), 'error');
  }

  if (state.netrunnerBusy) b += notice(esc(state.netrunnerBusy));
  if (state.netrunnerSteps && state.netrunnerSteps.length) {
    b += `<table><thead><tr><th>STEP</th><th></th></tr></thead><tbody>`
      + state.netrunnerSteps.map(x => `<tr><td>${esc(x.describe || x.step)}</td><td>${x.ok ? valText(val('OK', 'good')) : valText(val(x.detail || 'FAILED', 'bad'))}</td></tr>`).join('')
      + `</tbody></table>`;
  }
  if (p.vendor_wifi_line_active) {
    b += notice('The VRX’s own Wi-Fi start-up is switched on as well. That runs the manufacturer’s access point with the password published in the firmware. Ascent Control did not do this and will not change that file.', 'warn');
  }
  if (state.netrunnerError) b += notice(esc(state.netrunnerError), 'error');
  return panel('VRX WI-FI', b);
}


/* --- commit actions ------------------------------------------------------- */
function netrunnerSimple(route, busy, opts) {
  opts = opts || {};
  if (opts.reload !== false) invalidateNetrunnerRead();
  state.netrunnerBusy = busy; state.netrunnerError = null; state.netrunnerSteps = null; render();
  post(route).then(({ data: j }) => {
    state.netrunnerBusy = null;
    state.netrunnerSteps = j.steps || null;
    state.netrunnerError = j.ok ? null : (j.message || j.error || 'It did not work.');
    if (Array.isArray(j.networks)) { state.nrScan = j.networks; state.nrScanNote = j.note || null; }
    if (opts.reload !== false) state.netrunner = null;
    render();
  }).catch(e => { state.netrunnerBusy = null; state.netrunnerError = String(e); render(); });
}

function netrunnerEnable() {
  const g = id => ($('#' + id) || {}).value || '';
  const ssid = g('nrSsid'), psk = g('nrPsk'), chan = g('nrChan');
  const body = { ssid, passphrase: psk };
  if (chan) body.channel = Number(chan);
  const apAddr = g('nrApAddr'), apMask = g('nrApMask'), dStart = g('nrDhcpStart'), dEnd = g('nrDhcpEnd');
  if ($('#nrApAddr')) {
    if (apAddr) body.ap_address = apAddr;
    if (apMask) body.netmask = apMask;
    if (dStart) body.dhcp_start = dStart;
    if (dEnd) body.dhcp_end = dEnd;
  }
  // Applying the access point ALSO keeps it after reboot by default: the same
  // credentials are written as the boot policy in the same action, so the AP survives
  // a power cycle instead of reverting to off. One window, one button -- no separate
  // "save for next reboot" step and no re-typing the passphrase. The operator can opt
  // out under Advanced ("session only"), and clear a saved policy there too.
  const persist = !(advancedOn() && (state.nrUi || {}).sessionOnly === true);
  state.nrAsk = { ssid, passphrase: psk, channel: chan ? Number(chan) : null, ap_address: apAddr, netmask: apMask, dhcp_start: dStart, dhcp_end: dEnd };
  invalidateNetrunnerRead();
  state.netrunnerBusy = persist ? 'Starting the access point and keeping it after reboot…' : 'Starting the access point…';
  state.nrAskError = null; state.netrunnerSteps = null; render();
  post('ap/enable', body).then(({ data: j }) => {
    if (!j.ok) return { ok: false, steps: j.steps || null, msg: j.message || j.error || 'It did not start.' };
    if (!persist) return { ok: true, steps: j.steps || null, msg: null };
    // Same AP, written as the power-on policy so it comes back on its own.
    return post('persist', { mode: 'AP', ssid, passphrase: psk, channel: chan ? Number(chan) : null, addressing: 'DHCP' })
      .then(({ data: j2 }) => ({ ok: true, steps: (j.steps || []).concat(j2.steps || []),
        msg: j2.ok ? null : ('The access point is on, but keeping it after reboot did not save: ' + (j2.message || j2.error || 'unknown') + '. It will still run until the next power cycle.') }));
  }).then(res => {
    state.netrunnerBusy = null; state.netrunnerSteps = res.steps || null;
    if (res.ok && !res.msg) { state.nrAsk = null; state.nrAskError = null; state.netrunnerError = null; }
    else state.nrAskError = res.msg || 'It did not start.';
    state.netrunner = null; render();
  }).catch(e => { state.netrunnerBusy = null; state.nrAskError = String(e); render(); });
}

function netrunnerJoin() {
  const g = id => ($('#' + id) || {}).value || '';
  const addressing = g('nrJoinAddr') || 'DHCP';
  const body = { ssid: g('nrJoinSsid'), passphrase: g('nrJoinPsk') || null, addressing };
  if (addressing === 'STATIC') body.static = { address: g('nrJoinIp'), netmask: g('nrJoinMask') || '255.255.255.0', gateway: g('nrJoinGw') || null };
  state.nrJoin = Object.assign({}, state.nrJoin, { ssid: body.ssid, passphrase: body.passphrase, addressing });
  invalidateNetrunnerRead(); state.netrunnerBusy = 'Joining…'; state.nrJoinError = null; state.netrunnerSteps = null; render();
  post('client/connect', body).then(({ data: j }) => {
    state.netrunnerBusy = null; state.netrunnerSteps = j.steps || null;
    if (j.ok) { state.nrJoin = null; state.nrJoinError = null; }
    else state.nrJoinError = j.message || j.error || 'It did not join.';
    state.netrunner = null; render();
  }).catch(e => { state.netrunnerBusy = null; state.nrJoinError = String(e); render(); });
}

async function updateNetrunnerStartup(applyNow) {
  if (state.netrunnerBusy) return;
  if (!confirm('Update Netrunner startup on this receiver?\n\nSaved network credentials and the previous startup script are retained. '
    + (applyNow ? 'Wi-Fi restarts using the SAVED boot policy; Wi-Fi clients will disconnect. USB stays available.' : 'Live Wi-Fi stays unchanged.'))) return;
  invalidateNetrunnerRead(); state.netrunnerBusy = 'Updating Netrunner startup…'; state.netrunnerError = null; state.nrStartupResult = null; render();
  try {
    const { ok, data } = await post('startup/update', { confirm: true, apply_now: applyNow });
    if (!ok || !data.ok) throw Error(data.message || data.error || 'Update did not complete.');
    state.nrStartupResult = data.message; state.netrunner = null;
  } catch (error) { state.netrunnerError = safeErr(error); }
  finally { state.netrunnerBusy = null; render(); }
}

/* --- binding -------------------------------------------------------------- */
function bindNetrunner() {
  bindVrxUsbPolicy();
  async function updateRtsp(action, body) {
    if (state.nrRtspBusy) return;
    state.nrRtspBusy = action;
    state.nrRtspError = null;
    state.nrRtspResult = null;
    render();
    try {
      const { ok, data } = await post('rtsp-encoding/' + action, body);
      if (!ok || data.ok !== true || !data.fields?.rtsp_br || !data.fields?.venc_gop) {
        state.nrRtspError = data.message || 'Could not confirm encoder settings. Read Settings before trying again.';
        state.nrRtspSettings = null;
        state.nrRtspDraft = null;
      } else {
        state.nrRtspSettings = data;
        state.nrRtspDraft = Object.fromEntries(Object.entries(data.fields)
          .map(([name, field]) => [name, field.startup_value]));
        if (action === 'save') state.nrRtspResult = data.changed
          ? 'Settings saved. They take effect after the receiver restarts.'
          : 'Settings already saved.';
        if (action === 'default') state.nrRtspResult = data.changed
          ? 'Original settings restored. They take effect after the receiver restarts.'
          : 'Original settings already saved.';
      }
    } catch {
      state.nrRtspError = 'Could not confirm encoder settings. Read Settings before trying again.';
      state.nrRtspSettings = null;
      state.nrRtspDraft = null;
    } finally {
      state.nrRtspBusy = null;
      render();
    }
  }

  $('#nrRtspRead')?.addEventListener('click', () => updateRtsp('read', {}));
  $('#nrRtspBitrate')?.addEventListener('input', event => {
    state.nrRtspDraft.rtsp_br = event.target.value;
  });
  $('#nrRtspGop')?.addEventListener('input', event => {
    state.nrRtspDraft.venc_gop = event.target.value;
  });
  $('#nrRtspDefault')?.addEventListener('click', () => {
    const digest = state.nrRtspSettings?.digest;
    if (digest) updateRtsp('default', {digest});
  });
  const rtspForm = $('#nrRtspForm');
  const saveRtsp = () => {
    if (!state.nrRtspSettings?.digest || !rtspForm.reportValidity()) return;
    updateRtsp('save', {
      digest: state.nrRtspSettings.digest,
      rtsp_br: Number(state.nrRtspDraft.rtsp_br),
      venc_gop: Number(state.nrRtspDraft.venc_gop),
    });
  };
  $('#nrRtspSave')?.addEventListener('click', saveRtsp);
  rtspForm?.addEventListener('submit', event => event.preventDefault());
  rtspForm?.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.target.tagName !== 'INPUT') return;
    event.preventDefault();
    saveRtsp();
  });
  async function updateClientLink(reconnect) {
    if (state.netrunnerBusy) return;
    state.netrunnerBusy = reconnect ? 'Reconnecting the Wi-Fi client…' : 'Disconnecting the Wi-Fi client…';
    state.nrClientLinkResult = null;
    render();
    let confirmed = false;
    try {
      const {ok, data} = await post(reconnect ? 'client/reconnect-session' : 'client/disconnect-session', {});
      confirmed = ok && data.ok === true && data.state === (reconnect ? 'CONNECTED' : 'DISCONNECTED');
    } catch {
      confirmed = false;
    } finally {
      state.netrunnerBusy = null;
      const text = reconnect
        ? (confirmed ? 'Wi-Fi client connected.' : 'Could not confirm the Wi-Fi client reconnected. Refresh Network to check.')
        : (confirmed ? 'Wi-Fi client disconnected. The radio is still on.'
          : 'Could not confirm the Wi-Fi client disconnected. Refresh Network to check.');
      state.nrClientLinkResult = {ok: confirmed, text};
      reloadNetrunner();
      render();
    }
  }
  $('#nrDisconnectClient')?.addEventListener('click', () => updateClientLink(false));
  $('#nrReconnectClient')?.addEventListener('click', () => updateClientLink(true));
  const joinForm = $('#nrClientJoinForm');
  if (joinForm) {
    const ssid = $('#nrClientJoinSsid'), security = $('#nrClientJoinSecurity');
    const password = $('#nrClientJoinPassword'), hidden = $('#nrClientJoinHidden');
    const remember = () => {
      state.nrClientJoin = {ssid: ssid.value, security: security.value, hidden: hidden.checked};
    };
    joinForm.addEventListener('input', remember);
    security.addEventListener('change', () => {
      const open = security.value === 'open';
      $('#nrClientJoinPasswordRow').hidden = open;
      password.disabled = open;
      password.required = !open;
      if (open) password.value = '';
    });
    joinForm.addEventListener('submit', event => event.preventDefault());
    $('#nrClientJoinGo').addEventListener('click', async () => {
      if (state.netrunnerBusy || !joinForm.reportValidity()) return;
      remember();
      const request = {...state.nrClientJoin, passphrase: password.disabled ? '' : password.value};
      password.value = '';
      state.netrunnerBusy = 'Joining the Wi-Fi network…';
      state.nrClientLinkResult = null;
      render();
      try {
        const {ok, data} = await post('client/join-session', request);
        const joined = ok && data.ok === true && data.state === 'CONNECTED';
        state.nrClientLinkResult = {ok: joined, text: joined ? 'Wi-Fi client associated. Check Wi-Fi IPv4 for its address.'
          : data.message || 'Could not confirm the network joined. Refresh Network to check.'};
      } catch {
        state.nrClientLinkResult = {ok: false, text: 'Could not confirm the network joined. Refresh Network to check.'};
      } finally {
        request.passphrase = '';
        state.netrunnerBusy = null;
        reloadNetrunner();
        render();
      }
    });
  }
  $('#nrReadStartupPolicy')?.addEventListener('click', async () => {
    if (state.nrEmbeddedStartupBusy) return;
    state.nrEmbeddedStartupBusy = true;
    state.nrEmbeddedStartup = null;
    render();
    try {
      const {ok, data} = await post('startup/read-policy', {});
      state.nrEmbeddedStartup = ok && data.ok === true ? data : {state: 'unavailable'};
    } catch {
      state.nrEmbeddedStartup = {state: 'unavailable'};
    } finally {
      state.nrEmbeddedStartupBusy = false;
      render();
    }
  });
  $('#nrInstallStartupPolicy')?.addEventListener('click', async () => {
    if (state.nrEmbeddedStartupBusy) return;
    state.nrEmbeddedStartupBusy = true;
    state.nrStartupSaveResult = null;
    render();
    const fallback = 'Could not confirm startup setup. Read Startup Policy to check.';
    try {
      const {ok, data} = await post('startup/install-policy', {});
      const installed = ok && data.ok === true && data.state === 'saved' && data.mode === 'OFF';
      if (installed) state.nrEmbeddedStartup = data;
      state.nrStartupSaveResult = {ok: installed, text: installed ? 'Startup policy set up. Saved mode is Off.'
        : data.message || fallback};
    } catch {
      state.nrStartupSaveResult = {ok: false, text: fallback};
    } finally {
      state.nrEmbeddedStartupBusy = false;
      render();
    }
  });
  const startupForm = $('#nrStartupPolicyForm');
  if (startupForm) {
    const mode = $('#nrStartupMode'), ssid = $('#nrStartupSsid'), password = $('#nrStartupPassword');
    const channel = $('#nrStartupChannel');
    const remember = () => {
      state.nrStartupDraft = {mode: mode.value, ssid: ssid?.value || '', channel: channel?.value || ''};
    };
    startupForm.addEventListener('input', remember);
    startupForm.addEventListener('submit', event => event.preventDefault());
    mode.addEventListener('change', () => { remember(); render(); });
    $('#nrSaveStartupPolicy').addEventListener('click', async () => {
      if (state.nrEmbeddedStartupBusy || !startupForm.reportValidity()) return;
      remember();
      const selected = state.nrStartupDraft;
      const request = {mode: selected.mode, ssid: selected.mode === 'OFF' ? '' : selected.ssid,
        passphrase: password?.value || '', channel: selected.mode === 'AP' ? Number(selected.channel) : null};
      if (password) password.value = '';
      state.nrEmbeddedStartupBusy = true;
      state.nrStartupSaveResult = null;
      render();
      const fallback = 'Could not confirm startup settings were saved. Read Startup Policy to check.';
      try {
        const {ok, data} = await post('startup/save-policy', request);
        const saved = ok && data.ok === true && data.state === 'saved' && data.mode === request.mode;
        if (saved) state.nrEmbeddedStartup = data;
        state.nrStartupSaveResult = {ok: saved, text: saved ? 'Wi-Fi startup settings saved for next reboot.' : data.message || fallback};
      } catch {
        state.nrStartupSaveResult = {ok: false, text: fallback};
      } finally {
        request.passphrase = '';
        state.nrEmbeddedStartupBusy = false;
        render();
      }
    });
  }
  const readApChannels = async () => {
    if (state.netrunnerBusy) return;
    state.netrunnerBusy = 'Reading available AP channels…';
    state.nrEmbeddedApChannels = null;
    state.nrEmbeddedApChannelError = null;
    render();
    try {
      const {ok, data} = await post('ap/read-channels', {});
      if (!ok || data.ok !== true || !Array.isArray(data.channels)) throw new Error('AP channels unavailable');
      state.nrEmbeddedApChannels = data.channels;
    } catch {
      state.nrEmbeddedApChannelError = 'Could not read available AP channels.';
    } finally {
      state.netrunnerBusy = null;
      render();
    }
  };
  $('#nrReadEmbeddedApChannels')?.addEventListener('click', readApChannels);
  $('#nrWifiSetup')?.addEventListener('click', () => {
    if (state.netrunnerBusy) return;
    state.nrWifiSetupOpen = !state.nrWifiSetupOpen;
    if (state.nrWifiSetupOpen) {
      state.netrunnerRequest = null;
      state.netrunnerLoading = false;
    }
    render();
  });
  const startWifiSetup = async mode => {
    if (state.netrunnerBusy) return;
    const d = state.netrunner;
    if (vrxUsbPolicy(d)) {
      if (mode === 'CLIENT' && wifiOperation(d, 'wifi.client.startup')) {
        state.nrWifiSetupMode = mode;
        state.nrWifiSetupError = null;
        render();
        return;
      }
      if (mode === 'CLIENT' && !wifiOperation(d, 'wifi.client.prepare') && !wifiOperation(d, 'wifi.client.scan')) return;
      if (mode === 'AP') {
        if (!wifiOperation(d, 'wifi.usb.policy')) return;
        state.nrWifiSetupMode = mode;
        state.nrWifiSetupError = null;
        render();
        return;
      }
    }
    state.nrWifiSetupMode = mode;
    state.nrWifiSetupError = null;
    state.nrEmbeddedApChannelError = null;
    state.nrScan = null;
    state.netrunnerBusy = 'Preparing Wi-Fi…';
    render();
    try {
      const prepareOperation = mode === 'CLIENT' ? 'wifi.client.prepare' : 'wifi.ap.prepare';
      if (wifiOperation(d, prepareOperation, d.wifi_prepare_available) &&
          !(mode === 'CLIENT' && wifiOperation(d, 'wifi.client.scan', d.scan_available)) &&
          !(mode === 'AP' && d.observed_wifi_mode === 'AP')) {
        const {ok, data} = await post('wifi/prepare', {mode});
        if (!ok || data.ok !== true || data.mode !== mode) {
          state.nrWifiSetupError = data.message || 'Could not prepare the receiver Wi-Fi radio.';
          return;
        }
      }
      if (mode === 'CLIENT') {
        state.netrunnerBusy = 'Scanning for 2.4 GHz networks…';
        render();
        const {ok, data} = await post('scan', {});
        if (!ok || data.ok !== true || !Array.isArray(data.networks)) {
          state.nrWifiSetupError = data.message || 'Could not scan for nearby Wi-Fi networks.';
          return;
        }
        state.nrScan = data.networks.filter(row => row.frequency >= 2400 && row.frequency < 2500);
        state.nrScanNote = null;
        await reloadNetrunner();
      } else {
        state.netrunnerBusy = null;
        await readApChannels();
      }
    } catch {
      state.nrWifiSetupError = 'The Wi-Fi setup did not complete.';
    } finally {
      state.netrunnerBusy = null;
      render();
    }
  };
  $('#nrSetupClient')?.addEventListener('click', () => void startWifiSetup('CLIENT'));
  $('#nrSetupAp')?.addEventListener('click', () => void startWifiSetup('AP'));
  $('#nrEmbeddedApStop')?.addEventListener('click', async () => {
    if (state.netrunnerBusy) return;
    state.netrunnerBusy = 'Stopping the access point…';
    state.nrClientLinkResult = null;
    render();
    const fallback = 'Could not confirm the access point stopped. Refresh Network to check.';
    try {
      const {ok, data} = await post('ap/stop-session', {});
      const stopped = ok && data.ok === true && data.state === 'STOPPED';
      state.nrClientLinkResult = {ok: stopped, text: stopped ? 'Access point stopped.' : data.message || fallback};
    } catch {
      state.nrClientLinkResult = {ok: false, text: fallback};
    } finally {
      state.netrunnerBusy = null;
      reloadNetrunner();
      render();
    }
  });
  const apForm = $('#nrEmbeddedApForm');
  if (apForm) {
    const ssid = $('#nrEmbeddedApSsid'), channel = $('#nrEmbeddedApChannel');
    const password = $('#nrEmbeddedApPassword');
    const remember = () => { state.nrEmbeddedAp = {ssid: ssid.value, channel: Number(channel.value)}; };
    apForm.addEventListener('input', remember);
    apForm.addEventListener('submit', event => event.preventDefault());
    $('#nrEmbeddedApGo').addEventListener('click', async () => {
      if (state.netrunnerBusy || !apForm.reportValidity()) return;
      remember();
      const request = {...state.nrEmbeddedAp, passphrase: password.value};
      password.value = '';
      const updating = state.netrunner?.ap_update_available === true;
      const action = updating ? 'update-session' : 'configure-session';
      const fallback = updating ? 'Could not confirm the access point update. Refresh Network to check.'
        : 'Could not confirm the access point started. Refresh Network to check.';
      state.netrunnerBusy = updating ? 'Updating the access point…' : 'Starting the access point…';
      state.nrClientLinkResult = null;
      render();
      try {
        const {ok, data} = await post('ap/' + action, request);
        const active = ok && data.ok === true && data.state === 'AP';
        state.nrClientLinkResult = {ok: active, text: active ? (updating ? 'Access point updated.' : 'Access point active.')
          : data.message || fallback};
      } catch {
        state.nrClientLinkResult = {ok: false, text: fallback};
      } finally {
        request.passphrase = '';
        state.netrunnerBusy = null;
        reloadNetrunner();
        render();
      }
    });
  }
  $('#nrRefresh')?.addEventListener('click', () => {
    if (state.netrunnerBusy) return;
    reloadNetrunner();
    render();
  });
  const nrMode = () => ((state.netrunner || {}).wifi || {}).mode;
  const nrDraft = () => state.nrUi || (state.nrUi = {});

  $('#nrRadioOff')?.addEventListener('click', () => {
    if (state.netrunnerBusy) return;
    const m = nrMode();
    if (m === 'AP' || m === 'CLIENT') {
      if (!confirm('Turn the VRX’s Wi-Fi off?\n\nThe radio is powered down. Anything joined to it is disconnected.')) return;
      nrDraft().radio = 'off';
      netrunnerSimple(m === 'CLIENT' ? 'client/disconnect' : 'ap/disable', 'Turning Wi-Fi off…');
      return;
    }
    nrDraft().radio = 'off'; render();
  });
  $('#nrRadioOn')?.addEventListener('click', () => { nrDraft().radio = 'on'; netrunnerSimple('radio/prepare', 'Reading available radio channels…'); });
  $('#nrReadChannels')?.addEventListener('click', () => netrunnerSimple('radio/prepare', 'Reading available radio channels…'));
  $('#nrModeApT')?.addEventListener('click', () => { nrDraft().mode = 'AP'; render(); $('#nrPsk')?.focus(); });
  $('#nrModeClientT')?.addEventListener('click', () => { nrDraft().mode = 'CLIENT'; render(); $('#nrJoinSsid')?.focus(); });
  $('#nrReset')?.addEventListener('click', () => {
    if (state.netrunnerBusy) return;
    if (!state.nrConfirmReset) { state.nrConfirmReset = true; render(); return; }
    state.nrConfirmReset = false;
    invalidateNetrunnerRead(); state.netrunnerBusy = 'Resetting to factory default…'; state.netrunnerError = null; state.netrunnerSteps = null; render();
    const m = nrMode();
    post(m === 'CLIENT' ? 'client/disconnect' : 'ap/disable')
      .then(() => post('persist/clear'))
      .then(({ data: j }) => { state.netrunnerBusy = null; state.netrunnerSteps = j.steps || null; state.netrunnerError = j.ok ? null : (j.message || j.error || 'Reset failed.'); state.netrunner = null; render(); })
      .catch(e => { state.netrunnerBusy = null; state.netrunnerError = String(e); render(); });
  });
  $('#nrBootKeep')?.addEventListener('click', () => { if (state.netrunnerBusy) return; (state.nrUi || (state.nrUi = {})).sessionOnly = false; render(); });
  $('#nrBootSession')?.addEventListener('click', () => { if (state.netrunnerBusy) return; (state.nrUi || (state.nrUi = {})).sessionOnly = true; render(); });
  $('#nrBootClear')?.addEventListener('click', () => {
    if (state.netrunnerBusy) return;
    if (!((state.netrunner || {}).persistence || {}).persistent) return;
    netrunnerSimple('persist/clear', 'Forgetting the saved Wi-Fi…');
  });
  $('#nrGo')?.addEventListener('click', () => netrunnerEnable());
  $('#nrJoinGo')?.addEventListener('click', () => netrunnerJoin());
  $('#nrJoinAddr')?.addEventListener('change', e => {
    state.nrJoin = Object.assign({}, state.nrJoin, { ssid: ($('#nrJoinSsid') || {}).value || '', passphrase: ($('#nrJoinPsk') || {}).value || '' });
    (state.nrUi || (state.nrUi = {})).addressing = e.target.value; render();
  });

  const fwd = on => {
    if (state.netrunnerBusy) return;
    invalidateNetrunnerRead(); state.netrunnerBusy = 'ip-forward'; render();
    post('ip-forward/' + (on ? 'enable' : 'disable')).then(({ data: j }) => {
      state.netrunnerBusy = null; state.nrFwdError = j.ok ? null : (j.message || j.error || null); state.netrunner = null; render();
    }).catch(e => { state.netrunnerBusy = null; state.nrFwdError = String(e); render(); });
  };
  $('#nrFwdOn')?.addEventListener('click', () => fwd(true));
  $('#nrFwdOff')?.addEventListener('click', () => fwd(false));
  $('#nrScan')?.addEventListener('click', () => {
    if (state.netrunner?.network_read_only) void startWifiSetup('CLIENT');
    else netrunnerSimple('scan', 'Listening…', {reload: false});
  });
  $('#nrToolsInstall')?.addEventListener('click', () => netrunnerSimple('tools/install', 'Installing Netrunner software…'));
  (document.querySelectorAll('[data-nr-join]') || []).forEach(btn => {
    btn.onclick = () => {
      if (state.netrunner?.network_read_only) {
        state.nrClientJoin = {ssid: btn.dataset.nrJoin, security: btn.dataset.nrSecured === '0' ? 'open' : 'wpa2', hidden: false};
        render();
        ($('#nrClientJoinPassword')?.disabled ? $('#nrClientJoinGo') : $('#nrClientJoinPassword'))?.focus();
        return;
      }
      state.nrJoin = Object.assign({}, state.nrJoin, { ssid: btn.dataset.nrJoin, open: btn.dataset.nrSecured === '0' });
      const u = state.nrUi || (state.nrUi = {}); u.radio = 'on'; u.mode = 'CLIENT';
      state.nrJoinError = null; render(); $('#nrJoinPsk')?.focus();
    };
  });
  $('#nrStartupUpdate')?.addEventListener('click', () => updateNetrunnerStartup(false));
  $('#nrStartupApply')?.addEventListener('click', () => updateNetrunnerStartup(true));

  $('#nrHandoffSave')?.addEventListener('click', async () => {
    const body = { enabled: !!$('#nrHandoffEnabled')?.checked, usb_timeout_seconds: Number($('#nrHandoffTimeout')?.value), wifi_mode: $('#nrHandoffMode')?.value };
    state.nrHandoffBusy = true; state.nrHandoffResult = null; render();
    try {
      const { ok, data } = await post('usb-handoff', body);
      const good = !!(ok && data?.ok);
      if (good && state.netrunner) state.netrunner.usb_handoff = data;
      state.nrHandoffResult = { ok: good, text: good ? 'Saved on this PC. Receiver unchanged.' : (data?.message || 'Draft save was not confirmed.') };
    } catch (e) { state.nrHandoffResult = { ok: false, text: 'Draft save was not confirmed. ' + safeErr(e) }; }
    finally { state.nrHandoffBusy = false; render(); }
  });
}

/* --- render + lifecycle --------------------------------------------------- */
function render() {
  $('#content').innerHTML = netrunnerPanel();
  bindNetrunner();
}

function pollNetwork() {
  if (state.nrWifiSetupOpen && state.netrunner?.reachable) return;
  if (!state.netrunnerBusy && !state.nrBoot && !$('#nrClientJoinForm')?.contains(document.activeElement)
    && !$('#nrClientJoinPassword')?.value && !$('#nrEmbeddedApForm')?.contains(document.activeElement)
    && !$('#nrUsbPolicy')?.contains(document.activeElement)
    && !$('#nrUsbPolicy')?.dataset?.edited
    && !$('#nrEmbeddedApPassword')?.value && !$('#nrStartupPolicyForm')?.contains(document.activeElement)
    && !$('#nrStartupPassword')?.value) reloadNetrunner();
}

const viewTheme = $('#view-theme');
viewTheme?.addEventListener('change', () => {
  document.documentElement.dataset.theme = viewTheme.value === 'day' ? 'day' : '';
});
$('#advanced')?.addEventListener('change', () => render());

render();
setInterval(pollNetwork, 15000);

// An embedded view follows the desktop shell's presentation preferences.
{
  const origin = document.referrer.match(/^http:\/\/127[.]0[.]0[.]1:[0-9]{1,5}(?=\/|$)/)?.[0];
  if (window.parent !== window && origin) {
    document.documentElement.dataset.embedded = 'true';
    window.addEventListener('message', event => {
      if (event.source !== window.parent || event.origin !== origin) return;
      const context = event.data;
      if (context?.type !== 'ascent:widget:presentation' ||
          !['day', 'night'].includes(context.theme) || typeof context.advanced !== 'boolean') return;
      const theme = document.querySelector('#view-theme');
      const value = context.theme === 'day' ? 'day' : 'night';
      if (theme && theme.value !== value) {
        theme.value = value;
        theme.dispatchEvent(new Event('change'));
      }
      const advanced = document.querySelector('#advanced');
      if (advanced && advanced.checked !== context.advanced) {
        advanced.checked = context.advanced;
        advanced.dispatchEvent(new Event('change'));
      }
    });
  }
}
