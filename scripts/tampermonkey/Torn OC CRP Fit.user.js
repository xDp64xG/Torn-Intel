// ==UserScript==
// @name         Torn OC CRP Fit
// @namespace    http://tampermonkey.net/
// @author       JeffBezas
// @version      1.8.2
// @description  Highlights the organised crime slots that best fit your CPR, using the faction CRP/weight table.
// @match        https://www.torn.com/factions.php*
// @grant        GM_registerMenuCommand
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_xmlhttpRequest
// @grant        GM_addStyle
// @homepageURL  https://github.com/xDp64xG/Torn-Intel
// @supportURL   https://github.com/xDp64xG/Torn-Intel/issues
// @connect      raw.githubusercontent.com
// @updateURL    https://raw.githubusercontent.com/xDp64xG/Torn-Intel/developer/scripts/tampermonkey/Torn%20OC%20CRP%20Fit.user.js
// @downloadURL  https://raw.githubusercontent.com/xDp64xG/Torn-Intel/developer/scripts/tampermonkey/Torn%20OC%20CRP%20Fit.user.js
// ==/UserScript==

(function () {
  'use strict';

  const TABLE_CACHE_KEY = 'gts_crp_table_cache';
  const TABLE_CACHE_VERSION = '2';
  const TABLE_PROFILE_KEY = 'gts_crp_table_profile';
  const CUSTOM_TABLE_URL_KEY = 'gts_crp_custom_table_url';
  const MANUAL_CPR_KEY = 'gts_crp_manual_cpr';
  const DEBUG_KEY = 'gts_crp_debug';
  const PANEL_COLLAPSED_KEY = 'gts_crp_panel_collapsed';
  const PANEL_POSITION_KEY = 'gts_crp_panel_position';
  const TABLE_PROFILES = {
    GTS: {
      label: 'GTS',
      url: 'https://raw.githubusercontent.com/xDp64xG/Torn-Intel/developer/data/oc_crp_table.json'
    },
    GTH: {
      label: 'GTH',
      url: 'https://raw.githubusercontent.com/xDp64xG/Torn-Intel/developer/data/oc_crp_table_gth.json'
    },
    custom: { label: 'Custom URL', url: null }
  };
  const DESKTOP_SLOT_HINTS = '.tt-oc-highlight, [class*="waitingJoin"]';
  const MOBILE_SLOT_CANDIDATES = '[class*="slot"], [class*="position"], [class*="member"]';
  const SLOT_HEADERS = '[class*="slotHeader"]';
  const CRIME_LIST = '#faction-crimes-root';
  const OVERLAY_ID = 'crp-overlay';
  const RESCAN_MS = 1200;
  const MAX_SCAN_GAP_MS = 4000;
  const TABLE_REFRESH_MS = 60 * 60 * 1000;

  let table = null;
  let crimesByName = new Map();
  const tableRequests = new Map();
  let manualCpr = Number(GM_getValue(MANUAL_CPR_KEY, 0)) || 0;
  let debug = GM_getValue(DEBUG_KEY, false);
  let panelCollapsed = GM_getValue(PANEL_COLLAPSED_KEY, true);
  let tableProfile = GM_getValue(TABLE_PROFILE_KEY, '');
  if (!Object.prototype.hasOwnProperty.call(TABLE_PROFILES, tableProfile)) tableProfile = '';
  let tableStatus = tableProfile ? 'Loading table...' : 'Choose a table to get started.';


  GM_addStyle(`
    #crp-overlay { position: absolute; top: 0; left: 0; width: 0; height: 0; z-index: 900; }
    #crp-overlay .crp-box {
      position: absolute; box-sizing: border-box; border-radius: 4px; pointer-events: none;
    }
    #crp-overlay .crp-best { border: 2px solid #4caf50; background: rgba(76,175,80,0.18); }
    #crp-overlay .crp-ok { border: 2px solid #8bc34a; }
    #crp-overlay .crp-low { border: 2px dashed #e53935; background: rgba(229,57,53,0.10); }
    .crp-requirement { display: block; font-size: 10px; line-height: 12px; }
    .crp-requirement-board {
      padding: 3px 4px; background: #292929; color: #eee; border: 1px solid #555;
      border-radius: 3px;
    }
    #crp-panel {
      position: fixed; right: max(12px, env(safe-area-inset-right));
      bottom: max(12px, env(safe-area-inset-bottom)); z-index: 2147483647;
      width: min(310px, calc(100vw - 24px)); max-height: calc(100dvh - 24px); box-sizing: border-box;
      background: #1b1b1b; color: #eee; border: 1px solid #444; border-radius: 6px;
      font: 12px/1.4 Arial, sans-serif; padding: 8px;
    }
    #crp-panel .crp-panel-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; cursor: move; touch-action: none; }
    #crp-panel h4 { margin: 0; font-size: 12px; color: #8bc34a; }
    #crp-panel .crp-toggle { border: 0; background: transparent; color: #eee; cursor: pointer; font-size: 16px; line-height: 14px; padding: 0 3px; }
    #crp-panel .crp-body { margin-top: 6px; max-height: min(48vh, calc(100dvh - 70px)); overflow-y: auto; }
    #crp-panel.crp-collapsed .crp-body { display: none; }
    #crp-panel .crp-table-select { display: block; margin-top: 6px; color: #ddd; }
    #crp-panel .crp-table-select select { margin-left: 4px; background: #292929; border: 1px solid #555; color: #eee; font: inherit; }
    #crp-panel .crp-table-url { margin-left: 4px; background: #292929; border: 1px solid #555; color: #eee; font: inherit; cursor: pointer; }
    #crp-panel .crp-table-status { color: #ffcd70; margin-top: 4px; }
    #crp-panel ol { margin: 0; padding-left: 16px; }
    #crp-panel .crp-muted { color: #999; }
    #crp-panel a { color: #8bc34a; text-decoration: none; }
    #crp-panel a:hover { text-decoration: underline; }
  `);

  function registerMenuCommand(label, handler) {
    if (typeof GM_registerMenuCommand === 'function') {
      GM_registerMenuCommand(label, handler);
    }
  }

  registerMenuCommand('Set custom CRP table URL', () => {
    const url = prompt('URL of oc_crp_table.json:', GM_getValue(CUSTOM_TABLE_URL_KEY, ''));
    if (url) {
      GM_setValue(CUSTOM_TABLE_URL_KEY, url.trim());
      setTableProfile('custom');
      refreshTable();
    }
  });

  registerMenuCommand('Set fallback CPR', () => {
    const value = prompt('Your CPR to use when the page does not show one (0 = off):', manualCpr);
    if (value !== null) {
      manualCpr = Number(value) || 0;
      GM_setValue(MANUAL_CPR_KEY, manualCpr);
      scan();
    }
  });

  registerMenuCommand('Refresh CRP table', refreshTable);

  registerMenuCommand('Toggle CRP debug logging', () => {
    debug = !debug;
    GM_setValue(DEBUG_KEY, debug);
    scan();
  });

  function log(...args) {
    if (debug) console.log('[CRP Fit]', ...args);
  }

  function tableUrl() {
    if (tableProfile === 'custom') return GM_getValue(CUSTOM_TABLE_URL_KEY, '');
    return TABLE_PROFILES[tableProfile].url;
  }

  function tableCacheKey() {
    const key = `${TABLE_CACHE_KEY}_${TABLE_CACHE_VERSION}_${tableProfile}`;
    // Built-in URLs are fixed; custom URLs must not reuse another source's cache.
    return tableProfile === 'custom' ? `${key}_${tableUrl()}` : key;
  }

  function setTableProfile(profile) {
    tableProfile = Object.prototype.hasOwnProperty.call(TABLE_PROFILES, profile) ? profile : '';
    GM_setValue(TABLE_PROFILE_KEY, tableProfile);
  }

  function refreshTable() {
    const request = loadTable();
    scan();
    request.then(scan);
  }

  function loadTable() {
    const profile = tableProfile;
    if (!profile) {
      applyTable(null);
      tableStatus = 'Choose a table to get started.';
      return Promise.resolve(null);
    }
    const cacheKey = tableCacheKey();
    const url = tableUrl();
    const cached = parseTable(GM_getValue(cacheKey, ''));
    applyTable(cached);
    if (!url) {
      tableStatus = 'Set a custom table URL.';
      return Promise.resolve(table);
    }
    tableStatus = cached ? 'Refreshing saved table...' : 'Loading table...';
    if (tableRequests.has(cacheKey)) return tableRequests.get(cacheKey);

    const request = new Promise(resolve => {
      function unavailable(reason) {
        console.warn(`[CRP Fit] ${reason}${cached ? ' - using the saved table.' : ' - no table available.'}`);
        if (tableProfile === profile && tableUrl() === url) {
          tableStatus = cached ? 'Refresh failed; using saved table.' : 'Table unavailable; use Refresh CRP table to retry.';
        }
        resolve(table);
      }
      const options = {
        method: 'GET',
        url,
        headers: { 'Cache-Control': 'no-cache' },
        timeout: 15000,
        onload: res => {
          const data = res.status === 200 ? parseTable(res.responseText) : null;
          if (data) {
            GM_setValue(cacheKey, res.responseText);
            if (tableProfile === profile && tableUrl() === url) {
              applyTable(data);
              tableStatus = '';
            }
          } else {
            unavailable(`Remote table unavailable or invalid (status ${res.status})`);
            return;
          }
          resolve(table);
        },
        onerror: () => unavailable('Remote table request failed'),
        ontimeout: () => unavailable('Remote table request timed out'),
        onabort: () => unavailable('Remote table request was aborted')
      };
      try {
        GM_xmlhttpRequest(options);
      } catch (err) {
        unavailable(`Remote table request could not start: ${err.message}`);
      }
    }).finally(() => {
      tableRequests.delete(cacheKey);
    });
    tableRequests.set(cacheKey, request);
    return request;
  }

  function parseTable(text) {
    if (!text) return null;
    try {
      const data = JSON.parse(text);
      const valid = Array.isArray(data.crimes) && data.crimes.length && data.crimes.every(crime =>
        typeof crime.name === 'string' && crime.name.trim() &&
        Number.isInteger(crime.tier) && crime.tier > 0 &&
        Array.isArray(crime.roles) && crime.roles.length && crime.roles.every(role =>
          typeof role.position === 'string' && role.position.trim() &&
          Number.isFinite(role.min_cpr) && role.min_cpr >= 0 && role.min_cpr <= 100 &&
          (role.weight === null || (Number.isFinite(role.weight) && role.weight >= 0))
        )
      );
      return valid ? data : null;
    } catch (err) {
      return null;
    }
  }

  function applyTable(data) {
    table = data;
    crimesByName = new Map();
    if (!data) return;
    const crimes = [...(data.crimes || [])];
    table.crimes = crimes;
    crimes.forEach(crime => {
      crimesByName.set(norm(crime.name), crime);
      crime.rolesByBase = groupRoles(crime.roles);
    });
  }

  function norm(text) {
    return (text || '')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .replace(/\s+/g, ' ')
      .trim()
      .toLowerCase();
  }

  function basePosition(position) {
    return norm(position.replace(/\s*#?\d+\s*$/, ''));
  }

  // "Muscle #1"/"Muscle #2" appear on the page as two plain "Muscle" slots,
  // so keep them ordered per base name and consume them in DOM order.
  function groupRoles(roles) {
    const grouped = new Map();
    roles.forEach(role => {
      const key = basePosition(role.position);
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(role);
    });
    return grouped;
  }

  function leafElements(root) {
    return Array.from((root || document).querySelectorAll('a, div, span, p, li, h4, b'))
      .filter(el => el.children.length === 0 && el.textContent.trim().length > 0);
  }

  function isMobileClient() {
    const ua = String(navigator.userAgent || '');
    const touch = (navigator.maxTouchPoints || 0) > 0;
    const narrowViewport = Math.max(window.innerWidth || 0, window.innerHeight || 0) <= 767;
    return (touch && narrowViewport) || /Android|iPhone|iPad|iPod|Mobile|Torn\s*PDA/i.test(ua);
  }

  // A slot in a recruiting crime carries the TornTools highlight class or Torn's
  // hashed "waitingJoin" class; its parent element is the row holding every slot.
  function findSlotRows() {
    const root = document.querySelector(CRIME_LIST) || document.body;
    const rows = new Set();
    root.querySelectorAll(DESKTOP_SLOT_HINTS).forEach(hint => {
      const row = hint.parentElement;
      if (row && row.children.length) rows.add(row);
    });
    return Array.from(rows);
  }

  function mobileCrimeCards(root) {
    const cards = new Set();
    leafElements(root).forEach(title => {
      const crime = crimesByName.get(norm(title.textContent));
      if (!crime) return;
      let node = title.parentElement;
      let fallback = null;
      for (let depth = 0; depth < 10 && node; depth++, node = node.parentElement) {
        const names = leafElements(node)
          .filter(el => crimesByName.has(norm(el.textContent)));
        if (names.length > 1) break;
        const headers = Array.from(node.querySelectorAll(SLOT_HEADERS));
        if (names.length === 1 && headers.some(header => positionOf(header, crime))) {
          cards.add(node);
          return;
        }
        // Descriptions can contain role words such as "driver". Prefer real slot
        // headers, retaining text-based detection only for older layouts.
        if (!fallback && names.length === 1 && leafElements(node).some(el =>
          crime.rolesByBase.has(basePosition(el.textContent))
        )) {
          fallback = node;
        }
      }
      if (fallback) cards.add(fallback);
    });
    return Array.from(cards);
  }

  function mobileSlotForRole(roleLabel, card) {
    let node = roleLabel.parentElement;
    for (; node && node !== card; node = node.parentElement) {
      const className = String(node.className || '');
      const rolesInNode = leafElements(node).filter(label =>
        Array.from(crimesByName.values()).some(crime =>
          crime.rolesByBase.has(basePosition(label.textContent))
        )
      );
      const hasSlotState = /waitingjoin/i.test(className) ||
          node.querySelector('a[href*="profiles.php"], a[href*="XID="]') ||
          /\bjoin\b|empty|available/i.test(node.textContent);
      if (hasSlotState && rolesInNode.length === 1) {
        return node;
      }
    }
    return roleLabel.parentElement;
  }

  function mobileSlots(card, crime) {
    const headers = Array.from(card.querySelectorAll(SLOT_HEADERS));
    if (headers.length) {
      return headers.filter(header => positionOf(header, crime)).map(header => header.parentElement);
    }
    const slots = new Set();
    leafElements(card).forEach(roleLabel => {
      const key = basePosition(roleLabel.textContent);
      if (crime.rolesByBase.has(key)) slots.add(mobileSlotForRole(roleLabel, card));
    });
    return Array.from(slots).filter(slot =>
      slot.matches(MOBILE_SLOT_CANDIDATES) || positionOf(slot, crime)
    );
  }

  function findCrimeCard(row) {
    let node = row;
    for (let depth = 0; depth < 10 && node; depth++, node = node.parentElement) {
      const crime = crimeIn(node);
      if (crime) return { card: node, crime };
    }
    return null;
  }

  function crimeIn(node) {
    for (const el of leafElements(node)) {
      const crime = crimesByName.get(norm(el.textContent));
      if (crime) return crime;
    }
    return null;
  }

  function isRecruiting(card) {
    return /recruiting|waiting|join/i.test(card.textContent);
  }

  function isEmptySlot(slot) {
    if (/waitingjoin/i.test(slot.className)) return true;
    if (slot.querySelector('a[href*="profiles.php"], a[href*="XID="]')) return false;
    return /\bjoin\b|empty|available/i.test(slot.textContent);
  }

  function memberName(slot) {
    const profile = slot.querySelector('a[href*="profiles.php"], a[href*="XID="]');
    if (!profile) return null;

    const honorText = Array.from(slot.querySelectorAll('.honor-text'))
      .map(element => element.textContent.trim())
      .find(Boolean);
    if (honorText) return honorText;

    const honorCharacters = Array.from(slot.querySelectorAll('.honor-text [data-char]'))
      .map(element => element.getAttribute('data-char') || '')
      .join('');
    if (honorCharacters) return honorCharacters;

    const honorImage = slot.querySelector('img[src*="/honors/"][alt]');
    if (honorImage && honorImage.alt.trim()) return honorImage.alt.trim();

    const name = profile.getAttribute('aria-label') || profile.getAttribute('title');
    return name ? name.trim() : null;
  }

  function positionOf(slot, crime) {
    for (const el of leafElements(slot)) {
      const key = basePosition(el.textContent);
      if (crime.rolesByBase.has(key)) return key;
    }
    const key = basePosition(slot.textContent);
    return crime.rolesByBase.has(key) ? key : null;
  }

  function weightValue(slot) {
    const label = Array.from(slot.querySelectorAll('.label'))
      .find(element => norm(element.textContent) === 'weight');
    return label && label.parentElement
      ? Array.from(label.parentElement.children).find(element => element.classList.contains('value'))
      : null;
  }

  // Torn renders your pass rate for the position in the slot header.
  function readCpr(slot) {
    const chance = slot.querySelector('[class*="successChance"]');
    let text;
    if (chance) {
      text = chance.textContent;
    } else {
      const copy = slot.cloneNode(true);
      copy.querySelectorAll('.crp-requirement').forEach(element => element.remove());
      const weight = weightValue(copy);
      if (weight) weight.parentElement.remove();
      text = copy.textContent;
    }
    const match = text.match(/(\d{1,3})\s*%/) || (chance && text.match(/(\d{1,3})/));
    if (match) return parseInt(match[1], 10);
    return manualCpr || null;
  }

  function crimeLevel(card, crime) {
    const el = card.querySelector('[class*="levelValue"]');
    const match = (el && el.textContent.match(/(\d{1,2})/)) ||
      card.textContent.match(/\b(?:T\s*)?(\d{1,2})\s*\/\s*10\b/i);
    return match ? parseInt(match[1], 10) : crime.tier;
  }

  function crimeLink(card) {
    const link = Array.from(card.querySelectorAll('a[href]')).find(anchor =>
      /crime|factions\.php/i.test(anchor.getAttribute('href') || '')
    );
    return link ? link.href : null;
  }

  function collectCardSlots(results, card, crime, slots) {
    const level = crimeLevel(card, crime);
    const used = new Map();
    slots.forEach(slot => {
      if (results.some(entry => entry.slot === slot)) return;
      const key = positionOf(slot, crime);
      if (!key) return;
      const index = used.get(key) || 0;
      used.set(key, index + 1);
      const role = crime.rolesByBase.get(key)[index];
      if (!role) return;
      results.push({
        crime,
        role,
        slot,
        level,
        crimeUrl: crimeLink(card),
        cpr: readCpr(slot),
        occupied: !isEmptySlot(slot),
        memberName: memberName(slot)
      });
    });
  }

  function collectSlots() {
    const results = [];

    if (isMobileClient()) {
      const root = document.querySelector(CRIME_LIST) || document.body;
      mobileCrimeCards(root).forEach(card => {
        const crime = crimeIn(card);
        if (!crime) return;
        collectCardSlots(results, card, crime, mobileSlots(card, crime));
      });

      log('mobile OC slots found', results.length, results);
      return results;
    }

    findSlotRows().forEach(row => {
      const match = findCrimeCard(row);
      if (!match) {
        log('slot row without a known crime name', row);
        return;
      }
      const { card, crime } = match;
      const level = crimeLevel(card, crime);
      const used = new Map();
      Array.from(row.children).forEach(slot => {
        const key = positionOf(slot, crime);
        if (!key) return;

        const index = used.get(key) || 0;
        used.set(key, index + 1);
        const role = crime.rolesByBase.get(key)[index];
        if (!role) return;

        results.push({
          crime,
          role,
          slot,
          level,
          crimeUrl: crimeLink(card),
          cpr: readCpr(slot),
          occupied: !isEmptySlot(slot),
          memberName: memberName(slot)
        });
      });
    });

    // Recruiting rows expose waitingJoin directly, but Planning and Completed
    // cards do not. Always merge card-derived slots so every assigned member is
    // evaluated, even when Recruiting is also visible in the current DOM.
    const root = document.querySelector(CRIME_LIST) || document.body;
    mobileCrimeCards(root).forEach(card => {
      const crime = crimeIn(card);
      if (!crime) return;
      collectCardSlots(results, card, crime, mobileSlots(card, crime));
    });

    log('OC slots found', results.length, results);
    return results;
  }

  // Torn's React tree rewrites className on every re-render, so highlights are
  // drawn as absolutely positioned boxes in an overlay layer instead.
  let highlights = [];
  let requirements = new Set();

  function overlayRoot() {
    let root = document.getElementById(OVERLAY_ID);
    if (!root) {
      root = document.createElement('div');
      root.id = OVERLAY_ID;
      document.body.appendChild(root);
    }
    return root;
  }

  function clearMarks() {
    highlights = [];
    requirements.forEach(requirement => requirement.remove());
    requirements.clear();
    const root = document.getElementById(OVERLAY_ID);
    if (root) root.innerHTML = '';
  }

  function updateRequirements(entries) {
    const current = new Set();
    entries.forEach(entry => {
      const value = weightValue(entry.slot);
      const header = entry.slot.querySelector(SLOT_HEADERS);
      const roleLabel = header ? null : leafElements(entry.slot).find(element =>
        basePosition(element.textContent) === basePosition(entry.role.position)
      );
      if (!value && !header && !roleLabel) return;
      let requirement = entry.slot.querySelector('.crp-requirement');
      if (!requirement) {
        requirement = document.createElement('span');
        requirement.className = 'crp-requirement';
      }
      const anchor = header || roleLabel;
      if (value) {
        if (requirement.parentElement !== value) value.appendChild(requirement);
      } else if (requirement.previousElementSibling !== anchor) {
        anchor.parentElement.insertBefore(requirement, anchor.nextSibling);
      }
      requirement.classList.toggle('crp-requirement-board', !value);
      const status = entry.cpr === null ? 'unknown' : entry.eligible ? 'meets' : 'below';
      const text = `CPR: ${entry.cpr === null ? '?' : `${entry.cpr}%`} / ${entry.role.min_cpr}% (${status})`;
      if (requirement.textContent !== text) requirement.textContent = text;
      current.add(requirement);
    });
    requirements.forEach(requirement => {
      if (!current.has(requirement)) requirement.remove();
    });
    requirements = current;
  }

  function drawHighlights() {
    const root = overlayRoot();
    root.innerHTML = '';

    highlights.forEach(entry => {
      if (!document.contains(entry.slot)) return;
      const rect = entry.slot.getBoundingClientRect();
      if (!rect.width || !rect.height) return;

      const box = document.createElement('div');
      box.className = `crp-box ${entry.kind}`;
      box.style.left = `${rect.left + window.scrollX}px`;
      box.style.top = `${rect.top + window.scrollY}px`;
      box.style.width = `${rect.width}px`;
      box.style.height = `${rect.height}px`;

      root.appendChild(box);
    });
  }

  function scan() {
    lastScan = Date.now();
    clearTimeout(timer);
    if (!isOcPage()) {
      clearMarks();
      const panel = document.getElementById('crp-panel');
      if (panel) panel.remove();
      return;
    }
    if (!table) {
      clearMarks();
      renderPanel([], []);
      return;
    }

    const evaluated = collectSlots().map(entry =>
      Object.assign(entry, {
        eligible: entry.cpr !== null && entry.cpr >= entry.role.min_cpr
      })
    );

    // Open qualified positions come first; occupied qualified positions remain useful
    // secondary recommendations when a member is able to replace or cover a role.
    evaluated.sort(
      (a, b) =>
        b.eligible - a.eligible ||
        a.occupied - b.occupied ||
        b.level - a.level ||
        (b.role.weight ?? -1) - (a.role.weight ?? -1) ||
        b.cpr - a.cpr
    );
    const best = evaluated.filter(e => e.eligible).slice(0, 8);

    highlights = evaluated.map(entry => ({
      slot: entry.slot,
      kind: best[0] === entry ? 'crp-best' : entry.eligible ? 'crp-ok' : 'crp-low'
    }));

    updateRequirements(evaluated);
    drawHighlights();
    renderPanel(best, evaluated);
  }

  function renderPanel(best, evaluated) {
    const total = evaluated.length;
    let panel = document.getElementById('crp-panel');
    if (!panel) {
      panel = document.createElement('div');
      panel.id = 'crp-panel';
      document.body.appendChild(panel);
    }
    restorePanelPosition(panel);

    const items = best
      .map(
        e => {
          const crimeName = e.crimeUrl
            ? `<a href="${e.crimeUrl}">${e.crime.name}</a>`
            : e.crime.name;
          return `<li><b>${crimeName}</b> (L${e.level}) — ${e.role.position} ` +
          `<span class="crp-muted">[${e.memberName || (e.occupied ? 'occupied' : 'open')}]</span><br>` +
          `<span class="crp-muted">CPR ${e.cpr ?? '?'} / need ${e.role.min_cpr} · weight ${e.role.weight === null ? 'unknown' : `${(e.role.weight * 100).toFixed(1)}%`}</span></li>`;
        }
      )
      .join('');

    const otherSlots = evaluated
      .filter(entry => !best.includes(entry))
      .map(entry => {
        const crimeName = entry.crimeUrl
          ? `<a href="${entry.crimeUrl}">${entry.crime.name}</a>`
          : entry.crime.name;
        return `<li><b>${crimeName}</b> — ${entry.role.position} ` +
          `<span class="crp-muted">[${entry.memberName || (entry.occupied ? 'occupied' : 'open')}; ` +
          `${entry.cpr ?? '?'} / ${entry.role.min_cpr}; ${entry.eligible ? 'meets CPR' : 'below CPR'}]</span></li>`;
      })
      .join('');

    panel.innerHTML =
      `<div class="crp-panel-head"><h4>OC CRP Fit — ${total} slots</h4>` +
      `<button class="crp-toggle" type="button" aria-label="Toggle OC CRP Fit">${panelCollapsed ? '+' : '−'}</button></div>` +
      `<label class="crp-table-select">Table <select>` +
      `<option value="" disabled${tableProfile ? '' : ' selected'}>Choose a table</option>` +
      Object.entries(TABLE_PROFILES).map(([key, profile]) =>
        `<option value="${key}"${key === tableProfile ? ' selected' : ''}>${profile.label}</option>`
      ).join('') +
      `</select><button class="crp-table-url" type="button">URL</button></label>` +
      (tableStatus ? `<div class="crp-table-status" role="status">${tableStatus}</div>` : '') +
      `<div class="crp-body">${items ? `<ol>${items}</ol>` : '<div class="crp-muted">No qualified roles detected.</div>'}` +
      (otherSlots ? `<div class="crp-muted" style="margin-top:6px">Other slots</div><ol>${otherSlots}</ol>` : '') +
      '</div>';
    panel.classList.toggle('crp-collapsed', panelCollapsed);
    panel.querySelector('.crp-toggle').addEventListener('click', () => {
      panelCollapsed = !panelCollapsed;
      GM_setValue(PANEL_COLLAPSED_KEY, panelCollapsed);
      renderPanel(best, evaluated);
    });
    panel.querySelector('.crp-table-select select').addEventListener('change', event => {
      const profile = event.target.value;
      if (profile === 'custom' && !GM_getValue(CUSTOM_TABLE_URL_KEY, '')) {
        const url = prompt('URL of oc_crp_table.json:');
        if (!url) {
          renderPanel(best, evaluated);
          return;
        }
        GM_setValue(CUSTOM_TABLE_URL_KEY, url.trim());
      }
      setTableProfile(profile);
      refreshTable();
    });
    panel.querySelector('.crp-table-url').addEventListener('click', () => {
      const url = prompt('URL of oc_crp_table.json:', GM_getValue(CUSTOM_TABLE_URL_KEY, ''));
      if (!url) return;
      GM_setValue(CUSTOM_TABLE_URL_KEY, url.trim());
      setTableProfile('custom');
      refreshTable();
    });
    makePanelDraggable(panel, panel.querySelector('.crp-panel-head'));
  }

  function restorePanelPosition(panel) {
    const position = GM_getValue(PANEL_POSITION_KEY, null);
    if (!position || !Number.isFinite(position.left) || !Number.isFinite(position.top)) return;
    panel.style.left = `${Math.max(0, Math.min(position.left, window.innerWidth - panel.offsetWidth))}px`;
    panel.style.top = `${Math.max(0, Math.min(position.top, window.innerHeight - panel.offsetHeight))}px`;
    panel.style.right = 'auto';
    panel.style.bottom = 'auto';
  }

  function makePanelDraggable(panel, handle) {
    let pointerId = null;
    let offsetX = 0;
    let offsetY = 0;

    handle.addEventListener('pointerdown', event => {
      if (event.target.closest('button, select, option')) return;
      const rect = panel.getBoundingClientRect();
      pointerId = event.pointerId;
      offsetX = event.clientX - rect.left;
      offsetY = event.clientY - rect.top;
      handle.setPointerCapture(pointerId);
      event.preventDefault();
    });

    handle.addEventListener('pointermove', event => {
      if (event.pointerId !== pointerId) return;
      const left = Math.max(0, Math.min(event.clientX - offsetX, window.innerWidth - panel.offsetWidth));
      const top = Math.max(0, Math.min(event.clientY - offsetY, window.innerHeight - panel.offsetHeight));
      panel.style.left = `${left}px`;
      panel.style.top = `${top}px`;
      panel.style.right = 'auto';
      panel.style.bottom = 'auto';
    });

    handle.addEventListener('pointerup', event => {
      if (event.pointerId !== pointerId) return;
      pointerId = null;
      GM_setValue(PANEL_POSITION_KEY, {
        left: panel.offsetLeft,
        top: panel.offsetTop
      });
    });
  }

  function isOcPage() {
    const hash = String(location.hash || '').toLowerCase();
    return (
      location.pathname === '/factions.php' &&
      new URLSearchParams(location.search).get('step') === 'your' &&
      /^#\/tab=crimes(?:$|[&#?])/.test(hash)
    );
  }

  let timer = null;
  let lastScan = 0;

  // Torn's countdown timers mutate the page every second, so a pure debounce would
  // never settle; force a scan once MAX_SCAN_GAP_MS has passed.
  function schedule() {
    if (Date.now() - lastScan > MAX_SCAN_GAP_MS) {
      scan();
      return;
    }
    clearTimeout(timer);
    timer = setTimeout(scan, RESCAN_MS);
  }

  function isOurs(node) {
    return !!(node && node.closest && node.closest(`#${OVERLAY_ID}, #crp-panel, .crp-requirement`));
  }

  let frame = null;
  function reposition() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = null;
      if (highlights.length) drawHighlights();
    });
  }

  const initialTableRequest = loadTable();
  scan();
  initialTableRequest.then(scan);
  setInterval(() => {
    if (isOcPage()) loadTable().then(scan);
  }, TABLE_REFRESH_MS);
  new MutationObserver(mutations => {
    if (mutations.every(m => isOurs(m.target) ||
      (m.type === 'childList' && [...m.addedNodes, ...m.removedNodes].length > 0 &&
        [...m.addedNodes, ...m.removedNodes].every(isOurs)))) return;
    reposition();
    schedule();
  }).observe(document.body, {
    attributes: true,
    attributeFilter: ['class', 'style', 'aria-selected'],
    childList: true,
    subtree: true
  });
  window.addEventListener('scroll', reposition, { passive: true });
  window.addEventListener('resize', reposition);
  window.addEventListener('hashchange', schedule);
  document.addEventListener('click', event => {
    if (event.target.closest('a, button, [role="tab"]')) setTimeout(schedule, 0);
  });
})();
