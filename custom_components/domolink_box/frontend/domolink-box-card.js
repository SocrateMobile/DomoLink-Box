/**
 * DomoLink Box — Custom Lovelace Card
 * Uses exclusively the non-sensitive `domolink_box/get_card_data` WebSocket command.
 */
(function () {
  "use strict";

  const ACCENTS = {
    freebox: "#ef4444",
    livebox: "#f97316",
    bbox: "#06b6d4",
    sfr: "#e11d48",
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

  function _fmtRate(kbps) {
    const n = Number(kbps) || 0;
    if (n >= 1000000) return `${(n / 1000000).toFixed(2)} Gb/s`;
    if (n >= 1000) return `${(n / 1000).toFixed(1)} Mb/s`;
    return `${n.toFixed(0)} kb/s`;
  }

  class DomoLinkBoxCard extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this._config = {};
      this._hass = null;
      this._box = null;
      this._lastFetch = 0;
    }

    setConfig(config) {
      this._config = config || {};
      this._render();
    }

    set hass(hass) {
      this._hass = hass;
      const now = Date.now();
      if (hass && hass.callWS && now - this._lastFetch > 20000) {
        this._lastFetch = now;
        const payload = { type: "domolink_box/get_card_data" };
        if (this._config.entry_id) payload.entry_id = this._config.entry_id;
        hass
          .callWS(payload)
          .then((res) => {
            const list = (res && res.boxes) || [];
            this._box = list[0] || null;
            this._render();
          })
          .catch(() => {});
      }
    }

    getCardSize() {
      return 3;
    }

    static getStubConfig() {
      return { title: "DomoLink Box" };
    }

    _render() {
      if (!this.shadowRoot) return;
      const b = this._box;
      const accent = (b && ACCENTS[b.operator]) || "#3b82f6";

      if (!b) {
        this.shadowRoot.innerHTML = `
          <ha-card style="padding:16px;background:#0d1117;color:#e6edf3;border-radius:16px;">
            <div style="font-weight:700;">${_escapeHtml(this._config.title || "DomoLink Box")}</div>
            <div style="font-size:12px;color:#8b949e;margin-top:4px;">Chargement des mesures locales...</div>
          </ha-card>`;
        return;
      }

      const wan = b.wan || {};
      const wifi = b.wifi || {};
      const counts = b.counts || {};

      this.shadowRoot.innerHTML = `
        <style>
          ha-card {
            background: #0d1117;
            color: #e6edf3;
            border-radius: 16px;
            padding: 16px 18px;
            border: 1px solid rgba(255, 255, 255, 0.08);
          }
          .hdr { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
          .title { font-size: 16px; font-weight: 700; color: #f0f6fc; }
          .sub { font-size: 11px; color: #8b949e; }
          .dot {
            padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
            background: ${wan.connected ? "rgba(16, 185, 129, 0.18)" : "rgba(239, 68, 68, 0.18)"};
            color: ${wan.connected ? "#34d399" : "#f87171"};
          }
          .rates { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
          .tile {
            background: rgba(22, 27, 34, 0.85);
            border-left: 3px solid ${accent};
            border-radius: 10px;
            padding: 10px 12px;
          }
          .lbl { font-size: 11px; color: #8b949e; }
          .val { font-size: 18px; font-weight: 700; margin-top: 2px; }
          .ftr {
            display: flex; justify-content: space-between; margin-top: 12px;
            padding-top: 10px; border-top: 1px solid rgba(255, 255, 255, 0.06);
            font-size: 12px; color: #8b949e;
          }
        </style>
        <ha-card>
          <div class="hdr">
            <div>
              <div class="title">${_escapeHtml(this._config.title || b.model_name)}</div>
              <div class="sub">${_escapeHtml((wan.link_type || "WAN").toUpperCase())} • Firmware ${_escapeHtml(b.firmware_version || "—")}</div>
            </div>
            <span class="dot">${wan.connected ? "EN LIGNE" : "HORS LIGNE"}</span>
          </div>
          <div class="rates">
            <div class="tile">
              <div class="lbl">Descendant</div>
              <div class="val">↓ ${_escapeHtml(_fmtRate(wan.rate_down_kbps))}</div>
            </div>
            <div class="tile">
              <div class="lbl">Montant</div>
              <div class="val">↑ ${_escapeHtml(_fmtRate(wan.rate_up_kbps))}</div>
            </div>
          </div>
          <div class="ftr">
            <span>Appareils : <strong style="color:#e6edf3">${_escapeHtml(counts.hosts_online || 0)}</strong></span>
            ${
              (counts.repeaters_total || 0) > 0
                ? `<span>Répéteurs : <strong style="color:#e6edf3">${_escapeHtml(counts.repeaters_online || 0)}/${_escapeHtml(counts.repeaters_total)}</strong></span>`
                : ""
            }
            ${
              (counts.players_total || 0) > 0
                ? `<span>TV : <strong style="color:#e6edf3">${_escapeHtml(counts.players_online || 0)}/${_escapeHtml(counts.players_total)}</strong></span>`
                : ""
            }
            <span>Wi-Fi : <strong style="color:${wifi.enabled ? "#34d399" : "#f87171"}">${wifi.enabled ? "ON" : "OFF"}</strong></span>
            ${
              b.cpu_temp_c !== null && b.cpu_temp_c !== undefined
                ? `<span>${_escapeHtml(b.cpu_temp_c)}°C</span>`
                : ""
            }
          </div>
        </ha-card>
      `;
    }
  }

  if (!customElements.get("domolink-box-card")) {
    customElements.define("domolink-box-card", DomoLinkBoxCard);
  }

  window.customCards = window.customCards || [];
  if (!window.customCards.some((c) => c.type === "domolink-box-card")) {
    window.customCards.push({
      type: "domolink-box-card",
      name: "DomoLink Box Card",
      description: "Supervision locale Freebox, Livebox, Bbox et SFR Box",
    });
  }
})();
