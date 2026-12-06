const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../widget/netrunner.js'), 'utf8')
  .split('const viewTheme =')[0];

function widget() {
  const handlers = {};
  const window = {};
  window.parent = window;
  const buttons = ['#nrWifiSetup', '#nrSetupClient', '#nrSetupAp', '#nrScan'];
  const document = {
    querySelector: selector => buttons.includes(selector)
      ? {addEventListener: (_, handler) => { handlers[selector] = handler; }} : null,
    querySelectorAll: () => []
  };
  const calls = [];
  const context = vm.createContext({window, document, calls});
  vm.runInContext(source, context);
  const run = script => vm.runInContext(script, context);
  run(`
    render = () => {};
    reloadNetrunner = async () => {};
    state.netrunner = {reachable: true, network_read_only: true, observed: {interfaces: []},
      wifi_prepare_available: true, ap_channel_read_available: true, ap_start_available: true,
      device_name:'Ascent_VRX_max_WF', serial_number:'FIXTURE'};
    post = async (route, body) => {
      calls.push([route, body?.mode ?? null]);
      if (route === 'wifi/prepare') return {ok: !state.failPrepare, data: {ok: !state.failPrepare, mode: body.mode}};
      if (route === 'scan') return {ok: true, data: {ok: true, networks: [
        {ssid:'fixture 2.4 GHz', frequency:2412}, {ssid:'fixture 5 GHz', frequency:5180}
      ]}};
      if (route === 'ap/read-channels') return {ok: true, data: {ok: true, channels: [1, 6, 36]}};
      throw Error('Unexpected test request: ' + route);
    };
    bindNetrunner();
  `);
  return {handlers, calls, run};
}

(async () => {
  const unbound = widget();
  unbound.run(`state.netrunner.runtime_capabilities = {
    schema: 'ascent.widget.runtime-capabilities.v1', receiver_session: null,
    operations: {'wifi.client.prepare': {available: true}}
  };`);
  unbound.handlers['#nrWifiSetup']();
  assert.match(unbound.run('netrunnerPanel()'), /aria-pressed="false" disabled>CLIENT/);
  assert.match(unbound.run('netrunnerPanel()'), /aria-pressed="false" disabled>AP/);

  const connected = widget();
  connected.handlers['#nrWifiSetup']();
  connected.run(`
    state.nrWifiSetupMode = 'CLIENT';
    state.netrunner.observed_wifi_mode = 'CLIENT';
    state.netrunner.client_disconnect_available = true;
    state.netrunner.client_reconnect_available = true;
    state.netrunner.runtime_capabilities = {
      schema: 'ascent.widget.runtime-capabilities.v1',
      receiver_session: {receiver_id: 'fixture', boot_id: 'boot'},
      operations: {'wifi.client.disconnect': {available: true}}
    };
  `);
  assert.match(connected.run('netrunnerPanel()'), /DISCONNECT WI-FI CLIENT/);
  assert.doesNotMatch(connected.run('netrunnerPanel()'), /RECONNECT WI-FI CLIENT/);
  connected.run('state.netrunner.runtime_capabilities.receiver_session.boot_id = null');
  assert.doesNotMatch(connected.run('netrunnerPanel()'), /DISCONNECT WI-FI CLIENT/);

  const client = widget();
  assert.match(client.run('netrunnerPanel()'), /SET UP WI-FI/);
  client.run(`state.netrunner.observed.interfaces = [{name:'wlan0', up:true, address:null}];`);
  assert.match(client.run('netrunnerPanel()'), /<th>INTERFACE<\/th>/);
  assert.match(client.run('netrunnerPanel()'), />UP<\/span>/);
  assert.match(client.run('netrunnerPanel()'), /Interface state does not establish the Wi-Fi mode/);
  assert.match(client.run('netrunnerPanel()'), />NOT READ<\/span>/);
  client.handlers['#nrWifiSetup']();
  assert.deepEqual(JSON.parse(JSON.stringify(client.calls)), []);
  const setup = client.run('netrunnerPanel()');
  assert.match(setup, /CLIENT · JOIN A NETWORK/);
  assert.match(setup, /AP · CREATE AN ACCESS POINT/);
  assert.match(setup, /2.4 GHz/);
  client.handlers['#nrSetupClient']();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(JSON.parse(JSON.stringify(client.calls)), [['wifi/prepare', 'CLIENT'], ['scan', null]]);
  assert.deepEqual(Array.from(client.run('state.nrScan.map(row => row.frequency)')), [2412]);

  const ap = widget();
  ap.handlers['#nrWifiSetup']();
  ap.handlers['#nrSetupAp']();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(JSON.parse(JSON.stringify(ap.calls)), [['wifi/prepare', 'AP'], ['ap/read-channels', null]]);
  const apSetup = ap.run('netrunnerPanel()');
  assert.match(apSetup, /TURN ON ACCESS POINT/);
  assert.match(apSetup, /ASCENT-VRX-MAX-WF-FIXTURE/);
  assert.match(apSetup, /value="12345678"/);
  assert.match(apSetup, /<option value="6" selected/);
  assert.doesNotMatch(apSetup, /<option value="36"/);
  assert.match(apSetup, /startup policy is unavailable/i);
  ap.run(`state.netrunner.startup_policy_available = true;
          state.netrunner.startup_policy_save_available = true;`);
  assert.match(ap.run('netrunnerPanel()'), /id="nrEmbeddedApKeep" type="checkbox" checked/);
  ap.run('state.nrEmbeddedApKeep = false');
  assert.doesNotMatch(ap.run('netrunnerPanel()'), /id="nrEmbeddedApKeep" type="checkbox" checked/);

  const failed = widget();
  failed.run('state.failPrepare = true;');
  failed.handlers['#nrWifiSetup']();
  failed.handlers['#nrSetupClient']();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(JSON.parse(JSON.stringify(failed.calls)), [['wifi/prepare', 'CLIENT']]);
  assert.match(failed.run('netrunnerPanel()'), /Could not prepare/);
})().catch(error => {console.error(error); process.exitCode = 1;});
