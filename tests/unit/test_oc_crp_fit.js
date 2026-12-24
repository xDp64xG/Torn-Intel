'use strict';

const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.resolve(__dirname, '..', '..');
const script = fs.readFileSync(path.join(root, 'scripts', 'tampermonkey', 'Torn OC CRP Fit.user.js'), 'utf8');
const currentTable = JSON.parse(fs.readFileSync(path.join(root, 'data', 'oc_crp_table.json'), 'utf8'));
const newNames = ['Disorderly Conduct', 'Earn Your Stripes'];
const oldTable = { crimes: currentTable.crimes.filter(crime =>
  ![...newNames, 'Caught in the Crossfire'].includes(crime.name)
) };

function harness(start = false, profile = 'GTS') {
  const storage = new Map([['gts_crp_table_cache_2_GTS', JSON.stringify(oldTable)]]);
  if (profile) storage.set('gts_crp_table_profile', profile);
  const requests = [];
  const warnings = [];
  const intervals = [];
  const context = vm.createContext({
    GM_getValue: (key, fallback) => storage.has(key) ? storage.get(key) : fallback,
    GM_setValue: (key, value) => storage.set(key, value),
    GM_registerMenuCommand: () => {},
    GM_addStyle: () => {},
    GM_xmlhttpRequest: options => requests.push(options),
    console: { log: () => {}, warn: message => warnings.push(message) },
    document: { getElementById: () => null, addEventListener: () => {}, body: {} },
    window: { addEventListener: () => {} },
    location: { pathname: '/factions.php', search: '?step=your', hash: '' },
    MutationObserver: class { observe() {} },
    URLSearchParams,
    clearTimeout,
    setInterval: (callback, delay) => intervals.push({ callback, delay })
  });
  const instrumented = script.replace('  const initialTableRequest = loadTable();', `
  globalThis.testApi = {
    loadTable, setTableProfile, tableCacheKey, crimeIn, collectCardSlots, scan, renderPanel,
    names: () => Array.from(crimesByName.keys()),
    status: () => tableStatus,
    profile: () => tableProfile,
    highlights: () => highlights,
    useEmptySlots: () => {
      collectSlots = () => [];
      drawHighlights = () => {};
    },
    useSlots: slots => {
      collectSlots = () => slots;
      drawHighlights = () => {};
      renderPanel = () => {};
      updateRequirements = () => {};
    }
  };
  ${start ? '' : 'return;'}
  const initialTableRequest = loadTable();`);
  assert.notStrictEqual(instrumented, script);
  vm.runInContext(instrumented, context);
  return { api: context.testApi, storage, requests, warnings, intervals, context };
}

function reply(request, data) {
  request.onload({ status: 200, responseText: JSON.stringify(data) });
}

async function newJsonCrimesAreHighlightedDespiteAnOldCache() {
  const h = harness();
  const pending = h.api.loadTable();
  assert.strictEqual(h.requests.length, 1, 'a saved table must not prevent a remote refresh');
  assert(!h.api.names().includes('disorderly conduct'));
  reply(h.requests[0], currentTable);
  await pending;

  const results = [];
  for (const name of newNames) {
    const title = { children: [], textContent: name };
    const card = {
      textContent: name,
      querySelector: () => null,
      querySelectorAll: selector => selector === 'a[href]' ? [] : [title]
    };
    const crime = h.api.crimeIn(card);
    assert(crime, `${name} should be discovered from JSON`);
    const role = crime.roles[0];
    const slot = {
      textContent: `${role.position} Join ${role.min_cpr}%`,
      className: 'waitingJoin_test',
      querySelector: selector => selector.includes('successChance') ? { textContent: `${role.min_cpr}%` } : null,
      querySelectorAll: () => [{ children: [], textContent: role.position }]
    };
    h.api.collectCardSlots(results, card, crime, [slot]);
  }
  assert.strictEqual(results.length, 2);
  assert.deepStrictEqual(results.map(entry => entry.level), [2, 4]);
  h.api.useSlots(results);
  h.context.location.hash = '#/tab=crimes';
  h.api.scan();
  assert.strictEqual(h.api.highlights().length, 2);
  assert(h.api.highlights().every(entry => ['crp-best', 'crp-ok'].includes(entry.kind)));
}

async function unknownWeightsLoadAndCrossfireRolesUseTheirCprRequirements() {
  for (const profile of ['GTS', 'GTH']) {
    const h = harness(false, profile);
    const pending = h.api.loadTable();
    const data = profile === 'GTS' ? currentTable :
      JSON.parse(fs.readFileSync(path.join(root, 'data', 'oc_crp_table_gth.json'), 'utf8'));
    reply(h.requests[0], data);
    await pending;
    assert.strictEqual(h.api.status(), '');
    const title = { children: [], textContent: 'Caught in the Crossfire' };
    const card = {
      textContent: title.textContent,
      querySelector: () => null,
      querySelectorAll: selector => selector === 'a[href]' ? [] : [title]
    };
    const crime = h.api.crimeIn(card);
    assert(crime, `${profile} should load Crossfire despite unknown weights`);
    const slots = ['Enforcer', 'Sniper', 'Sniper', 'Assassin', 'Assassin'].map((role, index) => ({
      textContent: `${role} Join ${index === 0 ? 69 : 70}%`,
      className: 'waitingJoin_test',
      querySelector: selector => selector.includes('successChance')
        ? { textContent: `${index === 0 ? 69 : 70}%` } : null,
      querySelectorAll: () => [{ children: [], textContent: role }]
    }));
    const results = [];
    h.api.collectCardSlots(results, card, crime, slots);
    assert.deepStrictEqual(results.map(entry => entry.role.position),
      ['Enforcer', 'Sniper #1', 'Sniper #2', 'Assassin #1', 'Assassin #2']);
    h.api.useSlots(results);
    h.context.location.hash = '#/tab=crimes';
    h.api.scan();
    assert.strictEqual(h.api.highlights().find(entry => entry.slot === slots[0]).kind, 'crp-low');
    assert(h.api.highlights().filter(entry => entry.slot !== slots[0])
      .every(entry => ['crp-best', 'crp-ok'].includes(entry.kind)));
  }
}

async function unknownWeightsAreDisplayedAndRankedSeparatelyFromZero() {
  const h = harness();
  const pending = h.api.loadTable();
  reply(h.requests[0], currentTable);
  await pending;
  const unknown = {
    crime: { name: 'Unknown weight' }, role: { position: 'A', weight: null, min_cpr: 70 },
    slot: { querySelectorAll: () => [] }, level: 7, cpr: 80, occupied: false
  };
  const zero = {
    crime: { name: 'Zero weight' }, role: { position: 'B', weight: 0, min_cpr: 70 },
    slot: { querySelectorAll: () => [] }, level: 7, cpr: 70, occupied: false
  };
  h.api.useSlots([unknown, zero]);
  h.context.location.hash = '#/tab=crimes';
  h.api.scan();
  assert.strictEqual(h.api.highlights()[0].slot, zero.slot, 'known zero must rank above unknown weight');

  const panel = {
    style: {}, classList: { toggle: () => {} },
    querySelector: () => ({ addEventListener: () => {} })
  };
  h.context.document.getElementById = id => id === 'crp-panel' ? panel : null;
  h.api.renderPanel([unknown], [unknown]);
  assert.match(panel.innerHTML, /weight unknown/i);
  assert.doesNotMatch(panel.innerHTML, /weight 0\.0%/);
}

async function invalidWeightsStillRejectRemoteTables() {
  for (const weight of [-1, '0.5', undefined]) {
    const h = harness();
    const pending = h.api.loadTable();
    reply(h.requests[0], {
      crimes: [{ name: 'Invalid', tier: 7, roles: [{ position: 'Role', weight, min_cpr: 70 }] }]
    });
    await pending;
    assert.match(h.api.status(), /Refresh failed/);
    assert(h.api.names().includes('best of the lot'));
  }
}

function userscriptUpdatesUseDeveloperBranch() {
  for (const field of ['updateURL', 'downloadURL']) {
    const line = script.split('\n').find(value => value.includes(`@${field}`)) || '';
    assert.match(line, new RegExp(`@${field}\\s+https://raw\\.githubusercontent\\.com/xDp64xG/Torn-Intel/developer/`));
  }
}

async function publishedShipHappensCanBeLoaded() {
  const h = harness();
  const pending = h.api.loadTable();
  reply(h.requests[0], currentTable);
  await pending;
  const title = { children: [], textContent: 'Ship Happens' };
  const crime = h.api.crimeIn({ querySelectorAll: () => [title] });
  assert(crime, 'the published Ship Happens crime must remain readable');
  assert(crime.rolesByBase.has('spy'), 'the final role must survive JSON parsing');
}

async function futureCrimeNamesNeedNoScriptChangesAndRequestsAreDeduplicated() {
  const h = harness();
  const first = h.api.loadTable();
  const second = h.api.loadTable();
  assert.strictEqual(h.requests.length, 1);
  const future = {
    name: 'A Completely New Crime', tier: 5,
    roles: [{ position: 'A New Role', weight: 1, min_cpr: 70 }]
  };
  reply(h.requests[0], { crimes: [...currentTable.crimes, future] });
  await Promise.all([first, second]);
  assert(h.api.names().includes('a completely new crime'));
  const refresh = h.api.loadTable();
  assert.strictEqual(h.requests.length, 2, 'a subsequent refresh must request newer JSON');
  reply(h.requests[1], { crimes: [future] });
  await refresh;
  assert.strictEqual(h.api.names().length, 1, 'removed JSON crimes should not linger');
}

async function oldProfileResponsesCannotReplaceTheSelectedTable() {
  const h = harness();
  const gts = h.api.loadTable();
  h.api.setTableProfile('GTH');
  const gth = h.api.loadTable();
  const gthTable = { crimes: [{ name: 'GTH Only', tier: 2, roles: [{ position: 'Driver', weight: 1, min_cpr: 70 }] }] };
  reply(h.requests[1], gthTable);
  await gth;
  reply(h.requests[0], currentTable);
  await gts;
  assert.strictEqual(h.api.names()[0], 'gth only');
  assert.strictEqual(JSON.parse(h.storage.get('gts_crp_table_cache_2_GTH')).crimes[0].name, 'GTH Only');
}

async function failuresKeepOnlyTheSelectedSourcesCacheAndWarn() {
  for (const failure of ['onerror', 'ontimeout', 'onabort', 'invalid']) {
    const h = harness();
    const pending = h.api.loadTable();
    if (failure === 'invalid') reply(h.requests[0], { crimes: [{ name: 'Broken' }] });
    else h.requests[0][failure]();
    await pending;
    assert(h.api.names().includes('best of the lot'));
    assert.strictEqual(h.warnings.length, 1);
    assert.deepStrictEqual(JSON.parse(h.storage.get('gts_crp_table_cache_2_GTS')), oldTable);
  }
  const h = harness();
  h.api.setTableProfile('GTH');
  const pending = h.api.loadTable();
  h.requests[0].onerror();
  await pending;
  assert.strictEqual(h.api.names().length, 0, 'another profile must not use the GTS table');
  assert.match(h.api.status(), /unavailable/i);
}

async function firstVisitPromptsAndSelectionIsAlwaysVisible() {
  const h = harness(false, '');
  const elements = {};
  const panel = {
    style: {}, classList: { toggle: () => {} },
    querySelector: selector => elements[selector] || (elements[selector] = {
      addEventListener: (event, callback) => { elements[selector][event] = callback; }
    })
  };
  h.context.document.getElementById = id => id === 'crp-panel' ? panel : null;
  h.context.location.hash = '#/tab=crimes';
  h.api.useEmptySlots();
  await h.api.loadTable();
  h.api.scan();
  assert.strictEqual(h.requests.length, 0, 'a first visit should wait for a choice');
  assert.match(panel.innerHTML, /Choose a table/);
  assert(panel.innerHTML.indexOf('crp-table-select') < panel.innerHTML.indexOf('crp-body'),
    'the selector must remain visible when the panel is collapsed');

  elements['.crp-table-select select'].change({ target: { value: 'GTH' } });
  assert.strictEqual(h.storage.get('gts_crp_table_profile'), 'GTH');
  assert.match(h.requests[0].url, /\/oc_crp_table_gth\.json$/);
  assert.match(panel.innerHTML, /Loading table/);
  const gth = JSON.parse(fs.readFileSync(path.join(root, 'data', 'oc_crp_table_gth.json'), 'utf8'));
  reply(h.requests[0], gth);
  await Promise.resolve();
  await Promise.resolve();
  assert.strictEqual(h.api.names().length, gth.crimes.length);
  assert.strictEqual(h.api.status(), '');

  const restored = harness(false, 'GTH');
  assert.strictEqual(restored.api.profile(), 'GTH');
}

async function selectedFactionChangesEligibilityUsingRealJson() {
  const h = harness();
  const gts = h.api.loadTable();
  assert.match(h.requests[0].url, /\/oc_crp_table\.json$/);
  reply(h.requests[0], currentTable);
  await gts;

  const title = { children: [], textContent: 'Best of the Lot' };
  const card = {
    textContent: title.textContent,
    querySelector: () => null,
    querySelectorAll: selector => selector === 'a[href]' ? [] : [title]
  };
  const slot = {
    textContent: 'Car Thief Join 65%',
    className: 'waitingJoin_test',
    querySelector: selector => selector.includes('successChance') ? { textContent: '65%' } : null,
    querySelectorAll: () => [{ children: [], textContent: 'Car Thief' }]
  };
  function evaluate() {
    const results = [];
    h.api.collectCardSlots(results, card, h.api.crimeIn(card), [slot]);
    h.api.useSlots(results);
    h.context.location.hash = '#/tab=crimes';
    h.api.scan();
    return { highlight: h.api.highlights()[0], minCpr: results[0].role.min_cpr };
  }
  assert.strictEqual(evaluate().minCpr, 60);
  assert.strictEqual(evaluate().highlight.kind, 'crp-best');

  h.api.setTableProfile('GTH');
  const gth = h.api.loadTable();
  assert.strictEqual(h.api.names().length, 0, 'previous faction must not be used while loading');
  const gthTable = JSON.parse(fs.readFileSync(path.join(root, 'data', 'oc_crp_table_gth.json'), 'utf8'));
  reply(h.requests[1], gthTable);
  await gth;
  assert.strictEqual(evaluate().minCpr, 70);
  assert.strictEqual(evaluate().highlight.kind, 'crp-low');
}

async function customUrlsHaveSeparateCaches() {
  const h = harness();
  h.api.setTableProfile('custom');
  h.storage.set('gts_crp_custom_table_url', 'https://example.test/one.json');
  const firstKey = h.api.tableCacheKey();
  const first = h.api.loadTable();
  h.storage.set('gts_crp_custom_table_url', 'https://example.test/two.json');
  const secondKey = h.api.tableCacheKey();
  assert.notStrictEqual(firstKey, secondKey);
  const second = h.api.loadTable();
  reply(h.requests[1], { crimes: [currentTable.crimes[0]] });
  await second;
  reply(h.requests[0], currentTable);
  await first;
  assert.strictEqual(h.api.names().length, 1);
  assert.strictEqual(JSON.parse(h.storage.get(firstKey)).crimes.length, currentTable.crimes.length);
}

async function openPagesRefreshHourlyWithoutPollingOtherTabs() {
  const h = harness(true);
  reply(h.requests[0], currentTable);
  await h.api.loadTable(); // Joins the initial in-flight refresh.
  assert.strictEqual(h.intervals.length, 1);
  assert.strictEqual(h.intervals[0].delay, 60 * 60 * 1000);
  h.intervals[0].callback();
  assert.strictEqual(h.requests.length, 1);
  h.context.location.hash = '#/tab=crimes';
  h.intervals[0].callback();
  assert.strictEqual(h.requests.length, 2);
}

(async () => {
  const tests = [
    userscriptUpdatesUseDeveloperBranch,
    newJsonCrimesAreHighlightedDespiteAnOldCache,
    unknownWeightsLoadAndCrossfireRolesUseTheirCprRequirements,
    unknownWeightsAreDisplayedAndRankedSeparatelyFromZero,
    invalidWeightsStillRejectRemoteTables,
    publishedShipHappensCanBeLoaded,
    futureCrimeNamesNeedNoScriptChangesAndRequestsAreDeduplicated,
    oldProfileResponsesCannotReplaceTheSelectedTable,
    failuresKeepOnlyTheSelectedSourcesCacheAndWarn,
    firstVisitPromptsAndSelectionIsAlwaysVisible,
    selectedFactionChangesEligibilityUsingRealJson,
    customUrlsHaveSeparateCaches,
    openPagesRefreshHourlyWithoutPollingOtherTabs
  ];
  for (const test of tests) {
    await test();
    console.log(`PASS ${test.name}`);
  }
  console.log(`${tests.length} tests passed`);
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
