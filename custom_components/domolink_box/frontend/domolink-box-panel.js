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

class DomoLinkBoxPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._boxes = [];
    this._selectedEntryId = "";
    this._activeTab = "overview";
    this._hostSearch = "";
    this._hostFilter = "online";
    this._showRebootConfirm = false;
    this._busy = false;
    this._toast = "";
    this._lastFetch = 0;
    this._pollTimer = null;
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
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) {
      this._fetchSnapshot(true);
    }
  }

  async _fetchSnapshot(force = false) {
    if (!this._hass || !this._hass.callWS) return;
    const now = Date.now();
    if (!force && now - this._lastFetch < 12000) return;
    this._lastFetch = now;
    try {
      const res = await this._hass.callWS({ type: "domolink_box/get_snapshot" });
      this._boxes = (res && Array.isArray(res.boxes)) ? res.boxes : [];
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

  _render() {
    if (!this.shadowRoot) return;
    const box = this._currentBox();
    const op = (box && box.device && box.device.operator) || "freebox";
    const theme = OPERATOR_THEMES[op] || OPERATOR_THEMES.freebox;

    const styles = `
      <style>
        :host {
          display: block;
          min-height: 100vh;
          background: radial-gradient(circle at 15% 0%, ${theme.glow}, transparent 42%), #0d1117;
          color: #e6edf3;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
          --accent: ${theme.accent};
          --accent-glow: ${theme.glow};
        }
        .wrap { max-width: 1240px; margin: 0 auto; padding: 24px 20px 56px; }
        .topbar {
          display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
          gap: 16px; padding: 18px 22px; border-radius: 16px;
          background: rgba(22, 27, 34, 0.78); backdrop-filter: blur(14px);
          border: 1px solid rgba(255, 255, 255, 0.08);
          box-shadow: 0 12px 32px rgba(0, 0, 0, 0.35);
        }
        .brand { display: flex; align-items: center; gap: 14px; }
        .badge-op {
          padding: 5px 11px; border-radius: 999px; font-size: 11px; font-weight: 700;
          letter-spacing: 0.08em; background: var(--accent); color: #fff;
        }
        h1 { margin: 0; font-size: 20px; font-weight: 700; color: #f0f6fc; }
        .sub { font-size: 12px; color: #8b949e; margin-top: 2px; }
        .actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
        select, input[type="search"] {
          background: #0d1117; color: #e6edf3; border: 1px solid rgba(255, 255, 255, 0.14);
          border-radius: 10px; padding: 8px 12px; font-size: 13px; outline: none;
        }
        button {
          cursor: pointer; border: 1px solid rgba(255, 255, 255, 0.12);
          background: rgba(255, 255, 255, 0.06); color: #f0f6fc;
          padding: 8px 14px; border-radius: 10px; font-size: 13px; font-weight: 600;
          transition: all 0.15s ease;
        }
        button:hover:not(:disabled) { border-color: var(--accent); background: rgba(255, 255, 255, 0.11); }
        button:disabled { opacity: 0.5; cursor: wait; }
        button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
        button.danger { background: rgba(239, 68, 68, 0.16); border-color: rgba(239, 68, 68, 0.45); color: #fca5a5; }
        .tabs { display: flex; gap: 8px; margin: 20px 0; flex-wrap: wrap; }
        .tab.active { background: var(--accent); border-color: var(--accent); color: #fff; }
        .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 16px; }
        .card {
          background: rgba(22, 27, 34, 0.75); backdrop-filter: blur(12px);
          border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 16px; padding: 18px 20px;
        }
        .kpi-label { font-size: 12px; color: #8b949e; text-transform: uppercase; letter-spacing: 0.05em; }
        .kpi-val { font-size: 26px; font-weight: 700; margin-top: 6px; color: #f0f6fc; }
        .kpi-meta { font-size: 12px; color: #8b949e; margin-top: 6px; }
        .pill-ok { color: #34d399; font-weight: 600; }
        .pill-ko { color: #f87171; font-weight: 600; }
        table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 12px; }
        th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid rgba(255, 255, 255, 0.06); }
        th { color: #8b949e; font-weight: 600; font-size: 11px; text-transform: uppercase; }
        code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: #93c5fd; }
        .qr-wrap { display: flex; flex-wrap: wrap; gap: 24px; align-items: center; margin-top: 12px; }
        .toast {
          position: fixed; bottom: 24px; right: 24px; z-index: 50;
          background: #161b22; border: 1px solid var(--accent); color: #f0f6fc;
          padding: 12px 18px; border-radius: 12px; box-shadow: 0 10px 28px rgba(0, 0, 0, 0.5);
        }
        .modal-bg {
          position: fixed; inset: 0; background: rgba(0, 0, 0, 0.68);
          display: flex; align-items: center; justify-content: center; z-index: 60;
        }
        .modal {
          background: #161b22; border: 1px solid rgba(255, 255, 255, 0.14);
          border-radius: 16px; padding: 24px; max-width: 420px; width: 90%;
        }
        .section-title { font-size: 14px; font-weight: 700; margin: 18px 0 10px; color: #f0f6fc; }
        .badge-link {
          display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px;
          background: rgba(255, 255, 255, 0.08); color: #93c5fd; margin-left: 6px;
        }
        .remote-pad {
          margin-top: 14px; padding-top: 12px; border-top: 1px solid rgba(255, 255, 255, 0.08);
          display: flex; flex-direction: column; gap: 8px; align-items: center;
        }
        .remote-row { display: flex; gap: 8px; justify-content: center; flex-wrap: wrap; }
        .remote-btn { min-width: 46px; padding: 7px 10px; font-size: 12px; }
      </style>
    `;

    if (!box) {
      this.shadowRoot.innerHTML = `${styles}
        <div class="wrap">
          <div class="card">
            <h1>DomoLink Box</h1>
            <p class="sub">Aucune box configurée ou données en cours de chargement...</p>
          </div>
        </div>`;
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
    const onlineHosts = hosts.filter((h) => h.active).length;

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
      tabContent = `
        <div class="grid">
          <div class="card">
            <div class="kpi-label">Lien Internet (${_escapeHtml((wan.link_type || "WAN").toUpperCase())})</div>
            <div class="kpi-val">${wan.connected ? '<span class="pill-ok">● Connecté</span>' : '<span class="pill-ko">● Hors ligne</span>'}</div>
            <div class="kpi-meta">IPv4 : <code>${_escapeHtml(wan.ipv4_address || "—")}</code></div>
          </div>
          <div class="card">
            <div class="kpi-label">Débit Descendant (DL)</div>
            <div class="kpi-val">↓ ${_escapeHtml(_formatRate(wan.rate_down_kbps))}</div>
            <div class="kpi-meta">${wan.max_down_kbps ? `Capacité max : ${_escapeHtml(_formatRate(wan.max_down_kbps))}` : "Temps réel local"}</div>
          </div>
          <div class="card">
            <div class="kpi-label">Débit Montant (UL)</div>
            <div class="kpi-val">↑ ${_escapeHtml(_formatRate(wan.rate_up_kbps))}</div>
            <div class="kpi-meta">${wan.max_up_kbps ? `Capacité max : ${_escapeHtml(_formatRate(wan.max_up_kbps))}` : "Temps réel local"}</div>
          </div>
          <div class="card">
            <div class="kpi-label">Réseau Local & Système</div>
            <div class="kpi-val">${onlineHosts} <span style="font-size:15px;font-weight:500;color:#8b949e">/ ${hosts.length} appareils</span></div>
            <div class="kpi-meta">Uptime : ${_escapeHtml(_formatUptime(dev.uptime_seconds))}${
              dev.cpu_temp_c !== null && dev.cpu_temp_c !== undefined
                ? ` • Temp : ${_escapeHtml(dev.cpu_temp_c)}°C`
                : ""
            }</div>
          </div>
        </div>
        <div class="card" style="margin-top:16px;display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;">
          <div>
            <strong>Contrôles Rapides</strong>
            <div class="sub">Firmware ${_escapeHtml(dev.firmware_version || "—")} • Série ${_escapeHtml(dev.serial_or_uid || "—")}</div>
          </div>
          <div class="actions">
            ${
              caps.supports_wifi_toggle
                ? `<button id="btn-toggle-wifi" ?disabled="${this._busy}">${
                    wifi.enabled ? "Désactiver Wi-Fi" : "Activer Wi-Fi"
                  }</button>`
                : ""
            }
            ${
              caps.supports_led_toggle
                ? `<button id="btn-toggle-led" ?disabled="${this._busy}">${
                    dev.led_enabled ? "Éteindre LEDs" : "Allumer LEDs"
                  }</button>`
                : ""
            }
            <button class="danger" id="btn-ask-reboot">Redémarrer la Box</button>
          </div>
        </div>
      `;
    } else if (this._activeTab === "hosts") {
      const q = this._hostSearch.trim().toLowerCase();
      const filtered = hosts.filter((h) => {
        if (this._hostFilter === "online" && !h.active) return false;
        if (this._hostFilter === "wifi" && h.connection_type !== "wifi") return false;
        if (this._hostFilter === "ethernet" && h.connection_type !== "ethernet") return false;
        if (!q) return true;
        return (
          String(h.hostname || "").toLowerCase().includes(q) ||
          String(h.ipv4 || "").toLowerCase().includes(q) ||
          String(h.mac || "").toLowerCase().includes(q)
        );
      });
      tabContent = `
        <div class="card">
          <div class="actions" style="justify-content:space-between;margin-bottom:8px;">
            <input type="search" id="inp-host-search" placeholder="Rechercher nom, IP ou MAC..." value="${_escapeHtml(this._hostSearch)}" />
            <div class="actions">
              <button class="flt-btn ${this._hostFilter === "online" ? "primary" : ""}" data-flt="online">En ligne (${onlineHosts})</button>
              <button class="flt-btn ${this._hostFilter === "wifi" ? "primary" : ""}" data-flt="wifi">Wi-Fi</button>
              <button class="flt-btn ${this._hostFilter === "ethernet" ? "primary" : ""}" data-flt="ethernet">Ethernet</button>
              <button class="flt-btn ${this._hostFilter === "all" ? "primary" : ""}" data-flt="all">Tous (${hosts.length})</button>
            </div>
          </div>
          <table>
            <thead>
              <tr><th>Statut</th><th>Appareil</th><th>IPv4</th><th>MAC</th><th>Interface</th></tr>
            </thead>
            <tbody>
              ${
                filtered.length === 0
                  ? '<tr><td colspan="5" style="color:#8b949e;">Aucun appareil correspondant.</td></tr>'
                  : filtered
                      .map(
                        (h) => `<tr>
                          <td>${h.active ? '<span class="pill-ok">● Actif</span>' : '<span style="color:#6e7681">○ Inactif</span>'}</td>
                          <td><strong>${_escapeHtml(h.hostname)}</strong>${h.vendor ? `<div class="sub">${_escapeHtml(h.vendor)}</div>` : ""}</td>
                          <td><code>${_escapeHtml(h.ipv4 || "—")}</code></td>
                          <td><code>${_escapeHtml(h.mac)}</code></td>
                          <td>${_escapeHtml(h.connection_type)}${h.rssi_dbm ? ` (${_escapeHtml(h.rssi_dbm)} dBm)` : ""}</td>
                        </tr>`
                      )
                      .join("")
              }
            </tbody>
          </table>
        </div>
      `;
    } else if (this._activeTab === "wifi") {
      const qrSvg =
        wifi.guest_enabled && wifi.guest_ssid
          ? renderQrSvg(buildWifiQrPayload(wifi.guest_ssid, wifi.guest_key || ""), 180)
          : "";
      tabContent = `
        <div class="grid">
          <div class="card">
            <div class="kpi-label">Wi-Fi Principal</div>
            <div class="kpi-val">${wifi.enabled ? '<span class="pill-ok">Activé</span>' : '<span class="pill-ko">Désactivé</span>'}</div>
            <div class="kpi-meta">SSID : <strong>${_escapeHtml(wifi.ssid_primary || "—")}</strong></div>
            <div class="kpi-meta">Bandes : ${_escapeHtml((wifi.bands_active || []).join(", ") || "—")}</div>
            ${
              caps.supports_wifi_toggle
                ? `<div style="margin-top:14px;"><button class="primary" id="btn-wifi-main">${
                    wifi.enabled ? "Couper le Wi-Fi" : "Allumer le Wi-Fi"
                  }</button></div>`
                : ""
            }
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
                    </div>
                    ${qrSvg ? `<div>${qrSvg}</div>` : ""}
                  </div>`
                : '<div class="kpi-meta">Non exposé par l\'API locale de ce modèle de box.</div>'
            }
          </div>
        </div>
      `;
    } else if (this._activeTab === "calls") {
      tabContent = `
        <div class="card">
          <strong>Journal Téléphonie Fixe</strong>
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
      `;
    } else if (this._activeTab === "equipments") {
      const repHtml = repeaters.length === 0
        ? '<div class="card"><div class="sub">Aucun répéteur Wi-Fi détecté sur le réseau local.</div></div>'
        : `<div class="grid">${repeaters
            .map(
              (r) => `<div class="card">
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
                <div class="kpi-meta">
                  ${r.signal_dbm !== null && r.signal_dbm !== undefined ? `Signal : ${_escapeHtml(r.signal_dbm)} dBm • ` : ""}
                  ${r.connected_clients !== null && r.connected_clients !== undefined ? `Clients : ${_escapeHtml(r.connected_clients)}` : ""}
                </div>
                ${
                  r.can_reboot
                    ? `<div style="margin-top:12px;"><button class="danger btn-reboot-rep" data-rep="${_escapeHtml(r.id)}">Redémarrer le répéteur</button></div>`
                    : ""
                }
              </div>`
            )
            .join("")}</div>`;

      const plHtml = players.length === 0
        ? '<div class="card"><div class="sub">Aucun Player / Décodeur TV détecté sur le réseau local.</div></div>'
        : `<div class="grid">${players
            .map(
              (p) => `<div class="card">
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
    }

    this.shadowRoot.innerHTML = `${styles}
      <div class="wrap">
        <div class="topbar">
          <div class="brand">
            ${renderHardwareSvg("box", dev.operator, dev.model_name, theme.accent, 46)}
            <span class="badge-op">${_escapeHtml(theme.badge)}</span>
            <div>
              <h1>${_escapeHtml(dev.model_name || theme.label)}</h1>
              <div class="sub">DomoLink Box • Supervision 100 % Locale (Zéro Cloud)</div>
            </div>
          </div>
          <div class="actions">
            ${selectorHtml}
            <button id="btn-refresh">↻ Actualiser</button>
          </div>
        </div>

        <div class="tabs">
          <button class="tab ${this._activeTab === "overview" ? "active" : ""}" data-tab="overview">Vue d'ensemble</button>
          <button class="tab ${this._activeTab === "hosts" ? "active" : ""}" data-tab="hosts">Appareils LAN (${onlineHosts})</button>
          <button class="tab ${this._activeTab === "equipments" ? "active" : ""}" data-tab="equipments">Répéteurs & TV (${repeaters.length + players.length})</button>
          <button class="tab ${this._activeTab === "wifi" ? "active" : ""}" data-tab="wifi">Wi-Fi & Invité</button>
          ${
            caps.supports_call_log
              ? `<button class="tab ${this._activeTab === "calls" ? "active" : ""}" data-tab="calls">Téléphonie</button>`
              : ""
          }
        </div>

        ${tabContent}
      </div>

      ${this._toast ? `<div class="toast">${_escapeHtml(this._toast)}</div>` : ""}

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

    sr.querySelectorAll(".tab").forEach((b) => {
      b.onclick = () => {
        this._activeTab = b.dataset.tab;
        this._render();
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
      searchInp.oninput = (e) => {
        this._hostSearch = e.target.value;
        this._render();
        const nextInp = this.shadowRoot.getElementById("inp-host-search");
        if (nextInp) {
          nextInp.focus();
          nextInp.setSelectionRange(this._hostSearch.length, this._hostSearch.length);
        }
      };
    }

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
      btn.onclick = () =>
        this._callAdminWs(
          {
            type: "domolink_box/reboot_repeater",
            entry_id: box.entry_id,
            repeater_id: btn.dataset.rep,
          },
          "Redémarrage du répéteur demandé"
        );
    });
  }
}

if (!customElements.get("domolink-box-panel")) {
  customElements.define("domolink-box-panel", DomoLinkBoxPanel);
}
