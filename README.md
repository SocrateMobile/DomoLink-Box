# DomoLink Box — Intégration Unifiée Box Opérateurs (Home Assistant)

Intégration **100 % locale (`local_polling`, zéro Cloud)** unifiant la supervision et le pilotage des **4 grandes box Internet françaises** dans Home Assistant :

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

## Licence

MIT — © SocrateMobile
