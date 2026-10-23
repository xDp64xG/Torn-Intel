// ==UserScript==
// @name         Better Faction Chat – Torn.com (Desktop + Torn PDA)
// @namespace    https://torn.com/
// @version      2.9.0
// @description  Desktop and Torn PDA faction chat tools: status, group tags, officer groups, search, timestamps, reactions, image uploads, GIFs and touch-friendly controls
// @author       sercann
// @match        https://www.torn.com/*
// @grant        GM_setValue
// @grant        GM_getValue
// @grant        GM_xmlhttpRequest
// @grant        GM_addStyle
// @grant        GM_setClipboard
// @connect      api.torn.com
// @connect      raw.githubusercontent.com
// @connect      api.klipy.com
// @connect      static.klipy.com
// @connect      freeimage.host
// @connect      api.imgbb.com
// @connect      trycloudflare.com
// @connect      127.0.0.1
// @connect      localhost
// @connect      *
// @run-at       document-start
// @license      MIT
// @updateURL    https://raw.githubusercontent.com/xDp64xG/Torn-Intel/main/scripts/tampermonkey/better-faction-chat.user.js
// @downloadURL  https://raw.githubusercontent.com/xDp64xG/Torn-Intel/main/scripts/tampermonkey/better-faction-chat.user.js
// ==/UserScript==

(function () {
    'use strict';

    const BFC_VERSION = '2.9.0';
    const STORE_KEY   = 'bfc_settings_v2';
    const API_BASE    = 'https://api.torn.com';
    const PDA_KEY     = '###PDA-APIKEY###';
    const IS_TOUCH    = matchMedia('(pointer: coarse)').matches || navigator.maxTouchPoints > 0;
    const IS_TORN_PDA = /torn\s*pda|tornpda/i.test(navigator.userAgent) || IS_TOUCH;

    const DEFAULTS = {
        apiKey:           '',
        username:         '',
        userId:           '',
        factionName:      '',
        factionTag:       '',
        refreshInterval:  60,
        showTimestamps:   true,
        showTravelIcons:  true,
        showRankIcons:    true,
        autoScroll:       true,
        mentionEnabled:   true,
        hideGearBtn:      false,
        replyButton:      IS_TORN_PDA,
        quickReactEnabled: true,
        quickReactions:   ['👍', '😂', '❤️', '🔥'],
        reactionNotify:   true,
        reactionsEnabled: true,
        imagePreviews:    true,
        imageAutoSend:    true,
        imageAnyHost:     false,
        imgbbKey:         '',
        klipyKey:         '',
        klipyCid:         '',
        imageHost:        'freeimage',   // 'freeimage' (no key) | 'imgbb' (needs key)
        reactionServer:   '',
        officerIds:       [],
        statusColors: { online: '#00e676', idle: '#ffab40', offline: '#546e7a' },
        mentionColor:     '#ff5252',
        accentColor:      '#29b6f6',
        uiMode:           'auto',   // 'auto' | 'mobile' | 'desktop'
    };

    // Accepts an array or a space/comma separated string; keeps up to 6 unique emoji.
    function parseQuickReactions(value, fallback) {
        const parts = Array.isArray(value) ? value : String(value || '').split(/[\s,]+/);
        const out = [];
        for (const part of parts) {
            const emoji = String(part || '').trim();
            if (emoji && emoji.length <= 16 && !out.includes(emoji)) out.push(emoji);
            if (out.length >= 6) break;
        }
        return out.length ? out : (fallback || []).slice();
    }

    function loadCfg() {
        // Settings are mirrored to localStorage, GM storage and a cookie because Torn PDA's
        // storage can be unreliable. A write can fail silently on one of them (e.g. a full
        // localStorage), so read all three and keep the most recently saved copy.
        const raws = [];
        try { if (typeof window.localStorage !== 'undefined') raws.push(window.localStorage.getItem(STORE_KEY)); } catch(e) {}
        try {
            if (typeof GM_getValue === 'function') {
                const value = GM_getValue(STORE_KEY, null);
                if (typeof value === 'string') raws.push(value);
            }
        } catch(e) {}
        try {
            const match = document.cookie.match(new RegExp('(^| )' + STORE_KEY + '=([^;]+)'));
            if (match) raws.push(decodeURIComponent(match[2]));
        } catch(e) {}

        let saved = null;
        for (const raw of raws) {
            if (!raw) continue;
            try {
                const parsed = JSON.parse(raw);
                if (!parsed || typeof parsed !== 'object') continue;
                if (!saved || (Number(parsed.savedAt) || 0) > (Number(saved.savedAt) || 0)) saved = parsed;
            } catch(e) {}
        }

        if (!saved) return Object.assign({}, DEFAULTS);

        try {
            return Object.assign({}, DEFAULTS, saved, {
                statusColors: Object.assign({}, DEFAULTS.statusColors, saved.statusColors || {}),
                officerIds: Array.isArray(saved.officerIds) ? saved.officerIds.map(String) : [],
                quickReactions: parseQuickReactions(saved.quickReactions, DEFAULTS.quickReactions),
            });
        } catch(e) {
            return Object.assign({}, DEFAULTS);
        }
    }

    function saveCfg(c) {
        c.savedAt = Date.now();
        const raw = JSON.stringify(c);
        try { if (typeof window.localStorage !== 'undefined') window.localStorage.setItem(STORE_KEY, raw); } catch(e) {}
        try { if (typeof GM_setValue === 'function') GM_setValue(STORE_KEY, raw); } catch(e) {}
        try { document.cookie = STORE_KEY + "=" + encodeURIComponent(raw) + "; max-age=31536000; path=/;"; } catch(e) {}
    }

    let CFG = loadCfg();
    if (!CFG.apiKey && /^[a-zA-Z0-9]{16}$/.test(PDA_KEY)) {
        CFG.apiKey = PDA_KEY;
        saveCfg(CFG);
    }

    // ---- UI mode: Auto (detect), Mobile (forced) or Desktop (forced) ----
    const UI_MODES = ['auto', 'mobile', 'desktop'];
    if (!UI_MODES.includes(CFG.uiMode)) CFG.uiMode = 'auto';
    function isMobile() {
        return CFG.uiMode === 'mobile' || (CFG.uiMode === 'auto' && IS_TORN_PDA);
    }
    // Media queries used by the stylesheet: auto follows the device, forced modes override it.
    const MQ_MOBILE = CFG.uiMode === 'mobile' ? '@media all'
                    : CFG.uiMode === 'desktop' ? '@media not all'
                    : '@media (pointer: coarse)';
    const MQ_HOVER  = CFG.uiMode === 'mobile' ? '@media not all'
                    : CFG.uiMode === 'desktop' ? '@media all'
                    : '@media (hover: hover) and (pointer: fine)';

    const STATE_ICONS = {
        traveling: '✈️', abroad: '🌍', hospital: '🏥',
        jail: '⛓️', federal: '🔒', fallen: '💀',
    };

    const RANK_ICONS = {
        leader:       '👑',
        'co-leader':  '⭐',
        'coleader':   '⭐',
        'co leader':  '⭐',
    };
    const RANK_ICON_DEFAULT = '⚔️';

    function getRankIcon(position, name) {
        if (name && name.toLowerCase() === 'sercann') return '⚙️';
        if (!position) return RANK_ICON_DEFAULT;
        return RANK_ICONS[position.toLowerCase()] || RANK_ICON_DEFAULT;
    }

    function getRankTitle(position, name) {
        if (name && name.toLowerCase() === 'sercann') return 'BFC Developer';
        return position || 'Member';
    }

    function addStyle(css) {
        try {
            if (typeof GM_addStyle === 'function') {
                GM_addStyle(css);
                return;
            }
        } catch (e) {}
        const style = document.createElement('style');
        style.id = 'bfc-main-style';
        style.textContent = css;
        (document.head || document.documentElement).appendChild(style);
    }

    addStyle(`
        .bfc-dot { display:inline-block; width:7px; height:7px; border-radius:50%; flex-shrink:0; transition:background .35s,box-shadow .35s; cursor:pointer; margin:0; padding:0; }
        .bfc-state-icon { font-size:12px; cursor:pointer; line-height:1; margin:0; padding:0; display:inline-flex; align-items:center; }
        .bfc-state-icon:empty { display:none; }
        .bfc-rank-icon { font-size:11px; cursor:pointer; line-height:1; opacity:.85; margin:0; padding:0; display:inline-flex; align-items:center; }
        .bfc-rank-icon:empty { display:none; }

        .bfc-tip { position: relative; }
        .bfc-tip::after { content: attr(data-bfc-title); position: absolute; bottom: 100%; left: 0; background: #161b22; color: #cdd9e5; padding: 4px 8px; border-radius: 4px; font-size: 11px; white-space: nowrap; opacity: 0; visibility: hidden; pointer-events: none; z-index: 99999; border: 1px solid #30363d; box-shadow: 0 4px 12px rgba(0,0,0,0.5); font-family: 'Segoe UI', sans-serif; font-weight: 600; margin-bottom: 6px; transition: opacity 0.15s ease; }
        .bfc-tip:hover::after, .bfc-tip:active::after { opacity: 1; visibility: visible; }

        .bfc-mentioned { border-left:3px solid ${CFG.mentionColor}!important; background:rgba(255,82,82,.09)!important; padding-left:6px!important; border-radius:0 4px 4px 0; animation:bfc-pulse 1.4s ease-in-out 4; }
        @keyframes bfc-pulse { 0%,100%{background:rgba(255,82,82,.09)} 50%{background:rgba(255,82,82,.28)} }
        .bfc-jump-outline { outline:2px solid ${CFG.mentionColor}; outline-offset:2px; border-radius:3px; }

        #bfc-mention-popup { position:absolute; bottom:100%; left:0; width:100%; background:#0d1117; border:1px solid #21262d; border-radius:8px 8px 0 0; max-height:160px; overflow-y:auto; display:none; z-index:99999; box-shadow:0 -8px 24px rgba(0,0,0,.6); font-family:'Segoe UI',sans-serif; margin-bottom:4px; }
        #bfc-mention-popup.bfc-open { display:block; animation:bfc-fadein .15s ease; }
        .bfc-ms-item { padding:8px 12px; cursor:pointer; color:#cdd9e5; display:flex; align-items:center; gap:8px; border-bottom:1px solid #161b22; font-size:12px; }
        .bfc-ms-item:last-child { border-bottom:none; }
        .bfc-ms-item.bfc-active, .bfc-ms-item:hover { background:rgba(41,182,246,.15); }

        #bfc-notify-bar { display:none; align-items:center; gap:8px; padding:6px 12px; background:linear-gradient(135deg,#b71c1c,${CFG.mentionColor}); color:#fff; font-size:12px; font-weight:600; cursor:pointer; user-select:none; animation:bfc-glow 2s ease-in-out infinite alternate; box-sizing:border-box; width:100%; }
        #bfc-notify-bar.bfc-active { display:flex; }
        @keyframes bfc-glow { from{box-shadow:0 0 6px rgba(255,82,82,.5)} to{box-shadow:0 0 18px rgba(255,82,82,.9)} }
        #bfc-nb-badge { background:#fff; color:${CFG.mentionColor}; border-radius:10px; min-width:20px; height:18px; font-size:11px; font-weight:800; display:inline-flex; align-items:center; justify-content:center; padding:0 5px; }
        #bfc-notify-nav { margin-left:auto; display:flex; gap:4px; align-items:center; }
        .bfc-nav-btn { background:rgba(255,255,255,.2); border:none; color:#fff; border-radius:3px; cursor:pointer; font-size:12px; padding:1px 7px; transition:background .15s; }
        .bfc-nav-btn:hover { background:rgba(255,255,255,.35); }

        .bfc-chat-hidden { display:none!important; }
        #bfc-toolbar { display:flex; align-items:center; justify-content:space-between; gap:5px; padding:6px 8px; background:#1e1e1e; border-top:1px solid #333; box-sizing:border-box; width:100%; }
        .bfc-tb-group { display:flex; gap:4px; align-items:center; }
        .bfc-tb-btn { background:#2d2d2d; border:1px solid #444; color:#ccc; border-radius:4px; font-size:11px; padding:3px 6px; cursor:pointer; transition:all .15s; white-space:nowrap; }
        .bfc-tb-btn:hover { background:#3d3d3d; color:#fff; border-color:#555; }
        .bfc-tb-on { color:${CFG.statusColors.online}!important; border-color:${CFG.statusColors.online}40!important; background:rgba(0,230,118,.1)!important; }
        #bfc-status-pill { font-size:11px; color:#888; white-space:nowrap; padding:2px 6px; background:#111; border-radius:4px; border:1px solid #2a2a2a; }
        #bfc-toast { position:fixed; left:50%; bottom:90px; transform:translateX(-50%); z-index:2147483646; max-width:min(92vw,460px); background:#2a1414; color:#ffd7d7; border:1px solid #a33; border-radius:6px; padding:8px 10px; font:12px/1.4 sans-serif; box-shadow:0 4px 16px rgba(0,0,0,.6); display:flex; gap:8px; align-items:center; }
        #bfc-toast button { background:#3a2020; color:#fff; border:1px solid #a33; border-radius:4px; padding:3px 8px; cursor:pointer; font-size:11px; white-space:nowrap; }

        #bfc-search-bar { display:none; align-items:center; gap:5px; padding:6px 8px; background:#181818; border-top:1px solid #2e2e2e; box-sizing:border-box; width:100%; }
        #bfc-search-bar.bfc-active { display:flex; }
        #bfc-search-input { flex:1; background:#111; border:1px solid #444; border-radius:4px; color:#e0e0e0; padding:4px 8px; font-size:12px; outline:none; min-width:0; transition:border-color .2s; }
        #bfc-search-input:focus { border-color:${CFG.accentColor}; }
        #bfc-search-input::placeholder { color:#555; }
        .bfc-s-match  { background:rgba(41,182,246,.13)!important; }
        .bfc-s-active { background:rgba(41,182,246,.3)!important; outline:1px solid ${CFG.accentColor}; }
        #bfc-search-count { font-size:11px; color:#777; min-width:44px; text-align:center; white-space:nowrap; }
        .bfc-sarrow { background:#2d2d2d; border:1px solid #444; color:#ccc; border-radius:3px; cursor:pointer; padding:2px 7px; font-size:13px; transition:all .15s; }
        .bfc-sarrow:hover { background:#3d3d3d; color:#fff; }

        .bfc-ts { font-size:10px; color:#666; margin:0 8px 0 4px; font-variant-numeric:tabular-nums; display:inline-block; vertical-align:middle; pointer-events:none; font-family:monospace; }

        .bfc-msg-container { position:relative!important; padding-right:26px!important; }
        .bfc-cp-btn { position:absolute; right:2px; top:50%; transform:translateY(-50%); background:#2d2d2d; border:1px solid #444; border-radius:4px; color:#888; width:22px; height:22px; cursor:pointer; display:none; align-items:center; justify-content:center; flex-shrink:0; transition:all .15s; z-index:10; }
        .bfc-cp-btn:hover { background:#444; color:#fff; border-color:#666; }
        .bfc-msg-container:hover .bfc-cp-btn { display:inline-flex; }
        .bfc-msg-container.bfc-has-rx .bfc-cp-btn { top:4px; transform:none; }

        .bfc-qr { position:absolute; right:28px; top:2px; display:none; gap:2px; padding:2px 3px; background:#1b1f24; border:1px solid #3a3f46; border-radius:12px; box-shadow:0 2px 8px rgba(0,0,0,.5); z-index:11; }
        .bfc-qr.bfc-open { display:inline-flex; }
        ${MQ_HOVER} { .bfc-msg-container:hover .bfc-qr { display:inline-flex; } }
        .bfc-qr-btn { background:transparent; border:0; border-radius:8px; cursor:pointer; font-size:13px; line-height:1; padding:2px 3px; transition:transform .12s, background .12s; }
        .bfc-qr-btn:hover { background:rgba(255,255,255,.12); transform:scale(1.2); }
        .bfc-qr-btn.bfc-qr-busy { opacity:.45; pointer-events:none; }
        .bfc-msg-container.bfc-has-rx { flex-wrap:wrap; }
        .bfc-img-wrap { flex:0 0 100%; width:100%; display:flex; flex-wrap:wrap; gap:6px; margin-top:6px; }
        .bfc-img.bfc-frozen { cursor:pointer; }
        .bfc-img { max-width:100%; max-height:200px; border-radius:8px; cursor:zoom-in; object-fit:contain; background:#0d1117; }
        .bfc-lightbox { position:fixed; inset:0; z-index:2147483647; background:rgba(0,0,0,.88); display:flex; align-items:center; justify-content:center; padding:12px; box-sizing:border-box; }
        .bfc-lightbox img, .bfc-lightbox video { max-width:100%; max-height:100%; object-fit:contain; }

        #bfc-gif-bd { position:fixed; inset:0; z-index:2147483646; background:rgba(0,0,0,.55); display:flex; align-items:center; justify-content:center; padding:10px; box-sizing:border-box; }
        #bfc-gif-pk { width:420px; max-width:100%; height:520px; max-height:88vh; background:#1b1b1b; border:1px solid #333; border-radius:10px; display:flex; flex-direction:column; overflow:hidden; box-shadow:0 8px 30px rgba(0,0,0,.6); font-family:Arial,sans-serif; }
        #bfc-gif-hd { display:flex; gap:6px; padding:8px; border-bottom:1px solid #333; }
        #bfc-gif-q { flex:1; min-width:0; background:#111; color:#eee; border:1px solid #444; border-radius:6px; padding:8px 10px; font-size:14px; outline:none; }
        #bfc-gif-x { background:#2a2a2a; color:#ddd; border:1px solid #444; border-radius:6px; padding:0 12px; font-size:15px; cursor:pointer; }
        #bfc-gif-grid { flex:1; overflow-y:auto; padding:6px; display:grid; grid-template-columns:repeat(3,1fr); gap:5px; align-content:start; grid-auto-rows:120px; -webkit-overflow-scrolling:touch; }
        #bfc-gif-grid .bfc-gif-it { position:relative !important; display:block !important; width:100% !important; height:120px !important; min-height:0 !important; margin:0 !important; background:#111; border-radius:6px; overflow:hidden !important; cursor:pointer; border:0; padding:0 !important; }
        #bfc-gif-grid .bfc-gif-it img { position:absolute !important; top:0; left:0; width:100% !important; height:100% !important; max-width:none !important; max-height:none !important; margin:0 !important; object-fit:cover; display:block; }
        #bfc-gif-msg { grid-column:1/-1; grid-row:auto; text-align:center; color:#9aa; font-size:12px; padding:14px 6px; }
        #bfc-gif-more { grid-column:1/-1; background:#2a2a2a; color:#ddd; border:1px solid #444; border-radius:6px; padding:9px; font-size:13px; cursor:pointer; }
        #bfc-gif-ft { padding:5px 8px; border-top:1px solid #333; font-size:10px; color:#778; text-align:right; }
        @media (max-width:600px) { #bfc-gif-bd { align-items:flex-end; padding:0; } #bfc-gif-pk { width:100%; height:70vh; border-radius:12px 12px 0 0; } }
        .bfc-rx-row { display:flex; flex-wrap:wrap; gap:4px; flex-basis:100%; width:100%; order:99; margin:3px 0 1px; }
        .bfc-rx-chip { display:inline-flex; align-items:center; gap:3px; background:#22272e; border:1px solid #3a3f46; border-radius:10px; color:#c9d1d9; cursor:pointer; font-size:11px; line-height:1; padding:2px 7px; }
        #bfc-rx-who { position:fixed; z-index:2147483000; max-width:240px; background:#161b22; border:1px solid #3a3f46; border-radius:8px; box-shadow:0 4px 14px rgba(0,0,0,.55); color:#e6edf3; font-size:12px; line-height:1.4; padding:6px 9px; pointer-events:none; display:none; }
        #bfc-rx-who.bfc-open { display:block; }
        #bfc-rx-who .bfc-rx-who-h { font-weight:700; margin-bottom:2px; }
        #bfc-rx-who .bfc-rx-who-n { word-wrap:break-word; }
        .bfc-rx-lp { -webkit-user-select:none; user-select:none; -webkit-touch-callout:none; }
        .bfc-rx-chip:hover { background:#2d333b; border-color:#58616b; }
        .bfc-rx-chip.bfc-rx-mine { background:rgba(41,182,246,.18); border-color:#29b6f6; color:#e6f6ff; }
        .bfc-reacted { box-shadow:inset 3px 0 0 #ffd54f; animation:bfc-react-pulse 1.2s ease-in-out 3; }
        @keyframes bfc-react-pulse { 0%,100%{background:rgba(255,213,79,.06)} 50%{background:rgba(255,213,79,.2)} }
        #bfc-notify-bar.bfc-rx-only { background:linear-gradient(135deg,#8a6d00,#d4a514); }

        #bfc-member-popup { position:fixed; z-index:9999999; background:#0d1117; border:1px solid #21262d; border-radius:10px; box-shadow:0 8px 28px rgba(0,0,0,.7); padding:8px 0; width:270px; max-height:340px; overflow-y:auto; display:none; font-family:'Segoe UI',sans-serif; font-size:12px; }
        #bfc-member-popup.bfc-open { display:block; animation:bfc-fadein .15s ease; }
        @keyframes bfc-fadein { from{opacity:0;transform:translateY(8px)} to{opacity:1;transform:none} }
        .bfc-mp-hdr { padding:6px 12px 9px; color:#8b949e; font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.8px; border-bottom:1px solid #21262d; margin-bottom:4px; display:flex; gap:10px; }
        .bfc-mp-item { display:flex; align-items:center; padding:5px 12px; gap:5px; transition:background .1s; }
        .bfc-mp-item:hover { background:rgba(255,255,255,.04); }
        .bfc-mp-name { flex:1; color:#cdd9e5; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; text-decoration:none; transition:color .15s; }
        .bfc-mp-name:hover { color:${CFG.accentColor}; text-decoration:underline; }
        .bfc-mp-time { font-size:10px; color:#484f58; white-space:nowrap; }
        .bfc-mp-state { font-size:11px; flex-shrink:0; }
        .bfc-mp-rank { font-size:11px; flex-shrink:0; opacity:.8; }
        .bfc-col-on { color:${CFG.statusColors.online}; } .bfc-col-idle { color:${CFG.statusColors.idle}; } .bfc-col-off { color:#484f58; }

        #bfc-gear-btn { position:fixed; bottom:14px; left:14px; z-index:9999999; width:38px; height:38px; border-radius:50%; background:#1a1a2e; color:#90caf9; border:1.5px solid #2a4070; font-size:17px; cursor:pointer; display:flex; align-items:center; justify-content:center; box-shadow:0 3px 14px rgba(0,0,0,.55); transition:all .22s cubic-bezier(.4,0,.2,1); line-height:1; }
        #bfc-gear-btn:hover { background:${CFG.accentColor}; border-color:${CFG.accentColor}; color:#fff; transform:rotate(60deg) scale(1.08); box-shadow:0 4px 18px rgba(41,182,246,.4); }

        #bfc-panel { position:fixed; bottom:60px; left:14px; z-index:9999999; width:320px; background:#0d1117; border:1px solid #21262d; border-radius:12px; color:#cdd9e5; font-size:12.5px; font-family:'Segoe UI',sans-serif; box-shadow:0 10px 36px rgba(0,0,0,.75); display:none; overflow:hidden; }
        #bfc-panel.bfc-open { display:flex; flex-direction:column; animation:bfc-fadein .18s ease; }
        #bfc-ph { display:flex; align-items:center; gap:8px; padding:14px 16px 12px; background:linear-gradient(135deg,#161b22,#1c2333); border-bottom:1px solid #21262d; flex-shrink:0; }
        #bfc-ph h3 { margin:0; font-size:14px; font-weight:700; color:${CFG.accentColor}; flex:1; }

        #bfc-support-btn { background: rgba(255, 82, 82, 0.15); color: #ff5252; border: 1px solid rgba(255, 82, 82, 0.4); padding: 3px 8px; border-radius: 12px; font-size: 10px; font-weight: 700; text-decoration: none; transition: all 0.2s; display: inline-flex; align-items: center; gap: 4px; }
        #bfc-support-btn:hover { background: #ff5252; color: #fff; box-shadow: 0 0 8px rgba(255, 82, 82, 0.6); }

        #bfc-pver { font-size:10px; color:#484f58; background:#161b22; border:1px solid #30363d; border-radius:20px; padding:1px 7px; }
        #bfc-pb { padding:14px 16px; max-height:70vh; overflow-y:auto; flex:1; }
        #bfc-pb::-webkit-scrollbar { width:4px; }
        #bfc-pb::-webkit-scrollbar-thumb { background:#30363d; border-radius:4px; }
        .bfc-lbl { display:block; color:#8b949e; font-size:11px; font-weight:600; margin-bottom:5px; text-transform:uppercase; letter-spacing:.5px; }
        .bfc-inp { width:100%; background:#161b22; border:1px solid #30363d; border-radius:6px; color:#e6edf3; padding:7px 10px; font-size:12px; box-sizing:border-box; outline:none; transition:border-color .2s; }
        .bfc-inp:focus { border-color:${CFG.accentColor}; }
        .bfc-inp::placeholder { color:#484f58; }
        .bfc-inp-num { width:72px; background:#161b22; border:1px solid #30363d; border-radius:6px; color:#e6edf3; padding:5px 8px; font-size:12px; outline:none; text-align:center; }
        .bfc-inp-num:focus { border-color:${CFG.accentColor}; }
        .bfc-fld { margin-bottom:12px; }
        .bfc-div { border:none; border-top:1px solid #21262d; margin:14px 0 12px; }
        .bfc-slbl { font-size:10px; font-weight:700; text-transform:uppercase; letter-spacing:1.1px; color:#484f58; margin-bottom:10px; display:block; }
        .bfc-row { display:flex; align-items:center; margin-bottom:10px; gap:8px; }
        .bfc-row span { flex:1; color:#8b949e; font-size:12px; }
        .bfc-sw { position:relative; width:36px; height:20px; flex-shrink:0; }
        .bfc-sw input { opacity:0; width:0; height:0; }
        .bfc-swt { position:absolute; inset:0; background:#30363d; border-radius:20px; cursor:pointer; transition:background .25s; }
        .bfc-swt::before { content:''; position:absolute; width:14px; height:14px; left:3px; top:3px; background:#8b949e; border-radius:50%; transition:transform .25s,background .25s; }
        .bfc-sw input:checked+.bfc-swt { background:${CFG.accentColor}44; }
        .bfc-sw input:checked+.bfc-swt::before { transform:translateX(16px); background:${CFG.accentColor}; }
        .bfc-color-row { display:flex; align-items:center; margin-bottom:9px; gap:8px; }
        .bfc-color-row span { flex:1; color:#8b949e; font-size:12px; }
        .bfc-color-row input[type=color] { width:32px; height:26px; border:1px solid #30363d; border-radius:5px; background:#161b22; cursor:pointer; padding:1px 2px; }
        #bfc-save-btn { width:100%; padding:9px; background:${CFG.accentColor}; color:#fff; border:none; border-radius:7px; font-size:13px; font-weight:700; cursor:pointer; margin-top:6px; transition:background .2s,transform .1s; }
        #bfc-save-btn:hover { background:#039be5; }
        #bfc-save-btn:active { transform:scale(.98); }
        #bfc-test-btn { width:100%; padding:7px; background:transparent; border:1px solid #30363d; border-radius:7px; color:#8b949e; font-size:12px; cursor:pointer; transition:all .2s; margin-bottom:8px; }
        #bfc-test-btn:hover { border-color:${CFG.accentColor}; color:${CFG.accentColor}; }
        #bfc-status-msg { text-align:center; font-size:11px; min-height:16px; margin-top:8px; }
        .bfc-mention-note { font-size:10px; color:#484f58; margin-top:-6px; margin-bottom:10px; line-height:1.5; padding:5px 8px; background:#0d1117; border:1px solid #21262d; border-radius:5px; }
        #bfc-credit { flex-shrink:0; text-align:center; padding:9px 16px 11px; border-top:1px solid #21262d; font-size:11px; color:#484f58; background:#0a0e14; }
        #bfc-credit a { color:${CFG.accentColor}; text-decoration:none; font-weight:600; }
        #bfc-credit a:hover { text-decoration:underline; color:#63cfff; }
        .bfc-user-row { display:flex; align-items:center; gap:8px; margin-bottom:10px; padding:6px 10px; background:#161b22; border:1px solid #21262d; border-radius:7px; }
        .bfc-user-row .label { font-size:11px; color:#484f58; }
        .bfc-user-row .val { font-size:12px; font-weight:700; color:${CFG.accentColor}; flex:1; }

        #bfc-torn-restore-btn { display:block; width:100%; margin-top:10px; padding:7px 10px; background:#1a2535; border:1px solid ${CFG.accentColor}66; border-radius:4px; color:${CFG.accentColor}; font-size:12px; font-weight:600; cursor:pointer; text-align:center; box-sizing:border-box; transition:background .15s,border-color .15s; }
        #bfc-torn-restore-btn:hover { background:#1e3050; border-color:${CFG.accentColor}; }
        #bfc-tag-popup { position:fixed; z-index:9999999; min-width:220px; max-width:min(360px, calc(100vw - 16px)); max-height:min(52vh, 440px); overflow-y:auto; overscroll-behavior:contain; -webkit-overflow-scrolling:touch; background:#0d1117; border:1px solid #30363d; border-radius:8px; box-shadow:0 8px 28px rgba(0,0,0,.75); padding:5px; display:none; font-family:'Segoe UI',sans-serif; }
        #bfc-tag-popup.bfc-open { display:block; }
        .bfc-tag-item { width:100%; display:flex; align-items:center; gap:8px; background:transparent; border:0; color:#cdd9e5; padding:7px 9px; border-radius:5px; cursor:pointer; text-align:left; font-size:12px; }
        .bfc-tag-item:hover { background:rgba(41,182,246,.16); color:#fff; }
        .bfc-tag-count { margin-left:auto; color:#6e7681; font-size:10px; }
        #bfc-officer-list { max-height:180px; overflow-y:auto; border:1px solid #21262d; border-radius:7px; background:#0a0e14; padding:5px; }
        .bfc-officer-item { display:flex; align-items:center; gap:7px; padding:5px 7px; border-radius:5px; cursor:pointer; color:#cdd9e5; font-size:11px; }
        .bfc-officer-item:hover { background:rgba(41,182,246,.12); }
        .bfc-officer-item input { accent-color:${CFG.accentColor}; }
        .bfc-officer-status { width:7px; height:7px; border-radius:50%; flex-shrink:0; }
        .bfc-officer-pos { margin-left:auto; color:#6e7681; font-size:10px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:105px; }


        /* Torn PDA / touch layout */
        ${MQ_MOBILE} {
            #bfc-gear-btn { width:46px; height:46px; font-size:20px; bottom:max(12px, env(safe-area-inset-bottom)); left:12px; touch-action:manipulation; }
            #bfc-panel { left:8px; right:8px; bottom:calc(66px + env(safe-area-inset-bottom)); width:auto; max-height:82vh; border-radius:12px; }
            #bfc-pb { max-height:calc(82vh - 98px); padding:12px; -webkit-overflow-scrolling:touch; }
            #bfc-toolbar { flex-wrap:wrap; padding:4px 6px; gap:4px; }
            #bfc-toolbar .bfc-tb-group:first-child { flex:0 0 auto; flex-wrap:nowrap; gap:3px; }
            #bfc-toolbar .bfc-tb-group:last-child { flex:1 0 auto; justify-content:flex-end; }
            .bfc-tb-btn { min-height:32px; min-width:32px; padding:4px 7px; font-size:11px; touch-action:manipulation; text-align:center; }
            .bfc-tb-btn .bfc-tb-lbl { display:none; }
            #bfc-status-pill { min-height:24px; display:inline-flex; align-items:center; font-size:12px; font-weight:600; flex:0 0 auto; white-space:nowrap; padding:0 4px; }
            #bfc-tag-popup { min-width:220px; max-width:min(320px, calc(100vw - 16px)); max-height:min(40vh, 320px); }
            .bfc-tag-item { min-height:44px; padding:10px 12px; font-size:14px; touch-action:manipulation; }
            #bfc-member-popup { left:8px!important; right:8px!important; width:auto; max-height:58vh; -webkit-overflow-scrolling:touch; }
            .bfc-mp-item { min-height:38px; padding:7px 12px; }
            #bfc-mention-popup { max-height:230px; -webkit-overflow-scrolling:touch; }
            .bfc-ms-item { min-height:40px; padding:10px 12px; font-size:13px; }
            #bfc-officer-list { max-height:250px; -webkit-overflow-scrolling:touch; overscroll-behavior:contain; }
            .bfc-officer-item { min-height:38px; padding:7px 9px; font-size:12px; }
            .bfc-officer-item input { width:20px; height:20px; flex:0 0 20px; }
            .bfc-sw { width:44px; height:26px; }
            .bfc-swt::before { width:20px; height:20px; }
            .bfc-sw input:checked+.bfc-swt::before { transform:translateX(18px); }
            .bfc-inp, .bfc-inp-num, #bfc-save-btn, #bfc-test-btn { min-height:42px; font-size:16px; }
            .bfc-cp-btn { display:inline-flex; width:24px; height:24px; }
            .bfc-qr { right:30px; }
            .bfc-qr-btn { font-size:15px; padding:3px 4px; touch-action:manipulation; }
            .bfc-rx-chip { font-size:12px; padding:2px 7px; touch-action:manipulation; }
            .bfc-msg-container { padding-right:30px!important; }
        }
    `);

    function protectNode(node) {
        if (!node || node.dataset.bfcProtected) return;
        node.dataset.bfcProtected = '1';

        const origRemove = node.removeChild;
        node.removeChild = function(child) {
            if (child && child.classList && (
                child.classList.contains('bfc-icons-wrapper') ||
                child.classList.contains('bfc-ts') ||
                child.classList.contains('bfc-cp-btn')
            )) {
                return child;
            }
            return origRemove.call(this, child);
        };

        const origReplace = node.replaceChild;
        node.replaceChild = function(newChild, oldChild) {
            if (oldChild && oldChild.classList && (
                oldChild.classList.contains('bfc-icons-wrapper') ||
                oldChild.classList.contains('bfc-ts') ||
                oldChild.classList.contains('bfc-cp-btn')
            )) {
                this.insertBefore(newChild, oldChild);
                return oldChild;
            }
            return origReplace.call(this, newChild, oldChild);
        };
    }

    // Torn ships several chat DOM variants (legacy chat-box-*, modern virtualized
    // list, and the newer chat update). Selectors are tried in priority order.
    const MSG_LIST_SELECTORS = [
        '[class*="scrollWrapper__"]',
        '[class*="chat-box-body___"]',
        '[class*="chatBoxBody___"]',
        '[class*="list___"]',
    ];
    const MSG_ITEM_SELECTORS = [
        '[class*="box__"]',
        '[class*="chat-box-message___"], [class*="chatBoxMessage___"]',
        '[class*="virtualItem__"]',
    ];
    const NAME_SELECTORS = [
        '[class*="senderContainer__"]',
        '[class*="chat-box-message__sender___"]',
        '[class*="sender_"]',
        'a[href*="profiles.php"]',
    ];
    const BODY_SELECTORS = [
        '[class*="body__"]',
        '[class*="chat-box-message__message___"]',
        '[class*="message__"]',
        '[class*="content__"]',
    ];
    const NON_MESSAGE_CLASS_RX = /chat-box__|chat-box-wrapper|group-chat-box|chatBoxWrapper/i;

    function firstMatch(root, selectors) {
        for (const sel of selectors) {
            const el = root.querySelector(sel);
            if (el) return el;
        }
        return null;
    }
    function findMsgList(root) {
        return firstMatch(root, MSG_LIST_SELECTORS) || root;
    }
    function findMsgItems(root) {
        for (const sel of MSG_ITEM_SELECTORS) {
            const items = Array.from(root.querySelectorAll(sel)).filter(el =>
                !NON_MESSAGE_CLASS_RX.test(el.getAttribute('class') || '') &&
                !el.closest('#bfc-toolbar, #bfc-search-bar, #bfc-notify-bar, #bfc-mention-popup, .bfc-qr, .bfc-rx-row'));
            if (items.length > 0) return items;
        }
        return [];
    }
    function findNameEl(msgEl) {
        return firstMatch(msgEl, NAME_SELECTORS);
    }
    function findBodyEl(msgEl) {
        return firstMatch(msgEl, BODY_SELECTORS);
    }

    // ── Message text helpers ──────────────────────────────────────────────────
    const BFC_UI_SELECTOR = '.bfc-ts, .bfc-cp-btn, .bfc-qr, .bfc-icons-wrapper';
    const BFC_ALWAYS_SKIP = '.bfc-qr, .bfc-rx-row';
    const EMOJI_RX = /\p{Extended_Pictographic}|\p{Regional_Indicator}/u;

    // Text of a node without BFC's reaction UI (and optionally without BFC's other UI).
    function messageText(root, msgEl, skipBfcUi) {
        if (!root) return '';
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
            acceptNode(node) {
                const p = node.parentElement;
                if (!p) return NodeFilter.FILTER_ACCEPT;
                if (p.closest(BFC_ALWAYS_SKIP)) return NodeFilter.FILTER_REJECT;
                if (skipBfcUi && p.closest(BFC_UI_SELECTOR)) return NodeFilter.FILTER_REJECT;
                return NodeFilter.FILTER_ACCEPT;
            },
        });
        let text = '';
        while (walker.nextNode()) text += walker.currentNode.nodeValue;
        return text;
    }

    const msgFiberPaths = new WeakMap();

    // Firefox userscript sandboxes hide page-set expandos (React fibers) behind Xray wrappers.
    function pageObj(el) {
        try { return (el && el.wrappedJSObject) || el; } catch (e) { return el; }
    }

    function fiberKeyOf(el) {
        return Object.keys(pageObj(el)).find(k => k.startsWith('__reactFiber$'));
    }

    function fiberOf(el) {
        const key = fiberKeyOf(el);
        return key ? pageObj(el)[key] : null;
    }

    // Torn's message component (since the reactions update) receives the text as `message` plus
    // senderName/userId/self; older builds passed a `message` object.
    function messageDataFrom(props) {
        if (!props || typeof props !== 'object') return null;
        if (props.message && typeof props.message === 'object') return props.message;
        if (typeof props.senderName === 'string' && 'message' in props) return props;
        return null;
    }

    // Finds (once per element) which fiber carries the message object, then re-reads it cheaply.
    function messageData(msgEl) {
        let path = msgFiberPaths.get(msgEl);
        if (path && !pageObj(path.el)[path.key]) path = undefined;
        if (path === undefined) {
            path = null;
            try {
                const els = [msgEl, ...Array.from(msgEl.querySelectorAll('*')).slice(0, 30)];
                outer: for (const el of els) {
                    const key = fiberKeyOf(el);
                    if (!key) continue;
                    let node = pageObj(el)[key];
                    for (let depth = 0; depth < 10 && node; depth++, node = node.return) {
                        if (messageDataFrom(node.memoizedProps)) {
                            path = { el, key, depth };
                            break outer;
                        }
                    }
                }
            } catch (e) {}
            msgFiberPaths.set(msgEl, path);
        }
        if (!path) return null;
        try {
            let node = pageObj(path.el)[path.key];
            for (let i = 0; i < path.depth && node; i++) node = node.return;
            return messageDataFrom(node && node.memoizedProps);
        } catch (e) { return null; }
    }

    let memberCache = {}, nameIndex = {}, pollTimer = null;
    let officerDraftIds = new Set((CFG.officerIds || []).map(String));
    const processedMsgs = [];
    let lastApiError = '';

    function withRequestTimeout(promise) {
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => reject(new Error('Torn API request timed out')), 20000);
            Promise.resolve(promise).then(
                value => { clearTimeout(timer); resolve(value); },
                error => { clearTimeout(timer); reject(error); }
            );
        });
    }

    function showApiError(message) {
        lastApiError = message;
        updatePill('API Error: ' + message, true);
        const el = document.getElementById('bfc-status-msg');
        if (el) { el.textContent = message; el.style.color = CFG.mentionColor; }
    }

    async function requestApi(path, key) {
        if (!key) throw new Error('No API key saved. Enter your key and click Save Settings.');
        const sep = path.includes('?') ? '&' : '?';
        const url = `${API_BASE}${path}${sep}key=${encodeURIComponent(key)}`;
        let data;

        if (typeof PDA_httpGet === 'function') {
            const response = await withRequestTimeout(PDA_httpGet(url, {}));
            if (Number(response.status) < 200 || Number(response.status) >= 300 || !response.status)
                throw new Error(`HTTP ${response.status || 'unknown'}`);
            try { data = JSON.parse(response.responseText); }
            catch (_) { throw new Error('Torn returned an unreadable API response'); }
        } else if (typeof GM_xmlhttpRequest === 'function') {
            data = await withRequestTimeout(new Promise((resolve, reject) => {
                GM_xmlhttpRequest({
                    method: 'GET', url, timeout: 20000,
                    onload: response => {
                        if (response.status < 200 || response.status >= 300) {
                            reject(new Error(`HTTP ${response.status}`));
                            return;
                        }
                        try { resolve(JSON.parse(response.responseText)); }
                        catch (_) { reject(new Error('Torn returned an unreadable API response')); }
                    },
                    onerror: () => reject(new Error('Could not connect to Torn API')),
                    ontimeout: () => reject(new Error('Torn API request timed out'))
                });
            }));
        } else {
            const controller = new AbortController();
            const timer = setTimeout(() => controller.abort(), 20000);
            let response;
            try { response = await fetch(url, { signal: controller.signal }); }
            catch (error) {
                if (error.name === 'AbortError') throw new Error('Torn API request timed out');
                throw error;
            } finally { clearTimeout(timer); }
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            data = await response.json();
        }

        if (data.error) {
            if (Number(data.error.code) === 23) throw new Error('Torn API 23: endpoint needs API v2 (update the script)');
            throw new Error(`Torn API ${data.error.code}: ${data.error.error}`);
        }
        return data;
    }

    async function apiFetch(path) {
        if (!CFG.apiKey) return null;
        return apiFetchWithKey(path, CFG.apiKey);
    }

    async function apiFetchWithKey(path, key) {
        try {
            const data = await requestApi(path, key);
            lastApiError = '';
            return data;
        } catch (error) {
            showApiError(error.message || String(error));
            return null;
        }
    }

    // Torn API v2 nests some payloads under the selection name; v1 returns them flat.
    function unwrap(d, selection) {
        if (!d) return null;
        const inner = d[selection];
        return inner && typeof inner === 'object' && !Array.isArray(inner) ? inner : d;
    }

    // v2 /user/basic returns { profile: { id, name, ... } }; v1 returns { player_id, name, ... }.
    function userBasic(d) {
        if (!d) return null;
        const p = (d.profile && typeof d.profile === 'object') ? d.profile : unwrap(d, 'basic');
        return p && p.name ? p : null;
    }

    async function fetchUserBasic(key) {
        return userBasic(await apiFetchWithKey('/v2/user/basic', key));
    }

    async function fetchMyUsername() {
        if (!CFG.apiKey || (CFG.username && CFG.userId)) return;
        const d = await fetchUserBasic(CFG.apiKey);
        if (d) {
            lastApiError = '';
            CFG.username = d.name;
            CFG.userId = String(d.id ?? d.player_id ?? CFG.userId ?? '');
            saveCfg(CFG);
            const el = document.getElementById('bfc-disp-user');
            if (el) el.textContent = d.name;
        }
    }

    async function fetchFactionIdentity() {
        const d = unwrap(await apiFetch('/v2/faction/basic'), 'basic');
        if (!d || !d.name) return;
        if (d.name !== CFG.factionName || (d.tag || '') !== CFG.factionTag) {
            CFG.factionName = d.name;
            CFG.factionTag  = d.tag || '';
            saveCfg(CFG);
        }
    }

    // v2 returns members as an array; legacy v1 returned an id-keyed object.
    // The v1 `faction/basic` selection now mirrors v2 and reports members as a count.
    function normalizeMembers(payload) {
        if (!payload) return null;
        const raw = payload.members !== undefined ? payload.members : payload;
        if (Array.isArray(raw)) {
            return raw.filter(m => m && m.id != null).map(m => [String(m.id), m]);
        }
        if (raw && typeof raw === 'object') {
            const entries = Object.entries(raw).filter(([, m]) => m && typeof m === 'object' && m.name);
            return entries.length ? entries : null;
        }
        return null;
    }

    let lastPollAt = 0;

    async function pollStatuses() {
        if (document.hidden) return;
        lastPollAt = Date.now();
        // Torn API v1 selections now return error 23 ("only available in v2"), so only v2 is used.
        const entries = normalizeMembers(await apiFetch('/v2/faction/members'));
        if (!entries || !entries.length) { updatePill(lastApiError ? 'API Error: ' + lastApiError : 'API Error', true); return; }
        memberCache = {}; nameIndex = {};
        let counts = { online: 0, idle: 0, offline: 0 };
        entries.forEach(([id, m]) => {
            const rawStatus = (m.last_action && m.last_action.status ? m.last_action.status : 'Offline').toLowerCase();
            const status = rawStatus === 'online' ? 'online' : rawStatus === 'idle' ? 'idle' : 'offline';
            const rawState  = (m.status && m.status.state ? m.status.state : 'Okay').toLowerCase();
            const stateDesc = (m.status && m.status.description ? m.status.description : '');
            const position  = m.position || '';
            const name      = m.name || `User ${id}`;
            memberCache[id] = { id, name, status, lastSeen: m.last_action ? m.last_action.timestamp : 0, state: rawState, stateDesc, position };
            nameIndex[name.toLowerCase()] = id;
            counts[status]++;
        });
        updateAllDots();
        updateMemberPopup();
        renderOfficerSelector();
        updatePill(`${counts.online} On · ${counts.idle} Idl`);
    }

    function startPoll() {
        clearInterval(pollTimer);
        if (!CFG.apiKey) { updatePill('No API Key', true); return; }
        fetchFactionIdentity();
        pollStatuses();
        pollTimer = setInterval(pollStatuses, CFG.refreshInterval * 1000);
    }

    function dotColor(status) {
        return status === 'online' ? CFG.statusColors.online
             : status === 'idle'   ? CFG.statusColors.idle
             :                       CFG.statusColors.offline;
    }
    function refreshDot(dot, info) {
        if (!info) { dot.style.background = CFG.statusColors.offline; dot.style.boxShadow = 'none'; dot.setAttribute('data-bfc-title', 'Unknown'); return; }
        const color = dotColor(info.status);
        dot.style.background = color;
        dot.style.boxShadow  = info.status !== 'offline' ? `0 0 5px ${color}` : 'none';
        dot.setAttribute('data-bfc-title', capitalize(info.status) + (info.lastSeen ? ' · ' + timeAgo(info.lastSeen) : ''));
    }
    function refreshStateIcon(el, info) {
        if (!info || !CFG.showTravelIcons) { el.textContent = ''; return; }
        const icon = STATE_ICONS[info.state] || '';
        el.textContent = icon;
        if (icon) el.setAttribute('data-bfc-title', info.stateDesc || capitalize(info.state));
    }
    function refreshRankIcon(el, info) {
        if (!info || !CFG.showRankIcons) { el.textContent = ''; return; }
        el.textContent = getRankIcon(info.position, info.name);
        el.setAttribute('data-bfc-title', getRankTitle(info.position, info.name));
    }

    function injectIndicators(msgEl, lcName) {
        if (msgEl.dataset.bfcInd) return;
        msgEl.dataset.bfcInd = '1';

        const senderContainer = findNameEl(msgEl);
        if (!senderContainer) return;

        const id = nameIndex[lcName], info = id ? memberCache[id] : null;

        const wrapper = document.createElement('span');
        wrapper.className = 'bfc-icons-wrapper';
        wrapper.style.display = 'inline-flex';
        wrapper.style.alignItems = 'center';
        wrapper.style.gap = '4px';
        wrapper.style.margin = '0 4px 0 0';
        wrapper.style.order = '-1';
        wrapper.style.flexShrink = '0';

        const dot = document.createElement('span');
        dot.className = 'bfc-dot bfc-tip'; dot.dataset.bfcFor = lcName; refreshDot(dot, info);
        dot.addEventListener('click', e => e.stopPropagation());

        const stateIcon = document.createElement('span');
        stateIcon.className = 'bfc-state-icon bfc-tip'; stateIcon.dataset.bfcStateFor = lcName; refreshStateIcon(stateIcon, info);
        stateIcon.addEventListener('click', e => e.stopPropagation());

        const rankIcon = document.createElement('span');
        rankIcon.className = 'bfc-rank-icon bfc-tip'; rankIcon.dataset.bfcRankFor = lcName; refreshRankIcon(rankIcon, info);
        rankIcon.addEventListener('click', e => e.stopPropagation());

        wrapper.appendChild(dot);
        wrapper.appendChild(stateIcon);
        wrapper.appendChild(rankIcon);

        senderContainer.insertAdjacentElement('beforebegin', wrapper);
    }

    function updateAllDots() {
        document.querySelectorAll('.bfc-dot[data-bfc-for]').forEach(dot => {
            const id = nameIndex[dot.dataset.bfcFor]; refreshDot(dot, id ? memberCache[id] : null);
        });
        document.querySelectorAll('.bfc-state-icon[data-bfc-state-for]').forEach(el => {
            const id = nameIndex[el.dataset.bfcStateFor]; refreshStateIcon(el, id ? memberCache[id] : null);
        });
        document.querySelectorAll('.bfc-rank-icon[data-bfc-rank-for]').forEach(el => {
            const id = nameIndex[el.dataset.bfcRankFor]; refreshRankIcon(el, id ? memberCache[id] : null);
        });
    }

    let mentionSuggestPopup = null;
    let currentMentionState = null;
    let suggestMatches = [];
    let suggestIndex = 0;

    function setupMentionAutocomplete(chatBox) {
        const textarea = chatBox.querySelector('textarea');
        if (!textarea || textarea.dataset.bfcMentionBound) return;

        textarea.dataset.bfcMentionBound = "1";
        textarea.parentElement.style.position = 'relative';

        mentionSuggestPopup = document.createElement('div');
        mentionSuggestPopup.id = 'bfc-mention-popup';
        textarea.parentElement.appendChild(mentionSuggestPopup);

        textarea.addEventListener('input', handleMentionInput);
        textarea.addEventListener('keydown', handleMentionKeydown, true);
        textarea.addEventListener('blur', () => setTimeout(closeMentionSuggest, 150));
        textarea.addEventListener('click', handleMentionInput);
    }

    function handleMentionInput(e) {
        const input = e.target;
        const val = input.value;
        const cursor = input.selectionStart;
        const textBefore = val.slice(0, cursor);

        const match = textBefore.match(/(?:^|\s)@([^\s]*)$/);

        if (match) {
            currentMentionState = { input, query: match[1].toLowerCase(), start: match.index + (match[0].startsWith(' ') ? 1 : 0), end: cursor };
            updateSuggestions();
        } else {
            closeMentionSuggest();
        }
    }

    const CORE_GROUP_TAGS = {
        everyone: { label: 'Everyone', icon: '📣', test: () => true },
        online: { label: 'Online', icon: '🟢', test: m => m.status === 'online' },
        leaders: { label: 'Leaders', icon: '👑', test: m => isLeaderPosition(m.position) },
        officers: { label: 'Officers', icon: '⭐', test: m => (CFG.officerIds || []).includes(String(m.id)) },
        traveling: { label: 'Traveling', icon: '✈️', test: m => m.state === 'traveling' || m.state === 'abroad' },
        hospital: { label: 'Hospital', icon: '🏥', test: m => m.state === 'hospital' },
        jailed: { label: 'Jailed', icon: '⛓️', test: m => m.state === 'jail' }
    };
    const POSITION_ORDER = {
        'leader': 0,
        'co-leader': 1,
        'co leader': 1,
        'coleader': 1,
        'executive': 2,
        'coordinator': 3,
        'officer': 4,
        'member': 99,
    };
    const GROUP_PREFIX = '__BFC_GROUP__:';

    function groupToken(key) { return GROUP_PREFIX + key; }
    function isGroupToken(value) { return typeof value === 'string' && value.startsWith(GROUP_PREFIX); }
    function groupKeyFromToken(value) { return value.slice(GROUP_PREFIX.length); }

    function normalizePosition(position) {
        return String(position || '')
            .trim()
            .toLowerCase()
            .replace(/[_-]+/g, ' ')
            .replace(/[^a-z0-9\s]+/g, ' ')
            .replace(/\s+/g, ' ');
    }

    function isLeaderPosition(position) {
        const normalized = normalizePosition(position);
        return normalized === 'leader' || normalized === 'co leader' || normalized === 'coleader';
    }

    function positionTagKey(position) {
        const normalized = normalizePosition(position);
        if (!normalized) return null;
        return normalized.replace(/[^a-z0-9]+/g, '');
    }

    function positionTagIcon(position) {
        const normalized = normalizePosition(position);
        if (normalized === 'leader') return '👑';
        if (normalized === 'co leader' || normalized === 'coleader') return '⭐';
        if (normalized.includes('officer')) return '🛡️';
        if (normalized.includes('recruit')) return '📋';
        return '⚔️';
    }

    function getPositionGroups() {
        const byKey = new Map();

        Object.values(memberCache).forEach((member) => {
            const position = String(member.position || '').trim();
            if (!position) return;

            let key = positionTagKey(position);
            if (!key) return;
            if (Object.prototype.hasOwnProperty.call(CORE_GROUP_TAGS, key)) key = `pos${key}`;

            const normalized = normalizePosition(position);
            if (!byKey.has(key)) {
                byKey.set(key, {
                    key,
                    label: `Position: ${position}`,
                    icon: positionTagIcon(position),
                    position,
                    normalized,
                    count: 0,
                });
            }
            byKey.get(key).count += 1;
        });

        const sorted = Array.from(byKey.values()).sort((a, b) => {
            const aRank = POSITION_ORDER[a.normalized] ?? 50;
            const bRank = POSITION_ORDER[b.normalized] ?? 50;
            if (aRank !== bRank) return aRank - bRank;
            if (a.count !== b.count) return b.count - a.count;
            return a.position.localeCompare(b.position);
        });

        const groups = {};
        sorted.forEach((entry) => {
            groups[entry.key] = {
                label: entry.label,
                icon: entry.icon,
                test: (m) => normalizePosition(m.position || '') === entry.normalized,
            };
        });
        return groups;
    }

    function getAllGroupTags() {
        return Object.assign({}, CORE_GROUP_TAGS, getPositionGroups());
    }

    function getGroupMembers(key) {
        const group = getAllGroupTags()[key];
        if (!group) return [];
        return Object.values(memberCache)
            .filter(group.test)
            .map(m => m.name)
            .sort((a, b) => a.localeCompare(b));
    }

    function updateSuggestions() {
        if (!currentMentionState) return;
        const query = currentMentionState.query;

        const statusOrder = { online: 0, idle: 1, offline: 2 };
        const memberMatches = Object.values(memberCache)
            .filter(m => m.name.toLowerCase().includes(query))
            .sort((a, b) => {
                const statusDiff = (statusOrder[a.status] ?? 2) - (statusOrder[b.status] ?? 2);
                if (statusDiff) return statusDiff;
                const aStarts = a.name.toLowerCase().startsWith(query);
                const bStarts = b.name.toLowerCase().startsWith(query);
                if (aStarts && !bStarts) return -1;
                if (!aStarts && bStarts) return 1;
                return a.name.localeCompare(b.name);
            })
            .map(m => m.name);

        const groupMatches = Object.entries(getAllGroupTags())
            .filter(([key, group]) => key.includes(query) || group.label.toLowerCase().includes(query))
            .map(([key]) => groupToken(key));

        // Members always come first: online, idle, offline. Group tags appear last.
        suggestMatches = [...memberMatches, ...groupMatches].slice(0, 12);
        if (!suggestMatches.length) { closeMentionSuggest(); return; }
        suggestIndex = 0;
        renderSuggestions();
    }

    function renderSuggestions() {
        if (!mentionSuggestPopup) return;

        mentionSuggestPopup.innerHTML = suggestMatches.map((name, i) => {
            if (isGroupToken(name)) {
                const key = groupKeyFromToken(name);
                const group = getAllGroupTags()[key];
                if (!group) return '';
                const count = getGroupMembers(key).length;
                return `
                    <div class="bfc-ms-item ${i === suggestIndex ? 'bfc-active' : ''}" data-name="${name}">
                        <span style="font-size:13px;line-height:1">${group.icon}</span>
                        <span><strong>@${key}</strong> <span style="color:#8b949e">· ${group.label}</span></span>
                        <span style="margin-left:auto;color:#6e7681;font-size:10px">${count}</span>
                    </div>`;
            }
            const id = nameIndex[name.toLowerCase()];
            const info = id ? memberCache[id] : null;
            const status = info ? info.status : 'offline';
            const color = dotColor(status);
            const shadow = status !== 'offline' ? `0 0 5px ${color}` : 'none';
            return `
                <div class="bfc-ms-item ${i === suggestIndex ? 'bfc-active' : ''}" data-name="${esc(name)}">
                    <span class="bfc-dot" style="background:${color};box-shadow:${shadow};"></span>
                    ${esc(name)}
                </div>`;
        }).join('');

        mentionSuggestPopup.classList.add('bfc-open');
        mentionSuggestPopup.querySelectorAll('.bfc-ms-item').forEach(el => {
            el.addEventListener('mousedown', function(e) {
                e.preventDefault();
                e.stopPropagation();
                applyMention(this.dataset.name);
            });
        });
    }

    function handleMentionKeydown(e) {
        if (!mentionSuggestPopup || !mentionSuggestPopup.classList.contains('bfc-open')) return;

        if (e.key === 'ArrowDown') {
            e.preventDefault();
            e.stopImmediatePropagation();
            suggestIndex = (suggestIndex + 1) % suggestMatches.length;
            renderSuggestions();
            scrollSuggestIntoView();
        } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            e.stopImmediatePropagation();
            suggestIndex = (suggestIndex - 1 + suggestMatches.length) % suggestMatches.length;
            renderSuggestions();
            scrollSuggestIntoView();
        } else if (e.key === 'Enter' || e.key === 'Tab') {
            e.preventDefault();
            e.stopImmediatePropagation();
            applyMention(suggestMatches[suggestIndex]);
        } else if (e.key === 'Escape') {
            e.preventDefault();
            e.stopImmediatePropagation();
            closeMentionSuggest();
        }
    }

    function scrollSuggestIntoView() {
        if (!mentionSuggestPopup) return;
        const active = mentionSuggestPopup.querySelector('.bfc-active');
        if (active) active.scrollIntoView({ block: 'nearest' });
    }

    function insertTextIntoChat(mentionText, stateOverride) {
        const input = stateOverride?.input || (chatBoxEl && chatBoxEl.querySelector('textarea'));
        if (!input) { updatePill('Open faction chat first', true); return false; }
        const val = input.value || '';
        const start = stateOverride ? stateOverride.start : (input.selectionStart ?? val.length);
        const end = stateOverride ? stateOverride.end : (input.selectionEnd ?? start);
        const spacerBefore = start > 0 && !/\s$/.test(val.slice(0, start)) ? ' ' : '';
        const spacerAfter = end < val.length && !/^\s/.test(val.slice(end)) ? ' ' : ' ';
        const inserted = spacerBefore + mentionText + spacerAfter;
        const newVal = val.slice(0, start) + inserted + val.slice(end);
        const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set;
        if (setter) setter.call(input, newVal); else input.value = newVal;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.focus();
        const cursor = start + inserted.length;
        input.setSelectionRange(cursor, cursor);
        return true;
    }

    function applyMention(name) {
        if (!currentMentionState) return;
        const state = currentMentionState;
        let mentionText;

        if (isGroupToken(name)) {
            const key = groupKeyFromToken(name);
            const names = getGroupMembers(key);
            if (!names.length) {
                updatePill(`No ${key} members found`, true);
                closeMentionSuggest();
                return;
            }
            mentionText = names.map(memberName => '@' + memberName).join(' ');
        } else {
            mentionText = '@' + name;
        }

        insertTextIntoChat(mentionText, state);
        closeMentionSuggest();
    }

    function closeMentionSuggest() {
        if (mentionSuggestPopup) mentionSuggestPopup.classList.remove('bfc-open');
        currentMentionState = null;
    }

    const processedMsgFps = new Set();
    const MENTION_STORE_KEY = 'bfc_mentions_history';
    let mentionedFps = new Set();

    try {
        let sm = null;
        if (typeof window.localStorage !== 'undefined') sm = window.localStorage.getItem(MENTION_STORE_KEY);
        if (!sm) {
            const match = document.cookie.match(new RegExp('(^| )' + MENTION_STORE_KEY + '=([^;]+)'));
            if (match) sm = decodeURIComponent(match[2]);
        }
        if (sm) {
            const arr = JSON.parse(sm);
            if (Array.isArray(arr)) mentionedFps = new Set(arr);
        }
    } catch(e) {}

    function saveMentionFp(fp) {
        mentionedFps.add(fp);
        try {
            const arr = Array.from(mentionedFps).slice(-50);
            const raw = JSON.stringify(arr);
            if (typeof window.localStorage !== 'undefined') window.localStorage.setItem(MENTION_STORE_KEY, raw);
            document.cookie = MENTION_STORE_KEY + "=" + encodeURIComponent(raw) + "; max-age=31536000; path=/;";
        } catch(e) {}
    }

    function getMsgFingerprint(msgEl) {
        const sender = (findNameEl(msgEl)?.textContent || '').trim().replace(/[:\s]+$/, '').slice(0, 30);
        const body   = messageText(findBodyEl(msgEl) || msgEl, msgEl, false).trim().slice(0, 80);
        const ts     = getMsgTimestamp(msgEl);
        return sender + '|' + ts + '|' + body;
    }

    function rememberMsgFp(fp) {
        processedMsgFps.add(fp);
        if (processedMsgFps.size <= 3000) return;
        // Sets iterate in insertion order, so this drops the oldest fingerprints.
        let excess = processedMsgFps.size - 2500;
        for (const old of processedMsgFps) {
            if (excess-- <= 0) break;
            processedMsgFps.delete(old);
        }
    }

    let mentionStack = [], mentionIdx = 0, notifyBar = null;

    function buildNotifyBar(container) {
        if (container.querySelector('#bfc-notify-bar')) { notifyBar = container.querySelector('#bfc-notify-bar'); return; }
        notifyBar = document.createElement('div');
        notifyBar.id = 'bfc-notify-bar';
        notifyBar.innerHTML =
            '<span>🔔</span><span id="bfc-nb-badge">0</span><span id="bfc-nb-label">You were mentioned</span>' +
            '<span id="bfc-notify-nav"><button class="bfc-nav-btn" id="bfc-prev-m">‹</button><button class="bfc-nav-btn" id="bfc-next-m">›</button></span>' +
            '<span id="bfc-nb-dismiss" style="cursor:pointer;margin-left:4px;opacity:.8" title="Dismiss">✕</span>';
        notifyBar.addEventListener('click', e => {
            if (e.target.id === 'bfc-nb-dismiss') { clearMentions(); return; }
            if (e.target.id === 'bfc-prev-m') { jumpMention(-1); return; }
            if (e.target.id === 'bfc-next-m') { jumpMention(1);  return; }
            jumpMention(1);
        });
        container.insertBefore(notifyBar, container.firstChild);
    }

    function refreshBar() {
        if (!notifyBar) return;
        const n = mentionStack.length;
        const reactions = mentionStack.filter(m => m.kind === 'reaction').length;
        const mentions = n - reactions;
        notifyBar.classList.toggle('bfc-active', n > 0);
        notifyBar.classList.toggle('bfc-rx-only', n > 0 && mentions === 0);
        const badge = document.getElementById('bfc-nb-badge');
        const label = document.getElementById('bfc-nb-label');
        if (badge) badge.textContent = n > 99 ? '99+' : n;
        if (!label) return;
        if (n === 1) {
            label.textContent = reactions
                ? `${mentionStack[0].emoji || 'New'} reaction on your message — click to jump`
                : 'You were mentioned — click to jump';
        } else if (!reactions) {
            label.textContent = `Mentioned ${n}× · ${mentionIdx + 1}/${n}`;
        } else if (!mentions) {
            label.textContent = `${n} new reactions · ${mentionIdx + 1}/${n}`;
        } else {
            label.textContent = `${mentions} mention${mentions === 1 ? '' : 's'} · ${reactions} reaction${reactions === 1 ? '' : 's'} · ${mentionIdx + 1}/${n}`;
        }
    }

    function checkMention(msgEl, fp, isNew, text) {
        if (!CFG.mentionEnabled || !CFG.username) return;

        if (text === undefined) text = messageText(msgEl, msgEl, true);
        const hasMention = new RegExp('@' + escRx(CFG.username) + '\\b', 'i').test(text) || /@everyone\b/i.test(text);

        if (isNew && hasMention) {
            if (!mentionedFps.has(fp)) {
                saveMentionFp(fp);
                mentionStack.push({ fp: fp, el: msgEl, kind: 'mention' });
                refreshBar();
            }
        }

        if (mentionedFps.has(fp)) {
            msgEl.classList.add('bfc-mentioned');
            msgEl.dataset.bfcMentioned = '1';
            const stackItem = mentionStack.find(m => m.fp === fp && m.kind !== 'reaction');
            if (stackItem) stackItem.el = msgEl;
        }
    }

    function jumpMention(dir) {
        if (!mentionStack.length) return;
        mentionIdx = (mentionIdx + dir + mentionStack.length) % mentionStack.length;
        const target = mentionStack[mentionIdx].el;
        if (target && target.isConnected) {
            target.scrollIntoView({ behavior: 'smooth', block: 'center' });
            target.classList.add('bfc-jump-outline');
            setTimeout(() => { if (target) target.classList.remove('bfc-jump-outline'); }, 1800);
        }
        refreshBar();
    }

    function clearMentions() {
        mentionStack.forEach(m => { if (m.kind === 'reaction' && m.el) m.el.classList.remove('bfc-reacted'); });
        mentionStack = [];
        mentionIdx = 0;
        refreshBar();
    }

    // ── Reactions ─────────────────────────────────────────────────────────────
    // Torn chat has no reactions, so BFC stores them on the Torn-Intel listener (the same server
    // revive/bank requests use), keyed by Torn's chat message id. Load is kept tiny: one batched
    // request per poll, only while faction chat is open and the tab is visible, and the DOM is
    // only touched when a message's reactions actually change.
    const RX_POLL_MS = 15000;
    const RX_DISCOVERY_URL = 'https://raw.githubusercontent.com/xDp64xG/Torn-Intel/main/scripts/tampermonkey/revive_request_endpoint.json';
    const RX_DEFAULT_URLS = ['http://127.0.0.1:8765', 'http://localhost:8765'];
    const RX_DISCOVERY_CACHE_KEY = 'bfc_rx_discovery';
    const RX_DISCOVERY_TTL_MS = 6 * 3600 * 1000;
    const RX_KEY_RX = /^[A-Za-z0-9:_-]{1,80}$/;
    const RX_ERRORS = {
        too_many_reactions: 'you can add up to 8 different emoji per message',
        invalid_emoji: "that emoji isn't supported",
        invalid_message_key: "this message can't be reacted to yet",
        user_id_required: "BFC couldn't work out your Torn ID",
    };

    const rxStore = new Map();     // message key -> [{ emoji, count, users: [{ id, name }] }]
    const rxMsgEls = new Map();    // message key -> rendered message element
    const rxFetched = new Set();
    const rx = { base: '', resolving: null, failures: 0, retryAt: 0, timer: null, quickTimer: null, inflight: false, status: 'Not connected yet' };
    let chatSelfId = '';

    // Reaction alerts compare how many *other* members reacted to your message against a
    // persisted baseline, so reloads and scrolling never re-alert and your own reactions never alert.
    const REACTION_STORE_KEY = 'bfc_reaction_baselines';
    let reactionBaselines = {};
    try {
        const raw = window.localStorage && window.localStorage.getItem(REACTION_STORE_KEY);
        const parsed = raw ? JSON.parse(raw) : null;
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) reactionBaselines = parsed;
    } catch (e) {}
    let reactionSaveTimer = null;

    function saveReactionBaselines() {
        if (reactionSaveTimer) return;
        reactionSaveTimer = setTimeout(() => {
            reactionSaveTimer = null;
            const keys = Object.keys(reactionBaselines);
            if (keys.length > 300) keys.slice(0, keys.length - 300).forEach(k => delete reactionBaselines[k]);
            try { window.localStorage && window.localStorage.setItem(REACTION_STORE_KEY, JSON.stringify(reactionBaselines)); } catch (e) {}
        }, 1000);
    }

    function trimSlash(url) { return String(url || '').trim().replace(/\/+$/, ''); }
    function isHttpUrl(url) { return /^https?:\/\/[^\s]+$/i.test(url); }

    function rxHttp(method, url, body) {
        const data = body ? JSON.stringify(body) : undefined;
        const headers = data ? { 'Content-Type': 'application/json' } : {};
        const parse = (status, text) => {
            let json = null;
            try { json = JSON.parse(text); } catch (e) {}
            if (status < 200 || status >= 300 || !json) throw new Error((json && json.error) || `HTTP ${status || 'error'}`);
            return json;
        };
        if (typeof GM_xmlhttpRequest === 'function') {
            return new Promise((resolve, reject) => {
                GM_xmlhttpRequest({
                    method, url, data, headers, timeout: 8000,
                    onload: r => { try { resolve(parse(r.status, r.responseText)); } catch (e) { reject(e); } },
                    onerror: () => reject(new Error('network error')),
                    ontimeout: () => reject(new Error('timed out')),
                });
            });
        }
        if (method === 'POST' && typeof PDA_httpPost === 'function') {
            return withRequestTimeout(PDA_httpPost(url, headers, data)).then(r => parse(Number(r.status), r.responseText));
        }
        if (method === 'GET' && typeof PDA_httpGet === 'function') {
            return withRequestTimeout(PDA_httpGet(url, {})).then(r => parse(Number(r.status), r.responseText));
        }
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 8000);
        return fetch(url, { method, body: data, headers, signal: controller.signal })
            .then(async r => parse(r.status, await r.text()))
            .finally(() => clearTimeout(timer));
    }

    async function rxDiscover(force) {
        let cached = null;
        try { cached = JSON.parse(window.localStorage.getItem(RX_DISCOVERY_CACHE_KEY) || 'null'); } catch (e) {}
        const cachedUrls = cached && Array.isArray(cached.urls) ? cached.urls : [];
        if (!force && cachedUrls.length && Date.now() - cached.at < RX_DISCOVERY_TTL_MS) return cachedUrls;
        try {
            const res = await rxHttp('GET', `${RX_DISCOVERY_URL}?t=${Math.floor(Date.now() / 60000)}`);
            const urls = [...(Array.isArray(res.base_urls) ? res.base_urls : []), res.base_url].map(trimSlash).filter(isHttpUrl);
            try { window.localStorage.setItem(RX_DISCOVERY_CACHE_KEY, JSON.stringify({ urls, at: Date.now() })); } catch (e) {}
            return urls;
        } catch (e) {
            return cachedUrls;
        }
    }

    async function rxResolveBase(force, overrideUrl) {
        if (rx.base && !force) return rx.base;
        if (!rx.resolving) {
            rx.resolving = (async () => {
                const tryAll = async urls => {
                    for (const url of new Set(urls.map(trimSlash))) {
                        if (!isHttpUrl(url)) continue;
                        try { if ((await rxHttp('GET', url + '/health')).ok) return url; } catch (e) {}
                    }
                    return '';
                };
                const override = trimSlash(overrideUrl !== undefined ? overrideUrl : CFG.reactionServer);
                if (override) return tryAll([override]);
                return (await tryAll([...(await rxDiscover(false)), ...RX_DEFAULT_URLS])) || tryAll(await rxDiscover(true));
            })().finally(() => { rx.resolving = null; });
        }
        rx.base = await rx.resolving;
        if (!rx.base) throw new Error('reaction server unreachable');
        return rx.base;
    }

    // `userAction` skips the offline back-off so a click always retries immediately.
    async function rxCall(path, body, userAction) {
        if (!userAction && Date.now() < rx.retryAt) throw new Error(rx.status);
        try {
            const base = await rxResolveBase(false);
            const res = await rxHttp('POST', base + path, body);
            rx.failures = 0;
            rx.retryAt = 0;
            rx.status = 'Connected to ' + base.replace(/^https?:\/\//, '');
            return res;
        } catch (e) {
            if (RX_ERRORS[e.message] || e.message === 'keys_required') throw e;
            rx.base = '';
            rx.failures++;
            rx.retryAt = Date.now() + Math.min(300000, 15000 * 2 ** Math.min(rx.failures - 1, 5));
            rx.status = `Reaction server offline (${e.message})`;
            throw new Error(rx.status);
        }
    }

    function myIdentity() {
        let id = String(CFG.userId || ''), name = CFG.username || '';
        if (!id) {
            try {
                const input = document.getElementById('torn-user');
                const user = input && JSON.parse(input.value);
                if (user && user.id) { id = String(user.id); name = name || user.playername || ''; }
            } catch (e) {}
        }
        if (!id && name) id = String(nameIndex[name.toLowerCase()] || '');
        return { id: id || chatSelfId, name };
    }

    // Torn's message component carries a stable `id`; the sender link id ("<id>:<userId>") is the fallback.
    function messageKey(msgEl) {
        const data = messageData(msgEl);
        if (data && data.pending) return null;
        let key = data && data.id != null ? String(data.id) : '';
        let author = data && data.userId != null ? String(data.userId) : '';
        if (data && data.self === true && author) chatSelfId = author;
        if (!key) {
            const link = msgEl.querySelector('a[id*=":"][href*="XID="]');
            if (link) {
                const parts = link.id.split(':');
                key = parts[0];
                author = author || parts[1] || '';
            }
        }
        return RX_KEY_RX.test(key) ? { key, author } : null;
    }

    function assignMsgKey(msgEl) {
        const mk = messageKey(msgEl);
        const key = mk ? mk.key : '';
        if ((msgEl.dataset.bfcKey || '') === key) return;
        msgEl.dataset.bfcKey = key;
        msgEl.dataset.bfcAuthor = mk ? mk.author : '';
        const row = msgEl.querySelector(':scope > .bfc-rx-row');
        if (row) row.remove();
        if (key && !rxFetched.has(key)) queueReactionFetch();
    }

    function rxUserIsMe(user, me) { return Boolean(me) && String(user.id) === me; }

    function rxWhoText(group) {
        const names = group.users.map(u => u.name || `#${u.id}`);
        return names.slice(0, 15).join(', ') + (names.length > 15 ? ` +${names.length - 15} more` : '');
    }

    // ── Torn PDA only: long-press a reaction to see who reacted ────────────────
    // Desktop keeps its original hover tooltip; none of this is bound when not in mobile mode.
    let rxWhoEl = null, rxWhoTimer = null, rxWhoHideTimer = null, rxWhoShownAt = 0;

    function rxWhoHide() {
        clearTimeout(rxWhoTimer);
        clearTimeout(rxWhoHideTimer);
        if (rxWhoEl) rxWhoEl.classList.remove('bfc-open');
    }

    function rxWhoShow(anchor, msgEl, emoji) {
        const key = msgEl.dataset.bfcKey;
        const group = key && (rxStore.get(key) || []).find(g => g.emoji === emoji);
        if (!group || !group.users.length) return false;
        if (!rxWhoEl) {
            rxWhoEl = document.createElement('div');
            rxWhoEl.id = 'bfc-rx-who';
            document.body.appendChild(rxWhoEl);
        }
        rxWhoEl.textContent = '';
        const h = document.createElement('div');
        h.className = 'bfc-rx-who-h';
        h.textContent = `${emoji} ${group.users.length}`;
        const n = document.createElement('div');
        n.className = 'bfc-rx-who-n';
        n.textContent = rxWhoText(group);
        rxWhoEl.append(h, n);
        rxWhoEl.style.left = '-9999px';
        rxWhoEl.style.top = '0px';
        rxWhoEl.classList.add('bfc-open');
        const r = anchor.getBoundingClientRect();
        const w = rxWhoEl.offsetWidth, hgt = rxWhoEl.offsetHeight;
        const left = Math.min(Math.max(6, r.left + r.width / 2 - w / 2), window.innerWidth - w - 6);
        let top = r.top - hgt - 6;
        if (top < 6) top = r.bottom + 6;
        rxWhoEl.style.left = left + 'px';
        rxWhoEl.style.top = top + 'px';
        rxWhoShownAt = Date.now();
        clearTimeout(rxWhoHideTimer);
        rxWhoHideTimer = setTimeout(rxWhoHide, 6000);
        return true;
    }

    // Long-press (450ms) on `el` shows who reacted with `emoji`. Returns nothing; el.dataset.bfcLp
    // is stamped when a long-press fired so the click handler can ignore the trailing click.
    function bindRxLongPress(el, msgEl, emoji) {
        if (!isMobile()) return;
        el.classList.add('bfc-rx-lp');
        let start = null, fired = false;
        el.addEventListener('touchstart', e => {
            const t = e.touches[0];
            start = t ? { x: t.clientX, y: t.clientY } : null;
            fired = false;
            clearTimeout(rxWhoTimer);
            rxWhoTimer = setTimeout(() => {
                rxWhoTimer = null;
                if (start && rxWhoShow(el, msgEl, emoji)) {
                    fired = true;
                    el.dataset.bfcLp = String(Date.now());
                }
            }, 450);
        }, { passive: true });
        el.addEventListener('touchmove', e => {
            const t = e.touches[0];
            if (!start || !t) return;
            if (Math.abs(t.clientX - start.x) > 8 || Math.abs(t.clientY - start.y) > 8) {
                start = null;
                clearTimeout(rxWhoTimer);
            }
        }, { passive: true });
        el.addEventListener('touchcancel', () => { start = null; clearTimeout(rxWhoTimer); }, { passive: true });
        el.addEventListener('touchend', e => {
            clearTimeout(rxWhoTimer);
            start = null;
            if (fired) {
                e.preventDefault();                 // long-press must not toggle the reaction
                el.dataset.bfcLp = String(Date.now());
            }
        }, { passive: false });
        el.addEventListener('contextmenu', e => e.preventDefault());
    }

    function rxLongPressed(el) {
        const t = Number(el.dataset.bfcLp || 0);
        return Boolean(t) && Date.now() - t < 700;
    }

    document.addEventListener('touchstart', e => {
        if (rxWhoEl && rxWhoEl.classList.contains('bfc-open') && !e.target.closest('.bfc-rx-chip, .bfc-qr-btn')) rxWhoHide();
    }, { capture: true, passive: true });
    document.addEventListener('scroll', () => { if (rxWhoEl) rxWhoHide(); }, { capture: true, passive: true });

    function renderReactions(msgEl) {
        const key = msgEl.dataset.bfcKey;
        let row = msgEl.querySelector(':scope > .bfc-rx-row');
        const list = key && CFG.reactionsEnabled ? (rxStore.get(key) || []) : [];
        if (key) rxMsgEls.set(key, msgEl);
        const me = myIdentity().id;
        const sig = list.map(g => `${g.emoji}:${g.count}${g.users.some(u => rxUserIsMe(u, me)) ? '*' : ''}`).join(',');
        if (!list.length) {
            if (row) row.remove();
            msgEl.classList.remove('bfc-has-rx');
            return;
        }
        if (row && row.dataset.sig === sig) return;
        if (!row) {
            row = document.createElement('div');
            row.className = 'bfc-rx-row';
            msgEl.appendChild(row);
        }
        row.dataset.sig = sig;
        row.textContent = '';
        list.forEach(group => {
            const chip = document.createElement('button');
            chip.type = 'button';
            chip.className = 'bfc-rx-chip' + (group.users.some(u => rxUserIsMe(u, me)) ? ' bfc-rx-mine' : '');
            chip.textContent = `${group.emoji} ${group.count}`;
            chip.title = rxWhoText(group);
            bindRxLongPress(chip, msgEl, group.emoji);
            chip.addEventListener('click', e => {
                e.preventDefault();
                e.stopPropagation();
                if (rxLongPressed(chip)) return;
                toggleReaction(msgEl, group.emoji, chip);
            });
            row.appendChild(chip);
        });
        msgEl.classList.add('bfc-has-rx');
    }

    function checkReactionAlert(msgEl, key) {
        if (msgEl.dataset.bfcOwn !== '1') return;
        const me = myIdentity().id;
        const list = rxStore.get(key) || [];
        const fromOthers = list.filter(g => g.users.some(u => !rxUserIsMe(u, me)));
        const others = fromOthers.reduce((sum, g) => sum + g.users.filter(u => !rxUserIsMe(u, me)).length, 0);
        const prev = reactionBaselines[key];
        if (prev === others) return;
        delete reactionBaselines[key];
        reactionBaselines[key] = others;
        saveReactionBaselines();
        if (prev === undefined || others <= prev || !CFG.reactionNotify) return;

        const fp = msgEl.dataset.bfcFp || key;
        const emoji = fromOthers.map(g => g.emoji).join(' ');
        const existing = mentionStack.find(m => m.kind === 'reaction' && m.fp === fp);
        if (existing) { existing.el = msgEl; existing.emoji = emoji; }
        else mentionStack.push({ fp, el: msgEl, kind: 'reaction', emoji });
        msgEl.classList.add('bfc-reacted');
        refreshBar();
    }

    function rxApply(keys, reactions) {
        for (const key of keys) {
            rxFetched.add(key);
            rxStore.set(key, Array.isArray(reactions[key]) ? reactions[key] : []);
            const el = rxMsgEls.get(key);
            if (el && el.isConnected && el.dataset.bfcKey === key) {
                renderReactions(el);
                checkReactionAlert(el, key);
            }
        }
        if (rxStore.size > 600) {
            for (const key of rxStore.keys()) {
                if (rxStore.size <= 450) break;
                const el = rxMsgEls.get(key);
                if (el && el.isConnected) continue;
                rxStore.delete(key);
                rxFetched.delete(key);
                rxMsgEls.delete(key);
            }
        }
    }

    function rxVisibleKeys(onlyNew) {
        const keys = [];
        for (const [key, el] of rxMsgEls) {
            if (!el.isConnected || el.dataset.bfcKey !== key) { rxMsgEls.delete(key); continue; }
            if (!onlyNew || !rxFetched.has(key)) keys.push(key);
        }
        return keys.slice(-100);
    }

    function rxActive() {
        return CFG.reactionsEnabled && !document.hidden && chatToolsAttached() && isFactionChatOpen(chatBoxEl);
    }

    async function rxFetch(onlyNew) {
        if (rx.inflight || !rxActive()) return;
        const keys = rxVisibleKeys(onlyNew);
        if (!keys.length) return;
        rx.inflight = true;
        try {
            const res = await rxCall('/chat-reactions/query', { keys });
            rxApply(keys, res.reactions || {});
        } catch (e) {
            console.debug('[BFC] Reaction sync skipped:', e.message);
        } finally {
            rx.inflight = false;
        }
    }

    // New/scrolled-in messages get their reactions quickly without waiting for the next poll.
    function queueReactionFetch() {
        if (rx.quickTimer || !CFG.reactionsEnabled) return;
        rx.quickTimer = setTimeout(() => {
            rx.quickTimer = null;
            if (rx.inflight) queueReactionFetch();
            else rxFetch(true);
        }, 800);
    }

    function startReactionPolling() {
        if (rx.timer) return;
        const tick = () => {
            rx.timer = setTimeout(tick, RX_POLL_MS);
            rxFetch(false);
        };
        rx.timer = setTimeout(tick, 2000);
    }

    async function toggleReaction(msgEl, emoji, btn) {
        const key = msgEl.dataset.bfcKey;
        if (!key) return;
        const me = myIdentity();
        if (!me.id) {
            showToast("BFC couldn't work out your Torn ID. Save your API key in BFC settings, then try again.");
            return;
        }
        const before = rxStore.get(key) || [];
        const list = before.map(g => Object.assign({}, g, { users: g.users.slice() }));
        let group = list.find(g => g.emoji === emoji);
        const active = !(group && group.users.some(u => rxUserIsMe(u, me.id)));
        if (active) {
            if (!group) { group = { emoji, count: 0, users: [] }; list.push(group); }
            group.users.push({ id: Number(me.id), name: me.name });
        } else {
            group.users = group.users.filter(u => !rxUserIsMe(u, me.id));
        }
        list.forEach(g => { g.count = g.users.length; });
        rxStore.set(key, list.filter(g => g.count > 0));
        renderReactions(msgEl);

        if (btn) btn.classList.add('bfc-qr-busy');
        try {
            const res = await rxCall('/chat-reactions/toggle', {
                key, emoji, active,
                user_id: Number(me.id),
                user_name: me.name,
                author_id: msgEl.dataset.bfcAuthor || null,
            }, true);
            rxApply([key], res.reactions || {});
        } catch (e) {
            rxStore.set(key, before);
            renderReactions(msgEl);
            showToast(`Reaction failed: ${RX_ERRORS[e.message] || e.message}`);
        } finally {
            if (btn) btn.classList.remove('bfc-qr-busy');
            const bar = msgEl.querySelector(':scope > .bfc-qr');
            if (bar) {
                bar.classList.remove('bfc-open');
                if (qrOpenKeys) qrOpenKeys.delete(key);
            }
        }
    }

    let toastTimer = null;
    function showToast(message) {
        let toast = document.getElementById('bfc-toast');
        if (!toast) {
            toast = document.createElement('div');
            toast.id = 'bfc-toast';
            document.body.appendChild(toast);
        }
        toast.textContent = '';
        const span = document.createElement('span');
        span.textContent = '⚠ ' + message;
        const close = document.createElement('button');
        close.type = 'button';
        close.textContent = '✕';
        close.addEventListener('click', () => toast.remove());
        toast.append(span, close);
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => toast.remove(), 8000);
    }

    function injectQuickReact(msgEl) {
        const existing = msgEl.querySelector(':scope > .bfc-qr');
        if (!CFG.reactionsEnabled || !CFG.quickReactEnabled || !CFG.quickReactions.length || !msgEl.dataset.bfcKey) {
            if (existing) existing.remove();
            return;
        }
        if (existing) {
            if (isMobile() && qrOpenKeys.has(msgEl.dataset.bfcKey)) existing.classList.add('bfc-open');
            return;
        }
        const bar = document.createElement('div');
        bar.className = 'bfc-qr' + (isMobile() && qrOpenKeys.has(msgEl.dataset.bfcKey) ? ' bfc-open' : '');
        CFG.quickReactions.forEach(emoji => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'bfc-qr-btn';
            b.textContent = emoji;
            b.title = `React ${emoji}`;
            bindRxLongPress(b, msgEl, emoji);
            b.addEventListener('click', e => {
                e.preventDefault();
                e.stopPropagation();
                if (rxLongPressed(b)) return;
                toggleReaction(msgEl, emoji, b);
            });
            bar.appendChild(b);
        });
        msgEl.appendChild(bar);

        // Touch devices have no hover: DOUBLE-tapping a message toggles its quick-react bar.
        // A single tap, scroll, drag or long-press never opens it, so scrolling in PDA is safe.
        if (isMobile() && !msgEl.dataset.bfcQrBound) {
            msgEl.dataset.bfcQrBound = '1';
            let tStart = null, tMoved = false, lastTap = null;
            msgEl.addEventListener('touchstart', e => {
                const t = e.touches[0];
                tMoved = e.touches.length > 1;
                tStart = t ? { x: t.clientX, y: t.clientY, time: Date.now() } : null;
            }, { passive: true });
            msgEl.addEventListener('touchmove', e => {
                const t = e.touches[0];
                if (!tStart || !t) return;
                if (Math.abs(t.clientX - tStart.x) > 6 || Math.abs(t.clientY - tStart.y) > 6) tMoved = true;
            }, { passive: true });
            msgEl.addEventListener('touchend', e => {
                const start = tStart;
                tStart = null;
                if (!start || tMoved) { lastTap = null; return; }
                if (Date.now() - qrLastScroll < 700) { lastTap = null; return; }
                if (Date.now() - start.time > 300) { lastTap = null; return; }          // long-press
                if (e.target.closest('a, button, input, textarea, [role="button"], .bfc-qr, .bfc-rx-row')) { lastTap = null; return; }
                const now = Date.now();
                if (lastTap && now - lastTap.time < 350 &&
                    Math.abs(start.x - lastTap.x) < 30 && Math.abs(start.y - lastTap.y) < 30) {
                    lastTap = null;
                    e.preventDefault(); // stop double-tap zoom / word selection
                    try { window.getSelection().removeAllRanges(); } catch (_) {}
                    const own = msgEl.querySelector(':scope > .bfc-qr');
                    document.querySelectorAll('.bfc-qr.bfc-open').forEach(q => {
                        if (q === own) return;
                        q.classList.remove('bfc-open');
                        const host = q.parentElement;
                        if (host && host.dataset.bfcKey) qrOpenKeys.delete(host.dataset.bfcKey);
                    });
                    qrDblAt = Date.now();
                    if (own) {
                        const open = own.classList.toggle('bfc-open');
                        const k = msgEl.dataset.bfcKey;
                        if (k) { if (open) qrOpenKeys.add(k); else qrOpenKeys.delete(k); }
                    }
                } else {
                    lastTap = { x: start.x, y: start.y, time: now };
                }
            }, { passive: false });
        }
    }

    // Close any open quick-react bar when the chat scrolls, and remember when scrolling last happened.
    let qrLastScroll = 0;
    // On touch/PDA the bar stays open until the same message is double-tapped again.
    const qrOpenKeys = new Set();
    let qrDblAt = 0;

    function closeQuickBars(except) {
        document.querySelectorAll('.bfc-qr.bfc-open').forEach(q => {
            if (q === except) return;
            q.classList.remove('bfc-open');
            const host = q.parentElement;
            if (host && host.dataset.bfcKey) qrOpenKeys.delete(host.dataset.bfcKey);
        });
    }

    // Touch/PDA: a single tap anywhere (chat box or outside) closes an open quick-react bar.
    // Scrolling/dragging doesn't count as a tap. A tap on the bar's own message waits briefly so
    // a double-tap (which toggles that bar itself) isn't fought by this handler.
    (function bindQuickBarTapAway() {
        let t0 = null, moved = false;
        document.addEventListener('touchstart', e => {
            const t = e.touches[0];
            moved = e.touches.length > 1;
            t0 = t ? { x: t.clientX, y: t.clientY, time: Date.now() } : null;
        }, { capture: true, passive: true });
        document.addEventListener('touchmove', e => {
            const t = e.touches[0];
            if (!t0 || !t) return;
            if (Math.abs(t.clientX - t0.x) > 8 || Math.abs(t.clientY - t0.y) > 8) moved = true;
        }, { capture: true, passive: true });
        document.addEventListener('touchend', e => {
            const start = t0;
            t0 = null;
            if (!isMobile() || !start || moved) return;
            if (Date.now() - start.time > 450) return;                     // long-press
            if (!document.querySelector('.bfc-qr.bfc-open')) return;
            if (e.target.closest && e.target.closest('.bfc-qr, .bfc-rx-row')) return;
            const host = e.target.closest && e.target.closest('.bfc-msg-container');
            const own = host ? host.querySelector(':scope > .bfc-qr') : null;
            closeQuickBars(own && own.classList.contains('bfc-open') ? own : null);
            if (own && own.classList.contains('bfc-open')) {
                const tapAt = Date.now();
                setTimeout(() => {
                    if (qrDblAt >= tapAt) return;                          // it was a double-tap
                    closeQuickBars(null);
                }, 360);
            }
        }, { capture: true, passive: true });
    })();
    document.addEventListener('scroll', () => {
        qrLastScroll = Date.now();
        if (isMobile()) return;
        document.querySelectorAll('.bfc-qr.bfc-open').forEach(q => q.classList.remove('bfc-open'));
    }, { capture: true, passive: true });

    let tagPopup = null;

    function buildTagPopup() {
        if (tagPopup) return;
        tagPopup = document.createElement('div');
        tagPopup.id = 'bfc-tag-popup';
        document.body.appendChild(tagPopup);
        document.addEventListener('mousedown', e => {
            if (tagPopup && !tagPopup.contains(e.target) && !e.target.closest('#bfc-tags-btn')) {
                tagPopup.classList.remove('bfc-open');
            }
        });
    }

    function openTagPopup(anchor) {
        buildTagPopup();
        tagPopup.innerHTML = Object.entries(getAllGroupTags()).map(([key, group]) => {
            const count = getGroupMembers(key).length;
            return `<button class="bfc-tag-item" data-group="${key}"><span>${group.icon}</span><span>@${key}</span><span class="bfc-tag-count">${count}</span></button>`;
        }).join('');
        tagPopup.querySelectorAll('.bfc-tag-item').forEach(btn => btn.addEventListener('click', () => {
            const key = btn.dataset.group;
            const names = getGroupMembers(key);
            if (!names.length) { updatePill(`No ${key} members found`, true); return; }
            insertTextIntoChat(names.map(n => '@' + n).join(' '));
            tagPopup.classList.remove('bfc-open');
        }));

        tagPopup.style.left = '-9999px';
        tagPopup.style.top = '-9999px';
        tagPopup.style.right = 'auto';
        tagPopup.style.bottom = 'auto';
        const r = anchor.getBoundingClientRect();

        tagPopup.classList.add('bfc-open');

        requestAnimationFrame(() => {
            const popupW = tagPopup.offsetWidth || 260;
            const popupH = tagPopup.offsetHeight || 220;
            const margin = 8;

            const centeredLeft = r.left + (r.width / 2) - (popupW / 2);
            const left = Math.max(margin, Math.min(centeredLeft, window.innerWidth - popupW - margin));

            const spaceAbove = r.top - margin;
            const spaceBelow = window.innerHeight - r.bottom - margin;

            let top;
            if (spaceAbove >= popupH || spaceAbove >= spaceBelow) {
                top = Math.max(margin, r.top - popupH - 6);
            } else {
                top = Math.min(window.innerHeight - popupH - margin, r.bottom + 6);
            }

            tagPopup.style.left = `${Math.round(left)}px`;
            tagPopup.style.top = `${Math.round(top)}px`;
        });
    }

    let toolbar = null, statusPill = null, autoScrollOn = CFG.autoScroll;

    function buildToolbar(container) {
        if (container.querySelector('#bfc-toolbar')) { toolbar = container.querySelector('#bfc-toolbar'); return; }
        toolbar = document.createElement('div');
        toolbar.id = 'bfc-toolbar';
        const left  = document.createElement('div'); left.className  = 'bfc-tb-group';
        const right = document.createElement('div'); right.className = 'bfc-tb-group';

        const scrollBtn = mkBtn('⏬ Scroll', autoScrollOn ? 'bfc-tb-on' : '');
        scrollBtn.title = 'Toggle auto-scroll to new messages';
        scrollBtn.addEventListener('click', () => {
            autoScrollOn = !autoScrollOn;
            scrollBtn.classList.toggle('bfc-tb-on', autoScrollOn);
            CFG.autoScroll = autoScrollOn; saveCfg(CFG);
        });

        const searchBtn = mkBtn('🔍 Search');
        searchBtn.title = 'Search chat messages (Ctrl+F)';
        searchBtn.addEventListener('click', () => toggleSearch());

        const memberBtn = mkBtn('👥 Members');
        memberBtn.title = 'Show faction member statuses';
        memberBtn.addEventListener('click', e => toggleMemberPopup(e.currentTarget));

        const tagsBtn = mkBtn('📣 Tags');
        tagsBtn.id = 'bfc-tags-btn';
        tagsBtn.title = 'Insert a faction group mention';
        tagsBtn.addEventListener('click', e => openTagPopup(e.currentTarget));

        statusPill = document.createElement('span');
        statusPill.id = 'bfc-status-pill';
        statusPill.textContent = lastApiError ? 'API Error: ' + lastApiError : CFG.apiKey ? 'Loading…' : 'No API Key';

        const imgBtn = mkBtn('📷 Image');
        imgBtn.title = 'Upload an image and insert its link';
        imgBtn.addEventListener('click', () => pickAndUploadImage());

        const gifBtn = mkBtn('🎞 GIF');
        gifBtn.title = 'Search Klipy and send a GIF';
        gifBtn.addEventListener('click', () => openGifPicker());

        left.append(scrollBtn, searchBtn, memberBtn, tagsBtn, imgBtn, gifBtn);
        right.append(statusPill);
        toolbar.append(left, right);
        container.appendChild(toolbar);
    }

    function mkBtn(text, cls) {
        const b = document.createElement('button');
        b.className = 'bfc-tb-btn' + (cls ? ' ' + cls : '');
        const parts = String(text).split(' ');
        if (parts.length > 1) {
            const ic = document.createElement('span'); ic.className = 'bfc-tb-ic'; ic.textContent = parts.shift();
            const lb = document.createElement('span'); lb.className = 'bfc-tb-lbl'; lb.textContent = ' ' + parts.join(' ');
            b.append(ic, lb);
        } else b.textContent = text;
        return b;
    }
    function updatePill(text, err) {
        if (!statusPill) statusPill = document.getElementById('bfc-status-pill');
        if (!statusPill) return;
        statusPill.textContent = text;
        statusPill.style.color = err ? CFG.mentionColor : '#aaa';
    }

    let searchBar = null, searchInput = null, searchHits = [], searchCursor = 0;

    function buildSearchBar(container) {
        if (container.querySelector('#bfc-search-bar')) { searchBar = container.querySelector('#bfc-search-bar'); return; }
        searchBar = document.createElement('div');
        searchBar.id = 'bfc-search-bar';
        searchBar.innerHTML =
            '<input id="bfc-search-input" type="text" placeholder="Search messages…" autocomplete="off">' +
            '<button class="bfc-sarrow" id="bfc-sp" title="Previous (Shift+Enter)">↑</button>' +
            '<button class="bfc-sarrow" id="bfc-sn" title="Next (Enter)">↓</button>' +
            '<span id="bfc-search-count"></span>' +
            '<button class="bfc-sarrow" id="bfc-sx" title="Close">✕</button>';
        container.appendChild(searchBar);
        searchInput = searchBar.querySelector('#bfc-search-input');
        searchInput.addEventListener('input', execSearch);
        searchInput.addEventListener('keydown', e => {
            if (e.key === 'Enter') { e.shiftKey ? moveSearch(-1) : moveSearch(1); }
            if (e.key === 'Escape') toggleSearch(false);
        });
        searchBar.querySelector('#bfc-sp').addEventListener('click', () => moveSearch(-1));
        searchBar.querySelector('#bfc-sn').addEventListener('click', () => moveSearch(1));
        searchBar.querySelector('#bfc-sx').addEventListener('click', () => toggleSearch(false));
    }

    function toggleSearch(force) {
        if (!searchBar) return;
        const on = (force !== undefined) ? force : !searchBar.classList.contains('bfc-active');
        searchBar.classList.toggle('bfc-active', on);
        if (on) { searchInput && searchInput.focus(); execSearch(); }
        else clearSearch(true);
    }

    function execSearch() {
        clearSearch(false);
        const term = searchInput ? searchInput.value.trim().toLowerCase() : '';
        if (!term) { updateSCount(); return; }
        searchHits = [];
        processedMsgs.forEach(({ el, bodyText, fullText }) => {
            if (!el.isConnected) return;
            if (bodyText.includes(term) || fullText.includes(term)) {
                el.classList.add('bfc-s-match'); searchHits.push(el);
            }
        });
        if (searchHits.length) { searchCursor = 0; activateHit(0); }
        updateSCount();
    }

    function moveSearch(d) {
        if (!searchHits.length) return;
        searchHits[searchCursor].classList.remove('bfc-s-active');
        searchCursor = (searchCursor + d + searchHits.length) % searchHits.length;
        activateHit(searchCursor); updateSCount();
    }

    function activateHit(i) {
        searchHits[i].classList.add('bfc-s-active');
        searchHits[i].scrollIntoView({ behavior: 'smooth', block: 'center' });
    }

    function clearSearch(inp) {
        document.querySelectorAll('.bfc-s-match,.bfc-s-active').forEach(el => el.classList.remove('bfc-s-match', 'bfc-s-active'));
        searchHits = []; searchCursor = 0;
        if (inp && searchInput) searchInput.value = '';
        updateSCount();
    }

    function updateSCount() {
        const el = document.getElementById('bfc-search-count');
        if (!el) return;
        el.textContent = searchHits.length ? `${searchCursor + 1}/${searchHits.length}` : (searchInput && searchInput.value ? '0' : '');
    }

    document.addEventListener('keydown', e => {
        if (e.ctrlKey && e.key === 'f' && chatBoxEl) { e.preventDefault(); toggleSearch(); }
    });

    let memberPopup = null;

    function buildMemberPopup() {
        if (memberPopup) return;
        memberPopup = document.createElement('div');
        memberPopup.id = 'bfc-member-popup';
        document.body.appendChild(memberPopup);
        document.addEventListener('click', e => {
            if (memberPopup && !memberPopup.contains(e.target) && !e.target.closest('.bfc-tb-btn'))
                memberPopup.classList.remove('bfc-open');
        });
    }

    function toggleMemberPopup(anchor) {
        if (!memberPopup) buildMemberPopup();
        const open = !memberPopup.classList.contains('bfc-open');
        memberPopup.classList.toggle('bfc-open', open);
        if (open) {
            const r = anchor.getBoundingClientRect();
            let leftPos = r.left;
            const popupWidth = 270;
            if (leftPos + popupWidth > window.innerWidth - 10) {
                leftPos = window.innerWidth - popupWidth - 10;
            }
            memberPopup.style.left = Math.max(4, leftPos) + 'px';
            memberPopup.style.top  = Math.max(4, r.top - 10) + 'px';
            updateMemberPopup();
            requestAnimationFrame(() => {
                const h = memberPopup.offsetHeight;
                memberPopup.style.top = Math.max(4, r.top - h - 6) + 'px';
            });
        }
    }

    function updateMemberPopup() {
        if (!memberPopup || !memberPopup.classList.contains('bfc-open')) return;
        const entries = Object.values(memberCache).sort((a, b) => {
            const rank = { online: 0, idle: 1, offline: 2 };
            return (rank[a.status] - rank[b.status]) || a.name.localeCompare(b.name);
        });
        if (!entries.length) { memberPopup.innerHTML = '<div class="bfc-mp-hdr" style="border:none">No Data — Check API Key</div>'; return; }
        const on  = entries.filter(e => e.status === 'online').length;
        const idl = entries.filter(e => e.status === 'idle').length;
        const off = entries.filter(e => e.status === 'offline').length;
        memberPopup.innerHTML =
            `<div class="bfc-mp-hdr"><span class="bfc-col-on">● ${on} Online</span><span class="bfc-col-idle">● ${idl} Idle</span><span class="bfc-col-off">● ${off} Offline</span></div>` +
            entries.map(m => {
                const stateIcon = CFG.showTravelIcons ? (STATE_ICONS[m.state] || '') : '';
                const rankIcon  = CFG.showRankIcons   ? getRankIcon(m.position, m.name) : '';
                const stateTip  = stateIcon ? esc(m.stateDesc || capitalize(m.state)) : '';
                const rankTip   = getRankTitle(m.position, m.name);
                return `<div class="bfc-mp-item">
                    <span class="bfc-dot" style="background:${dotColor(m.status)};box-shadow:${m.status!=='offline'?`0 0 4px ${dotColor(m.status)}`:'none'}"></span>
                    ${rankIcon  ? `<span class="bfc-mp-rank" title="${esc(rankTip)}">${rankIcon}</span>` : ''}
                    ${stateIcon ? `<span class="bfc-mp-state" title="${stateTip}">${stateIcon}</span>` : ''}
                    <a class="bfc-mp-name" href="https://www.torn.com/profiles.php?XID=${m.id}" target="_blank" rel="noopener noreferrer" title="${esc(m.name)}">${esc(m.name)}</a>
                    <span class="bfc-mp-time">${m.lastSeen ? timeAgo(m.lastSeen) : ''}</span>
                </div>`;
            }).join('');
    }

    function getMsgTimestamp(msgEl) {
        if (msgEl.dataset.bfcTime) return msgEl.dataset.bfcTime;
        const label = readMsgTimestamp(msgEl);
        msgEl.dataset.bfcTime = label;
        return label;
    }

    function readMsgTimestamp(msgEl) {
        let foundTs = null, strTime = null;
        try {
            const elements = [msgEl, ...msgEl.querySelectorAll('*')];
            for (let el of elements) {
                let node = fiberOf(el);
                if (!node) continue;
                for (let i = 0; i < 4; i++) {
                    if (!node) break;
                    const props = node.memoizedProps || node.pendingProps;
                    if (props) {
                        if (props.message && typeof props.message.time === 'number')      { foundTs = props.message.time; break; }
                        if (typeof props.time === 'number' && props.time > 1600000000)    { foundTs = props.time; break; }
                        if (props.message && typeof props.message.timestamp === 'number') { foundTs = props.message.timestamp; break; }
                        if (typeof props.timestamp === 'number' && props.timestamp > 1e9) { foundTs = props.timestamp; break; }
                        const tooltips = [props.title, props.tooltip, props.text, props.label];
                        for (let t of tooltips) {
                            if (typeof t === 'string' && t.includes(':')) {
                                const m = t.match(/\b(\d{1,2}):(\d{2})(?::\d{2})?\b/);
                                if (m) { strTime = pad2(m[1]) + ':' + pad2(m[2]); break; }
                            }
                        }
                    }
                    if (foundTs || strTime) break;
                    node = node.return;
                }
                if (foundTs || strTime) break;
            }
        } catch {}
        if (foundTs) {
            const d = new Date(foundTs < 1e12 ? foundTs * 1000 : foundTs);
            return pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes());
        }
        if (strTime) return strTime;
        const timeSelectors = ['[class*="time__"]', '[class*="timestamp__"]', '[class*="timeAgo"]', 'time'];
        for (const sel of timeSelectors) {
            const el = msgEl.querySelector(sel);
            if (el) {
                const m = el.textContent.trim().match(/\b(\d{1,2}):(\d{2})\b/);
                if (m) return pad2(m[1]) + ':' + pad2(m[2]);
            }
        }
        return pad2(new Date().getUTCHours()) + ':' + pad2(new Date().getUTCMinutes());
    }

    function pad2(n) { return String(n).padStart(2, '0'); }

    let killerStyle = document.getElementById('bfc-tooltip-killer');
    if (!killerStyle) {
        killerStyle = document.createElement('style');
        killerStyle.id = 'bfc-tooltip-killer';
        (document.head || document.documentElement).appendChild(killerStyle);
    }

    const killedTooltipIds = new Set();
    const keptTooltipIds = new Set();

    // Torn's message tooltip used to be timestamp-only (BFC shows its own); since the reactions
    // update it can hold the reaction bar, so only hide tooltips that contain nothing but a time.
    function isTimestampOnlyTooltip(tt) {
        if (tt.querySelector('button, [role="button"], [role="menuitem"], img, svg, input, a')) return false;
        const text = (tt.textContent || '').trim();
        return text.length <= 40 && /\d{1,2}:\d{2}/.test(text) && !EMOJI_RX.test(text);
    }

    function hideTornTooltip(el, attempt) {
        const tId = el.getAttribute('aria-describedby');
        if (!tId || killedTooltipIds.has(tId) || keptTooltipIds.has(tId)) return;
        const tt = document.getElementById(tId);
        if (!tt || !tt.childElementCount && !tt.textContent.trim()) {
            if ((attempt || 0) < 5) setTimeout(() => hideTornTooltip(el, (attempt || 0) + 1), 60);
            return;
        }
        if (!isTimestampOnlyTooltip(tt)) {
            keptTooltipIds.add(tId);
            el.dataset.ttKept = tId;
            return;
        }
        killedTooltipIds.add(tId);
        el.dataset.ttHidden = tId;
        try {
            killerStyle.sheet.insertRule(`[id="${CSS.escape(tId)}"] { display: none !important; opacity: 0 !important; visibility: hidden !important; pointer-events: none !important; }`, killerStyle.sheet.cssRules.length);
        } catch(e) {}
    }

    function isOwnMessage(msgEl, lcName) {
        if (CFG.username && lcName === CFG.username.toLowerCase()) return true;
        const data = messageData(msgEl);
        if (data && typeof data.self === 'boolean') return data.self;
        const box = msgEl.matches('[class*="box__"]') ? msgEl : msgEl.querySelector('[class*="box__"]');
        const cls = box ? (box.getAttribute('class') || '') : '';
        return cls.includes('local') || cls.includes('right');
    }

    // Adds (or re-adds after a React re-render) the icons, timestamp and copy button.
    function decorateMsg(msgEl) {
        if (!msgEl.querySelector('.bfc-icons-wrapper')) {
            const nameEl = findNameEl(msgEl);
            if (nameEl) {
                const lcName = nameEl.textContent.trim().replace(/[:\s]+$/, '').toLowerCase();
                if (!isOwnMessage(msgEl, lcName)) {
                    msgEl.dataset.bfcInd = '';
                    injectIndicators(msgEl, lcName);
                }
            }
        }
        if (CFG.showTimestamps) injectTs(msgEl);
        injectCopy(msgEl);
        injectQuickReact(msgEl);
        if (msgEl.dataset.bfcMentioned === '1' && !msgEl.classList.contains('bfc-mentioned')) {
            msgEl.classList.add('bfc-mentioned');
        }
    }

    // ===== Images: inline previews + upload =====
    // Paste a shared ImgBB API key here once and nobody has to enter one in settings.
    const DEFAULT_IMGBB_KEY = '';
    const imgbbKey = () => (CFG.imgbbKey || DEFAULT_IMGBB_KEY || '').trim();
    const IMG_EXT_RE = /\.(?:png|jpe?g|gif|webp)(?:[?#].*)?$/i;
    const IMG_HOSTS = ['i.imgur.com', 'i.ibb.co', 'iili.io', 'i.postimg.cc', 'cdn.discordapp.com', 'media.discordapp.net', 'images.weserv.nl', 'static.klipy.com'];
    const IMG_URL_RE = /https?:\/\/[^\s<>"']+/gi;
    const IMG_MAX_PER_MSG = 3;

    function imageUrlAllowed(u) {
        let url;
        try { url = new URL(u); } catch (_) { return false; }
        if (url.protocol !== 'https:') return false;
        const host = url.hostname.toLowerCase();
        const isKlipy = host === 'klipy.com' || host.endsWith('.klipy.com');
        const known = IMG_HOSTS.includes(host) || isKlipy || host === 'torn.com' || host.endsWith('.torn.com');
        if (!known && !CFG.imageAnyHost) return false;
        return IMG_EXT_RE.test(url.pathname + url.search) || (known && (host === 'i.imgur.com' || isKlipy));
    }

    const VIDEO_EXT_RE = /\.(?:mp4|webm)(?:[?#].*)?$/i;
    function isVideoUrl(u) { try { return VIDEO_EXT_RE.test(new URL(u).pathname); } catch (_) { return false; } }

    function openLightbox(src, video) {
        const ov = document.createElement('div');
        ov.className = 'bfc-lightbox';
        let img;
        if (video) {
            img = document.createElement('video');
            img.muted = true; img.loop = true; img.autoplay = true; img.playsInline = true;
            img.setAttribute('playsinline', '');
        } else img = document.createElement('img');
        img.src = src;
        ov.appendChild(img);
        ov.addEventListener('click', () => ov.remove());
        document.body.appendChild(ov);
    }

    const failedImgs = new Set();
    // Remember why the page refused an image (Content-Security-Policy), so we can tell the user.
    let lastCspBlock = '';
    document.addEventListener('securitypolicyviolation', e => {
        if (/img/i.test(e.effectiveDirective || e.violatedDirective || '')) {
            lastCspBlock = `blocked by Torn page policy (${e.effectiveDirective || e.violatedDirective}): ${e.blockedURI}`;
        }
    });
    const imgDataCache = new Map();

    // ── Animated media manager ────────────────────────────────────────────────
    // Many animated GIFs/videos playing at once is what lags (and can crash) the page, so
    // GIFs only animate while they're in view. Out of view, GIFs are swapped for a still frame
    // (tap to open) and videos are paused; they resume automatically when scrolled back into view.
    // Offscreen GIFs aren't even downloaded until near the view.
    const mediaItems = new Set();
    const mediaByNode = new WeakMap();
    let mediaIO = null, mediaRaf = 0, mediaTimer = 0;

    function mediaObserver() {
        if (mediaIO || typeof IntersectionObserver !== 'function') return mediaIO;
        mediaIO = new IntersectionObserver(entries => {
            entries.forEach(en => {
                const it = mediaByNode.get(en.target);
                if (it) it.visible = en.isIntersecting;
            });
            scheduleMediaUpdate();
        }, { rootMargin: '0px' });
        return mediaIO;
    }

    function mediaSetNode(it, node) {
        const io = mediaObserver();
        if (io) { try { io.unobserve(it.node); } catch (_) {} }
        it.node = node;
        mediaByNode.set(node, it);
        if (io) io.observe(node); else it.visible = true;
    }

    function mediaRegister(node, kind, url, img) {
        const it = { node, kind, url, img: img || null, visible: !mediaObserver(), loaded: kind === 'video', frozen: false };
        mediaItems.add(it);
        mediaByNode.set(node, it);
        const io = mediaObserver();
        if (io) io.observe(node);
        return it;
    }

    function scheduleMediaUpdate() {
        if (mediaRaf || mediaTimer) return;
        mediaTimer = setTimeout(() => {
            mediaTimer = 0;
            mediaRaf = requestAnimationFrame(() => { mediaRaf = 0; updateMedia(); });
        }, 120);
    }

    function freezeGif(it) {
        const img = it.img;
        if (!img || it.frozen || !img.isConnected || !img.naturalWidth) return;
        const rect = img.getBoundingClientRect();
        const dw = Math.max(1, Math.round(rect.width || img.naturalWidth));
        const dh = Math.max(1, Math.round(rect.height || img.naturalHeight));
        const scale = Math.min(1, 400 / Math.max(dw, dh));
        const c = document.createElement('canvas');
        c.width = Math.max(1, Math.round(dw * scale));
        c.height = Math.max(1, Math.round(dh * scale));
        try {
            const ctx = c.getContext('2d');
            ctx.drawImage(img, 0, 0, c.width, c.height);
            // small play badge so it's obvious it's a paused GIF
            const r = Math.max(10, Math.min(c.width, c.height) * 0.14);
            ctx.fillStyle = 'rgba(0,0,0,.55)';
            ctx.beginPath(); ctx.arc(c.width / 2, c.height / 2, r, 0, Math.PI * 2); ctx.fill();
            ctx.fillStyle = '#fff';
            ctx.beginPath();
            ctx.moveTo(c.width / 2 - r * 0.3, c.height / 2 - r * 0.5);
            ctx.lineTo(c.width / 2 + r * 0.55, c.height / 2);
            ctx.lineTo(c.width / 2 - r * 0.3, c.height / 2 + r * 0.5);
            ctx.closePath(); ctx.fill();
        } catch (_) { return; }
        c.className = 'bfc-img bfc-frozen';
        c.style.width = dw + 'px';
        c.style.height = dh + 'px';
        c.title = 'Paused GIF — tap to view';
        c.addEventListener('click', e => { e.stopPropagation(); openLightbox(it.url); });
        img.replaceWith(c);
        it.frozen = true;
        mediaSetNode(it, c);
    }

    function unfreezeGif(it) {
        if (!it.frozen || !it.img) return;
        const c = it.node;
        it.frozen = false;
        if (c && c.isConnected) c.replaceWith(it.img);
        mediaSetNode(it, it.img);
    }

    function updateMedia() {
        const hidden = document.hidden;
        for (const it of Array.from(mediaItems)) {
            if (!it.node.isConnected) {
                if (mediaIO) { try { mediaIO.unobserve(it.node); } catch (_) {} }
                mediaItems.delete(it);
            }
        }
        // In view = play, out of view = pause/freeze.
        const allowed = new Set(Array.from(mediaItems).filter(it => it.visible && it.loaded && !hidden));
        mediaItems.forEach(it => {
            const play = allowed.has(it);
            if (it.kind === 'video') {
                if (play) { if (it.node.paused) it.node.play().catch(() => {}); }
                else if (!it.node.paused) it.node.pause();
            } else if (play) {
                unfreezeGif(it);
            } else if (it.loaded) {
                freezeGif(it);
            }
        });
    }

    document.addEventListener('visibilitychange', scheduleMediaUpdate);

    function renderImages(msgEl) {
        if (!CFG.imagePreviews) return;
        const bodyEl = findBodyEl(msgEl) || msgEl;
        const text = messageText(bodyEl, msgEl, true) + ' ' +
            Array.from(bodyEl.querySelectorAll('a[href]')).map(a => a.href).join(' ');
        const urls = [];
        (text.match(IMG_URL_RE) || []).forEach(u => {
            u = u.replace(/[),.;!?]+$/, '');
            if (!urls.includes(u) && !failedImgs.has(u) && imageUrlAllowed(u)) urls.push(u);
        });
        const sig = urls.slice(0, IMG_MAX_PER_MSG).join('|');
        const old = msgEl.querySelector(':scope > .bfc-img-wrap');
        if (!sig) { if (old) old.remove(); return; }
        if (old && old.dataset.sig === sig) return;
        if (old) old.remove();
        const wrap = document.createElement('div');
        wrap.className = 'bfc-img-wrap';
        wrap.dataset.sig = sig;
        urls.slice(0, IMG_MAX_PER_MSG).forEach(u => {
            if (isVideoUrl(u)) {
                // Klipy serves some GIFs as looping MP4s: show them as a muted autoplay video.
                const v = document.createElement('video');
                v.className = 'bfc-img';
                v.muted = true; v.loop = true; v.autoplay = false; v.playsInline = true;
                v.setAttribute('playsinline', ''); v.setAttribute('muted', '');
                v.preload = 'metadata';          // playback is started/stopped by the media manager
                mediaRegister(v, 'video', u);
                const vGiveUp = () => {
                    failedImgs.add(u);
                    updatePill('Video not shown: ' + (lastCspBlock || 'failed to load ' + (() => { try { return new URL(u).hostname; } catch (_) { return 'video'; } })()), true);
                    v.remove();
                    if (!wrap.querySelector('img, video')) wrap.remove();
                };
                let triedBlob = false;
                v.addEventListener('error', () => {
                    if (triedBlob || typeof GM_xmlhttpRequest !== 'function') { vGiveUp(); return; }
                    triedBlob = true;
                    GM_xmlhttpRequest({
                        method: 'GET', url: u, responseType: 'blob', timeout: 30000,
                        onload: r => {
                            const blob = r.response;
                            if (!(blob instanceof Blob) || !blob.size) { vGiveUp(); return; }
                            v.src = URL.createObjectURL(new Blob([blob], { type: 'video/mp4' }));
                            scheduleMediaUpdate();
                        },
                        onerror: vGiveUp, ontimeout: vGiveUp,
                    });
                });
                v.addEventListener('click', e => { e.stopPropagation(); openLightbox(u, true); });
                if (autoScrollOn && msgListEl) v.addEventListener('loadeddata', () => { msgListEl.scrollTop = msgListEl.scrollHeight; }, { once: true });
                v.src = u;
                wrap.appendChild(v);
                scheduleMediaUpdate();
                return;
            }
            const img = document.createElement('img');
            img.className = 'bfc-img';
            img.alt = '';
            img.decoding = 'async';
            img.loading = 'lazy';             // offscreen images aren't fetched until near the view
            let animItem = null;
            try {
                const pu = new URL(u);
                if (/\.(?:gif|webp)$/i.test(pu.pathname) || /(^|\.)klipy\.com$/i.test(pu.hostname)) {
                    animItem = mediaRegister(img, 'gif', u, img);
                    img.addEventListener('load', () => { animItem.loaded = true; scheduleMediaUpdate(); });
                }
            } catch (_) {}
            const giveUp = () => {
                failedImgs.add(u);               // never retry: this is what stopped the blinking
                updatePill('Image not shown: ' + (lastCspBlock || 'failed to load ' + (() => { try { return new URL(u).hostname; } catch (_) { return 'image'; } })()), true);
                img.remove();
                if (!wrap.querySelector('img, video')) wrap.remove();
            };
            let triedData = false;
            img.addEventListener('error', () => {
                // The page may block this host for <img>; fetch it through the userscript and show it as a data URL.
                if (triedData || typeof GM_xmlhttpRequest !== 'function') { giveUp(); return; }
                triedData = true;
                GM_xmlhttpRequest({
                    method: 'GET', url: u, responseType: 'blob', timeout: 20000,
                    onload: r => {
                        const blob = r.response;
                        if (!(blob instanceof Blob) || !blob.size) { giveUp(); return; }
                        const fr = new FileReader();
                        fr.onload = () => { imgDataCache.set(u, fr.result); img.src = fr.result; };
                        fr.onerror = giveUp;
                        fr.readAsDataURL(blob);
                    },
                    onerror: giveUp, ontimeout: giveUp,
                });
            });
            img.src = imgDataCache.get(u) || u;
            img.addEventListener('click', e => { e.stopPropagation(); openLightbox(u); });
            wrap.appendChild(img);
        });
        msgEl.appendChild(wrap);
        if (autoScrollOn && msgListEl) {
            wrap.querySelectorAll('img').forEach(i => i.addEventListener('load', () => { msgListEl.scrollTop = msgListEl.scrollHeight; }, { once: true }));
        }
    }

    function fileToResizedBase64(file, maxDim, quality) {
        return new Promise((resolve, reject) => {
            const url = URL.createObjectURL(file);
            const im = new Image();
            im.onload = () => {
                const scale = Math.min(1, maxDim / Math.max(im.width, im.height));
                const c = document.createElement('canvas');
                c.width = Math.max(1, Math.round(im.width * scale));
                c.height = Math.max(1, Math.round(im.height * scale));
                c.getContext('2d').drawImage(im, 0, 0, c.width, c.height);
                URL.revokeObjectURL(url);
                resolve(c.toDataURL('image/jpeg', quality || 0.8).split(',')[1]);
            };
            im.onerror = () => { URL.revokeObjectURL(url); reject(new Error('could not read image')); };
            im.src = url;
        });
    }

    // Shared POST helper: Tampermonkey, Torn PDA or plain fetch.
    async function postForm(url, data, timeoutMs) {
        const headers = { 'Content-Type': 'application/x-www-form-urlencoded' };
        if (typeof GM_xmlhttpRequest === 'function') {
            return new Promise((resolve, reject) => {
                GM_xmlhttpRequest({
                    method: 'POST', url, data, headers, timeout: timeoutMs,
                    onload: r => resolve({ status: r.status, text: r.responseText }),
                    onerror: () => reject(new Error('network error')),
                    ontimeout: () => reject(new Error('upload timed out')),
                });
            });
        }
        const timed = p => new Promise((resolve, reject) => {
            const t = setTimeout(() => reject(new Error('upload timed out')), timeoutMs);
            Promise.resolve(p).then(v => { clearTimeout(t); resolve(v); }, e => { clearTimeout(t); reject(e); });
        });
        if (typeof PDA_httpPost === 'function') {
            const r = await timed(PDA_httpPost(url, headers, data));
            return { status: Number(r.status), text: r.responseText };
        }
        const r = await timed(fetch(url, { method: 'POST', headers, body: data }));
        return { status: r.status, text: await r.text() };
    }

    const FREEIMAGE_KEY = '6d207e02198a847aa98d0a2a901485a5'; // public key published on freeimage.host/api

    async function uploadVia(host, base64) {
        const enc = encodeURIComponent(base64);
        let url, body, getLink;
        if (host === 'imgbb') {
            const key = imgbbKey();
            if (!key) throw new Error('no ImgBB key set');
            url = 'https://api.imgbb.com/1/upload?key=' + encodeURIComponent(key);
            body = 'image=' + enc;
            getLink = j => j && j.data && (j.data.url || j.data.display_url);
        } else {
            url = 'https://freeimage.host/api/1/upload';
            body = `key=${FREEIMAGE_KEY}&action=upload&format=json&source=${enc}`;
            getLink = j => j && j.image && (j.image.url || j.image.display_url);
        }
        const r = await postForm(url, body, body.length > 1500000 ? 90000 : 40000);
        let j = null; try { j = JSON.parse(r.text); } catch (_) {}
        const link = getLink(j);
        if (r.status < 200 || r.status >= 300 || !link) {
            const msg = j && (j.error && (j.error.message || j.error) || j.status_txt);
            throw new Error(`${host}: ${msg || 'HTTP ' + r.status}`);
        }
        return link;
    }

    function fileToRawBase64(file) {
        return new Promise((resolve, reject) => {
            const fr = new FileReader();
            fr.onload = () => resolve(String(fr.result).split(',')[1] || '');
            fr.onerror = () => reject(new Error('could not read file'));
            fr.readAsDataURL(file);
        });
    }

    const GIF_MAX_BYTES = 8 * 1024 * 1024;

    // Tries the chosen host first, then the other one (if usable).
    async function uploadImage(file) {
        const isGif = file.type === 'image/gif' || /\.gif$/i.test(file.name || '');
        if (isGif && file.size > GIF_MAX_BYTES) throw new Error('GIF too large (max 8 MB)');
        const pref = CFG.imageHost === 'imgbb' ? 'imgbb' : 'freeimage';
        const order = [pref, pref === 'imgbb' ? 'freeimage' : 'imgbb'].filter(h => h !== 'imgbb' || imgbbKey());
        const errors = [];
        for (let n = 0; n < order.length; n++) {
            try {
                // GIFs are sent untouched so they stay animated; other images are shrunk first.
                const b64 = isGif ? await fileToRawBase64(file)
                                  : await fileToResizedBase64(file, n === 0 ? 1280 : 800, n === 0 ? 0.8 : 0.7);
                if (n > 0) updatePill('Retrying with ' + order[n] + '…');
                return await uploadVia(order[n], b64);
            } catch (e) { errors.push(e.message); }
        }
        throw new Error(errors.join(' / '));
    }

    function pickAndUploadImage() {
        const input = document.createElement('input');
        input.type = 'file';
        input.accept = 'image/*';
        input.style.display = 'none';
        input.addEventListener('change', async () => {
            const file = input.files && input.files[0];
            input.remove();
            if (!file) return;
            try {
                updatePill('Uploading image…');
                const link = await uploadImage(file);
                if (CFG.imageAutoSend) {
                    if (sendChatMessage(link)) updatePill('Image sent ✓');
                    else updatePill('Open faction chat first', true);
                } else if (insertTextIntoChat(link)) {
                    updatePill('Image link added — press send');
                }
            } catch (e) {
                updatePill('Upload failed: ' + e.message, true);
            }
        });
        document.body.appendChild(input);
        input.click();
    }

    // ===== GIF picker (Klipy) =====
    const KLIPY_API = 'https://api.klipy.com/api/v1/';
    const KLIPY_PER_PAGE = 24;
    // Shared Klipy API key: everyone running this script uses it, so nobody has to register their own.
    // A key typed into BFC settings overrides it.
    const DEFAULT_KLIPY_KEY = 'upW8GxxHX1sWYVNmE9ayB5s4VieWGpFlO3ywLWkjAr2Fbmw3LNhvofePdqbqFgHl';
    const klipyKey = () => (CFG.klipyKey || DEFAULT_KLIPY_KEY || '').trim();
    let gifPickerEl = null;

    function klipyCustomerId() {
        if (CFG.userId) return String(CFG.userId);
        if (!CFG.klipyCid) { CFG.klipyCid = 'bfc' + Math.random().toString(36).slice(2, 12); saveCfg(CFG); }
        return CFG.klipyCid;
    }

    // GET helper: Tampermonkey, Torn PDA or plain fetch.
    async function httpGet(url, timeoutMs) {
        const headers = { Accept: 'application/json' };
        if (typeof GM_xmlhttpRequest === 'function') {
            return new Promise((resolve, reject) => {
                GM_xmlhttpRequest({
                    method: 'GET', url, headers, timeout: timeoutMs,
                    onload: r => resolve({ status: r.status, text: r.responseText }),
                    onerror: () => reject(new Error('network error')),
                    ontimeout: () => reject(new Error('request timed out')),
                });
            });
        }
        const timed = p => new Promise((resolve, reject) => {
            const t = setTimeout(() => reject(new Error('request timed out')), timeoutMs);
            Promise.resolve(p).then(v => { clearTimeout(t); resolve(v); }, e => { clearTimeout(t); reject(e); });
        });
        if (typeof PDA_httpGet === 'function') {
            const r = await timed(PDA_httpGet(url, headers));
            return { status: Number(r.status), text: r.responseText };
        }
        const r = await timed(fetch(url, { headers }));
        return { status: r.status, text: await r.text() };
    }

    function klipyItem(it) {
        const f = it && it.file;
        if (!f) return null;
        const pick = (...sizes) => {
            for (const sz of sizes) { const u = f[sz] && f[sz].gif && f[sz].gif.url; if (u) return u; }
            return (f.gif && f.gif.url) || '';
        };
        const send = pick('md', 'sm', 'hd', 'xs');
        const thumb = pick('sm', 'xs', 'md') || (f.xs && f.xs.jpg && f.xs.jpg.url) || send;
        if (!send || !/^https:\/\/([a-z0-9-]+\.)?klipy\.com\//i.test(send)) return null;
        return { id: String(it.id || it.slug || send), title: String(it.title || 'GIF'), send, thumb };
    }

    async function klipyFetch(q, page) {
        const key = klipyKey();
        const params = new URLSearchParams({ page: String(page), per_page: String(KLIPY_PER_PAGE), customer_id: klipyCustomerId(), format_filter: 'gif,jpg' });
        if (q) params.set('q', q);
        const url = KLIPY_API + encodeURIComponent(key) + '/gifs/' + (q ? 'search' : 'trending') + '?' + params.toString();
        const r = await httpGet(url, 20000);
        let j = null; try { j = JSON.parse(r.text); } catch (_) {}
        if (r.status === 401 || r.status === 403) throw new Error('Klipy rejected the API key');
        if (r.status < 200 || r.status >= 300 || !j) throw new Error('Klipy error (HTTP ' + r.status + ')');
        const d = j.data;
        const list = Array.isArray(d) ? d : (d && Array.isArray(d.data) ? d.data : []);
        const hasNext = !!(d && !Array.isArray(d) && d.has_next);
        return { items: list.map(klipyItem).filter(Boolean), hasNext };
    }

    // Loads a thumbnail; if Torn's page policy blocks it, fetches it via the userscript instead.
    function loadGifThumb(img, u) {
        let tried = false;
        img.addEventListener('error', () => {
            if (tried || typeof GM_xmlhttpRequest !== 'function') return;
            tried = true;
            GM_xmlhttpRequest({
                method: 'GET', url: u, responseType: 'blob', timeout: 20000,
                onload: r => {
                    const b = r.response;
                    if (!(b instanceof Blob) || !b.size) return;
                    const fr = new FileReader();
                    fr.onload = () => { img.src = fr.result; };
                    fr.readAsDataURL(b);
                },
            });
        });
        img.src = u;
    }

    function closeGifPicker() {
        if (gifPickerEl) { gifPickerEl.remove(); gifPickerEl = null; }
        document.removeEventListener('keydown', gifPickerKey, true);
    }
    function gifPickerKey(e) { if (e.key === 'Escape') { e.stopPropagation(); closeGifPicker(); } }

    function sendGifLink(link) {
        if (CFG.imageAutoSend) {
            if (sendChatMessage(link)) updatePill('GIF sent ✓');
            else updatePill('Open faction chat first', true);
        } else if (insertTextIntoChat(link)) {
            updatePill('GIF link added — press send');
        }
    }

    function openGifPicker() {
        if (gifPickerEl) { closeGifPicker(); return; }
        if (!klipyKey()) {
            updatePill('Add a Klipy API key in BFC settings (⚙) first', true);
            return;
        }
        const bd = document.createElement('div');
        bd.id = 'bfc-gif-bd';
        bd.innerHTML =
            '<div id="bfc-gif-pk">' +
              '<div id="bfc-gif-hd"><input id="bfc-gif-q" type="text" placeholder="Search GIFs…" autocomplete="off"><button id="bfc-gif-x" type="button" title="Close">✕</button></div>' +
              '<div id="bfc-gif-grid"></div>' +
              '<div id="bfc-gif-ft">Powered by KLIPY</div>' +
            '</div>';
        document.body.appendChild(bd);
        gifPickerEl = bd;
        document.addEventListener('keydown', gifPickerKey, true);
        bd.addEventListener('click', e => { if (e.target === bd) closeGifPicker(); });
        bd.querySelector('#bfc-gif-x').addEventListener('click', closeGifPicker);

        const qEl = bd.querySelector('#bfc-gif-q');
        const grid = bd.querySelector('#bfc-gif-grid');
        let query = '', page = 1, token = 0, timer = null;

        const note = text => {
            let m = grid.querySelector('#bfc-gif-msg');
            if (!m) { m = document.createElement('div'); m.id = 'bfc-gif-msg'; grid.appendChild(m); }
            m.textContent = text;
        };

        async function load(reset) {
            const my = ++token;
            if (reset) { page = 1; grid.textContent = ''; }
            grid.querySelector('#bfc-gif-more')?.remove();
            note('Loading…');
            try {
                const { items, hasNext } = await klipyFetch(query, page);
                if (my !== token || !gifPickerEl) return;
                grid.querySelector('#bfc-gif-msg')?.remove();
                if (!items.length && page === 1) { note('No GIFs found'); return; }
                items.forEach(g => {
                    const b = document.createElement('button');
                    b.type = 'button';
                    b.className = 'bfc-gif-it';
                    b.title = g.title;
                    const im = document.createElement('img');
                    im.alt = g.title;
                    im.loading = 'lazy';
                    loadGifThumb(im, g.thumb);
                    b.appendChild(im);
                    b.addEventListener('click', () => { closeGifPicker(); sendGifLink(g.send); });
                    grid.appendChild(b);
                });
                if (hasNext) {
                    const more = document.createElement('button');
                    more.id = 'bfc-gif-more';
                    more.type = 'button';
                    more.textContent = 'Load more';
                    more.addEventListener('click', () => { page++; load(false); });
                    grid.appendChild(more);
                }
            } catch (e) {
                if (my !== token || !gifPickerEl) return;
                note('✗ ' + e.message);
            }
        }

        qEl.addEventListener('input', () => {
            clearTimeout(timer);
            timer = setTimeout(() => { query = qEl.value.trim(); load(true); }, 400);
        });
        qEl.addEventListener('keydown', e => {
            if (e.key === 'Enter') { clearTimeout(timer); query = qEl.value.trim(); load(true); }
        });
        load(true);          // trending to start
        setTimeout(() => qEl.focus(), 50);
    }

    // Posts `text` as its own chat message. The user's half-typed draft is kept and restored.
    function sendChatMessage(text) {
        const input = chatBoxEl && chatBoxEl.querySelector('textarea');
        if (!input) return false;
        const setVal = v => {
            const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set;
            if (setter) setter.call(input, v); else input.value = v;
            input.dispatchEvent(new Event('input', { bubbles: true }));
        };
        const draft = input.value || '';
        setVal(text);
        input.focus();

        // 1) Prefer the chat's own send button (the paper-plane next to the box).
        const scope = input.closest('[class*="chat-box"], [class*="chat_box"], [class*="root"]') || chatBoxEl;
        const btns = Array.from((scope || chatBoxEl).querySelectorAll('button, [role="button"]'))
            .filter(b => !b.closest('#bfc-toolbar') && !b.closest('.bfc-msg-container') && !b.disabled);
        const labelOf = b => `${b.getAttribute('aria-label') || ''} ${b.title || ''} ${b.className || ''}`.toLowerCase();
        let sendBtn = btns.find(b => /send|submit|plane/.test(labelOf(b)));
        if (!sendBtn) {
            // fall back to the closest button that follows the textarea in the DOM
            sendBtn = btns.find(b => input.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING && b.querySelector('svg'));
        }
        let sent = false;
        if (sendBtn) { sendBtn.click(); sent = true; }
        else {
            // 2) Otherwise simulate pressing Enter.
            const opts = { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true };
            input.dispatchEvent(new KeyboardEvent('keydown', opts));
            input.dispatchEvent(new KeyboardEvent('keypress', opts));
            input.dispatchEvent(new KeyboardEvent('keyup', opts));
            sent = true;
        }
        // Restore whatever the user had typed (after the send has been processed).
        setTimeout(() => { if (!input.value || input.value === text) setVal(draft); }, 400);
        return sent;
    }


    // Returns true the first time an element is processed.
    function processMsg(msgEl) {
        if (msgEl.dataset.bfcDone) {
            assignMsgKey(msgEl);
            decorateMsg(msgEl);
            renderReactions(msgEl);
            renderImages(msgEl);
            return false;
        }
        msgEl.dataset.bfcDone = '1';
        msgEl.classList.add('bfc-msg-container');

        const nameEl = findNameEl(msgEl);
        if (nameEl) protectNode(nameEl);
        const bodyEl = findBodyEl(msgEl);
        if (bodyEl) protectNode(bodyEl);

        assignMsgKey(msgEl);
        decorateMsg(msgEl);
        hideTornTooltip(msgEl);

        const fp = getMsgFingerprint(msgEl);
        const isNew = !processedMsgFps.has(fp);
        if (isNew) rememberMsgFp(fp);
        msgEl.dataset.bfcFp = fp;
        const lcName = nameEl ? nameEl.textContent.trim().replace(/[:\s]+$/, '').toLowerCase() : '';
        msgEl.dataset.bfcOwn = isOwnMessage(msgEl, lcName) ? '1' : '0';

        const fullText = messageText(msgEl, msgEl, true);
        checkMention(msgEl, fp, isNew, fullText);
        renderReactions(msgEl);
        renderImages(msgEl);

        const bodyText = messageText(bodyEl || msgEl, msgEl, true).toLowerCase();
        processedMsgs.push({ el: msgEl, bodyText, fullText: fullText.toLowerCase() });
        return true;
    }

    function pruneProcessedMsgs() {
        if (processedMsgs.length < 400) return;
        const live = processedMsgs.filter(m => m.el.isConnected).slice(-400);
        processedMsgs.length = 0;
        processedMsgs.push(...live);
    }

    function scanMessages() {
        if (!msgListEl || !msgListEl.isConnected) return;
        let added = false;
        findMsgItems(msgListEl).forEach(el => { if (processMsg(el)) added = true; });
        pruneProcessedMsgs();
        if (added && autoScrollOn) {
            const list = msgListEl;
            requestAnimationFrame(() => { list.scrollTop = list.scrollHeight; });
        }
    }

    // One observer for the whole message list replaces the old per-message observers.
    let msgObserver = null, observedListEl = null, msgScanQueued = false;

    function queueMsgScan() {
        if (msgScanQueued) return;
        msgScanQueued = true;
        requestAnimationFrame(() => { msgScanQueued = false; scanMessages(); });
    }

    function observeMsgList(listEl) {
        if (listEl && listEl === observedListEl && msgObserver) return;
        if (msgObserver) msgObserver.disconnect();
        msgObserver = null;
        observedListEl = listEl || null;
        if (!listEl) return;
        msgObserver = new MutationObserver(mutations => {
            let childChanged = false;
            for (const mut of mutations) {
                if (mut.type === 'childList') childChanged = true;
                else if (mut.target.classList && mut.target.classList.contains('bfc-msg-container')) hideTornTooltip(mut.target);
            }
            if (childChanged) queueMsgScan();
        });
        msgObserver.observe(listEl, { childList: true, subtree: true, attributes: true, attributeFilter: ['aria-describedby'] });
    }

    function injectTs(msgEl) {
        if (msgEl.querySelector('.bfc-ts')) return;
        const body = findBodyEl(msgEl);
        if (!body) return;

        const label = getMsgTimestamp(msgEl);
        const ts = document.createElement('span');
        ts.className = 'bfc-ts'; ts.textContent = label; ts.title = 'TCT (UTC) time';

        body.insertAdjacentElement('afterbegin', ts);
    }

    function injectCopy(msgEl) {
        const wantReply = Boolean(CFG.replyButton);
        const existing = msgEl.querySelector('.bfc-cp-btn');
        if (existing) {
            if (existing.classList.contains('bfc-reply-btn') === wantReply) return;
            existing.remove();
        }
        const body = findBodyEl(msgEl);
        if (!body) return;

        const btn = document.createElement('button');
        btn.type = 'button';
        if (wantReply) {
            btn.className = 'bfc-cp-btn bfc-reply-btn'; btn.title = 'Reply to this message';
            btn.innerHTML = '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><path d="M10 9V5l-7 7 7 7v-4.1c5 0 8.5 1.6 11 5.1-1-5-4-10-11-11z"/></svg>';
            btn.addEventListener('click', e => {
                e.preventDefault();
                e.stopPropagation();
                replyToMessage(msgEl, body);
            });
            body.appendChild(btn);
            return;
        }

        btn.className = 'bfc-cp-btn'; btn.title = 'Copy message text';
        const IC = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
        const IK = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#00e676" stroke-width="2.5"><polyline points="20 6 9 17 4 12"/></svg>';
        btn.innerHTML = IC;
        btn.addEventListener('click', e => {
            e.stopPropagation();
            navigator.clipboard?.writeText(messageText(body, msgEl, true).trim()).catch(() => {});
            btn.innerHTML = IK;
            setTimeout(() => { btn.innerHTML = IC; }, 1400);
        });

        body.appendChild(btn);
    }

    const REPLY_PREFIX_RX = /^(?:\s*↪\s*@[^\s\[]+\s*\[[^\]]*\]\s*)+/u;

    // Puts "↪ @Name [HH:MM quoted text] " at the start of the chat box (replacing any earlier reply prefix).
    function replyToMessage(msgEl, body) {
        const input = chatBoxEl && chatBoxEl.querySelector('textarea');
        if (!input) { updatePill('Open faction chat first', true); return; }
        const name = (findNameEl(msgEl)?.textContent || '').trim().replace(/[:\s]+$/, '');
        if (!name) return;
        const time = msgEl.dataset.bfcTime || getMsgTimestamp(msgEl) || '';
        let quote = messageText(body, msgEl, true).replace(REPLY_PREFIX_RX, '').replace(/[\[\]]/g, '').replace(/\s+/g, ' ').trim();
        if (quote.length > 60) quote = quote.slice(0, 57).trimEnd() + '…';
        const prefix = `↪ @${name} [${[time, quote].filter(Boolean).join(' ')}] `;
        const rest = (input.value || '').replace(REPLY_PREFIX_RX, '');
        const newVal = prefix + rest;
        const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set;
        if (setter) setter.call(input, newVal); else input.value = newVal;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.focus();
        input.setSelectionRange(newVal.length, newVal.length);
    }

    let gearBtn = null;

    function applyGearVisibility() {
        if (!gearBtn) return;
        gearBtn.style.display = CFG.hideGearBtn ? 'none' : 'flex';
    }

    function findTornSettingsPanel() {
        const root = document.getElementById('chatRoot') || document.body;
        if (!root || !root.textContent.includes('General Settings')) return null;
        const candidates = root.querySelectorAll('div');
        let bestMatch = null;
        for (const el of candidates) {
            if (!el.offsetParent) continue;
            const txt = el.textContent;

            if (txt.includes('Mark all as read') && txt.includes('General Settings')) {
                if (!bestMatch || bestMatch.contains(el)) {
                    bestMatch = el;
                }
            }
        }
        return bestMatch;
    }

    let lastRestoreScanAt = 0;

    function tryInjectRestoreBtn() {
        if (!CFG.hideGearBtn) {
            const existing = document.getElementById('bfc-torn-restore-btn');
            if (existing) existing.remove();
            return;
        }
        // Scanning Torn's settings panel is expensive, so do it at most every 2s.
        const now = Date.now();
        if (now - lastRestoreScanAt < 2000) return;
        lastRestoreScanAt = now;
        const panel = findTornSettingsPanel();
        if (!panel) return;
        if (panel.querySelector('#bfc-torn-restore-btn')) return;

        const btn = document.createElement('button');
        btn.id = 'bfc-torn-restore-btn';
        btn.textContent = '⚡ Open BFC Settings';
        btn.addEventListener('click', e => {
            e.stopPropagation();
            CFG.hideGearBtn = false;
            saveCfg(CFG);
            const hideChk = document.getElementById('s-hide');
            if (hideChk) hideChk.checked = false;
            applyGearVisibility();
            const bfcPanel = document.getElementById('bfc-panel');
            if (bfcPanel) bfcPanel.classList.add('bfc-open');
            btn.remove();
        });

        panel.prepend(btn);
    }

    let chatBoxEl = null, msgListEl = null, chatScanner = null, rootObserver = null;

    function isVisible(el) {
        if (!el || !el.isConnected) return false;
        const style = getComputedStyle(el);
        return style.display !== 'none' && style.visibility !== 'hidden' && el.getClientRects().length > 0;
    }

    function isFactionChatOpen(box) {
        return Array.from(box.querySelectorAll('textarea, [contenteditable="true"]'))
            .some(composer => !composer.closest('#bfc-search-bar, #bfc-panel') && isVisible(composer));
    }

    function setChatToolsVisible(box, visible) {
        if (!box) return;
        box.querySelectorAll('#bfc-notify-bar, #bfc-toolbar, #bfc-search-bar, #bfc-mention-popup')
            .forEach(element => element.classList.toggle('bfc-chat-hidden', !visible));
        if (visible) return;
        memberPopup?.classList.remove('bfc-open');
        tagPopup?.classList.remove('bfc-open');
        mentionSuggestPopup?.classList.remove('bfc-open');
    }

    function matchesFactionLabel(text) {
        if (!text) return false;
        const t = String(text).toLowerCase();
        if (t.includes('faction')) return true;
        return [CFG.factionName, CFG.factionTag]
            .filter(label => label && String(label).length >= 2)
            .some(label => t.includes(String(label).toLowerCase()));
    }

    function findFactionChatBox() {
        const selectors = [
            '#chatRoot [id^="faction-"]',
            '#chatRoot [id*="faction"]',
            '[id*="chatRoot"] [id*="faction"]',
            '[class*="chatRoot"] [id*="faction"]',
            '[class*="chat"] [id*="faction"]'
        ];
        for (const selector of selectors) {
            const visible = Array.from(document.querySelectorAll(selector)).find(isVisible);
            if (visible) return visible;
        }

        // Torn renames the faction channel header to the faction's own name, so
        // match open chat boxes against the name/tag reported by the API.
        const boxes = Array.from(document.querySelectorAll(
            '#chatRoot [class*="chat-box"], #chatRoot [class*="chatBox"], [id*="chatRoot"] [class*="chat-box"], [class*="chatRoot"] [class*="chat-box"]'
        )).filter(isVisible);
        for (const box of boxes) {
            if (!box.querySelector('textarea, [contenteditable="true"]')) continue;
            const header = box.querySelector('[class*="header"], [class*="Header"], [class*="title"], [class*="Title"]');
            if (matchesFactionLabel(header && header.textContent)) return box;
        }

        // Torn PDA can render chat with different/generated IDs. Locate it from
        // the visible message textarea, then walk upward to the smallest useful
        // container that includes both the textarea and message content.
        const textareas = Array.from(document.querySelectorAll('textarea')).filter(isVisible);
        for (const textarea of textareas) {
            const hint = `${textarea.placeholder || ''} ${textarea.getAttribute('aria-label') || ''}`.toLowerCase();
            let node = textarea.parentElement;
            let fallback = null;
            for (let depth = 0; node && depth < 10; depth++, node = node.parentElement) {
                if (!fallback && node.querySelectorAll('textarea').length === 1) fallback = node;
                const txt = (node.textContent || '').toLowerCase();
                const idClass = `${node.id || ''} ${node.className || ''}`.toLowerCase();
                const looksChat = /chat|faction/.test(idClass) || /message|faction/.test(hint) || matchesFactionLabel(txt);
                const hasMessages = node.querySelector('[class*="box__"], [class*="message__"], [class*="chat-box-message___"], [class*="virtualItem__"], a[href*="profiles.php"]');
                if (looksChat && hasMessages) return node;
            }
            if (/message|chat|faction/.test(hint) || matchesFactionLabel(hint)) {
                if (fallback) return fallback;
            }
        }
        return null;
    }

    const SCAN_INTERVAL_MS = isMobile() ? 1000 : 1500;
    let lastAttachAt = 0, attachQueued = false;

    function attachToFactionChat() {
        if (document.hidden) return;
        lastAttachAt = Date.now();
        tryInjectRestoreBtn();
        const box = findFactionChatBox();
        if (!box) {
            setChatToolsVisible(chatBoxEl, false);
            observeMsgList(null);
            chatBoxEl = null;
            msgListEl = null;
            const pill = document.getElementById('bfc-status-pill');
            if (pill) pill.textContent = 'Open faction chat';
            return;
        }
        if (box !== chatBoxEl) {
            chatBoxEl = box;
            msgListEl = null;
            processedMsgs.length = 0;
            buildMemberPopup();
            if (CFG.apiKey && !pollTimer) startPoll();
        }
        if (!msgListEl || !msgListEl.isConnected || !chatBoxEl.contains(msgListEl)) {
            msgListEl = findMsgList(chatBoxEl);
        }

        buildNotifyBar(chatBoxEl);
        buildToolbar(chatBoxEl);
        buildSearchBar(chatBoxEl);
        setupMentionAutocomplete(chatBoxEl);
        const chatOpen = isFactionChatOpen(chatBoxEl);
        setChatToolsVisible(chatBoxEl, chatOpen);
        if (!chatOpen) { observeMsgList(null); return; }
        observeMsgList(msgListEl);
        scanMessages();
    }

    function chatToolsAttached() {
        return Boolean(chatBoxEl && chatBoxEl.isConnected && toolbar && toolbar.isConnected && chatBoxEl.contains(toolbar));
    }

    function queueAttach() {
        if (attachQueued || document.hidden) return;
        attachQueued = true;
        const wait = Math.max(150, SCAN_INTERVAL_MS - (Date.now() - lastAttachAt));
        setTimeout(() => { attachQueued = false; attachToFactionChat(); }, wait);
    }

    function runScanner() {
        if (chatScanner) clearInterval(chatScanner);
        chatScanner = setInterval(() => { if (!document.hidden) attachToFactionChat(); }, SCAN_INTERVAL_MS);
        attachToFactionChat();

        if (!rootObserver) {
            // Only used to notice the chat opening/re-rendering quickly. It never scans
            // directly; it queues one throttled attach while the toolbar is missing.
            let openCheckQueued = false;
            rootObserver = new MutationObserver(() => {
                if (attachQueued) return;
                if (!chatToolsAttached()) { queueAttach(); return; }
                // Tools are mounted but hidden: cheaply check (throttled) whether the chat was just opened.
                if (openCheckQueued || !toolbar.classList.contains('bfc-chat-hidden')) return;
                openCheckQueued = true;
                setTimeout(() => {
                    openCheckQueued = false;
                    if (chatBoxEl && chatBoxEl.isConnected && isFactionChatOpen(chatBoxEl)) attachToFactionChat();
                }, 300);
            });
            rootObserver.observe(document.body || document.documentElement, { childList: true, subtree: true });
        }
    }

    function renderOfficerSelector() {
        const list = document.getElementById('bfc-officer-list');
        if (!list) return;

        // Capture any unsaved checkbox changes before rebuilding the list.
        list.querySelectorAll('.bfc-officer-check').forEach(cb => {
            const id = String(cb.value);
            if (cb.checked) officerDraftIds.add(id);
            else officerDraftIds.delete(id);
        });

        const scrollTop = list.scrollTop;
        const members = Object.values(memberCache).sort((a, b) => {
            const order = { online: 0, idle: 1, offline: 2 };
            return ((order[a.status] ?? 2) - (order[b.status] ?? 2)) || a.name.localeCompare(b.name);
        });
        if (!members.length) {
            list.innerHTML = '<div style="padding:8px;color:#6e7681;font-size:11px">Enter a valid API key and wait for the faction list to load.</div>';
            return;
        }
        list.innerHTML = members.map(m => `
            <label class="bfc-officer-item">
                <input type="checkbox" class="bfc-officer-check" value="${esc(m.id)}"${officerDraftIds.has(String(m.id)) ? ' checked' : ''}>
                <span class="bfc-officer-status" style="background:${dotColor(m.status)};box-shadow:${m.status !== 'offline' ? `0 0 4px ${dotColor(m.status)}` : 'none'}"></span>
                <span>${esc(m.name)}</span>
                <span class="bfc-officer-pos">${esc(m.position || 'Member')}</span>
            </label>`).join('');

        list.scrollTop = scrollTop;
    }

    function buildSettingsPanel() {
        gearBtn = document.createElement('button');
        gearBtn.id = 'bfc-gear-btn';
        gearBtn.innerHTML = '⚙️';
        gearBtn.title = 'Better Faction Chat Settings';
        document.body.appendChild(gearBtn);

        const panel = document.createElement('div');
        panel.id = 'bfc-panel';
        panel.innerHTML = `
            <div id="bfc-ph">
                <h3>⚡ Better Faction Chat</h3>
                <a href="https://www.torn.com/profiles.php?XID=4141121" target="_blank" rel="noopener" id="bfc-support-btn" title="Send a tip in Torn!">💖 Support</a>
                <span id="bfc-pver">v${BFC_VERSION}</span><button id="bfc-panel-close" type="button" aria-label="Close settings" style="background:transparent;border:0;color:#8b949e;font-size:20px;cursor:pointer;padding:0 2px">×</button>
            </div>
            <div id="bfc-pb">
                <div class="bfc-mention-note" style="margin-top:0">${isMobile() ? "📱 Mobile mode active" : "🖥 Desktop mode active"}${CFG.uiMode === 'auto' ? ' (auto-detected)' : ' (forced)'}</div>
                <div class="bfc-fld">
                    <label class="bfc-lbl">Interface mode</label>
                    <select class="bfc-inp" id="s-uimode">
                        <option value="auto"${CFG.uiMode==='auto'?' selected':''}>Auto (detect device)</option>
                        <option value="mobile"${CFG.uiMode==='mobile'?' selected':''}>Mobile (touch layout)</option>
                        <option value="desktop"${CFG.uiMode==='desktop'?' selected':''}>Desktop (mouse layout)</option>
                    </select>
                </div>
                <span class="bfc-slbl">API Connection</span>
                <div class="bfc-fld">
                    <label class="bfc-lbl">Torn API Key (Limited Access)</label>
                    <input class="bfc-inp" type="password" id="s-key" placeholder="Paste your API key here…" value="${esc(CFG.apiKey)}">
                </div>
                <div class="bfc-user-row">
                    <span class="label">Detected username:</span>
                    <span class="val" id="bfc-disp-user">${esc(CFG.username) || '—'}</span>
                </div>
                <button id="bfc-test-btn">🔑 Test Key &amp; Auto-detect Username</button>

                <hr class="bfc-div">
                <span class="bfc-slbl">Status Polling</span>
                <div class="bfc-row">
                    <span>Refresh interval (seconds, min 30)</span>
                    <input class="bfc-inp-num" type="number" id="s-ref" min="30" max="600" step="10" value="${CFG.refreshInterval}">
                </div>

                <hr class="bfc-div">
                <span class="bfc-slbl">@Mention System</span>
                <div class="bfc-row">
                    <span>🔔 Enable @mention detection</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-men"${CFG.mentionEnabled?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <p class="bfc-mention-note">Only detects mentions while faction chat is open. Deduplication prevents re-triggers on scroll or chat reopen.</p>

                <hr class="bfc-div">
                <span class="bfc-slbl">Reactions</span>
                <div class="bfc-row">
                    <span>💬 Show &amp; sync reactions</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-rxon"${CFG.reactionsEnabled?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <div class="bfc-row">
                    <span>😀 Quick-react buttons on messages</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-qr"${CFG.quickReactEnabled?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <div class="bfc-fld">
                    <label class="bfc-lbl">Quick-react emoji (space separated, max 6)</label>
                    <input class="bfc-inp" type="text" id="s-qre" value="${esc(CFG.quickReactions.join(' '))}">
                </div>
                <div class="bfc-row">
                    <span>🔔 Notify when someone reacts to my message</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-rxn"${CFG.reactionNotify?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <hr class="bfc-div">
                <span class="bfc-slbl">Images</span>
                <div class="bfc-row">
                    <span>🖼 Show image previews in chat</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-imgon"${CFG.imagePreviews?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <div class="bfc-row">
                    <span>📤 Auto-send image after upload</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-imgsend"${CFG.imageAutoSend?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <div class="bfc-row">
                    <span>🌐 Allow images from any website</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-imgany"${CFG.imageAnyHost?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <p class="bfc-mention-note">Off = only FreeImage.host, ImgBB, Imgur, PostImages, Klipy, Discord and Torn images load. Any-site lets the poster see your IP address.</p>
                <div class="bfc-fld">
                    <label class="bfc-lbl">Upload host for the 📷 button</label>
                    <select class="bfc-inp" id="s-imghost">
                        <option value="freeimage"${CFG.imageHost!=='imgbb'?' selected':''}>FreeImage.host (no key needed)</option>
                        <option value="imgbb"${CFG.imageHost==='imgbb'?' selected':''}>ImgBB (needs API key)</option>
                    </select>
                </div>
                <div class="bfc-fld">
                    <label class="bfc-lbl">ImgBB API key (optional, only for ImgBB)</label>
                    <input class="bfc-inp" type="text" id="s-imgur" placeholder="free key from api.imgbb.com" value="${esc(CFG.imgbbKey || '')}">
                </div>
                <div class="bfc-fld">
                    <label class="bfc-lbl">Klipy API key (optional — a shared key is built in)</label>
                    <input class="bfc-inp" type="text" id="s-klipy" placeholder="leave blank to use the built-in key" value="${esc(CFG.klipyKey || '')}">
                </div>
                <div class="bfc-fld">
                    <label class="bfc-lbl">Reaction server URL (blank = auto-detect Torn-Intel)</label>
                    <input class="bfc-inp" type="text" id="s-rxurl" placeholder="auto" value="${esc(CFG.reactionServer || '')}">
                </div>
                <button type="button" class="bfc-tb-btn" id="bfc-rx-test" style="width:100%;margin-top:4px;">🔌 Test reaction server</button>
                <p class="bfc-mention-note" id="bfc-rx-status">Torn chat has no reactions of its own, so BFC syncs them through the Torn-Intel server. Only members running BFC see them. ${isMobile() ? 'Double-tap a message to show its quick-react bar' : 'Hover a message to show its quick-react bar'}; click a reaction chip to add/remove yours, and ${isMobile() ? 'long-press' : 'hover'} it to see who reacted.</p>

                <hr class="bfc-div">
                <span class="bfc-slbl">Officer Group</span>
                <p class="bfc-mention-note">Choose which faction members are included when you use <strong>@officers</strong>. Leaders remain based on Torn faction positions.</p>
                <div id="bfc-officer-list"><div style="padding:8px;color:#6e7681;font-size:11px">Loading faction members…</div></div>

                <hr class="bfc-div">
                <span class="bfc-slbl">Display</span>
                <div class="bfc-row">
                    <span>⏱ Show message timestamps (TCT)</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-ts"${CFG.showTimestamps?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <div class="bfc-row">
                    <span>✈️ Show travel &amp; state icons</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-travel"${CFG.showTravelIcons?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <div class="bfc-row">
                    <span>⚔️ Show faction rank icons</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-rank"${CFG.showRankIcons?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <div class="bfc-row">
                    <span>⏬ Auto-scroll to newest message</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-asc"${CFG.autoScroll?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <div class="bfc-row">
                    <span>↪ Reply button (replaces copy button)</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-reply"${CFG.replyButton?' checked':''}><span class="bfc-swt"></span></label>
                </div>

                <hr class="bfc-div">
                <span class="bfc-slbl">Interface</span>
                <div class="bfc-row">
                    <span>🙈 Hide this settings button</span>
                    <label class="bfc-sw"><input type="checkbox" id="s-hide"${CFG.hideGearBtn?' checked':''}><span class="bfc-swt"></span></label>
                </div>
                <p class="bfc-mention-note">When hidden, an "Open BFC Settings" button appears inside Torn's own chat settings panel (⚙ icon at the bottom of the chat).</p>

                <hr class="bfc-div">
                <span class="bfc-slbl">Status &amp; UI Colors</span>
                <div class="bfc-color-row"><span>🟢 Online</span><input type="color" id="s-con" value="${CFG.statusColors.online}"></div>
                <div class="bfc-color-row"><span>🟡 Idle</span><input type="color" id="s-cid" value="${CFG.statusColors.idle}"></div>
                <div class="bfc-color-row"><span>⚫ Offline</span><input type="color" id="s-cof" value="${CFG.statusColors.offline}"></div>
                <div class="bfc-color-row"><span>🔴 @Mention highlight</span><input type="color" id="s-cme" value="${CFG.mentionColor}"></div>
                <div class="bfc-color-row"><span>🔵 Accent / UI</span><input type="color" id="s-cac" value="${CFG.accentColor}"></div>

                <hr class="bfc-div">
                <button id="bfc-save-btn">💾 Save Settings</button>
                <div id="bfc-status-msg"></div>
            </div>
            <div id="bfc-credit">
                Developed by
                <a href="https://www.torn.com/profiles.php?XID=4141121" target="_blank" rel="noopener">sercann [4141121]</a>
            </div>
        `;
        document.body.appendChild(panel);

        applyGearVisibility();
        renderOfficerSelector();

        const officerList = document.getElementById('bfc-officer-list');
        officerList.addEventListener('change', e => {
            const cb = e.target.closest('.bfc-officer-check');
            if (!cb) return;
            const id = String(cb.value);
            if (cb.checked) officerDraftIds.add(id);
            else officerDraftIds.delete(id);
        });

        gearBtn.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); panel.classList.toggle('bfc-open'); });
        panel.addEventListener('click', e => e.stopPropagation());
        document.getElementById('bfc-panel-close').addEventListener('click', () => panel.classList.remove('bfc-open'));
        document.addEventListener('click', e => { if (!panel.contains(e.target) && e.target !== gearBtn) panel.classList.remove('bfc-open'); });

        document.getElementById('bfc-test-btn').addEventListener('click', async () => {
            const key = document.getElementById('s-key').value.trim();
            const btn = document.getElementById('bfc-test-btn');
            btn.textContent = '⏳ Testing…';
            try {
                const d = await fetchUserBasic(key);
                if (!d) throw new Error(lastApiError || 'Invalid key or no access');
                const keyChanged = CFG.apiKey !== key;
                CFG.apiKey = key;
                CFG.username = d.name;
                CFG.userId = String(d.id ?? d.player_id ?? CFG.userId ?? '');
                document.getElementById('bfc-disp-user').textContent = d.name;
                saveCfg(CFG);
                if (keyChanged) startPoll();
                setMsg(`✓ Connected as: ${d.name}`, true);
                btn.textContent = '✓ Key valid';
            } catch(e) {
                setMsg(`✗ ${e.message}`, false);
                btn.textContent = '🔑 Test Key & Auto-detect Username';
            }
        });

        document.getElementById('bfc-rx-test').addEventListener('click', async e => {
            const b = e.currentTarget;
            const status = document.getElementById('bfc-rx-status');
            b.textContent = '⏳ Testing…';
            try {
                const base = await rxResolveBase(true, document.getElementById('s-rxurl').value);
                rx.failures = 0;
                rx.retryAt = 0;
                status.textContent = `✓ Reaction server reachable: ${base}`;
                status.style.color = '#00e676';
            } catch (err) {
                status.textContent = '✗ Reaction server unreachable. Is the Torn-Intel listener running and its tunnel URL published?';
                status.style.color = CFG.mentionColor;
            }
            b.textContent = '🔌 Test reaction server';
        });

        document.getElementById('bfc-save-btn').addEventListener('click', () => {
            CFG.apiKey          = document.getElementById('s-key').value.trim();
            CFG.refreshInterval = Math.max(30, parseInt(document.getElementById('s-ref').value) || 60);
            CFG.mentionEnabled  = document.getElementById('s-men').checked;
            CFG.showTimestamps  = document.getElementById('s-ts').checked;
            CFG.showTravelIcons = document.getElementById('s-travel').checked;
            CFG.showRankIcons   = document.getElementById('s-rank').checked;
            CFG.autoScroll      = document.getElementById('s-asc').checked;
            CFG.hideGearBtn     = document.getElementById('s-hide').checked;
            const prevMode = CFG.uiMode;
            const modeSel = document.getElementById('s-uimode');
            CFG.uiMode = modeSel && UI_MODES.includes(modeSel.value) ? modeSel.value : 'auto';
            CFG.replyButton     = document.getElementById('s-reply').checked;
            CFG.quickReactEnabled = document.getElementById('s-qr').checked;
            CFG.quickReactions  = parseQuickReactions(document.getElementById('s-qre').value, DEFAULTS.quickReactions);
            CFG.reactionNotify  = document.getElementById('s-rxn').checked;
            CFG.reactionsEnabled = document.getElementById('s-rxon').checked;
            CFG.imagePreviews   = document.getElementById('s-imgon').checked;
            CFG.imageAnyHost    = document.getElementById('s-imgany').checked;
            CFG.imageAutoSend   = document.getElementById('s-imgsend').checked;
            CFG.imageHost       = document.getElementById('s-imghost').value === 'imgbb' ? 'imgbb' : 'freeimage';
            CFG.imgbbKey        = document.getElementById('s-imgur').value.trim();
            CFG.klipyKey        = document.getElementById('s-klipy').value.trim();
            const rxServer = trimSlash(document.getElementById('s-rxurl').value);
            if (rxServer !== CFG.reactionServer) { rx.base = ''; rx.failures = 0; rx.retryAt = 0; }
            CFG.reactionServer  = rxServer;
            document.getElementById('s-qre').value = CFG.quickReactions.join(' ');
            document.querySelectorAll('.bfc-qr').forEach(n => n.remove());
            document.querySelectorAll('.bfc-msg-container').forEach(el => { injectCopy(el); injectQuickReact(el); renderReactions(el); renderImages(el); });
            if (CFG.reactionsEnabled) rxFetch(false);
            CFG.officerIds       = Array.from(officerDraftIds);
            CFG.statusColors.online  = document.getElementById('s-con').value;
            CFG.statusColors.idle    = document.getElementById('s-cid').value;
            CFG.statusColors.offline = document.getElementById('s-cof').value;
            CFG.mentionColor    = document.getElementById('s-cme').value;
            CFG.accentColor     = document.getElementById('s-cac').value;

            autoScrollOn = CFG.autoScroll;
            officerDraftIds = new Set((CFG.officerIds || []).map(String));
            saveCfg(CFG);
            applyGearVisibility();
            if (CFG.hideGearBtn) panel.classList.remove('bfc-open');
            startPoll();
            chatBoxEl = null;
            if (CFG.uiMode !== prevMode) {
                setMsg('✓ Saved! Reloading to apply interface mode…', true);
                setTimeout(() => location.reload(), 900);
                return;
            }
            if (!CFG.hideGearBtn) setMsg('✓ Saved! Chat will refresh shortly.', true);
        });

        function setMsg(text, ok) {
            const el = document.getElementById('bfc-status-msg');
            if (!el) return;
            el.textContent = text; el.style.color = ok ? '#00e676' : CFG.mentionColor;
            setTimeout(() => { el.textContent = ''; }, 3000);
        }
    }

    function timeAgo(ts) {
        if (!ts) return '';
        const d = Math.floor(Date.now() / 1000 - ts);
        if (d < 5) return 'now'; if (d < 60) return d + 's';
        if (d < 3600) return Math.floor(d/60) + 'm'; if (d < 86400) return Math.floor(d/3600) + 'h';
        return Math.floor(d/86400) + 'd';
    }
    function capitalize(s)  { return s ? s.charAt(0).toUpperCase() + s.slice(1) : ''; }
    function escRx(s)       { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
    function esc(s)         { return String(s).replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

    function showStartupIndicator(text, isError = false) {
        if (!document.body) return;
        let badge = document.getElementById('bfc-startup-indicator');
        if (!badge) {
            badge = document.createElement('div');
            badge.id = 'bfc-startup-indicator';
            Object.assign(badge.style, {
                position: 'fixed', top: '10px', right: '10px', zIndex: '2147483647',
                padding: '8px 11px', borderRadius: '7px', fontSize: '12px',
                fontFamily: 'Arial,sans-serif', color: '#fff', boxShadow: '0 3px 12px rgba(0,0,0,.5)'
            });
            document.body.appendChild(badge);
        }
        badge.style.background = isError ? '#b71c1c' : '#176b3a';
        badge.textContent = text;
        clearTimeout(showStartupIndicator.timer);
        showStartupIndicator.timer = setTimeout(() => badge?.remove(), isError ? 15000 : 6000);
    }

    function bootBfc() {
        if (!document.body) {
            setTimeout(bootBfc, 100);
            return;
        }
        if (document.getElementById('bfc-gear-btn')) return;

        try {
            showStartupIndicator(`BFC v${BFC_VERSION} loaded`);
            if (isMobile()) document.body.classList.add('bfc-pda');
        if (CFG.apiKey) fetchMyUsername();
        buildSettingsPanel();
        runScanner();
        startReactionPolling();

        document.addEventListener('visibilitychange', () => {
            if (document.hidden) return;
            attachToFactionChat();
            if (CFG.apiKey && pollTimer && Date.now() - lastPollAt > CFG.refreshInterval * 1000) pollStatuses();
        });
        window.addEventListener('pageshow', queueAttach);
        window.addEventListener('focus', queueAttach);
        window.addEventListener('orientationchange', () => setTimeout(attachToFactionChat, 250));
        window.addEventListener('resize', () => {
            const panel = document.getElementById('bfc-panel');
            if (panel && isMobile()) panel.style.maxHeight = Math.max(320, window.innerHeight * 0.82) + 'px';
        });

            console.log(`[BFC] v${BFC_VERSION} desktop/PDA build loaded ✓`);
        } catch (error) {
            console.error('[BFC] Startup failed:', error);
            showStartupIndicator(`BFC error: ${error?.message || error}`, true);
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', bootBfc, { once: true });
    } else {
        bootBfc();
    }
})();