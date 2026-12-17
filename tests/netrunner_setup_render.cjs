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
    globalThis.realReload = reloadNetrunner; reloadNetrunner = async () => {};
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
  const hardware = widget();
  hardware.run(`state.netrunner.runtime_capabilities = {
    schema:'ascent.widget.runtime-capabilities.v1', receiver_session:{receiver_id:'test', boot_id:'boot'},
    receiver_profile:{status:'matched', family:'max', variant:'hf', definition_id:'vrx.max.hf', definition_revision:'6'},
    operations:{}
  };`);
  assert.match(hardware.run('netrunnerPanel()'), /MAX HF/);
  hardware.run(`Object.assign(state.netrunner,{network_read_only:true, observed_wifi_mode:null,
    observed_access_point:{state:'enabled',interface:'wlan0'}})`);
  assert.match(hardware.run('netrunnerPanel()'), /ACCESS POINT/);
  assert.doesNotMatch(hardware.run('netrunnerPanel()'), /id="nrApStop"|STOP AP/);
  hardware.run("state.netrunner.observed_wifi_mode='CLIENT'");
  assert.doesNotMatch(hardware.run('netrunnerPanel()'), /ACCESS POINT/);
  hardware.run("state.netrunner.observed_wifi_mode=null;state.netrunner.observed_access_point.interface='other'");
  assert.match(hardware.run('netrunnerPanel()'), /NOT READ/);
  hardware.run("state.netrunner.observed_access_point.interface='wlan0'");
  hardware.run('state.netrunner.runtime_capabilities.receiver_session = null');
  assert.match(hardware.run('netrunnerPanel()'), /NOT READ/);
  assert.doesNotMatch(hardware.run('netrunnerPanel()'), /Receiver profile/);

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

  const failed = widget();
  failed.run('state.failPrepare = true;');
  failed.handlers['#nrWifiSetup']();
  failed.handlers['#nrSetupClient']();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(JSON.parse(JSON.stringify(failed.calls)), [['wifi/prepare', 'CLIENT']]);
  assert.match(failed.run('netrunnerPanel()'), /Could not prepare/);
})().catch(error => {console.error(error); process.exitCode = 1;});

{
  const vrx = widget();
  vrx.run(`Object.assign(state.netrunner, {device_name:'Ascent_VRX',
    classic_phone_handoff:{sd:{mounted:true,writable:true,filesystem:'exfat'},wifi_assets:'verified',
      running_profile:'stock',automatic_wifi:{installed:false,enabled:false}},
    runtime_capabilities:{schema:'ascent.widget.runtime-capabilities.v1',
      receiver_profile:{status:'matched',definition_id:'vrx.classic',family:'classic',definition_revision:'1'},
      receiver_session:{receiver_id:'fixture',boot_id:'fixture-boot'},
      operations:{'wifi.usb.policy':{available:true}}}})`);
  const closed = vrx.run('netrunnerPanel()');
  assert.match(closed,/Ascent VRX/);
  assert.doesNotMatch(closed,/RTSP STARTUP/);
  vrx.run("Object.assign(state.netrunner.classic_phone_handoff,{rtsp:{running:false,listening:false},automatic_wifi:{usb_held:true,mode:'AP',installed:true,enabled:true,usb_timeout_seconds:45,message:'Update NetRunner in Widget Manager.'}})");
  const held = vrx.run('netrunnerPanel()');
  assert.match(held,/OFF · USB connected/);
  assert.match(held,/Saved mode.*Access point/s);
  assert.match(held,/Update NetRunner in Widget Manager/);
  assert.match(held,/RTSP STARTUP.*No listener/s);
  vrx.run("state.netrunner.classic_phone_handoff.automatic_wifi={installed:false,enabled:false}");
  for (const [running,listening,expected] of [[true,false,/Profile running.*Yes.*No listener/s],
      [false,true,/Profile running.*No.*Listening/s],[null,null,/Unknown.*Unknown/s]]) {
    vrx.run('state.netrunner.classic_phone_handoff.rtsp='+JSON.stringify({running,listening}));
    assert.match(vrx.run('netrunnerPanel()').split('RTSP STARTUP')[1],expected);
  }
  assert.match(closed,/SET UP WI-FI/);
  assert.doesNotMatch(closed,/nrUsbPolicy|PHONE HANDOFF|WI-FI ACCESS POINT|Running stream/);
  vrx.handlers['#nrWifiSetup']();
  const setup = vrx.run('netrunnerPanel()');
  assert.match(setup,/CLIENT · JOIN A NETWORK/);
  assert.match(setup,/AP · CREATE AN ACCESS POINT/);
  // The released host only offers boot policy. Never dispatch a live Max
  // operation to that host. Available client operations use the common flow.
  assert.match(setup,/disabled>CLIENT/);
  vrx.handlers['#nrSetupClient']();
  assert.deepEqual(vrx.calls, []);
  vrx.handlers['#nrSetupAp']();
  assert.deepEqual(vrx.calls, []);
  const html = vrx.run('netrunnerPanel()');
  assert.match(html,/SAVE AND ENABLE ON NEXT BOOT/);
  assert.doesNotMatch(html,/nrUsbRtsp/);
  vrx.run('Object.assign(state.netrunner.classic_phone_handoff.automatic_wifi,{rtsp_supported:true,rtsp_enabled:true})');
  assert.match(vrx.run('netrunnerPanel()'),/id="nrUsbRtsp" type="checkbox" checked/);
  vrx.run('state.netrunner.classic_phone_handoff.automatic_wifi.rtsp_supported=false');
  assert.doesNotMatch(html,/TURN ON ACCESS POINT|nrUsbDisable|PHONE HANDOFF|WI-FI ACCESS POINT/);
  assert.match(html,/type="password"/);
  assert.match(html,/id="nrUsbName"/);
  assert.match(html,/id="nrUsbPassword"[^>]+value="12345678"/);
  // The only first-generation addition, the USB timeout, is in the advanced
  // section and therefore hidden by default.
  assert.doesNotMatch(html,/id="nrUsbSeconds"/);
  vrx.run("document.querySelector = (s => s === '#advanced' ? {checked:true} : null)");
  assert.match(vrx.run('netrunnerPanel()'),/Running stream/);
  assert.match(vrx.run('netrunnerPanel()'),/id="nrUsbSeconds"[^>]+value="60"/);
  vrx.run('document.querySelector = (s => null)');
  vrx.run('state.netrunner.classic_phone_handoff.automatic_wifi={installed:true,enabled:true,usb_timeout_seconds:45}');
  vrx.run("state.netrunner.classic_phone_handoff.automatic_wifi.enabled=false");
  assert.match(vrx.run('netrunnerPanel()'),/id="nrUsbPassword"[^>]+value="12345678"/);
  vrx.run("state.netrunner.classic_phone_handoff.automatic_wifi.enabled=true");
  const edit = vrx.run('netrunnerPanel()');
  // Editing an installed policy preserves the saved timeout and does NOT refill
  // the default password (so a re-save never clobbers the operator's password).
  assert.match(edit,/next save uses 60 s/i);
  assert.match(edit,/Saved USB timeout[\s\S]*45 s[\s\S]*nrUsbDisable/);
  assert.doesNotMatch(edit,/id="nrUsbPassword"[^>]+value="12345678"/);
  assert.match(edit,/id="nrUsbPassword"[^>]+value=""/);
  vrx.run("state.netrunner.runtime_capabilities.operations['wifi.client.startup'] = {available:true}");
  vrx.handlers['#nrSetupClient']();
  const startupClient = vrx.run('netrunnerPanel()');
  assert.match(startupClient, /nrUsbHidden/);
  assert.match(startupClient, /id="nrUsbPassword"[^>]*value=""/);
  assert.doesNotMatch(startupClient, /12345678|RESCAN NETWORKS/);
  assert.deepEqual(vrx.calls, []);
  vrx.run("delete state.netrunner.runtime_capabilities.operations['wifi.client.startup']; state.netrunner.runtime_capabilities.operations['wifi.client.prepare'] = {available:true}");
  assert.doesNotMatch(vrx.run('netrunnerPanel()'),/disabled>CLIENT/);
  vrx.handlers['#nrSetupClient']();
  assert.deepEqual(JSON.parse(JSON.stringify(vrx.calls)), [['wifi/prepare', 'CLIENT']]);
  vrx.run("state.nrWifiSetupMode = 'AP'; state.netrunner.runtime_capabilities.receiver_session=null");
  assert.doesNotMatch(vrx.run('netrunnerPanel()'),/nrUsbPolicy/);
  for (const name of ['Ascent_VRX_max_HF','Ascent_VRX_max_WF','Ascent_VRX_Pro']) {
    vrx.run("state.netrunner.runtime_capabilities.receiver_session={boot_id:'b',receiver_id:'r'};state.netrunner.device_name="+JSON.stringify(name));
    assert.doesNotMatch(vrx.run('netrunnerPanel()'),/nrUsbPolicy|nrUsbDisable/);
  }
}

// Use the requested 60 seconds for a legacy 45-second setting when the
// Advanced timeout field is hidden, and use the edited value when it is shown.
(async () => {
  const vrx = widget();
  vrx.run(`Object.assign(state.netrunner, {device_name:'Ascent_VRX', serial_number:'FIX',
    classic_phone_handoff:{sd:{mounted:true,writable:true,filesystem:'exfat'},wifi_assets:'verified',
      running_profile:'stock',automatic_wifi:{installed:true,enabled:true,usb_timeout_seconds:45}},
    runtime_capabilities:{schema:'ascent.widget.runtime-capabilities.v1',
      receiver_profile:{status:'matched',definition_id:'vrx.classic',family:'classic',definition_revision:'1'},
      receiver_session:{receiver_id:'fixture',boot_id:'boot-7'},
      operations:{'wifi.usb.policy':{available:true}}}})`);
  vrx.run(`
    globalThis.__submit = null; globalThis.__posted = null;
    globalThis.__els = {'#nrUsbPolicy': {reportValidity: () => true,
        addEventListener: () => {}},
      '#nrUsbSave': {addEventListener: (ev, h) => { if (ev === 'click') globalThis.__submit = h; }},
      '#nrUsbName': {value: 'MYNET'}, '#nrUsbPassword': {value: 'operatorpw'},
      '#nrUsbSeconds': null, '#nrUsbDisable': null, '#advanced': null};
    document.querySelector = (s) => (s in globalThis.__els ? globalThis.__els[s] : null);
    post = async (route, body) => { globalThis.__posted = {route, body};
      return {ok: true, data: {ok: true, enabled: body.enabled, usb_timeout_seconds: body.usb_timeout_seconds}}; };
    reloadNetrunner = async () => {};
    bindVrxUsbPolicy(); __submit({preventDefault(){}});
  `);
  await new Promise(resolve => setImmediate(resolve));
  assert.match(vrx.run('state.nrUsbResult.text'), /Access point saved and enabled.*60 seconds/);
  const hidden = vrx.run('globalThis.__posted');
  assert.equal(hidden.route, 'startup/usb-policy');
  assert.equal(hidden.body.enabled, true);
  assert.equal(hidden.body.usb_timeout_seconds, 60);
  assert.equal(hidden.body.ssid, 'MYNET');
  // With Advanced on and the field edited, the edited value is submitted.
  vrx.run(`globalThis.__els['#nrUsbSeconds'] = {value: '120'}; globalThis.__posted = null;
    bindVrxUsbPolicy(); __submit({preventDefault(){}});`);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(vrx.run('globalThis.__posted').body.usb_timeout_seconds, 120);
})().catch(error => { console.error(error); process.exitCode = 1; });

// The shared client form stages a boot policy on the first generation. It
// must never prepare the live Max radio or send the AP default password.
(async () => {
  const w = widget();
  w.run(`Object.assign(state.netrunner,{device_name:'Ascent_VRX',
    classic_phone_handoff:{automatic_wifi:{installed:true,enabled:true,usb_timeout_seconds:45}},
    runtime_capabilities:{schema:'ascent.widget.runtime-capabilities.v1',
      receiver_profile:{status:'matched',definition_id:'vrx.classic',family:'classic',definition_revision:'1'},
      receiver_session:{receiver_id:'fixture',boot_id:'fixture-boot'},
      operations:{'wifi.usb.policy':{available:true},'wifi.client.startup':{available:true}}}})`);
  const stale = w.run(`getJson=()=>new Promise(resolve=>{globalThis.finishRead=resolve}); realReload()`);
  w.handlers['#nrWifiSetup']();
  w.run('finishRead({ok:false}); globalThis.polls=0; reloadNetrunner=async()=>{polls++}; pollNetwork()');
  await stale;
  assert.equal(w.run('polls'),0);
  assert.equal(w.run('state.netrunner.reachable'),true);
  w.handlers['#nrSetupClient']();
  assert.deepEqual(w.calls, []);
  assert.match(w.run('netrunnerPanel()'),/nrUsbHidden/);
  assert.match(w.run('netrunnerPanel()'),/id="nrUsbSave" type="button"/);
  w.run(`globalThis.fields = {
    '#nrUsbPolicy': {reportValidity:()=>true,addEventListener:()=>{}},
    '#nrUsbSave': {addEventListener:(k,h)=>{if(k==='click') globalThis.submit=h;}},
    '#nrUsbName':{value:'fixture'}, '#nrUsbPassword':{value:'fixture-only'}, '#nrUsbHidden':{checked:true}};
    document.querySelector=s=>fields[s]||null;
    post=async (route, body)=>{globalThis.payload=JSON.stringify([route,body]);return {ok:true,data:{enabled:true,mode:'CLIENT',usb_timeout_seconds:60,ok:true}}};
    bindVrxUsbPolicy(); submit({preventDefault(){}});`);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(JSON.parse(w.run('payload')),['startup/usb-policy',{
    enabled:true, expected_boot_id:'fixture-boot',usb_timeout_seconds:60,ssid:'fixture',
    passphrase:'fixture-only',hidden:true,mode:'CLIENT'}]);
  assert.equal(w.run("fields['#nrUsbPassword'].value"),'');
  assert.equal(w.run('state.nrUsbResult.ok'),true);
  await w.run("globalThis.original=state.netrunner; getJson=async()=>{throw Error('offline')}; realReload()");
  assert.match(w.run('netrunnerPanel()'), /Client saved and enabled/);
  assert.match(w.run('netrunnerPanel()'), /Network status could not be read/);
  await w.run('getJson=async()=>({ok:true,data:original}); realReload()');
  w.run(`globalThis.saves = 0;
    post=()=>new Promise(resolve=>{saves++; globalThis.reply=resolve});
    submit(); submit();`);
  assert.equal(w.run('saves'),1);
  await w.run("globalThis.reads=0; getJson=async()=>{reads++;return {ok:false}}; realReload()");
  assert.equal(w.run('reads'),0);
  assert.match(w.run('netrunnerPanel()'), /Saving Wi-Fi startup/);
  assert.doesNotMatch(w.run('netrunnerPanel()'), /Network status could not be read/);
  w.run("reply({ok:true,data:{ok:false,message:'Save refused. Receiver busy.'}})");
  await new Promise(resolve => setImmediate(resolve));
  await w.run("getJson=async()=>{throw Error('offline')}; realReload()");
  assert.match(w.run('netrunnerPanel()'), /Save refused. Receiver busy/);
  assert.equal(w.run('saves'),1);
  await w.run('getJson=async()=>({ok:true,data:original}); realReload()');
  w.run("post=async()=>{throw Error('response lost')}; submit()");
  await new Promise(resolve => setImmediate(resolve));
  await w.run(`getJson=async()=>({ok:true,data:{reachable:false,runtime_capabilities:{
    receiver_session:{receiver_id:null,boot_id:null}}}}); realReload()`);
  assert.match(w.run('netrunnerPanel()'), /Save unconfirmed/);
  await w.run(`getJson=async()=>({ok:true,data:{reachable:true,runtime_capabilities:{
    receiver_session:{receiver_id:'other',boot_id:'other'}}}}); realReload()`);
  assert.equal(w.run('state.nrUsbResult'),null);
})().catch(error => {console.error(error); process.exitCode = 1;});
