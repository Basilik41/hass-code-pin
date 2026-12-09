"""Carte « custom:code-pin-comptes-card » dans Chromium, sans Home Assistant (hass simulé).

Vérifie : aucune action à l'affichage ni aux mises à jour, « Relier » demande une confirmation, « Annuler » n'appelle
rien, « Oui, relier » appelle code_pin.relier_compte une seule fois avec la personne et le compte, erreur affichée,
pas d'adresse e-mail, réservé aux administrateurs, pas de débordement à 380 px.
Usage : python tests/card_comptes_test.py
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


PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body style="font-family:sans-serif">
<script>
window.appels = [];
window.echec = false;
const attrs = { lieu: "Portail", console: "joignable", objets_ha: [], comptes_lus: "2026-12-07T08:00:00+01:00",
  personnes: {}, a_relier: [
    { cle: "julie", nom: "Julie", etat: "refuse", message: "Refusé par UniFi (CODE_SYSTEM_ERROR).", adresse_reglee: false, candidats: [
      { id: "id-j1", nom: "Julie", adresse: false, code: false, statut: "actif", actuel: true, ressemble: true, cree_par_ha: true },
      { id: "id-j2", nom: "Melledegestjulie", adresse: true, code: null, statut: "actif", actuel: false, ressemble: true, cree_par_ha: false }] },
    { cle: "val", nom: "Val", etat: "a_faire", message: "", adresse_reglee: true, candidats: [] },
    { cle: "lou", nom: "Lou", etat: "sans_code", message: "", adresse_reglee: true, creation: true, compte_cree: true, candidats: [] },
    { cle: "noe", nom: "Noé", etat: "refuse", message: "Pour créer le compte UniFi de Noé, indiquez son adresse e-mail dans les réglages.", adresse_reglee: false, creation: true, compte_cree: false, candidats: [] }] };
window.mk = (admin, a) => ({ user: { id: "u1", is_admin: admin },
  states: { "sensor.codes_d_acces_clavier_portail": { entity_id: "sensor.codes_d_acces_clavier_portail", state: "1 refus",
    attributes: a } },
  callService: async (d, s, data) => { window.appels.push([d, s, data]);
    if (window.echec) throw { message: "Ce compte UniFi est déjà relié à Richard." }; return {}; } });
window.hass = window.mk(true, attrs);
window.attrs = attrs;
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


async def run(width):
    errors = []
    tag = f"[{width}px]"
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = await b.new_page(viewport={"width": width, "height": 900}, locale="fr-FR")
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        html = PAGE.replace("WIDTH", str(width))
        await page.route("**/card.js", lambda r: r.fulfill(path=str(CARD), content_type="application/javascript"))
        await page.route("**/index.html", lambda r: r.fulfill(body=html, content_type="text/html; charset=utf-8"))
        await page.goto("http://test.local/index.html")
        await page.wait_for_function("() => window.card && window.card.shadowRoot.querySelector('.pers')", timeout=10000)
        R = "window.card.shadowRoot"
        txt = await page.evaluate(f"() => {R}.textContent")
        check(f"{tag} Julie et ses deux comptes affichés", "Julie" in txt and "Melledegestjulie" in txt
              and "compte actuel" in txt and "créé par Home Assistant" in txt, txt[:300])
        check(f"{tag} Val : aucun compte ne lui ressemble", "Aucun compte UniFi ne lui ressemble" in txt and "Compte UniFi créé par Home Assistant" in txt)
        check(f"{tag} code inconnu affiché « ? »", "code : ?" in txt)
        check(f"{tag} jamais d'adresse e-mail", "@" not in txt)
        # mises à jour répétées : aucune action
        for _ in range(5):
            await page.evaluate("() => { window.card.hass = window.mk(true, { ...window.attrs }); }")
        check(f"{tag} aucune action à l'affichage", await page.evaluate("() => window.appels.length") == 0)
        n = await page.evaluate(f"() => {R}.querySelectorAll('button[data-relier]:not([data-relier=\"__visiteur__\"])').length")
        check(f"{tag} « Relier » par compte, « Pas de clavier », « Créer son compte » si adresse", n == 5, n)
        nv = await page.evaluate(f"() => {R}.querySelectorAll('button[data-relier=\"__visiteur__\"]').length")
        check(f"{tag} « Code au clavier seulement » pour chaque personne à relier (1.5.5)", nv == 4, nv)
        check(f"{tag} Julie sans adresse : champ « Adresse e-mail de Julie » (1.5.1)",
              "Adresse e-mail de Julie" in txt and not await page.evaluate(
                  f"() => !!{R}.querySelector('button[data-relier=\"__creer__\"][data-personne=\"julie\"]')"))
        check(f"{tag} Lou : compte créé, invitation envoyée", "invitation envoyée" in txt and "Lou" in txt, txt)
        check(f"{tag} Noé : adresse manquante dite", "indiquez son adresse e-mail" in txt)
        await page.evaluate(f"() => {R}.querySelector('button[data-relier=\"id-j2\"]').click()")
        conf = await page.evaluate(f"() => {R}.querySelector('.conf')?.textContent || ''")
        check(f"{tag} confirmation demandée", "Relier Julie au compte UniFi « Melledegestjulie »" in conf
              and "retaper son code" in conf, conf)
        check(f"{tag} pas d'action avant la confirmation", await page.evaluate("() => window.appels.length") == 0)
        await page.evaluate(f"() => {R}.querySelector('[data-k=\"non\"]').click()")
        check(f"{tag} « Annuler » : rien appelé", await page.evaluate("() => window.appels.length") == 0
              and not await page.evaluate(f"() => !!{R}.querySelector('.conf')"))
        await page.evaluate(f"() => {R}.querySelector('button[data-relier=\"id-j2\"]').click()")
        await page.evaluate(f"() => {{ const b = {R}.querySelector('[data-k=\"oui\"]'); b.click(); b.click(); }}")
        await page.wait_for_function(f"() => {R}.querySelector('.msg')", timeout=5000)
        appels = await page.evaluate("() => window.appels")
        check(f"{tag} une seule action, avec la personne et le compte",
              appels == [["code_pin", "relier_compte", {"personne": "julie", "compte": "id-j2"}]], appels)
        msg = await page.evaluate(f"() => {R}.querySelector('.msg').textContent")
        check(f"{tag} message de réussite", "C'est relié" in msg, msg)
        # « Créer son compte » pour Val : confirmation, puis une seule action
        await page.evaluate("() => { window.appels = []; }")
        await page.evaluate(f"() => {R}.querySelector('button[data-relier=\"__creer__\"]').click()")
        conf = await page.evaluate(f"() => {R}.querySelector('.conf')?.textContent || ''")
        check(f"{tag} « Créer son compte » demande confirmation", "Créer le compte UniFi de Val" in conf
              and "invitation" in conf, conf)
        check(f"{tag} pas de création avant « Oui »", await page.evaluate("() => window.appels.length") == 0)
        await page.evaluate(f"() => {{ const b = {R}.querySelector('[data-k=\"oui\"]'); b.click(); b.click(); }}")
        await page.wait_for_function(f"() => {R}.querySelector('.msg')", timeout=5000)
        appels = await page.evaluate("() => window.appels")
        check(f"{tag} création : une seule action", appels == [["code_pin", "relier_compte",
                                                              {"personne": "val", "compte": "__creer__"}]], appels)
        msg = await page.evaluate(f"() => {R}.querySelector('.msg').textContent")
        check(f"{tag} message de création", "compte UniFi de Val" in msg, msg)
        # 1.5.5 : « Code au clavier seulement » pour Val : confirmation, puis une seule action
        await page.evaluate("() => { window.appels = []; }")
        await page.evaluate(f"() => {R}.querySelector('button[data-relier=\"__visiteur__\"][data-personne=\"val\"]').click()")
        conf = await page.evaluate(f"() => {R}.querySelector('.conf')?.textContent || ''")
        check(f"{tag} « Code seul » demande confirmation", "Code au clavier seulement pour Val" in conf
              and "sera supprimé" in conf, conf)
        check(f"{tag} rien avant « Oui »", await page.evaluate("() => window.appels.length") == 0)
        await page.evaluate(f"() => {{ const b = {R}.querySelector('[data-k=\"oui\"]'); b.click(); b.click(); }}")
        await page.wait_for_function(f"() => {R}.querySelector('.msg')", timeout=5000)
        appels = await page.evaluate("() => window.appels")
        check(f"{tag} code seul : une seule action", appels == [["code_pin", "relier_compte",
                                                                {"personne": "val", "compte": "__visiteur__"}]], appels)
        msg = await page.evaluate(f"() => {R}.querySelector('.msg').textContent")
        check(f"{tag} message du code seul", "tape son code une fois" in msg, msg)
        # erreur du service affichée, rien d'autre
        await page.evaluate("() => { window.echec = true; window.appels = []; }")
        await page.evaluate(f"() => {R}.querySelector('button[data-relier=\"__aucun__\"]').click()")
        conf = await page.evaluate(f"() => {R}.querySelector('.conf')?.textContent || ''")
        check(f"{tag} « Pas de clavier » demande confirmation", "Ne pas relier Julie" in conf, conf)
        await page.evaluate(f"() => {R}.querySelector('[data-k=\"oui\"]').click()")
        await page.wait_for_function(f"() => {R}.querySelector('.msg.err')", timeout=5000)
        msg = await page.evaluate(f"() => {R}.querySelector('.msg').textContent")
        check(f"{tag} erreur du service affichée", "déjà relié à Richard" in msg, msg)
        overflow = await page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
        check(f"{tag} pas de débordement horizontal", overflow)
        os.makedirs("/tmp/cp_shots", exist_ok=True)
        await page.screenshot(path=f"/tmp/cp_shots/comptes_{width}.png", full_page=True)
        # non administrateur : rien de proposé
        await page.evaluate("() => { window.card.hass = window.mk(false, window.attrs); }")
        txt = await page.evaluate(f"() => {R}.textContent")
        check(f"{tag} non administrateur : réservé", "Réservé aux administrateurs" in txt
              and not await page.evaluate(f"() => {R}.querySelector('button')"))
        # rien à relier
        await page.evaluate("() => { window.card.hass = window.mk(true, { ...window.attrs, a_relier: [] }); }")
        txt = await page.evaluate(f"() => {R}.textContent")
        check(f"{tag} rien à relier : message clair", "compte UniFi qui marche" in txt, txt)
        await page.evaluate("() => { window.card.hass = window.mk(true, { ...window.attrs, console: 'Console UniFi Access injoignable' }); }")
        txt = await page.evaluate(f"() => {R}.textContent")
        check(f"{tag} console injoignable signalée", "injoignable" in txt, txt)
        check(f"{tag} aucune erreur JavaScript", not errors, errors[:3])
        await b.close()


async def main():
    for w in (1100, 380):
        await run(w)
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} vérifications OK")
    sys.exit(0 if all(RESULTS) else 1)


asyncio.run(main())
