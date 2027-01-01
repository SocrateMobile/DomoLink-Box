/**
 * DomoLink Box — Unified ISP Router Admin Panel (Freebox, Livebox, Bbox, SFR Box)
 * Zero external CDN dependencies. Strict _escapeHtml() sanitization on all dynamic strings.
 */
import { buildWifiQrPayload, renderQrSvg } from "./qrcode-local.js";
import { renderHardwareSvg } from "./hardware-icons.js";

const OPERATOR_THEMES = {
  freebox: { label: "Freebox", accent: "#ef4444", glow: "rgba(239, 68, 68, 0.22)", badge: "FREE" },
  livebox: { label: "Orange Livebox", accent: "#f97316", glow: "rgba(249, 115, 22, 0.22)", badge: "ORANGE" },
  bbox: { label: "Bouygues Bbox", accent: "#06b6d4", glow: "rgba(6, 182, 212, 0.22)", badge: "BOUYGUES" },
  sfr: { label: "SFR Box", accent: "#e11d48", glow: "rgba(225, 29, 72, 0.22)", badge: "SFR" },
  huawei_lte: { label: "Huawei 4G/5G", accent: "#ef4444", glow: "rgba(239, 68, 68, 0.22)", badge: "HUAWEI" },
  zte_lte: { label: "ZTE 4G/5G", accent: "#0ea5e9", glow: "rgba(14, 165, 233, 0.22)", badge: "ZTE" },
  teltonika: { label: "Teltonika RUT", accent: "#2563eb", glow: "rgba(37, 99, 235, 0.22)", badge: "TELTONIKA" },
  glinet: { label: "GL.iNet 4G/5G", accent: "#10b981", glow: "rgba(16, 185, 129, 0.22)", badge: "GL.INET" },
  mikrotik: { label: "MikroTik LTE/5G", accent: "#f59e0b", glow: "rgba(245, 158, 11, 0.22)", badge: "MIKROTIK" },
  alcatel_tcl: { label: "Alcatel / TCL", accent: "#3b82f6", glow: "rgba(59, 130, 246, 0.22)", badge: "TCL / ALCATEL" },
  nokia_fastmile: { label: "Nokia FastMile", accent: "#1d4ed8", glow: "rgba(29, 78, 216, 0.22)", badge: "NOKIA" },
  tplink_lte: { label: "TP-Link 4G/5G", accent: "#14b8a6", glow: "rgba(20, 184, 166, 0.22)", badge: "TP-LINK" },
  netgear_lte: { label: "Netgear 4G/5G", accent: "#8b5cf6", glow: "rgba(139, 92, 246, 0.22)", badge: "NETGEAR" },
  unifi: { label: "Ubiquiti UniFi", accent: "#0559c9", glow: "rgba(5, 89, 201, 0.24)", badge: "UNIFI" },
};

function _escapeHtml(val) {
  if (val === null || val === undefined) return "";
  return String(val)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function _formatRate(kbps) {
  const n = Number(kbps) || 0;
  if (n >= 1000000) return `${(n / 1000000).toFixed(2)} Gb/s`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)} Mb/s`;
  return `${n.toFixed(0)} kb/s`;
}

function _formatUptime(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  if (!s) return "—";
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}j ${h}h ${m}m`;
  return `${h}h ${m}m`;
}

function _formatLinkSpeed(mbps) {
  const n = Number(mbps) || 0;
  if (!n) return "";
  if (n >= 1000) {
    const gbps = n / 1000;
    return Number.isInteger(gbps) ? `${gbps} Gb/s` : `${gbps.toFixed(1)} Gb/s`;
  }
  return `${n} Mb/s`;
}

function _renderConnBadge(h) {
  const ctype = String(h.connection_type || "unknown").toLowerCase();
  const ptype = String(h.port_type || "").toLowerCase();
  if (ctype === "wifi") {
    const wifiSvg = `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2" stroke-linecap="round" style="vertical-align:middle;margin-right:5px;"><path d="M5 12.55a11 11 0 0 1 14.08 0"/><path d="M8.53 16.11a6 6 0 0 1 6.95 0"/><circle cx="12" cy="20" r="1" fill="#38bdf8"/></svg>`;
    const std = h.wifi_standard ? _escapeHtml(h.wifi_standard) : "Wi-Fi";
    const band = h.wifi_band ? ` • ${_escapeHtml(h.wifi_band)}` : "";
    return `${wifiSvg}<span>${std}${band}</span>`;
  }
  if (ctype === "ethernet") {
    const isSfp = ptype === "sfp" || ptype === "sfp+";
    const portLabel = ptype === "sfp+" ? "SFP+" : (ptype === "sfp" ? "SFP" : "RJ45");
    const color = isSfp ? "#a78bfa" : "#34d399";
    const ethSvg = isSfp
      ? `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="${color}" stroke-width="2" style="vertical-align:middle;margin-right:5px;"><rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 10h10M7 14h6"/></svg>`
      : `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="${color}" stroke-width="2" style="vertical-align:middle;margin-right:5px;"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M8 4v4M12 4v4M16 4v4"/></svg>`;
    const sp = _formatLinkSpeed(h.link_speed_mbps);
    return `${ethSvg}<span>${sp ? `${_escapeHtml(sp)} ` : ""}${portLabel}</span>`;
  }
  return `<span style="color:#8b949e">Inconnu</span>`;
}

function _renderWifiQuality(rssi) {
  if (rssi === null || rssi === undefined) return "—";
  const v = Number(rssi);
  let label = "Faible";
  let color = "#f87171";
  if (v >= -55) {
    label = "Excellent";
    color = "#34d399";
  } else if (v >= -68) {
    label = "Bon";
    color = "#38bdf8";
  } else if (v >= -78) {
    label = "Moyen";
    color = "#fbbf24";
  }
  return `<span>${_escapeHtml(v)} dBm</span><span class="badge-link" style="color:${color}">${label}</span>`;
}

function _renderBandwidthSparkline(history, accent) {
  const pts = Array.isArray(history) ? history : [];
  if (pts.length < 2) {
    return '<div class="sub" style="padding:14px 0;">Collecte de l\'historique en cours (quelques polls requis)...</div>';
  }
  const w = 520;
  const h = 76;
  const maxVal = Math.max(
    100,
    ...pts.map((p) => Math.max(Number(p.down_kbps) || 0, Number(p.up_kbps) || 0))
  );
  const toPoly = (key) =>
    pts
      .map((p, i) => {
        const x = ((i / (pts.length - 1)) * w).toFixed(1);
        const y = (h - 6 - ((Number(p[key]) || 0) / maxVal) * (h - 14)).toFixed(1);
        return `${x},${y}`;
      })
      .join(" ");
  return `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:82px;display:block;margin-top:8px;" preserveAspectRatio="none">
      <polyline fill="none" stroke="${accent}" stroke-width="2" points="${toPoly("down_kbps")}" />
      <polyline fill="none" stroke="#34d399" stroke-width="1.6" stroke-dasharray="4 3" points="${toPoly("up_kbps")}" />
    </svg>
    <div class="sub" style="display:flex;justify-content:space-between;margin-top:4px;">
      <span>━ Descendant (DL) &nbsp; ┅ Montant (UL)</span>
      <span>Pic : ${_escapeHtml(_formatRate(maxVal))} (${pts.length} pts)</span>
    </div>
  `;
}

function _renderPingSparkline(history) {
  const pts = (Array.isArray(history) ? history : []).filter(
    (p) => p && p.ping_ms !== null && p.ping_ms !== undefined && !Number.isNaN(Number(p.ping_ms))
  );
  if (pts.length < 2) {
    return '<div class="sub" style="padding:10px 0;">Historique ping en cours de collecte...</div>';
  }
  const w = 520;
  const h = 62;
  const vals = pts.map((p) => Number(p.ping_ms));
  const minPing = Math.min(...vals);
  const maxPing = Math.max(30, ...vals);
  const avgPing = vals.reduce((a, b) => a + b, 0) / vals.length;
  const poly = pts
    .map((p, i) => {
      const x = ((i / (pts.length - 1)) * w).toFixed(1);
      const y = (h - 6 - ((Number(p.ping_ms) / maxPing) * (h - 14))).toFixed(1);
      return `${x},${y}`;
    })
    .join(" ");
  return `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:66px;display:block;margin-top:8px;" preserveAspectRatio="none">
      <polyline fill="none" stroke="#34d399" stroke-width="2" points="${poly}" />
    </svg>
    <div class="sub" style="display:flex;justify-content:space-between;margin-top:4px;flex-wrap:wrap;gap:6px;">
      <span>Min : ${_escapeHtml(minPing.toFixed(1))} ms • Moy : ${_escapeHtml(avgPing.toFixed(1))} ms</span>
      <span>Max : ${_escapeHtml(maxPing.toFixed(1))} ms (${pts.length} pts)</span>
    </div>
  `;
}

function _renderRateBar(rateKbps, maxKbps, color) {
  const maxN = Number(maxKbps) || 0;
  if (maxN <= 0) return "";
  const pct = Math.min(100, Math.max(0, Math.round(((Number(rateKbps) || 0) / maxN) * 100)));
  return `
    <div style="margin-top:8px;">
      <div style="display:flex;justify-content:space-between;font-size:11px;color:#8b949e;margin-bottom:4px;">
        <span>Utilisation</span>
        <strong style="color:var(--text);">${pct} %</strong>
      </div>
      <div style="height:6px;border-radius:999px;background:rgba(255,255,255,0.08);overflow:hidden;">
        <div style="height:100%;width:${pct}%;background:${color};border-radius:999px;transition:width 0.3s ease;"></div>
      </div>
    </div>
  `;
}

function _assessOpticalQuality(rx, tx) {
  const rxVal = rx !== null && rx !== undefined && rx !== "" ? Number(rx) : null;
  const txVal = tx !== null && tx !== undefined && tx !== "" ? Number(tx) : null;
  let label = "Inconnu";
  let color = "#8b949e";
  let pct = 0;

  if (rxVal !== null && !Number.isNaN(rxVal)) {
    if (rxVal <= -8 && rxVal >= -22) {
      label = "Excellent";
      color = "#34d399";
      pct = 92;
    } else if (rxVal < -22 && rxVal >= -25) {
      label = "Bon";
      color = "#38bdf8";
      pct = 70;
    } else if (rxVal < -25 && rxVal >= -28) {
      label = "Limite";
      color = "#f59e0b";
      pct = 40;
    } else {
      label = "Critique";
      color = "#ef4444";
      pct = 15;
    }
  }

  let txStatus = "";
  let txColor = "#8b949e";
  if (txVal !== null && !Number.isNaN(txVal)) {
    if (txVal >= 0.5 && txVal <= 7.0) {
      txStatus = "TX Optimal";
      txColor = "#34d399";
    } else {
      txStatus = "TX À surveiller";
      txColor = "#f59e0b";
    }
  }

  const hint = txStatus
    ? `RX idéal -8 à -22 dBm • ${txStatus} (+0.5 à +7.0 dBm)`
    : "RX idéal -8 à -22 dBm (critique < -28 dBm)";

  return { label, color, pct, hint, txStatus, txColor };
}

function _assessCellularQuality(rsrp, sinr) {
  const rsrpVal = rsrp !== null && rsrp !== undefined && rsrp !== "" ? Number(rsrp) : null;
  const sinrVal = sinr !== null && sinr !== undefined && sinr !== "" ? Number(sinr) : null;
  let label = "Inconnu";
  let color = "#8b949e";
  let pct = 0;

  if (rsrpVal !== null && !Number.isNaN(rsrpVal)) {
    if (rsrpVal >= -80) {
      label = "Excellent";
      color = "#34d399";
      pct = 95;
    } else if (rsrpVal >= -90) {
      label = "Bon";
      color = "#38bdf8";
      pct = 75;
    } else if (rsrpVal >= -105) {
      label = "Moyen";
      color = "#fbbf24";
      pct = 45;
    } else {
      label = "Critique";
      color = "#f87171";
      pct = 18;
    }
  }

  const sinrNote = sinrVal !== null && !Number.isNaN(sinrVal) ? ` • SINR ${sinrVal} dB` : "";
  const hint = `RSRP idéal >= -80 dBm (critique < -105 dBm)${sinrNote}`;
  return { label, color, pct, hint };
}

function _assessLatencyQuality(ms) {
  if (ms === null || ms === undefined || Number.isNaN(Number(ms))) {
    return { label: "—", color: "#8b949e" };
  }
  const v = Number(ms);
  if (v < 10) return { label: "Excellent (Fibre)", color: "#34d399" };
  if (v <= 25) return { label: "Bon", color: "#38bdf8" };
  if (v <= 50) return { label: "Moyen", color: "#f59e0b" };
  return { label: "Élevé", color: "#ef4444" };
}

function _assessDslQuality(noiseDb) {
  if (noiseDb === null || noiseDb === undefined || Number.isNaN(Number(noiseDb))) {
    return { label: "—", color: "#8b949e", pct: 0, hint: "" };
  }
  const v = Number(noiseDb);
  if (v >= 10) {
    return { label: "Excellent", color: "#34d399", pct: 92, hint: "Marge SNR >= 6 dB recommandée" };
  }
  if (v >= 6) {
    return { label: "Bon", color: "#38bdf8", pct: 70, hint: "Marge SNR >= 6 dB recommandée" };
  }
  return { label: "Limite", color: "#f59e0b", pct: 35, hint: "Marge < 6 dB : risque de désynchro" };
}

function _assessBufferbloat(grade, idlePing, loadedDown, loadedUp) {
  let g = grade ? String(grade).toUpperCase() : "";
  if (!g && idlePing !== null && idlePing !== undefined) {
    const idle = Number(idlePing);
    const dl = loadedDown !== null && loadedDown !== undefined ? Number(loadedDown) : idle;
    const ul = loadedUp !== null && loadedUp !== undefined ? Number(loadedUp) : idle;
    const delta = Math.max(0, Math.max(dl, ul) - idle);
    if (delta <= 5) g = "A+";
    else if (delta <= 15) g = "A";
    else if (delta <= 30) g = "B";
    else if (delta <= 60) g = "C";
    else g = "D";
  }
  const map = {
    "A+": { color: "#34d399", desc: "Latence quasi nulle en charge — idéal jeu en ligne & visioconférence." },
    "A": { color: "#34d399", desc: "Très faible gigue sous charge — connexion fluide multi-utilisateurs." },
    "B": { color: "#38bdf8", desc: "Légère hausse de latence en charge — bon confort général." },
    "C": { color: "#f59e0b", desc: "Latence modérée en saturation — SQM/QoS recommandé si appels sensibles." },
    "D": { color: "#ef4444", desc: "Bufferbloat important — forte dégradation de latence lors des gros transferts." },
  };
  const info = map[g] || { color: "#8b949e", desc: "Lancez un speedtest complet pour évaluer la latence en charge." };
  return { grade: g || "—", color: info.color, desc: info.desc };
}

const SPEEDTEST_TICKS = [0, 10, 50, 100, 250, 500, 1000, 2500];

function _speedToGaugeFraction(mbps) {
  const v = Math.max(0, Number(mbps) || 0);
  if (v <= 0) return 0;
  const maxIdx = SPEEDTEST_TICKS.length - 1;
  if (v >= SPEEDTEST_TICKS[maxIdx]) return 1;
  for (let i = 0; i < maxIdx; i++) {
    const lo = SPEEDTEST_TICKS[i];
    const hi = SPEEDTEST_TICKS[i + 1];
    if (v <= hi) {
      const seg = (v - lo) / (hi - lo);
      return (i + seg) / maxIdx;
    }
  }
  return 1;
}

function _speedColor(mbps, phase) {
  if (phase === "upload") return "#c084fc";
  const v = Number(mbps) || 0;
  if (v < 10) return "#ef4444";
  if (v < 100) return "#f59e0b";
  if (v <= 500) return "#38bdf8";
  return "#34d399";
}

function _renderSpeedtestSparkline(samples, color) {
  const pts = Array.isArray(samples) ? samples.slice(-60) : [];
  if (pts.length < 2) {
    return '<div class="sub" style="text-align:center;padding:6px 0;">Courbe temps réel en attente d\'échantillons...</div>';
  }
  const w = 320;
  const h = 44;
  const maxVal = Math.max(10, ...pts);
  const poly = pts
    .map((val, i) => {
      const x = ((i / (pts.length - 1)) * w).toFixed(1);
      const y = (h - 4 - ((Number(val) || 0) / maxVal) * (h - 10)).toFixed(1);
      return `${x},${y}`;
    })
    .join(" ");
  const area = `0,${h} ${poly} ${w},${h}`;
  return `
    <svg id="st-sparkline-svg" viewBox="0 0 ${w} ${h}" style="width:100%;height:46px;display:block;" preserveAspectRatio="none">
      <polygon fill="${color}" fill-opacity="0.14" points="${area}" />
      <polyline fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" points="${poly}" />
    </svg>
  `;
}

function _renderSpeedometerSvg(liveMbps, phase, serverLabel, liveLatencyMs = null) {
  const cx = 170;
  const cy = 165;
  const r = 122;
  const startDeg = 150;
  const sweepDeg = 240;

  const polar = (deg, rad) => {
    const a = (deg * Math.PI) / 180;
    return [cx + rad * Math.cos(a), cy + rad * Math.sin(a)];
  };

  const arcPath = (degStart, degEnd, rad) => {
    const [x1, y1] = polar(degStart, rad);
    const [x2, y2] = polar(degEnd, rad);
    const large = degEnd - degStart > 180 ? 1 : 0;
    return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${rad} ${rad} 0 ${large} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
  };

  const arcLen = (2 * Math.PI * r * sweepDeg) / 360;
  const frac = phase === "ping" || phase === "server_select"
    ? 0
    : _speedToGaugeFraction(liveMbps);
  const dashOffset = arcLen * (1 - frac);
  const needleDeg = startDeg + frac * sweepDeg;
  const color = _speedColor(liveMbps, phase);
  const strokePaint = "url(#st-grad-liquid)";

  const phaseLabels = {
    idle: "PRÊT",
    server_select: "SERVEUR",
    ping: "PING",
    download: "DOWNLOAD",
    upload: "UPLOAD",
    done: "TERMINÉ",
    error: "ERREUR",
  };
  const phaseText = phaseLabels[phase] || "PRÊT";
  const isPingPhase = phase === "ping";
  const displayVal = isPingPhase && liveLatencyMs !== null && liveLatencyMs !== undefined
    ? Number(liveLatencyMs).toFixed(1)
    : Number(liveMbps) >= 100
      ? Number(liveMbps).toFixed(0)
      : Number(liveMbps) > 0
        ? Number(liveMbps).toFixed(1)
        : "0.0";
  const displayUnit = isPingPhase ? "ms" : "Mb/s";

  const ticksSvg = SPEEDTEST_TICKS.map((val, i) => {
    const t = i / (SPEEDTEST_TICKS.length - 1);
    const deg = startDeg + t * sweepDeg;
    const [tx1, ty1] = polar(deg, r - 10);
    const [tx2, ty2] = polar(deg, r + 2);
    const [lx, ly] = polar(deg, r - 24);
    const label = val >= 1000 ? `${(val / 1000).toFixed(val === 2500 ? 1 : 0)}G` : String(val);
    return `
      <line x1="${tx1.toFixed(1)}" y1="${ty1.toFixed(1)}" x2="${tx2.toFixed(1)}" y2="${ty2.toFixed(1)}" stroke="rgba(255,255,255,0.28)" stroke-width="2" stroke-linecap="round" />
      <text x="${lx.toFixed(1)}" y="${(ly + 4).toFixed(1)}" text-anchor="middle" fill="#9fb0c3" font-size="11" font-weight="600">${label}</text>
    `;
  }).join("");

  const bgPath = arcPath(startDeg, startDeg + sweepDeg, r);

  return `
    <svg id="st-gauge-svg" viewBox="0 0 340 286" style="width:100%;max-width:360px;height:auto;display:block;margin:0 auto;">
      <defs>
        <linearGradient id="st-grad-liquid" x1="0%" y1="100%" x2="100%" y2="0%">
          <stop offset="0%" stop-color="#ef4444" />
          <stop offset="28%" stop-color="#f97316" />
          <stop offset="52%" stop-color="#eab308" />
          <stop offset="76%" stop-color="#22d3ee" />
          <stop offset="100%" stop-color="#34d399" />
        </linearGradient>
        <linearGradient id="st-grad-glass-sheen" x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stop-color="rgba(255,255,255,0.55)" />
          <stop offset="50%" stop-color="rgba(255,255,255,0.12)" />
          <stop offset="100%" stop-color="rgba(255,255,255,0.02)" />
        </linearGradient>
        <filter id="st-glow" x="-20%" y="-20%" width="140%" height="140%">
          <feGaussianBlur stdDeviation="5" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      <circle cx="${cx}" cy="${cy}" r="${r + 14}" fill="rgba(255,255,255,0.025)" stroke="rgba(255,255,255,0.10)" stroke-width="1" />
      <path d="${bgPath}" fill="none" stroke="rgba(255,255,255,0.09)" stroke-width="16" stroke-linecap="round" />
      <path id="st-arc-active" d="${bgPath}" fill="none" stroke="${strokePaint}" stroke-width="16" stroke-linecap="round"
        stroke-dasharray="${arcLen.toFixed(2)}" stroke-dashoffset="${dashOffset.toFixed(2)}" filter="url(#st-glow)"
        style="transition: stroke-dashoffset 0.22s ease-out;" />
      <path id="st-arc-sheen" d="${bgPath}" fill="none" stroke="url(#st-grad-glass-sheen)" stroke-width="6" stroke-linecap="round"
        stroke-dasharray="${arcLen.toFixed(2)}" stroke-dashoffset="${dashOffset.toFixed(2)}"
        style="transition: stroke-dashoffset 0.22s ease-out; pointer-events:none;" />
      ${ticksSvg}
      <g id="st-needle" style="transform: rotate(${needleDeg.toFixed(2)}deg); transform-origin: ${cx}px ${cy}px; transition: transform 0.22s cubic-bezier(0.22, 1, 0.36, 1);">
        <polygon points="${cx},${cy - 4} ${cx + r - 18},${cy} ${cx},${cy + 4} ${cx - 14},${cy}" fill="#f0f6fc" opacity="0.95" />
        <circle cx="${cx}" cy="${cy}" r="9" fill="rgba(22,27,34,0.85)" stroke="${color}" stroke-width="3" />
      </g>
      <g transform="translate(${cx}, ${cy + 38})">
        <rect id="st-phase-bg" x="-48" y="-22" width="96" height="20" rx="10" fill="rgba(255,255,255,0.10)" stroke="${color}" stroke-opacity="0.55" />
        <text id="st-phase-text" x="0" y="-8" text-anchor="middle" fill="${color}" font-size="10" font-weight="700" letter-spacing="0.08em">${_escapeHtml(phaseText)}</text>
      </g>
      <text id="st-live-val" x="${cx}" y="${cy + 74}" text-anchor="middle" fill="#f0f6fc" font-size="34" font-weight="800" style="font-variant-numeric:tabular-nums;">${_escapeHtml(displayVal)}</text>
      <text id="st-live-unit" x="${cx}" y="${cy + 92}" text-anchor="middle" fill="#9fb0c3" font-size="12" font-weight="600">${_escapeHtml(displayUnit)}</text>
      <text id="st-server-label" x="${cx}" y="${cy + 108}" text-anchor="middle" fill="#8b949e" font-size="11">${_escapeHtml(serverLabel || "")}</text>
    </svg>
  `;
}

const TAG_ICONS = {
  audio: "🎵",
  camera: "📷",
  nas: "🗄️",
  server: "🖥️",
  iot: "🔌",
  tv: "📺",
  console: "🎮",
  phone: "📱",
  pc: "💻",
  other: "🏷️",
};

function _renderTagBadge(tag) {
  if (!tag) return "";
  const icon = TAG_ICONS[String(tag).toLowerCase()] || "🏷️";
  return `<span class="badge-link" title="${_escapeHtml(tag)}">${icon} ${_escapeHtml(tag)}</span>`;
}

function _formatBytesGb(bytes) {
  const b = Number(bytes) || 0;
  if (!b) return "0 Go";
  if (b >= 1024 ** 4) return `${(b / 1024 ** 4).toFixed(2)} To`;
  return `${(b / 1024 ** 3).toFixed(1)} Go`;
}

function _renderHostActions(h, caps) {
  const btns = [];
  if (h.mac) {
    btns.push(
      `<button class="remote-btn btn-edit-alias" data-mac="${_escapeHtml(h.mac)}" data-name="${_escapeHtml(h.hostname || "")}" data-tag="${_escapeHtml(h.custom_tag || "")}" title="Renommer / Taguer">✏️</button>`
    );
  }
  if (h.mac && (!h.active || h.connection_type === "ethernet")) {
    btns.push(
      `<button class="remote-btn btn-wol" data-mac="${_escapeHtml(h.mac)}" title="Envoyer Wake-on-LAN">⚡ WoL</button>`
    );
  }
  if (caps.supports_host_block && h.mac) {
    btns.push(
      `<button class="remote-btn ${h.blocked ? "primary" : "danger"} btn-block-host" data-mac="${_escapeHtml(h.mac)}" data-blocked="${h.blocked ? "0" : "1"}">${
        h.blocked ? "▶ Autoriser" : "⏸ Bloquer"
      }</button>`
    );
  }
  if (caps.supports_dhcp_static && h.mac && h.ipv4) {
    btns.push(
      `<button class="remote-btn btn-static-lease" data-mac="${_escapeHtml(h.mac)}" data-ip="${_escapeHtml(h.ipv4)}" data-name="${_escapeHtml(h.hostname || "")}" title="Fixer cette IP en DHCP">📌 IP fixe</button>`
    );
  }
  return btns.length ? `<div class="actions" style="gap:6px;">${btns.join("")}</div>` : "—";
}

function _shortLabel(text, maxLen = 14) {
  const s = String(text || "").trim();
  if (s.length <= maxLen) return s;
  return `${s.slice(0, maxLen - 1)}…`;
}

function _formatLastSeen(iso) {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
  } catch (_e) {
    return String(iso);
  }
}

function _renderPresenceBar24h(presence24h) {
  const raw = Array.isArray(presence24h) ? presence24h : [];
  if (raw.length === 0) {
    return '<span class="sub">Historique 24h indisponible</span>';
  }
  const segs = raw.slice(-24);
  const bars = segs
    .map((v, idx) => {
      const present = typeof v === "boolean" ? v : (typeof v === "number" ? v > 0 : Boolean(v && (v.online || v.active || v.present || v.pct > 0)));
      const hoursAgo = segs.length - 1 - idx;
      const tip = hoursAgo === 0 ? "Dernière heure" : `Il y a ${hoursAgo}h`;
      const color = present ? "#34d399" : "rgba(148, 163, 184, 0.25)";
      return `<span title="${_escapeHtml(tip)} : ${present ? "Présent" : "Absent"}" style="flex:1;height:14px;border-radius:2px;background:${color};min-width:4px;"></span>`;
    })
    .join("");
  return `<div style="display:flex;align-items:center;gap:2px;width:100%;max-width:260px;" aria-label="Présence 24h">${bars}</div>`;
}

function _renderUptimeBar48h(wanUptime, wanConnected) {
  const wu = wanUptime && typeof wanUptime === "object" ? wanUptime : {};
  const pct24 = wu.pct_24h !== null && wu.pct_24h !== undefined ? `${Number(wu.pct_24h).toFixed(1)}%` : "—";
  const pct7d = wu.pct_7d !== null && wu.pct_7d !== undefined ? `${Number(wu.pct_7d).toFixed(1)}%` : "—";
  const pct30d = wu.pct_30d !== null && wu.pct_30d !== undefined ? `${Number(wu.pct_30d).toFixed(1)}%` : "—";

  const rawSegs =
    (Array.isArray(wu.segments_48h) && wu.segments_48h) ||
    (Array.isArray(wu.bars_48h) && wu.bars_48h) ||
    (Array.isArray(wu.buckets_48h) && wu.buckets_48h) ||
    (Array.isArray(wu.history_48h) && wu.history_48h) ||
    [];

  const segs = rawSegs.length > 0
    ? rawSegs.slice(-48)
    : Array.from({ length: 48 }, (_, i) => (i === 47 ? (wanConnected ? "up" : "down") : "unknown"));

  const barsHtml = segs
    .map((seg, idx) => {
      const hoursAgo = segs.length - 1 - idx;
      let status = "unknown";
      let tipExtra = "";
      if (typeof seg === "string") {
        const s = seg.toLowerCase();
        if (s === "up" || s === "ok" || s === "online") status = "up";
        else if (s === "degraded" || s === "warn" || s === "warning" || s === "partial") status = "warn";
        else if (s === "down" || s === "ko" || s === "offline" || s === "outage") status = "down";
      } else if (typeof seg === "number") {
        status = seg >= 99 ? "up" : (seg > 0 ? "warn" : "down");
        tipExtra = ` (${seg}%)`;
      } else if (seg && typeof seg === "object") {
        const st = String(seg.status || seg.state || "").toLowerCase();
        if (st === "up" || st === "ok" || seg.up === true) status = "up";
        else if (st === "degraded" || st === "warn" || st === "partial") status = "warn";
        else if (st === "down" || st === "ko" || seg.up === false) status = "down";
        else if (seg.uptime_pct !== undefined) {
          const p = Number(seg.uptime_pct);
          status = p >= 99 ? "up" : (p > 0 ? "warn" : "down");
          tipExtra = ` (${p.toFixed(1)}%)`;
        } else if (Number(seg.total_samples) > 0) {
          const p = (Number(seg.ok_samples || 0) / Number(seg.total_samples)) * 100;
          status = p >= 99 ? "up" : (p > 0 ? "warn" : "down");
          tipExtra = ` (${p.toFixed(1)}%)`;
        }
        if (seg.ts_iso || seg.hour_iso) tipExtra += ` • ${_formatLastSeen(seg.ts_iso || seg.hour_iso)}`;
        if (seg.label) tipExtra += ` • ${seg.label}`;
      }
      const color =
        status === "up"
          ? "#34d399"
          : status === "warn"
            ? "#fbbf24"
            : status === "down"
              ? "#f87171"
              : "rgba(148, 163, 184, 0.25)";
      const statusLabel =
        status === "up"
          ? "En ligne"
          : status === "warn"
            ? "Dégradé"
            : status === "down"
              ? "Coupure"
              : "Donnée non collectée";
      const timeLabel = hoursAgo === 0 ? "Maintenant" : `H-${hoursAgo}`;
      return `<span class="uptime-seg" title="${_escapeHtml(`${timeLabel} : ${statusLabel}${tipExtra}`)}" style="background:${color};"></span>`;
    })
    .join("");

  return `
    <div style="margin-top:10px;padding-top:10px;border-top:1px solid var(--dl-border);">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;font-size:11px;color:var(--dl-muted);margin-bottom:6px;">
        <span>24h: <strong style="color:var(--dl-text-strong);">${_escapeHtml(pct24)}</strong> • 7j: <strong style="color:var(--dl-text-strong);">${_escapeHtml(pct7d)}</strong> • 30j: <strong style="color:var(--dl-text-strong);">${_escapeHtml(pct30d)}</strong></span>
        <button id="btn-open-uptime-modal-bar" data-open-uptime-modal="1" class="mini-btn" title="Voir le journal des coupures et événements WAN">📋 Journal</button>
      </div>
      <div class="uptime-bar-48" aria-label="Disponibilité 48h">${barsHtml}</div>
    </div>
  `;
}

function _portLedColor(isUp, speedMbps) {
  if (!isUp) return "#6e7681";
  const sp = Number(speedMbps) || 0;
  if (sp >= 2500) return "#34d399";
  if (sp >= 1000) return "#38bdf8";
  return "#fbbf24";
}

function _renderPortSvg(portType, ledColor, isUp) {
  const stroke = isUp ? "var(--dl-text)" : "var(--dl-muted)";
  const p = String(portType || "rj45").toLowerCase();
  let inner = "";
  if (p === "sfp+" || p === "sfp") {
    inner = `
      <rect x="4" y="8" width="32" height="20" rx="3" fill="none" stroke="${stroke}" stroke-width="1.8"/>
      <rect x="9" y="13" width="22" height="10" rx="1.5" fill="none" stroke="${stroke}" stroke-width="1.2" opacity="0.75"/>
      <line x1="12" y1="18" x2="28" y2="18" stroke="${ledColor}" stroke-width="2"/>
    `;
  } else if (p === "usb-c" || p === "usb_c") {
    inner = `
      <rect x="6" y="12" width="28" height="12" rx="6" fill="none" stroke="${stroke}" stroke-width="1.8"/>
      <rect x="11" y="16" width="18" height="4" rx="2" fill="${ledColor}" opacity="0.85"/>
    `;
  } else if (p === "usb-b" || p === "usb_b") {
    inner = `
      <polygon points="12,8 28,8 31,12 31,26 9,26 9,12" fill="none" stroke="${stroke}" stroke-width="1.8"/>
      <rect x="15" y="14" width="10" height="7" rx="1.5" fill="${ledColor}" opacity="0.85"/>
    `;
  } else if (p === "usb" || p === "usb-a" || p === "usb_a") {
    inner = `
      <rect x="6" y="10" width="28" height="16" rx="2.5" fill="none" stroke="${stroke}" stroke-width="1.8"/>
      <rect x="10" y="15" width="20" height="5" rx="1" fill="${ledColor}" opacity="0.8"/>
    `;
  } else if (p === "phone") {
    inner = `
      <rect x="8" y="6" width="24" height="24" rx="3" fill="none" stroke="${stroke}" stroke-width="1.8"/>
      <path d="M14 6v5M18 6v5M22 6v5M26 6v5" stroke="${stroke}" stroke-width="1.3"/>
      <rect x="15" y="24" width="10" height="5" rx="1" fill="none" stroke="${stroke}" stroke-width="1.2"/>
    `;
  } else {
    // rj45
    inner = `
      <rect x="6" y="6" width="28" height="24" rx="3" fill="none" stroke="${stroke}" stroke-width="1.8"/>
      <path d="M11 6v6M15 6v6M19 6v6M23 6v6M27 6v6" stroke="${stroke}" stroke-width="1.3"/>
      <rect x="14" y="23" width="12" height="6" rx="1" fill="none" stroke="${stroke}" stroke-width="1.2"/>
    `;
  }
  return `
    <svg width="40" height="36" viewBox="0 0 40 36" style="display:block;">
      ${inner}
      <circle cx="34" cy="6" r="3.2" fill="${ledColor}"/>
    </svg>
  `;
}

function _renderPhysicalPortsStrip(ports) {
  const list = Array.isArray(ports) ? ports : [];
  if (list.length === 0) return "";
  const items = list
    .map((pt) => {
      const pType = String(pt.type || pt.port_type || "rj45").toLowerCase();
      const isUp = Boolean(pt.up ?? pt.connected ?? pt.link_up ?? pt.active ?? (String(pt.state || "").toLowerCase() === "up"));
      const speed = Number(pt.speed_mbps ?? pt.link_speed_mbps ?? pt.speed ?? 0);
      const led = _portLedColor(isUp, speed);
      const label = pt.name || pt.label || pt.id || pType.toUpperCase();
      const speedText = isUp ? (_formatLinkSpeed(speed) || "Actif") : "Inactif";
      const poeBadge = pt.poe_enabled
        ? `<div class="sub" style="font-size:10px;color:#fbbf24;">⚡ PoE${pt.poe_power_w != null ? ` ${pt.poe_power_w}W` : ""}</div>`
        : "";
      const poeBtn = pt.can_poe_cycle && pt.port_idx
        ? `<button class="btn-poe-cycle" data-port-idx="${_escapeHtml(pt.port_idx)}" style="margin-top:4px;padding:2px 6px;font-size:10px;" title="Redémarrer l'alimentation PoE de ce port">↻ PoE</button>`
        : "";
      const portToggleBtn = pt.can_toggle && pt.id
        ? `<button class="btn-port-toggle" data-port-id="${_escapeHtml(pt.id)}" data-enable="${pt.admin_enabled === false ? "1" : "0"}" style="margin-top:4px;padding:2px 6px;font-size:10px;${pt.admin_enabled === false ? "border-color:#f87171;color:#f87171;" : ""}" title="${pt.admin_enabled === false ? "Réactiver ce port" : "Désactiver ce port"}">${pt.admin_enabled === false ? "⏻ Activer" : "⏻ Couper"}</button>`
        : "";
      const tip = `${label} (${pType.toUpperCase()}) • ${speedText}${pt.device_name ? ` • ${pt.device_name}` : ""}`;
      return `
        <div class="port-chip ${isUp ? "up" : "down"}" title="${_escapeHtml(tip)}">
          ${_renderPortSvg(pType, led, isUp)}
          <div class="port-name">${_escapeHtml(label)}</div>
          <div class="port-speed" style="color:${led};">${_escapeHtml(speedText)}</div>
          ${poeBadge}
          <div style="display:flex;gap:4px;justify-content:center;flex-wrap:wrap;">${poeBtn}${portToggleBtn}</div>
        </div>
      `;
    })
    .join("");
  return `
    <div class="card" style="margin-top:16px;">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px;">
        <div class="kpi-label">Ports Physiques Box (${list.length})</div>
        <div class="sub" style="display:flex;gap:10px;flex-wrap:wrap;">
          <span><strong style="color:#34d399;">●</strong> ≥ 2.5G</span>
          <span><strong style="color:#38bdf8;">●</strong> 1G</span>
          <span><strong style="color:#fbbf24;">●</strong> ≤ 100M</span>
          <span><strong style="color:#6e7681;">●</strong> Inactif</span>
        </div>
      </div>
      <div class="ports-strip">${items}</div>
    </div>
  `;
}

function _renderTopBandwidthConsumers(hosts) {
  const active = (Array.isArray(hosts) ? hosts : []).filter((h) => h.active);
  const pool = active.length > 0 ? active : (Array.isArray(hosts) ? hosts : []);
  if (pool.length === 0) return "";

  const hasTraffic = pool.some(
    (h) => (Number(h.rx_rate_kbps) || 0) > 0 || (Number(h.tx_rate_kbps) || 0) > 0
  );

  const sorted = [...pool]
    .sort((a, b) => {
      if (hasTraffic) {
        const ta = (Number(a.rx_rate_kbps) || 0) + (Number(a.tx_rate_kbps) || 0);
        const tb = (Number(b.rx_rate_kbps) || 0) + (Number(b.tx_rate_kbps) || 0);
        return tb - ta;
      }
      return (Number(b.link_speed_mbps) || 0) - (Number(a.link_speed_mbps) || 0);
    })
    .slice(0, 5);

  const maxVal = hasTraffic
    ? Math.max(10, ...sorted.map((h) => (Number(h.rx_rate_kbps) || 0) + (Number(h.tx_rate_kbps) || 0)))
    : Math.max(100, ...sorted.map((h) => Number(h.link_speed_mbps) || 0));

  const rows = sorted
    .map((h) => {
      const rx = Number(h.rx_rate_kbps) || 0;
      const tx = Number(h.tx_rate_kbps) || 0;
      const val = hasTraffic ? rx + tx : (Number(h.link_speed_mbps) || 0);
      const pct = Math.min(100, Math.max(4, Math.round((val / maxVal) * 100)));
      const metricText = hasTraffic
        ? `↓ ${_formatRate(rx)} • ↑ ${_formatRate(tx)}`
        : (_formatLinkSpeed(h.link_speed_mbps) || (h.connection_type === "wifi" ? "Wi-Fi" : "Ethernet"));
      return `
        <div class="top-consumer-row clickable-row" data-mac="${_escapeHtml(h.mac || "")}" title="Cliquer pour ouvrir la fiche appareil">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:13px;">
            <span style="font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${_escapeHtml(h.hostname || h.mac || "Appareil")}${_renderTagBadge(h.custom_tag)}</span>
            <span style="font-size:12px;color:var(--dl-muted);white-space:nowrap;">${_escapeHtml(metricText)}</span>
          </div>
          <div style="height:5px;border-radius:999px;background:var(--dl-border);margin-top:5px;overflow:hidden;">
            <div style="height:100%;width:${pct}%;background:${hasTraffic ? "#34d399" : "#38bdf8"};border-radius:999px;"></div>
          </div>
        </div>
      `;
    })
    .join("");

  return `
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
        <div class="kpi-label">Top Consommateurs LAN</div>
        <span class="sub">${hasTraffic ? "Trafic temps réel" : "Trié par vitesse de lien (trafic client non exposé)"}</span>
      </div>
      <div style="display:flex;flex-direction:column;gap:10px;">${rows}</div>
    </div>
  `;
}

function _renderSpeedtestHistoryChart(stHistory) {
  const raw = Array.isArray(stHistory) ? stHistory : [];
  if (raw.length < 2) {
    return '<div class="sub" style="padding:10px 0;">Au moins 2 speedtests requis pour afficher la courbe d\'évolution.</div>';
  }
  const pts = [...raw]
    .sort((a, b) => {
      const ta = a.ts_iso ? new Date(a.ts_iso).getTime() : 0;
      const tb = b.ts_iso ? new Date(b.ts_iso).getTime() : 0;
      return ta - tb;
    })
    .slice(-40);

  const W = 720;
  const H = 190;
  const padL = 48;
  const padR = 16;
  const padT = 16;
  const padB = 28;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const maxVal = Math.max(
    100,
    ...pts.map((p) => Math.max(Number(p.download_mbps) || 0, Number(p.upload_mbps) || 0))
  );

  const xy = (idx, val) => {
    const x = padL + (idx / Math.max(1, pts.length - 1)) * plotW;
    const y = padT + plotH - ((Number(val) || 0) / maxVal) * plotH;
    return [x.toFixed(1), y.toFixed(1)];
  };

  const dlPts = pts.map((p, i) => xy(i, p.download_mbps).join(",")).join(" ");
  const ulPts = pts.map((p, i) => xy(i, p.upload_mbps).join(",")).join(" ");
  const dlArea = `${padL},${padT + plotH} ${dlPts} ${padL + plotW},${padT + plotH}`;

  const gridLines = [0, 0.5, 1]
    .map((frac) => {
      const y = (padT + plotH - frac * plotH).toFixed(1);
      const val = Math.round(frac * maxVal);
      return `
        <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--dl-border)" stroke-dasharray="3 3"/>
        <text x="${padL - 6}" y="${Number(y) + 4}" text-anchor="end" fill="var(--dl-muted)" font-size="10">${val}</text>
      `;
    })
    .join("");

  const dots = pts
    .map((p, i) => {
      const [dx, dy] = xy(i, p.download_mbps);
      const [ux, uy] = xy(i, p.upload_mbps);
      const dt = p.ts_iso ? new Date(p.ts_iso).toLocaleString("fr-FR") : `#${i + 1}`;
      const dl = p.download_mbps !== undefined && p.download_mbps !== null ? Number(p.download_mbps).toFixed(1) : "—";
      const ul = p.upload_mbps !== undefined && p.upload_mbps !== null ? Number(p.upload_mbps).toFixed(1) : "—";
      const png = p.latency_ms ?? p.ping_ms ?? "—";
      const tip = `${dt} • DL: ${dl} Mb/s • UL: ${ul} Mb/s • Ping: ${png} ms`;
      return `
        <circle cx="${dx}" cy="${dy}" r="3.2" fill="#34d399"><title>${_escapeHtml(tip)}</title></circle>
        <circle cx="${ux}" cy="${uy}" r="2.8" fill="#c084fc"><title>${_escapeHtml(tip)}</title></circle>
      `;
    })
    .join("");

  const firstDate = pts[0].ts_iso ? new Date(pts[0].ts_iso).toLocaleDateString("fr-FR") : "";
  const lastDate = pts[pts.length - 1].ts_iso ? new Date(pts[pts.length - 1].ts_iso).toLocaleDateString("fr-FR") : "";

  return `
    <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;max-height:210px;display:block;margin-top:8px;">
      ${gridLines}
      <polygon points="${dlArea}" fill="#34d399" opacity="0.10"/>
      <polyline fill="none" stroke="#34d399" stroke-width="2.4" stroke-linejoin="round" points="${dlPts}"/>
      <polyline fill="none" stroke="#c084fc" stroke-width="2.1" stroke-linejoin="round" points="${ulPts}"/>
      ${dots}
      <text x="${padL}" y="${H - 6}" fill="var(--dl-muted)" font-size="10">${_escapeHtml(firstDate)}</text>
      <text x="${W - padR}" y="${H - 6}" text-anchor="end" fill="var(--dl-muted)" font-size="10">${_escapeHtml(lastDate)}</text>
    </svg>
    <div class="sub" style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-top:4px;">
      <span><strong style="color:#34d399;">━</strong> Download (Mb/s) &nbsp; <strong style="color:#c084fc;">━</strong> Upload (Mb/s)</span>
      <span>${pts.length} derniers tests • Max : ${_escapeHtml(maxVal.toFixed(0))} Mb/s</span>
    </div>
  `;
}

function _renderDiagResult(res) {
  if (!res || typeof res !== "object") return "";
  const ok = Boolean(res.ok);
  const target = _escapeHtml(res.target || res.hostname || "");
  const rawDetails = res.raw
    ? `<details style="margin-top:10px;"><summary class="sub" style="cursor:pointer;">Voir la sortie brute</summary><pre style="margin-top:8px;padding:10px;border-radius:8px;background:rgba(0,0,0,0.28);font-size:11px;overflow-x:auto;color:#e6edf3;">${_escapeHtml(res.raw)}</pre></details>`
    : "";

  // 1. Ping result
  if (Array.isArray(res.rtts_ms)) {
    const rtts = res.rtts_ms.map((v) => Number(v)).filter((v) => !Number.isNaN(v));
    const maxRtt = Math.max(1, ...rtts);
    const loss = res.packet_loss_pct !== undefined && res.packet_loss_pct !== null ? Number(res.packet_loss_pct) : null;
    return `
      <div style="margin-top:12px;padding:14px;border-radius:12px;background:rgba(255,255,255,0.04);border:1px solid ${ok ? "rgba(52,211,153,0.35)" : "rgba(248,113,113,0.4)"};">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
          <div>
            <span class="status-pill ${ok ? "ok" : "ko"}">${ok ? "● Joignable" : "● Injoignable"}</span>
            <strong style="margin-left:8px;">Ping → <code>${target}</code></strong>
          </div>
          <span class="sub">${_escapeHtml(res.received ?? rtts.length)} / ${_escapeHtml(res.count ?? rtts.length)} paquets reçus</span>
        </div>
        <div class="st-glass-badges" style="justify-content:flex-start;margin-top:10px;">
          <span class="st-glass-badge" style="border-color:rgba(52,211,153,0.45);"><span style="color:#34d399;">Min</span> ${res.min_ms !== null && res.min_ms !== undefined ? `${_escapeHtml(Number(res.min_ms).toFixed(2))} ms` : "—"}</span>
          <span class="st-glass-badge" style="border-color:rgba(56,189,248,0.45);"><span style="color:#38bdf8;">Moy</span> ${res.avg_ms !== null && res.avg_ms !== undefined ? `${_escapeHtml(Number(res.avg_ms).toFixed(2))} ms` : "—"}</span>
          <span class="st-glass-badge" style="border-color:rgba(192,132,252,0.45);"><span style="color:#c084fc;">Max</span> ${res.max_ms !== null && res.max_ms !== undefined ? `${_escapeHtml(Number(res.max_ms).toFixed(2))} ms` : "—"}</span>
          <span class="st-glass-badge" style="border-color:${loss && loss > 0 ? "rgba(248,113,113,0.45)" : "rgba(52,211,153,0.45)"};"><span style="color:${loss && loss > 0 ? "#f87171" : "#34d399"};">Perte</span> ${loss !== null ? `${_escapeHtml(loss)}%` : "—"}</span>
        </div>
        ${
          rtts.length > 0
            ? `<div style="margin-top:12px;display:flex;flex-direction:column;gap:5px;">
                ${rtts
                  .map((v, i) => {
                    const pct = Math.max(6, Math.round((v / maxRtt) * 100));
                    const col = v < 15 ? "#34d399" : v < 45 ? "#38bdf8" : "#fbbf24";
                    return `<div style="display:flex;align-items:center;gap:8px;font-size:11px;">
                      <span class="sub" style="width:44px;">Seq #${i + 1}</span>
                      <div style="flex:1;height:7px;border-radius:999px;background:rgba(255,255,255,0.08);overflow:hidden;">
                        <div style="height:100%;width:${pct}%;background:${col};border-radius:999px;"></div>
                      </div>
                      <strong style="width:62px;text-align:right;color:${col};">${v.toFixed(2)} ms</strong>
                    </div>`;
                  })
                  .join("")}
              </div>`
            : (res.error ? `<div class="sub" style="color:#f87171;margin-top:8px;">Erreur : ${_escapeHtml(res.error)}</div>` : "")
        }
        ${rawDetails}
      </div>
    `;
  }

  // 2. DNS result
  if (Array.isArray(res.addresses)) {
    return `
      <div style="margin-top:12px;padding:14px;border-radius:12px;background:rgba(255,255,255,0.04);border:1px solid ${ok ? "rgba(52,211,153,0.35)" : "rgba(248,113,113,0.4)"};">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
          <div>
            <span class="status-pill ${ok ? "ok" : "ko"}">${ok ? "● Résolu" : "● Échec DNS"}</span>
            <strong style="margin-left:8px;">DNS → <code>${target}</code></strong>
          </div>
          ${res.latency_ms !== undefined ? `<span class="st-glass-badge-sm">⏱ ${_escapeHtml(Number(res.latency_ms).toFixed(1))} ms</span>` : ""}
        </div>
        <div class="st-glass-badges" style="justify-content:flex-start;margin-top:10px;">
          ${
            res.addresses.length === 0
              ? `<span class="sub" style="color:#f87171;">${_escapeHtml(res.error || "Aucune adresse retournée")}</span>`
              : res.addresses.map((ip) => `<span class="st-glass-badge"><code>${_escapeHtml(ip)}</code></span>`).join("")
          }
        </div>
      </div>
    `;
  }

  // 3. Port scan result
  if (Array.isArray(res.open_ports)) {
    const portLabels = { 22: "SSH", 53: "DNS", 80: "HTTP", 443: "HTTPS", 445: "SMB", 554: "RTSP", 1883: "MQTT", 8080: "HTTP-Alt", 8123: "Home Assistant", 8443: "HTTPS-Alt" };
    const scanned = Array.isArray(res.ports_scanned) ? res.ports_scanned : res.open_ports;
    return `
      <div style="margin-top:12px;padding:14px;border-radius:12px;background:rgba(255,255,255,0.04);border:1px solid rgba(56,189,248,0.35);">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
          <strong>🔎 Scan Ports → <code>${target}</code></strong>
          <span class="sub">${res.open_ports.length} ouvert(s) sur ${scanned.length} testé(s)</span>
        </div>
        <div class="st-glass-badges" style="justify-content:flex-start;margin-top:10px;">
          ${scanned
            .map((p) => {
              const isOpen = res.open_ports.includes(p);
              const lbl = portLabels[p] ? ` ${portLabels[p]}` : "";
              return `<span class="st-glass-badge-sm" style="border-color:${isOpen ? "rgba(52,211,153,0.55)" : "rgba(148,163,184,0.22)"};color:${isOpen ? "#34d399" : "#8b949e"};">${isOpen ? "●" : "○"} ${p}${lbl}</span>`;
            })
            .join("")}
        </div>
      </div>
    `;
  }

  // 4. Traceroute result
  if (Array.isArray(res.hops)) {
    return `
      <div style="margin-top:12px;padding:14px;border-radius:12px;background:rgba(255,255,255,0.04);border:1px solid ${ok ? "rgba(52,211,153,0.35)" : "rgba(248,113,113,0.4)"};">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
          <div>
            <span class="status-pill ${ok ? "ok" : "ko"}">${ok ? "● Route tracée" : "● Indisponible"}</span>
            <strong style="margin-left:8px;">Traceroute → <code>${target}</code></strong>
          </div>
          <span class="sub">${res.hops.length} saut(s)</span>
        </div>
        ${
          res.hops.length > 0
            ? `<div class="table-wrap" style="margin-top:10px;"><table><thead><tr><th>#</th><th>Saut</th><th>Latence</th></tr></thead><tbody>${res.hops
                .map((hp, idx) => `<tr><td>${_escapeHtml(hp.hop ?? idx + 1)}</td><td><code>${_escapeHtml(hp.host || hp.ip || hp.line || "*")}</code></td><td>${hp.rtt_ms !== undefined && hp.rtt_ms !== null ? `${_escapeHtml(hp.rtt_ms)} ms` : "—"}</td></tr>`)
                .join("")}</tbody></table></div>`
            : `<div class="sub" style="margin-top:8px;color:#f87171;">${_escapeHtml(res.error || "Aucun saut remonté")}</div>`
        }
        ${rawDetails}
      </div>
    `;
  }

  // Fallback / Error
  return `
    <div style="margin-top:12px;padding:12px;border-radius:12px;background:rgba(248,113,113,0.1);border:1px solid rgba(248,113,113,0.35);">
      <strong style="color:#f87171;">${_escapeHtml(res.error || "Résultat diagnostic")}</strong>
      ${rawDetails}
    </div>
  `;
}

function _normBandKey(raw) {
  const s = String(raw || "").toLowerCase();
  if (s.includes("6")) return "6";
  if (s.includes("5")) return "5";
  if (s.includes("2")) return "2.4";
  return s.trim();
}

function _renderStarTopology(dev, wan, wifi, repeaters, hosts, theme, showAll, meshFilter, zoom, pan, bandFilters) {
  const repList = Array.isArray(repeaters) ? repeaters : [];
  const hostList = Array.isArray(hosts) ? hosts : [];
  const activeBands = Array.isArray(bandFilters) ? bandFilters : [];
  const W = 980;
  const H = 660;
  const CX = 490;
  const CY = 330;
  const R_REP = repList.length <= 2 ? 185 : 195;
  const R_SAT_REP = 92;
  const R_SAT_GW = 122;

  const filterHost = (h) => {
    if (!h.active) return false;
    if (activeBands.length > 0) {
      if (h.connection_type !== "wifi") return false;
      const hb = _normBandKey(h.wifi_band);
      if (!activeBands.includes(hb)) return false;
    }
    if (meshFilter === "wifi") return h.connection_type === "wifi";
    if (meshFilter === "weak") {
      const rssi = h.rssi_dbm ?? h.wifi_signal_dbm;
      return h.connection_type === "wifi" && rssi !== null && rssi !== undefined && Number(rssi) < -70;
    }
    return true;
  };

  const activeHosts = hostList.filter(filterHost);
  const repIds = new Set(repList.map((r) => r.id));
  const gwHostsAll = activeHosts.filter(
    (h) => !h.parent_node_id || h.parent_node_id === "gateway" || !repIds.has(h.parent_node_id)
  );
  // Exclude repeaters themselves from direct gateway satellite clutter if already shown as main nodes
  const repMacs = new Set(repList.map((r) => String(r.mac || "").toUpperCase()).filter(Boolean));
  const gwDevices = gwHostsAll.filter((h) => !repMacs.has(String(h.mac || "").toUpperCase()));

  const lines = [];
  const nodes = [];

  // Place repeaters radially around center Box
  const repPositions = repList.map((r, idx) => {
    const angle = ((2 * Math.PI * idx) / Math.max(1, repList.length)) - Math.PI / 2;
    const rx = CX + R_REP * Math.cos(angle);
    const ry = CY + R_REP * Math.sin(angle);
    return { rep: r, x: rx, y: ry, angle };
  });

  // 1. Direct gateway satellites (placed in arcs if repeaters exist, or full circle if no repeaters)
  const gwCap = showAll ? gwDevices.length : 10;
  const gwShown = gwDevices.slice(0, gwCap);
  gwShown.forEach((h, idx) => {
    const baseAngle = repeaters.length
      ? ((2 * Math.PI * idx) / Math.max(1, gwShown.length)) - Math.PI / 4
      : ((2 * Math.PI * idx) / Math.max(1, gwShown.length)) - Math.PI / 2;
    const sx = CX + R_SAT_GW * Math.cos(baseAngle);
    const sy = CY + R_SAT_GW * Math.sin(baseAngle);
    const isEth = h.connection_type === "ethernet";
    const stroke = h.blocked ? "#f87171" : (isEth ? "#34d399" : "#38bdf8");
    const dash = isEth ? "" : 'stroke-dasharray="4 3"';
    lines.push(
      `<line x1="${CX}" y1="${CY}" x2="${sx.toFixed(1)}" y2="${sy.toFixed(1)}" stroke="${stroke}" stroke-opacity="0.45" stroke-width="1.4" ${dash}/>`
    );
    const tip = `${h.hostname} • ${h.ipv4 || "—"} • ${h.mac}${h.wifi_standard ? ` • ${h.wifi_standard}` : ""}${h.link_speed_mbps ? ` • ${_formatLinkSpeed(h.link_speed_mbps)}` : ""}${h.rssi_dbm ? ` • ${h.rssi_dbm} dBm` : ""}`;
    nodes.push(
      `<g class="star-sat" data-node="gateway" style="cursor:pointer;">
        <title>${_escapeHtml(tip)}</title>
        <circle cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="10" fill="var(--dl-modal-bg)" stroke="${stroke}" stroke-width="1.8"/>
        <circle cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="3.5" fill="${stroke}"/>
        <text x="${sx.toFixed(1)}" y="${(sy + 21).toFixed(1)}" text-anchor="middle" fill="var(--dl-text)" font-size="10">${_escapeHtml(_shortLabel(h.hostname, 13))}</text>
      </g>`
    );
  });

  // 2. Repeaters & their attached devices
  repPositions.forEach(({ rep, x, y, angle }) => {
    const isEthBack = String(rep.link_type || "").toLowerCase() === "ethernet";
    const backColor = !rep.online ? "#f87171" : (isEthBack ? "#34d399" : "#60a5fa");
    const backDash = isEthBack ? "" : 'stroke-dasharray="6 4"';
    lines.push(
      `<line x1="${CX}" y1="${CY}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="${backColor}" stroke-width="2.5" ${backDash}/>`
    );
    const mx = (CX + x) / 2;
    const my = (CY + y) / 2;
    const linkTxt = isEthBack ? "RJ45" : (rep.signal_dbm ? `${rep.signal_dbm} dBm` : "Wi-Fi");
    lines.push(
      `<rect x="${(mx - 26).toFixed(1)}" y="${(my - 9).toFixed(1)}" width="52" height="18" rx="9" fill="var(--dl-input-bg)" stroke="${backColor}" stroke-width="1"/>
       <text x="${mx.toFixed(1)}" y="${(my + 3).toFixed(1)}" text-anchor="middle" fill="${backColor}" font-size="10" font-weight="600">${_escapeHtml(linkTxt)}</text>`
    );

    const repHosts = activeHosts.filter((h) => h.parent_node_id === rep.id);
    const satCap = showAll ? repHosts.length : 8;
    const satShown = repHosts.slice(0, satCap);
    const spread = Math.PI * 1.15;
    satShown.forEach((h, sIdx) => {
      const offset = satShown.length === 1 ? 0 : ((sIdx / (satShown.length - 1)) - 0.5) * spread;
      const sa = angle + offset;
      const sx = x + R_SAT_REP * Math.cos(sa);
      const sy = y + R_SAT_REP * Math.sin(sa);
      const isEth = h.connection_type === "ethernet";
      const stroke = h.blocked ? "#f87171" : (isEth ? "#34d399" : "#38bdf8");
      const dash = isEth ? "" : 'stroke-dasharray="3 3"';
      lines.push(
        `<line x1="${x.toFixed(1)}" y1="${y.toFixed(1)}" x2="${sx.toFixed(1)}" y2="${sy.toFixed(1)}" stroke="${stroke}" stroke-opacity="0.55" stroke-width="1.3" ${dash}/>`
      );
      const tip = `${h.hostname} • ${h.ipv4 || "—"} • ${h.mac}${h.wifi_standard ? ` • ${h.wifi_standard}` : ""}${h.link_speed_mbps ? ` • ${_formatLinkSpeed(h.link_speed_mbps)}` : ""}${h.rssi_dbm ? ` • ${h.rssi_dbm} dBm` : ""}`;
      nodes.push(
        `<g class="star-sat" data-node="repeater" data-rep-id="${_escapeHtml(rep.id)}" data-rep-name="${_escapeHtml(rep.name)}" data-rep-model="${_escapeHtml(rep.model)}" style="cursor:pointer;">
          <title>${_escapeHtml(tip)}</title>
          <circle cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="9" fill="var(--dl-modal-bg)" stroke="${stroke}" stroke-width="1.6"/>
          <circle cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="3" fill="${stroke}"/>
          <text x="${sx.toFixed(1)}" y="${(sy + 19).toFixed(1)}" text-anchor="middle" fill="var(--dl-text)" font-size="9.5">${_escapeHtml(_shortLabel(h.hostname, 12))}</text>
        </g>`
      );
    });

    const extraCount = repHosts.length - satShown.length;
    const repCh = rep.channel || (Array.isArray(rep.radios) && rep.radios[0] && rep.radios[0].channel);
    const repW = rep.channel_width_mhz || rep.bandwidth_mhz || (Array.isArray(rep.radios) && rep.radios[0] && (rep.radios[0].width_mhz || rep.radios[0].channel_width));
    const repRadioBadge = repCh ? `CH ${repCh}${repW ? ` • ${repW} MHz` : ""}` : "";
    nodes.push(
      `<g class="rep-card-click mesh-node-rep" data-rep-id="${_escapeHtml(rep.id)}" data-rep-name="${_escapeHtml(rep.name)}" data-rep-model="${_escapeHtml(rep.model)}" style="cursor:pointer;">
        <title>${_escapeHtml(rep.name)} (${repHosts.length} appareils) — Cliquer pour ouvrir</title>
        <circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="31" fill="var(--dl-modal-bg)" stroke="${backColor}" stroke-width="2.4"/>
        <text x="${x.toFixed(1)}" y="${(y - 3).toFixed(1)}" text-anchor="middle" fill="var(--dl-text-strong)" font-size="11" font-weight="700">${_escapeHtml(_shortLabel(rep.name, 11))}</text>
        <text x="${x.toFixed(1)}" y="${(y + 12).toFixed(1)}" text-anchor="middle" fill="var(--dl-muted)" font-size="10">${repHosts.length} app.${extraCount > 0 ? ` (+${extraCount})` : ""}</text>
        ${repRadioBadge ? `<text x="${x.toFixed(1)}" y="${(y + 44).toFixed(1)}" text-anchor="middle" fill="#38bdf8" font-size="9.5" font-weight="600">${_escapeHtml(repRadioBadge)}</text>` : ""}
      </g>`
    );
  });

  // 3. Center Box node
  const gwExtra = gwDevices.length - gwShown.length;
  const centerNode = `
    <g id="mesh-open-box-modal" class="mesh-node-gw" style="cursor:pointer;">
      <title>${_escapeHtml(dev.model_name || theme.label)} — Cliquer pour voir les appareils directs</title>
      <circle id="mesh-gw-halo" cx="${CX}" cy="${CY}" r="54" fill="none" stroke="${theme.accent}" stroke-opacity="0.25" stroke-width="2"/>
      <circle cx="${CX}" cy="${CY}" r="48" fill="var(--dl-input-bg)" stroke="${theme.accent}" stroke-width="3"/>
      <text x="${CX}" y="${CY - 8}" text-anchor="middle" fill="var(--dl-text-strong)" font-size="12" font-weight="700">${_escapeHtml(_shortLabel(dev.model_name || theme.label, 14))}</text>
      <text x="${CX}" y="${CY + 8}" text-anchor="middle" fill="${wan.connected ? "#34d399" : "#f87171"}" font-size="10" font-weight="600">${wan.connected ? "● WAN OK" : "● WAN OFF"}</text>
      <text x="${CX}" y="${CY + 22}" text-anchor="middle" fill="var(--dl-muted)" font-size="10">${gwDevices.length} directs${gwExtra > 0 ? ` (+${gwExtra})` : ""}</text>
    </g>
  `;

  const gwRadios = Array.isArray(wifi && wifi.radios) ? wifi.radios : [];
  const radioBadgesHtml = gwRadios.length > 0
    ? `<div class="status-pills" style="margin-bottom:8px;">
        ${gwRadios
          .map((rad) => {
            const band = rad.band || rad.freq || "Wi-Fi";
            const bandKey = _normBandKey(band);
            const isSel = activeBands.includes(bandKey);
            const ch = rad.channel ?? "—";
            const w = rad.width_mhz ?? rad.channel_width ?? rad.bandwidth_mhz;
            return `<button type="button" class="st-glass-badge-sm mesh-band-pill ${isSel ? "active" : ""}" data-band="${_escapeHtml(bandKey)}" title="Filtrer par bande ${_escapeHtml(band)}"><span style="color:${isSel ? "#fff" : "#38bdf8"};">📡 ${_escapeHtml(band)}</span> CH ${_escapeHtml(ch)}${w ? ` • ${_escapeHtml(w)} MHz` : ""}</button>`;
          })
          .join("")}
        ${
          activeBands.length > 0
            ? `<button type="button" class="st-glass-badge-sm" id="btn-mesh-band-clear" style="border-color:rgba(248,113,113,0.45);color:#f87171;cursor:pointer;">✕ Réinitialiser (${activeBands.length})</button>`
            : ""
        }
      </div>`
    : "";

  return `
    ${radioBadgesHtml}
    <div id="mesh-svg-wrap" class="mesh-svg-wrap">
      <div id="mesh-svg-stage" style="transform:translate(${pan.x}px, ${pan.y}px) scale(${zoom});transform-origin:center center;transition:transform 0.06s ease-out;">
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;min-width:680px;height:auto;max-height:660px;display:block;margin:0 auto;">
          ${lines.join("\n")}
          ${nodes.join("\n")}
          ${centerNode}
        </svg>
      </div>
    </div>
  `;
}

class DomoLinkBoxPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._boxes = [];
    this._multiWan = null;
    this._familyProfiles = null;
    this._version = "";
    this._integrationUpdate = null;
    this._selectedEntryId = "";
    this._activeTab = "overview";
    this._themeMode = (() => {
      try {
        const saved = localStorage.getItem("domolink_box_theme");
        if (saved === "dark" || saved === "light" || saved === "auto") return saved;
      } catch (_e) {}
      return "auto";
    })();
    this._hostSearch = "";
    this._searchFocused = false;
    this._acIndex = -1;
    this._hostFilter = "online";
    this._hostTagFilter = "";
    this._hostSortCol = "status";
    this._hostSortDir = "desc";
    this._meshShowAll = false;
    this._meshFilter = "all";
    this._meshBandFilters = [];
    this._meshZoom = 1;
    this._meshPan = { x: 0, y: 0 };
    this._natOpen = false;
    this._dhcpOpen = false;
    this._showRebootConfirm = false;
    this._showNatForm = false;
    this._showUptimeModal = false;
    this._aliasModal = null;
    this._nodeModal = null;
    this._hostModal = null;
    this._profileModal = null;
    this._modalShowOffline = false;
    this._diagTarget = "1.1.1.1";
    this._diagTool = "ping";
    this._diagRunning = false;
    this._diagResult = null;
    this._diagError = "";
    this._busy = false;
    this._toast = "";
    this._lastFetch = 0;
    this._pollTimer = null;
    this._speedtestServers = {};
    this._speedtestServersLoading = false;
    this._selectedSpeedtestServerId = "";
    this._speedtestRunning = false;
    this._speedtestStatus = null;
    this._speedtestSamples = [];
    this._speedtestPollTimer = null;
    this._wpsUntil = 0;
    this._wpsTimer = null;
    this._hwsDraft = this._defaultHwsDraft();
    this._hwsClipboard = null;
  }

  _defaultHwsDraft() {
    return {
      id: "",
      name: "",
      mode: "weekday_weekend",
      targets: ["wifi_all"],
      singleSlot: { off: "23:00", on: "07:00" },
      weekdaySlots: [{ off: "23:00", on: "07:00" }],
      weekendSlots: [{ off: "00:30", on: "08:30" }],
      dailySlots: {
        mon: [{ off: "23:00", on: "07:00" }],
        tue: [{ off: "23:00", on: "07:00" }],
        wed: [{ off: "23:00", on: "07:00" }],
        thu: [{ off: "23:00", on: "07:00" }],
        fri: [{ off: "23:00", on: "07:00" }],
        sat: [{ off: "00:30", on: "08:30" }],
        sun: [{ off: "00:30", on: "08:30" }],
      },
    };
  }

  _isDarkTheme() {
    if (this._themeMode === "dark") return true;
    if (this._themeMode === "light") return false;
    return this._hass && this._hass.themes && typeof this._hass.themes.darkMode === "boolean"
      ? this._hass.themes.darkMode
      : true;
  }

  _setThemeMode(mode) {
    this._themeMode = mode === "dark" || mode === "light" ? mode : "auto";
    try {
      localStorage.setItem("domolink_box_theme", this._themeMode);
    } catch (_e) {}
    this._render();
  }

  connectedCallback() {
    this._render();
    this._fetchSnapshot(true);
    this._pollTimer = setInterval(() => this._fetchSnapshot(false), 15000);
  }

  disconnectedCallback() {
    if (this._pollTimer) {
      clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
    if (this._wpsTimer) {
      clearInterval(this._wpsTimer);
      this._wpsTimer = null;
    }
    this._stopSpeedtestPolling();
  }

  set hass(hass) {
    const first = !this._hass;
    const prevDark = this._hass && this._hass.themes ? this._hass.themes.darkMode : undefined;
    this._hass = hass;
    if (first) {
      this._fetchSnapshot(true);
    } else if (
      this._themeMode === "auto" &&
      hass &&
      hass.themes &&
      hass.themes.darkMode !== prevDark
    ) {
      this._render();
    }
  }

  set narrow(narrow) {
    const val = Boolean(narrow);
    if (this._narrow !== val) {
      this._narrow = val;
      if (this._hass) this._render();
    }
  }

  async _fetchSnapshot(force = false) {
    if (!this._hass || !this._hass.callWS) return;
    if (
      !force &&
      (this._searchFocused ||
        this._aliasModal ||
        this._hostModal ||
        this._profileModal ||
        this._showUptimeModal ||
        this._showNatForm ||
        this._showRebootConfirm ||
        this._speedtestRunning ||
        this._diagRunning)
    ) {
      return;
    }
    const now = Date.now();
    if (!force && now - this._lastFetch < 12000) return;
    this._lastFetch = now;
    try {
      const res = await this._hass.callWS({ type: "domolink_box/get_snapshot" });
      if (res && res.version) {
        this._version = String(res.version);
      }
      this._integrationUpdate =
        res && res.integration_update && res.integration_update.available
          ? res.integration_update
          : null;
      this._boxes = (res && Array.isArray(res.boxes)) ? res.boxes : [];
      this._multiWan = res && res.multi_wan ? res.multi_wan : null;
      this._familyProfiles = res && Array.isArray(res.family_profiles) ? res.family_profiles : null;
      if (this._boxes.length && !this._boxes.some((b) => b.entry_id === this._selectedEntryId)) {
        this._selectedEntryId = this._boxes[0].entry_id;
      }
      this._render();
    } catch (_err) {
      // Keep last state on transient WS error
    }
  }

  _currentBox() {
    return this._boxes.find((b) => b.entry_id === this._selectedEntryId) || this._boxes[0] || null;
  }

  _notify(msg) {
    this._toast = String(msg || "");
    this._render();
    setTimeout(() => {
      this._toast = "";
      this._render();
    }, 3500);
  }

  async _callAdminWs(payload, okMessage) {
    if (!this._hass || this._busy) return;
    this._busy = true;
    this._render();
    try {
      await this._hass.callWS(payload);
      if (okMessage) this._notify(okMessage);
      await this._fetchSnapshot(true);
    } catch (err) {
      this._notify(`Erreur : ${(err && err.message) || "commande refusée"}`);
    } finally {
      this._busy = false;
      this._showRebootConfirm = false;
      this._render();
    }
  }

  _stopSpeedtestPolling() {
    if (this._speedtestPollTimer) {
      clearInterval(this._speedtestPollTimer);
      this._speedtestPollTimer = null;
    }
  }

  _wpsRemainingSeconds() {
    if (!this._wpsUntil) return 0;
    const rem = Math.ceil((this._wpsUntil - Date.now()) / 1000);
    return rem > 0 ? rem : 0;
  }

  async _startWps(entryId) {
    if (!this._hass || this._busy) return;
    this._busy = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "domolink_box/start_wps",
        entry_id: entryId,
      });
      const dur = (res && Number(res.duration_seconds)) || 120;
      this._wpsUntil = Date.now() + dur * 1000;
      if (this._wpsTimer) clearInterval(this._wpsTimer);
      this._wpsTimer = setInterval(() => {
        const rem = this._wpsRemainingSeconds();
        const sr = this.shadowRoot;
        if (sr) {
          ["btn-start-wps", "btn-wifi-wps"].forEach((id) => {
            const el = sr.getElementById(id);
            if (el) {
              el.textContent = rem > 0 ? `📶 WPS actif (${rem}s)…` : "📶 Appairage WPS (2 min)";
              el.disabled = rem > 0 || this._busy;
            }
          });
        }
        if (rem <= 0) {
          clearInterval(this._wpsTimer);
          this._wpsTimer = null;
          this._wpsUntil = 0;
        }
      }, 1000);
      this._notify("Mode WPS activé (2 min) — appuyez sur le bouton WPS de votre appareil");
    } catch (err) {
      this._notify(`Erreur WPS : ${(err && err.message) || "commande refusée"}`);
    } finally {
      this._busy = false;
      this._render();
    }
  }

  async _fetchSpeedtestServers(entryId, notifyOnDone = false) {
    if (!this._hass || !this._hass.callWS || this._speedtestServersLoading) return;
    this._speedtestServersLoading = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "domolink_box/get_speedtest_servers",
        entry_id: entryId,
      });
      const list = Array.isArray(res && res.servers)
        ? res.servers
        : Array.isArray(res)
          ? res
          : [];
      this._speedtestServers[entryId] = list;
      if (notifyOnDone) this._notify(`${list.length} serveur(s) speedtest chargé(s)`);
    } catch (err) {
      if (notifyOnDone) {
        this._notify(`Serveurs indisponibles : ${(err && err.message) || "erreur"}`);
      }
    } finally {
      this._speedtestServersLoading = false;
      this._render();
    }
  }

  async _startSpeedtest(box) {
    if (!this._hass || !this._hass.callWS || this._speedtestRunning || this._busy) return;
    const entryId = box.entry_id;
    this._speedtestRunning = true;
    this._speedtestSamples = [];
    this._speedtestStatus = {
      active: true,
      phase: "ping",
      live_mbps: 0,
      server: null,
    };
    this._render();

    let sawActive = false;
    let finished = false;
    const finishTest = async (msg) => {
      if (finished) return;
      finished = true;
      this._stopSpeedtestPolling();
      this._speedtestRunning = false;
      await this._fetchSnapshot(true);
      if (msg) this._notify(msg);
      this._render();
    };

    this._stopSpeedtestPolling();
    this._speedtestPollTimer = setInterval(async () => {
      if (!this._speedtestRunning || !this._hass) return;
      try {
        const st = await this._hass.callWS({
          type: "domolink_box/get_speedtest_status",
          entry_id: entryId,
        });
        if (!st || typeof st !== "object") return;
        const prog = (st.progress && typeof st.progress === "object") ? st.progress : st;
        const isRunning = Boolean(prog.running ?? st.active);
        if (isRunning) sawActive = true;
        this._speedtestStatus = {
          active: isRunning,
          ...prog,
          ...(st.last_speedtest && !isRunning ? st.last_speedtest : {}),
        };
        const phase = String(prog.phase || "idle").toLowerCase();
        const mbps = Number(prog.live_mbps) || 0;
        if ((phase === "download" || phase === "upload") && mbps >= 0) {
          this._speedtestSamples.push(mbps);
          if (this._speedtestSamples.length > 60) this._speedtestSamples.shift();
        }
        this._updateSpeedtestGaugeDom();
        if (phase === "done" || phase === "error" || (sawActive && !isRunning)) {
          await finishTest(phase === "error" ? "Speedtest interrompu" : "Speedtest terminé");
        }
      } catch (_err) {
        // Ignore transient status poll error while run_speedtest is in flight
      }
    }, 250);

    try {
      const payload = { type: "domolink_box/run_speedtest", entry_id: entryId };
      if (this._selectedSpeedtestServerId) {
        payload.server_id = this._selectedSpeedtestServerId;
      }
      const res = await this._hass.callWS(payload);
      if (res && typeof res === "object" && !res.async) {
        this._speedtestStatus = {
          active: false,
          phase: "done",
          live_mbps: Number(res.download_mbps) || 0,
          ...res,
        };
      }
      await finishTest("Speedtest terminé");
    } catch (err) {
      await finishTest(`Erreur speedtest : ${(err && err.message) || "commande refusée"}`);
    }
  }

  _updateSpeedtestGaugeDom() {
    const sr = this.shadowRoot;
    if (!sr || this._activeTab !== "speedtest") return;
    const st = this._speedtestStatus || {};
    const phase = String(st.phase || "idle").toLowerCase();
    const liveMbps = Number(st.live_mbps) || 0;
    const liveLat = st.live_latency_ms !== null && st.live_latency_ms !== undefined ? Number(st.live_latency_ms) : null;
    const frac = phase === "ping" || phase === "server_select"
      ? 0
      : _speedToGaugeFraction(liveMbps);
    const r = 122;
    const arcLen = (2 * Math.PI * r * 240) / 360;
    const dashOffset = arcLen * (1 - frac);
    const needleDeg = 150 + frac * 240;
    const color = _speedColor(liveMbps, phase);
    const strokePaint = "url(#st-grad-liquid)";

    const arcEl = sr.getElementById("st-arc-active");
    if (arcEl) {
      arcEl.setAttribute("stroke", strokePaint);
      arcEl.setAttribute("stroke-dashoffset", dashOffset.toFixed(2));
    }
    const sheenEl = sr.getElementById("st-arc-sheen");
    if (sheenEl) {
      sheenEl.setAttribute("stroke-dashoffset", dashOffset.toFixed(2));
    }
    const needleEl = sr.getElementById("st-needle");
    if (needleEl) {
      needleEl.style.transform = `rotate(${needleDeg.toFixed(2)}deg)`;
      const hub = needleEl.querySelector("circle");
      if (hub) hub.setAttribute("stroke", color);
    }
    const valEl = sr.getElementById("st-live-val");
    const unitEl = sr.getElementById("st-live-unit");
    if (valEl) {
      if (phase === "ping" && liveLat !== null) {
        valEl.textContent = liveLat.toFixed(1);
        if (unitEl) unitEl.textContent = "ms";
      } else {
        valEl.textContent = liveMbps >= 100 ? liveMbps.toFixed(0) : liveMbps > 0 ? liveMbps.toFixed(1) : "0.0";
        if (unitEl) unitEl.textContent = "Mb/s";
      }
    }
    const phaseLabels = {
      idle: "PRÊT",
      server_select: "SERVEUR",
      ping: "PING",
      download: "DOWNLOAD",
      upload: "UPLOAD",
      done: "TERMINÉ",
      error: "ERREUR",
    };
    const phaseEl = sr.getElementById("st-phase-text");
    if (phaseEl) {
      phaseEl.textContent = phaseLabels[phase] || "PRÊT";
      phaseEl.setAttribute("fill", color);
    }
    const phaseBg = sr.getElementById("st-phase-bg");
    if (phaseBg) {
      phaseBg.setAttribute("stroke", color);
    }
    const srvEl = sr.getElementById("st-server-label");
    if (srvEl && st.server) {
      const sName = typeof st.server === "string"
        ? st.server
        : `${st.server.sponsor || ""}${st.server.name ? ` • ${st.server.name}` : ""}`;
      if (sName) srvEl.textContent = sName;
    }
    const dlBadge = sr.getElementById("st-live-dl");
    if (dlBadge) {
      const dl = st.download_mbps ?? (phase === "download" ? liveMbps : null);
      dlBadge.textContent = dl !== null && dl !== undefined ? `${Number(dl).toFixed(1)} Mb/s` : "—";
    }
    const ulBadge = sr.getElementById("st-live-ul");
    if (ulBadge) {
      const ul = st.upload_mbps ?? (phase === "upload" ? liveMbps : null);
      ulBadge.textContent = ul !== null && ul !== undefined ? `${Number(ul).toFixed(1)} Mb/s` : "—";
    }
    const pingBadgeEl = sr.getElementById("st-live-ping");
    if (pingBadgeEl) {
      const pg = st.ping_ms ?? st.latency_ms ?? (phase === "ping" ? liveLat : null);
      pingBadgeEl.textContent = pg !== null && pg !== undefined ? `${Number(pg).toFixed(1)} ms` : "—";
    }
    const latBadgeEl = sr.getElementById("st-live-lat");
    if (latBadgeEl && liveLat !== null) {
      latBadgeEl.textContent = `${liveLat.toFixed(1)} ms`;
    }
    const sparkWrap = sr.getElementById("st-sparkline-wrap");
    if (sparkWrap) {
      sparkWrap.innerHTML = _renderSpeedtestSparkline(this._speedtestSamples, color);
    }
  }

  _renderHaHeader() {
    return `
      <header class="ha-header ${this._narrow ? "force-show" : ""}">
        <button class="menu-btn" id="btn-ha-menu" title="Menu Home Assistant" aria-label="Menu Home Assistant">☰</button>
        <span class="ha-header-title">DomoLink Box</span>
      </header>
    `;
  }

  _bindHaMenu() {
    const btnHaMenu = this.shadowRoot && this.shadowRoot.getElementById("btn-ha-menu");
    if (btnHaMenu) {
      btnHaMenu.onclick = (e) => {
        e.stopPropagation();
        this.dispatchEvent(
          new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true })
        );
      };
    }
  }

  _render() {
    if (!this.shadowRoot) return;
    const box = this._currentBox();
    const op = (box && box.device && box.device.operator) || "freebox";
    const theme = OPERATOR_THEMES[op] || OPERATOR_THEMES.freebox;
    const isDark = this._isDarkTheme();

    const styles = `
      <style>
        *, *::before, *::after { box-sizing: border-box; }
        :host {
          display: block;
          min-height: 100vh;
          overflow-x: hidden;
          --accent: ${theme.accent};
          --accent-glow: ${theme.glow};
          --dl-bg: ${isDark ? `radial-gradient(circle at 15% 0%, ${theme.glow}, transparent 42%), #0d1117` : `radial-gradient(circle at 15% 0%, ${theme.glow}, transparent 45%), #f3f6fa`};
          --dl-card: ${isDark ? "rgba(22, 27, 34, 0.75)" : "rgba(255, 255, 255, 0.92)"};
          --dl-card-hover: ${isDark ? "rgba(255, 255, 255, 0.08)" : "rgba(15, 23, 42, 0.05)"};
          --dl-text: ${isDark ? "#e6edf3" : "#1e293b"};
          --dl-text-strong: ${isDark ? "#f0f6fc" : "#0f172a"};
          --dl-muted: ${isDark ? "#8b949e" : "#64748b"};
          --dl-border: ${isDark ? "rgba(255, 255, 255, 0.08)" : "rgba(15, 23, 42, 0.10)"};
          --dl-border-strong: ${isDark ? "rgba(255, 255, 255, 0.14)" : "rgba(15, 23, 42, 0.18)"};
          --dl-input-bg: ${isDark ? "#0d1117" : "#ffffff"};
          --dl-glass-bg: ${isDark ? "linear-gradient(135deg, rgba(255, 255, 255, 0.11), rgba(255, 255, 255, 0.04))" : "linear-gradient(135deg, rgba(255, 255, 255, 0.9), rgba(241, 245, 249, 0.8))"};
          --dl-modal-bg: ${isDark ? "#161b22" : "#ffffff"};
          --dl-header-bg: ${isDark ? "rgba(13, 17, 23, 0.92)" : "rgba(248, 250, 252, 0.92)"};
          --dl-code: ${isDark ? "#93c5fd" : "#1d4ed8"};
          --dl-shadow: ${isDark ? "0 12px 32px rgba(0, 0, 0, 0.35)" : "0 8px 24px rgba(15, 23, 42, 0.08)"};
          background: var(--dl-bg);
          color: var(--dl-text);
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        }
        .ha-header {
          display: none;
          align-items: center;
          gap: 14px;
          position: sticky;
          top: 0;
          z-index: 30;
          padding: calc(10px + env(safe-area-inset-top, 0px)) 16px 10px;
          background: var(--dl-header-bg);
          backdrop-filter: blur(12px);
          -webkit-backdrop-filter: blur(12px);
          border-bottom: 1px solid var(--dl-border);
        }
        .ha-header.force-show { display: flex; }
        .ha-header-title {
          font-size: 20px;
          font-weight: 700;
          letter-spacing: 0.01em;
          color: var(--dl-text-strong);
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .wrap { max-width: 1240px; margin: 0 auto; padding: 24px 20px 56px; }
        .topbar {
          display: flex; flex-wrap: nowrap; align-items: center; justify-content: space-between;
          gap: 12px; padding: 12px 18px; border-radius: 16px;
          background: var(--dl-card); backdrop-filter: blur(14px);
          border: 1px solid var(--dl-border);
          box-shadow: var(--dl-shadow);
        }
        .brand { display: flex; align-items: center; gap: 12px; flex: 0 1 auto; min-width: 0; }
        .badge-op {
          padding: 4px 10px; border-radius: 999px; font-size: 10px; font-weight: 700;
          letter-spacing: 0.08em; background: var(--accent); color: #fff; flex-shrink: 0;
        }
        .title-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
        .badge-ver {
          padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600;
          background: var(--dl-card-hover); color: var(--dl-muted);
          border: 1px solid var(--dl-border-strong); white-space: nowrap; flex-shrink: 0;
        }
        h1 { margin: 0; font-size: 18px; font-weight: 700; color: var(--dl-text-strong); white-space: nowrap; }
        .sub { font-size: 11px; color: var(--dl-muted); margin-top: 2px; }
        .actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex: 1 1 auto; min-width: 0; flex-wrap: nowrap; }
        .actions button, .actions select { flex-shrink: 0; }
        .topbar #btn-refresh, .topbar #btn-theme-toggle { padding: 6px 11px; font-size: 12px; }
        select, input[type="search"], input[type="text"], input[type="tel"], input[type="time"], textarea {
          background: var(--dl-input-bg); color: var(--dl-text); border: 1px solid var(--dl-border-strong);
          border-radius: 10px; padding: 8px 12px; font-size: 13px; outline: none;
          font-family: inherit;
        }
        button {
          cursor: pointer; border: 1px solid var(--dl-border-strong);
          background: var(--dl-card-hover); color: var(--dl-text-strong);
          padding: 8px 14px; border-radius: 10px; font-size: 13px; font-weight: 600;
          transition: all 0.15s ease;
        }
        button:hover:not(:disabled) { border-color: var(--accent); background: var(--dl-card-hover); }
        button:disabled { opacity: 0.5; cursor: wait; }
        button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
        button.danger { background: rgba(239, 68, 68, 0.16); border-color: rgba(239, 68, 68, 0.45); color: ${isDark ? "#fca5a5" : "#dc2626"}; }
        .mini-btn { padding: 3px 8px; font-size: 11px; border-radius: 8px; }
        .tabs { display: flex; gap: 8px; margin: 20px 0; flex-wrap: wrap; }
        .tab.active { background: var(--accent); border-color: var(--accent); color: #fff; }
        .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 16px; }
        .card {
          background: var(--dl-card); backdrop-filter: blur(12px);
          border: 1px solid var(--dl-border); border-radius: 16px; padding: 18px 20px;
          box-shadow: ${isDark ? "none" : "0 2px 10px rgba(15, 23, 42, 0.04)"};
        }
        .kpi-label { font-size: 12px; color: var(--dl-muted); text-transform: uppercase; letter-spacing: 0.05em; }
        .kpi-val { font-size: 26px; font-weight: 700; margin-top: 6px; color: var(--dl-text-strong); }
        .kpi-meta { font-size: 12px; color: var(--dl-muted); margin-top: 6px; }
        .pill-ok { color: ${isDark ? "#34d399" : "#059669"}; font-weight: 600; }
        .status-pills { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
        .status-pill {
          display: inline-flex; align-items: center; gap: 5px;
          padding: 4px 9px; border-radius: 999px; font-size: 11px; font-weight: 600;
          background: var(--dl-card-hover); border: 1px solid var(--dl-border);
        }
        .status-pill.ok { color: ${isDark ? "#34d399" : "#059669"}; border-color: rgba(52, 211, 153, 0.35); background: rgba(52, 211, 153, 0.12); }
        .status-pill.ko { color: ${isDark ? "#f87171" : "#dc2626"}; border-color: rgba(248, 113, 113, 0.35); background: rgba(248, 113, 113, 0.12); }
        .status-pill.na { color: var(--dl-muted); }
        .menu-btn {
          display: inline-flex; align-items: center; justify-content: center;
          width: 46px; height: 46px; padding: 0; font-size: 26px; line-height: 1;
          border-radius: 12px; flex-shrink: 0;
          background: var(--dl-card-hover);
          border: 1px solid var(--dl-border-strong);
          color: var(--dl-text-strong);
        }
        .menu-btn:hover:not(:disabled) {
          background: var(--dl-card-hover);
          border-color: var(--dl-border-strong);
        }
        .table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; }
        @media (max-width: 870px) {
          .ha-header { display: flex; }
        }
        @media (max-width: 640px) {
          .wrap { padding: 12px 12px 44px; }
          .topbar { padding: 12px 14px; gap: 12px; flex-direction: column; align-items: stretch; }
          .topbar .actions { width: 100%; justify-content: space-between; }
          .topbar .actions select { flex: 1 1 auto; min-width: 0; }
          .brand { gap: 10px; min-width: 0; }
          .brand > div { min-width: 0; }
          h1 { font-size: 16px; word-break: break-word; }
          .tabs { flex-wrap: nowrap; overflow-x: auto; -webkit-overflow-scrolling: touch; padding-bottom: 4px; margin: 14px 0; scrollbar-width: none; }
          .tabs .tab { white-space: nowrap; flex-shrink: 0; }
          .grid { grid-template-columns: 1fr; gap: 12px; }
          .card { padding: 14px; }
          .ac-wrap { min-width: 0; width: 100%; flex: 1 1 100%; max-width: none; }
          .toast { left: 12px; right: 12px; bottom: 16px; text-align: center; }
          .modal.modal-wide { padding: 16px; max-height: 88vh; }
        }
        .pill-ko { color: ${isDark ? "#f87171" : "#dc2626"}; font-weight: 600; }
        table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 12px; }
        th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--dl-border); }
        th { color: var(--dl-muted); font-weight: 600; font-size: 11px; text-transform: uppercase; }
        code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: var(--dl-code); }
        .qr-wrap { display: flex; flex-wrap: wrap; gap: 24px; align-items: center; margin-top: 12px; }
        .toast {
          position: fixed; bottom: 24px; right: 24px; z-index: 50;
          background: var(--dl-modal-bg); border: 1px solid var(--accent); color: var(--dl-text-strong);
          padding: 12px 18px; border-radius: 12px; box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
        }
        .modal-bg {
          position: fixed; inset: 0; background: rgba(0, 0, 0, 0.65);
          display: flex; align-items: center; justify-content: center; z-index: 60;
        }
        .modal {
          background: var(--dl-modal-bg); border: 1px solid var(--dl-border-strong);
          border-radius: 16px; padding: 24px; max-width: 460px; width: 92%;
          max-height: 88vh; overflow-y: auto;
          box-shadow: 0 20px 50px rgba(0, 0, 0, 0.4);
        }
        .section-title { font-size: 14px; font-weight: 700; margin: 18px 0 10px; color: var(--dl-text-strong); }
        .badge-link {
          display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px;
          background: var(--dl-card-hover); color: var(--dl-code); margin-left: 6px;
        }
        .remote-pad {
          margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--dl-border);
          display: flex; flex-direction: column; gap: 8px; align-items: center;
        }
        .remote-row { display: flex; gap: 8px; justify-content: center; flex-wrap: wrap; }
        .remote-btn { min-width: 46px; padding: 7px 10px; font-size: 12px; }
        .clickable-card { cursor: pointer; transition: border-color 0.15s ease, transform 0.12s ease; }
        .clickable-card:hover { border-color: var(--accent); transform: translateY(-1px); }
        .clickable-row { cursor: pointer; padding: 6px 8px; border-radius: 10px; transition: background 0.15s ease; }
        .clickable-row:hover { background: var(--dl-card-hover); }
        tbody tr.host-row-click { cursor: pointer; transition: background 0.12s ease; }
        tbody tr.host-row-click:hover { background: var(--dl-card-hover); }
        .modal.modal-wide { max-width: 860px; width: 94%; max-height: 84vh; overflow-y: auto; }
        .mesh-tree { display: flex; flex-direction: column; align-items: center; gap: 18px; margin-top: 8px; }
        .mesh-line { width: 2px; height: 22px; background: var(--dl-border-strong); }
        .mesh-row { display: flex; flex-wrap: wrap; gap: 16px; justify-content: center; width: 100%; }
        .mesh-node { min-width: 230px; max-width: 300px; flex: 1 1 230px; }
        .mesh-svg-wrap {
          width: 100%; overflow: hidden; cursor: grab; touch-action: none;
          position: relative; border-radius: 12px; border: 1px solid var(--dl-border);
          background: ${isDark ? "rgba(13, 17, 23, 0.45)" : "rgba(241, 245, 249, 0.7)"};
        }
        .mesh-svg-wrap.dragging { cursor: grabbing; }
        .mesh-node-gw, .mesh-node-rep, .star-sat {
          transform-box: fill-box; transform-origin: center;
          transition: transform 0.24s cubic-bezier(0.22, 1, 0.36, 1), filter 0.24s ease;
        }
        .mesh-node-gw:hover { transform: scale(1.18); filter: drop-shadow(0 0 14px var(--accent)); }
        .mesh-node-rep:hover { transform: scale(1.22); filter: drop-shadow(0 0 12px #38bdf8); }
        .star-sat:hover { transform: scale(1.28); filter: drop-shadow(0 0 8px #38bdf8); }
        @keyframes meshPulse {
          0%, 100% { stroke-opacity: 0.22; transform: scale(1); }
          50% { stroke-opacity: 0.58; transform: scale(1.07); }
        }
        #mesh-gw-halo { transform-box: fill-box; transform-origin: center; animation: meshPulse 2.8s ease-in-out infinite; }
        .mesh-band-pill { cursor: pointer; transition: all 0.15s ease; }
        .mesh-band-pill:hover { border-color: #38bdf8; transform: translateY(-1px); }
        .mesh-band-pill.active {
          background: linear-gradient(135deg, var(--accent), #0284c7);
          border-color: #38bdf8; color: #fff; box-shadow: 0 0 12px rgba(56, 189, 248, 0.35);
        }
        .acc-head {
          display: flex; justify-content: space-between; align-items: center; gap: 10px;
          cursor: pointer; user-select: none;
        }
        .acc-chev { font-size: 14px; color: var(--dl-muted); transition: transform 0.18s ease; }
        .ac-wrap { position: relative; min-width: 290px; flex: 1 1 290px; max-width: 440px; }
        .ac-wrap input { width: 100%; box-sizing: border-box; padding-right: 30px; }
        .ac-clear {
          position: absolute; right: 8px; top: 50%; transform: translateY(-50%);
          background: transparent; border: none; color: var(--dl-muted); padding: 2px 6px; font-size: 13px;
        }
        .ac-list {
          position: absolute; left: 0; right: 0; top: calc(100% + 4px); z-index: 40;
          background: var(--dl-modal-bg); border: 1px solid var(--dl-border-strong);
          border-radius: 12px; box-shadow: 0 14px 32px rgba(0, 0, 0, 0.35);
          max-height: 290px; overflow-y: auto;
        }
        .ac-item {
          display: flex; justify-content: space-between; align-items: center; gap: 10px;
          padding: 9px 12px; cursor: pointer; border-bottom: 1px solid var(--dl-border);
        }
        .ac-item:last-child { border-bottom: none; }
        .ac-item:hover, .ac-item.selected { background: var(--dl-card-hover); }
        .ac-item.selected { border-left: 3px solid var(--accent); }
        .qual-row {
          display: inline-flex; align-items: center; gap: 7px; flex-wrap: wrap;
          margin-left: 6px; vertical-align: middle;
        }
        .qual-badge {
          display: inline-flex; align-items: center; gap: 4px;
          padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
          border: 1px solid currentColor; background: var(--dl-card-hover);
        }
        .qual-bar-track {
          display: inline-block; width: 52px; height: 5px; border-radius: 999px;
          background: var(--dl-border-strong); overflow: hidden; vertical-align: middle;
        }
        .qual-bar-fill { height: 100%; border-radius: 999px; transition: width 0.3s ease; }
        .qual-hint { font-size: 11px; color: var(--dl-muted); margin-top: 3px; }
        .st-server-bar {
          display: flex; flex-wrap: wrap; align-items: center; gap: 10px;
          justify-content: space-between;
        }
        .st-server-bar select { flex: 1 1 320px; min-width: 220px; }
        .st-hero {
          display: flex; flex-direction: column; align-items: center; gap: 14px;
          padding: 24px 20px; margin-top: 16px; position: relative; overflow: hidden;
          background: var(--dl-glass-bg);
          backdrop-filter: blur(22px) saturate(180%);
          -webkit-backdrop-filter: blur(22px) saturate(180%);
          border: 1px solid var(--dl-border-strong);
          box-shadow: var(--dl-shadow);
        }
        .st-glass-badges {
          display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 8px;
        }
        .st-glass-badge {
          display: inline-flex; align-items: center; gap: 6px;
          padding: 5px 11px; border-radius: 999px; font-size: 12px; font-weight: 700;
          background: var(--dl-glass-bg);
          backdrop-filter: blur(12px) saturate(160%);
          -webkit-backdrop-filter: blur(12px) saturate(160%);
          border: 1px solid var(--dl-border-strong);
          color: var(--dl-text-strong);
        }
        .st-glass-badge-sm {
          display: inline-flex; align-items: center; gap: 3px;
          padding: 2px 7px; border-radius: 999px; font-size: 10px; font-weight: 700; line-height: 1.3;
          background: var(--dl-glass-bg);
          backdrop-filter: blur(10px) saturate(160%);
          -webkit-backdrop-filter: blur(10px) saturate(160%);
          border: 1px solid var(--dl-border-strong);
          color: var(--dl-text-strong); white-space: nowrap;
        }
        .topbar .status-pill { padding: 2px 7px; font-size: 10px; line-height: 1.3; gap: 4px; white-space: nowrap; }
        .topbar-badges-wrap {
          display: flex; flex-direction: column; align-items: flex-end; gap: 4px; min-width: 0;
        }
        .topbar-badges-wrap .status-pills { gap: 4px; justify-content: flex-end; flex-wrap: nowrap; }
        @media (max-width: 1080px) {
          .topbar { flex-wrap: wrap; }
          .actions { flex-wrap: wrap; }
          .topbar-badges-wrap { align-items: flex-start; width: 100%; }
          .topbar-badges-wrap .status-pills { flex-wrap: wrap; justify-content: flex-start; }
        }
        .st-go-btn {
          min-width: 210px; padding: 13px 28px; border-radius: 999px;
          font-size: 15px; font-weight: 700; letter-spacing: 0.04em;
          background: linear-gradient(135deg, var(--accent), #38bdf8);
          border: none; color: #fff; box-shadow: 0 8px 24px rgba(56, 189, 248, 0.28);
        }
        .st-go-btn:hover:not(:disabled) { transform: translateY(-1px); filter: brightness(1.08); }
        .st-go-btn:disabled { opacity: 0.65; cursor: wait; }
        .st-results-grid {
          display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
          gap: 12px; margin-top: 16px;
        }
        .st-grade-badge {
          display: inline-flex; align-items: center; justify-content: center;
          width: 44px; height: 44px; border-radius: 12px; font-size: 20px; font-weight: 800;
          border: 2px solid currentColor; background: var(--dl-card-hover);
        }
        .uptime-bar-48 {
          display: flex; align-items: stretch; gap: 2px; height: 20px; width: 100%;
        }
        .uptime-seg {
          flex: 1 1 0; min-width: 2px; border-radius: 2px;
          transition: transform 0.12s ease, opacity 0.12s ease;
          cursor: default;
        }
        .uptime-seg:hover { transform: scaleY(1.18); opacity: 0.9; }
        .ports-strip {
          display: flex; flex-wrap: wrap; gap: 10px; align-items: stretch;
        }
        .port-chip {
          display: flex; flex-direction: column; align-items: center; justify-content: center;
          gap: 4px; padding: 10px 12px; border-radius: 12px; min-width: 82px;
          background: var(--dl-input-bg); border: 1px solid var(--dl-border);
        }
        .port-chip.up { border-color: var(--dl-border-strong); }
        .port-chip.down { opacity: 0.65; }
        .port-name { font-size: 11px; font-weight: 700; color: var(--dl-text-strong); text-align: center; }
        .port-speed { font-size: 10px; font-weight: 600; text-align: center; }
        .diag-result-box {
          margin-top: 12px; padding: 12px; border-radius: 12px;
          background: var(--dl-input-bg); border: 1px solid var(--dl-border);
        }
        .profile-mac-list {
          max-height: 190px; overflow-y: auto; border: 1px solid var(--dl-border);
          border-radius: 10px; padding: 8px; display: flex; flex-direction: column; gap: 6px;
          background: var(--dl-input-bg);
        }
        @keyframes dl-flame-halo {
          0%, 100% {
            box-shadow: 0 0 6px rgba(249, 115, 22, 0.45), 0 0 14px rgba(239, 68, 68, 0.25), inset 0 0 6px rgba(251, 191, 36, 0.14);
            border-color: rgba(249, 115, 22, 0.85);
          }
          50% {
            box-shadow: 0 0 12px rgba(251, 146, 60, 0.82), 0 0 24px rgba(239, 68, 68, 0.42), inset 0 0 10px rgba(251, 191, 36, 0.26);
            border-color: rgba(251, 191, 36, 0.95);
          }
        }
        .flame-badge {
          display: inline-flex; align-items: center; gap: 4px;
          padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
          color: ${isDark ? "#fed7aa" : "#9a3412"};
          background: ${isDark
            ? "linear-gradient(135deg, rgba(249, 115, 22, 0.26), rgba(239, 68, 68, 0.22))"
            : "linear-gradient(135deg, rgba(251, 146, 60, 0.24), rgba(249, 115, 22, 0.16))"};
          border: 1px solid rgba(249, 115, 22, 0.8);
          animation: dl-flame-halo 2.4s ease-in-out infinite;
          text-decoration: none;
        }
        .badge-ver.flame-badge {
          font-size: 10px; padding: 2px 7px;
        }
        .status-pill.upd {
          cursor: pointer; font-weight: 700;
          color: ${isDark ? "#fed7aa" : "#9a3412"};
          background: ${isDark
            ? "linear-gradient(135deg, rgba(249, 115, 22, 0.28), rgba(239, 68, 68, 0.24))"
            : "linear-gradient(135deg, rgba(251, 146, 60, 0.26), rgba(249, 115, 22, 0.16))"};
          border: 1px solid rgba(249, 115, 22, 0.85);
          animation: dl-flame-halo 2.4s ease-in-out infinite;
        }
        .status-pill.upd:hover { filter: brightness(1.12); }
        .tab.has-update {
          border-color: rgba(249, 115, 22, 0.85);
          animation: dl-flame-halo 2.4s ease-in-out infinite;
        }
        .tab .upd-dot {
          display: inline-flex; align-items: center; justify-content: center;
          margin-left: 6px; padding: 0 6px; height: 16px; border-radius: 999px;
          font-size: 10px; font-weight: 800;
          background: linear-gradient(135deg, #f97316, #ef4444);
          color: #ffffff;
        }
        .card.has-update {
          border-color: rgba(249, 115, 22, 0.65);
          box-shadow: 0 0 14px rgba(249, 115, 22, 0.14);
        }
        @media (prefers-reduced-motion: reduce) {
          .flame-badge, .status-pill.upd, .tab.has-update { animation: none; }
        }
      </style>
    `;

    if (!box) {
      this.shadowRoot.innerHTML = `${styles}
        ${this._renderHaHeader()}
        <div class="wrap">
          <div class="card">
            <h1>DomoLink Box</h1>
            <p class="sub">Aucune box configurée ou données en cours de chargement...</p>
          </div>
        </div>`;
      this._bindHaMenu();
      return;
    }

    const dev = box.device || {};
    const wan = box.wan || {};
    const wifi = box.wifi || {};
    const caps = box.capabilities || {};
    const hosts = Array.isArray(box.hosts) ? box.hosts : [];
    const calls = Array.isArray(box.calls) ? box.calls : [];
    const repeaters = Array.isArray(box.repeaters) ? box.repeaters : [];
    const players = Array.isArray(box.players) ? box.players : [];
    const lineDiag = box.line_diag || {};
    const natRules = Array.isArray(box.nat_rules) ? box.nat_rules : [];
    const dhcpLeases = Array.isArray(box.dhcp_leases) ? box.dhcp_leases : [];
    const history = Array.isArray(box.history) ? box.history : [];
    const speedtest = box.last_speedtest || null;
    const disks = Array.isArray(box.disks) ? box.disks : [];
    const auditScore = Number(box.audit_score ?? 100);
    const auditIssues = Array.isArray(box.audit_issues) ? box.audit_issues : [];
    const unknownHosts = hosts.filter((h) => h.is_new_unknown);
    const onlineHosts = hosts.filter((h) => h.active).length;
    const directWifiHosts = hosts.filter(
      (h) => h.active && h.connection_type === "wifi" && (!h.parent_node_id || h.parent_node_id === "gateway")
    ).length;
    const directEthHosts = hosts.filter(
      (h) => h.active && h.connection_type === "ethernet" && (!h.parent_node_id || h.parent_node_id === "gateway")
    ).length;
    const repeaterClients = hosts.filter(
      (h) => h.active && h.parent_node_id && h.parent_node_id !== "gateway"
    ).length;
    const onlineRepeatersCount = repeaters.filter((r) => r.online).length;
    const activeWifiHostsCount = hosts.filter(
      (h) => h.active && h.connection_type === "wifi"
    ).length;
    const wifiMeshOnly = !wifi.enabled && (onlineRepeatersCount > 0 || activeWifiHostsCount > 0);

    const hasOptic = lineDiag.sfp_rx_power_dbm !== null && lineDiag.sfp_rx_power_dbm !== undefined;
    const hasDsl = !hasOptic && lineDiag.dsl_noise_down_db !== null && lineDiag.dsl_noise_down_db !== undefined;
    const opticQual = hasOptic ? _assessOpticalQuality(lineDiag.sfp_rx_power_dbm, lineDiag.sfp_tx_power_dbm) : null;
    const dslQual = hasDsl ? _assessDslQuality(lineDiag.dsl_noise_down_db) : null;
    const cellular = box.cellular && typeof box.cellular === "object" ? box.cellular : null;
    const cellQual = cellular ? _assessCellularQuality(cellular.rsrp_dbm, cellular.sinr_db) : null;
    const smsMessages = Array.isArray(box.sms_messages) ? box.sms_messages : [];
    const unreadSmsCount = smsMessages.filter((m) => m.unread).length;
    const boxFwUpdate = Boolean(dev.firmware_update_available);
    const repUpdatesCount = repeaters.filter((r) => r.firmware_update_available).length;
    const playerUpdatesCount = players.filter((p) => p.firmware_update_available).length;
    const equipUpdatesCount = repUpdatesCount + playerUpdatesCount;
    const integUpdate = this._integrationUpdate;
    const totalUpdatesCount = (boxFwUpdate ? 1 : 0) + equipUpdatesCount + (integUpdate ? 1 : 0);
    const updateTooltipParts = [];
    if (boxFwUpdate) {
      updateTooltipParts.push(
        `Box : ${dev.firmware_version || "?"}${dev.latest_firmware_version ? ` → ${dev.latest_firmware_version}` : " (MAJ dispo)"}`
      );
    }
    if (repUpdatesCount > 0) {
      updateTooltipParts.push(`${repUpdatesCount} répéteur(s) Wi-Fi`);
    }
    if (playerUpdatesCount > 0) {
      updateTooltipParts.push(`${playerUpdatesCount} player(s) TV`);
    }
    if (integUpdate) {
      updateTooltipParts.push(`DomoLink Box : v${integUpdate.installed_version || this._version} → v${integUpdate.latest_version}`);
    }
    const updateTooltip = updateTooltipParts.join(" • ");

    const selectorHtml = this._boxes.length > 1
      ? `<select id="sel-box">${this._boxes
          .map(
            (b) =>
              `<option value="${_escapeHtml(b.entry_id)}" ${
                b.entry_id === box.entry_id ? "selected" : ""
              }>${_escapeHtml(b.device && b.device.model_name)}</option>`
          )
          .join("")}</select>`
      : "";

    let tabContent = "";
    if (this._activeTab === "overview") {
      const dyndnsEntries = dev.dyndns_status && typeof dev.dyndns_status === "object"
        ? Object.entries(dev.dyndns_status)
        : [];
      const curPing = wan.ping_ms !== null && wan.ping_ms !== undefined
        ? Number(wan.ping_ms)
        : (speedtest && speedtest.latency_ms !== null && speedtest.latency_ms !== undefined ? Number(speedtest.latency_ms) : null);
      const pingQual = _assessLatencyQuality(curPing);
      const pingBadge = curPing === null
        ? ""
        : `<span class="qual-badge" style="color:${pingQual.color};margin-left:6px;">${_escapeHtml(pingQual.label)}</span>`;

      // 4 badges supplémentaires : Qualité Wi-Fi globale, Santé Box, Sécurité LAN (+ Jitter/Perte dans Speedtest)
      const wifiSignals = hosts
        .filter((h) => h.active && h.connection_type === "wifi" && h.rssi_dbm !== null && h.rssi_dbm !== undefined)
        .map((h) => Number(h.rssi_dbm))
        .filter((v) => !Number.isNaN(v));
      const avgRssi = wifiSignals.length > 0
        ? Math.round(wifiSignals.reduce((a, b) => a + b, 0) / wifiSignals.length)
        : null;
      const weakWifiCount = wifiSignals.filter((v) => v < -72).length;
      const wifiQualColor = avgRssi === null ? "#9fb0c3" : avgRssi >= -62 ? "#34d399" : avgRssi >= -72 ? "#fbbf24" : "#f87171";
      const wifiQualLabel = avgRssi === null ? "N/A" : avgRssi >= -62 ? "Excellent" : avgRssi >= -72 ? "Correct" : "Faible";

      const tempVal = dev.cpu_temp_c !== null && dev.cpu_temp_c !== undefined ? Number(dev.cpu_temp_c) : null;
      const tempColor = tempVal === null ? "#9fb0c3" : tempVal <= 65 ? "#34d399" : tempVal <= 78 ? "#fbbf24" : "#f87171";

      const secColor = auditScore >= 85 && !dev.remote_access_enabled ? "#34d399" : auditScore >= 60 ? "#fbbf24" : "#f87171";

      tabContent = `
        <div class="grid">
          <div class="card">
            <div class="kpi-label">Lien Internet (${_escapeHtml((wan.link_type || "WAN").toUpperCase())})</div>
            <div class="kpi-val">${wan.connected ? '<span class="pill-ok">● Connecté</span>' : '<span class="pill-ko">● Hors ligne</span>'}</div>
            <div class="kpi-meta">IP Interne : <code>${_escapeHtml(dev.lan_ip || "—")}</code></div>
            <div class="kpi-meta">
              IPv4 Externe : <code>${_escapeHtml(wan.ipv4_address || "—")}</code>
              ${
                wan.ipv4_type === "full_stack"
                  ? ' <span class="qual-badge" style="color:#34d399;" title="IPv4 publique dédiée (NAT / VPN compatibles)">Full-Stack</span>'
                  : wan.ipv4_type === "cgnat"
                    ? ' <span class="qual-badge" style="color:#fbbf24;" title="IPv4 partagée CGNAT (100.64.0.0/10) — redirections de ports entrantes limitées">CGNAT</span>'
                    : wan.ipv4_type === "private"
                      ? ' <span class="qual-badge" style="color:#9fb0c3;" title="IPv4 WAN privée (double NAT)">Double NAT</span>'
                      : ""
              }
            </div>
            ${
              wan.ipv6_prefix
                ? `<div class="kpi-meta">Préfixe IPv6 : <code>${_escapeHtml(wan.ipv6_prefix)}</code></div>`
                : ""
            }
            ${
              box.outage_stats && (box.outage_stats.outages_total > 0)
                ? `<div class="kpi-meta">Coupures : <strong>${_escapeHtml(box.outage_stats.outages_today || 0)}</strong> auj. • <strong>${_escapeHtml(box.outage_stats.outages_total)}</strong> total</div>`
                : ""
            }
            ${_renderUptimeBar48h(box.wan_uptime, wan.connected)}
            ${
              box.wan_uptime && Array.isArray(box.wan_uptime.recent_events) && box.wan_uptime.recent_events.length > 0
                ? `<div style="margin-top:8px;"><button id="btn-open-uptime-modal-list" data-open-uptime-modal="1" style="padding:4px 10px;font-size:11px;">📋 Journal coupures (${box.wan_uptime.recent_events.length})</button></div>`
                : ""
            }
          </div>
          <div class="card">
            <div class="kpi-label">Débit Descendant (DL)</div>
            <div class="kpi-val">↓ ${_escapeHtml(_formatRate(wan.rate_down_kbps))}</div>
            ${_renderRateBar(wan.rate_down_kbps, wan.max_down_kbps, "#34d399")}
            <div class="kpi-meta">${wan.max_down_kbps ? `Capacité max : ${_escapeHtml(_formatRate(wan.max_down_kbps))}` : "Temps réel local"}</div>
          </div>
          <div class="card">
            <div class="kpi-label">Débit Montant (UL)</div>
            <div class="kpi-val">↑ ${_escapeHtml(_formatRate(wan.rate_up_kbps))}</div>
            ${_renderRateBar(wan.rate_up_kbps, wan.max_up_kbps, theme.accent)}
            <div class="kpi-meta">${wan.max_up_kbps ? `Capacité max : ${_escapeHtml(_formatRate(wan.max_up_kbps))}` : "Temps réel local"}</div>
          </div>
          <div class="card clickable-card" id="card-open-box-modal" title="Cliquer pour voir les appareils connectés directement à la box">
            <div class="kpi-label">Réseau Local & Système</div>
            <div class="kpi-val">${onlineHosts} <span style="font-size:15px;font-weight:500;color:#8b949e">/ ${hosts.length} appareils</span></div>
            <div class="kpi-meta">Wi-Fi Box : <strong style="color:var(--text)">${directWifiHosts}</strong> • RJ45/SFP Box : <strong style="color:var(--text)">${directEthHosts}</strong> • Répéteurs : <strong style="color:var(--text)">${repeaterClients}</strong></div>
            <div class="kpi-meta">Uptime : ${_escapeHtml(_formatUptime(dev.uptime_seconds))}${
              dev.cpu_temp_c !== null && dev.cpu_temp_c !== undefined
                ? ` • Temp : ${_escapeHtml(dev.cpu_temp_c)}°C`
                : ""
            } • <span style="color:var(--accent)">Voir détails ↗</span></div>
            <div class="st-glass-badges" style="justify-content:flex-start;margin-top:8px;">
              ${
                avgRssi !== null
                  ? `<span class="st-glass-badge" style="border-color:${wifiQualColor}66;"><span style="color:${wifiQualColor};">📶 Wi-Fi</span> ${_escapeHtml(avgRssi)} dBm (${_escapeHtml(wifiQualLabel)}${weakWifiCount > 0 ? ` • ${weakWifiCount} faible${weakWifiCount > 1 ? "s" : ""}` : ""})</span>`
                  : `<span class="st-glass-badge" style="border-color:${wifiMeshOnly ? "rgba(52,211,153,0.45)" : "rgba(159,176,195,0.35)"};"><span>📶 Wi-Fi</span> ${wifi.enabled ? "Actif" : (wifiMeshOnly ? "Mesh actif" : "Inactif")}</span>`
              }
              <span class="st-glass-badge" style="border-color:${tempColor}66;"><span style="color:${tempColor};">🌡️ Box</span> ${tempVal !== null ? `${_escapeHtml(tempVal)}°C • ` : ""}${_escapeHtml(_formatUptime(dev.uptime_seconds))}</span>
            </div>
          </div>
        </div>
        <div class="card ${boxFwUpdate ? "has-update" : ""}" id="card-quick-controls" style="margin-top:16px;display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;">
          <div>
            <strong>Contrôles Rapides & Services</strong>
            <div class="sub">Firmware ${
              boxFwUpdate
                ? (dev.firmware_release_url && /^https?:\/\//i.test(dev.firmware_release_url)
                    ? `<a class="flame-badge" href="${_escapeHtml(dev.firmware_release_url)}" target="_blank" rel="noopener noreferrer" title="Mise à jour firmware disponible — cliquer pour voir les notes de version">🔥 ${_escapeHtml(dev.firmware_version || "—")}${dev.latest_firmware_version ? ` → ${_escapeHtml(dev.latest_firmware_version)}` : " • MAJ dispo"} ↗</a>`
                    : `<span class="flame-badge" title="Mise à jour firmware disponible">🔥 ${_escapeHtml(dev.firmware_version || "—")}${dev.latest_firmware_version ? ` → ${_escapeHtml(dev.latest_firmware_version)}` : " • MAJ dispo"}</span>`)
                : _escapeHtml(dev.firmware_version || "—")
            } • Série ${_escapeHtml(dev.serial_or_uid || "—")}${
              dev.remote_access_enabled !== null && dev.remote_access_enabled !== undefined
                ? ` • Accès distant : <strong style="color:${dev.remote_access_enabled ? "#f59e0b" : "#34d399"}">${dev.remote_access_enabled ? "Actif" : "Désactivé"}</strong>`
                : ""
            }${
              dev.last_reboot_reason
                ? ` • Dernier reboot : <strong style="color:var(--text)">${_escapeHtml(dev.last_reboot_reason)}</strong>`
                : ""
            }</div>
            ${
              dyndnsEntries.length > 0
                ? `<div class="status-pills" style="margin-top:8px;">
                    <span class="sub" style="margin-right:4px;">DynDNS :</span>
                    ${dyndnsEntries
                      .map(
                        ([name, ok]) =>
                          `<span class="status-pill ${ok ? "ok" : "ko"}">● ${_escapeHtml(name)} : ${ok ? "OK" : "KO"}</span>`
                      )
                      .join("")}
                  </div>`
                : ""
            }
          </div>
          <div class="actions">
            ${
              caps.supports_wifi_toggle
                ? `<button id="btn-toggle-wifi" ${this._busy ? "disabled" : ""}>${
                    wifi.enabled ? "Désactiver Wi-Fi" : "Activer Wi-Fi"
                  }</button>`
                : ""
            }
            ${
              caps.supports_wps
                ? (() => {
                    const rem = this._wpsRemainingSeconds();
                    return `<button id="btn-start-wps" ${this._busy || rem > 0 ? "disabled" : ""}>${
                      rem > 0 ? `📶 WPS actif (${rem}s)…` : "📶 Appairage WPS (2 min)"
                    }</button>`;
                  })()
                : ""
            }
            ${
              caps.supports_led_toggle
                ? `<button id="btn-toggle-led" ${this._busy ? "disabled" : ""}>${
                    dev.led_enabled ? "Éteindre LEDs" : "Allumer LEDs"
                  }</button>`
                : ""
            }
            ${
              caps.supports_mobile_data_toggle
                ? `<button id="btn-toggle-mobile-data" ${this._busy ? "disabled" : ""}>${
                    cellular && cellular.mobile_data_enabled === false ? "Activer Data 4G/5G" : "Désactiver Data 4G/5G"
                  }</button>`
                : ""
            }
            <button class="danger" id="btn-ask-reboot">Redémarrer la Box</button>
          </div>
        </div>
        ${_renderPhysicalPortsStrip(box.physical_ports)}
        ${(() => {
          const fx = box.freebox_extras || {};
          const hasDl = fx.downloads && typeof fx.downloads === "object";
          const hasVms = Array.isArray(fx.vms) && fx.vms.length > 0;
          const hasRaid = Array.isArray(fx.raid) && fx.raid.length > 0;
          const hasWg = typeof fx.wireguard_enabled === "boolean";
          if (!hasDl && !hasVms && !hasRaid && !hasWg) return "";
          return `<div class="card" style="margin-top:16px;">
            <strong style="display:block;margin-bottom:8px;">🧩 Freebox OS — Services avancés</strong>
            <div class="status-pills" style="flex-wrap:wrap;gap:8px;">
              ${hasDl ? `<span class="status-pill ok">⬇ Téléchargements : ${_escapeHtml(fx.downloads.nb_tasks_active || 0)} actif(s) (${_escapeHtml(_formatRate(fx.downloads.rx_rate_kbps || 0))})</span>` : ""}
              ${hasWg ? `<span class="status-pill ${fx.wireguard_enabled ? "ok" : ""}">🛡 VPN WireGuard : ${fx.wireguard_enabled ? "Actif" : "Inactif"}</span>` : ""}
              ${hasVms ? fx.vms.map((v) => `<span class="status-pill ${v.status === "running" ? "ok" : ""}">🖥 VM ${_escapeHtml(v.name)} : ${_escapeHtml(v.status)}</span>`).join("") : ""}
              ${hasRaid ? fx.raid.map((r) => `<span class="status-pill ${r.degraded ? "ko" : "ok"}">💾 RAID${_escapeHtml(r.level)} ${_escapeHtml(r.name)} : ${r.degraded ? "Dégradé" : _escapeHtml(r.state)}</span>`).join("") : ""}
            </div>
          </div>`;
        })()}
        <div class="grid" style="margin-top:16px;">
          <div class="card">
            <div class="kpi-label">Historique Débit Local</div>
            ${_renderBandwidthSparkline(history, theme.accent)}
          </div>
          <div class="card">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;">
              <div>
                <div class="kpi-label">Ping / Latence & Diagnostic</div>
                <div style="font-size:20px;font-weight:700;margin-top:4px;color:var(--text);">
                  ${curPing !== null ? `${_escapeHtml(curPing.toFixed(1))} ms` : "—"} ${pingBadge}
                </div>
              </div>
              <button id="btn-run-speedtest" ${this._busy ? "disabled" : ""}>⚡ Tester</button>
            </div>
            ${_renderPingSparkline(history)}
            <div class="kpi-meta" style="margin-top:8px;">
              ${
                hasOptic
                  ? `<div>
                      Optique RX : <strong style="color:var(--text)">${_escapeHtml(lineDiag.sfp_rx_power_dbm)} dBm</strong>${
                        lineDiag.sfp_tx_power_dbm !== null && lineDiag.sfp_tx_power_dbm !== undefined
                          ? ` • TX : <strong style="color:var(--text)">${_escapeHtml(lineDiag.sfp_tx_power_dbm)} dBm</strong>`
                          : ""
                      }
                      <span class="qual-row">
                        <span class="qual-badge" style="color:${opticQual.color};">${_escapeHtml(opticQual.label)}</span>
                        <span class="qual-bar-track"><span class="qual-bar-fill" style="width:${opticQual.pct}%;background:${opticQual.color};"></span></span>
                        ${
                          opticQual.txStatus
                            ? `<span class="qual-badge" style="color:${opticQual.txColor};">${_escapeHtml(opticQual.txStatus)}</span>`
                            : ""
                        }
                      </span>
                      <div class="qual-hint">${_escapeHtml(opticQual.hint)}</div>
                    </div>`
                  : hasDsl
                    ? `<div>
                        Marge DSL : <strong style="color:var(--text)">${_escapeHtml(lineDiag.dsl_noise_down_db)} dB</strong> • Atténuation : ${_escapeHtml(lineDiag.dsl_attn_down_db ?? "—")} dB
                        <span class="qual-row">
                          <span class="qual-badge" style="color:${dslQual.color};">${_escapeHtml(dslQual.label)}</span>
                          <span class="qual-bar-track"><span class="qual-bar-fill" style="width:${dslQual.pct}%;background:${dslQual.color};"></span></span>
                        </span>
                        <div class="qual-hint">${_escapeHtml(dslQual.hint)}</div>
                      </div>`
                    : cellular
                      ? `<div style="display:flex;flex-direction:column;gap:4px;">
                          <div>
                            <strong style="color:#f0f6fc;">Radio Cellulaire &amp; SIM</strong>
                            ${
                              cellQual
                                ? `<span class="qual-row">
                                    <span class="qual-badge" style="color:${cellQual.color};">${_escapeHtml(cellQual.label)}</span>
                                    <span class="qual-bar-track"><span class="qual-bar-fill" style="width:${cellQual.pct}%;background:${cellQual.color};"></span></span>
                                  </span>`
                                : ""
                            }
                          </div>
                          <div>
                            Opérateur : <strong style="color:var(--text)">${_escapeHtml(cellular.operator_name || cellular.plmn || "—")}</strong>${
                              cellular.operator_name && cellular.plmn ? ` (${_escapeHtml(cellular.plmn)})` : ""
                            }${
                              cellular.band ? ` • Bande : <strong style="color:var(--text)">${_escapeHtml(cellular.band)}</strong>` : ""
                            }
                          </div>
                          <div>
                            RSRP : <strong style="color:var(--text)">${cellular.rsrp_dbm !== null && cellular.rsrp_dbm !== undefined ? `${_escapeHtml(cellular.rsrp_dbm)} dBm` : "—"}</strong>
                            • RSRQ : <strong style="color:var(--text)">${cellular.rsrq_db !== null && cellular.rsrq_db !== undefined ? `${_escapeHtml(cellular.rsrq_db)} dB` : "—"}</strong>
                            • SINR : <strong style="color:var(--text)">${cellular.sinr_db !== null && cellular.sinr_db !== undefined ? `${_escapeHtml(cellular.sinr_db)} dB` : "—"}</strong>
                          </div>
                          ${
                            (cellular.nr_rsrp_dbm !== null && cellular.nr_rsrp_dbm !== undefined) ||
                            (cellular.nr_sinr_db !== null && cellular.nr_sinr_db !== undefined)
                              ? `<div>
                                  5G NR RSRP : <strong style="color:var(--text)">${cellular.nr_rsrp_dbm !== null && cellular.nr_rsrp_dbm !== undefined ? `${_escapeHtml(cellular.nr_rsrp_dbm)} dBm` : "—"}</strong>
                                  • 5G NR SINR : <strong style="color:var(--text)">${cellular.nr_sinr_db !== null && cellular.nr_sinr_db !== undefined ? `${_escapeHtml(cellular.nr_sinr_db)} dB` : "—"}</strong>
                                </div>`
                              : ""
                          }
                          <div>
                            SIM : <strong style="color:var(--text)">${_escapeHtml(cellular.sim_status || "—")}</strong>${
                              cellular.data_used_month_bytes !== null && cellular.data_used_month_bytes !== undefined
                                ? ` • Data mensuelle : <strong style="color:var(--text)">${_escapeHtml(_formatBytesGb(cellular.data_used_month_bytes))}</strong>`
                                : ""
                            }
                          </div>
                          ${cellQual ? `<div class="qual-hint">${_escapeHtml(cellQual.hint)}</div>` : ""}
                        </div>`
                      : "Métriques physiques optiques/DSL non exposées par cette box"
              }
            </div>
          </div>
        </div>
        <div class="grid" style="margin-top:16px;">
          <div class="card">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <div class="kpi-label">Audit Santé Réseau</div>
              <strong style="font-size:20px;color:${auditScore >= 85 ? "#34d399" : (auditScore >= 60 ? "#fbbf24" : "#f87171")}">${_escapeHtml(auditScore)} / 100</strong>
            </div>
            <div class="st-glass-badges" style="justify-content:flex-start;margin-top:8px;">
              <span class="st-glass-badge" style="border-color:${secColor}66;"><span style="color:${secColor};">🛡️ Sécurité LAN</span> ${auditScore}/100</span>
              ${
                dev.remote_access_enabled !== null && dev.remote_access_enabled !== undefined
                  ? `<span class="st-glass-badge" style="border-color:${dev.remote_access_enabled ? "rgba(245,158,11,0.45)" : "rgba(52,211,153,0.45)"};"><span style="color:${dev.remote_access_enabled ? "#f59e0b" : "#34d399"};">🔐 Accès distant</span> ${dev.remote_access_enabled ? "Actif" : "Désactivé"}</span>`
                  : ""
              }
              <span class="st-glass-badge" style="border-color:${unknownHosts.length > 0 ? "rgba(251,191,36,0.45)" : "rgba(52,211,153,0.45)"};"><span style="color:${unknownHosts.length > 0 ? "#fbbf24" : "#34d399"};">👁️ Inconnus</span> ${unknownHosts.length}</span>
            </div>
            ${
              auditIssues.length === 0
                ? '<div class="kpi-meta" style="color:#34d399;">● Aucun problème détecté sur le réseau local.</div>'
                : `<div style="margin-top:10px;display:flex;flex-direction:column;gap:8px;max-height:180px;overflow-y:auto;">
                    ${auditIssues
                      .slice(0, 8)
                      .map(
                        (iss) => `<div style="padding:8px 10px;border-radius:8px;background:rgba(255,255,255,0.04);border-left:3px solid ${iss.severity === "warning" ? "#fbbf24" : "#38bdf8"};">
                          <div style="font-size:12px;font-weight:600;">${_escapeHtml(iss.title)}</div>
                          <div class="sub">${_escapeHtml(iss.recommendation)}</div>
                        </div>`
                      )
                      .join("")}
                  </div>`
            }
          </div>
          ${
            disks.length > 0
              ? `<div class="card">
                  <div class="kpi-label">Stockage & Disques Box (${disks.length})</div>
                  <div style="margin-top:10px;display:flex;flex-direction:column;gap:10px;">
                    ${disks
                      .map((dk) => {
                        const pct = dk.total_bytes > 0 ? Math.min(100, Math.round((dk.used_bytes / dk.total_bytes) * 100)) : 0;
                        return `<div>
                          <div style="display:flex;justify-content:space-between;font-size:13px;">
                            <strong>${_escapeHtml(dk.name)}</strong>
                            <span>${_escapeHtml(_formatBytesGb(dk.used_bytes))} / ${_escapeHtml(_formatBytesGb(dk.total_bytes))}${dk.temp_c !== null && dk.temp_c !== undefined ? ` • ${_escapeHtml(dk.temp_c)}°C` : ""}</span>
                          </div>
                          <div style="height:6px;border-radius:999px;background:rgba(255,255,255,0.08);margin-top:5px;overflow:hidden;">
                            <div style="height:100%;width:${pct}%;background:${pct > 90 ? "#f87171" : "var(--accent)"};"></div>
                          </div>
                        </div>`;
                      })
                      .join("")}
                  </div>
                </div>`
              : ""
          }
          ${_renderTopBandwidthConsumers(hosts)}
        </div>
      `;
    } else if (this._activeTab === "hosts") {
      const uniqueTags = Array.from(
        new Set(
          hosts
            .map((h) => String(h.custom_tag || "").trim())
            .filter(Boolean)
        )
      ).sort((a, b) => a.localeCompare(b, "fr", { sensitivity: "base" }));
      const sortArrow = (col) =>
        this._hostSortCol === col ? (this._hostSortDir === "asc" ? " ▲" : " ▼") : "";
      tabContent = `
        <div class="card">
          <div class="actions" style="justify-content:space-between;margin-bottom:8px;flex-wrap:wrap;gap:8px;">
            <div class="ac-wrap">
              <input type="search" id="inp-host-search" autocomplete="off" placeholder="Rechercher nom, IP, MAC ou étiquette (ex: B&O, 192.168.1.28)..." value="${_escapeHtml(this._hostSearch)}" />
              <button class="ac-clear" id="btn-clear-search" title="Effacer" style="display:${this._hostSearch ? "block" : "none"};">✕</button>
              <div class="ac-list" id="ac-dropdown" style="display:none;"></div>
            </div>
            <div class="actions" style="flex-wrap:wrap;gap:6px;">
              <select id="sel-host-tag-filter" title="Filtrer par étiquette" style="font-size:12px;padding:6px 10px;border-radius:10px;background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);">
                <option value="">🏷️ Toutes étiquettes</option>
                <option value="__none__" ${this._hostTagFilter === "__none__" ? "selected" : ""}>Sans étiquette</option>
                ${uniqueTags
                  .map(
                    (t) => `<option value="${_escapeHtml(t)}" ${this._hostTagFilter === t ? "selected" : ""}>${TAG_ICONS[t.toLowerCase()] || "🏷️"} ${_escapeHtml(t)}</option>`
                  )
                  .join("")}
              </select>
              <button class="flt-btn ${this._hostFilter === "online" ? "primary" : ""}" data-flt="online">En ligne (${onlineHosts})</button>
              <button class="flt-btn ${this._hostFilter === "wifi" ? "primary" : ""}" data-flt="wifi">Wi-Fi</button>
              <button class="flt-btn ${this._hostFilter === "ethernet" ? "primary" : ""}" data-flt="ethernet">Ethernet</button>
              <button class="flt-btn ${this._hostFilter === "all" ? "primary" : ""}" data-flt="all">Tous (${hosts.length})</button>
            </div>
          </div>
          <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th class="th-sort" data-sort="status" style="cursor:pointer;user-select:none;" title="Trier par statut">Statut${sortArrow("status")}</th>
                <th class="th-sort" data-sort="name" style="cursor:pointer;user-select:none;" title="Trier par nom">Appareil${sortArrow("name")}</th>
                <th class="th-sort" data-sort="conn" style="cursor:pointer;user-select:none;" title="Trier par connexion">Connexion${sortArrow("conn")}</th>
                <th class="th-sort" data-sort="rssi" style="cursor:pointer;user-select:none;" title="Trier par signal Wi-Fi">Qualité Wi-Fi${sortArrow("rssi")}</th>
                <th class="th-sort" data-sort="parent" style="cursor:pointer;user-select:none;" title="Trier par point d'accès">Rattaché à${sortArrow("parent")}</th>
                <th class="th-sort" data-sort="ip" style="cursor:pointer;user-select:none;" title="Trier par adresse IPv4">IPv4 / MAC${sortArrow("ip")}</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody id="hosts-tbody"></tbody>
          </table>
          </div>
        </div>
      `;
    } else if (this._activeTab === "wifi") {
      const qrSvg =
        wifi.guest_enabled && wifi.guest_ssid
          ? renderQrSvg(buildWifiQrPayload(wifi.guest_ssid, wifi.guest_key || ""), 180)
          : "";
      const mainQrSvg =
        wifi.enabled && wifi.ssid_primary && wifi.primary_key
          ? renderQrSvg(buildWifiQrPayload(wifi.ssid_primary, wifi.primary_key), 160)
          : "";
      const chAdvice = Array.isArray(wifi.channel_advice) ? wifi.channel_advice : [];
      tabContent = `
        <div class="grid">
          <div class="card">
            <div class="kpi-label">Wi-Fi Principal</div>
            <div class="kpi-val">${wifi.enabled ? '<span class="pill-ok">Activé</span>' : '<span class="pill-ko">Désactivé</span>'}</div>
            <div class="${mainQrSvg ? "qr-wrap" : ""}">
              <div>
                <div class="kpi-meta">SSID : <strong>${_escapeHtml(wifi.ssid_primary || "—")}</strong></div>
                <div class="kpi-meta">Bandes : ${_escapeHtml((wifi.bands_active || []).join(", ") || "—")}</div>
                ${
                  caps.supports_wifi_toggle || caps.supports_wps
                    ? `<div style="margin-top:14px;display:flex;gap:8px;flex-wrap:wrap;">
                        ${
                          caps.supports_wifi_toggle
                            ? `<button class="primary" id="btn-wifi-main">${
                                wifi.enabled ? "Couper le Wi-Fi" : "Allumer le Wi-Fi"
                              }</button>`
                            : ""
                        }
                        ${
                          caps.supports_wps
                            ? (() => {
                                const rem = this._wpsRemainingSeconds();
                                return `<button id="btn-wifi-wps" ${this._busy || rem > 0 ? "disabled" : ""}>${
                                  rem > 0 ? `📶 WPS actif (${rem}s)…` : "📶 Appairage WPS (2 min)"
                                }</button>`;
                              })()
                            : ""
                        }
                      </div>`
                    : ""
                }
              </div>
              ${mainQrSvg ? `<div>${mainQrSvg}<div class="sub" style="text-align:center;font-size:10px;margin-top:4px;">QR Wi-Fi Principal</div></div>` : ""}
            </div>
          </div>
          <div class="card">
            <div class="kpi-label">Wi-Fi Invité & QR Code Local</div>
            <div class="kpi-val">${wifi.guest_enabled ? '<span class="pill-ok">Actif</span>' : '<span style="color:#8b949e">Inactif</span>'}</div>
            ${
              caps.supports_guest_wifi
                ? `<div class="qr-wrap">
                    <div>
                      <div class="kpi-meta">SSID Invité : <strong>${_escapeHtml(wifi.guest_ssid || "—")}</strong></div>
                      <div style="margin-top:12px;">
                        <button id="btn-wifi-guest">${
                          wifi.guest_enabled ? "Désactiver l'accès invité" : "Activer l'accès invité"
                        }</button>
                      </div>
                      ${
                        caps.supports_guest_password_write
                          ? `<div style="margin-top:12px;display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
                              <input id="inp-guest-pw" type="text" placeholder="Nouvelle clé invité (≥8 car.)" style="flex:1 1 150px;background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:6px 8px;font-size:12px;" />
                              <select id="sel-guest-dur" style="font-size:12px;">
                                <option value="0">Permanent</option>
                                <option value="2">2 h</option>
                                <option value="24">24 h</option>
                              </select>
                              <button id="btn-save-guest-pw" ${this._busy ? "disabled" : ""}>🔑 Changer clé</button>
                            </div>`
                          : ""
                      }
                    </div>
                    ${qrSvg ? `<div>${qrSvg}</div>` : ""}
                  </div>`
                : '<div class="kpi-meta">Non exposé par l\'API locale de ce modèle de box.</div>'
            }
          </div>
        </div>
        ${(() => {
          const hwScheds = Array.isArray(box.hw_schedules) ? box.hw_schedules : [];
          const toggleablePorts = (Array.isArray(box.physical_ports) ? box.physical_ports : []).filter((p) => p.can_toggle);
          const hasRj45 = toggleablePorts.some((p) => String(p.port_type || "rj45").toLowerCase() === "rj45");
          const hasSfp = toggleablePorts.some((p) => String(p.port_type || "").toLowerCase().includes("sfp"));
          const dayLabels = [
            ["mon", "Lun"],
            ["tue", "Mar"],
            ["wed", "Mer"],
            ["thu", "Jeu"],
            ["fri", "Ven"],
            ["sat", "Sam"],
            ["sun", "Dim"],
          ];
          const draft = this._hwsDraft || this._defaultHwsDraft();
          const hasClip = Array.isArray(this._hwsClipboard) && this._hwsClipboard.length > 0;
          const modeLabel = (m) =>
            m === "daily_weekly"
              ? "Multi-plages / jour (Lun→Dim)"
              : m === "weekday_weekend"
                ? "Semaine / Week-end"
                : "Plage unique hebdo";
          const targetChipDefs = [
            { id: "all", label: "🌐 Global (Tout couper)" },
            { id: "wifi_all", label: "📶 Wi-Fi Global" },
            { id: "wifi_primary", label: "📶 Wi-Fi Principal" },
            ...(caps.supports_guest_wifi ? [{ id: "wifi_guest", label: "📶 Wi-Fi Invité" }] : []),
            ...(hasRj45 ? [{ id: "rj_all", label: "🔌 RJ45 Global" }] : []),
            ...(hasSfp ? [{ id: "sfp_all", label: "💠 SFP / SFP+ Global" }] : []),
            ...toggleablePorts.map((p) => {
              const isSfp = String(p.port_type || "").toLowerCase().includes("sfp");
              return {
                id: `port:${p.id}`,
                label: `${isSfp ? "💠" : "🔌"} ${p.name} (${String(p.port_type || "RJ45").toUpperCase()})`,
              };
            }),
          ];
          const labelForTarget = (tid) => {
            const found = targetChipDefs.find((c) => c.id === tid);
            if (found) return found.label;
            if (tid === "all") return "🌐 Global (Tout)";
            if (tid === "wifi_all") return "📶 Wi-Fi Global";
            if (tid === "wifi_primary") return "📶 Wi-Fi Principal";
            if (tid === "wifi_guest") return "📶 Wi-Fi Invité";
            if (tid === "rj_all") return "🔌 RJ45 Global";
            if (tid === "sfp_all") return "💠 SFP/SFP+ Global";
            return tid.startsWith("port:") ? `🔌 Port ${tid.slice(5)}` : tid;
          };
          const renderSlotsEditor = (scope, slots) => `
            <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">
              ${slots
                .map(
                  (sl, idx) => `<div style="display:inline-flex;align-items:center;gap:4px;padding:4px 8px;border-radius:8px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.12);">
                    <input type="time" class="inp-hws-slot-off" data-scope="${_escapeHtml(scope)}" data-idx="${idx}" value="${_escapeHtml(sl.off || "23:00")}" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:6px;padding:3px 6px;font-size:12px;" />
                    <span class="sub">→</span>
                    <input type="time" class="inp-hws-slot-on" data-scope="${_escapeHtml(scope)}" data-idx="${idx}" value="${_escapeHtml(sl.on || "07:00")}" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:6px;padding:3px 6px;font-size:12px;" />
                    ${
                      slots.length > 1 || scope !== "single"
                        ? `<button type="button" class="btn-hws-del-slot" data-scope="${_escapeHtml(scope)}" data-idx="${idx}" style="padding:2px 6px;font-size:11px;" title="Supprimer cette plage">✕</button>`
                        : ""
                    }
                  </div>`
                )
                .join("")}
              ${
                scope !== "single"
                  ? `<button type="button" class="btn-hws-add-slot" data-scope="${_escapeHtml(scope)}" style="padding:4px 8px;font-size:11px;">+ Plage</button>
                     <button type="button" class="btn-hws-copy-slots" data-scope="${_escapeHtml(scope)}" style="padding:4px 8px;font-size:11px;" title="Copier ces plages">📋 Copier</button>
                     ${
                       hasClip
                         ? `<button type="button" class="btn-hws-paste-slots" data-scope="${_escapeHtml(scope)}" style="padding:4px 8px;font-size:11px;border-color:var(--accent);color:var(--accent);" title="Coller les plages copiées">📥 Coller</button>`
                         : ""
                     }`
                  : ""
              }
            </div>`;
          const summarizeRule = (s) => {
            const ds = s.day_slots || {};
            const daysWithSlots = dayLabels
              .map(([k, lbl]) => {
                const arr = Array.isArray(ds[k]) ? ds[k] : [];
                return arr.length ? `${lbl}: ${arr.map((x) => `${x.off}→${x.on}`).join(", ")}` : "";
              })
              .filter(Boolean);
            if (daysWithSlots.length === 0) return `Coupure ${s.off_time || "23:00"} → ${s.on_time || "07:00"}`;
            const uniqVals = new Set(dayLabels.map(([k]) => JSON.stringify(ds[k] || [])));
            if (uniqVals.size === 1) {
              const arr = ds.mon || [];
              return `Lun→Dim : ${arr.map((x) => `${x.off}→${x.on}`).join(", ")}`;
            }
            return daysWithSlots.slice(0, 3).join(" • ") + (daysWithSlots.length > 3 ? ` (+${daysWithSlots.length - 3}j)` : "");
          };

          return `<div class="card" style="margin-top:16px;">
            <strong style="display:block;margin-bottom:4px;">🕒 Planificateur Horaire — Wi-Fi &amp; Ports RJ45 / SFP+ (${hwScheds.length})</strong>
            <div class="sub" style="margin-bottom:12px;">
              1. Sélectionnez les cibles à couper (multi-sélection) → 2. Choisissez votre mode &amp; plages (avec Copier/Coller) → 3. Validez.${
                toggleablePorts.length === 0
                  ? " (Le pilotage individuel des ports RJ45/SFP+ est actif sur routeurs managés UniFi ; sur box FAI, utilisez les Profils Famille pour couper les appareils filaires.)"
                  : ""
              }
            </div>

            ${
              hwScheds.length > 0
                ? `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:10px;margin-bottom:16px;">
                    ${hwScheds
                      .map((s) => {
                        const tList = Array.isArray(s.targets) && s.targets.length ? s.targets : [s.target_type === "port" && s.port_id ? `port:${s.port_id}` : (s.target_type || "wifi_primary")];
                        return `<div style="padding:11px 13px;border-radius:10px;background:rgba(255,255,255,0.04);border:1px solid ${s.enabled ? "rgba(56,189,248,0.45)" : "rgba(255,255,255,0.1)"};">
                          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                            <strong>${_escapeHtml(s.name || "Planning")}</strong>
                            <span class="status-pill ${s.enabled ? "ok" : ""}">${s.enabled ? "Actif" : "En pause"}</span>
                          </div>
                          <div class="sub" style="margin-top:4px;font-size:11px;">${_escapeHtml(modeLabel(s.schedule_mode))}</div>
                          <div style="display:flex;flex-wrap:wrap;gap:4px;margin-top:6px;">
                            ${tList.map((tid) => `<span class="badge-link" style="font-size:11px;">${_escapeHtml(labelForTarget(tid))}</span>`).join("")}
                          </div>
                          <div class="sub" style="margin-top:6px;font-size:11px;line-height:1.4;">${_escapeHtml(summarizeRule(s))}</div>
                          <div style="display:flex;gap:6px;margin-top:9px;flex-wrap:wrap;">
                            <button class="btn-hw-sched-toggle" data-sid="${_escapeHtml(s.id)}" data-enable="${s.enabled ? "0" : "1"}" ${this._busy ? "disabled" : ""}>${s.enabled ? "⏸ Pause" : "▶ Activer"}</button>
                            <button class="btn-hw-sched-edit" data-sid="${_escapeHtml(s.id)}" ${this._busy ? "disabled" : ""}>✏️ Éditer</button>
                            <button class="btn-hw-sched-dup" data-sid="${_escapeHtml(s.id)}" ${this._busy ? "disabled" : ""} title="Copier ce planning dans l'éditeur">📋 Dupliquer</button>
                            <button class="btn-hw-sched-del" data-sid="${_escapeHtml(s.id)}" ${this._busy ? "disabled" : ""}>🗑</button>
                          </div>
                        </div>`;
                      })
                      .join("")}
                  </div>`
                : ""
            }

            <div style="padding-top:12px;border-top:1px solid rgba(255,255,255,0.08);">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
                <strong style="font-size:13px;">${draft.id ? "✏️ Modifier le planning" : "+ Créer un planning horaire"}</strong>
                ${draft.id ? `<button type="button" id="btn-hws-reset-draft" style="font-size:11px;padding:4px 8px;">✕ Annuler édition</button>` : ""}
              </div>

              <div class="sub" style="margin-bottom:6px;font-weight:600;">1. Cibles à couper (multi-sélection) :</div>
              <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:14px;">
                ${targetChipDefs
                  .map((c) => {
                    const selected = draft.targets.includes(c.id);
                    return `<button type="button" class="btn-hws-target ${selected ? "primary" : ""}" data-tid="${_escapeHtml(c.id)}" style="font-size:12px;padding:6px 10px;">${selected ? "✓ " : ""}${_escapeHtml(c.label)}</button>`;
                  })
                  .join("")}
              </div>

              <div class="sub" style="margin-bottom:6px;font-weight:600;">2. Mode de planification &amp; plages horaires (coupure → reprise) :</div>
              <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px;">
                <button type="button" class="btn-hws-mode ${draft.mode === "single_weekly" ? "primary" : ""}" data-mode="single_weekly">📅 Plage unique hebdo (Lun→Dim)</button>
                <button type="button" class="btn-hws-mode ${draft.mode === "weekday_weekend" ? "primary" : ""}" data-mode="weekday_weekend">🗓 Multi-plages Semaine / Week-end</button>
                <button type="button" class="btn-hws-mode ${draft.mode === "daily_weekly" ? "primary" : ""}" data-mode="daily_weekly">📆 Multi-plages par jour (Lun→Dim)</button>
              </div>

              ${
                draft.mode === "single_weekly"
                  ? `<div style="padding:10px;border-radius:10px;background:rgba(255,255,255,0.03);margin-bottom:12px;">
                      <div class="sub" style="margin-bottom:6px;">Plage appliquée du Lundi au Dimanche :</div>
                      ${renderSlotsEditor("single", [draft.singleSlot])}
                    </div>`
                  : draft.mode === "weekday_weekend"
                    ? `<div style="display:grid;gap:10px;margin-bottom:12px;">
                        <div style="padding:10px;border-radius:10px;background:rgba(255,255,255,0.03);">
                          <div class="sub" style="margin-bottom:6px;font-weight:600;">Semaine (Lun → Ven)</div>
                          ${renderSlotsEditor("weekday", draft.weekdaySlots)}
                        </div>
                        <div style="padding:10px;border-radius:10px;background:rgba(255,255,255,0.03);">
                          <div class="sub" style="margin-bottom:6px;font-weight:600;">Week-end (Sam → Dim)</div>
                          ${renderSlotsEditor("weekend", draft.weekendSlots)}
                        </div>
                      </div>`
                    : `<div style="display:grid;gap:8px;margin-bottom:12px;">
                        ${
                          hasClip
                            ? `<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;padding:6px 10px;border-radius:8px;background:rgba(56,189,248,0.1);font-size:12px;">
                                <span>📋 Presse-papiers : ${this._hwsClipboard.map((x) => `${x.off}→${x.on}`).join(", ")}</span>
                                <button type="button" id="btn-hws-paste-weekdays" style="padding:3px 8px;font-size:11px;">📥 Coller → Lun–Ven</button>
                                <button type="button" id="btn-hws-paste-alldays" style="padding:3px 8px;font-size:11px;">📥 Coller → Tous (Lun–Dim)</button>
                              </div>`
                            : ""
                        }
                        ${dayLabels
                          .map(
                            ([dKey, dLbl]) => `<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:7px 10px;border-radius:8px;background:rgba(255,255,255,0.03);">
                              <strong style="min-width:42px;font-size:12px;">${dLbl}</strong>
                              ${renderSlotsEditor(`day:${dKey}`, draft.dailySlots[dKey] || [])}
                            </div>`
                          )
                          .join("")}
                      </div>`
              }

              <div class="sub" style="margin-bottom:6px;font-weight:600;">3. Valider &amp; Sauvegarder :</div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
                <input id="inp-hws-name" type="text" placeholder="Nom du planning (ex: Nuit Wi-Fi + RJ45)" value="${_escapeHtml(draft.name || "")}" style="flex:1 1 220px;background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:8px 12px;font-size:12px;" />
                <button class="primary" id="btn-save-hw-sched" ${this._busy ? "disabled" : ""}>✓ ${draft.id ? "Mettre à jour" : "Valider & Sauvegarder"}</button>
              </div>
            </div>
          </div>`;
        })()}
        ${
          chAdvice.length > 0
            ? `<div class="card" style="margin-top:16px;">
                <strong style="display:block;margin-bottom:8px;">📡 Optimisation des Canaux Wi-Fi</strong>
                ${chAdvice
                  .map((a) => {
                    const col = a.status === "warning" ? "#fbbf24" : a.status === "info" ? "#38bdf8" : "#34d399";
                    return `<div style="padding:8px 10px;border-radius:8px;background:rgba(255,255,255,0.03);margin-bottom:6px;border-left:3px solid ${col};">
                      <strong>${_escapeHtml(a.band)} — Canal ${_escapeHtml(a.current_channel)}</strong>
                      <div class="sub" style="margin-top:2px;">${_escapeHtml(a.detail)}</div>
                    </div>`;
                  })
                  .join("")}
              </div>`
            : ""
        }
      `;
    } else if (this._activeTab === "calls") {
      tabContent = `
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:10px;">
            <strong>Journal Téléphonie Fixe</strong>
            <div class="actions">
              ${
                caps.supports_ring_phone
                  ? `<button id="btn-ring-phone" ${this._busy ? "disabled" : ""}>🔔 Faire sonner</button>`
                  : ""
              }
              ${
                caps.supports_clear_calls
                  ? `<button class="danger" id="btn-clear-calls" ${this._busy ? "disabled" : ""}>🗑 Effacer les appels</button>`
                  : ""
              }
            </div>
          </div>
          <div class="table-wrap">
          <table>
            <thead><tr><th>Type</th><th>Numéro / Contact</th><th>Date</th><th>Durée</th></tr></thead>
            <tbody>
              ${
                calls.length === 0
                  ? '<tr><td colspan="4" style="color:#8b949e;">Aucun appel enregistré.</td></tr>'
                  : calls
                      .map(
                        (c) => `<tr>
                          <td>${
                            c.direction === "missed"
                              ? '<span class="pill-ko">Manqué</span>'
                              : c.direction === "outgoing"
                                ? "Sortant"
                                : "Entrant"
                          }</td>
                          <td><strong>${_escapeHtml(c.contact_name || c.number)}</strong>${
                            c.contact_name ? ` <span class="sub">(${_escapeHtml(c.number)})</span>` : ""
                          }${
                            c.is_spam
                              ? ` <span class="qual-badge" style="color:#f87171;" title="${_escapeHtml(c.spam_reason || "Préfixe démarchage ARCEP")}">⚠️ Démarchage ARCEP</span>`
                              : ""
                          }</td>
                          <td>${_escapeHtml(c.timestamp_iso)}</td>
                          <td>${_escapeHtml(c.duration_seconds)} s</td>
                        </tr>`
                      )
                      .join("")
              }
            </tbody>
          </table>
          </div>
        </div>
      `;
    } else if (this._activeTab === "sms" && caps.supports_sms) {
      tabContent = `
        ${
          caps.supports_sms_send
            ? `<div class="card" style="margin-bottom:16px;">
                <strong style="display:block;margin-bottom:10px;">Envoyer un SMS</strong>
                <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:flex-start;">
                  <input type="tel" id="inp-sms-phone" placeholder="Numéro (ex: +33612345678)" style="flex:1 1 200px;min-width:180px;" ${this._busy ? "disabled" : ""} />
                  <textarea id="inp-sms-body" rows="2" placeholder="Votre message SMS..." style="flex:3 1 320px;min-width:240px;resize:vertical;" ${this._busy ? "disabled" : ""}></textarea>
                  <button class="primary" id="btn-send-sms" ${this._busy ? "disabled" : ""}>✉️ Envoyer</button>
                </div>
              </div>`
            : ""
        }
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:10px;">
            <strong>Messages SMS (${smsMessages.length}${unreadSmsCount > 0 ? ` • ${unreadSmsCount} non lu${unreadSmsCount > 1 ? "s" : ""}` : ""})</strong>
          </div>
          <div class="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Numéro</th><th>Message</th><th>Statut</th><th></th></tr></thead>
            <tbody>
              ${
                smsMessages.length === 0
                  ? '<tr><td colspan="5" style="color:#8b949e;">Aucun SMS enregistré.</td></tr>'
                  : smsMessages
                      .map((m) => {
                        const smsId = m.id ?? m.index ?? "";
                        const phone = m.phone_number ?? m.number ?? m.phone ?? "—";
                        const body = m.content ?? m.body ?? m.text ?? "";
                        const date = m.timestamp_iso ?? m.date ?? "—";
                        return `<tr>
                          <td style="white-space:nowrap;">${_escapeHtml(date)}</td>
                          <td><strong>${_escapeHtml(phone)}</strong></td>
                          <td style="white-space:pre-wrap;word-break:break-word;max-width:460px;">${_escapeHtml(body)}</td>
                          <td>${
                            m.unread
                              ? '<span class="qual-badge" style="color:#fbbf24;">Non lu</span>'
                              : m.direction === "sent"
                                ? '<span class="sub">Envoyé</span>'
                                : '<span class="sub">Lu</span>'
                          }</td>
                          <td style="text-align:right;">
                            ${
                              smsId !== ""
                                ? `<button class="danger remote-btn btn-delete-sms" data-sms-id="${_escapeHtml(smsId)}" ${this._busy ? "disabled" : ""} title="Supprimer ce SMS">🗑</button>`
                                : ""
                            }
                          </td>
                        </tr>`;
                      })
                      .join("")
              }
            </tbody>
          </table>
          </div>
        </div>
      `;
    } else if (this._activeTab === "equipments") {
      const repHtml = repeaters.length === 0
        ? '<div class="card"><div class="sub">Aucun répéteur Wi-Fi détecté sur le réseau local.</div></div>'
        : `<div class="grid">${repeaters
            .map(
              (r) => `<div class="card clickable-card rep-card-click ${r.firmware_update_available ? "has-update" : ""}" data-rep-id="${_escapeHtml(r.id)}" data-rep-name="${_escapeHtml(r.name)}" data-rep-model="${_escapeHtml(r.model)}" title="Cliquer pour voir les appareils connectés à ce répéteur">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;">
                  <div style="display:flex;align-items:center;gap:10px;">
                    ${renderHardwareSvg("repeater", dev.operator, r.model, theme.accent, 40)}
                    <div>
                      <strong>${_escapeHtml(r.name)}</strong>
                      <div class="sub">${_escapeHtml(r.model)}<span class="badge-link">${_escapeHtml((r.link_type || "unknown").toUpperCase())}</span></div>
                    </div>
                  </div>
                  <span class="${r.online ? "pill-ok" : "pill-ko"}">${r.online ? "● En ligne" : "● Hors ligne"}</span>
                </div>
                <div class="kpi-meta" style="margin-top:10px;">
                  IP : <code>${_escapeHtml(r.ipv4 || "—")}</code> • MAC : <code>${_escapeHtml(r.mac || "—")}</code>
                </div>
                ${
                  r.firmware_update_available
                    ? `<div class="kpi-meta" style="margin-top:6px;"><span class="flame-badge" title="Mise à jour firmware détectée pour ce répéteur">🔥 MAJ ${_escapeHtml(r.firmware_version || "—")}${r.latest_firmware_version ? ` → ${_escapeHtml(r.latest_firmware_version)}` : ""}</span></div>`
                    : (r.firmware_version ? `<div class="kpi-meta" style="margin-top:4px;">Firmware : <code>${_escapeHtml(r.firmware_version)}</code></div>` : "")
                }
                <div class="kpi-meta">
                  ${r.signal_dbm !== null && r.signal_dbm !== undefined ? `Signal : ${_escapeHtml(r.signal_dbm)} dBm • ` : ""}
                  ${r.connected_clients !== null && r.connected_clients !== undefined ? `Clients : <strong style="color:var(--text)">${_escapeHtml(r.connected_clients)}</strong>` : ""}
                  ${r.cpu_pct != null ? ` • CPU : ${_escapeHtml(r.cpu_pct)}%` : ""}
                  ${r.mem_pct != null ? ` • RAM : ${_escapeHtml(r.mem_pct)}%` : ""}
                  ${r.tx_retries_pct != null ? ` • Retries : ${_escapeHtml(r.tx_retries_pct)}%` : ""}
                  • <span style="color:var(--accent)">Voir les appareils ↗</span>
                </div>
                ${
                  r.can_reboot || r.can_locate
                    ? `<div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap;">
                        ${r.can_locate ? `<button class="btn-locate-rep" data-mac="${_escapeHtml(r.mac || "")}" title="Faire clignoter la LED pour localiser l'équipement">💡 Locate</button>` : ""}
                        ${r.can_reboot ? `<button class="danger btn-reboot-rep" data-rep="${_escapeHtml(r.id)}">Redémarrer le répéteur</button>` : ""}
                      </div>`
                    : ""
                }
              </div>`
            )
            .join("")}</div>`;

      const plHtml = players.length === 0
        ? '<div class="card"><div class="sub">Aucun Player / Décodeur TV détecté sur le réseau local.</div></div>'
        : `<div class="grid">${players
            .map(
              (p) => `<div class="card ${p.firmware_update_available ? "has-update" : ""}">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;">
                  <div style="display:flex;align-items:center;gap:10px;">
                    ${renderHardwareSvg("player", dev.operator, p.model, theme.accent, 42)}
                    <div>
                      <strong>${_escapeHtml(p.name)}</strong>
                      <div class="sub">${_escapeHtml(p.model)}${p.current_app ? ` • ${_escapeHtml(p.current_app)}` : ""}</div>
                    </div>
                  </div>
                  <span class="${p.online ? "pill-ok" : "pill-ko"}">${
                    p.power_state === "on"
                      ? "● Allumé"
                      : p.power_state === "standby"
                        ? "● Veille"
                        : p.online
                          ? "● En ligne"
                          : "● Hors ligne"
                  }</span>
                </div>
                <div class="kpi-meta" style="margin-top:10px;">
                  IP : <code>${_escapeHtml(p.ipv4 || "—")}</code> • MAC : <code>${_escapeHtml(p.mac || "—")}</code>
                </div>
                ${
                  p.firmware_update_available
                    ? `<div class="kpi-meta" style="margin-top:6px;"><span class="flame-badge" title="Mise à jour firmware détectée pour ce player TV">🔥 MAJ ${_escapeHtml(p.firmware_version || "—")}${p.latest_firmware_version ? ` → ${_escapeHtml(p.latest_firmware_version)}` : ""}</span></div>`
                    : (p.firmware_version ? `<div class="kpi-meta" style="margin-top:4px;">Firmware : <code>${_escapeHtml(p.firmware_version)}</code></div>` : "")
                }
                ${
                  p.supports_remote
                    ? `<div class="remote-pad">
                        <div class="remote-row">
                          <button class="remote-btn danger btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="power" title="Allumer / Veille">⏻</button>
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="home" title="Accueil">⌂</button>
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="back" title="Retour">↩</button>
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="mute" title="Muet">🔇</button>
                        </div>
                        <div class="remote-row">
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="up">▲</button>
                        </div>
                        <div class="remote-row">
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="left">◀</button>
                          <button class="remote-btn primary btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="ok">OK</button>
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="right">▶</button>
                        </div>
                        <div class="remote-row">
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="down">▼</button>
                        </div>
                        <div class="remote-row">
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="vol_down">Vol -</button>
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="play_pause">⏯</button>
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="vol_up">Vol +</button>
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="ch_down">Ch -</button>
                          <button class="remote-btn btn-remote-cmd" data-player="${_escapeHtml(p.id)}" data-cmd="ch_up">Ch +</button>
                        </div>
                      </div>`
                    : `<div class="kpi-meta" style="margin-top:10px;">Supervision seule (télécommande locale indisponible)</div>`
                }
              </div>`
            )
            .join("")}</div>`;

      tabContent = `
        <div class="section-title">Répéteurs Wi-Fi (${repeaters.length})</div>
        ${repHtml}
        <div class="section-title">Players & Décodeurs TV (${players.length})</div>
        ${plHtml}
      `;
    } else if (this._activeTab === "topology") {
      tabContent = `
        <div class="card">
          <div class="actions" style="justify-content:space-between;margin-bottom:10px;">
            <div class="sub" style="display:flex;gap:14px;flex-wrap:wrap;align-items:center;">
              <span><strong style="color:#34d399">━</strong> Ethernet / SFP+</span>
              <span><strong style="color:#38bdf8">┅</strong> Wi-Fi</span>
              <span><strong style="color:#f87171">●</strong> Hors ligne / Bloqué</span>
              <span>(Survolez un appareil ou cliquez sur un nœud)</span>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
              <button class="mesh-flt-btn ${this._meshFilter === "all" ? "primary" : ""}" data-mflt="all">Tous</button>
              <button class="mesh-flt-btn ${this._meshFilter === "wifi" ? "primary" : ""}" data-mflt="wifi">Wi-Fi</button>
              <button class="mesh-flt-btn ${this._meshFilter === "weak" ? "primary" : ""}" data-mflt="weak">Signal faible</button>
              <button id="btn-mesh-zoom-out" title="Dézoomer">−</button>
              <button id="btn-mesh-zoom-reset" title="Réinitialiser zoom">${Math.round((this._meshZoom || 1) * 100)}%</button>
              <button id="btn-mesh-zoom-in" title="Zoomer">+</button>
              <button id="btn-toggle-mesh-all">${this._meshShowAll ? "Vue synthétique" : `Tout afficher (${onlineHosts})`}</button>
            </div>
          </div>
          ${_renderStarTopology(dev, wan, wifi, repeaters, hosts, theme, this._meshShowAll, this._meshFilter, this._meshZoom, this._meshPan, this._meshBandFilters)}
        </div>
      `;
    } else if (this._activeTab === "network") {
      tabContent = `
        <div class="card" style="margin-bottom:16px;">
          <div class="acc-head" id="btn-acc-nat">
            <div style="display:flex;align-items:center;gap:8px;">
              <span class="acc-chev">${this._natOpen ? "▾" : "▸"}</span>
              <strong>Redirections de ports (NAT / PAT) (${natRules.length})</strong>
            </div>
            ${
              caps.supports_nat_write
                ? `<button id="btn-toggle-nat-form">${this._showNatForm ? "Annuler" : "+ Ajouter une règle NAT"}</button>`
                : ""
            }
          </div>
          ${
            this._natOpen
              ? `${
                  this._showNatForm
                    ? `<div style="margin-top:12px;padding:12px;border-radius:10px;background:rgba(255,255,255,0.04);display:flex;flex-wrap:wrap;gap:8px;align-items:center;">
                        <input type="search" id="nat-comment" placeholder="Nom (ex: Home Assistant)" style="min-width:160px;" />
                        <select id="nat-proto"><option value="tcp">TCP</option><option value="udp">UDP</option></select>
                        <input type="search" id="nat-wan-port" placeholder="Port WAN" style="width:95px;" />
                        <input type="search" id="nat-lan-ip" placeholder="IP LAN (ex: 192.168.1.10)" style="min-width:155px;" />
                        <input type="search" id="nat-lan-port" placeholder="Port LAN" style="width:95px;" />
                        <button class="primary" id="btn-save-nat-rule">Créer</button>
                      </div>`
                    : ""
                }
                <div class="table-wrap" style="margin-top:10px;">
                <table>
                  <thead><tr><th>État</th><th>Règle</th><th>Protocole</th><th>Port WAN</th><th>Cible LAN</th>${caps.supports_nat_write ? "<th></th>" : ""}</tr></thead>
                  <tbody>
                    ${
                      natRules.length === 0
                        ? `<tr><td colspan="${caps.supports_nat_write ? 6 : 5}" style="color:#8b949e;">Aucune règle NAT exposée ou configurée.</td></tr>`
                        : natRules
                            .map(
                              (nr) => `<tr>
                                <td>${nr.enabled ? '<span class="pill-ok">● Actif</span>' : '<span style="color:#6e7681">○ Inactif</span>'}</td>
                                <td><strong>${_escapeHtml(nr.comment || nr.id || "Règle")}</strong></td>
                                <td><code>${_escapeHtml(String(nr.protocol || "tcp").toUpperCase())}</code></td>
                                <td><code>${_escapeHtml(nr.wan_port_start)}${nr.wan_port_end && nr.wan_port_end !== nr.wan_port_start ? `-${_escapeHtml(nr.wan_port_end)}` : ""}</code></td>
                                <td><code>${_escapeHtml(nr.lan_ip)}:${_escapeHtml(nr.lan_port)}</code></td>
                                ${
                                  caps.supports_nat_write
                                    ? `<td><button class="remote-btn danger btn-del-nat" data-id="${_escapeHtml(nr.id)}" title="Supprimer">🗑</button></td>`
                                    : ""
                                }
                              </tr>`
                            )
                            .join("")
                    }
                  </tbody>
                </table>
                </div>`
              : ""
          }
        </div>
        <div class="card">
          <div class="acc-head" id="btn-acc-dhcp">
            <div style="display:flex;align-items:center;gap:8px;">
              <span class="acc-chev">${this._dhcpOpen ? "▾" : "▸"}</span>
              <strong>Baux DHCP statiques (${dhcpLeases.length})</strong>
            </div>
          </div>
          ${
            this._dhcpOpen
              ? `<div class="table-wrap" style="margin-top:10px;">
                  <table>
                    <thead><tr><th>Nom / Commentaire</th><th>Adresse IPv4</th><th>Adresse MAC</th>${caps.supports_dhcp_write ? "<th></th>" : ""}</tr></thead>
                    <tbody>
                      ${
                        dhcpLeases.length === 0
                          ? `<tr><td colspan="${caps.supports_dhcp_write ? 4 : 3}" style="color:#8b949e;">Aucun bail DHCP statique exposé ou configuré.</td></tr>`
                          : dhcpLeases
                              .map(
                                (dl) => `<tr>
                                  <td><strong>${_escapeHtml(dl.hostname || dl.comment || "Équipement")}</strong></td>
                                  <td><code>${_escapeHtml(dl.ip)}</code></td>
                                  <td><code>${_escapeHtml(dl.mac)}</code></td>
                                  ${
                                    caps.supports_dhcp_write
                                      ? `<td><button class="remote-btn danger btn-del-dhcp" data-mac="${_escapeHtml(dl.mac)}" title="Supprimer">🗑</button></td>`
                                      : ""
                                  }
                                </tr>`
                              )
                              .join("")
                      }
                    </tbody>
                  </table>
                </div>`
              : ""
          }
        </div>
      `;
    } else if (this._activeTab === "tools") {
      const profiles = Array.isArray(this._familyProfiles)
        ? this._familyProfiles
        : (Array.isArray(box.family_profiles) ? box.family_profiles : []);
      const sched = box.schedules || {};
      const diagRes = this._diagResult;
      const multiWan = this._multiWan;

      tabContent = `
        <div class="card" style="margin-bottom:16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px;">
            <div>
              <strong>⏰ Planifications automatiques (Speedtest, Wi-Fi, Reboot Box)</strong>
              <div class="sub">Automatisez le test de débit quotidien, la coupure Wi-Fi nocturne et le redémarrage de votre box.</div>
            </div>
          </div>

          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px;">
            <div style="padding:12px 14px;border-radius:12px;background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.08);">
              <label style="display:flex;align-items:center;gap:8px;font-weight:600;cursor:pointer;">
                <input id="chk-sched-speedtest" type="checkbox" ${sched.speedtest_enabled ? "checked" : ""} />
                <span>⚡ Speedtest quotidien</span>
              </label>
              <div class="sub" style="margin-top:4px;">Lance un test de débit automatique chaque jour à l'heure choisie.</div>
              <div style="display:flex;align-items:center;gap:8px;margin-top:10px;">
                <span class="sub">Heure :</span>
                <input id="inp-sched-speedtest-time" type="time" value="${_escapeHtml(sched.speedtest_time || "04:00")}" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:6px 8px;" />
              </div>
            </div>

            <div style="padding:12px 14px;border-radius:12px;background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.08);">
              <label style="display:flex;align-items:center;gap:8px;font-weight:600;cursor:pointer;">
                <input id="chk-sched-wifi" type="checkbox" ${sched.wifi_enabled ? "checked" : ""} ${!caps.supports_wifi_schedule && !caps.supports_guest_wifi ? "disabled" : ""} />
                <span>🌙 Coupure Wi-Fi (Nuit / Éco)</span>
              </label>
              <div class="sub" style="margin-top:4px;">Coupe puis réactive automatiquement le Wi-Fi sur la plage définie.</div>
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:10px;">
                <select id="sel-sched-wifi-target" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:6px 8px;">
                  <option value="guest" ${(sched.wifi_target || "guest") === "guest" ? "selected" : ""}>Wi-Fi Invité</option>
                  <option value="primary" ${sched.wifi_target === "primary" ? "selected" : ""}>Wi-Fi Principal</option>
                </select>
                <input id="inp-sched-wifi-off" type="time" value="${_escapeHtml(sched.wifi_off_time || "23:00")}" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:6px 8px;" />
                <span class="sub">→</span>
                <input id="inp-sched-wifi-on" type="time" value="${_escapeHtml(sched.wifi_on_time || "07:00")}" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:6px 8px;" />
              </div>
            </div>

            <div style="padding:12px 14px;border-radius:12px;background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.08);">
              <label style="display:flex;align-items:center;gap:8px;font-weight:600;cursor:pointer;">
                <input id="chk-sched-reboot" type="checkbox" ${sched.reboot_enabled ? "checked" : ""} />
                <span>🔄 Redémarrage planifié Box</span>
              </label>
              <div class="sub" style="margin-top:4px;">Redémarre la box automatiquement au jour et à l'heure choisis.</div>
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:10px;">
                <select id="sel-sched-reboot-day" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:6px 8px;">
                  <option value="daily" ${sched.reboot_day === "daily" ? "selected" : ""}>Tous les jours</option>
                  <option value="mon" ${sched.reboot_day === "mon" ? "selected" : ""}>Chaque lundi</option>
                  <option value="tue" ${sched.reboot_day === "tue" ? "selected" : ""}>Chaque mardi</option>
                  <option value="wed" ${sched.reboot_day === "wed" ? "selected" : ""}>Chaque mercredi</option>
                  <option value="thu" ${sched.reboot_day === "thu" ? "selected" : ""}>Chaque jeudi</option>
                  <option value="fri" ${sched.reboot_day === "fri" ? "selected" : ""}>Chaque vendredi</option>
                  <option value="sat" ${sched.reboot_day === "sat" ? "selected" : ""}>Chaque samedi</option>
                  <option value="sun" ${(sched.reboot_day || "sun") === "sun" ? "selected" : ""}>Chaque dimanche</option>
                </select>
                <input id="inp-sched-reboot-time" type="time" value="${_escapeHtml(sched.reboot_time || "04:30")}" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:6px 8px;" />
              </div>
            </div>
          </div>

          <div style="margin-top:12px;">
            <button class="primary" id="btn-save-schedules" ${this._busy ? "disabled" : ""}>✓ Enregistrer les planifications</button>
          </div>
        </div>

        ${(() => {
          const shield = box.shield || {};
          const exp = box.exposure || {};
          const natRules = Array.isArray(box.nat_rules) ? box.nat_rules : [];
          const isLocked = Boolean(shield.locked);
          return `<div class="card" style="margin-bottom:16px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px;">
              <div>
                <strong>🛡️ Bouclier &amp; Exposition Réseau</strong>
                <div class="sub">Verrouillez les redirections NAT sans les supprimer et vérifiez la posture d'exposition de la box.</div>
              </div>
              <span class="status-pill ${isLocked ? "ko" : "ok"}">${isLocked ? "🔒 Verrouillé" : "🔓 Normal"}</span>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px;">
              ${
                caps.supports_nat_toggle
                  ? isLocked
                    ? `<button class="primary" id="btn-shield-release" ${this._busy ? "disabled" : ""}>🔓 Libérer le bouclier NAT</button>`
                    : `<button class="danger" id="btn-shield-lock" ${this._busy ? "disabled" : ""}>🔒 Verrouiller NAT ([shield])</button>`
                  : '<span class="sub">Bascule NAT non supportée sur ce modèle de box.</span>'
              }
            </div>
            ${
              box.exposure
                ? `<div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px;font-size:12px;">
                    <span class="qual-badge">VPN WireGuard : ${exp.vpn_server_wireguard_enabled ? "✓ Actif" : "Inactif"}</span>
                    <span class="qual-badge">Accès distant Box : ${exp.remote_access_enabled ? `⚠️ Ouvert (${_escapeHtml(String(exp.remote_access_port || ""))})` : "✓ Fermé"}</span>
                    <span class="qual-badge">UPnP : ${exp.upnp_enabled ? "⚠️ Actif" : "✓ Désactivé"}</span>
                    <span class="qual-badge">Ports NAT actifs : ${Array.isArray(exp.exposed_ports) && exp.exposed_ports.length ? _escapeHtml(exp.exposed_ports.join(", ")) : "Aucun"}</span>
                  </div>`
                : ""
            }
            ${
              natRules.length > 0 && caps.supports_nat_toggle
                ? `<div style="display:flex;flex-wrap:wrap;gap:8px;">
                    ${natRules
                      .map(
                        (r) => `<button class="btn-nat-toggle ${r.enabled ? "primary" : ""}" data-rid="${_escapeHtml(r.id)}" data-enable="${r.enabled ? "0" : "1"}" ${this._busy ? "disabled" : ""} style="font-size:11px;padding:6px 10px;">
                          ${r.enabled ? "●" : "○"} ${_escapeHtml(r.comment || r.protocol)} (${_escapeHtml(String(r.wan_port_start))}→${_escapeHtml(String(r.lan_port))})
                        </button>`
                      )
                      .join("")}
                  </div>`
                : ""
            }
          </div>`;
        })()}

        <div class="card" style="margin-bottom:16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px;">
            <div>
              <strong>👨‍👩‍👧‍👦 Profils Famille &amp; Contrôle Parental groupé (${profiles.length})</strong>
              <div class="sub">Coupez ou planifiez l'accès Internet de plusieurs appareils en un clic.</div>
            </div>
            ${
              !caps.supports_host_block
                ? '<span class="qual-badge" style="color:#fbbf24;">Blocage natif non supporté par cette box</span>'
                : ""
            }
          </div>

          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;margin-bottom:16px;">
            ${
              profiles.length === 0
                ? '<div class="sub">Aucun profil configuré. Créez un groupe (ex: Enfants, TV, Consoles) ci-dessous.</div>'
                : profiles
                    .map((pf) => {
                      const macCount = Array.isArray(pf.macs) ? pf.macs.length : 0;
                      const isBlk = Boolean(pf.blocked);
                      return `<div style="padding:12px 14px;border-radius:12px;background:rgba(255,255,255,0.04);border:1px solid ${isBlk ? "rgba(248,113,113,0.45)" : "rgba(52,211,153,0.35)"};">
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                          <strong>${_escapeHtml(pf.icon || "👨‍👩‍👧‍👦")} ${_escapeHtml(pf.name || "Profil")}</strong>
                          <span class="status-pill ${isBlk ? "ko" : "ok"}">${isBlk ? "⛔ Bloqué" : "● Autorisé"}</span>
                        </div>
                        <div class="sub" style="margin-top:6px;">
                          ${macCount} appareil${macCount > 1 ? "s" : ""}${
                            pf.schedule_enabled
                              ? ` • Plage coupure : ${_escapeHtml(pf.off_time || "22:00")} → ${_escapeHtml(pf.on_time || "07:00")}`
                              : ""
                          }
                        </div>
                        <div style="display:flex;gap:6px;margin-top:10px;flex-wrap:wrap;">
                          <button class="btn-fp-toggle ${isBlk ? "primary" : "danger"}" data-fpid="${_escapeHtml(pf.id)}" data-blocked="${isBlk ? "0" : "1"}" ${this._busy ? "disabled" : ""}>
                            ${isBlk ? "✓ Rétablir" : "⛔ Couper"}
                          </button>
                          <button class="btn-fp-pause" data-fpid="${_escapeHtml(pf.id)}" data-min="30" ${this._busy ? "disabled" : ""} title="Pause temporaire 30 min">⏸ 30m</button>
                          <button class="btn-fp-pause" data-fpid="${_escapeHtml(pf.id)}" data-min="60" ${this._busy ? "disabled" : ""} title="Pause temporaire 1 heure">⏸ 1h</button>
                          <button class="btn-fp-pause" data-fpid="${_escapeHtml(pf.id)}" data-min="120" ${this._busy ? "disabled" : ""} title="Pause temporaire 2 heures">⏸ 2h</button>
                          <button class="btn-fp-del" data-fpid="${_escapeHtml(pf.id)}" ${this._busy ? "disabled" : ""}>🗑</button>
                        </div>
                      </div>`;
                    })
                    .join("")
            }
          </div>

          <div style="padding-top:12px;border-top:1px solid rgba(255,255,255,0.08);">
            <strong style="font-size:13px;">+ Créer un profil Famille</strong>
            <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;align-items:center;">
              <select id="sel-fp-icon" style="width:74px;">
                <option value="👨‍👩‍👧‍👦">👨‍👩‍👧‍👦</option>
                <option value="🎮">🎮</option>
                <option value="📺">📺</option>
                <option value="📱">📱</option>
                <option value="💻">💻</option>
              </select>
              <input id="inp-fp-name" type="text" placeholder="Nom du groupe (ex: Enfants)" style="flex:1 1 200px;background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:10px;padding:8px 12px;" />
              <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;">
                <input id="chk-fp-sched" type="checkbox" /> Coupure auto
              </label>
              <input id="inp-fp-off" type="time" value="22:00" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:6px 8px;" />
              <span class="sub">→</span>
              <input id="inp-fp-on" type="time" value="07:00" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:6px 8px;" />
            </div>
            <div class="sub" style="margin-top:8px;">Sélectionnez les appareils du profil :</div>
            <div style="display:flex;flex-wrap:wrap;gap:6px;max-height:130px;overflow-y:auto;margin-top:6px;padding:8px;border-radius:10px;background:rgba(255,255,255,0.03);">
              ${hosts
                .filter((h) => h.mac)
                .slice(0, 60)
                .map(
                  (h) => `<label style="display:inline-flex;align-items:center;gap:5px;padding:4px 8px;border-radius:999px;background:rgba(255,255,255,0.06);font-size:11px;cursor:pointer;">
                    <input type="checkbox" class="chk-fp-mac" value="${_escapeHtml(h.mac)}" />
                    <span>${_escapeHtml(h.hostname || h.mac)}</span>
                  </label>`
                )
                .join("")}
            </div>
            <div style="margin-top:10px;">
              <button class="primary" id="btn-save-fp" ${this._busy ? "disabled" : ""}>✓ Enregistrer le profil</button>
            </div>
          </div>
        </div>

        ${(() => {
          const al = box.alert_settings || {};
          return `<div class="card" style="margin-bottom:16px;">
            <strong>🔔 Alertes Automatiques, Watchdog WAN &amp; Sauvegarde</strong>
            <div class="sub" style="margin-top:4px;">Recevez des alertes Home Assistant, activez l'auto-guérison WAN ou exportez la configuration réseau.</div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:12px;align-items:center;">
              <input id="inp-alert-svc" type="text" value="${_escapeHtml(al.notify_service || "")}" placeholder="Service notify (ex: notify.mobile_app_iphone)" style="flex:1 1 240px;background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:10px;padding:8px 12px;" />
              <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;"><input id="chk-al-newdev" type="checkbox" ${al.alert_new_device ? "checked" : ""} /> Nouvel appareil</label>
              <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;"><input id="chk-al-wan" type="checkbox" ${al.alert_wan_outage ? "checked" : ""} /> Coupure WAN</label>
              <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;"><input id="chk-al-call" type="checkbox" ${al.alert_missed_call ? "checked" : ""} /> Appel manqué</label>
              <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;"><input id="chk-al-heat" type="checkbox" ${al.alert_overheat ? "checked" : ""} /> Surchauffe ≥ <input id="inp-al-temp" type="number" min="45" max="110" value="${_escapeHtml(al.overheat_temp_c ?? 75)}" style="width:54px;background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:6px;padding:2px 6px;" /> °C</label>
            </div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:10px;align-items:center;">
              <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;"><input id="chk-al-wd" type="checkbox" ${al.wan_watchdog_enabled ? "checked" : ""} /> Watchdog auto-reboot WAN après <input id="inp-al-wd-min" type="number" min="2" max="60" value="${_escapeHtml(al.wan_watchdog_minutes ?? 5)}" style="width:54px;background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:6px;padding:2px 6px;" /> min hors ligne (max 1/6h)</label>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">
              <button class="primary" id="btn-save-alerts" ${this._busy ? "disabled" : ""}>✓ Enregistrer alertes &amp; watchdog</button>
              <button id="btn-export-net-cfg" ${this._busy ? "disabled" : ""}>📦 Exporter config réseau (JSON)</button>
              <button id="btn-reset-outages" ${this._busy ? "disabled" : ""}>🧹 RAZ coupures</button>
              <button id="btn-forget-hosts" ${this._busy ? "disabled" : ""}>🔄 Oublier hôtes connus</button>
            </div>
          </div>`;
        })()}

        <div class="card" style="margin-bottom:16px;">
          <strong>🧰 Boîte à outils Diagnostic Réseau</strong>
          <div class="sub" style="margin-top:4px;">Testez la connectivité, la résolution DNS, les ports ouverts ou la route vers une cible LAN/WAN.</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;align-items:center;">
            <input id="inp-diag-target" type="text" value="${_escapeHtml(this._diagTarget || "1.1.1.1")}" placeholder="IP ou domaine (ex: 192.168.1.10 ou google.fr)" style="flex:1 1 240px;background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:10px;padding:8px 12px;" />
            <button class="btn-diag-run" data-tool="ping" ${this._diagLoading ? "disabled" : ""}>📶 Ping</button>
            <button class="btn-diag-run" data-tool="dns" ${this._diagLoading ? "disabled" : ""}>🌐 DNS</button>
            <button class="btn-diag-run" data-tool="port_scan" ${this._diagLoading ? "disabled" : ""}>🔎 Scan Ports</button>
            <button class="btn-diag-run" data-tool="traceroute" ${this._diagLoading ? "disabled" : ""}>🗺️ Traceroute</button>
          </div>
          ${
            this._diagLoading
              ? '<div class="sub" style="margin-top:10px;">⏳ Diagnostic en cours...</div>'
              : diagRes
                ? _renderDiagResult(diagRes)
                : ""
          }
        </div>

        ${
          multiWan && Array.isArray(multiWan.boxes)
            ? `<div class="card">
                <strong>🔀 Supervision Multi-WAN (${multiWan.online_boxes} / ${multiWan.total_boxes} en ligne)</strong>
                <div class="table-wrap" style="margin-top:10px;">
                  <table>
                    <thead><tr><th>Box</th><th>Lien</th><th>État</th><th>DL / UL</th><th>Ping</th><th>Uptime 24h</th></tr></thead>
                    <tbody>
                      ${multiWan.boxes
                        .map(
                          (mb) => `<tr>
                            <td><strong>${_escapeHtml(mb.model_name || mb.operator || "Box")}</strong></td>
                            <td>${_escapeHtml((mb.link_type || "WAN").toUpperCase())}</td>
                            <td>${mb.connected ? '<span class="pill-ok">● En ligne</span>' : '<span class="pill-ko">● Hors ligne</span>'}</td>
                            <td>↓ ${_escapeHtml(_formatRate(mb.rate_down_kbps || 0))} / ↑ ${_escapeHtml(_formatRate(mb.rate_up_kbps || 0))}</td>
                            <td>${mb.ping_ms !== null && mb.ping_ms !== undefined ? `${_escapeHtml(Number(mb.ping_ms).toFixed(1))} ms` : "—"}</td>
                            <td>${mb.uptime_24h !== null && mb.uptime_24h !== undefined ? `${_escapeHtml(mb.uptime_24h)}%` : "—"}</td>
                          </tr>`
                        )
                        .join("")}
                    </tbody>
                  </table>
                </div>
              </div>`
            : ""
        }
      `;
    } else if (this._activeTab === "speedtest") {
      const servers = Array.isArray(this._speedtestServers[box.entry_id])
        ? this._speedtestServers[box.entry_id]
        : (Array.isArray(box.speedtest_servers) ? box.speedtest_servers : []);
      const stHistory = Array.isArray(box.speedtest_history)
        ? box.speedtest_history
        : (speedtest ? [speedtest] : []);
      const activeSt = this._speedtestStatus || {};
      const stPhase = this._speedtestRunning
        ? String(activeSt.phase || "ping").toLowerCase()
        : (activeSt.phase === "done" ? "done" : "idle");
      const liveMbps = this._speedtestRunning
        ? (Number(activeSt.live_mbps) || 0)
        : (speedtest && speedtest.download_mbps ? Number(speedtest.download_mbps) : 0);

      const latest = (activeSt.phase === "done" && activeSt.download_mbps !== undefined)
        ? activeSt
        : (speedtest || {});
      const dlVal = latest.download_mbps !== undefined && latest.download_mbps !== null ? Number(latest.download_mbps) : null;
      const ulVal = latest.upload_mbps !== undefined && latest.upload_mbps !== null ? Number(latest.upload_mbps) : null;
      const idlePing = latest.latency_ms ?? latest.ping_ms ?? null;
      const jitterVal = latest.jitter_ms ?? null;
      const loadedDl = latest.loaded_latency_dl_ms ?? latest.loaded_ping_down_ms ?? latest.ping_dl_ms ?? null;
      const loadedUl = latest.loaded_latency_ul_ms ?? latest.loaded_ping_up_ms ?? latest.ping_ul_ms ?? null;
      const lossVal = latest.packet_loss_pct ?? latest.packet_loss ?? null;
      const bb = _assessBufferbloat(latest.bufferbloat_grade, idlePing, loadedDl, loadedUl);

      let activeServerLabel = `Auto (${theme.label})`;
      if (activeSt.server) {
        activeServerLabel = typeof activeSt.server === "string"
          ? activeSt.server
          : `${activeSt.server.sponsor || ""}${activeSt.server.name ? ` • ${activeSt.server.name}` : ""}`;
      } else if (this._selectedSpeedtestServerId) {
        const found = servers.find((s) => String(s.id) === String(this._selectedSpeedtestServerId));
        if (found) activeServerLabel = `${found.sponsor || ""} • ${found.name || ""}`;
      } else if (latest.server_sponsor || latest.server_name) {
        activeServerLabel = `${latest.server_sponsor || ""}${latest.server_name ? ` • ${latest.server_name}` : ""}`;
      }

      const sortedServers = [...servers].sort((a, b) => Number(Boolean(b.operator_match)) - Number(Boolean(a.operator_match)));

      tabContent = `
        <div class="card">
          <div class="st-server-bar">
            <div style="display:flex;align-items:center;gap:10px;flex:1 1 320px;flex-wrap:wrap;">
              <strong style="font-size:13px;">Serveur :</strong>
              <select id="sel-speedtest-server" ${this._speedtestRunning ? "disabled" : ""}>
                <option value="" ${!this._selectedSpeedtestServerId ? "selected" : ""}>Auto — Meilleur serveur ${_escapeHtml(theme.label)}</option>
                ${sortedServers
                  .map((srv) => {
                    const id = String(srv.id ?? "");
                    const matchTag = srv.operator_match ? "★ " : "";
                    const dist = srv.distance_km !== undefined && srv.distance_km !== null ? `${Number(srv.distance_km).toFixed(0)} km` : "— km";
                    const pMs = srv.ping_ms !== undefined && srv.ping_ms !== null ? `${Number(srv.ping_ms).toFixed(0)} ms` : "— ms";
                    return `<option value="${_escapeHtml(id)}" ${
                      this._selectedSpeedtestServerId === id ? "selected" : ""
                    }>${matchTag}${_escapeHtml(srv.sponsor || "Serveur")} • ${_escapeHtml(srv.name || "")} • ${dist} • ${pMs}</option>`;
                  })
                  .join("")}
              </select>
            </div>
            <button id="btn-refresh-speedtest-servers" ${this._speedtestServersLoading || this._speedtestRunning ? "disabled" : ""}>
              ${this._speedtestServersLoading ? "Chargement..." : "↻ Serveurs"}
            </button>
          </div>
        </div>

        <div class="card st-hero">
          ${_renderSpeedometerSvg(liveMbps, stPhase, activeServerLabel, activeSt.live_latency_ms ?? null)}
          <div class="st-glass-badges" id="st-live-badges">
            <span class="st-glass-badge" style="border-color:rgba(52,211,153,0.45);"><span style="color:#34d399;">↓ Download</span> <span id="st-live-dl">${dlVal !== null ? `${_escapeHtml(dlVal.toFixed(1))} Mb/s` : "—"}</span></span>
            <span class="st-glass-badge" style="border-color:rgba(192,132,252,0.45);"><span style="color:#c084fc;">↑ Upload</span> <span id="st-live-ul">${ulVal !== null ? `${_escapeHtml(ulVal.toFixed(1))} Mb/s` : "—"}</span></span>
            <span class="st-glass-badge" style="border-color:rgba(56,189,248,0.45);"><span style="color:#38bdf8;">⏱ Ping</span> <span id="st-live-ping">${idlePing !== null ? `${_escapeHtml(Number(idlePing).toFixed(1))} ms` : "—"}</span></span>
            <span class="st-glass-badge" style="border-color:rgba(251,191,36,0.45);"><span style="color:#fbbf24;">📶 Latence live</span> <span id="st-live-lat">${activeSt.live_latency_ms !== null && activeSt.live_latency_ms !== undefined ? `${_escapeHtml(Number(activeSt.live_latency_ms).toFixed(1))} ms` : "—"}</span></span>
          </div>
          <div id="st-sparkline-wrap" style="width:100%;max-width:420px;">
            ${_renderSpeedtestSparkline(this._speedtestSamples, _speedColor(liveMbps, stPhase))}
          </div>
          <button class="st-go-btn" id="btn-speedtest-go" ${this._speedtestRunning || this._busy ? "disabled" : ""}>
            ${this._speedtestRunning ? "⚡ Test en cours..." : "GO • Lancer Speedtest"}
          </button>
        </div>

        <div class="st-results-grid">
          <div class="card">
            <div class="kpi-label">Download</div>
            <div class="kpi-val" style="color:#34d399;">${dlVal !== null ? `${_escapeHtml(dlVal.toFixed(1))}` : "—"} <span style="font-size:13px;color:#8b949e;">Mb/s</span></div>
          </div>
          <div class="card">
            <div class="kpi-label">Upload</div>
            <div class="kpi-val" style="color:#c084fc;">${ulVal !== null ? `${_escapeHtml(ulVal.toFixed(1))}` : "—"} <span style="font-size:13px;color:#8b949e;">Mb/s</span></div>
          </div>
          <div class="card">
            <div class="kpi-label">Ping Idle</div>
            <div class="kpi-val">${idlePing !== null ? `${_escapeHtml(Number(idlePing).toFixed(1))}` : "—"} <span style="font-size:13px;color:#8b949e;">ms</span></div>
          </div>
          <div class="card">
            <div class="kpi-label">Jitter</div>
            <div class="kpi-val">${jitterVal !== null ? `${_escapeHtml(Number(jitterVal).toFixed(1))}` : "—"} <span style="font-size:13px;color:#8b949e;">ms</span></div>
          </div>
          <div class="card">
            <div class="kpi-label">Ping en charge (DL / UL)</div>
            <div class="kpi-val" style="font-size:20px;">
              ${loadedDl !== null ? _escapeHtml(Number(loadedDl).toFixed(0)) : "—"} / ${loadedUl !== null ? _escapeHtml(Number(loadedUl).toFixed(0)) : "—"}
              <span style="font-size:13px;color:#8b949e;">ms</span>
            </div>
          </div>
          <div class="card">
            <div class="kpi-label">Perte de paquets</div>
            <div class="kpi-val">${lossVal !== null ? `${_escapeHtml(Number(lossVal).toFixed(1))}` : "—"} <span style="font-size:13px;color:#8b949e;">%</span></div>
          </div>
        </div>

        <div class="card" style="margin-top:16px;display:flex;align-items:center;gap:16px;flex-wrap:wrap;">
          <span class="st-grade-badge" style="color:${bb.color};">${_escapeHtml(bb.grade)}</span>
          <div style="flex:1 1 240px;">
            <strong style="font-size:14px;">Bufferbloat Grade : ${_escapeHtml(bb.grade)}</strong>
            <div class="sub" style="margin-top:4px;font-size:13px;">${_escapeHtml(bb.desc)}</div>
          </div>
        </div>

        <div class="card" style="margin-top:16px;">
          ${_renderSpeedtestHistoryChart(stHistory)}
        </div>

        <div class="card" style="margin-top:16px;">
          <strong>Historique des Speedtests (${stHistory.length})</strong>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>Date</th><th>Serveur / Sponsor</th><th>DL (Mb/s)</th><th>UL (Mb/s)</th><th>Ping (ms)</th><th>Jitter (ms)</th><th>Grade</th></tr>
              </thead>
              <tbody>
                ${
                  stHistory.length === 0
                    ? '<tr><td colspan="7" style="color:#8b949e;">Aucun test enregistré pour le moment.</td></tr>'
                    : stHistory
                        .map((item) => {
                          const dt = item.ts_iso ? new Date(item.ts_iso).toLocaleString("fr-FR") : "—";
                          const srvTxt = item.server_sponsor
                            ? `${item.server_sponsor}${item.server_name ? ` • ${item.server_name}` : ""}`
                            : (item.server || "Auto");
                          const itemBb = _assessBufferbloat(
                            item.bufferbloat_grade,
                            item.latency_ms ?? item.ping_ms,
                            item.loaded_ping_down_ms ?? item.ping_dl_ms,
                            item.loaded_ping_up_ms ?? item.ping_ul_ms
                          );
                          return `<tr>
                            <td>${_escapeHtml(dt)}</td>
                            <td>${_escapeHtml(srvTxt)}</td>
                            <td><strong style="color:#34d399;">${item.download_mbps !== undefined && item.download_mbps !== null ? _escapeHtml(Number(item.download_mbps).toFixed(1)) : "—"}</strong></td>
                            <td><strong style="color:#c084fc;">${item.upload_mbps !== undefined && item.upload_mbps !== null ? _escapeHtml(Number(item.upload_mbps).toFixed(1)) : "—"}</strong></td>
                            <td>${item.latency_ms ?? item.ping_ms ?? "—"}</td>
                            <td>${item.jitter_ms ?? "—"}</td>
                            <td><span class="qual-badge" style="color:${itemBb.color};">${_escapeHtml(itemBb.grade)}</span></td>
                          </tr>`;
                        })
                        .join("")
                }
              </tbody>
            </table>
          </div>
        </div>
      `;
    }

    this.shadowRoot.innerHTML = `${styles}
      ${this._renderHaHeader()}
      <div class="wrap">
        <div class="topbar">
          <div class="brand clickable-card" id="btn-open-box-modal" style="padding:4px 8px;border-radius:10px;" title="Cliquer pour voir les appareils connectés directement à la box">
            ${renderHardwareSvg("box", dev.operator, dev.model_name, theme.accent, 46)}
            <span class="badge-op">${_escapeHtml(theme.badge)}</span>
            <div>
              <div class="title-row">
                <h1>${_escapeHtml(dev.model_name || theme.label)}</h1>
                ${
                  this._version
                    ? (integUpdate
                        ? `<span class="badge-ver flame-badge" title="Mise à jour DomoLink Box disponible : v${_escapeHtml(this._version)} → v${_escapeHtml(integUpdate.latest_version)} (via HACS)">🔥 v${_escapeHtml(this._version)} → v${_escapeHtml(integUpdate.latest_version)}</span>`
                        : `<span class="badge-ver" title="Version de l'intégration DomoLink Box">v${_escapeHtml(this._version)}</span>`)
                    : ""
                }
              </div>
              <div class="sub">DomoLink Box • Supervision 100 % Locale (Zéro Cloud)</div>
            </div>
          </div>
          <div class="actions" style="align-items:center;">
            <div class="topbar-badges-wrap">
              <div class="status-pills">
                <span class="status-pill ${wan.connected ? "ok" : "ko"}">● WAN</span>
                <span class="status-pill ${wifi.enabled || wifiMeshOnly ? "ok" : "ko"}" title="${wifi.enabled ? "Wi-Fi de la box actif" : (wifiMeshOnly ? `Wi-Fi de la box désactivé — Wi-Fi assuré par les répéteurs (${onlineRepeatersCount} en ligne, ${activeWifiHostsCount} client(s) Wi-Fi)` : "Wi-Fi désactivé")}">● ${wifiMeshOnly ? "Wi-Fi Mesh" : "Wi-Fi"}</span>
                <span class="status-pill ${wan.dns_ok === true ? "ok" : (wan.dns_ok === false ? "ko" : "na")}">● DNS ${wan.dns_ok === true ? "OK" : (wan.dns_ok === false ? "KO" : "—")}</span>
                ${
                  totalUpdatesCount > 0
                    ? `<button type="button" id="btn-header-update" class="status-pill upd" title="${_escapeHtml(updateTooltip)}">🔥 ↑ MAJ${totalUpdatesCount > 1 ? ` (${totalUpdatesCount})` : ""}</button>`
                    : ""
                }
                ${
                  opticQual
                    ? `<span class="st-glass-badge-sm" style="border-color:${opticQual.color}66;"><span style="color:${opticQual.color};">Rx ${_escapeHtml(opticQual.label)}</span></span>`
                    : (dslQual ? `<span class="st-glass-badge-sm" style="border-color:${dslQual.color}66;"><span style="color:${dslQual.color};">DSL ${_escapeHtml(dslQual.label)}</span></span>` : "")
                }
                ${
                  opticQual && opticQual.txStatus
                    ? `<span class="st-glass-badge-sm" style="border-color:${opticQual.txColor}66;"><span style="color:${opticQual.txColor};">${_escapeHtml(opticQual.txStatus)}</span></span>`
                    : ""
                }
                ${
                  cellular && cellular.network_type
                    ? `<span class="st-glass-badge-sm" style="border-color:${theme.accent}66;"><span style="color:${theme.accent};">${_escapeHtml(cellular.network_type)}</span></span>`
                    : ""
                }
                ${
                  cellular && cellular.rsrp_dbm !== null && cellular.rsrp_dbm !== undefined && cellQual
                    ? `<span class="st-glass-badge-sm" style="border-color:${cellQual.color}66;"><span style="color:${cellQual.color};">RSRP ${_escapeHtml(cellular.rsrp_dbm)} dBm</span></span>`
                    : ""
                }
                ${
                  cellular && cellular.band
                    ? `<span class="st-glass-badge-sm" style="border-color:rgba(148,163,184,0.45);"><span style="color:#cbd5e1;">${_escapeHtml(cellular.band)}</span></span>`
                    : ""
                }
              </div>
              ${
                speedtest && (speedtest.download_mbps || speedtest.upload_mbps || speedtest.latency_ms)
                  ? `<div class="status-pills">
                      ${
                        speedtest.download_mbps !== null && speedtest.download_mbps !== undefined
                          ? `<span class="st-glass-badge-sm" style="border-color:rgba(52,211,153,0.45);"><span style="color:#34d399;">↓ DL</span> ${_escapeHtml(Number(speedtest.download_mbps).toFixed(1))} Mb/s</span>`
                          : ""
                      }
                      ${
                        speedtest.upload_mbps !== null && speedtest.upload_mbps !== undefined
                          ? `<span class="st-glass-badge-sm" style="border-color:rgba(192,132,252,0.45);"><span style="color:#c084fc;">↑ UL</span> ${_escapeHtml(Number(speedtest.upload_mbps).toFixed(1))} Mb/s</span>`
                          : ""
                      }
                      ${
                        (speedtest.latency_ms ?? speedtest.ping_ms) !== null && (speedtest.latency_ms ?? speedtest.ping_ms) !== undefined
                          ? `<span class="st-glass-badge-sm" style="border-color:rgba(56,189,248,0.45);"><span style="color:#38bdf8;">⏱ Ping</span> ${_escapeHtml(Number(speedtest.latency_ms ?? speedtest.ping_ms).toFixed(1))} ms</span>`
                          : ""
                      }
                      ${
                        speedtest.bufferbloat_grade
                          ? `<span class="st-glass-badge-sm" style="border-color:rgba(251,191,36,0.45);"><span>⚡ Grade</span> ${_escapeHtml(speedtest.bufferbloat_grade)}</span>`
                          : ""
                      }
                      ${
                        speedtest.jitter_ms !== null && speedtest.jitter_ms !== undefined
                          ? `<span class="st-glass-badge-sm" style="border-color:rgba(56,189,248,0.45);"><span style="color:#38bdf8;">〰️ Jitter</span> ${_escapeHtml(Number(speedtest.jitter_ms).toFixed(1))} ms</span>`
                          : ""
                      }
                      ${
                        speedtest.packet_loss_pct !== null && speedtest.packet_loss_pct !== undefined
                          ? `<span class="st-glass-badge-sm" style="border-color:${Number(speedtest.packet_loss_pct) > 0 ? "rgba(248,113,113,0.45)" : "rgba(52,211,153,0.45)"};"><span style="color:${Number(speedtest.packet_loss_pct) > 0 ? "#f87171" : "#34d399"};">📦 Perte</span> ${_escapeHtml(Number(speedtest.packet_loss_pct).toFixed(1))}%</span>`
                          : ""
                      }
                    </div>`
                  : ""
              }
            </div>
            ${selectorHtml}
            <button id="btn-theme-cycle" title="Changer le thème (Auto / Sombre / Clair)">${this._themeMode === "light" ? "☀️ Clair" : (this._themeMode === "dark" ? "🌙 Sombre" : "🌓 Auto")}</button>
            <button id="btn-refresh">↻ Actualiser</button>
          </div>
        </div>

        ${
          unknownHosts.length > 0
            ? `<div class="card" style="margin-top:14px;border-color:#fbbf24;background:rgba(251,191,36,0.08);">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
                  <div>
                    <strong style="color:#fbbf24;">⚠ ${unknownHosts.length} nouvel(s) appareil(s) inconnu(s) détecté(s) sur le réseau</strong>
                    <div class="sub" style="margin-top:4px;">
                      ${unknownHosts
                        .slice(0, 4)
                        .map((uh) => `${_escapeHtml(uh.hostname)} (${_escapeHtml(uh.mac)})`)
                        .join(" • ")}
                    </div>
                  </div>
                  <button class="primary" id="btn-ack-all-devices">✓ Tout approuver</button>
                </div>
              </div>`
            : ""
        }

        <div class="tabs">
          <button class="tab ${this._activeTab === "overview" ? "active" : ""}" data-tab="overview">Vue d'ensemble</button>
          <button class="tab ${this._activeTab === "speedtest" ? "active" : ""}" data-tab="speedtest">⚡ Speedtest</button>
          <button class="tab ${this._activeTab === "topology" ? "active" : ""}" data-tab="topology">Topologie Mesh</button>
          <button class="tab ${this._activeTab === "hosts" ? "active" : ""}" data-tab="hosts">Appareils LAN (${onlineHosts})</button>
          <button class="tab ${this._activeTab === "equipments" ? "active" : ""} ${equipUpdatesCount > 0 ? "has-update" : ""}" data-tab="equipments" ${equipUpdatesCount > 0 ? `title="${equipUpdatesCount} mise(s) à jour disponible(s)"` : ""}>Répéteurs & TV (${repeaters.length + players.length})${equipUpdatesCount > 0 ? `<span class="upd-dot">↑${equipUpdatesCount}</span>` : ""}</button>
          <button class="tab ${this._activeTab === "network" ? "active" : ""}" data-tab="network">NAT & DHCP</button>
          <button class="tab ${this._activeTab === "wifi" ? "active" : ""}" data-tab="wifi">Wi-Fi & Invité</button>
          ${
            caps.supports_call_log
              ? `<button class="tab ${this._activeTab === "calls" ? "active" : ""}" data-tab="calls">Téléphonie</button>`
              : ""
          }
          ${
            caps.supports_sms
              ? `<button class="tab ${this._activeTab === "sms" ? "active" : ""}" data-tab="sms">💬 SMS${unreadSmsCount > 0 ? ` (${unreadSmsCount})` : ""}</button>`
              : ""
          }
          <button class="tab ${this._activeTab === "tools" ? "active" : ""}" data-tab="tools">🧰 Outils &amp; Famille</button>
        </div>

        ${tabContent}
      </div>

      ${this._toast ? `<div class="toast">${_escapeHtml(this._toast)}</div>` : ""}

      ${
        this._nodeModal
          ? (() => {
              const isGw = this._nodeModal.type === "gateway";
              const modalHosts = hosts.filter((h) => {
                const matchNode = isGw
                  ? (!h.parent_node_id || h.parent_node_id === "gateway")
                  : h.parent_node_id === this._nodeModal.id;
                return matchNode && (this._modalShowOffline || h.active);
              });
              const modalTitle = isGw ? (dev.model_name || theme.label) : this._nodeModal.name;
              const modalIcon = renderHardwareSvg(
                isGw ? "box" : "repeater",
                dev.operator,
                isGw ? dev.model_name : this._nodeModal.model,
                theme.accent,
                40
              );
              return `<div class="modal-bg" id="node-modal-bg">
                <div class="modal modal-wide">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:14px;">
                    <div style="display:flex;align-items:center;gap:12px;">
                      ${modalIcon}
                      <div>
                        <h2 style="margin:0;font-size:18px;">${_escapeHtml(modalTitle)}</h2>
                        <div class="sub">${modalHosts.length} périphérique(s) ${this._modalShowOffline ? "connus" : "en ligne"}</div>
                      </div>
                    </div>
                    <div class="actions">
                      <button id="btn-toggle-modal-offline">${this._modalShowOffline ? "En ligne uniquement" : "Inclure hors ligne"}</button>
                      <button id="btn-close-node-modal">✕ Fermer</button>
                    </div>
                  </div>
                  <div class="table-wrap">
                  <table>
                    <thead>
                      <tr><th>Statut</th><th>Appareil</th><th>Connexion</th><th>Qualité Wi-Fi</th><th>IPv4 / MAC</th><th>Actions</th></tr>
                    </thead>
                    <tbody>
                      ${
                        modalHosts.length === 0
                          ? '<tr><td colspan="6" style="color:#8b949e;">Aucun périphérique détecté sur ce nœud.</td></tr>'
                          : modalHosts
                              .map(
                                (h) => `<tr>
                                  <td>${h.active ? '<span class="pill-ok">● Actif</span>' : '<span style="color:#6e7681">○ Hors ligne</span>'}${h.blocked ? '<div class="pill-ko" style="font-size:11px;">Bloqué</div>' : ""}</td>
                                  <td><strong>${_escapeHtml(h.hostname)}</strong>${_renderTagBadge(h.custom_tag)}${h.is_new_unknown ? '<span class="badge-link" style="color:#fbbf24;">NOUVEAU</span>' : ""}${h.vendor ? `<div class="sub">${_escapeHtml(h.vendor)}</div>` : ""}</td>
                                  <td>${_renderConnBadge(h)}</td>
                                  <td>${_renderWifiQuality(h.rssi_dbm)}</td>
                                  <td><code>${_escapeHtml(h.ipv4 || "—")}</code><div class="sub"><code>${_escapeHtml(h.mac)}</code></div></td>
                                  <td>${_renderHostActions(h, caps)}</td>
                                </tr>`
                              )
                              .join("")
                      }
                    </tbody>
                  </table>
                  </div>
                </div>
              </div>`;
            })()
          : ""
      }

      ${
        this._aliasModal
          ? (() => {
              const knownTags = Array.from(
                new Set([
                  ...Object.keys(TAG_ICONS),
                  ...hosts.map((h) => String(h.custom_tag || "").trim()).filter(Boolean),
                ])
              );
              const curTag = String(this._aliasModal.tag || "").trim();
              const isPreset = knownTags.includes(curTag);
              return `<div class="modal-bg" id="alias-modal-bg">
                <div class="modal">
                  <h2 style="margin-top:0;font-size:17px;">Renommer &amp; Étiqueter</h2>
                  <div class="sub" style="margin-bottom:12px;">MAC : <code>${_escapeHtml(this._aliasModal.mac)}</code></div>
                  <div style="display:flex;flex-direction:column;gap:10px;">
                    <input type="search" id="inp-alias-name" placeholder="Nom personnalisé" value="${_escapeHtml(this._aliasModal.name)}" />
                    <select id="sel-alias-tag">
                      <option value="">Sans étiquette</option>
                      ${knownTags
                        .map(
                          (t) => `<option value="${_escapeHtml(t)}" ${curTag === t ? "selected" : ""}>${TAG_ICONS[t.toLowerCase()] || "🏷️"} ${_escapeHtml(t)}</option>`
                        )
                        .join("")}
                    </select>
                    <input type="text" id="inp-alias-custom-tag" placeholder="Ou créez une étiquette libre (ex: B&O, Home-Cinéma)..." value="${!isPreset ? _escapeHtml(curTag) : ""}" style="background:#0d1117;color:#e6edf3;border:1px solid rgba(255,255,255,0.14);border-radius:10px;padding:8px 12px;" />
                  </div>
                  <div class="actions" style="justify-content:flex-end;margin-top:16px;">
                    <button id="btn-cancel-alias">Annuler</button>
                    <button class="primary" id="btn-save-alias">Enregistrer</button>
                  </div>
                </div>
              </div>`;
            })()
          : ""
      }

      ${
        this._uptimeModal
          ? (() => {
              const up = box.wan_uptime || {};
              const outs = Array.isArray(up.recent_events) ? up.recent_events : [];
              const pct24 = up.pct_24h != null ? `${up.pct_24h}%` : "—";
              const pct7d = up.pct_7d != null ? `${up.pct_7d}%` : "—";
              const pct30d = up.pct_30d != null ? `${up.pct_30d}%` : "—";
              return `<div class="modal-bg" id="uptime-modal-bg">
                <div class="modal" style="max-width:620px;width:92vw;">
                  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
                    <h2 style="margin:0">Journal des coupures WAN</h2>
                    <button id="btn-close-uptime-modal">✕ Fermer</button>
                  </div>
                  <div class="sub" style="margin-bottom:12px;font-size:13px;">
                    Disponibilité — 24h : <strong>${_escapeHtml(pct24)}</strong> · 7j : <strong>${_escapeHtml(pct7d)}</strong> · 30j : <strong>${_escapeHtml(pct30d)}</strong>
                  </div>
                  ${
                    outs.length === 0
                      ? `<p class="sub" style="font-size:13px;padding:12px 0;">Aucune coupure WAN enregistrée.</p>`
                      : `<div style="max-height:320px;overflow:auto;display:flex;flex-direction:column;gap:8px;">
                          ${outs
                            .slice()
                            .reverse()
                            .slice(0, 40)
                            .map((o) => {
                              const evType = String(o.event_type || "").toLowerCase();
                              const evLabel =
                                evType === "outage_start" || evType === "down"
                                  ? "🔴 Coupure WAN"
                                  : evType === "outage_end" || evType === "up"
                                    ? "🟢 Connexion rétablie"
                                    : evType === "ip_change"
                                      ? "🔄 Changement d'IP WAN"
                                      : evType === "reboot"
                                        ? "⚡ Redémarrage box"
                                        : evType || "Événement WAN";
                              const durText =
                                o.duration_s != null ? `${Math.round(o.duration_s)} s` : "";
                              return `<div style="padding:8px 10px;border-radius:8px;border:1px solid var(--dl-border);font-size:12px;display:flex;justify-content:space-between;align-items:center;gap:10px;">
                                <span>${_escapeHtml(String(o.ts_iso || "").replace("T", " ").slice(0, 19))} — ${_escapeHtml(evLabel)}</span>
                                <strong>${_escapeHtml(durText)}</strong>
                              </div>`;
                            })
                            .join("")}
                        </div>`
                  }
                </div>
              </div>`;
            })()
          : ""
      }

      ${
        this._showRebootConfirm
          ? `<div class="modal-bg">
              <div class="modal">
                <h2 style="margin-top:0">Redémarrer ${_escapeHtml(dev.model_name)} ?</h2>
                <p class="sub" style="font-size:13px;line-height:1.5">
                  La connexion Internet et le Wi-Fi local seront interrompus pendant environ 1 à 3 minutes.
                </p>
                <div class="actions" style="justify-content:flex-end;margin-top:18px;">
                  <button id="btn-cancel-reboot">Annuler</button>
                  <button class="danger" id="btn-confirm-reboot">Confirmer le redémarrage</button>
                </div>
              </div>
            </div>`
          : ""
      }
    `;

    this._bindEvents(box);
  }

  _bindEvents(box) {
    const sr = this.shadowRoot;
    this._bindHaMenu();

    const sel = sr.getElementById("sel-box");
    if (sel) {
      sel.onchange = (e) => {
        this._selectedEntryId = e.target.value;
        this._render();
      };
    }

    const btnRefresh = sr.getElementById("btn-refresh");
    if (btnRefresh) {
      btnRefresh.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/refresh_now", entry_id: box.entry_id },
          "Données actualisées"
        );
    }

    const btnHeaderUpdate = sr.getElementById("btn-header-update");
    if (btnHeaderUpdate) {
      btnHeaderUpdate.onclick = () => {
        const dev = box.device || {};
        const boxFwUpdate = Boolean(dev.firmware_update_available);
        const repUpd = (box.repeaters || []).filter((r) => r.firmware_update_available).length;
        const plUpd = (box.players || []).filter((p) => p.firmware_update_available).length;
        const equipUpdatesCount = repUpd + plUpd;
        const integUpdate = this._integrationUpdate;
        if (equipUpdatesCount > 0 && !boxFwUpdate) {
          this._activeTab = "equipments";
          this._render();
        } else if (boxFwUpdate) {
          this._activeTab = "overview";
          this._render();
          requestAnimationFrame(() => {
            const card = this.shadowRoot && this.shadowRoot.getElementById("card-quick-controls");
            if (card && card.scrollIntoView) {
              card.scrollIntoView({ behavior: "smooth", block: "center" });
            }
          });
        } else if (integUpdate) {
          this._notify(
            `Mise à jour DomoLink Box disponible : v${integUpdate.installed_version || this._version} → v${integUpdate.latest_version} (HACS)`
          );
        }
      };
    }

    const btnTheme = sr.getElementById("btn-theme-cycle");
    if (btnTheme) {
      btnTheme.onclick = () => {
        const order = ["auto", "dark", "light"];
        const next = order[(order.indexOf(this._themeMode) + 1) % order.length];
        this._setThemeMode(next);
      };
    }

    sr.querySelectorAll("[data-open-uptime-modal]").forEach((btn) => {
      btn.onclick = () => {
        this._uptimeModal = true;
        this._render();
      };
    });
    const btnCloseUptime = sr.getElementById("btn-close-uptime-modal");
    if (btnCloseUptime) {
      btnCloseUptime.onclick = () => {
        this._uptimeModal = false;
        this._render();
      };
    }
    const uptimeBg = sr.getElementById("uptime-modal-bg");
    if (uptimeBg) {
      uptimeBg.onclick = (ev) => {
        if (ev.target === uptimeBg) {
          this._uptimeModal = false;
          this._render();
        }
      };
    }

    sr.querySelectorAll(".btn-fp-toggle").forEach((b) => {
      b.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/set_family_profile_block",
            entry_id: box.entry_id,
            profile_id: b.dataset.fpid,
            blocked: b.dataset.blocked === "1",
          },
          b.dataset.blocked === "1" ? "Profil bloqué" : "Profil rétabli"
        );
    });

    sr.querySelectorAll(".btn-fp-pause").forEach((b) => {
      b.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/pause_family_profile",
            entry_id: box.entry_id,
            profile_id: b.dataset.fpid,
            minutes: Number(b.dataset.min || 60),
          },
          `Pause temporaire (${b.dataset.min} min) activée`
        );
    });

    sr.querySelectorAll(".btn-poe-cycle").forEach((b) => {
      b.onclick = (ev) => {
        ev.stopPropagation();
        this._callAdminWs(
          {
            type: "domolink_box/poe_cycle",
            entry_id: box.entry_id,
            device_mac: "",
            port_idx: Number(b.dataset.portIdx || 0),
          },
          `Redémarrage PoE du port ${b.dataset.portIdx} envoyé`
        );
      };
    });

    sr.querySelectorAll(".btn-port-toggle").forEach((b) => {
      b.onclick = (ev) => {
        ev.stopPropagation();
        const enable = b.dataset.enable === "1";
        this._callAdminWs(
          {
            type: "domolink_box/set_port_enabled",
            entry_id: box.entry_id,
            port_id: b.dataset.portId,
            enabled: enable,
          },
          enable ? `Port ${b.dataset.portId} activé` : `Port ${b.dataset.portId} désactivé`
        );
      };
    });

    const getScopeArray = (scope) => {
      const d = this._hwsDraft;
      if (scope === "single") return [d.singleSlot];
      if (scope === "weekday") return d.weekdaySlots;
      if (scope === "weekend") return d.weekendSlots;
      if (scope.startsWith("day:")) {
        const dk = scope.slice(4);
        if (!Array.isArray(d.dailySlots[dk])) d.dailySlots[dk] = [];
        return d.dailySlots[dk];
      }
      return [];
    };

    const inpHwsName = sr.getElementById("inp-hws-name");
    if (inpHwsName) {
      inpHwsName.oninput = () => {
        this._hwsDraft.name = inpHwsName.value;
      };
    }

    const btnResetDraft = sr.getElementById("btn-hws-reset-draft");
    if (btnResetDraft) {
      btnResetDraft.onclick = () => {
        this._hwsDraft = this._defaultHwsDraft();
        this._render();
      };
    }

    sr.querySelectorAll(".btn-hws-target").forEach((b) => {
      b.onclick = () => {
        const tid = b.dataset.tid;
        const cur = this._hwsDraft.targets;
        if (cur.includes(tid)) {
          this._hwsDraft.targets = cur.filter((x) => x !== tid);
        } else {
          this._hwsDraft.targets = [...cur, tid];
        }
        this._render();
      };
    });

    sr.querySelectorAll(".btn-hws-mode").forEach((b) => {
      b.onclick = () => {
        this._hwsDraft.mode = b.dataset.mode;
        this._render();
      };
    });

    sr.querySelectorAll(".inp-hws-slot-off").forEach((inp) => {
      inp.onchange = () => {
        const arr = getScopeArray(inp.dataset.scope);
        const idx = Number(inp.dataset.idx || 0);
        if (arr[idx]) arr[idx].off = inp.value;
      };
    });

    sr.querySelectorAll(".inp-hws-slot-on").forEach((inp) => {
      inp.onchange = () => {
        const arr = getScopeArray(inp.dataset.scope);
        const idx = Number(inp.dataset.idx || 0);
        if (arr[idx]) arr[idx].on = inp.value;
      };
    });

    sr.querySelectorAll(".btn-hws-add-slot").forEach((b) => {
      b.onclick = () => {
        const arr = getScopeArray(b.dataset.scope);
        arr.push({ off: "13:00", on: "14:00" });
        this._render();
      };
    });

    sr.querySelectorAll(".btn-hws-del-slot").forEach((b) => {
      b.onclick = () => {
        const arr = getScopeArray(b.dataset.scope);
        const idx = Number(b.dataset.idx || 0);
        if (idx >= 0 && idx < arr.length) arr.splice(idx, 1);
        this._render();
      };
    });

    sr.querySelectorAll(".btn-hws-copy-slots").forEach((b) => {
      b.onclick = () => {
        const arr = getScopeArray(b.dataset.scope);
        this._hwsClipboard = arr.map((s) => ({ off: s.off, on: s.on }));
        this._notify(`${this._hwsClipboard.length} plage(s) copiée(s)`);
        this._render();
      };
    });

    sr.querySelectorAll(".btn-hws-paste-slots").forEach((b) => {
      b.onclick = () => {
        if (!this._hwsClipboard || !this._hwsClipboard.length) return;
        const cloned = this._hwsClipboard.map((s) => ({ off: s.off, on: s.on }));
        const scope = b.dataset.scope;
        if (scope === "weekday") this._hwsDraft.weekdaySlots = cloned;
        else if (scope === "weekend") this._hwsDraft.weekendSlots = cloned;
        else if (scope.startsWith("day:")) this._hwsDraft.dailySlots[scope.slice(4)] = cloned;
        this._notify("Plages collées");
        this._render();
      };
    });

    const btnPasteWk = sr.getElementById("btn-hws-paste-weekdays");
    if (btnPasteWk) {
      btnPasteWk.onclick = () => {
        if (!this._hwsClipboard) return;
        ["mon", "tue", "wed", "thu", "fri"].forEach((k) => {
          this._hwsDraft.dailySlots[k] = this._hwsClipboard.map((s) => ({ off: s.off, on: s.on }));
        });
        this._notify("Plages collées sur Lun → Ven");
        this._render();
      };
    }

    const btnPasteAll = sr.getElementById("btn-hws-paste-alldays");
    if (btnPasteAll) {
      btnPasteAll.onclick = () => {
        if (!this._hwsClipboard) return;
        ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].forEach((k) => {
          this._hwsDraft.dailySlots[k] = this._hwsClipboard.map((s) => ({ off: s.off, on: s.on }));
        });
        this._notify("Plages collées sur tous les jours (Lun → Dim)");
        this._render();
      };
    }

    const loadScheduleIntoDraft = (sched, duplicate = false) => {
      const ds = sched.day_slots || {};
      const cloneDay = (k) => (Array.isArray(ds[k]) ? ds[k].map((s) => ({ off: s.off, on: s.on })) : []);
      const targets = Array.isArray(sched.targets) && sched.targets.length
        ? [...sched.targets]
        : [sched.target_type === "port" && sched.port_id ? `port:${sched.port_id}` : (sched.target_type || "wifi_primary")];
      this._hwsDraft = {
        id: duplicate ? "" : (sched.id || ""),
        name: duplicate ? `${sched.name || "Planning"} (copie)` : (sched.name || ""),
        mode: sched.schedule_mode || "daily_weekly",
        targets,
        singleSlot: cloneDay("mon")[0] || { off: sched.off_time || "23:00", on: sched.on_time || "07:00" },
        weekdaySlots: cloneDay("mon").length ? cloneDay("mon") : [{ off: "23:00", on: "07:00" }],
        weekendSlots: cloneDay("sat").length ? cloneDay("sat") : [{ off: "00:30", on: "08:30" }],
        dailySlots: {
          mon: cloneDay("mon"),
          tue: cloneDay("tue"),
          wed: cloneDay("wed"),
          thu: cloneDay("thu"),
          fri: cloneDay("fri"),
          sat: cloneDay("sat"),
          sun: cloneDay("sun"),
        },
      };
      this._render();
    };

    sr.querySelectorAll(".btn-hw-sched-edit").forEach((b) => {
      b.onclick = () => {
        const cur = (box.hw_schedules || []).find((s) => s.id === b.dataset.sid);
        if (cur) loadScheduleIntoDraft(cur, false);
      };
    });

    sr.querySelectorAll(".btn-hw-sched-dup").forEach((b) => {
      b.onclick = () => {
        const cur = (box.hw_schedules || []).find((s) => s.id === b.dataset.sid);
        if (cur) {
          loadScheduleIntoDraft(cur, true);
          this._notify("Planning copié dans l'éditeur");
        }
      };
    });

    const btnSaveHwSched = sr.getElementById("btn-save-hw-sched");
    if (btnSaveHwSched) {
      btnSaveHwSched.onclick = () => {
        const d = this._hwsDraft;
        if (!d.targets || d.targets.length === 0) {
          this._notify("Sélectionnez au moins une cible à couper");
          return;
        }
        const name = (sr.getElementById("inp-hws-name")?.value || d.name || "").trim() || "Planning horaire";
        const daySlots = {};
        const clone = (arr) => (arr || []).map((s) => ({ off: s.off, on: s.on }));
        if (d.mode === "single_weekly") {
          ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].forEach((k) => {
            daySlots[k] = [{ off: d.singleSlot.off, on: d.singleSlot.on }];
          });
        } else if (d.mode === "weekday_weekend") {
          ["mon", "tue", "wed", "thu", "fri"].forEach((k) => {
            daySlots[k] = clone(d.weekdaySlots);
          });
          ["sat", "sun"].forEach((k) => {
            daySlots[k] = clone(d.weekendSlots);
          });
        } else {
          ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].forEach((k) => {
            daySlots[k] = clone(d.dailySlots[k]);
          });
        }
        this._callAdminWs(
          {
            type: "domolink_box/save_hw_schedule",
            entry_id: box.entry_id,
            id: d.id || "",
            name,
            schedule_mode: d.mode,
            targets: d.targets,
            day_slots: daySlots,
            enabled: true,
          },
          `Planning « ${name} » sauvegardé`
        );
        this._hwsDraft = this._defaultHwsDraft();
      };
    }

    sr.querySelectorAll(".btn-hw-sched-toggle").forEach((b) => {
      b.onclick = () => {
        const sid = b.dataset.sid;
        const cur = (box.hw_schedules || []).find((s) => s.id === sid);
        if (!cur) return;
        this._callAdminWs(
          {
            type: "domolink_box/save_hw_schedule",
            entry_id: box.entry_id,
            ...cur,
            enabled: b.dataset.enable === "1",
          },
          b.dataset.enable === "1" ? "Planning activé" : "Planning mis en pause"
        );
      };
    });

    sr.querySelectorAll(".btn-hw-sched-del").forEach((b) => {
      b.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/delete_hw_schedule",
            entry_id: box.entry_id,
            schedule_id: b.dataset.sid,
          },
          "Planning supprimé"
        );
    });

    sr.querySelectorAll(".btn-locate-rep").forEach((b) => {
      b.onclick = (ev) => {
        ev.stopPropagation();
        this._callAdminWs(
          {
            type: "domolink_box/locate_device",
            entry_id: box.entry_id,
            device_mac: b.dataset.mac || "",
            enabled: true,
          },
          "Mode Locate (clignotement LED) activé"
        );
      };
    });

    const btnSaveGuestPw = sr.getElementById("btn-save-guest-pw");
    if (btnSaveGuestPw) {
      btnSaveGuestPw.onclick = () => {
        const pwEl = sr.getElementById("inp-guest-pw");
        const durEl = sr.getElementById("sel-guest-dur");
        const pw = pwEl ? pwEl.value.trim() : "";
        if (pw.length < 8) {
          this._notify("La clé Wi-Fi invité doit contenir au moins 8 caractères");
          return;
        }
        this._callAdminWs(
          {
            type: "domolink_box/set_guest_wifi_password",
            entry_id: box.entry_id,
            password: pw,
            duration_hours: Number(durEl ? durEl.value : 0),
          },
          "Clé Wi-Fi invité mise à jour"
        );
      };
    }

    const btnSaveAlerts = sr.getElementById("btn-save-alerts");
    if (btnSaveAlerts) {
      btnSaveAlerts.onclick = () => {
        this._callAdminWs(
          {
            type: "domolink_box/save_alert_settings",
            entry_id: box.entry_id,
            settings: {
              notify_service: (sr.getElementById("inp-alert-svc")?.value || "").trim(),
              alert_new_device: Boolean(sr.getElementById("chk-al-newdev")?.checked),
              alert_wan_outage: Boolean(sr.getElementById("chk-al-wan")?.checked),
              alert_missed_call: Boolean(sr.getElementById("chk-al-call")?.checked),
              alert_overheat: Boolean(sr.getElementById("chk-al-heat")?.checked),
              overheat_temp_c: Number(sr.getElementById("inp-al-temp")?.value || 75),
              wan_watchdog_enabled: Boolean(sr.getElementById("chk-al-wd")?.checked),
              wan_watchdog_minutes: Number(sr.getElementById("inp-al-wd-min")?.value || 5),
            },
          },
          "Alertes & Watchdog enregistrés"
        );
      };
    }

    const btnExportNet = sr.getElementById("btn-export-net-cfg");
    if (btnExportNet) {
      btnExportNet.onclick = async () => {
        try {
          const res = await this._hass.callWS({
            type: "domolink_box/export_network_config",
            entry_id: box.entry_id,
          });
          const blob = new Blob([JSON.stringify(res.export || res, null, 2)], { type: "application/json" });
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = `domolink-box-config-${(box.device?.operator || "box")}.json`;
          a.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
          this._notify("Configuration réseau exportée en JSON");
        } catch (err) {
          this._notify(`Erreur export : ${(err && err.message) || "échec"}`);
        }
      };
    }

    const btnResetOutages = sr.getElementById("btn-reset-outages");
    if (btnResetOutages) {
      btnResetOutages.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/reset_outages", entry_id: box.entry_id },
          "Compteur de coupures réinitialisé"
        );
    }

    const btnForgetHosts = sr.getElementById("btn-forget-hosts");
    if (btnForgetHosts) {
      btnForgetHosts.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/forget_known_hosts", entry_id: box.entry_id },
          "Liste des hôtes connus réinitialisée"
        );
    }

    sr.querySelectorAll(".btn-fp-del").forEach((b) => {
      b.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/delete_family_profile",
            entry_id: box.entry_id,
            profile_id: b.dataset.fpid,
          },
          "Profil supprimé"
        );
    });

    const btnSaveFp = sr.getElementById("btn-save-fp");
    if (btnSaveFp) {
      btnSaveFp.onclick = () => {
        const nameEl = sr.getElementById("inp-fp-name");
        const iconEl = sr.getElementById("sel-fp-icon");
        const schedEl = sr.getElementById("chk-fp-sched");
        const offEl = sr.getElementById("inp-fp-off");
        const onEl = sr.getElementById("inp-fp-on");
        const name = nameEl ? nameEl.value.trim() : "";
        if (!name) {
          this._notify("Nom du profil requis");
          return;
        }
        const macs = Array.from(sr.querySelectorAll(".chk-fp-mac:checked")).map((el) => el.value);
        this._callAdminWs(
          {
            type: "domolink_box/save_family_profile",
            entry_id: box.entry_id,
            name,
            icon: iconEl ? iconEl.value : "👨‍👩‍👧‍👦",
            macs,
            schedule_enabled: Boolean(schedEl && schedEl.checked),
            off_time: offEl ? offEl.value : "22:00",
            on_time: onEl ? onEl.value : "07:00",
          },
          `Profil « ${name} » enregistré`
        );
      };
    }

    const btnSaveSched = sr.getElementById("btn-save-schedules");
    if (btnSaveSched) {
      btnSaveSched.onclick = () => {
        const stEn = sr.getElementById("chk-sched-speedtest");
        const stTime = sr.getElementById("inp-sched-speedtest-time");
        const wfEn = sr.getElementById("chk-sched-wifi");
        const wfTgt = sr.getElementById("sel-sched-wifi-target");
        const wfOff = sr.getElementById("inp-sched-wifi-off");
        const wfOn = sr.getElementById("inp-sched-wifi-on");
        const rbEn = sr.getElementById("chk-sched-reboot");
        const rbDay = sr.getElementById("sel-sched-reboot-day");
        const rbTime = sr.getElementById("inp-sched-reboot-time");
        this._callAdminWs(
          {
            type: "domolink_box/save_schedules",
            entry_id: box.entry_id,
            speedtest_enabled: Boolean(stEn && stEn.checked),
            speedtest_time: (stTime && stTime.value) || "04:00",
            wifi_enabled: Boolean(wfEn && wfEn.checked),
            wifi_target: (wfTgt && wfTgt.value) || "guest",
            wifi_off_time: (wfOff && wfOff.value) || "23:00",
            wifi_on_time: (wfOn && wfOn.value) || "07:00",
            reboot_enabled: Boolean(rbEn && rbEn.checked),
            reboot_day: (rbDay && rbDay.value) || "sun",
            reboot_time: (rbTime && rbTime.value) || "04:30",
          },
          "Planifications enregistrées"
        );
      };
    }

    const btnShieldLock = sr.getElementById("btn-shield-lock");
    if (btnShieldLock) {
      btnShieldLock.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/shield_lockdown", entry_id: box.entry_id, reason: "panel", rule_filter: "tagged" },
          "Bouclier NAT verrouillé"
        );
    }
    const btnShieldRel = sr.getElementById("btn-shield-release");
    if (btnShieldRel) {
      btnShieldRel.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/shield_release", entry_id: box.entry_id, reason: "panel" },
          "Bouclier NAT libéré"
        );
    }
    sr.querySelectorAll(".btn-nat-toggle").forEach((b) => {
      b.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/set_nat_rule_enabled",
            entry_id: box.entry_id,
            rule_id: b.dataset.rid,
            enabled: b.dataset.enable === "1",
          },
          "Règle NAT mise à jour"
        );
    });

    sr.querySelectorAll(".btn-diag-run").forEach((b) => {
      b.onclick = async () => {
        const tgtEl = sr.getElementById("inp-diag-target");
        const target = tgtEl ? tgtEl.value.trim() : "1.1.1.1";
        this._diagTarget = target;
        this._diagLoading = true;
        this._render();
        try {
          this._diagResult = await this._hass.callWS({
            type: "domolink_box/run_network_diag",
            tool: b.dataset.tool,
            target,
          });
        } catch (err) {
          this._diagResult = { ok: false, error: (err && err.message) || "Erreur diagnostic" };
        } finally {
          this._diagLoading = false;
          this._render();
        }
      };
    });

    sr.querySelectorAll(".tab").forEach((b) => {
      b.onclick = () => {
        this._activeTab = b.dataset.tab;
        this._render();
        if (this._activeTab === "speedtest" && !this._speedtestServers[box.entry_id]) {
          this._fetchSpeedtestServers(box.entry_id, false);
        }
      };
    });

    sr.querySelectorAll(".flt-btn").forEach((b) => {
      b.onclick = () => {
        this._hostFilter = b.dataset.flt;
        this._render();
      };
    });

    const searchInp = sr.getElementById("inp-host-search");
    if (searchInp) {
      this._updateHostSearchResults(box);
      searchInp.onfocus = () => {
        this._searchFocused = true;
        this._acIndex = -1;
        this._updateHostSearchResults(box);
      };
      searchInp.onblur = () => {
        setTimeout(() => {
          this._searchFocused = false;
          const dd = this.shadowRoot && this.shadowRoot.getElementById("ac-dropdown");
          if (dd) dd.style.display = "none";
        }, 150);
      };
      searchInp.oninput = (e) => {
        this._hostSearch = e.target.value;
        this._searchFocused = true;
        this._acIndex = -1;
        this._updateHostSearchResults(box);
      };
      searchInp.onkeydown = (e) => {
        const dd = sr.getElementById("ac-dropdown");
        if (!dd || dd.style.display === "none") return;
        const items = Array.from(dd.querySelectorAll(".ac-item"));
        if (!items.length) return;
        if (e.key === "ArrowDown") {
          e.preventDefault();
          this._acIndex = (this._acIndex + 1) % items.length;
          this._highlightAcItem(items);
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          this._acIndex = (this._acIndex - 1 + items.length) % items.length;
          this._highlightAcItem(items);
        } else if (e.key === "Enter" && this._acIndex >= 0 && items[this._acIndex]) {
          e.preventDefault();
          this._selectAcItem(box, items[this._acIndex]);
        } else if (e.key === "Escape") {
          this._searchFocused = false;
          dd.style.display = "none";
        }
      };
    }

    const btnClearSearch = sr.getElementById("btn-clear-search");
    if (btnClearSearch) {
      btnClearSearch.onclick = () => {
        this._hostSearch = "";
        this._acIndex = -1;
        const inp = sr.getElementById("inp-host-search");
        if (inp) {
          inp.value = "";
          inp.focus();
        }
        this._updateHostSearchResults(box);
      };
    }

    const btnToggleMeshAll = sr.getElementById("btn-toggle-mesh-all");
    if (btnToggleMeshAll) {
      btnToggleMeshAll.onclick = () => {
        this._meshShowAll = !this._meshShowAll;
        this._render();
      };
    }
    sr.querySelectorAll(".mesh-flt-btn").forEach((b) => {
      b.onclick = () => {
        this._meshFilter = b.dataset.mflt || "all";
        this._render();
      };
    });
    sr.querySelectorAll(".mesh-band-pill").forEach((b) => {
      b.onclick = () => {
        const bk = b.dataset.band || "";
        if (!bk) return;
        const cur = Array.isArray(this._meshBandFilters) ? [...this._meshBandFilters] : [];
        const idx = cur.indexOf(bk);
        if (idx >= 0) cur.splice(idx, 1);
        else cur.push(bk);
        this._meshBandFilters = cur;
        this._render();
      };
    });
    const btnBandClear = sr.getElementById("btn-mesh-band-clear");
    if (btnBandClear) {
      btnBandClear.onclick = () => {
        this._meshBandFilters = [];
        this._render();
      };
    }
    const btnAccNat = sr.getElementById("btn-acc-nat");
    if (btnAccNat) {
      btnAccNat.onclick = (e) => {
        if (e.target && e.target.id === "btn-toggle-nat-form") return;
        this._natOpen = !this._natOpen;
        this._render();
      };
    }
    const btnAccDhcp = sr.getElementById("btn-acc-dhcp");
    if (btnAccDhcp) {
      btnAccDhcp.onclick = () => {
        this._dhcpOpen = !this._dhcpOpen;
        this._render();
      };
    }
    const btnZIn = sr.getElementById("btn-mesh-zoom-in");
    if (btnZIn) {
      btnZIn.onclick = () => {
        this._meshZoom = Math.min(2.2, Number(((this._meshZoom || 1) + 0.2).toFixed(2)));
        this._render();
      };
    }
    const btnZOut = sr.getElementById("btn-mesh-zoom-out");
    if (btnZOut) {
      btnZOut.onclick = () => {
        this._meshZoom = Math.max(0.6, Number(((this._meshZoom || 1) - 0.2).toFixed(2)));
        this._render();
      };
    }
    const btnZReset = sr.getElementById("btn-mesh-zoom-reset");
    if (btnZReset) {
      btnZReset.onclick = () => {
        this._meshZoom = 1;
        this._meshPan = { x: 0, y: 0 };
        this._render();
      };
    }
    const meshWrap = sr.getElementById("mesh-svg-wrap");
    if (meshWrap) {
      let dragging = false;
      let startX = 0;
      let startY = 0;
      let origX = (this._meshPan && this._meshPan.x) || 0;
      let origY = (this._meshPan && this._meshPan.y) || 0;
      meshWrap.onmousedown = (e) => {
        if (e.target && e.target.closest && e.target.closest("[data-node-kind]")) return;
        dragging = true;
        startX = e.clientX;
        startY = e.clientY;
        origX = (this._meshPan && this._meshPan.x) || 0;
        origY = (this._meshPan && this._meshPan.y) || 0;
        meshWrap.classList.add("dragging");
      };
      meshWrap.onmousemove = (e) => {
        if (!dragging) return;
        this._meshPan = { x: origX + (e.clientX - startX), y: origY + (e.clientY - startY) };
        const svgEl = meshWrap.querySelector("svg");
        if (svgEl) {
          svgEl.style.transform = `translate(${this._meshPan.x}px, ${this._meshPan.y}px) scale(${this._meshZoom || 1})`;
        }
      };
      const stopDrag = () => {
        if (!dragging) return;
        dragging = false;
        meshWrap.classList.remove("dragging");
      };
      meshWrap.onmouseup = stopDrag;
      meshWrap.onmouseleave = stopDrag;
    }

    sr.querySelectorAll(".star-sat").forEach((sat) => {
      sat.onclick = () => {
        if (sat.dataset.node === "gateway") {
          this._nodeModal = { type: "gateway" };
        } else {
          this._nodeModal = {
            type: "repeater",
            id: sat.dataset.repId,
            name: sat.dataset.repName,
            model: sat.dataset.repModel,
          };
        }
        this._render();
      };
    });

    const toggleWifi = () =>
      this._callAdminWs(
        {
          type: "domolink_box/set_wifi",
          entry_id: box.entry_id,
          enabled: !(box.wifi && box.wifi.enabled),
          guest: false,
        },
        "État Wi-Fi mis à jour"
      );

    const btnToggleWifi = sr.getElementById("btn-toggle-wifi");
    if (btnToggleWifi) btnToggleWifi.onclick = toggleWifi;
    const btnWifiMain = sr.getElementById("btn-wifi-main");
    if (btnWifiMain) btnWifiMain.onclick = toggleWifi;

    const triggerWps = () => this._startWps(box.entry_id);
    const btnStartWps = sr.getElementById("btn-start-wps");
    if (btnStartWps) btnStartWps.onclick = triggerWps;
    const btnWifiWps = sr.getElementById("btn-wifi-wps");
    if (btnWifiWps) btnWifiWps.onclick = triggerWps;

    const btnWifiGuest = sr.getElementById("btn-wifi-guest");
    if (btnWifiGuest) {
      btnWifiGuest.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/set_wifi",
            entry_id: box.entry_id,
            enabled: !(box.wifi && box.wifi.guest_enabled),
            guest: true,
          },
          "Wi-Fi invité mis à jour"
        );
    }

    const btnToggleLed = sr.getElementById("btn-toggle-led");
    if (btnToggleLed) {
      btnToggleLed.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/set_led",
            entry_id: box.entry_id,
            enabled: !(box.device && box.device.led_enabled),
          },
          "Voyants mis à jour"
        );
    }

    const btnAskReboot = sr.getElementById("btn-ask-reboot");
    if (btnAskReboot) {
      btnAskReboot.onclick = () => {
        this._showRebootConfirm = true;
        this._render();
      };
    }
    const btnCancelReboot = sr.getElementById("btn-cancel-reboot");
    if (btnCancelReboot) {
      btnCancelReboot.onclick = () => {
        this._showRebootConfirm = false;
        this._render();
      };
    }
    const btnConfirmReboot = sr.getElementById("btn-confirm-reboot");
    if (btnConfirmReboot) {
      btnConfirmReboot.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/reboot", entry_id: box.entry_id },
          "Ordre de redémarrage envoyé à la box"
        );
    }

    sr.querySelectorAll(".btn-remote-cmd").forEach((btn) => {
      btn.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/player_command",
            entry_id: box.entry_id,
            player_id: btn.dataset.player,
            command: btn.dataset.cmd,
          },
          `Commande ${btn.dataset.cmd} envoyée`
        );
    });

    sr.querySelectorAll(".btn-reboot-rep").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        this._callAdminWs(
          {
            type: "domolink_box/reboot_repeater",
            entry_id: box.entry_id,
            repeater_id: btn.dataset.rep,
          },
          "Redémarrage du répéteur demandé"
        );
      };
    });

    const openBoxModal = () => {
      this._nodeModal = { type: "gateway" };
      this._render();
    };
    const btnOpenBox = sr.getElementById("btn-open-box-modal");
    if (btnOpenBox) btnOpenBox.onclick = openBoxModal;
    const cardOpenBox = sr.getElementById("card-open-box-modal");
    if (cardOpenBox) cardOpenBox.onclick = openBoxModal;
    const meshOpenBox = sr.getElementById("mesh-open-box-modal");
    if (meshOpenBox) meshOpenBox.onclick = openBoxModal;

    const btnSpeedtest = sr.getElementById("btn-run-speedtest");
    if (btnSpeedtest) {
      btnSpeedtest.onclick = () => {
        this._activeTab = "speedtest";
        if (!this._speedtestServers[box.entry_id]) {
          this._fetchSpeedtestServers(box.entry_id, false);
        }
        this._startSpeedtest(box);
      };
    }

    const selStServer = sr.getElementById("sel-speedtest-server");
    if (selStServer) {
      selStServer.onchange = (e) => {
        this._selectedSpeedtestServerId = e.target.value;
        this._render();
      };
    }

    const btnRefreshStServers = sr.getElementById("btn-refresh-speedtest-servers");
    if (btnRefreshStServers) {
      btnRefreshStServers.onclick = () => this._fetchSpeedtestServers(box.entry_id, true);
    }

    const btnStGo = sr.getElementById("btn-speedtest-go");
    if (btnStGo) {
      btnStGo.onclick = () => this._startSpeedtest(box);
    }

    const btnRingPhone = sr.getElementById("btn-ring-phone");
    if (btnRingPhone) {
      btnRingPhone.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/ring_phone", entry_id: box.entry_id },
          "Sonnerie téléphone déclenchée"
        );
    }

    const btnClearCalls = sr.getElementById("btn-clear-calls");
    if (btnClearCalls) {
      btnClearCalls.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/clear_calls", entry_id: box.entry_id },
          "Journal d'appels effacé"
        );
    }

    const btnToggleMobileData = sr.getElementById("btn-toggle-mobile-data");
    if (btnToggleMobileData) {
      btnToggleMobileData.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/set_mobile_data",
            entry_id: box.entry_id,
            enabled: !(box.cellular && box.cellular.mobile_data_enabled),
          },
          "Données mobiles mises à jour"
        );
    }

    const btnSendSms = sr.getElementById("btn-send-sms");
    if (btnSendSms) {
      btnSendSms.onclick = () => {
        const phoneEl = sr.getElementById("inp-sms-phone");
        const bodyEl = sr.getElementById("inp-sms-body");
        const phone = phoneEl ? phoneEl.value.trim() : "";
        const message = bodyEl ? bodyEl.value.trim() : "";
        if (!phone || !message) {
          this._notify("Veuillez saisir un numéro et un message");
          return;
        }
        this._callAdminWs(
          {
            type: "domolink_box/send_sms",
            entry_id: box.entry_id,
            phone_number: phone,
            message,
          },
          "SMS envoyé"
        );
      };
    }

    sr.querySelectorAll(".btn-delete-sms").forEach((btn) => {
      btn.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/delete_sms",
            entry_id: box.entry_id,
            sms_id: btn.dataset.smsId,
          },
          "SMS supprimé"
        );
    });

    sr.querySelectorAll(".btn-wol").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        this._callAdminWs(
          { type: "domolink_box/wol", entry_id: box.entry_id, mac: btn.dataset.mac },
          `Paquet Wake-on-LAN envoyé à ${btn.dataset.mac}`
        );
      };
    });

    sr.querySelectorAll(".btn-block-host").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const blocked = btn.dataset.blocked === "1";
        this._callAdminWs(
          {
            type: "domolink_box/set_host_block",
            entry_id: box.entry_id,
            mac: btn.dataset.mac,
            blocked,
          },
          blocked ? "Accès Internet bloqué" : "Accès Internet rétabli"
        );
      };
    });

    sr.querySelectorAll(".btn-static-lease").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        this._callAdminWs(
          {
            type: "domolink_box/add_static_lease",
            entry_id: box.entry_id,
            mac: btn.dataset.mac,
            ip: btn.dataset.ip,
            comment: btn.dataset.name || "",
          },
          `Bail DHCP statique créé pour ${btn.dataset.ip}`
        );
      };
    });

    sr.querySelectorAll(".rep-card-click").forEach((card) => {
      card.onclick = () => {
        this._nodeModal = {
          type: "repeater",
          id: card.dataset.repId,
          name: card.dataset.repName,
          model: card.dataset.repModel,
        };
        this._render();
      };
    });

    const btnCloseModal = sr.getElementById("btn-close-node-modal");
    if (btnCloseModal) {
      btnCloseModal.onclick = () => {
        this._nodeModal = null;
        this._render();
      };
    }
    const modalBg = sr.getElementById("node-modal-bg");
    if (modalBg) {
      modalBg.onclick = (e) => {
        if (e.target === modalBg) {
          this._nodeModal = null;
          this._render();
        }
      };
    }
    const btnToggleOffline = sr.getElementById("btn-toggle-modal-offline");
    if (btnToggleOffline) {
      btnToggleOffline.onclick = () => {
        this._modalShowOffline = !this._modalShowOffline;
        this._render();
      };
    }

    const btnAckAll = sr.getElementById("btn-ack-all-devices");
    if (btnAckAll) {
      btnAckAll.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/ack_device", entry_id: box.entry_id, mac: "ALL" },
          "Nouveaux appareils approuvés"
        );
    }

    sr.querySelectorAll(".btn-edit-alias").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        this._aliasModal = {
          mac: btn.dataset.mac,
          name: btn.dataset.name || "",
          tag: btn.dataset.tag || "",
        };
        this._render();
      };
    });

    const btnCancelAlias = sr.getElementById("btn-cancel-alias");
    if (btnCancelAlias) {
      btnCancelAlias.onclick = () => {
        this._aliasModal = null;
        this._render();
      };
    }
    const btnSaveAlias = sr.getElementById("btn-save-alias");
    if (btnSaveAlias && this._aliasModal) {
      btnSaveAlias.onclick = () => {
        const nameVal = (sr.getElementById("inp-alias-name") || {}).value || "";
        const customTagVal = ((sr.getElementById("inp-alias-custom-tag") || {}).value || "").trim();
        const tagVal = customTagVal || (sr.getElementById("sel-alias-tag") || {}).value || "";
        const mac = this._aliasModal.mac;
        this._aliasModal = null;
        this._callAdminWs(
          {
            type: "domolink_box/set_host_alias",
            entry_id: box.entry_id,
            mac,
            name: nameVal,
            tag: tagVal,
          },
          "Nom et catégorie enregistrés"
        );
      };
    }

    const btnToggleNatForm = sr.getElementById("btn-toggle-nat-form");
    if (btnToggleNatForm) {
      btnToggleNatForm.onclick = () => {
        this._showNatForm = !this._showNatForm;
        this._render();
      };
    }

    const btnSaveNat = sr.getElementById("btn-save-nat-rule");
    if (btnSaveNat) {
      btnSaveNat.onclick = () => {
        const comment = (sr.getElementById("nat-comment") || {}).value || "DomoLink Rule";
        const protocol = (sr.getElementById("nat-proto") || {}).value || "tcp";
        const wanPort = parseInt((sr.getElementById("nat-wan-port") || {}).value || "0", 10);
        const lanIp = (sr.getElementById("nat-lan-ip") || {}).value || "";
        const lanPort = parseInt((sr.getElementById("nat-lan-port") || {}).value || "0", 10);
        if (!wanPort || !lanIp || !lanPort) {
          this._notify("Veuillez remplir port WAN, IP LAN et port LAN");
          return;
        }
        this._showNatForm = false;
        this._callAdminWs(
          {
            type: "domolink_box/add_nat_rule",
            entry_id: box.entry_id,
            comment,
            protocol,
            wan_port_start: wanPort,
            wan_port_end: wanPort,
            lan_ip: lanIp,
            lan_port: lanPort,
          },
          "Règle NAT créée"
        );
      };
    }

    sr.querySelectorAll(".btn-del-nat").forEach((btn) => {
      btn.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/delete_nat_rule", entry_id: box.entry_id, rule_id: btn.dataset.id },
          "Règle NAT supprimée"
        );
    });

    sr.querySelectorAll(".btn-del-dhcp").forEach((btn) => {
      btn.onclick = () =>
        this._callAdminWs(
          { type: "domolink_box/delete_static_lease", entry_id: box.entry_id, mac: btn.dataset.mac },
          "Bail DHCP supprimé"
        );
    });
  }

  _highlightAcItem(items) {
    items.forEach((el, idx) => {
      el.classList.toggle("selected", idx === this._acIndex);
    });
  }

  _selectAcItem(box, item) {
    const val = item.dataset.val || "";
    const isActive = item.dataset.active === "1";
    const ctype = item.dataset.ctype || "";
    this._hostSearch = val;
    this._searchFocused = false;
    this._acIndex = -1;
    if (
      (this._hostFilter === "online" && !isActive) ||
      (this._hostFilter === "wifi" && ctype !== "wifi") ||
      (this._hostFilter === "ethernet" && ctype !== "ethernet")
    ) {
      this._hostFilter = "all";
      this._render();
      return;
    }
    const inp = this.shadowRoot.getElementById("inp-host-search");
    if (inp) inp.value = val;
    this._updateHostSearchResults(box);
  }

  _hostMatchesQuery(h, q, qNorm) {
    if (!q) return true;
    const name = String(h.hostname || "").toLowerCase();
    const ip = String(h.ipv4 || "").toLowerCase();
    const mac = String(h.mac || "").toLowerCase();
    const macNorm = mac.replace(/[:-]/g, "");
    const vendor = String(h.vendor || "").toLowerCase();
    return (
      name.includes(q) ||
      ip.includes(q) ||
      mac.includes(q) ||
      (qNorm.length >= 2 && macNorm.includes(qNorm)) ||
      vendor.includes(q)
    );
  }

  _bindHostActionButtons(box) {
    const sr = this.shadowRoot;
    sr.querySelectorAll(".btn-wol").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        this._callAdminWs(
          { type: "domolink_box/wol", entry_id: box.entry_id, mac: btn.dataset.mac },
          `Paquet Wake-on-LAN envoyé à ${btn.dataset.mac}`
        );
      };
    });
    sr.querySelectorAll(".btn-block-host").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const blocked = btn.dataset.blocked === "1";
        this._callAdminWs(
          {
            type: "domolink_box/set_host_block",
            entry_id: box.entry_id,
            mac: btn.dataset.mac,
            blocked,
          },
          blocked ? "Accès Internet bloqué" : "Accès Internet rétabli"
        );
      };
    });
    sr.querySelectorAll(".btn-static-lease").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        this._callAdminWs(
          {
            type: "domolink_box/add_static_lease",
            entry_id: box.entry_id,
            mac: btn.dataset.mac,
            ip: btn.dataset.ip,
            comment: btn.dataset.name || "",
          },
          `Bail DHCP statique créé pour ${btn.dataset.ip}`
        );
      };
    });
    sr.querySelectorAll(".btn-edit-alias").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        this._aliasModal = {
          mac: btn.dataset.mac,
          name: btn.dataset.name || "",
          tag: btn.dataset.tag || "",
        };
        this._render();
      };
    });
  }

  _updateHostSearchResults(box) {
    const sr = this.shadowRoot;
    if (!sr || !box) return;
    const hosts = Array.isArray(box.hosts) ? box.hosts : [];
    const dev = box.device || {};
    const caps = box.capabilities || {};
    const q = this._hostSearch.trim().toLowerCase();
    const qNorm = q.replace(/[:-]/g, "");

    const clearBtn = sr.getElementById("btn-clear-search");
    if (clearBtn) {
      clearBtn.style.display = this._hostSearch ? "block" : "none";
    }

    const tbody = sr.getElementById("hosts-tbody");
    const selTagFilter = sr.getElementById("sel-host-tag-filter");
    if (selTagFilter) {
      selTagFilter.onchange = () => {
        this._hostTagFilter = selTagFilter.value || "";
        this._render();
      };
    }
    sr.querySelectorAll(".th-sort").forEach((th) => {
      th.onclick = () => {
        const col = th.dataset.sort;
        if (this._hostSortCol === col) {
          this._hostSortDir = this._hostSortDir === "asc" ? "desc" : "asc";
        } else {
          this._hostSortCol = col;
          this._hostSortDir = col === "status" || col === "rssi" ? "desc" : "asc";
        }
        this._render();
      };
    });
    if (tbody) {
      const ipToNum = (ip) => {
        const parts = String(ip || "").split(".").map((n) => Number(n));
        if (parts.length !== 4 || parts.some((n) => Number.isNaN(n))) return 0;
        return ((parts[0] << 24) >>> 0) + (parts[1] << 16) + (parts[2] << 8) + parts[3];
      };
      const filtered = hosts.filter((h) => {
        if (this._hostFilter === "online" && !h.active) return false;
        if (this._hostFilter === "wifi" && h.connection_type !== "wifi") return false;
        if (this._hostFilter === "ethernet" && h.connection_type !== "ethernet") return false;
        if (this._hostTagFilter === "__none__" && h.custom_tag) return false;
        if (
          this._hostTagFilter &&
          this._hostTagFilter !== "__none__" &&
          String(h.custom_tag || "").toLowerCase() !== this._hostTagFilter.toLowerCase()
        ) {
          return false;
        }
        return this._hostMatchesQuery(h, q, qNorm);
      });
      const dir = this._hostSortDir === "asc" ? 1 : -1;
      const col = this._hostSortCol || "status";
      filtered.sort((a, b) => {
        if (col === "status") {
          const sa = (a.active ? 2 : 0) - (a.blocked ? 1 : 0);
          const sb = (b.active ? 2 : 0) - (b.blocked ? 1 : 0);
          if (sa !== sb) return (sa - sb) * dir;
          return String(a.hostname || "").localeCompare(String(b.hostname || ""), "fr", { sensitivity: "base" });
        }
        if (col === "name") {
          return String(a.hostname || "").localeCompare(String(b.hostname || ""), "fr", { sensitivity: "base" }) * dir;
        }
        if (col === "conn") {
          return String(a.connection_type || "").localeCompare(String(b.connection_type || ""), "fr") * dir;
        }
        if (col === "rssi") {
          const ra = a.rssi_dbm != null ? Number(a.rssi_dbm) : -999;
          const rb = b.rssi_dbm != null ? Number(b.rssi_dbm) : -999;
          return (ra - rb) * dir;
        }
        if (col === "parent") {
          const pa = String(a.parent_node_name || dev.model_name || "Box");
          const pb = String(b.parent_node_name || dev.model_name || "Box");
          return pa.localeCompare(pb, "fr", { sensitivity: "base" }) * dir;
        }
        if (col === "ip") {
          return (ipToNum(a.ipv4) - ipToNum(b.ipv4)) * dir;
        }
        return 0;
      });
      tbody.innerHTML =
        filtered.length === 0
          ? '<tr><td colspan="7" style="color:#8b949e;">Aucun appareil correspondant.</td></tr>'
          : filtered
              .map(
                (h) => `<tr>
                  <td>${h.active ? '<span class="pill-ok">● Actif</span>' : '<span style="color:#6e7681">○ Inactif</span>'}${h.blocked ? '<div class="pill-ko" style="font-size:11px;">Bloqué</div>' : ""}</td>
                  <td><strong>${_escapeHtml(h.hostname)}</strong>${_renderTagBadge(h.custom_tag)}${h.is_new_unknown ? '<span class="badge-link" style="color:#fbbf24;">NOUVEAU</span>' : ""}${h.vendor ? `<div class="sub">${_escapeHtml(h.vendor)}</div>` : ""}</td>
                  <td>${_renderConnBadge(h)}</td>
                  <td>${_renderWifiQuality(h.rssi_dbm)}</td>
                  <td>${_escapeHtml(h.parent_node_name || (h.parent_node_id && h.parent_node_id !== "gateway" ? h.parent_node_id : dev.model_name || "Box"))}</td>
                  <td><code>${_escapeHtml(h.ipv4 || "—")}</code><div class="sub"><code>${_escapeHtml(h.mac)}</code></div></td>
                  <td>${_renderHostActions(h, caps)}</td>
                </tr>`
              )
              .join("");
      this._bindHostActionButtons(box);
    }

    const dd = sr.getElementById("ac-dropdown");
    if (!dd) return;
    if (!this._searchFocused) {
      dd.style.display = "none";
      return;
    }

    const matches = hosts
      .filter((h) => this._hostMatchesQuery(h, q, qNorm))
      .sort((a, b) => {
        const aAct = Number(Boolean(a.active));
        const bAct = Number(Boolean(b.active));
        if (aAct !== bAct) return bAct - aAct;
        const aPref = q && String(a.hostname || "").toLowerCase().startsWith(q) ? 1 : 0;
        const bPref = q && String(b.hostname || "").toLowerCase().startsWith(q) ? 1 : 0;
        return bPref - aPref;
      })
      .slice(0, 10);

    if (!matches.length) {
      dd.style.display = "none";
      return;
    }

    dd.innerHTML = matches
      .map((h) => {
        const pickVal = h.hostname || h.ipv4 || h.mac;
        return `<div class="ac-item" data-val="${_escapeHtml(pickVal)}" data-active="${h.active ? "1" : "0"}" data-ctype="${_escapeHtml(h.connection_type || "")}">
          <div>
            <strong>${_escapeHtml(h.hostname || h.mac)}</strong>${_renderTagBadge(h.custom_tag)}
            <div class="sub"><code>${_escapeHtml(h.ipv4 || "—")}</code> • <code>${_escapeHtml(h.mac)}</code></div>
          </div>
          <div style="text-align:right;font-size:12px;">
            ${_renderConnBadge(h)}
            <div>${h.active ? '<span class="pill-ok">● Actif</span>' : '<span style="color:#6e7681">○ Inactif</span>'}</div>
          </div>
        </div>`;
      })
      .join("");
    dd.style.display = "block";

    dd.querySelectorAll(".ac-item").forEach((item) => {
      item.onmousedown = (e) => {
        e.preventDefault();
        this._selectAcItem(box, item);
      };
    });
  }
}

if (!customElements.get("domolink-box-panel")) {
  customElements.define("domolink-box-panel", DomoLinkBoxPanel);
}
