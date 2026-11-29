(() => {
  "use strict";
  const { $, deNum, dePct, escapeHtml, setStand, loadJSON } = window.MTS;

  const PERIODS = [
    { id: "1w", label: "1 Woche", sessions: 5 },
    { id: "4w", label: "4 Wochen", sessions: 20 },
  ];
  const UNITS = [
    { id: "usd", label: "USD" },
    { id: "pct", label: "% AUM" },
  ];

  let rows = [];
  let asof = null;
  let period = "1w";
  let unit = "usd";

  function deDate(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || "");
    return m ? `${m[3]}.${m[2]}.${m[1]}` : (iso || "–");
  }

  function parseNum(v) {
    if (v == null || v === "") return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }

  function parseCsv(text) {
    const lines = text.replace(/^\uFEFF/, "").trim().split(/\r?\n/);
    if (lines.length < 2) return [];
    const headers = lines[0].split(",");
    return lines.slice(1).map((line) => {
      const cols = line.split(",");
      const row = {};
      headers.forEach((h, i) => { row[h] = cols[i] == null ? "" : cols[i]; });
      row.shares = parseNum(row.shares);
      row.nav = parseNum(row.nav);
      row.aum_usd = parseNum(row.aum_usd);
      row.close = parseNum(row.close);
      row.delta_shares = parseNum(row.delta_shares);
      row.flow_usd = parseNum(row.flow_usd);
      row.flow_pct_aum = parseNum(row.flow_pct_aum);
      return row;
    }).filter((r) => r.date && r.ticker);
  }

  function moneyFlow(usd) {
    if (usd == null || Number.isNaN(usd)) return "–";
    const sign = usd > 0 ? "+" : usd < 0 ? "−" : "";
    const abs = Math.abs(usd);
    if (abs >= 1e9) return `${sign}${deNum(abs / 1e9, 2)} Mrd. USD`;
    if (abs >= 1e6) return `${sign}${deNum(abs / 1e6, 1)} Mio. USD`;
    return `${sign}${deNum(abs, 0)} USD`;
  }

  function byTicker(all) {
    const map = new Map();
    for (const row of all) {
      if (!map.has(row.ticker)) map.set(row.ticker, []);
      map.get(row.ticker).push(row);
    }
    for (const list of map.values()) list.sort((a, b) => a.date.localeCompare(b.date));
    return map;
  }

  function windowFor(list, sessions) {
    if (!list.length) return null;
    const end = list[list.length - 1].date;
    const slice = list.slice(-sessions);
    const startIdx = list.length - slice.length;
    const prev = startIdx > 0 ? list[startIdx - 1] : null;
    let flow = 0;
    let flowDays = 0;
    for (const row of slice) {
      if (row.flow_usd == null) continue;
      flow += row.flow_usd;
      flowDays += 1;
    }
    const navEnd = slice[slice.length - 1].nav ?? slice[slice.length - 1].close;
    const navStart = prev ? (prev.nav ?? prev.close) : (slice[0].nav ?? slice[0].close);
    const aumBase = prev && prev.aum_usd ? prev.aum_usd : slice[0].aum_usd;
    const px = navStart && navEnd ? (navEnd / navStart - 1) * 100 : null;
    const flowPct = aumBase ? (100 * flow / aumBase) : null;
    return {
      ticker: slice[0].ticker,
      name: slice[0].name,
      flow,
      flowPct,
      flowDays,
      sessions: slice.length,
      px,
      start: (prev || slice[0]).date,
      end,
      aum: slice[slice.length - 1].aum_usd,
    };
  }

  function currentWindows() {
    const sessions = PERIODS.find((p) => p.id === period).sessions;
    const groups = byTicker(rows);
    const out = [];
    for (const list of groups.values()) {
      const stats = windowFor(list, sessions);
      if (stats) out.push(stats);
    }
    out.sort((a, b) => b.flow - a.flow);
    return out;
  }

  function switcher(items, current, attr) {
    return `<div class="chip-row" role="group">${items.map((it) =>
      `<button type="button" class="chip${it.id === current ? " is-on" : ""}" data-${attr}="${it.id}">${escapeHtml(it.label)}</button>`
    ).join("")}</div>`;
  }

  function barValue(item) {
    return unit === "pct" ? item.flowPct : item.flow;
  }

  function formatValue(item) {
    if (unit === "pct") return item.flowPct == null ? "–" : dePct(item.flowPct);
    return moneyFlow(item.flow);
  }

  function barsHtml(items) {
    const vals = items.map(barValue).filter((v) => v != null);
    const maxAbs = Math.max(1e-9, ...vals.map((v) => Math.abs(v)));
    const rowsHtml = items.map((item) => {
      const raw = barValue(item);
      const pct = raw == null ? 0 : (Math.abs(raw) / maxAbs) * 50;
      const side = raw == null || raw === 0 ? "" : raw > 0 ? "is-in" : "is-out";
      const style = raw == null || raw === 0
        ? ""
        : raw > 0
          ? `left:50%;width:${pct}%`
          : `right:50%;width:${pct}%`;
      return `<div class="flow-row">
        <div class="flow-meta">
          <span class="flow-name">${escapeHtml(item.name)}</span>
          <span class="flow-ticker">${escapeHtml(item.ticker)}</span>
          <span class="flow-val ${side}">${formatValue(item)}</span>
        </div>
        <div class="flow-track" aria-hidden="true">
          <i class="flow-zero"></i>
          <i class="flow-fill ${side}" style="${style}"></i>
        </div>
      </div>`;
    }).join("");
    return `<div class="flow-bars">${rowsHtml}</div>`;
  }

  function quadrantOf(item) {
    const up = (item.px || 0) >= 0;
    const inn = (item.flow || 0) >= 0;
    if (up && inn) return "up-in";
    if (up && !inn) return "up-out";
    if (!up && inn) return "down-in";
    return "down-out";
  }

  function matrixHtml(items) {
    const cells = {
      "up-out": { title: "Kurs steigt, ETF-Geld fließt ab", hint: "Steigt ohne ETF-Zufluss" },
      "up-in": { title: "Kurs steigt, ETF-Geld fließt zu", hint: "Steigt mit ETF-Zufluss" },
      "down-out": { title: "Kurs fällt, ETF-Geld fließt ab", hint: "Fällt mit ETF-Abfluss" },
      "down-in": { title: "Kurs fällt, ETF-Geld fließt zu", hint: "Fällt trotz ETF-Zufluss" },
    };
    const groups = { "up-out": [], "up-in": [], "down-out": [], "down-in": [] };
    for (const item of items) groups[quadrantOf(item)].push(item);
    const cell = (key) => {
      const chips = groups[key].map((item) => {
        const px = item.px == null ? "–" : dePct(item.px);
        return `<span class="matrix-chip ${quadrantOf(item)}">
          <strong>${escapeHtml(item.name)}</strong>
          <span>${px}</span>
        </span>`;
      }).join("") || `<span class="matrix-empty">Keine Sektoren</span>`;
      return `<section class="matrix-cell ${key}">
        <h3>${escapeHtml(cells[key].title)}</h3>
        <p class="matrix-hint">${escapeHtml(cells[key].hint)}</p>
        <div class="matrix-chips">${chips}</div>
      </section>`;
    };
    return `<div class="matrix" role="group" aria-label="Umschichtungs-Matrix">
      <p class="matrix-axis-x" aria-hidden="true"><span>Abfluss</span><span>Zufluss</span></p>
      <div class="matrix-grid">
        ${cell("up-out")}${cell("up-in")}${cell("down-out")}${cell("down-in")}
      </div>
    </div>`;
  }

  function render() {
    const items = currentWindows();
    const periodLabel = PERIODS.find((p) => p.id === period).label;
    const gap = asof && asof < "2026-11-27"
      ? `<p class="note">Der Freitag 27.11.2026 ist in der SSGA-Datei noch nicht enthalten. Die Werte gelten bis ${deDate(asof)}.</p>`
      : "";
    $("#app").innerHTML = `
      <p class="scope-banner">Gemessen werden nur Zu- und Abflüsse der 11 SPDR-Sektor-ETFs (XLK, XLF …), nicht der gesamte Markt.</p>
      <div class="tool-row flow-tools">
        ${switcher(PERIODS, period, "period")}
        ${switcher(UNITS, unit, "unit")}
      </div>
      <p class="note">Stand der Flüsse: <strong>${deDate(asof)}</strong> · ${periodLabel} = Summe der offiziellen Handelstage in diesem Fenster.</p>
      ${gap}
      <div class="flow-board">
      <section class="card flow-card">
        <p class="kicker">Sektor-ETF-Flüsse</p>
        ${items.length ? barsHtml(items) : `<p class="empty">Keine Flussdaten vorhanden.</p>`}
      </section>
      <section class="card matrix-card">
        <p class="kicker">Umschichtungs-Matrix</p>
        <p class="note">Kursänderung und Fluss der SPDR-Sektor-ETFs.</p>
        ${items.length ? matrixHtml(items) : ""}
      </section>
      </div>
      <p class="source-note">Quelle: SSGA, 11 SPDR-Sektor-ETFs; Fluss = Anteilsänderung × NAV; keine Anlageberatung.</p>`;
  }

  document.addEventListener("click", (e) => {
    const periodBtn = e.target.closest("[data-period]");
    if (periodBtn) {
      period = periodBtn.dataset.period;
      render();
      return;
    }
    const unitBtn = e.target.closest("[data-unit]");
    if (unitBtn) {
      unit = unitBtn.dataset.unit;
      render();
    }
  });

  async function start() {
    try {
      const res = await fetch(`data/flows/sector_etf_flows.csv?t=${Date.now()}`, { cache: "no-store" });
      if (!res.ok) throw new Error(`flows csv (${res.status})`);
      rows = parseCsv(await res.text());
      asof = rows.reduce((m, r) => (r.date > m ? r.date : m), "");
      setStand({ stand: { label: `US-Schluss ${deDate(asof)}` } });
      render();
    } catch (err) {
      console.error(err);
      $("#app").innerHTML = `<p class="error">Die Flussdaten konnten nicht geladen werden.</p>`;
    }
  }
  start();
})();
