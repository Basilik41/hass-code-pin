"""Carte « custom:code-pin-comptes-card » 1.5.3 : bouton « Renvoyer l'invitation » (Chromium, hass simulé).

À 390, 800 et 1300 px : invitation refusée (« aucun e-mail n'est parti »), nom du compte dans UniFi, bouton ; un
clic = une commande code_pin/renvoyer_invitation (double clic : une seule) ; message du résultat ; invitation envoyée
non acceptée : bouton toujours là ; acceptée : bloc retiré ; attributs d'une 1.5.2 compris ; aucune action à
l'affichage ; aucune adresse ; pas de débordement.
Usage : python tests/card_renvoyer_test.py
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
window.reponse = { ok: true, resultat: "envoyee", message: "Invitation renvoyée à Val : qu'il regarde ses e-mails (et ses indésirables), message d'Ubiquiti / UI.com." };
const inv = { code: "CODE_SYSTEM_ERROR", depuis: "2026-12-07T19:00:00+01:00", dernier_essai: "2026-12-08T18:32:18+01:00" };
window.etat = (statut) => ({ lieu: "Portail", console: "joignable", objets_ha: [], comptes_lus: "2026-12-09T15:00:00+01:00",
  personnes: { val: statut === "v152"
      ? { nom: "Val", invitation_a_renvoyer: inv, dernier_refus: null }
      : { nom: "Val", invitation_statut: statut, nom_dans_unifi: "Val Dupont",
          invitation_a_renvoyer: statut === "refusee" ? inv : null,
          invitation: statut === "envoyee" ? "2026-12-09T15:40:00+01:00" : null, dernier_refus: null },
    richard: { nom: "Richard", invitation_statut: null, invitation_a_renvoyer: null } },
  a_relier: [{ cle: "val", nom: "Val", etat: "a_faire", creation: true, compte_cree: true, adresse_reglee: true,
    message: "Taper son code une fois sur un écran d'ici.", candidats: [] }] });
window.mk = (a) => ({ user: { id: "u1", is_admin: true },
  states: { "sensor.codes_d_acces_clavier_portail": { entity_id: "sensor.codes_d_acces_clavier_portail", state: "ok", attributes: a } },
  callService: async (...x) => { window.appels.push(["service", ...x]); return {}; },
  callWS: async (m) => { window.appels.push(["ws", m]); await new Promise((r) => setTimeout(r, 300)); return window.reponse; } });
</script>
<script type="module">
import "/card.js";
const c = document.createElement("code-pin-comptes-card");
c.setConfig({});
document.body.appendChild(c);
c.hass = window.mk(window.etat("refusee"));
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
            check(f"{tag} refus : « aucun e-mail n'est parti »", "aucun e-mail n'est parti" in txt
                  and "Invitations UniFi en attente" in txt, txt)
            check(f"{tag} nom du compte dans UniFi", "Val Dupont" in txt, txt)
            check(f"{tag} texte de Val : pas « invitation envoyée »", "renvoyer l'invitation ci-dessus" in txt
                  and "invitation envoyée :" not in txt, txt)
            check(f"{tag} aucune action à l'affichage", await page.evaluate("() => window.appels.length") == 0)
            btn = card.locator("button[data-renvoyer='val']")
            check(f"{tag} un seul bouton « Renvoyer l'invitation » (Val seulement)",
                  await card.locator("button[data-renvoyer]").count() == 1 and "Renvoyer l'invitation" in await btn.inner_text())
            await btn.dblclick()
            await page.wait_for_function("() => window.card.shadowRoot.querySelector('.msg')")
            n = await page.evaluate("() => window.appels.filter(a => a[0] === 'ws').length")
            m = await page.evaluate("() => window.appels[0] && window.appels[0][1]")
            check(f"{tag} double clic : une seule commande", n == 1, str(n))
            check(f"{tag} commande renvoyer_invitation pour val", m == {"type": "code_pin/renvoyer_invitation", "personne": "val"}, str(m))
            msg = await card.locator(".msg").inner_text()
            check(f"{tag} message de réussite", "Invitation renvoyée à Val" in msg and "@" not in msg, msg)
            # refus de la console : message d'erreur
            await page.evaluate("""() => { window.reponse = { ok: true, resultat: "refusee", message: "La console UniFi a encore refusé d'envoyer l'invitation de Val (CODE_SYSTEM_ERROR). Nouvel essai automatique toutes les 6 h." }; }""")
            await card.locator("button[data-renvoyer='val']").click()
            await page.wait_for_function("() => window.card.shadowRoot.querySelector('.msg.err')")
            check(f"{tag} refus affiché en erreur", "encore refusé" in await card.locator(".msg").inner_text())
            # connexion perdue
            await page.evaluate("() => { window.card._hass.callWS = async () => { throw new Error('Connexion perdue'); }; }")
            await card.locator("button[data-renvoyer='val']").click()
            await page.wait_for_function("() => (window.card.shadowRoot.querySelector('.msg.err')||{}).textContent === 'Connexion perdue'")
            check(f"{tag} erreur de connexion affichée, bouton rendu", await card.locator("button[data-renvoyer='val']").is_enabled())
            # envoyée, pas acceptée : bouton toujours là
            await page.evaluate("() => { window.card.hass = window.mk(window.etat('envoyee')); }")
            txt = await card.locator(".corps").inner_text()
            check(f"{tag} envoyée non acceptée : date + bouton", "invitation envoyée le 09/12" in txt
                  and await card.locator("button[data-renvoyer='val']").count() == 1, txt)
            # attributs d'une 1.5.2
            await page.evaluate("() => { window.card.hass = window.mk(window.etat('v152')); }")
            txt = await card.locator(".corps").inner_text()
            check(f"{tag} attributs 1.5.2 compris", "aucun e-mail n'est parti" in txt, txt)
            # acceptée : bloc retiré
            await page.evaluate("() => { window.card.hass = window.mk(window.etat('acceptee')); }")
            txt = await card.locator(".corps").inner_text()
            check(f"{tag} acceptée : bloc retiré", "Invitations UniFi" not in txt
                  and await card.locator("button[data-renvoyer]").count() == 0, txt)
            await page.evaluate("() => { window.card.hass = window.mk(window.etat('refusee')); }")
            larg = await page.evaluate("() => document.documentElement.scrollWidth")
            check(f"{tag} pas de débordement horizontal", larg <= w, str(larg))
            check(f"{tag} aucune adresse affichée", "@" not in await card.locator(".corps").inner_text())
            await page.close()
        await b.close()
    ok = sum(RESULTS)
    print(f"\n{ok}/{len(RESULTS)} contrôles réussis")
    sys.exit(0 if ok == len(RESULTS) else 1)


asyncio.run(main())
