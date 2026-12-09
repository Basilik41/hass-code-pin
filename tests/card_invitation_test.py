"""Carte « custom:code-pin-comptes-card » 1.5.2 : invitations UniFi à renvoyer et détail du refus (Chromium, hass simulé).

Vérifie à 390, 800 et 1300 px : bloc « Invitations UniFi à renvoyer » avec le chemin dans la console, affiché même
quand plus personne n'est « à relier » ; aucune adresse ; détail technique (code et étape) sous la personne refusée,
sans le texte anglais de la console ; bloc retiré quand l'invitation est acceptée ; aucune action à l'affichage ;
pas de débordement.
Usage : python tests/card_invitation_test.py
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
const inv = { code: "CODE_SYSTEM_ERROR", depuis: "2026-12-07T19:00:00+01:00", dernier_essai: "2026-12-08T18:32:18+01:00" };
const refus = { etape: "PUT /users/{id}/pin_codes", code: "CODE_SYSTEM_ERROR", http: 200,
  detail: "Server system error.", pose_du_code: true, t: "2026-12-08T18:32:18+01:00" };
window.etat = (n) => ({ lieu: "Portail", console: "joignable", objets_ha: [], comptes_lus: "2026-12-08T18:30:00+01:00",
  personnes: n === 2 ? { val: { nom: "Val", invitation_a_renvoyer: null, dernier_refus: null } }
    : { val: { nom: "Val", invitation_a_renvoyer: inv, dernier_refus: n === 1 ? refus : null } },
  a_relier: n === 1 ? [{ cle: "val", nom: "Val", etat: "refuse", creation: true, compte_cree: true, adresse_reglee: true,
    message: "Le portail n'a pas encore accepté le code de Val : son invitation UniFi est à renvoyer depuis la console (un administrateur est prévenu).",
    candidats: [] }] : [] });
window.mk = (a) => ({ user: { id: "u1", is_admin: true },
  states: { "sensor.codes_d_acces_clavier_portail": { entity_id: "sensor.codes_d_acces_clavier_portail", state: "ok", attributes: a } },
  callService: async (...x) => { window.appels.push(["service", ...x]); return {}; },
  callWS: async (m) => { window.appels.push(["ws", m]); return {}; } });
</script>
<script type="module">
import "/card.js";
const c = document.createElement("code-pin-comptes-card");
c.setConfig({});
document.body.appendChild(c);
c.hass = window.mk(window.etat(1));
window.card = c;
</script></body></html>"""


async def main():
    js = CARD.read_text()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        for w in (390, 800, 1300):
            tag = f"[{w}px]"
            page = await b.new_page(viewport={"width": w, "height": 900})
            await page.route("**/card.js", lambda r: r.fulfill(body=js, content_type="application/javascript"))
            await page.route("http://test/", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
            await page.goto("http://test/")
            await page.wait_for_function("() => window.card && window.card.shadowRoot && window.card.shadowRoot.querySelector('.corps')")
            card = page.locator("code-pin-comptes-card")
            txt = await card.locator(".corps").inner_text()
            check(f"{tag} bloc « Invitations UniFi à renvoyer » avec Val", "Invitations UniFi à renvoyer" in txt
                  and "Val" in txt, txt)
            check(f"{tag} chemin exact dans la console",
                  "Paramètres › Personnes" in txt and "Invitation en attente" in txt and "Renvoyer l'invitation" in txt, txt)
            check(f"{tag} date « depuis le 07/12 »", "depuis le 07/12" in txt, txt)
            check(f"{tag} message clair pour Val, sans l'anglais de la console",
                  "invitation UniFi est à renvoyer" in txt and "Server system error" not in txt, txt)
            check(f"{tag} détail technique pour l'administrateur (code et étape)",
                  "CODE_SYSTEM_ERROR" in txt and "PUT /users/{id}/pin_codes" in txt, txt)
            check(f"{tag} aucune adresse", "@" not in txt)
            # Val n'est plus « à relier » (code posé) : l'invitation reste à renvoyer
            await page.evaluate("() => { window.card.hass = window.mk(window.etat(0)); }")
            txt = await card.locator(".corps").inner_text()
            check(f"{tag} invitation toujours signalée quand plus personne n'est à relier",
                  "Invitations UniFi à renvoyer" in txt and "✓ Chaque personne" in txt, txt)
            # invitation acceptée : bloc retiré
            await page.evaluate("() => { window.card.hass = window.mk(window.etat(2)); }")
            txt = await card.locator(".corps").inner_text()
            check(f"{tag} invitation acceptée : bloc retiré", "Invitations UniFi" not in txt and "✓ Chaque personne" in txt, txt)
            check(f"{tag} aucune action à l'affichage", await page.evaluate("() => window.appels.length") == 0)
            await page.evaluate("() => { window.card.hass = window.mk(window.etat(1)); }")
            larg = await page.evaluate("() => document.documentElement.scrollWidth")
            check(f"{tag} pas de débordement horizontal", larg <= w, str(larg))
            await page.close()
        await b.close()
    ok = sum(RESULTS)
    print(f"\n{ok}/{len(RESULTS)} contrôles réussis")
    sys.exit(0 if ok == len(RESULTS) else 1)


asyncio.run(main())
