const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../widget/netrunner.js'), 'utf8')
  .split('const viewTheme =')[0];
const window = {}; window.parent = window;
const context = vm.createContext({window, document: {}, calls: [], replies: []});
vm.runInContext(source, context);
vm.runInContext(`post = async (route, body) => {
  calls.push({route, body});
  const next = replies.shift();
  if (next === 'throw') throw Error('lost response');
  return next;
};`, context);
const run = script => vm.runInContext(script, context);
const request = {ssid: 'fixture', passphrase: 'example-passphrase', channel: 6};
const capabilities = {startup_policy_available: true, startup_policy_save_available: true,
  startup_policy_install_available: true};
const ok = data => ({ok: true, data: {ok: true, ...data}});

async function scenario(replies) {
  context.calls.length = 0;
  context.replies = replies;
  const result = await run('keepEmbeddedAccessPoint')(request, capabilities);
  return {result, calls: JSON.parse(JSON.stringify(context.calls))};
}

async function clickScenario({updating = false, keep = true, startOk = true} = {}) {
  const listeners = {};
  const fields = {
    '#nrEmbeddedApForm': {reportValidity: () => true},
    '#nrEmbeddedApSsid': {value: 'fixture'},
    '#nrEmbeddedApPassword': {value: 'example-passphrase'},
    '#nrEmbeddedApChannel': {value: '6'},
    '#nrEmbeddedApKeep': {checked: keep},
    '#nrEmbeddedApGo': {},
  };
  for (const [selector, field] of Object.entries(fields))
    field.addEventListener = (event, callback) => { listeners[selector + ':' + event] = callback; };
  const recorded = [];
  const browser = vm.createContext({window, document: {
    querySelector: selector => fields[selector] || null,
    querySelectorAll: () => [],
  }, recorded});
  vm.runInContext(source, browser);
  vm.runInContext(`render = () => {}; reloadNetrunner = async () => {};
    state.netrunner = {ap_update_available: ${updating}, startup_policy_available: true,
      startup_policy_save_available: true, startup_policy_install_available: true};
    post = async (route, body) => {
      recorded.push({route, body: JSON.parse(JSON.stringify(body))});
      if (route.startsWith('ap/')) return {ok: ${startOk}, data: {ok: ${startOk}, state: 'AP'}};
      if (route === 'startup/read-policy') return {ok: true, data: {ok: true, state: 'saved', mode: 'OFF'}};
      if (route === 'startup/save-policy') return {ok: true, data: {ok: true, state: 'saved', mode: 'AP'}};
      throw Error('unexpected route');
    }; bindNetrunner();`, browser);
  await listeners['#nrEmbeddedApGo:click']();
  return {calls: recorded, result: vm.runInContext('state.nrClientLinkResult', browser), fields};
}

(async () => {
  let trial = await scenario([ok({state: 'saved', mode: 'CLIENT'}), ok({state: 'saved', mode: 'AP'})]);
  assert.equal(trial.result, null);
  assert.deepEqual(trial.calls.map(x => x.route), ['startup/read-policy', 'startup/save-policy']);
  assert.deepEqual(trial.calls[1].body, {mode: 'AP', ...request});

  trial = await scenario([ok({state: 'absent', install_ready: true}), ok({state: 'saved', mode: 'OFF'}),
    ok({state: 'saved', mode: 'AP'})]);
  assert.equal(trial.result, null);
  assert.deepEqual(trial.calls.map(x => x.route), ['startup/read-policy', 'startup/install-policy', 'startup/save-policy']);

  for (const unsafe of ['incomplete', 'unverified']) {
    trial = await scenario([ok({state: unsafe})]);
    assert.match(trial.result, /not replaced/);
    assert.equal(trial.calls.length, 1);
  }
  trial = await scenario([ok({state: 'absent', install_ready: false})]);
  assert.match(trial.result, /not set up/);
  assert.equal(trial.calls.length, 1);
  trial = await scenario([ok({state: 'absent', install_ready: true}), 'throw']);
  assert.match(trial.result, /not confirm/);
  assert.deepEqual(trial.calls.map(x => x.route), ['startup/read-policy', 'startup/install-policy']);
  trial = await scenario([ok({state: 'saved', mode: 'OFF'}), {ok: false, data: {ok: false}}]);
  assert.match(trial.result, /not confirm/);

  let click = await clickScenario();
  assert.deepEqual(click.calls.map(x => x.route), ['ap/configure-session', 'startup/read-policy', 'startup/save-policy']);
  assert.match(click.result.text, /startup settings saved/);
  assert.equal(click.fields['#nrEmbeddedApPassword'].value, '');
  click = await clickScenario({updating: true});
  assert.deepEqual(click.calls.map(x => x.route), ['ap/update-session', 'startup/read-policy', 'startup/save-policy']);
  click = await clickScenario({keep: false});
  assert.deepEqual(click.calls.map(x => x.route), ['ap/configure-session']);
  assert.match(click.result.text, /Startup settings were not changed/);
  click = await clickScenario({startOk: false});
  assert.deepEqual(click.calls.map(x => x.route), ['ap/configure-session']);
})().catch(error => {console.error(error); process.exitCode = 1;});
