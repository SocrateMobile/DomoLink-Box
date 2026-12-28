# DomoLink Box — Intégration Unifiée Box Opérateurs (Home Assistant)

Intégration **100 % locale (`local_polling`)** pour la supervision et le pilotage des **box Internet & routeurs** dans Home Assistant (aucun compte Cloud opérateur requis).

> **Note sur les sondes Internet optionnelles** : la supervision et le pilotage de votre box/routeur fonctionnent entièrement sur votre réseau local. Les outils réseau optionnels (Speedtest via Ookla / Cloudflare, sondes Ping / DNS publiques et vérification de mises à jour GitHub) contactent des serveurs publics sur Internet avec vérification TLS/SSL active.

- **Freebox** (Pop, Delta, Ultra, Révolution, Mini 4K — API locale Freebox OS)
- **Orange Livebox** (Livebox 4, 5, 6, 7 — API locale JSON-RPC SoftAtHome `/ws`)
- **Bouygues Bbox** (Must, Ultym, Wi-Fi 6 / 6E / 7 — API locale REST `/api/v1`)
- **SFR Box** (NB6, NB6VAC, Box 7, Box 8 Fibre/xDSL — API locale XML `/api/1.0`)

> **Note de compatibilité SFR** : les box SFR Fibre FTTH & ADSL/VDSL (familles NB6 / NB8) exposent l'API XML locale `/api/1.0/`. Les anciens modems câble coaxial THD (ex-Numericable LaBox) utilisent un firmware distinct non couvert par cette API.

---

## Fonctionnalités Clés

- **Auto-détection à l'installation** : sonde automatiquement le réseau local en moins de 2,5 s pour identifier votre opérateur et votre modèle de box (avec repli manuel si votre box est sur un sous-réseau ou une IP personnalisée).
- **Panneau latéral DomoLink (Admin)** :
  - Thème Glassmorphism sombre dynamique aux couleurs de l'opérateur détecté.
  - Débits temps réel Descendant / Montant, statut Fibre / xDSL, uptime et température.
  - Table des appareils LAN connectés (recherche instantanée, filtres Wi-Fi / Ethernet / En ligne).
  - Contrôle Wi-Fi principal, Wi-Fi invité et **QR Code Wi-Fi invité généré localement** (aucun appel CDN externe).
  - Journal d'appels téléphonie fixe & redémarrage sécurisé avec confirmation.
- **Carte Lovelace `custom:domolink-box-card`** : vue synthétique sécurisée (utilise un flux dédié sans exposition d'IP WAN, de clés Wi-Fi, d'adresses MAC ni de numéros d'appels).
- **Suivi de présence LAN (`device_tracker`) opt-in** : désactivé par défaut pour ne jamais polluer Home Assistant ; choisissez à la carte les appareils à suivre dans les *Options*.

---

## Matrice des Fonctionnalités par Opérateur

| Fonctionnalité | Freebox | Orange Livebox | Bouygues Bbox | SFR Box (NB6/NB8) |
| :--- | :---: | :---: | :---: | :---: |
| Auto-détection LAN | Oui | Oui | Oui | Oui |
| État WAN & Débits DL/UL | Oui | Oui | Oui | Oui |
| Appareils LAN & `device_tracker` | Oui | Oui | Oui | Oui |
| Bascule Wi-Fi Principal | Oui | Oui | Oui | Oui |
| Wi-Fi Invité & QR Code Local | Oui | Oui | Oui | — |
| Voyants LED Façade ON/OFF | — | — | Oui | — |
| Température Interne | Oui | — | Oui | Oui |
| Journal Téléphonie Fixe | Oui | Oui | Oui | Oui |
| Redémarrage à distance | Oui | Oui | Oui | Oui |

---

## Installation (HACS)

1. Ouvrez **HACS > Intégrations > Dépôts personnalisés** (ou recherchez directement **DomoLink Box** une fois référencé).
2. Ajoutez `https://github.com/SocrateMobile/DomoLink-Box` (catégorie **Intégration**), téléchargez et redémarrez Home Assistant.
3. Allez dans **Paramètres > Appareils et services > Ajouter une intégration > DomoLink Box** :
   - **Freebox** : validez l'autorisation sur l'écran LCD de la Freebox (flèche **OUI**).
   - **Livebox / Bbox / SFR Box** : saisissez le mot de passe d'administration local de votre box.

## Carte Lovelace

```yaml
type: custom:domolink-box-card
title: Ma Box Internet
```

---

## Dépannage / Utilisation derrière un routeur tiers (UniFi, pfSense, etc.)

### Pourquoi les noms locaux échouent (`mabbox.bytel.fr`, `mafreebox.freebox.fr`, `livebox.home`) ?

Les box opérateurs utilisent des noms de domaine locaux (`mabbox.bytel.fr`, `mafreebox.freebox.fr`, `livebox.home`) qui ne sont résolus **que par le serveur DNS intégré de la box**.

Lorsque Home Assistant est placé derrière un routeur tiers (**UniFi, pfSense, OPNsense, MikroTik, AdGuard Home, Pi-hole**) ou utilise des serveurs DNS publics (`1.1.1.1`, `8.8.8.8`), la résolution de ces noms locaux échoue (`dns_resolution_failed` / `socket.gaierror`).
De plus, certaines box — notamment les **Bbox Bouygues** — renvoient une redirection `302` vers `https://mabbox.bytel.fr:443/...` même lorsque vous saisissez leur adresse IP locale (`192.168.1.254`).

### Solutions recommandées

1. **Ajouter le DNS de la box dans Home Assistant OS (via CLI / Terminal SSH)** :
   ```bash
   ha dns options --servers dns://192.168.1.254
   ```
   *(Adaptez l'adresse IP selon votre box : `192.168.1.254` pour Bbox / Freebox, `192.168.1.1` pour Livebox / SFR Box, ou `192.168.0.254` / `192.168.0.1` selon votre sous-réseau.)*

2. **Configurer une redirection DNS locale (Split DNS / Host override)** sur votre routeur tiers, Pi-hole ou AdGuard Home :
   - **Bbox** : faire pointer `mabbox.bytel.fr` vers l'IP locale de la Bbox (ex. `192.168.1.254`).
   - **Freebox** : faire pointer `mafreebox.freebox.fr` vers l'IP locale de la Freebox (ex. `192.168.1.254` ou `192.168.0.254`).
   - **Livebox** : faire pointer `livebox.home` vers l'IP locale de la Livebox (ex. `192.168.1.1`).

3. **Certificats SSL auto-signés (HTTPS port 443)** :
   - DomoLink Box désactive automatiquement la vérification stricte des certificats SSL locaux pour tolérer les certificats auto-signés des box (Bbox HTTPS, Livebox récentes, SFR Box 8, Freebox HTTPS). Si vous obtenez une erreur `ssl_error`, vérifiez que le port (`443` en HTTPS, `80` en HTTP) correspond au protocole sélectionné.

## 🙏 Remerciements & Contributeurs Communauté

Un grand merci aux membres de la communauté **HACF** et **GitHub** qui contribuent à améliorer DomoLink Box grâce à leurs tests, captures et rapports détaillés :

- **@bernardducommun** *(HACF)* — Rapport comparatif détaillé sur Freebox Pop (correction de la concurrence HTTP, retry automatique, tolérance aux erreurs transitoires, noms personnalisés des répéteurs et avertissements de dépréciation HA 2027).
- **@Claude69** *(HACF)* — Remontée sur les débits Orange Livebox Fibre (FTTH) et calcul temps réel par compteurs d'octets.
- **@Lbz** *(HACF)* — Rétro-ingénierie complète de l'API JSON `/gwapi/` de la SFR Box 10+ (`BOX10H-SER-r0`) : login `/gwapi/auth/login`, Wi-Fi 7 tri-bande & Invité, appareils connectés, ports Ethernet 10G, optique ONT, DHCP statique et téléphonie.

## Licence

MIT — © SocrateMobile
