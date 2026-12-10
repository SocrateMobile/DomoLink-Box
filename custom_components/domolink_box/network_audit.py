"""Pure network health audit and scoring for DomoLink Box."""
from __future__ import annotations

from .models import BoxSnapshot, NetworkAuditIssue


def compute_network_audit(snap: BoxSnapshot) -> tuple[int, list[NetworkAuditIssue]]:
    """Compute a 0-100 network health score and actionable findings."""
    score = 100
    issues: list[NetworkAuditIssue] = []

    for rep in snap.repeaters:
        if not rep.online:
            score -= 15
            issues.append(
                NetworkAuditIssue(
                    category="offline_repeater",
                    severity="warning",
                    title=f"Répéteur hors ligne : {rep.name}",
                    detail="Le nœud maillé ne répond plus sur le réseau local.",
                    recommendation="Vérifier l'alimentation du répéteur ou sa portée avec la box.",
                    target_mac=rep.mac,
                    target_name=rep.name,
                )
            )

    if snap.device.cpu_temp_c is not None and snap.device.cpu_temp_c >= 78.0:
        score -= 10
        issues.append(
            NetworkAuditIssue(
                category="high_temp",
                severity="warning",
                title=f"Température élevée : {snap.device.cpu_temp_c}°C",
                detail="La box fonctionne proche de son seuil thermique.",
                recommendation="Vérifier l'aération autour de la box et dépoussiérer les grilles.",
                target_name=snap.device.model_name,
            )
        )

    weak_wifi_penalty = 0
    slow_eth_penalty = 0
    unknown_penalty = 0

    for h in snap.hosts:
        if h.is_new_unknown:
            if unknown_penalty < 15:
                score -= 5
                unknown_penalty += 5
            issues.append(
                NetworkAuditIssue(
                    category="unknown_device",
                    severity="warning",
                    title=f"Nouvel appareil détecté : {h.hostname}",
                    detail=f"MAC {h.mac} ({h.ipv4 or 'IP inconnue'})",
                    recommendation="Vérifier cet équipement et l'approuver s'il est légitime.",
                    target_mac=h.mac,
                    target_name=h.hostname,
                )
            )

        if not h.active:
            continue

        if h.connection_type == "wifi" and h.rssi_dbm is not None and h.rssi_dbm < -78:
            if weak_wifi_penalty < 20:
                score -= 4
                weak_wifi_penalty += 4
            issues.append(
                NetworkAuditIssue(
                    category="weak_wifi",
                    severity="info",
                    title=f"Signal Wi-Fi faible : {h.hostname} ({h.rssi_dbm} dBm)",
                    detail=f"Rattaché à {h.parent_node_name or snap.device.model_name}",
                    recommendation="Rapprocher un répéteur Wi-Fi ou privilégier la bande 2.4 GHz.",
                    target_mac=h.mac,
                    target_name=h.hostname,
                )
            )

        if h.connection_type == "ethernet" and h.link_speed_mbps == 100:
            if slow_eth_penalty < 15:
                score -= 3
                slow_eth_penalty += 3
            issues.append(
                NetworkAuditIssue(
                    category="slow_ethernet",
                    severity="info",
                    title=f"Lien Ethernet limité à 100 Mb/s : {h.hostname}",
                    detail="Négociation Fast Ethernet détectée sur un lien filaire.",
                    recommendation="Vérifier le câble RJ45 (Cat5e/Cat6) ou le port du switch.",
                    target_mac=h.mac,
                    target_name=h.hostname,
                )
            )

    return max(0, min(100, score)), issues
