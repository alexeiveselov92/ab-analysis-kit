// The hosted web's stylesheet — one place for every colour, in both themes.
//
// The light theme is the brand's warm paper (docs/design/brand-tokens.md:
// #f5f1e8 paper, #fbf9f3 surface, Iris #6a45c4); the dark one is its night
// twin. Verdict colours carry a word or an icon beside them everywhere, so the
// colour is never the only signal. The `--p-*` names are this web's own and
// never leave this file's stylesheet (the `--abk-*` layer belongs to the
// baked report and explore bundles).

export const CSS = `
:root,html[data-theme=light]{
  --p-bg:#f5f1e8;--p-surface:#fbf9f3;--p-raised:#ece6da;--p-line:#e0d9cb;
  --p-text:#1b1916;--p-muted:#5f584c;--p-accent:#6a45c4;--p-on-accent:#ffffff;
  --p-accent-text:#4f2f9e;--p-accent-soft:#ebe4f7;--p-zero:#b7af9e;--p-band:rgba(106,69,196,.16);
  --p-chart:#6a45c4;
  --p-win:#15774e;--p-win-soft:#dcefe3;--p-lose:#b4322b;--p-lose-soft:#f8e1dd;
  --p-flat:#586373;--p-flat-soft:#e5e7ea;--p-wait:#8a5a00;--p-wait-soft:#f6ead0;
  --p-hold:#9c2f5c;--p-hold-soft:#f3dde7;--p-shadow:0 8px 30px rgba(27,25,22,.12);
  color-scheme:light;
}
html[data-theme=dark]{
  --p-bg:#1b1915;--p-surface:#23201b;--p-raised:#2e2a23;--p-line:#38332b;
  --p-text:#efe9dd;--p-muted:#a89f8f;--p-accent:#7c58d6;--p-on-accent:#ffffff;
  --p-accent-text:#c9a6f0;--p-accent-soft:#33294a;--p-zero:#6b6457;--p-band:rgba(201,166,240,.18);
  --p-chart:#c9a6f0;
  --p-win:#6fcb8e;--p-win-soft:#1f3326;--p-lose:#f2766b;--p-lose-soft:#3a2220;
  --p-flat:#a3adbb;--p-flat-soft:#2a2d33;--p-wait:#f0b354;--p-wait-soft:#3a2f1a;
  --p-hold:#e58ab0;--p-hold-soft:#3a2130;--p-shadow:0 8px 30px rgba(0,0,0,.45);
  color-scheme:dark;
}
@font-face{font-family:'Schibsted Grotesk';font-style:normal;font-weight:400;font-display:swap;src:url(fonts/schibsted-grotesk-400.woff2) format('woff2');}
@font-face{font-family:'Schibsted Grotesk';font-style:normal;font-weight:500;font-display:swap;src:url(fonts/schibsted-grotesk-500.woff2) format('woff2');}
@font-face{font-family:'Schibsted Grotesk';font-style:normal;font-weight:600;font-display:swap;src:url(fonts/schibsted-grotesk-600.woff2) format('woff2');}
@font-face{font-family:'Schibsted Grotesk';font-style:normal;font-weight:700;font-display:swap;src:url(fonts/schibsted-grotesk-700.woff2) format('woff2');}
@font-face{font-family:'JetBrains Mono';font-style:normal;font-weight:400;font-display:swap;src:url(fonts/jetbrains-mono-400.woff2) format('woff2');}
@font-face{font-family:'JetBrains Mono';font-style:normal;font-weight:500;font-display:swap;src:url(fonts/jetbrains-mono-500.woff2) format('woff2');}
@font-face{font-family:'JetBrains Mono';font-style:normal;font-weight:600;font-display:swap;src:url(fonts/jetbrains-mono-600.woff2) format('woff2');}
html,body{background:var(--p-bg);color:var(--p-text);}
.p-app{min-height:100vh;background:var(--p-bg);color:var(--p-text);
  font-family:'Schibsted Grotesk',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
  font-size:15px;line-height:1.5;-webkit-font-smoothing:antialiased;}
/* resets sit at zero specificity (:where), so a component class always wins:
   '.p-app button{font:inherit}' once out-ranked every button's font-size */
:where(.p-app) *{box-sizing:border-box;}
:where(.p-app) a{color:inherit;text-decoration:none;}
/* only a link inside running text underlines on hover; the logo, tabs, cards and buttons never do */
:where(.p-app) :is(p,li,dd,.p-note,.p-foot,.p-sub) a:not([class*=p-btn]):hover{text-decoration:underline;text-underline-offset:3px;}
:where(.p-app) button{font:inherit;color:inherit;cursor:pointer;}
:where(.p-app) input,:where(.p-app) select,:where(.p-app) textarea{font:inherit;color:var(--p-text);}
.p-mono{font-family:'JetBrains Mono',ui-monospace,'SF Mono',Menlo,Consolas,monospace;}
.p-muted{color:var(--p-muted);}
.p-icon{display:inline-flex;align-items:center;justify-content:center;flex:none;}
.p-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;}
:focus-visible{outline:2px solid var(--p-accent);outline-offset:2px;border-radius:6px;}

/* ── the shell ── */
.p-header{position:sticky;top:0;z-index:20;background:var(--p-bg);border-bottom:1px solid var(--p-line);}
.p-tools{display:flex;align-items:center;gap:8px;flex-wrap:nowrap;}
.p-tools .p-input{min-width:0;}
.p-header-in{max-width:1424px;margin:0 auto;padding:0 32px;min-height:64px;display:flex;align-items:center;gap:24px;}
.p-brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:17px;}
.p-brand .p-logo{color:var(--p-accent);display:inline-flex;}
.p-brand-name{color:var(--p-text);}
.p-project{font-size:13px;color:var(--p-muted);border:1px solid var(--p-line);border-radius:6px;padding:2px 8px;background:transparent;}
.p-nav{display:flex;gap:4px;}
.p-nav a{padding:8px 14px;border-radius:8px;color:var(--p-muted);display:flex;align-items:center;gap:8px;}
.p-nav a:hover{text-decoration:none;color:var(--p-text);}
.p-nav a[aria-current=page]{background:var(--p-raised);color:var(--p-text);font-weight:600;}
.p-spacer{flex:1;}
.p-who{width:34px;height:34px;border-radius:99px;background:var(--p-accent-soft);color:var(--p-accent-text);font-size:13px;font-weight:600;display:inline-flex;align-items:center;justify-content:center;flex:none;cursor:default;}
.p-iconbtn{width:40px;height:40px;border-radius:8px;border:1px solid var(--p-line);background:transparent;display:inline-flex;align-items:center;justify-content:center;}
.p-iconbtn:hover{background:var(--p-raised);}
.p-main{max-width:1424px;margin:0 auto;padding:28px 32px 72px;}
.p-main.p-w-experiment{max-width:1184px;padding-top:24px;}
.p-main.p-w-plan{max-width:1264px;padding-top:32px;}
.p-main.p-w-activity{max-width:1104px;padding-top:32px;}
.p-notice{max-width:1424px;margin:12px auto 0;padding:0 32px;}
.p-notice div{border:1px solid var(--p-line);background:var(--p-wait-soft);color:var(--p-wait);border-radius:10px;padding:10px 14px;font-size:14px;}
.p-dock{display:none;}

/* ── headings ── */
.p-h1{margin:0;font-size:28px;line-height:1.2;font-weight:700;}
.p-h1-xl{font-size:30px;}
.p-lead{margin:4px 0 0;color:var(--p-muted);}
.p-h2{margin:0;font-size:16px;font-weight:600;}
.p-sub{margin:2px 0 0;font-size:14px;color:var(--p-muted);font-weight:400;}
.p-pagehead{display:flex;align-items:flex-end;gap:16px;flex-wrap:wrap;}
.p-pagehead>div:first-child{flex:1 1 360px;min-width:0;}
.p-crumbs{font-size:14px;width:max-content;color:var(--p-muted);display:flex;gap:6px;align-items:center;margin-bottom:8px;}

/* ── buttons ── */
.p-btn{height:40px;padding:0 16px;border-radius:8px;border:1px solid var(--p-line);background:var(--p-surface);
  display:inline-flex;align-items:center;gap:8px;white-space:nowrap;font-weight:500;}
.p-btn:hover{background:var(--p-raised);text-decoration:none!important;}
.p-btn[disabled]{opacity:.5;cursor:not-allowed;}
.p-btn-primary{background:var(--p-accent);border-color:var(--p-accent);color:var(--p-on-accent)!important;font-weight:600;}
.p-btn-primary:hover{background:var(--p-accent);filter:brightness(1.08);}
.p-btn-danger{color:var(--p-lose)!important;border-color:var(--p-lose);background:transparent;}
.p-btn-ghost{background:transparent;border-color:transparent;}
.p-btn-sm{height:32px;padding:0 10px;font-size:14px;}
.p-link{border:0;background:transparent;padding:0;color:var(--p-accent-text);font-weight:600;}

/* ── tabs, segments, chips ── */
.p-tabs{display:flex;gap:4px;border-bottom:1px solid var(--p-line);overflow-x:auto;scrollbar-width:none;}
.p-tabs::-webkit-scrollbar{display:none;}
.p-tab{min-height:46px;padding:0 14px;border:0;border-bottom:3px solid transparent;margin-bottom:-1px;background:transparent;
  color:var(--p-muted);font-weight:500;display:flex;align-items:center;gap:8px;white-space:nowrap;}
.p-tab[aria-selected=true]{border-bottom-color:var(--p-accent);color:var(--p-text);font-weight:600;}
.p-count{font-size:12px;font-weight:600;padding:0 7px;border-radius:999px;background:var(--p-raised);color:var(--p-muted);min-width:22px;text-align:center;}
.p-count-good{background:var(--p-win-soft);color:var(--p-win);}
.p-count-bad{background:var(--p-lose);color:#fff;}
.p-seg{display:inline-flex;background:var(--p-raised);border-radius:10px;padding:3px;gap:2px;flex-wrap:wrap;}
.p-seg button{border:0;background:transparent;border-radius:8px;padding:6px 12px;color:var(--p-muted);font-size:14px;}
.p-seg button[aria-pressed=true]{background:var(--p-surface);color:var(--p-text);font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.12);}
html[data-theme=dark] .p-seg button[aria-pressed=true]{background:#3a352d;}
.p-chip{height:36px;padding:0 12px;border-radius:999px;border:1px solid var(--p-line);background:transparent;font-size:14px;display:inline-flex;align-items:center;gap:6px;}
.p-chip[aria-pressed=true]{border-color:var(--p-accent);background:var(--p-accent-soft);color:var(--p-accent-text);font-weight:600;}
.p-tag{font-size:12px;padding:0 7px;border-radius:6px;background:var(--p-raised);color:var(--p-muted);white-space:nowrap;border:0;}
button.p-tag:hover{color:var(--p-text);}

/* ── verdicts ── */
.p-verdict{display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:600;padding:3px 10px;border-radius:999px;white-space:nowrap;}
.p-verdict::before{content:'';width:7px;height:7px;border-radius:99px;background:currentColor;flex:none;}
.p-t-win{color:var(--p-win);background:var(--p-win-soft);}
.p-t-lose{color:var(--p-lose);background:var(--p-lose-soft);}
.p-t-flat{color:var(--p-flat);background:var(--p-flat-soft);}
.p-t-wait{color:var(--p-wait);background:var(--p-wait-soft);}
.p-t-hold{color:var(--p-hold);background:var(--p-hold-soft);}
.p-t-muted{color:var(--p-muted);background:var(--p-raised);}
.p-fg-win{color:var(--p-win);} .p-fg-lose{color:var(--p-lose);} .p-fg-flat{color:var(--p-flat);}
.p-fg-wait{color:var(--p-wait);} .p-fg-hold{color:var(--p-hold);} .p-fg-muted{color:var(--p-muted);}
.abk-prehorizon{}.abk-insufficient{}.abk-srm-fail{}

/* ── cards, tables, lists ── */
.p-card{border:1px solid var(--p-line);border-radius:14px;background:var(--p-surface);}
.p-card-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:14px 20px;border-bottom:1px solid var(--p-line);}
.p-card-body{padding:16px 20px;}
.p-table-wrap{overflow-x:auto;}
.p-table{width:100%;border-collapse:collapse;}
.p-table th{text-align:left;font-size:12px;font-weight:600;color:var(--p-muted);padding:10px 12px;border-bottom:1px solid var(--p-line);white-space:nowrap;}
.p-table th button{border:0;background:transparent;padding:0;font-weight:600;color:inherit;display:inline-flex;gap:4px;align-items:center;}
.p-table .p-num{text-align:right;}
.p-table td{padding:10px 12px;border-top:1px solid var(--p-line);vertical-align:middle;}
.p-table tr:first-child td{border-top:0;}
.p-table th:first-child,.p-table td:first-child{padding-left:20px;}
.p-table th:last-child,.p-table td:last-child{padding-right:20px;}
.p-table tbody tr{cursor:pointer;}
.p-table tbody tr:hover td{background:var(--p-raised);}
.p-name{font-weight:600;}
.p-effect{font-size:14px;font-weight:600;white-space:nowrap;}
.p-rangebar{display:block;max-width:100%;height:auto;}
.p-desc{font-size:14px;color:var(--p-muted);max-width:420px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.p-tags{display:flex;gap:6px;margin-top:4px;flex-wrap:wrap;}
.p-bar{height:5px;border-radius:99px;background:var(--p-raised);margin-top:4px;min-width:90px;}
.p-bar>div{height:5px;border-radius:99px;background:var(--p-accent);}
.p-bar.p-over>div{background:var(--p-win);}
.p-foot{display:flex;align-items:center;gap:12px;padding:10px 20px;border-top:1px solid var(--p-line);font-size:14px;color:var(--p-muted);flex-wrap:wrap;}
.p-empty{padding:28px 20px;color:var(--p-muted);text-align:center;}
.p-list{list-style:none;margin:0;padding:0;}
.p-list>li{padding:12px 20px;border-top:1px solid var(--p-line);display:flex;gap:12px;align-items:flex-start;}
.p-list>li:first-child{border-top:0;}
.p-list>li[hidden]{display:none;}
.p-dot{width:9px;height:9px;border-radius:99px;flex:none;margin-top:7px;background:var(--p-accent);}
.p-dot-update{background:var(--p-win);} .p-dot-bad{background:var(--p-lose);} .p-dot-other{background:var(--p-flat);}
.p-grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;}
.p-stat{padding:12px 16px;}
.p-stat-k{font-size:13px;color:var(--p-muted);}
.p-stat-v{font-size:22px;font-weight:650;}
.p-dl{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));margin:0;}
.p-dl>div{padding:12px 20px;border-top:1px solid var(--p-line);min-width:0;}
.p-dl>div:nth-child(-n+2){border-top:0;}
.p-dl dt{font-size:13px;color:var(--p-muted);}
.p-dl dd{margin:0;overflow-wrap:anywhere;}

/* ── forms ── */
.p-field{display:flex;flex-direction:column;gap:6px;margin-bottom:18px;}
.p-label{font-weight:600;font-size:14px;display:flex;align-items:center;gap:6px;}
.p-input{height:40px;border:1px solid var(--p-line);border-radius:8px;background:var(--p-surface);padding:0 12px;}
.p-invalid{border-color:var(--p-lose);box-shadow:0 0 0 3px color-mix(in srgb,var(--p-lose) 18%,transparent);}
.p-search{display:flex;align-items:center;gap:8px;border:1px solid var(--p-line);border-radius:8px;padding:0 12px;height:40px;background:var(--p-surface);color:var(--p-muted);}
.p-search input{border:0;outline:0;background:transparent;width:100%;}
.p-range{width:100%;-webkit-appearance:none;appearance:none;background:transparent;height:28px;cursor:pointer;}
.p-range:focus{outline:none;}
.p-range::-webkit-slider-runnable-track{height:6px;border-radius:99px;background:linear-gradient(to right,var(--p-accent) var(--fill,0%),var(--p-line) var(--fill,0%));}
.p-range::-moz-range-track{height:6px;border-radius:99px;background:var(--p-line);}
.p-range::-moz-range-progress{height:6px;border-radius:99px;background:var(--p-accent);}
.p-range::-webkit-slider-thumb{-webkit-appearance:none;width:20px;height:20px;margin-top:-7px;border-radius:50%;background:var(--p-accent);border:3px solid var(--p-surface);box-shadow:0 1px 4px rgba(0,0,0,.25);}
.p-range::-moz-range-thumb{width:14px;height:14px;border-radius:50%;background:var(--p-accent);border:3px solid var(--p-surface);box-shadow:0 1px 4px rgba(0,0,0,.25);}
.p-range:focus-visible::-webkit-slider-thumb{outline:3px solid var(--p-accent-soft);}
.p-range:focus-visible::-moz-range-thumb{outline:3px solid var(--p-accent-soft);}
.p-app summary{list-style:none;cursor:pointer;display:inline-flex;align-items:center;gap:6px;}
.p-app summary::-webkit-details-marker{display:none;}
.p-app summary::before{content:'';width:7px;height:7px;border-right:2px solid currentColor;border-bottom:2px solid currentColor;transform:rotate(-45deg);transition:transform .15s;margin-right:2px;}
.p-app details[open]>summary::before{transform:rotate(45deg);}
.p-app,.p-app *{scrollbar-width:thin;scrollbar-color:var(--p-line) transparent;}
.p-app ::-webkit-scrollbar{width:10px;height:10px;}
.p-app ::-webkit-scrollbar-thumb{background:var(--p-line);border-radius:99px;border:2px solid transparent;background-clip:padding-box;}
.p-app ::-webkit-scrollbar-track{background:transparent;}
.p-app ::selection{background:var(--p-accent-soft);}
textarea.p-code{width:100%;min-height:340px;border:1px solid var(--p-line);border-radius:8px;background:var(--p-bg);padding:12px;
  font-family:'JetBrains Mono',ui-monospace,Menlo,Consolas,monospace;font-size:13px;line-height:1.5;resize:vertical;}

/* ── hints, menus, dialogs, toasts ── */
.p-hint-wrap{position:relative;display:inline-flex;vertical-align:middle;}
.p-hint{border:0;background:transparent;padding:2px;margin-left:4px;vertical-align:middle;color:var(--p-muted);display:inline-flex;border-radius:99px;}
.p-hint:hover{color:var(--p-text);}
.p-hint-pop{display:none;position:absolute;z-index:40;top:calc(100% + 6px);left:50%;transform:translateX(-50%);width:max-content;max-width:300px;
  background:var(--p-text);color:var(--p-bg);font-size:13px;font-weight:400;line-height:1.45;padding:8px 10px;border-radius:8px;box-shadow:var(--p-shadow);white-space:normal;text-align:left;}
.p-hint-wrap.p-open .p-hint-pop{display:block;}
@media (hover:hover){.p-hint-wrap:hover .p-hint-pop{display:block;}}
.p-drop{position:relative;display:inline-flex;max-width:100%;}
.p-drop-btn{height:40px;display:inline-flex;align-items:center;gap:6px;border:1px solid var(--p-line);border-radius:8px;background:var(--p-surface);color:var(--p-text);padding:0 10px 0 12px;font-size:14px;max-width:100%;min-width:0;text-align:left;}
.p-drop-btn:hover{border-color:var(--p-muted);}
.p-drop.p-open .p-drop-btn,.p-drop-btn:focus-visible{border-color:var(--p-accent);outline:2px solid var(--p-accent-soft);outline-offset:0;}
.p-drop-btn .p-icon{color:var(--p-muted);flex:none;transition:transform .15s;}
.p-drop.p-open .p-drop-btn .p-icon:last-child{transform:rotate(180deg);}
.p-drop-prefix{color:var(--p-muted);}
.p-drop-value{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;}
.p-drop-chip .p-drop-btn{height:36px;border-radius:999px;padding:0 10px 0 12px;background:transparent;}
.p-project-drop .p-drop-btn{height:28px;font-size:13px;font-family:'JetBrains Mono',ui-monospace,monospace;color:var(--p-muted);border-radius:6px;padding:0 6px 0 8px;background:transparent;}
.p-pop{position:absolute;left:0;top:calc(100% + 6px);z-index:45;background:var(--p-surface);border:1px solid var(--p-line);border-radius:10px;box-shadow:var(--p-shadow);}
.p-pop.p-pop-right{left:auto;right:0;}
.p-pop.p-pop-up{top:auto;bottom:calc(100% + 6px);}
.p-drop-pop{min-width:max(100%,220px);max-width:min(420px,calc(100vw - 16px));padding:6px;}
.p-drop-search{height:36px;margin:2px 2px 6px;}
.p-drop-search[hidden]{display:none;}
.p-drop-list{list-style:none;margin:0;padding:0;max-height:320px;overflow:auto;}
.p-drop-opt{display:flex;align-items:center;gap:10px;padding:8px 10px;border-radius:6px;cursor:pointer;font-size:14px;}
.p-drop-opt.p-active{background:var(--p-raised);}
.p-drop-opt[aria-selected=true]{color:var(--p-accent-text);font-weight:600;}
.p-drop-opt .p-icon{margin-left:auto;color:var(--p-accent);}
.p-drop-label{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.p-drop-label small{display:block;color:var(--p-muted);font-size:12px;font-weight:400;}
.p-drop-action{color:var(--p-muted);}
.p-drop-danger{color:var(--p-lose);}
.p-drop-sep{height:1px;background:var(--p-line);margin:6px 4px;}
.p-drop-none{padding:10px;color:var(--p-muted);font-size:14px;}
.p-date-btn{min-width:180px;}
.p-date-btn .p-icon:first-child{color:var(--p-muted);}
.p-date-pop{padding:12px;width:292px;}
.p-cal-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;font-size:15px;}
.p-cal-nav{width:32px;height:32px;}
.p-cal-next .p-icon{transform:rotate(180deg);}
.p-cal-grid{display:grid;grid-template-columns:repeat(7,1fr);gap:2px;}
.p-cal-dow{font-size:12px;color:var(--p-muted);text-align:center;padding:4px 0;}
.p-cal-day{height:36px;border:0;border-radius:8px;background:transparent;font-size:14px;font-variant-numeric:tabular-nums;color:var(--p-text);}
.p-cal-day:hover:not(:disabled){background:var(--p-raised);}
.p-cal-out{color:var(--p-muted);}
.p-cal-today{box-shadow:inset 0 0 0 1px var(--p-accent);}
.p-cal-on{background:var(--p-accent)!important;color:var(--p-on-accent);font-weight:600;}
.p-cal-day:disabled{opacity:.35;cursor:not-allowed;}
.p-cal-day:focus-visible{outline:2px solid var(--p-accent);outline-offset:1px;}
.p-cal-foot{display:flex;justify-content:flex-end;margin-top:8px;}
.p-tip{position:fixed;z-index:60;pointer-events:none;max-width:300px;background:var(--p-text);color:var(--p-bg);font-size:13px;line-height:1.45;padding:7px 10px;border-radius:8px;box-shadow:var(--p-shadow);white-space:pre-line;}
.p-mpick{position:relative;}
.p-mpick-btn{width:100%;min-height:52px;display:flex;align-items:center;gap:10px;border:1px solid var(--p-line);border-radius:8px;background:var(--p-surface);color:var(--p-text);padding:6px 12px;text-align:left;}
.p-mpick-btn:hover{border-color:var(--p-muted);}
.p-mpick.p-open .p-mpick-btn,.p-mpick-btn:focus-visible{border-color:var(--p-accent);outline:2px solid var(--p-accent-soft);outline-offset:0;}
.p-mpick-btn .p-icon{margin-left:auto;color:var(--p-muted);flex:none;}
.p-mpick-main{display:flex;flex-direction:column;min-width:0;flex:1;}
.p-mpick-name{font-weight:600;font-size:15px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.p-mpick-desc{color:var(--p-muted);font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.p-mpick-pop{position:absolute;left:0;right:0;top:calc(100% + 6px);z-index:45;background:var(--p-surface);border:1px solid var(--p-line);border-radius:10px;box-shadow:var(--p-shadow);padding:8px;}
.p-mpick-pop .p-search{height:38px;}
.p-mpick-tags{display:flex;gap:6px;overflow-x:auto;scrollbar-width:thin;padding:8px 0 6px;}
.p-mpick-tag{flex:none;height:28px;padding:0 10px;border-radius:999px;border:1px solid var(--p-line);background:transparent;font-size:13px;color:var(--p-muted);white-space:nowrap;}
.p-mpick-tag[aria-pressed=true]{border-color:var(--p-accent);background:var(--p-accent-soft);color:var(--p-accent-text);font-weight:600;}
.p-mpick-list{list-style:none;margin:0;padding:0;max-height:340px;overflow:auto;}
.p-mpick-opt{display:flex;align-items:center;gap:12px;padding:8px 10px;border-radius:8px;cursor:pointer;}
.p-mpick-opt.p-active{background:var(--p-raised);}
.p-mpick-opt[aria-selected=true] .p-mpick-name{color:var(--p-accent-text);}
.p-mpick-opt .p-mpick-name{font-size:14px;}
.p-mpick-meta{flex:none;display:flex;align-items:center;gap:8px;font-size:12px;color:var(--p-muted);white-space:nowrap;}
.p-mpick-none{padding:12px 10px;color:var(--p-muted);font-size:14px;}
.p-mpick-foot{font-size:12px;color:var(--p-muted);padding:8px 4px 0;border-top:1px solid var(--p-line);margin-top:6px;}
.p-side{position:sticky;top:84px;display:flex;flex-direction:column;max-height:calc(100vh - 104px);}
.p-side-head{padding:12px 12px 4px;border-bottom:1px solid var(--p-line);}
.p-side-tags .p-mpick-tags{padding:8px 0 4px;}
.p-side-count{font-size:12px;color:var(--p-muted);padding:2px 0 6px;}
.p-side .p-side-list{overflow:auto;flex:1;min-height:0;padding-top:6px;}
.p-app input[type=number]{-moz-appearance:textfield;appearance:textfield;}
.p-app input[type=number]::-webkit-inner-spin-button,.p-app input[type=number]::-webkit-outer-spin-button{-webkit-appearance:none;margin:0;}
.p-app input[type=search]::-webkit-search-cancel-button{-webkit-appearance:none;}
.p-menu{position:relative;display:inline-flex;}
.p-menu-list{position:absolute;right:0;top:calc(100% + 6px);z-index:30;min-width:220px;background:var(--p-surface);border:1px solid var(--p-line);
  border-radius:10px;box-shadow:var(--p-shadow);padding:6px;display:none;}
.p-menu.p-open .p-menu-list{display:block;}
.p-menu-list button{width:100%;text-align:left;border:0;background:transparent;padding:9px 12px;border-radius:6px;display:block;}
.p-menu-list button:hover{background:var(--p-raised);}
.p-menu-list .p-menu-danger{color:var(--p-lose);}
.p-menu-list small{display:block;color:var(--p-muted);font-size:12px;}
.p-overlay{position:fixed;inset:0;z-index:50;background:rgba(0,0,0,.42);display:flex;align-items:center;justify-content:center;padding:20px;}
.p-dialog{background:var(--p-surface);border-radius:16px;box-shadow:var(--p-shadow);width:min(760px,100%);max-height:calc(100vh - 40px);display:flex;flex-direction:column;}
.p-dialog-head{padding:16px 20px;border-bottom:1px solid var(--p-line);display:flex;align-items:center;gap:12px;}
.p-dialog-body{padding:16px 20px;overflow:auto;}
.p-dialog-foot{padding:12px 20px;border-top:1px solid var(--p-line);display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap;}
.p-error{color:var(--p-lose);background:var(--p-lose-soft);border-radius:8px;padding:10px 12px;font-size:14px;white-space:pre-wrap;}
.p-ok{color:var(--p-win);background:var(--p-win-soft);border-radius:8px;padding:10px 12px;font-size:14px;}
.p-toasts{position:fixed;z-index:60;right:20px;bottom:20px;display:flex;flex-direction:column;gap:8px;max-width:min(420px,calc(100vw - 40px));}
.p-toast{background:var(--p-text);color:var(--p-bg);padding:12px 14px;border-radius:10px;box-shadow:var(--p-shadow);font-size:14px;}
.p-log{background:var(--p-bg);border:1px solid var(--p-line);border-radius:8px;padding:10px 12px;max-height:280px;overflow:auto;font-size:12px;white-space:pre-wrap;margin:8px 0 0;}
.p-skel{color:var(--p-muted);}

/* ── the experiment page ── */
.p-verdict-card{padding:20px 24px;display:flex;gap:24px;flex-wrap:wrap;align-items:flex-start;}
.p-verdict-main{flex:1 1 380px;min-width:0;}
.p-verdict-word{font-size:24px;font-weight:700;line-height:1.2;display:flex;align-items:center;gap:10px;flex-wrap:wrap;}
.p-verdict-text{margin:10px 0 0;font-size:16px;line-height:1.55;}
.p-arms{flex:1 1 300px;display:flex;flex-direction:column;gap:8px;}
.p-arm{display:flex;align-items:center;gap:10px;font-size:14px;}
.p-arm .p-mono{min-width:90px;}
.p-meta{display:flex;flex-wrap:wrap;gap:6px 14px;color:var(--p-muted);font-size:14px;margin-top:6px;}
.p-checks li .p-icon{margin-top:2px;}
.p-table.p-static tbody tr{cursor:default;}
.p-table.p-static tbody tr:hover td{background:transparent;}
.p-table td.p-cal-fpr{width:210px;}
.p-cal-table td{vertical-align:top;}
.p-cal-sum,.p-cal-empty{display:flex;gap:12px;align-items:flex-start;padding:16px 20px;border-bottom:1px solid var(--p-line);}
.p-cal-empty{border-bottom:0;}
.p-cal-title{font-weight:700;font-size:16px;}
.p-cal-bar{position:relative;height:6px;width:190px;max-width:100%;margin:6px 0 2px;border-radius:3px;background:var(--p-raised);}
.p-cal-fill{position:absolute;left:0;top:0;bottom:0;border-radius:3px;background:var(--p-win);}
.p-cal-fill-bad{background:var(--p-lose);}
.p-cal-mark{position:absolute;top:-4px;bottom:-4px;border-left:1.5px dashed var(--p-text);}
.p-table tr.p-cal-alt-row td{border-top:0;padding-top:0;}
.p-cal-alt{border:1px solid var(--p-line);border-radius:10px;background:var(--p-bg);padding:12px 14px;}
.p-cal-alt-line{display:flex;gap:14px;align-items:baseline;flex-wrap:wrap;padding:6px 0;font-size:14px;}
.p-cal-alt-line+.p-cal-alt-line{border-top:1px solid var(--p-line);}
.p-cal-fam{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;padding:14px 20px;border-top:1px solid var(--p-line);font-size:14px;}
.p-check-ok{color:var(--p-win);} .p-check-bad{color:var(--p-lose);} .p-check-warn{color:var(--p-wait);}
.p-traffic-bar{height:6px;border-radius:3px;background:var(--p-line);margin-top:8px;max-width:320px;overflow:hidden;} .p-traffic-came{display:block;height:100%;background:var(--p-win);} .p-traffic-short{background:var(--p-wait);}

/* ── metrics place ── */
.p-split{display:flex;gap:20px;align-items:flex-start;flex-wrap:wrap;}
.p-side{flex:1 1 260px;max-width:320px;min-width:0;}
.p-side ul{list-style:none;margin:0;padding:0 6px 8px;}
.p-side li button{width:100%;text-align:left;min-height:52px;padding:8px 10px;border:0;border-radius:8px;background:transparent;display:flex;align-items:center;gap:10px;}
.p-side li button[aria-current=true]{background:var(--p-accent-soft);}
.p-side li button:hover{background:var(--p-raised);}
.p-content{flex:999 1 640px;min-width:0;}

/* ── plan place ── */
.p-plan{display:grid;grid-template-columns:minmax(0,1fr) 420px;gap:24px;align-items:start;}
.p-plan-aside{position:sticky;top:84px;}
.p-big{font-size:40px;font-weight:700;line-height:1.15;color:var(--p-text);}
.p-plan-mde{color:var(--p-accent-text);}
.p-plan-concrete{font-size:13px;margin-top:2px;}
.p-range-ends{display:flex;justify-content:space-between;font-size:13px;color:var(--p-muted);}
.p-plan-row{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,1fr) minmax(0,1fr);gap:16px;}
.p-plan-row .p-field{margin-bottom:0;}
.p-plan-row .p-input,.p-plan-row .p-drop,.p-plan-row .p-drop-btn{width:100%;min-width:0;}
.p-plan-more{margin-top:18px;border-top:1px solid var(--p-line);padding-top:14px;}
.p-plan-more summary{cursor:pointer;font-weight:600;font-size:14px;}
.p-plan-chart{display:block;margin-top:12px;cursor:pointer;}
.p-plan-tips{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;}
.p-pill{border-radius:999px;}
.p-plan-details{margin-top:14px;font-size:14px;}
.p-res-more{margin-top:14px;border-top:1px solid var(--p-line);padding-top:12px;}
.p-res-more>summary{font-weight:600;font-size:15px;}
.p-mini-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px;margin-top:12px;}
.p-mini{border:1px solid var(--p-line);border-radius:12px;padding:12px 12px 6px;background:var(--p-surface);min-width:0;}
.p-mini-head{display:flex;align-items:center;gap:6px;}
.p-mini-title{font-weight:600;font-size:14px;}
.p-mini-legend{display:flex;flex-wrap:wrap;gap:4px 12px;margin:6px 0 4px;font-size:12.5px;color:var(--p-muted);}
.p-mini-legend span{display:inline-flex;align-items:center;gap:5px;}
.p-mini-legend i{display:inline-block;width:16px;height:0;}
.p-looks{margin-top:12px;max-height:440px;overflow:auto;}
.p-looks thead th{position:sticky;top:0;background:var(--p-surface);z-index:1;}
.p-saved-note{font-size:13px;color:var(--p-muted);border:1px solid var(--p-line);border-radius:999px;padding:3px 10px;white-space:nowrap;}
@media (max-width:860px){.p-saved-note{display:none;}}
.p-plan-details summary{cursor:pointer;}
.p-plan-actions{margin-top:18px;padding-top:16px;border-top:1px solid var(--p-line);}
.p-stale{opacity:.6;transition:opacity .2s;}
.p-plan-bar{display:none;}
.p-pl-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;}
.p-pl-actions{flex:0 1 420px;}
.p-pl{display:grid;grid-template-columns:minmax(340px,420px) minmax(0,1fr);gap:24px;align-items:start;margin-top:22px;}
.p-pl-left{display:flex;flex-direction:column;gap:12px;min-width:0;}
.p-pl-sec-head{width:100%;display:flex;align-items:center;gap:12px;padding:14px 18px;border:0;background:transparent;text-align:left;cursor:pointer;color:var(--p-text);border-radius:14px;}
.p-pl-sec-head:hover{background:var(--p-raised);}
.p-pl-sec-icon{width:34px;height:34px;border-radius:9px;background:var(--p-accent-soft);color:var(--p-accent-text);display:grid;place-items:center;flex:none;}
.p-pl-sec-text{flex:1;min-width:0;}
.p-pl-sec-title{display:block;font-weight:600;font-size:15px;}
.p-pl-sec-sum{display:block;font-size:13px;color:var(--p-muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.p-pl-sec-chev{color:var(--p-muted);display:inline-flex;transition:transform .15s;}
.p-pl-sec[data-open=true] .p-pl-sec-chev{transform:rotate(180deg);}
.p-pl-sec[data-open=true] .p-pl-sec-head{border-radius:14px 14px 0 0;}
.p-pl-sec-body{padding:4px 18px 18px;border-top:1px solid var(--p-line);}
.p-pl-metric{border:1px solid var(--p-line);border-radius:10px;padding:12px;margin-top:12px;display:flex;flex-direction:column;gap:10px;background:var(--p-bg);}
.p-pl-metric[data-binding=true]{border-color:var(--p-accent);box-shadow:0 0 0 1px var(--p-accent) inset;}
.p-pl-mrow{display:flex;align-items:center;gap:10px;flex-wrap:wrap;min-width:0;}
.p-pl-mrow .p-drop,.p-pl-mrow .p-drop-btn{max-width:100%;}
.p-pl-add{margin-top:12px;align-self:flex-start;}
.p-pl-step{display:inline-flex;align-items:center;border:1px solid var(--p-line);border-radius:8px;background:var(--p-surface);height:34px;}
.p-pl-step button{border:0;background:transparent;width:30px;height:100%;color:var(--p-text);font-size:17px;cursor:pointer;border-radius:8px;}
.p-pl-step button:hover:not(:disabled){background:var(--p-raised);}
.p-pl-step button:disabled{color:var(--p-line);cursor:default;}
.p-pl-step span{min-width:54px;text-align:center;font-size:14px;color:var(--p-accent-text);font-weight:600;}
.p-pl-k{font-size:13px;color:var(--p-muted);}
.p-pl-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:6px;margin-top:14px;}
.p-pl-grid>.p-label:not(:first-child){margin-top:10px;}
.p-pl-grid .p-label{margin:0;}
.p-pl-arms{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:14px;}
.p-pl-arm{display:inline-flex;align-items:center;gap:8px;height:34px;padding:0 12px;border:1px solid var(--p-line);border-radius:999px;background:var(--p-surface);font-size:14px;}
.p-pl-right{display:flex;flex-direction:column;gap:14px;min-width:0;}
@media (min-width:861px) and (min-height:860px){.p-pl-right{position:sticky;top:84px;}}
.p-pl-runline{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;}
.p-pl-stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:14px;}
.p-pl-stat{border:1px solid var(--p-line);border-radius:10px;padding:10px 12px;background:var(--p-bg);min-width:0;}
.p-pl-stat span{display:block;font-size:12px;color:var(--p-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.p-pl-stat b{display:block;font-size:18px;font-weight:600;margin-top:2px;}
.p-pl-setby{margin:14px 0 0;font-size:14px;}
.p-pl-cardtitle{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;}
.p-pl-cardtitle h2{font-size:16px;font-weight:600;margin:0;}
.p-pl-cardtitle .p-muted{font-size:13px;}
.p-pl-legend{display:flex;flex-wrap:wrap;gap:6px 18px;margin:10px 0 6px;font-size:13px;}
.p-pl-leg{display:inline-flex;align-items:center;gap:6px;}
.p-pl-leg[data-binding=true]{font-weight:600;}
.p-pl-leg i{display:inline-block;width:22px;border-top:2px dashed var(--p-muted);}
.p-pl-leg i[data-dash=solid]{border-top:3px solid var(--p-accent);}
.p-pl-leg i[data-dash=dotted]{border-top-style:dotted;}
.p-pl-chartcard .p-plan-chart{display:block;margin-top:4px;}
.p-pl-chart-sk{height:240px;margin-top:14px;}
.p-pl-busy{position:relative;overflow:hidden;}
.p-pl-busy::before{content:'';position:absolute;left:-35%;top:0;height:3px;width:35%;background:var(--p-accent);border-radius:3px;animation:p-pl-bar 1.1s ease-in-out infinite;}
.p-pl-busy .p-plan-chart,.p-pl-busy .p-big,.p-pl-busy .p-pl-stats,.p-pl-busy table{opacity:.5;transition:opacity .2s;}
@keyframes p-pl-bar{0%{left:-35%;}100%{left:100%;}}
.p-sk{border-radius:6px;background:linear-gradient(90deg,var(--p-raised) 25%,var(--p-line) 50%,var(--p-raised) 75%);background-size:200% 100%;animation:p-sk 1.3s linear infinite;}
@keyframes p-sk{0%{background-position:100% 0;}100%{background-position:-100% 0;}}
@media (prefers-reduced-motion:reduce){.p-pl-busy::before,.p-sk{animation:none;}}
.p-pl-kicker{font-size:12px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--p-muted);}
.p-pl-table td,.p-pl-table th{font-size:14px;}
.p-pl-table tr[data-binding=true] td{background:var(--p-accent-soft);}
.p-plan-tips .p-pl-k{align-self:center;}
.p-lib .p-lib-tab{min-width:100px;height:34px;display:inline-flex;align-items:center;justify-content:center;border-radius:8px;color:var(--p-muted);font-size:14px;text-decoration:none;}
.p-lib .p-lib-tab[aria-selected=true]{background:var(--p-surface);color:var(--p-text);font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.12);}
html[data-theme=dark] .p-lib .p-lib-tab[aria-selected=true]{background:#3a352d;}
.p-aud-list{border:1px solid var(--p-line);border-radius:10px;background:var(--p-surface);overflow:auto;max-height:300px;}
.p-aud-opt{width:100%;text-align:left;min-height:52px;padding:8px 12px;border:0;border-top:1px solid var(--p-line);background:transparent;display:flex;align-items:center;gap:10px;cursor:pointer;}
.p-aud-opt:first-child{border-top:0;}
.p-aud-opt[aria-selected=true]{background:var(--p-accent-soft);}
.p-aud-dot{width:16px;height:16px;border-radius:50%;border:2px solid var(--p-line);flex:none;box-sizing:border-box;}
.p-aud-opt[aria-selected=true] .p-aud-dot{border-color:var(--p-accent);background:radial-gradient(var(--p-accent) 45%,transparent 50%);}
.p-aud-text{flex:1;min-width:0;}
.p-aud-title{display:block;font-weight:500;}
.p-aud-opt[aria-selected=true] .p-aud-title{font-weight:600;}
.p-aud-sub{display:block;font-size:13px;color:var(--p-muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.p-aud-foot{margin-top:6px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;font-size:13px;color:var(--p-muted);}
.p-aud-foot a{color:var(--p-accent-text);}
.p-aud-rough{display:block;margin-top:10px;padding:10px 12px;border-radius:10px;}
.p-aud-share{margin-top:12px;display:flex;align-items:center;gap:10px;flex-wrap:wrap;}
.p-plan-period{margin-top:10px;display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:14px;}
.p-plan-forecast{margin-top:10px;display:flex;flex-direction:column;gap:12px;border:1px solid var(--p-line);border-radius:10px;padding:14px 16px;background:var(--p-bg);}
.p-plan-inline{display:flex;align-items:center;gap:10px;flex-wrap:wrap;}
.p-note{font-size:14px;border-radius:8px;padding:6px 10px;display:inline-block;}
.p-note-warn{background:var(--p-wait-soft);color:var(--p-wait);}

/* ── the results view: every metric, one row each ── */
.p-res-table td{padding-top:8px;padding-bottom:8px;}
.p-res-group td{background:var(--p-bg);font-size:13px;padding-top:10px;padding-bottom:6px;cursor:default;}
.p-table tbody tr.p-res-group:hover td{background:var(--p-bg);}
.p-res-group-title{font-weight:600;color:var(--p-text);text-transform:uppercase;letter-spacing:.04em;font-size:12px;}
.p-res-name{font-weight:600;display:flex;align-items:center;gap:6px;overflow-wrap:anywhere;}
.p-res-caret{color:var(--p-muted);font-size:11px;width:10px;flex:none;}
.p-res-meta{font-family:'JetBrains Mono',ui-monospace,monospace;font-size:12px;color:var(--p-muted);margin:2px 0 0 16px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:380px;}
.p-res-dir-unset{color:var(--p-hold);}
.p-res-row.p-open td{background:var(--p-raised);}
.p-res-groups{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:10px 20px;border-bottom:1px solid var(--p-line);font-size:14px;}
.p-res-groups-label{color:var(--p-muted);font-size:13px;display:inline-flex;align-items:center;gap:4px;}
.p-res-arm{font-family:'JetBrains Mono',ui-monospace,monospace;font-size:13px;border:1px solid var(--p-line);border-radius:6px;padding:2px 8px;color:var(--p-muted);white-space:nowrap;}
.p-res-arm b{color:var(--p-text);font-weight:600;}
.p-res-arm-base{background:var(--p-raised);}
.p-res-th-sub{font-weight:400;font-size:11px;color:var(--p-muted);}
.p-res-change{font-size:15px;}
.p-res-range{font-size:12px;color:var(--p-muted);white-space:nowrap;}
.p-res-namecell{vertical-align:top !important;padding-top:12px !important;}
.p-res-more td{border-top:1px dashed var(--p-line);}
.p-res-ver .p-res-arm{color:var(--p-text);}
.p-res-subhead{display:flex;align-items:center;gap:12px;flex-wrap:wrap;justify-content:space-between;}
.p-table tbody tr.p-res-detail{cursor:default;}
.p-table tbody tr.p-res-detail:hover td{background:transparent;}
.p-res-detail>td{padding:0 !important;border-top:0;}
.p-res-box{border-left:3px solid var(--p-accent);margin:0 0 4px;padding:14px 20px 18px;background:var(--p-surface);display:flex;flex-direction:column;gap:14px;}
.p-res-desc{margin:0;font-size:14px;color:var(--p-muted);}
.p-res-versions{border:1px solid var(--p-line);border-radius:10px;}
.p-res-h3{margin:0;font-size:15px;font-weight:600;}
.p-res-sub{display:flex;flex-direction:column;gap:4px;}
.p-res-chart{margin-top:6px;}
.p-res-facts{border:1px solid var(--p-line);border-radius:10px;grid-template-columns:repeat(3,minmax(0,1fr));}
.p-res-facts>div:nth-child(-n+3){border-top:0;}
.p-res-why ul{margin:6px 0 0;padding-left:20px;font-size:14px;color:var(--p-muted);}

/* ── phone ── */
@media (max-width:860px){
  .p-header-in{padding:0 16px;gap:12px;min-height:56px;}
  .p-res-table thead{display:none;}
  .p-res-table,.p-res-table tbody{display:block;width:100%;}
  .p-res-table tr.p-res-row{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-areas:'name chip' 'ver ver' 'change bar';gap:6px 12px;align-items:center;padding:10px 16px;border-top:1px solid var(--p-line);}
  .p-res-table tr.p-res-row td{display:block;border:0;padding:0 !important;}
  .p-res-table tr.p-res-row td.p-res-namecell{grid-area:name;}
  .p-res-table tr.p-res-row td.p-res-ver{grid-area:ver;}
  .p-res-table tr.p-res-row td[data-label=Change]{grid-area:change;text-align:left;}
  .p-res-table tr.p-res-row td.p-res-barcell{display:block !important;grid-area:bar;justify-self:end;}
  .p-res-table tr.p-res-row td[data-label=Result]{grid-area:chip;justify-self:end;}
  .p-res-table tr.p-res-more{grid-template-areas:'ver chip' 'change bar';}
  .p-res-table tr.p-res-group,.p-res-table tr.p-res-detail{display:block;}
  .p-res-table tr.p-res-group td,.p-res-table tr.p-res-detail>td{display:block;}
  .p-res-meta{max-width:none;white-space:normal;}
  .p-res-facts{grid-template-columns:minmax(0,1fr);}
  .p-res-facts>div:nth-child(-n+3){border-top:1px solid var(--p-line);}
  .p-res-facts>div:first-child{border-top:0;}
  .p-res-box{padding:12px 14px 16px;}
  .p-cal-table thead{display:none;}
  .p-cal-table,.p-cal-table tbody,.p-cal-table tr{display:block;width:100%;}
  .p-cal-table tr:not(.p-cal-alt-row){display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:4px 12px;padding:12px 16px;border-top:1px solid var(--p-line);}
  .p-cal-table tbody tr:first-child{border-top:0;}
  .p-cal-table td,.p-table.p-cal-table td:first-child,.p-table.p-cal-table td:last-child{display:block;border:0;padding:0;text-align:left;width:auto;}
  .p-cal-table td:first-child{grid-column:1/-1;}
  .p-cal-table td[data-label]:not(:first-child)::before{content:attr(data-label);display:block;font-size:12px;color:var(--p-muted);font-family:'Schibsted Grotesk',system-ui,sans-serif;margin-bottom:2px;}
  .p-table.p-cal-table td.p-num{text-align:left;}
  .p-cal-table td:last-child{grid-column:1/-1;}
  .p-cal-table td:last-child::before{display:none!important;}
  .p-cal-table .p-cal-bar{width:100%;}
  .p-cal-table tr.p-cal-alt-row td{padding:0 16px 12px;}
  .p-cal-sum,.p-cal-empty,.p-cal-fam{padding:14px 16px;}
  .p-header .p-nav,.p-header .p-who,.p-hide-phone{display:none!important;}
  .p-main{padding:18px 16px calc(96px + env(safe-area-inset-bottom));}
  .p-notice{padding:0 16px;}
  .p-h1{font-size:24px;}
  .p-dock{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));position:fixed;left:0;right:0;bottom:0;z-index:20;
    background:var(--p-surface);border-top:1px solid var(--p-line);padding-bottom:env(safe-area-inset-bottom);}
  .p-dock a{min-height:56px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;font-size:12px;color:var(--p-muted);}
  .p-dock a[aria-current=page]{color:var(--p-accent-text);font-weight:600;}
  .p-dock a:hover{text-decoration:none;}
  .p-plan{grid-template-columns:minmax(0,1fr);}
  .p-pl{grid-template-columns:minmax(0,1fr);}
  .p-pl-stats{grid-template-columns:minmax(0,1fr) minmax(0,1fr);}
  .p-pl-actions{flex:1 1 100%;}
  .p-pl-actions>div{justify-content:flex-start!important;text-align:left!important;}
  .p-plan-row{grid-template-columns:minmax(0,1fr) minmax(0,1fr);}
  .p-plan-bar:not(:empty){display:flex;align-items:center;gap:8px;position:fixed;left:12px;right:12px;z-index:19;
    bottom:calc(64px + env(safe-area-inset-bottom));padding:10px 14px;border:1px solid var(--p-line);border-radius:12px;
    background:var(--p-surface);box-shadow:0 4px 16px rgba(0,0,0,.12);font-size:15px;}
  .p-plan-bar b{font-size:17px;}
  .p-plan{margin-bottom:64px;}
  .p-plan-bar .p-note{padding:2px 8px;font-size:13px;}
  .p-plan-row .p-field:first-child{grid-column:1/-1;}
  .p-plan-aside{position:static;}
  .p-grid3{grid-template-columns:minmax(0,1fr);}
  .p-dl{grid-template-columns:minmax(0,1fr);}
  .p-dl>div:nth-child(2){border-top:1px solid var(--p-line);}
  .p-side{max-width:none;position:static;max-height:60vh;}
  .p-cards{display:flex;flex-direction:column;gap:10px;}
  .p-toasts{right:12px;left:12px;bottom:calc(72px + env(safe-area-inset-bottom));}
  .p-filters .p-filter-extra,.p-filters .p-taghost{display:none!important;}
  .p-filters.p-open .p-taghost{display:flex!important;}
  .p-filters.p-open span.p-filter-extra{display:flex;flex-wrap:wrap;gap:8px;width:100%;}
  .p-filter-extra select{flex:1 1 140px;}
  .p-tagrow{flex-wrap:nowrap!important;overflow-x:auto;scrollbar-width:none;padding-bottom:2px;}
  .p-list-tools{display:none!important;}
  .p-status-tabs .p-tabs{border-bottom:0;gap:6px;margin:0 -16px;padding:0 16px 2px;}
  .p-status-tabs .p-tab{min-height:40px;border:1px solid var(--p-line);border-radius:999px;margin-bottom:0;padding:0 12px;}
  .p-status-tabs .p-tab[aria-selected=true]{border-color:var(--p-accent);background:var(--p-raised);}
  .p-cards .p-mcard{padding:12px 14px;border-radius:12px;}
  .p-list-card{border:0!important;background:transparent!important;}
  .p-list-card .p-foot{border-top:0;padding:4px 2px;}
  .p-tagrow>*{flex:0 0 auto;}
  .p-card-head{padding:12px 16px;}
  .p-card-head h2{white-space:nowrap;}
  .p-seg{max-width:100%;overflow-x:auto;flex-wrap:nowrap;scrollbar-width:none;}
  .p-seg button{white-space:nowrap;flex:0 0 auto;}
  .p-verdict-word{font-size:22px;}
  .p-arm{flex-wrap:nowrap;font-size:13px;}
  .p-arm .p-mono{min-width:64px;}
}
.p-filter-extra{display:contents;}
.p-filter-row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;}
.p-filter-search{flex:0 1 290px;min-width:200px;}
.p-taghost{display:flex;gap:8px;flex-wrap:wrap;align-items:center;flex:1 1 auto;min-width:0;}
.p-select-compact{width:auto;max-width:240px;field-sizing:content;padding-right:8px;}
.p-filter-extra .p-select-compact{flex:none;}
@media (max-width:860px){
  .p-filter-search{flex:1 1 160px;min-width:0;}
  .p-taghost{flex:1 1 100%;}
  .p-mcard-top{flex-wrap:wrap;}
}
.p-phone-only{display:none!important;}
.p-mcard{display:block;border:1px solid var(--p-line);border-radius:14px;background:var(--p-surface);padding:14px 16px;}
.p-mcard:hover{text-decoration:none!important;background:var(--p-raised);}
@media (min-width:861px){.p-cards{display:none;}}
@media (max-width:860px){.p-desktop-only{display:none!important;}}
@media (max-width:860px){.p-phone-only{display:inline-flex!important;}}
@media print{.p-header,.p-dock,.p-btn,.p-menu{display:none!important;}}
`;
