"""Carte « custom:code-pin-comptes-card » 1.5.1 : créer le compte UniFi depuis le tableau Admin (Chromium, hass simulé).

Vérifie à 390, 800 et 1300 px : champs « Adresse e-mail de <prénom> » et « Nom de famille » (prénom seul), frappe
touche par touche, bouton actif seulement pour une adresse valide, saisie gardée quand le capteur change pendant la
frappe (et après), confirmation avec l'adresse, double clic = un seul envoi, refus affiché avec la saisie gardée puis
correction, aucune action à l'affichage, adresse déjà réglée = bouton direct de la 1.5.0, pas de débordement.
Usage : python tests/card_creer_test.py
"""
import asyncio
import os
import sys
from pathlib import Path

from playwright.async_api import async_playwright

CARD = Path(__file__).resolve().parent.parent / "custom_components/code_pin/frontend/code-pin-card.js"
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append(bool(cond))
    print(("✅ " if cond else "❌ ") + name + (f" — {detail}" if detail and not cond else ""), flush=True)
    return bool(cond)


PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body style="font-family:sans-serif;margin:0">
<script>
window.appels = [];
window.reponses = [];
const base = (n) => ({ lieu: "Portail", console: "joignable", objets_ha: [], comptes_lus: "2026-12-07T08:00:00+01:00",
  personnes: {}, n, a_relier: [
    { cle: "val", nom: "Val", etat: "a_faire", message: "", adresse_reglee: false, creation: false, compte_cree: false, candidats: [] },
    { cle: "noe", nom: "Noé Martin", etat: "a_faire", message: "", adresse_reglee: false, creation: false, compte_cree: false, candidats: [] },
    { cle: "lou", nom: "Lou", etat: "a_faire", message: "", adresse_reglee: true, creation: false, compte_cree: false, candidats: [] }] });
window.mk = (admin, a) => ({ user: { id: "u1", is_admin: admin },
  states: { "sensor.codes_d_acces_clavier_portail": { entity_id: "sensor.codes_d_acces_clavier_portail", state: "ok", attributes: a } },
  callService: async (d, s, data) => { window.appels.push(["service", d, s, data]); return {}; },
  callWS: async (msg) => { window.appels.push(["ws", msg]); await new Promise((r) => setTimeout(r, 150));
    return window.reponses.shift() || { ok: true, personne: msg.personne }; } });
window.base = base;
window.hass = window.mk(true, base(0));
</script>
<script type="module" src="/card.js"></script>
<div id="box" style="max-width:WIDTHpx"></div>
<script type="module">
await customElements.whenDefined("code-pin-comptes-card");
const c = document.createElement("code-pin-comptes-card");
c.setConfig({});
document.getElementById("box").appendChild(c);
c.hass = window.hass;
window.card = c;
</script></body></html>"""

EMAIL_VAL = '[data-champ="email"][data-personne="val"]'
NOM_VAL = '[data-champ="nom"][data-personne="val"]'
BTN_VAL = 'button[data-creer="val"]'


async def run(width):
    errors = []
    tag = f"[{width}px]"
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = await b.new_page(viewport={"width": width, "height": 1000}, locale="fr-FR")
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.route("**/card.js", lambda r: r.fulfill(path=str(CARD), content_type="application/javascript"))
        await page.route("**/index.html", lambda r: r.fulfill(body=PAGE.replace("WIDTH", str(width)),
                                                              content_type="text/html; charset=utf-8"))
        await page.goto("http://test.local/index.html")
        await page.wait_for_function("() => window.card && window.card.shadowRoot.querySelector('.form')", timeout=10000)
        card = page.locator("code-pin-comptes-card")
        txt = await page.evaluate("() => window.card.shadowRoot.textContent")
        check(f"{tag} champ « Adresse e-mail de Val »", "Adresse e-mail de Val" in txt)
        check(f"{tag} « Nom de famille » pour Val (prénom seul)", await card.locator(NOM_VAL).count() == 1)
        check(f"{tag} pas de « Nom de famille » pour Noé Martin",
              await card.locator('[data-champ="nom"][data-personne="noe"]').count() == 0)
        check(f"{tag} Lou (adresse réglée) : bouton direct « Créer son compte »",
              await card.locator('button[data-relier="__creer__"][data-personne="lou"]').count() == 1
              and await card.locator('[data-champ="email"][data-personne="lou"]').count() == 0)
        check(f"{tag} champ adresse vide, de type email",
              await card.locator(EMAIL_VAL).input_value() == ""
              and await card.locator(EMAIL_VAL).get_attribute("type") == "email")
        check(f"{tag} bouton inactif sans adresse", await card.locator(BTN_VAL).is_disabled())
        # frappe touche par touche ; le capteur change pendant la frappe
        await card.locator(EMAIL_VAL).click()
        await page.keyboard.type("val@exemple", delay=15)
        check(f"{tag} adresse incomplète : bouton inactif + aide", await card.locator(BTN_VAL).is_disabled()
              and await card.locator('[data-aide="val"]').is_visible())
        await page.evaluate("() => { window.card.hass = window.mk(true, window.base(1)); }")
        await page.keyboard.type(".invalid", delay=15)
        await page.evaluate("() => { window.card.hass = window.mk(true, window.base(2)); }")
        check(f"{tag} saisie et focus gardés malgré deux nouveaux états du capteur",
              await card.locator(EMAIL_VAL).input_value() == "val@exemple.invalid"
              and await page.evaluate("() => window.card.shadowRoot.activeElement?.dataset?.champ") == "email")
        check(f"{tag} adresse valide sans nom de famille (prénom seul) : bouton encore inactif, aide cachée",
              await card.locator(BTN_VAL).is_disabled() and not await card.locator('[data-aide="val"]').is_visible())
        await card.locator(NOM_VAL).click()
        await page.keyboard.type("Dupont", delay=15)
        check(f"{tag} nom de famille tapé : bouton actif", await card.locator(BTN_VAL).is_enabled())
        lab = await card.locator('label[for="cp-val-n"]').inner_text()
        check(f"{tag} libellé « Nom de famille de Val (demandé par UniFi) », plus de « · »",
              "Nom de famille de Val" in lab and "demandé par UniFi" in lab and "·" not in lab, lab)
        await card.locator("div.titre").click()                      # quitte la case : le redessin en attente a lieu
        await page.wait_for_timeout(50)
        check(f"{tag} saisie gardée après le redessin", await card.locator(EMAIL_VAL).input_value() == "val@exemple.invalid"
              and await card.locator(NOM_VAL).input_value() == "Dupont")
        await page.evaluate("() => { window.card.hass = window.mk(true, window.base(3)); }")
        check(f"{tag} saisie gardée après un nouvel état (hors saisie)",
              await card.locator(EMAIL_VAL).input_value() == "val@exemple.invalid")
        check(f"{tag} aucune action à l'affichage ni à la frappe", await page.evaluate("() => window.appels.length") == 0)
        # confirmation, puis refus (adresse déjà prise) avec double clic
        await card.locator(BTN_VAL).click()
        conf = await card.locator(".conf").inner_text()
        check(f"{tag} confirmation avec l'adresse",
              "Créer le compte UniFi de Val Dupont avec val@exemple.invalid ? Une invitation lui sera envoyée." in conf, conf)
        check(f"{tag} rien envoyé avant « Oui »", await page.evaluate("() => window.appels.length") == 0)
        await page.evaluate("() => window.reponses.push({ ok: false, erreur: 'email_pris', message: "
                            "'Cette adresse est déjà celle du compte UniFi « Valérie » : le relier plutôt.' })")
        await card.locator('[data-k="oui"]').dblclick()
        await page.wait_for_function("() => window.card.shadowRoot.querySelector('.msg.err')", timeout=5000)
        appels = await page.evaluate("() => window.appels")
        check(f"{tag} double clic : un seul envoi, commande WebSocket (pas d'action)",
              appels == [["ws", {"type": "code_pin/creer_compte", "personne": "val", "email": "val@exemple.invalid",
                                 "nom": "Dupont"}]], appels)
        msg = await card.locator(".msg").inner_text()
        check(f"{tag} refus affiché en clair", "déjà celle du compte UniFi" in msg, msg)
        check(f"{tag} saisie gardée après le refus", await card.locator(EMAIL_VAL).input_value() == "val@exemple.invalid"
              and await card.locator(NOM_VAL).input_value() == "Dupont")
        # correction de l'adresse, nouvel envoi
        await card.locator(EMAIL_VAL).click()
        for _ in range(len("val@exemple.invalid")):
            await page.keyboard.press("Backspace")
        await page.keyboard.type("val.d@exemple.invalid", delay=10)
        await card.locator(BTN_VAL).click()
        await card.locator('[data-k="oui"]').click()
        await page.wait_for_function("() => window.card.shadowRoot.querySelector('.msg.ok')", timeout=5000)
        appels = await page.evaluate("() => window.appels")
        check(f"{tag} correction envoyée", len(appels) == 2 and appels[1][1]["email"] == "val.d@exemple.invalid", appels)
        msg = await card.locator(".msg").inner_text()
        check(f"{tag} message de réussite", "compte UniFi de Val" in msg, msg)
        overflow = await page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
        check(f"{tag} pas de débordement horizontal", overflow)
        os.makedirs("/tmp/cp_shots", exist_ok=True)
        await page.screenshot(path=f"/tmp/cp_shots/creer_{width}.png", full_page=True)
        # non administrateur : rien
        await page.evaluate("() => { window.card.hass = window.mk(false, window.base(4)); }")
        check(f"{tag} non administrateur : aucun champ", await card.locator("input").count() == 0)
        check(f"{tag} aucune erreur JavaScript", not errors, errors[:3])
        await b.close()


async def main():
    for w in (390, 800, 1300):
        await run(w)
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} vérifications OK")
    sys.exit(0 if all(RESULTS) else 1)


asyncio.run(main())
