(() => {
  "use strict";
  const { $, deNum, dePct, escapeHtml, setStand, loadJSON } = window.MTS;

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
    const lines = String(text).replace(/^\uFEFF/, "").trim().split(/\r?\n/);
    if (lines.length < 2) return [];
    const headers = lines[0].split(",");
    return lines.slice(1).map((line) => {
      const cols = line.split(",");
      const row = {};
      headers.forEach((h, i) => { row[h] = cols[i] == null ? "" : cols[i]; });
      ["shares", "nav", "aum_usd", "close", "delta_shares", "flow_usd", "flow_pct_aum"].forEach((k) => {
        row[k] = parseNum(row[k]);
      });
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

  function moneyPx(x) {
    if (x == null) return "–";
    const nd = x < 1 ? 4 : x < 100 ? 2 : 2;
    return deNum(x, nd);
  }

  function chg(v) {
    if (v == null) return "–";
    const cls = v > 0 ? "is-up" : v < 0 ? "is-down" : "";
    return `<span class="${cls}">${dePct(v)}</span>`;
  }

  function clip(x, lo, hi) {
    return Math.max(lo, Math.min(hi, x));
  }

  // Tickers in data/stocks.json use aktie.html; others open TradingView on chart.html.
  const STOCK_PAGE = new Set(["COIN", "MSTR"]);
  const CHART_SYM = {
    BTC: "BINANCE:BTCUSDT",
    ETH: "BINANCE:ETHUSDT",
    SOL: "BINANCE:SOLUSDT",
    XRP: "BINANCE:XRPUSDT",
    BNB: "BINANCE:BNBUSDT",
    DOGE: "BINANCE:DOGEUSDT",
    ADA: "BINANCE:ADAUSDT",
    AVAX: "BINANCE:AVAXUSDT",
    LINK: "BINANCE:LINKUSDT",
    TRX: "BINANCE:TRXUSDT",
    MARA: "NASDAQ:MARA",
    RIOT: "NASDAQ:RIOT",
  };

  function rowHref(row) {
    const id = row.id || row.ticker;
    if (!id) return null;
    if (STOCK_PAGE.has(id)) return `aktie.html?t=${encodeURIComponent(id)}`;
    const sym = CHART_SYM[id];
    if (!sym) return null;
    return `chart.html?sym=${encodeURIComponent(sym)}&t=${encodeURIComponent(id)}&back=krypto.html`;
  }

  function tableHtml(title, rows, kicker) {
    const body = rows.map((r) => {
      const href = rowHref(r);
      const name = `<strong>${escapeHtml(r.name)}</strong> <span class="muted">${escapeHtml(r.id || r.ticker)}</span>`;
      const label = href
        ? `<a class="crypto-row-link" href="${escapeHtml(href)}">${name}<span class="row-go" aria-hidden="true">›</span></a>`
        : name;
      return `
      <tr class="${href ? "is-link" : ""}">
        <th scope="row">${label}</th>
        <td class="num">${moneyPx(r.price)}</td>
        <td class="num">${chg(r.d1)}</td>
        <td class="num">${chg(r.w1)}</td>
        <td class="num">${chg(r.m1)}</td>
        <td class="num">${chg(r.ytd)}</td>
      </tr>`;
    }).join("");
    return `<section class="card crypto-card">
      <p class="kicker">${escapeHtml(kicker || title)}</p>
      <div class="crypto-scroll">
        <table class="crypto-table">
          <thead>
            <tr>
              <th>Name</th>
              <th class="num">Kurs USD</th>
              <th class="num">1 Tag</th>
              <th class="num">1 Woche</th>
              <th class="num">1 Monat</th>
              <th class="num">Jahr</th>
            </tr>
          </thead>
          <tbody>${body}</tbody>
        </table>
      </div>
    </section>`;
  }

  function etfBox(cryptoFlows) {
    if (!cryptoFlows.length) {
      return `<section class="card">
        <p class="kicker">Krypto-ETF-Flüsse (nur IBIT, ETHA)</p>
        <p class="empty">Daten werden gesammelt.</p>
        <p class="note">Nur IBIT und ETHA (iShares), nicht alle Krypto-ETFs. Sobald mindestens zwei offizielle Stichtage vorliegen, erscheint der Fluss (Anteilsänderung × Preis).</p>
      </section>`;
    }
    const byT = {};
    for (const row of cryptoFlows) {
      if (!byT[row.ticker] || row.date > byT[row.ticker].date) byT[row.ticker] = row;
    }
    const tickers = ["IBIT", "ETHA"];
    const cards = tickers.map((t) => {
      const row = byT[t];
      if (!row) {
        return `<div class="etf-flow-item"><h3>${t}</h3><p class="empty">Daten werden gesammelt.</p></div>`;
      }
      const hasFlow = row.flow_usd != null;
      return `<div class="etf-flow-item">
        <h3>${escapeHtml(t)} · ${escapeHtml(row.name || "")}</h3>
        <p class="note">Stand ${deDate(row.date)}</p>
        <p class="etf-shares">${row.shares != null ? `${deNum(row.shares / 1e6, 2)} Mio. Anteile` : "Anteile: –"}</p>
        ${hasFlow
          ? `<p class="hero-pct ${row.flow_usd >= 0 ? "is-up" : "is-down"}">${moneyFlow(row.flow_usd)}</p>
             <p class="note">${row.flow_pct_aum == null ? "" : dePct(row.flow_pct_aum) + " der Fondsgröße"}</p>`
          : `<p class="empty">Daten werden gesammelt.</p>
             <p class="note">Erstes offizielles Datum ist da, für einen Tagesfluss fehlt noch der Vergleichstag.</p>`}
      </div>`;
    }).join("");
    return `<section class="card">
      <p class="kicker">Krypto-ETF-Flüsse (nur IBIT, ETHA)</p>
      <div class="etf-flow-grid">${cards}</div>
      <p class="note">Nur IBIT und ETHA (iShares), nicht alle Krypto-ETFs. Fluss = Anteilsänderung × NAV bzw. Kurs.</p>
    </section>`;
  }

  function riskBarometer(crypto, cryptoFlows, sectorFlows) {
    const btc = (crypto.coins || []).find((c) => c.id === "BTC");
    const btcRet = btc && btc.w1 != null ? btc.w1 : null;
    // 1-week XLK flow % AUM
    const xlk = (sectorFlows || []).filter((r) => r.ticker === "XLK").sort((a, b) => a.date.localeCompare(b.date));
    let itFlowPct = null;
    if (xlk.length >= 2) {
      const slice = xlk.slice(-5);
      const prev = xlk[Math.max(0, xlk.length - slice.length - 1)];
      const flow = slice.reduce((s, r) => s + (r.flow_usd || 0), 0);
      const aum = (prev && prev.aum_usd) || slice[0].aum_usd;
      if (aum) itFlowPct = 100 * flow / aum;
    }
    const cryptoEtf = (cryptoFlows || []).slice().sort((a, b) => a.date.localeCompare(b.date));
    let etfFlowPct = null;
    const byDate = {};
    for (const r of cryptoEtf) {
      if (r.flow_usd == null || r.aum_usd == null) continue;
      if (!byDate[r.date]) byDate[r.date] = { flow: 0, aum: 0 };
      byDate[r.date].flow += r.flow_usd;
      byDate[r.date].aum += r.aum_usd;
    }
    const etfDates = Object.keys(byDate).sort();
    if (etfDates.length) {
      const last = byDate[etfDates[etfDates.length - 1]];
      if (last.aum) etfFlowPct = 100 * last.flow / last.aum;
    }

    const parts = [];
    if (btcRet != null) {
      parts.push({
        name: "BTC-Trend (1 Woche)",
        raw: btcRet,
        score: Math.round(clip(50 + 50 * clip(btcRet / 8, -1, 1), 0, 100)),
        label: dePct(btcRet),
      });
    }
    if (etfFlowPct != null) {
      parts.push({
        name: "Krypto-ETF-Fluss (nur IBIT, ETHA)",
        raw: etfFlowPct,
        score: Math.round(clip(50 + 50 * clip(etfFlowPct / 1.0, -1, 1), 0, 100)),
        label: dePct(etfFlowPct),
      });
    }
    if (itFlowPct != null) {
      parts.push({
        name: "IT-ETF-Fluss (nur XLK, 1 Woche)",
        raw: itFlowPct,
        score: Math.round(clip(50 + 50 * clip(itFlowPct / 1.0, -1, 1), 0, 100)),
        label: dePct(itFlowPct),
      });
    }

    const zones = [
      { lo: 0, hi: 20, name: "Risiko aus", color: "#ff3b5c" },
      { lo: 20, hi: 40, name: "Eher aus", color: "#f08c50" },
      { lo: 40, hi: 60, name: "Ausgewogen", color: "#e9c46a" },
      { lo: 60, hi: 80, name: "Eher an", color: "#80f000" },
      { lo: 80, hi: 101, name: "Risiko an", color: "#2cff8a" },
    ];

    if (!parts.length) {
      return `<section class="card">
        <p class="kicker">Risiko-Barometer</p>
        <p class="empty">Noch nicht genug Daten für eine Beschreibung.</p>
      </section>`;
    }
    const score = Math.round(parts.reduce((s, p) => s + p.score, 0) / parts.length);
    const zone = zones.find((z) => score >= z.lo && score < z.hi) || zones[2];
    const missingEtf = etfFlowPct == null;
    const rows = parts.map((p) => `<p class="note"><strong>${escapeHtml(p.name)}:</strong> ${p.label} · Teilwert ${p.score}/100</p>`).join("");
    return `<section class="card risk-card">
      <p class="kicker">Risiko-Barometer</p>
      <div class="gauge-wrap">
        ${gaugeSVG(score, zone.color)}
        <p class="baro-score">${score}</p>
        <p class="baro-of">von 100</p>
        <span class="zone-pill" style="color:${zone.color}">${escapeHtml(zone.name)}</span>
      </div>
      ${rows}
      ${missingEtf ? `<p class="note">IBIT/ETHA-Fluss noch ohne Historie. Die Anzeige nutzt vorerst den BTC-Trend und den XLK-Fluss.</p>` : ""}
      <p class="note">Rein beschreibend aus BTC-Trend, IBIT/ETHA-Fluss und XLK-Fluss. Keine Prognose. Die ETF-Flüsse gelten nur für diese Fonds, nicht für den gesamten Markt.</p>
    </section>`;
  }

  function gaugeSVG(score, color) {
    const cx = 140, cy = 130, r = 108, w = 16;
    const ang = (t) => Math.PI * (1 - t / 100);
    const pt = (t, rad) => [cx + rad * Math.cos(ang(t)), cy - rad * Math.sin(ang(t))];
    const arc = (a, b, rad) => {
      const [sx, sy] = pt(a, rad);
      const [ex, ey] = pt(b, rad);
      const large = b - a > 50 ? 1 : 0;
      return `M ${sx} ${sy} A ${rad} ${rad} 0 ${large} 1 ${ex} ${ey}`;
    };
    const [bx, by] = pt(score, 18);
    const [tx, ty] = pt(score, r - 6);
    const a = ang(score);
    const lx = cx + (r - 12) * Math.cos(a + 0.11);
    const ly = cy - (r - 12) * Math.sin(a + 0.11);
    const rx = cx + (r - 12) * Math.cos(a - 0.11);
    const ry = cy - (r - 12) * Math.sin(a - 0.11);
    const segs = [
      [0, 20, "#ff3b5c"],
      [20, 40, "#f08c50"],
      [40, 60, "#e9c46a"],
      [60, 80, "#80f000"],
      [80, 100, "#2cff8a"],
    ].map(([a0, a1, c]) => `<path d="${arc(a0, a1, r)}" fill="none" stroke="${c}" stroke-width="${w}"></path>`).join("");
    return `<svg class="gauge" viewBox="0 0 280 150" role="img" aria-label="Risiko-Barometer ${score} von 100">
      <path d="${arc(0, 100, r)}" fill="none" stroke="#3a3e44" stroke-width="${w}"/>
      ${segs}
      <line x1="${bx}" y1="${by}" x2="${tx}" y2="${ty}" stroke="#eceff1" stroke-width="2" stroke-linecap="round"/>
      <polygon points="${tx.toFixed(1)},${ty.toFixed(1)} ${lx.toFixed(1)},${ly.toFixed(1)} ${rx.toFixed(1)},${ry.toFixed(1)}" fill="#eceff1"/>
      <circle cx="${cx}" cy="${cy}" r="6" fill="#eceff1"/>
      <circle cx="${cx}" cy="${cy}" r="2.5" fill="#262a30"/>
    </svg>`;
  }

  async function loadCsv(path) {
    const res = await fetch(`${path}?t=${Date.now()}`, { cache: "no-store" });
    if (res.status === 404) return [];
    if (!res.ok) throw new Error(`${path} (${res.status})`);
    return parseCsv(await res.text());
  }

  async function start() {
    try {
      const [crypto, cryptoFlows, sectorFlows] = await Promise.all([
        loadJSON("data/crypto.json"),
        loadCsv("data/flows/crypto_etf_flows.csv").catch(() => []),
        loadCsv("data/flows/sector_etf_flows.csv").catch(() => []),
      ]);
      setStand({ stand: { label: (crypto.stand && crypto.stand.label) || ("US-Schluss " + deDate(crypto.asof_date)) } });
      const asof = crypto.asof_date;
      $("#app").innerHTML = `
        <p class="scope-banner">Die ETF-Flüsse gelten nur für IBIT und ETHA sowie für den IT-Sektor-ETF XLK, nicht für den gesamten Markt.</p>
        <p class="note">Stichtag: <strong>US-Schluss ${deDate(asof)}</strong>. ${escapeHtml(crypto.stand_note || "")}</p>
        <div class="krypto-layout">
          ${tableHtml("Coins", crypto.coins || [], "Coins")}
          <div class="krypto-side">
            ${tableHtml("Krypto-Aktien", crypto.stocks || [], "Krypto-Aktien")}
            ${etfBox(cryptoFlows)}
            ${riskBarometer(crypto, cryptoFlows, sectorFlows)}
          </div>
        </div>
        <p class="source-note">Quelle: Yahoo Finance (Kurse zum US-Schluss); XLK-Fluss SSGA (SPDR-IT-ETF); IBIT/ETHA iShares. Keine Anlageberatung.</p>`;
    } catch (err) {
      console.error(err);
      $("#app").innerHTML = `<p class="error">Die Krypto-Daten konnten nicht geladen werden.</p>`;
    }
  }
  start();
})();
