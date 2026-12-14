/**
 * Local SVG hardware illustrations for ISP boxes, Wi-Fi repeaters, and TV players.
 * Zero external CDN dependencies. Returns self-contained inline SVG markup.
 */

export function renderHardwareSvg(kind, operator, modelName = "", accent = "#38bdf8", size = 48) {
  const op = String(operator || "").toLowerCase();
  const model = String(modelName || "").toLowerCase();
  const c = accent || "#38bdf8";

  if (kind === "repeater") {
    if (op === "freebox") {
      // Freebox Pop / Wi-Fi Repeater compact disc
      return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <ellipse cx="32" cy="40" rx="22" ry="11" fill="#1b222c" stroke="rgba(255,255,255,0.16)" stroke-width="1.5"/>
        <ellipse cx="32" cy="34" rx="22" ry="11" fill="#242c38" stroke="rgba(255,255,255,0.22)" stroke-width="1.5"/>
        <circle cx="32" cy="34" r="5" fill="${c}" opacity="0.9"/>
        <path d="M22 20C27.5 15.5 36.5 15.5 42 20" stroke="${c}" stroke-width="2" stroke-linecap="round"/>
        <path d="M26 24C29.3 21.3 34.7 21.3 38 24" stroke="${c}" stroke-width="2" stroke-linecap="round"/>
      </svg>`;
    }
    if (op === "livebox") {
      // Orange Wi-Fi 6 vertical rounded tower
      return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <rect x="20" y="14" width="24" height="38" rx="10" fill="#e6edf3" stroke="rgba(255,255,255,0.35)" stroke-width="1.5"/>
        <rect x="23" y="18" width="18" height="30" rx="7" fill="#161b22"/>
        <circle cx="32" cy="33" r="3" fill="${c}"/>
        <path d="M25 25C28.8 22 35.2 22 39 25" stroke="${c}" stroke-width="1.8" stroke-linecap="round"/>
      </svg>`;
    }
    // Bbox / SFR / generic sleek vertical repeater
    return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="19" y="14" width="26" height="38" rx="7" fill="#1b222c" stroke="rgba(255,255,255,0.2)" stroke-width="1.5"/>
      <rect x="25" y="45" width="14" height="2.5" rx="1.25" fill="${c}"/>
      <path d="M23 26C28 22 36 22 41 26" stroke="${c}" stroke-width="2" stroke-linecap="round"/>
      <path d="M27 31C30 28.5 34 28.5 37 31" stroke="${c}" stroke-width="2" stroke-linecap="round"/>
      <circle cx="32" cy="36" r="2" fill="${c}"/>
    </svg>`;
  }

  if (kind === "player") {
    if (op === "freebox" && model.includes("devialet")) {
      // Freebox Delta / Devialet triangular acoustic player
      return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <path d="M32 12L54 48H10L32 12Z" fill="#1b222c" stroke="rgba(255,255,255,0.22)" stroke-width="1.5" stroke-linejoin="round"/>
        <circle cx="32" cy="36" r="7" fill="#0d1117" stroke="${c}" stroke-width="2"/>
        <circle cx="32" cy="36" r="2.5" fill="${c}"/>
      </svg>`;
    }
    if (op === "freebox" && model.includes("pop")) {
      // Freebox Player Pop round puck
      return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <ellipse cx="32" cy="40" rx="20" ry="9" fill="#161b22" stroke="rgba(255,255,255,0.18)" stroke-width="1.5"/>
        <ellipse cx="32" cy="33" rx="20" ry="9" fill="#242c38" stroke="rgba(255,255,255,0.24)" stroke-width="1.5"/>
        <rect x="29" y="39" width="6" height="2" rx="1" fill="${c}"/>
      </svg>`;
    }
    // Set-top box TV (Freebox Révolution, Orange UHD/TV6, Bbox 4K, SFR STB7/STB8)
    return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="10" y="14" width="44" height="26" rx="4" fill="#0d1117" stroke="rgba(255,255,255,0.22)" stroke-width="1.5"/>
      <polygon points="28,22 28,32 38,27" fill="${c}" opacity="0.9"/>
      <rect x="14" y="45" width="36" height="8" rx="2.5" fill="#1b222c" stroke="rgba(255,255,255,0.2)" stroke-width="1.4"/>
      <circle cx="20" cy="49" r="1.5" fill="${c}"/>
      <rect x="38" y="48.2" width="8" height="1.6" rx="0.8" fill="rgba(255,255,255,0.45)"/>
    </svg>`;
  }

  // kind === "box" (ISP Main Routers)
  if (op === "freebox") {
    if (model.includes("pop") || model.includes("fbxgw7")) {
      return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <ellipse cx="32" cy="41" rx="22" ry="10" fill="#161b22" stroke="rgba(255,255,255,0.2)" stroke-width="1.5"/>
        <ellipse cx="32" cy="34" rx="22" ry="10" fill="#242c38" stroke="rgba(255,255,255,0.26)" stroke-width="1.5"/>
        <ellipse cx="32" cy="34" rx="11" ry="4.5" stroke="${c}" stroke-width="1.8"/>
      </svg>`;
    }
    if (model.includes("delta") || model.includes("fbxgw8")) {
      return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <path d="M12 44L32 16L52 44L44 48H20L12 44Z" fill="#1b222c" stroke="rgba(255,255,255,0.22)" stroke-width="1.5" stroke-linejoin="round"/>
        <line x1="20" y1="45" x2="44" y2="45" stroke="${c}" stroke-width="2.5" stroke-linecap="round"/>
      </svg>`;
    }
    // Freebox Ultra / Révolution / Mini 4K
    return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="8" y="24" width="48" height="18" rx="4" fill="#1b222c" stroke="rgba(255,255,255,0.24)" stroke-width="1.5"/>
      <rect x="14" y="31" width="16" height="4" rx="1.5" fill="#0d1117"/>
      <rect x="16" y="32.2" width="8" height="1.6" rx="0.8" fill="${c}"/>
      <circle cx="48" cy="33" r="2.2" fill="${c}"/>
      <line x1="12" y1="24" x2="52" y2="24" stroke="${c}" stroke-width="1.5" opacity="0.7"/>
    </svg>`;
  }

  if (op === "livebox") {
    if (model.includes("6") || model.includes("7")) {
      // Livebox 6 / 7 vertical rounded tower
      return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <rect x="18" y="10" width="28" height="44" rx="8" fill="#1b222c" stroke="rgba(255,255,255,0.25)" stroke-width="1.5"/>
        <rect x="23" y="18" width="18" height="14" rx="3" fill="#0d1117" stroke="${c}" stroke-width="1.3"/>
        <circle cx="32" cy="25" r="2.5" fill="${c}"/>
        <rect x="24" y="44" width="16" height="2.5" rx="1.25" fill="${c}"/>
      </svg>`;
    }
    // Livebox 4 / 5 compact square
    return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="10" y="23" width="44" height="20" rx="4" fill="#161b22" stroke="rgba(255,255,255,0.22)" stroke-width="1.5"/>
      <rect x="14" y="31" width="14" height="4" rx="1.5" fill="${c}"/>
      <circle cx="46" cy="33" r="2" fill="#34d399"/>
    </svg>`;
  }

  if (op === "bbox") {
    if (model.includes("ultym") || model.includes("wifi 6") || model.includes("wifi 7")) {
      // Bbox Ultym vertical tower with circular front display
      return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <rect x="19" y="10" width="26" height="44" rx="6" fill="#161b22" stroke="rgba(255,255,255,0.24)" stroke-width="1.5"/>
        <circle cx="32" cy="26" r="7" fill="#0d1117" stroke="${c}" stroke-width="1.8"/>
        <circle cx="32" cy="26" r="2.2" fill="${c}"/>
        <rect x="26" y="45" width="12" height="2" rx="1" fill="${c}"/>
      </svg>`;
    }
    return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="9" y="24" width="46" height="18" rx="4" fill="#161b22" stroke="rgba(255,255,255,0.24)" stroke-width="1.5"/>
      <circle cx="20" cy="33" r="2.2" fill="${c}"/>
      <circle cx="28" cy="33" r="2.2" fill="#34d399"/>
      <rect x="38" y="31.5" width="11" height="3" rx="1.5" fill="${c}" opacity="0.8"/>
    </svg>`;
  }

  if (op === "nokia_fastmile" || op === "zte_lte" || op === "huawei_lte") {
    // Vertical 5G CPE tower
    return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="20" y="9" width="24" height="46" rx="9" fill="#1b222c" stroke="rgba(255,255,255,0.25)" stroke-width="1.5"/>
      <rect x="25" y="15" width="14" height="22" rx="4" fill="#0d1117" stroke="rgba(255,255,255,0.12)" stroke-width="1.2"/>
      <circle cx="32" cy="24" r="2.5" fill="${c}"/>
      <path d="M27.5 19.5C30 17.5 34 17.5 36.5 19.5" stroke="${c}" stroke-width="1.6" stroke-linecap="round"/>
      <rect x="26" y="45" width="12" height="2.4" rx="1.2" fill="${c}"/>
      <circle cx="32" cy="51" r="1.4" fill="#34d399"/>
    </svg>`;
  }

  if (op === "teltonika" || op === "glinet" || op === "mikrotik" || op === "tplink_lte") {
    // Dual-antenna industrial / travel 4G/5G router
    return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="14" y="10" width="4" height="20" rx="2" fill="#242c38" stroke="rgba(255,255,255,0.24)" stroke-width="1.3"/>
      <rect x="46" y="10" width="4" height="20" rx="2" fill="#242c38" stroke="rgba(255,255,255,0.24)" stroke-width="1.3"/>
      <rect x="9" y="28" width="46" height="20" rx="4" fill="#161b22" stroke="rgba(255,255,255,0.26)" stroke-width="1.5"/>
      <rect x="14" y="34" width="18" height="3.5" rx="1.5" fill="${c}"/>
      <circle cx="40" cy="36" r="2" fill="#34d399"/>
      <circle cx="47" cy="36" r="2" fill="${c}"/>
      <rect x="14" y="42" width="36" height="2" rx="1" fill="rgba(255,255,255,0.14)"/>
    </svg>`;
  }

  if (op === "netgear_lte" || op === "alcatel_tcl") {
    // Compact mobile 4G/5G hotspot
    return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="12" y="18" width="40" height="28" rx="7" fill="#1b222c" stroke="rgba(255,255,255,0.26)" stroke-width="1.5"/>
      <rect x="18" y="23" width="22" height="18" rx="3" fill="#0d1117" stroke="${c}" stroke-width="1.2"/>
      <rect x="22" y="34" width="2.5" height="4" rx="1" fill="${c}"/>
      <rect x="26.5" y="31" width="2.5" height="7" rx="1" fill="${c}"/>
      <rect x="31" y="28" width="2.5" height="10" rx="1" fill="${c}"/>
      <circle cx="46" cy="32" r="2.2" fill="#34d399"/>
    </svg>`;
  }

  // SFR Box (NB6 / Box 7 / Box 8)
  return `<svg width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <path d="M10 26H54L50 42H14L10 26Z" fill="#1b222c" stroke="rgba(255,255,255,0.24)" stroke-width="1.5" stroke-linejoin="round"/>
    <rect x="18" y="33" width="28" height="2.6" rx="1.3" fill="${c}"/>
    <circle cx="48" cy="30" r="1.8" fill="#34d399"/>
  </svg>`;
}
